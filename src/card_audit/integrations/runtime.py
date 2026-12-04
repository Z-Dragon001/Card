"""Own one local model service; never control an unrelated process by port/name."""
import contextlib
import copy
import json
import os
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx

from card_audit.data_sync.processes import process_birth, terminate_identity
from . import downloads, hardware, cann
from .schemas import Deployment
from .library import ModelLibrary, host_platform


class RequestGate:
    def __init__(self,limit):
        self.limit=limit;self.active=0;self.closed=False
        self.condition=threading.Condition()

    @contextlib.contextmanager
    def slot(self,timeout=600):
        deadline=time.monotonic()+timeout
        with self.condition:
            while not self.closed and self.active>=self.limit:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise ValueError('等待模型请求超时')
                self.condition.wait(remaining)
            if self.closed:raise ValueError('本地模型已停止接收新请求')
            self.active+=1
        try:yield
        finally:
            with self.condition:
                self.active-=1;self.condition.notify_all()

    def close(self):
        with self.condition:self.closed=True;self.condition.notify_all()

    def drain(self,seconds,force=None):
        deadline=time.monotonic()+seconds
        with self.condition:
            while self.active and time.monotonic()<deadline:
                if force and force.is_set():return False
                self.condition.wait(min(1,deadline-time.monotonic()))
            return self.active==0


def test_generation(base_url,model,api_key='',timeout=60,trust_env=True,max_tokens=512):
    if type(max_tokens) is not int or not 512<=max_tokens<=16384:
        raise ValueError('生成验证的输出预算须为 512–16384 token')
    headers={'Authorization':'Bearer '+api_key} if api_key else {}
    for attempt,budget in enumerate((max_tokens,min(max_tokens*2,32768))):
        response=httpx.post(base_url.rstrip('/')+'/chat/completions',headers=headers,timeout=timeout,trust_env=trust_env,
            json={'model':model,'temperature':0,'max_tokens':budget,'response_format':{'type':'json_object'},
                  'messages':[{'role':'user','content':'Return only this JSON object: {"ok":true}'}]})
        response.raise_for_status()
        try:
            choice=response.json()['choices'][0]
            raw=choice['message'].get('content')
            finish=choice.get('finish_reason')
        except (ValueError,KeyError,IndexError,TypeError,AttributeError):
            raise ValueError('模型接口返回结构异常，请检查兼容接口与 JSON 输出支持') from None
        # Reasoning is neither the final answer nor an error. Never log or parse it.
        if finish=='length' or raw is None or (isinstance(raw,str) and not raw.strip()):
            if attempt==0:continue
            if finish=='length':
                raise ValueError(f'模型生成达到输出上限（{budget} token），仍未完成 JSON；请确认思考已关闭或增加验证预算')
            raise ValueError('模型回复的最终内容为空；请检查思考模式、聊天模板与运行组件版本')
        try:content=json.loads(raw)
        except (ValueError,TypeError):
            raise ValueError('模型最终内容不是合法 JSON；请检查聊天模板与 JSON 输出支持') from None
        if not isinstance(content,dict) or content.get('ok') is not True:
            raise ValueError('模型未返回要求的 JSON 对象')
        return


class RuntimeManager:
    def __init__(self,store):
        self.store=store;self.library=ModelLibrary(store.settings.project_dir)
        self.directory=self.library.models
        self.lock=threading.RLock();self.checks={};self.cancel=threading.Event()
        self.process_lock=threading.RLock();self.force_stop=threading.Event()
        self.completion_lock=threading.RLock();self.start_committed=False
        self.worker=None;self.process=None;self.gate=None;self.lease=None
        self.state='stopped';self.error='';self.task_id=None;self.closed=False
        self.deployment=store.task('_deployment');self.loaded=None
        self.offload_verification=store.task('_offload_verification')

    def _lease(self):
        if self.lease:return
        stream=(self.store.directory/'runtime.lock').open('a+b')
        try:
            stream.seek(0);stream.write(b'0');stream.flush();stream.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            stream.close();raise ValueError('本地模型由另一个审核系统进程管理') from None
        self.lease=stream
        old=self.store.task('_process')
        if old and process_birth(old['pid'])==old['birth']:
            terminate_identity(old['pid'],old['birth'])
        self.store.task('_process',{})
        for task in self.store.tasks():
            if task.get('status')=='running':
                task.update(status='interrupted',message='审核系统退出，任务中断；可重新提交复用已校验文件')
                self.store.task(task['id'],task)

    def check(self):
        result=hardware.detect_hardware(self.directory)
        result.update(check_id=uuid.uuid4().hex,checked_at=time.time())
        with self.lock:
            self.checks={k:v for k,v in self.checks.items() if time.time()-v['checked_at']<300}
            self.checks[result['check_id']]=result
        return result

    def _require_check(self,identifier):
        check=self.checks.get(identifier)
        if not check or time.time()-check['checked_at']>300:
            raise ValueError('请先检测硬件；检测结果有效期为 5 分钟')
        if check['errors']:raise ValueError('硬件检测未通过：'+'；'.join(check['errors']))
        return check

    def _runtime_path(self,device=None):
        if (device or (self.deployment or {}).get('device'))=='cann':
            return cann.executable(self.library.root/'runtime/llama-cann',self.store.task('_runtime_install_cann'))
        return self.library.executable(self.store.task('_runtime_install'))

    def _runtime_choices(self):
        result={}
        for backend in ('cpu','cuda','cann'):
            record=self.store.task('_runtime_install_cann' if backend=='cann' else '_runtime_install')
            try:
                self._runtime_path(backend)
                ready=not record or record.get('backend') in {backend,None}
            except (ValueError,OSError):ready=False
            result[backend]=dict(ready=ready,installed=record if ready else None)
        return result

    def status(self):
        with self.lock:
            if self.process and self.process.poll() is not None and self.state=='running':
                self.state='error';self.error='模型进程意外退出，请查看日志后重新启动'
                if self.gate:self.gate.close()
            task=self.store.task(self.task_id) if self.task_id else None
            try:self._runtime_path();ready=True
            except (ValueError,OSError):ready=False
            return dict(state=self.state,error=self.error,deployment=self.deployment,
                platform=host_platform(),runtime_ready=ready,
                loaded_id=self.loaded.get('id') if self.loaded else None,
                active_requests=self.gate.active if self.gate else 0,task=task,
                installed_runtime=self.store.task('_runtime_install_cann' if (self.deployment or {}).get('device')=='cann' else '_runtime_install'),
                cann_runtime=self.store.task('_runtime_install_cann'),
                runtimes=self._runtime_choices(),install_logs=self.install_logs(),
                tasks=[v for v in self.store.tasks() if 'kind' in v and 'status' in v][:10],logs=self.logs(),
                offload_verification=copy.deepcopy(self.offload_verification))

    def logs(self):
        path=self.store.directory/'model.log'
        if not path.exists():return ''
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-6000))
            return stream.read().decode('utf-8',errors='replace')

    def install_logs(self):
        path=self.library.cann_runtime/'install.log'
        if not path.is_file():return ''
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-6000))
            return stream.read().decode('utf-8',errors='replace')

    def _task(self,kind,work):
        with self.lock:
            if self.closed:raise ValueError('审核系统正在退出')
            self._lease()
            if self.worker and self.worker.is_alive():raise ValueError('已有模型操作正在进行，请等待完成')
            self.cancel.clear();self.force_stop.clear();self.task_id=uuid.uuid4().hex
            if kind=='start':self.start_committed=False
            task=dict(id=self.task_id,kind=kind,status='running',phase='准备',message='',created_at=time.time(),done_bytes=0,total_bytes=0)
            self.store.task(task['id'],task)
            def update(**values):
                task.update(values);task['updated_at']=time.time();self.store.task(task['id'],task)
            def run():
                try:
                    work(update)
                    update(status='completed',phase='完成')
                except InterruptedError:
                    if kind in {'start','deploy'}:
                        self._terminate();self.state='stopped';self.error=''
                    update(status='cancelled',phase='已取消',message='任务已取消，已有模型文件保留')
                except Exception as error:
                    # HTTP exception text can contain signed download URLs.
                    message=str(error) if isinstance(error,ValueError) else '操作失败：'+type(error).__name__+'；请查看模型日志或网络连接'
                    self.error=message
                    if self.state not in {'running','stop_pending'}:self.state='error'
                    update(status='failed',phase='失败',message=message)
                finally:
                    if self.closed:
                        self._terminate();self._release_lease()
            self.worker=threading.Thread(target=run,name='model-'+kind,daemon=True);self.worker.start()
            return copy.deepcopy(task)

    def install(self,backend):
        if self.state in {'running','starting','stopping','stop_pending'}:raise ValueError('请先停止模型后再更新组件')
        def work(update):
            if backend=='cann':
                cann.require_linux()
                from .cann_install import install
                record=install(self.library.root/'runtime/llama-cann',self.cancel,update)
                if self.cancel.is_set() or self.closed:raise InterruptedError()
                self.store.task('_runtime_install_cann',record)
                return
            release=downloads.runtime_release(backend)
            update(phase='下载运行组件',message='官方版本 '+release['version'])
            cache=self.library.runtime/'downloads';cache.mkdir(exist_ok=True)
            archive=cache/(release['sha256']+'.archive')
            downloads.download(release['url'],archive,release['sha256'],self.cancel,
                lambda done,total:update(done_bytes=done,total_bytes=total))
            update(phase='解压运行组件')
            # Each install has its own directory: cancellation never overwrites
            # the last working runtime and a partial install is never selected.
            location=downloads.extract_runtime(archive,self.library.runtime/('build-'+uuid.uuid4().hex),self.cancel)
            for dependency in release['archives'][1:]:
                update(phase='下载 CUDA 依赖',message=dependency['name'])
                archive=cache/(dependency['sha256']+'.archive')
                downloads.download(dependency['url'],archive,dependency['sha256'],self.cancel,
                    lambda done,total:update(done_bytes=done,total_bytes=total))
                downloads.extract_runtime(archive,Path(location).parent,self.cancel,require_server=False)
            if self.cancel.is_set() or self.closed:raise InterruptedError()
            self.store.task('_runtime_install',dict(file=Path(location).relative_to(self.library.runtime).as_posix(),
                platform=release['platform'],version=release['version'],backend=backend,sha256=release['sha256']))
        return self._task('install',work)

    def deploy(self,payload: Deployment):
        with self.lock:
            self._require_check(payload.check_id)
            if self.state in {'running','starting','stopping','stop_pending'}:raise ValueError('请先停止当前模型，再更换部署')
            self._runtime_path(payload.device)
            source=self.library.model(payload.model_file)
            info=hardware.inspect_gguf(source)
            if payload.device=='cann':cann.validate_model(info,self.checks[payload.check_id],payload.gpu_index)
            hardware.validate_resources(self.checks[payload.check_id],hardware.capacity(info,payload.context_length,payload.concurrency),payload.device,payload.gpu_index)
            def work(update):
                target=self.library.model(payload.model_file)
                update(phase='校验模型文件')
                info=hardware.inspect_gguf(target)
                budget=hardware.capacity(info,payload.context_length,payload.concurrency)
                fresh=hardware.detect_hardware(self.directory)
                if payload.device=='cann':cann.validate_model(info,fresh,payload.gpu_index)
                hardware.validate_resources(fresh,budget,payload.device,payload.gpu_index)
                digest=downloads.digest_file(target,self.cancel)
                deployment=dict(id=uuid.uuid4().hex,**payload.model_dump(exclude={'check_id'}),
                    sha256=digest,info=info,budget=budget,
                    file_size=target.stat().st_size,file_mtime=target.stat().st_mtime_ns)
                if self.cancel.is_set():raise InterruptedError()
                update(phase='临时启动与生成验证')
                try:self._launch(deployment)
                finally:self._terminate()
                if self.cancel.is_set() or self.closed:raise InterruptedError()
                self.deployment=deployment;self.store.task('_deployment',deployment)
                self.state='stopped';self.error='';update(message='部署完成；启动成功后自动供审核使用')
            return self._task('deploy',work)

    def _launch(self,deployment):
        if self.cancel.is_set() or self.closed:raise InterruptedError()
        self.offload_verification=None;self.store.task('_offload_verification',{})
        if not deployment.get('model_file'):raise ValueError('请将模型放入项目 models 文件夹，重新选择并部署')
        path=self.library.model(deployment['model_file'])
        runtime=str(self._runtime_path(deployment['device']))
        if not path.exists() or path.stat().st_size!=deployment['file_size'] or path.stat().st_mtime_ns!=deployment['file_mtime']:
            raise ValueError('模型文件已改变，请重新部署校验')
        fresh=hardware.detect_hardware(self.directory)
        hardware.validate_resources(fresh,deployment['budget'],deployment['device'],deployment['gpu_index'])
        if deployment['device']=='cann':cann.validate_model(hardware.inspect_gguf(path),fresh,deployment['gpu_index'])
        with socket.socket() as probe:
            # A stopped HTTP server can leave TIME_WAIT connections on POSIX.
            # This still rejects a live listener; do not enable Windows port sharing.
            if os.name == 'posix':
                probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:probe.bind(('127.0.0.1',deployment['port']))
            except OSError:raise ValueError('模型端口已被占用，请更换端口；不会停止占用端口的其他程序') from None
        command=[runtime,'--model',str(path),'--alias',deployment['model_name'],
            '--host','127.0.0.1','--port',str(deployment['port']),
            '--reasoning','off',
            '--ctx-size',str(deployment['context_length']*deployment['concurrency']),
            '--parallel',str(deployment['concurrency']),'--n-gpu-layers','999' if deployment['device']=='cann' else ('99' if deployment['device']=='cuda' else '0')]
        env=os.environ.copy()
        if deployment['device']=='cann':
            env=cann.library_environment(cann.runtime_environment(self.library.root/'runtime/llama-cann'),runtime)
        # Prevent unrelated LLAMA_ARG_* defaults from changing binding, model, or slots.
        env={k:v for k,v in env.items() if not k.startswith('LLAMA_ARG_')}
        if deployment['device']=='cuda':env['CUDA_VISIBLE_DEVICES']=str(deployment['gpu_index'])
        if deployment['device']=='cuda':
            # Fail explicitly if the chosen binary falls back to CPU or lacks DLLs.
            probe=self._spawn([runtime,'--list-devices'],env,subprocess.PIPE)
            try:
                try:output,_=probe.communicate(timeout=30)
                except subprocess.TimeoutExpired:raise ValueError('CUDA 设备检测超时，请检查驱动') from None
            finally:self._terminate()
            if self.cancel.is_set() or self.closed:raise InterruptedError()
            if probe.returncode!=0 or not re.search(r'^\s*CUDA0\s*:',output.decode('utf-8',errors='replace'),re.MULTILINE):
                raise ValueError('运行组件未识别所选 CUDA 设备，请检查驱动、GPU 架构及完整的 CUDA 依赖')
            command.extend(['--device','CUDA0'])
        available_devices=[]
        if deployment['device']=='cann':
            selected='CANN'+str(deployment['gpu_index'])
            probe=self._spawn([runtime,'--list-devices'],env,subprocess.PIPE)
            try:
                try:output,_=probe.communicate(timeout=30)
                except subprocess.TimeoutExpired:raise ValueError('CANN 设备检测超时，请检查环境和设备权限') from None
            finally:self._terminate()
            if self.cancel.is_set() or self.closed:raise InterruptedError()
            if probe.returncode!=0 or not re.search(r'^\s*'+selected+r'\s*:',output.decode('utf-8',errors='replace'),re.MULTILINE):
                raise ValueError('运行组件未识别所选 CANN 设备，请检查 NPU、CANN 环境及配套动态库')
            available_devices=[line.strip() for line in output.decode('utf-8',errors='replace').splitlines()
                               if re.match(r'^\s*'+selected+r'\s*:',line)]
            command.extend(['--device',selected,'--split-mode','none'])
        log_path=self.store.directory/'model.log'
        launch=dict(backend=deployment['device'],device=selected if deployment['device']=='cann' else deployment['device'],
                    requested_gpu_layers=int(command[command.index('--n-gpu-layers')+1]),reasoning='off')
        log_path.write_text('card_audit.launch '+json.dumps(launch)+'\n',encoding='utf-8')
        # O_APPEND also applies to the child's inherited descriptor: parent evidence
        # cannot be overwritten by later server output at an old file position.
        with log_path.open('ab',buffering=0) as log:
            process=self._spawn(command,env,log)
            log.write(('card_audit.process '+json.dumps(dict(pid=process.pid,**launch))+'\n').encode())
        deadline=time.monotonic()+180
        base=f"http://127.0.0.1:{deployment['port']}"
        while time.monotonic()<deadline:
            if self.cancel.is_set():raise InterruptedError()
            if process.poll() is not None:raise ValueError('模型组件退出，请检查模型、驱动和运行日志')
            try:
                health=httpx.get(base+'/health',timeout=2,trust_env=False)
                if health.status_code==200 and health.json().get('status')=='ok':
                    models=httpx.get(base+'/v1/models',timeout=3,trust_env=False).json()
                    if deployment['model_name'] not in [v.get('id') for v in models.get('data',[])]:
                        raise ValueError('模型服务身份不匹配')
                    test_generation(base+'/v1',deployment['model_name'],trust_env=False)
                    if deployment['device']=='cann':
                        report=cann.verify_offload(log_path,deployment['gpu_index'],
                            available_devices=available_devices,command=command,pid=process.pid,
                            before=fresh.get('npu'),after=cann.detect_npus())
                        report.update(checked_at=time.time(),deployment_id=deployment['id'])
                        self.offload_verification=report;self.store.task('_offload_verification',report)
                        with log_path.open('ab') as log:
                            log.write(('card_audit.offload '+json.dumps(report,ensure_ascii=False)+'\n').encode())
                    if self.cancel.is_set() or self.closed:raise InterruptedError()
                    if process.poll() is not None:raise ValueError('模型组件在验证期间退出，请检查运行日志')
                    self.loaded=deployment;return
            except httpx.HTTPError:pass
            self.cancel.wait(.5)
        raise ValueError('模型启动超时，请检查资源和运行日志')

    def _spawn(self,command,env,stdout):
        with self.process_lock:
            if self.cancel.is_set() or self.closed:raise InterruptedError()
            process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=stdout,stderr=subprocess.STDOUT,
                cwd=str(Path(command[0]).parent),env=env,**hardware.hidden_process_options())
            self.process=process
            birth=process_birth(process.pid)
            if not birth:
                self._terminate();raise ValueError('模型组件启动失败，无法确认进程身份')
            self.store.task('_process',dict(pid=process.pid,birth=birth,path=command[0]))
            return process

    def _terminate(self):
        with self.process_lock:self._terminate_owned()

    def _terminate_owned(self):
        if self.gate:self.gate.close()
        if self.process and self.process.poll() is None:
            # Popen retains the Windows process handle, preventing PID-reuse kills.
            self.process.terminate()
            try:self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=10)
        self.process=None;self.loaded=None
        if self.lease:self.store.task('_process',{})

    def start(self,on_ready=None):
        with self.lock:
            self.status()
            if self.state=='running':
                # Service calls on_ready outside this lock, preserving its
                # configuration -> runtime lock ordering.
                already_running=True
            else:already_running=False
        if already_running:
            with self.completion_lock:
                if on_ready:on_ready()
            return self.status()
        with self.lock:
            if self.state in {'stopping','stop_pending'}:raise ValueError('请先完成停止，再启动模型')
            if not self.deployment:raise ValueError('请先部署模型')
            def work(update):
                self.state='starting';self.error='';update(phase='启动前复查与模型加载')
                try:self._launch(self.deployment)
                except Exception:
                    self._terminate();raise
                with self.lock:
                    if self.cancel.is_set() or self.closed:
                        self._terminate();raise InterruptedError()
                    self.gate=RequestGate(self.deployment['concurrency']);self.state='running'
                with self.completion_lock:
                    try:
                        if self.cancel.is_set() or self.closed:raise InterruptedError()
                        if on_ready:on_ready()
                        # A late cancel is now a no-op: model and selected audit
                        # source have both committed. Use Stop to close it.
                        self.start_committed=True
                    except Exception:
                        self._terminate();self.state='error';raise
                update(message='模型已启动，健康与生成检查通过')
            return self._task('start',work)

    def stop(self,force=False):
        with self.completion_lock,self.lock:
            if self.worker and self.worker.is_alive():
                if force:
                    if self.store.task(self.task_id)['kind']=='start' and self.start_committed:
                        self._terminate();self.state='stopped';return self.status()
                    self.cancel.set();self.force_stop.set()
                else:raise ValueError('已有操作正在进行，请等待或取消当前任务')
                return self.status()
            if not self.process:self.state='stopped';return self.status()
            def work(update):
                self.state='stopping';update(phase='等待当前生成请求结束')
                if self.gate:
                    self.gate.close()
                    if not force and not self.gate.drain(120,self.force_stop) and not self.force_stop.is_set():
                        self.state='stop_pending';update(message='请求仍未结束，可继续等待或强制停止');return
                self._terminate();self.state='stopped';self.error='';update(message='模型已停止，文件保留')
            return self._task('stop',work)

    def cancel_task(self):
        with self.completion_lock,self.lock:
            task=self.store.task(self.task_id) if self.task_id else None
            if not task or task['status']!='running' or task['kind']=='stop':return self.status()
            if task['kind']=='start' and self.start_committed:return self.status()
            self.cancel.set()
            if task['kind'] in {'start','deploy'}:self._terminate()
            return self.status()

    def local_target(self):
        with self.lock:
            if self.status()['state']!='running' or not self.loaded or not self.gate or self.gate.closed:
                raise ValueError('本地模型尚未运行或正在停止')
            return copy.deepcopy(self.loaded),self.gate

    def resume(self):
        try:
            with self.lock:self._lease()
            _,config=self.store.read('models')
            active=config.get('active') or {}
            if (config.get('auto_start') and active.get('source')=='local' and self.deployment
                    and active.get('deployment_id')==self.deployment['id']):self.start()
        except ValueError as error:self.error=str(error)

    def shutdown(self):
        with self.lock:self.closed=True;self.cancel.set();self.force_stop.set()
        if self.gate:self.gate.close()
        self._terminate()
        if self.worker:self.worker.join(timeout=5)
        if not self.worker or not self.worker.is_alive():self._release_lease()

    def _release_lease(self):
        with self.process_lock:
            if self.lease:self.lease.close();self.lease=None
