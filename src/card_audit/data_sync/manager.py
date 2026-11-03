from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

from .processes import process_birth,terminate_identity
from .store import SyncStore,LeaseLost,iso,utcnow


class SyncManager:
    def __init__(self,db_path,directory):
        self.store=SyncStore(db_path);self.directory=Path(directory).resolve()
        self.process=None;self.lock=threading.RLock();self.closed=threading.Event()
        self.monitor=None;self.stop_started=None;self.restarts=0

    def _preflight(self):
        if not (self.directory/'spider_core.py').is_file():raise ValueError('爬虫核心不存在，请检查 spider 文件夹')
        missing=[name for name in ('selenium','pandas') if importlib.util.find_spec(name) is None]
        if missing:raise ValueError('缺少爬虫运行依赖，请在项目目录执行 uv sync --extra spider')
        if not process_birth(os.getpid()):raise ValueError('无法确认当前服务进程身份，请检查运行环境')

    def _spawn(self,epoch):
        command=[sys.executable,'-m','card_audit.data_sync.worker','--db',str(self.store.db_path),'--directory',str(self.directory),
                 '--epoch',str(epoch),'--parent',str(os.getpid()),'--parent-birth',process_birth(os.getpid()) or '']
        env=dict(os.environ);env['PYTHONUTF8']='1';env['PYTHONIOENCODING']='utf-8'
        self.process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,env=env)

    def _ensure_monitor(self):
        if not self.monitor or not self.monitor.is_alive():
            self.monitor=threading.Thread(target=self._monitor,daemon=True);self.monitor.start()

    def start(self,recovering=False):
        with self.lock:
            if not recovering:self.restarts=0
            settings=self.store.settings()
            if not settings.start_date:raise ValueError('请先在设置中填写首次历史起始日期并保存')
            runtime=self.store.runtime()
            age=(utcnow()-__import__('datetime').datetime.fromisoformat(runtime['heartbeat'])).total_seconds() if runtime['heartbeat'] else 1e9
            if runtime['desired_running'] and runtime['state'] not in ('STOPPED','ERROR','INTERRUPTED') and age<45:
                self._ensure_monitor();return runtime
            self._preflight();epoch=self.store.acquire(str(uuid.uuid4()),parent_pid=os.getpid(),parent_birth=process_birth(os.getpid()) or '')
            try:self._spawn(epoch)
            except Exception:
                self.store.finish(epoch,'ERROR','工作进程启动失败，请检查运行环境');raise
            self.stop_started=None
            self.store.log('INFO','启动同步：按配置范围发现活跃申请，按申请日补齐历史',epoch)
            self._ensure_monitor()
            return self.store.runtime()

    def resume(self):
        runtime=self.store.runtime()
        if runtime['desired_running'] and self.store.settings().auto_resume:
            parent=process_birth(runtime['parent_pid'])
            if runtime['shutdown_requested'] and (not parent or (runtime['parent_birth'] and runtime['parent_birth']!=parent)):
                # A previous service requested a graceful shutdown, then exited.
                # Manual stop is distinguished by desired_running=0.
                with self.store.connect() as c:
                    c.execute('UPDATE sync_runtime SET shutdown_requested=0 WHERE id=1 AND epoch=? AND desired_running=1',(runtime['epoch'],))
            # An old process is allowed to relinquish its lease; never seize a fresh live writer.
            try:self.start(recovering=True)
            except ValueError as error:self.store.log('ERROR',str(error))

    def stop(self,preserve_desired=False):
        with self.lock:
            runtime=self.store.runtime();self.store.request_stop(preserve_desired)
            self.stop_started=time.monotonic()
            if self.process is None:
                self.store.finish(runtime['epoch'],'STOPPED','同步已停止，断点已保留',preserve_desired=preserve_desired)
            self.store.log('INFO','停止同步，保留已提交数据和未完成任务',runtime['epoch'])
            return self.store.runtime()

    def _force_owned_stop(self):
        row=self.store.runtime()
        if row['parent_pid']!=os.getpid():return
        terminate_identity(row['driver_pid'],row['driver_birth'],tree=True)
        terminate_identity(row['pid'],row['worker_birth'])
        if self.process and self.process.poll() is None:
            self.process.terminate()

    def _monitor(self):
        while not self.closed.wait(2):
            self._supervise_once()

    def _supervise_once(self):
        with self.lock:
            row=self.store.runtime()
            if self.stop_started and time.monotonic()-self.stop_started>30:
                self._force_owned_stop();self.stop_started=None
                try:self.store.finish(row['epoch'],'STOPPED','已停止无响应进程，未完成任务将在下次启动时重放',preserve_desired=bool(row['desired_running']))
                except LeaseLost:pass
                row=self.store.runtime()
            died=self.process is not None and self.process.poll() is not None
            if died:self.process=None
            if self.process is not None or not row['desired_running'] or row['shutdown_requested'] or not self.store.settings().auto_resume or self.restarts>=3:return
            from datetime import datetime
            stale=not row['heartbeat'] or (utcnow()-datetime.fromisoformat(row['heartbeat'])).total_seconds()>=45
            if not died and not stale and row['state'] not in ('STOPPED','ERROR','INTERRUPTED'):return
            self.restarts+=1
            try:
                if died:self.store.finish(row['epoch'],'INTERRUPTED','工作进程中断，准备恢复',preserve_desired=True)
                self.start(recovering=True)
            except (ValueError,OSError) as error:self.store.log('ERROR',str(error))

    def command(self,kind):
        runtime=self.store.runtime()
        if not runtime['desired_running']:raise ValueError('请先启动同步')
        column={'reconcile':'reconcile_requested','relogin':'relogin_requested'}[kind]
        with self.store.connect() as c:c.execute(f'UPDATE sync_runtime SET {column}=1 WHERE id=1')
        self.store.log('INFO','已请求立即对齐' if kind=='reconcile' else '已请求重新登录',runtime['epoch'])
        return self.store.runtime()

    def retry(self):
        with self.store.connect() as c:
            c.execute("UPDATE sync_items SET due_at=?,attempts=0 WHERE state='PENDING' AND error!=''",(iso(),))
        self.store.log('INFO','失败任务已加入优先重试队列')
        return self.store.status()

    def shutdown(self):
        self.closed.set()
        if self.process:
            self.stop(preserve_desired=True)
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:self._force_owned_stop()
        if self.monitor:self.monitor.join(timeout=3)
