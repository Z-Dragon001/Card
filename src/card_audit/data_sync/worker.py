from __future__ import annotations

import argparse
import os
import threading
import time

from .engine import SyncEngine
from .models import LoginRequired,SourceError
from .processes import process_birth
from .repository import BusinessRepository
from .source import CrawlerSource
from .store import LeaseLost


def run(db_path,directory,epoch,parent_pid,parent_birth):
    repo=BusinessRepository(db_path);store=repo.store;stop=threading.Event();finished=threading.Event()
    source=None
    def heartbeat():
        while not finished.wait(2):
            try:
                runtime=store.runtime()
                if runtime['epoch']!=epoch or not runtime['desired_running'] or runtime['shutdown_requested'] or process_birth(parent_pid)!=parent_birth:
                    stop.set()
                store.heartbeat(epoch,pid=os.getpid())
            except LeaseLost:stop.set();return
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        store.heartbeat(epoch,'STARTING','正在准备采集浏览器',os.getpid())
        with store.connect() as c:
            store.fence(c,epoch);c.execute('UPDATE sync_runtime SET worker_birth=? WHERE id=1',(process_birth(os.getpid()) or '',))
        source=CrawlerSource(directory,store.settings(),lambda message:store.log('INFO',message,epoch),stop.is_set)
        source.open()
        driver_pid=getattr(getattr(source.ctx.driver,'service',None),'process',None)
        if driver_pid:
            pid=driver_pid.pid
            with store.connect() as c:
                store.fence(c,epoch);c.execute('UPDATE sync_runtime SET driver_pid=?,driver_birth=? WHERE id=1',(pid,process_birth(pid) or ''))
        engine=SyncEngine(store,repo,source,epoch);ready=False
        while not stop.is_set():
            runtime=store.runtime()
            if runtime['epoch']!=epoch:raise LeaseLost('工作代次已更新')
            if runtime['relogin_requested']:
                with store.connect() as c:store.fence(c,epoch);c.execute('UPDATE sync_runtime SET relogin_requested=0 WHERE id=1')
                source.relogin();ready=False
            if source.cooldown_remaining:
                store.heartbeat(epoch,'COOLDOWN','源站触发频控，所有采集任务统一冷却后自动继续')
                stop.wait(min(1,source.cooldown_remaining));continue
            if not ready:
                store.heartbeat(epoch,'WAITING_LOGIN','请在爬虫所在电脑的浏览器中插卡登录；登录后自动继续')
                if not source.login_ready():stop.wait(3);continue
                ready=True;store.log('INFO','登录业务探测成功，开始按持久分区恢复',epoch)
                store.recover(epoch);engine.recover_schedule()
            source.configure(store.settings())
            if engine.last_seed is None or time.time()-engine.last_seed.timestamp()>10:engine.seed_schedule()
            if runtime['reconcile_requested']:
                engine.request_reconcile()
                with store.connect() as c:store.fence(c,epoch);c.execute('UPDATE sync_runtime SET reconcile_requested=0 WHERE id=1')
            store.heartbeat(epoch,'RUNNING','正在同步；列表发现与资料补齐分别推进')
            try:
                if not engine.step():
                    store.heartbeat(epoch,'WAITING','本轮可执行任务已完成，等待下轮或重试时间');stop.wait(1)
            except LoginRequired:ready=False
            except SourceError as error:store.log('ERROR',str(error),epoch);stop.wait(5)
        store.finish(epoch,'STOPPED','进度已保存，下次按日期分区恢复',preserve_desired=bool(store.runtime()['desired_running']))
    except LeaseLost:pass
    except Exception as error:
        try:
            store.log('ERROR',f'同步进程异常：{type(error).__name__}；{str(error)[:300]}',epoch)
            store.finish(epoch,'ERROR','采集进程异常，请检查浏览器或运行环境；任务断点已保留',preserve_desired=True)
        except LeaseLost:pass
    finally:
        if source:source.close()
        finished.set();thread.join(timeout=3)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--epoch',required=True,type=int);parser.add_argument('--parent',required=True,type=int);parser.add_argument('--parent-birth',required=True)
    args=parser.parse_args();run(args.db,args.directory,args.epoch,args.parent,args.parent_birth)


if __name__=='__main__':main()
