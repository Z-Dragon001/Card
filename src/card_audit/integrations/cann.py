"""Ascend discovery and child-process environment; never modify the host SDK."""
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from .library import host_platform


def toolkit_info():
    roots=[]
    for name in ('ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME'):
        if os.environ.get(name):roots.append(Path(os.environ[name]))
    roots.extend(Path(p) for p in ('/usr/local/Ascend/ascend-toolkit/latest',
        '/usr/local/Ascend/ascend-toolkit','/usr/local/Ascend/cann'))
    for root in roots:
        script=next((p for p in (root/'set_env.sh',root.parent/'set_env.sh') if p.is_file()),None)
        if not script:continue
        version='未知'
        candidates=[root/'version.info',root/'version.cfg',root/'ascend_toolkit_install.info',
                    *root.glob('*-linux/ascend_toolkit_install.info')]
        for file in candidates:
            if not file.is_file():continue
            match=re.search(r'^\s*(?:version|Version)\s*[=:]\s*([^\s]+)',file.read_text(errors='replace')[:65536],re.M)
            if match:version=match[1];break
        return dict(ready=True,version=version,env_script=str(script),root=str(root))
    return dict(ready=False,version='',env_script='',message='未找到 CANN Toolkit 的 set_env.sh；请由服务器管理员准备 CANN 环境')


def require_linux():
    if host_platform()['system']!='Linux':raise ValueError('昇腾 CANN 运行组件仅支持 Linux')


def detect_npus():
    toolkit=toolkit_info() if host_platform()['system']=='Linux' else dict(ready=False,version='')
    result=dict(status='unavailable',devices=[],toolkit=toolkit,message='昇腾 NPU 检测仅支持 Linux')
    if host_platform()['system']!='Linux':return result
    binary=shutil.which('npu-smi')
    if not binary:
        binary=next((str(p) for p in (Path('/usr/local/bin/npu-smi'),Path('/usr/local/Ascend/driver/tools/npu-smi')) if p.is_file()),None)
    if not binary:
        result.update(status='unknown',message='未找到 npu-smi；请检查昇腾驱动及服务用户的环境')
        return result
    def query(*args):
        response=subprocess.run([binary,'info',*args],capture_output=True,text=True,timeout=10)
        if response.returncode:raise ValueError('npu-smi 查询失败')
        return response.stdout
    try:
        mapping=query('-m')
        for line in mapping.splitlines():
            match=re.match(r'^\s*\|?\s*(\d+)\s+(\d+)\s+(\d+)\s+((?:Ascend\s*)?\d\S*)',line)
            if not match:continue
            card,chip,index=map(int,match.group(1,2,3))
            device=dict(index=index,npu_id=card,chip_id=chip,name=match[4].strip(),backend='cann',
                        total_bytes=None,available_bytes=None)
            try:
                memory=query('-t','memory','-i',str(card),'-c',str(chip))
                usages=query('-t','usages','-i',str(card),'-c',str(chip))
                # Prefer HBM; some inference devices expose DDR instead.
                for kind in ('HBM','DDR','Memory'):
                    capacity=re.search(r'\b'+kind+r'\s+(?:Total\s+)?Capacity\s*\(MB\)\s*:\s*(\d+)',memory,re.I)
                    usage=re.search(r'\b'+kind+r'\s+Usage\s+Rate\s*\(%\)\s*:\s*([\d.]+)',usages,re.I)
                    if capacity and int(capacity[1])>0:
                        total=int(capacity[1])*1024**2;device['total_bytes']=total
                        if usage and 0<=float(usage[1])<=100:
                            device['available_bytes']=int(total*(100-math.ceil(float(usage[1])))/100)
                        break
            except (OSError,ValueError,subprocess.SubprocessError):pass
            result['devices'].append(device)
        if not result['devices']:
            result.update(status='unknown',message='无法识别 npu-smi 设备映射；请检查驱动、设备权限及 npu-smi info -m 输出')
        elif not toolkit['ready']:
            result.update(status='unknown',message=toolkit['message'])
        elif any(d['available_bytes'] is None for d in result['devices']):
            result.update(status='unknown',message='已发现昇腾 NPU，但部分设备内存查询失败；请检查服务用户权限')
        else:result.update(status='available',message='已检测到昇腾 NPU；部署时仍需验证运行组件与模型')
    except (OSError,ValueError,subprocess.SubprocessError):
        result.update(status='unknown',message='昇腾设备查询失败；请检查驱动、服务用户设备权限及 npu-smi')
    return result


def runtime_environment(root):
    require_linux()
    toolkit=toolkit_info()
    if not toolkit['ready']:raise ValueError(toolkit['message'])
    # Pass the discovered script as a positional argument, never shell interpolation.
    result=subprocess.run(['/bin/bash','--noprofile','--norc','-c',
        'set -e; source "$1" >&2; env -0','card-audit-cann',toolkit['env_script']],
        capture_output=True,timeout=20,env=dict(os.environ))
    if result.returncode:raise ValueError('CANN 环境加载失败，请检查 Toolkit 安装与服务用户权限')
    env={}
    for entry in result.stdout.split(b'\0'):
        key,sep,value=entry.partition(b'=')
        if sep:env[os.fsdecode(key)]=os.fsdecode(value)
    if not env.get('PATH'):raise ValueError('CANN 环境加载未返回有效 PATH')
    # Service HOME itself is read-only. SDK caches/logs stay in the owned runtime.
    home=Path(root)/'home';home.mkdir(parents=True,exist_ok=True)
    env.update(HOME=str(home),XDG_CACHE_HOME=str(home/'.cache'),ASCEND_WORK_PATH=str(home/'ascend'))
    for key in list(env):
        if key.startswith('LLAMA_ARG_') or key in {'ASCEND_RT_VISIBLE_DEVICES','ASCEND_DEVICE_ID'}:env.pop(key)
    return env


def executable(root,installed=None):
    require_linux()
    root=Path(root).resolve()
    relative=(installed or {}).get('file')
    if relative:
        platform=(installed or {}).get('platform',{})
        current=host_platform()
        if platform.get('system')!=current['system'] or platform.get('arch')!=current['arch']:
            raise ValueError('CANN 组件架构不匹配，请重新安装')
        candidate=(root/relative).resolve()
    else:candidate=(root/'bin/llama-server').resolve()
    if not candidate.is_relative_to(root) or candidate.name!='llama-server' or not candidate.is_file():
        raise ValueError('请先安装昇腾 CANN 运行组件')
    if os.name=='posix' and not os.access(candidate,os.X_OK):raise ValueError('CANN 运行组件缺少执行权限')
    return candidate


def library_environment(env,binary):
    env=dict(env);binary=Path(binary)
    env['LD_LIBRARY_PATH']=os.pathsep.join([str(binary.parent),str(binary.parent.parent/'lib'),env.get('LD_LIBRARY_PATH','')]).rstrip(os.pathsep)
    return env


def validate_model(info,check,index):
    device=next((d for d in check.get('npu',{}).get('devices',[]) if d['index']==index),{})
    file_type=info.get('file_type')
    if file_type not in {0,1,2,7,32}:
        raise ValueError('CANN 首版支持 F32、F16、Q4_0、Q8_0、BF16；请选择对应 GGUF，其他量化格式尚未验证')
    if '310P' in device.get('name','').upper() and file_type not in {0,1}:
        raise ValueError('昇腾 310P 请使用 F16/F32 GGUF，当前 CANN 后端不支持其量化矩阵运算')


def verify_offload(path,index,*,available_devices=(),command=(),pid=None,before=None,after=None):
    """Collect evidence; a missing vendor log format is not an inference failure."""
    device='CANN'+str(index)
    report=dict(status='warning',requested_device=device,requested_gpu_layers=None,
                observed_offloaded_layers=None,pid=pid,evidence=[],memory_delta_bytes=None,
                warning='模型生成验证通过，但未从运行器日志确认 NPU 权重加载；请用 npu-smi 核对本进程及 HBM 占用。')
    def evidence(kind,detail):report['evidence'].append(dict(kind=kind,detail=detail))
    for line in available_devices:
        if re.match(r'^\s*'+device+r'\s*:',line):evidence('device_probe','运行器可见设备：'+line[:400])
    try:
        selected=command[command.index('--device')+1]
        layers=int(command[command.index('--n-gpu-layers')+1])
        if selected==device:
            report['requested_gpu_layers']=layers
            evidence('launch_request',f'本应用子进程 PID {pid}：--device {device}，请求卸载 {layers} 层（参数，不代表实测层数）')
    except (ValueError,IndexError):pass
    try:
        with Path(path).open('rb') as stream:
            data=stream.read(2*1024**2)
            if stream.seek(0,os.SEEK_END)>len(data):
                stream.seek(max(len(data),stream.tell()-128*1024));data+=b'\n'+stream.read()
        # Application requests must never be mistaken for native allocation proof.
        lines=[line for line in data.decode('utf-8',errors='replace').splitlines() if not line.startswith('card_audit.')]
    except OSError:lines=[]
    log='\n'.join(lines);device_pattern=r'\b'+device+r'\b'
    native=[]
    for line in lines:
        if not re.search(device_pattern,line):continue
        if re.search(r'assigned to (?:device\s+)?'+device_pattern,line,re.I):native.append(line)
        buffer=re.search(r'\bmodel buffer size\s*=\s*(\d+(?:\.\d+)?)\s*(?:MiB|GiB|KiB|bytes)',line,re.I)
        if buffer and float(buffer[1])>0:native.append(line)
    counts=re.findall(r'offloaded\s+(\d+)\s*/\s*(\d+)\s+layers',log,re.I)
    # A generic total can be attributed only when the selected device is the sole
    # CANN device in native logs. Other devices/probe listings do not prove this one.
    if set(re.findall(r'\bCANN\d+\b',log))=={device}:
        positive=[int(done) for done,total in counts if 0<int(done)<=int(total)]
        if positive:
            report['observed_offloaded_layers']=max(positive)
            native.extend(line for line in lines if re.search(r'offloaded\s+\d+\s*/\s*\d+\s+layers',line,re.I))
    if native:
        report.update(status='confirmed',warning='')
        for line in dict.fromkeys(native):
            evidence('runtime_log','运行器日志：'+line[:400])
            if len(report['evidence'])>=10:break
    def memory(check):
        return next((d for d in (check or {}).get('devices',[]) if d.get('index')==index),{})
    old,new=memory(before),memory(after)
    if (old.get('total_bytes')==new.get('total_bytes') and
            old.get('npu_id')==new.get('npu_id') and old.get('chip_id')==new.get('chip_id') and
            isinstance(old.get('available_bytes'),int) and isinstance(new.get('available_bytes'),int)):
        delta=old['available_bytes']-new['available_bytes'];report['memory_delta_bytes']=delta
        evidence('device_memory',f'{device} 设备内存占用变化 {delta/1024**2:+.0f} MiB（设备级估算，可能包含其他进程，不代表本进程专属占用）')
    return report
