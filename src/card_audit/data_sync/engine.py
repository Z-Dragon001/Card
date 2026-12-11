"""One page or component per step; durable work is replayable after interruption."""
from __future__ import annotations

from datetime import date,datetime,timedelta
import hashlib
import json
import time

from .models import (BUSINESSES,STATUSES,HOT_STATUSES,WARM_STATUSES,TERMINAL_STATUSES,CARD_COMPLETED_STATUSES,
    SourceError,FilterMismatch,LoginRequired,today_cn)
from .store import iso,utcnow

CURSOR_KEYS={'page','seen','raw_seen','first_signature','total','verify','replays','signatures','verify_page'}


class SyncEngine:
    def __init__(self,store,repository,source,epoch):
        self.store=store;self.repository=repository;self.source=source;self.epoch=epoch
        self.settings=store.settings();self.steps=0;self.last_seed=None
        self.seeded_settings=self.settings.model_dump_json()

    def interval(self,kind,status=None):
        if kind=='RECENT' and status in TERMINAL_STATUSES:
            return self.settings.terminal_scan_interval_seconds
        return {'HOT':self.settings.hot_interval_seconds,'WARM':self.settings.warm_interval_seconds,
                'RECENT':self.settings.recent_interval_seconds,'BASE':self.settings.history_interval_seconds,
                'CHECK':self.settings.hot_interval_seconds}.get(kind,self.settings.active_detail_interval_seconds)

    def enqueue_partition(self,kind,business,status,day,priority=None,connection=None):
        key=f'{kind}:{business}:{status}:{day}'
        priority=priority if priority is not None else {'HOT':0,'WARM':5,'RECENT':8,'BASE':30}.get(kind,5)
        payload={'scope_kind':kind,'business_type':business,'status':status,'day':day,'partition_id':key}
        def write(c):
            self.store.fence(c,self.epoch)
            c.execute('INSERT OR IGNORE INTO sync_partitions(id,kind,business_type,status,day) VALUES(?,?,?,?,?)',(key,kind,business,status,day))
            # 只负责新分区首次入队；已完成任务的下次到期由 complete(interval) 决定。
            self.store.enqueue(key,'LIST',payload,priority,connection=c)
        if connection is not None:write(connection)
        else:
            with self.store.connect() as c:write(c)

    def seed_schedule(self):
        settings=self.store.settings();changed=settings.model_dump_json()!=self.seeded_settings;self.settings=settings
        if not settings.start_date:return
        if changed:
            with self.store.connect() as c:
                self.store.fence(c,self.epoch)
                for task in c.execute("SELECT * FROM sync_items WHERE state!='RUNNING' AND last_success_at IS NOT NULL").fetchall():
                    payload=json.loads(task['payload_json'])
                    if task['kind']=='LIST':
                        scope_kind=payload.get('scope_kind','BASE')
                        # 历史分区只爬一次；设置变更不得把它重新排队。
                        if scope_kind=='BASE':continue
                        seconds=self.interval(scope_kind,payload.get('status'))
                    else:
                        record=c.execute('SELECT status FROM applications WHERE business_type=? AND application_no=?',(payload['business_type'],payload['application_no'])).fetchone()
                        seconds=settings.final_detail_interval_seconds if record and record[0] in TERMINAL_STATUSES else settings.active_detail_interval_seconds
                    due=datetime.fromisoformat(task['last_success_at'])+timedelta(seconds=seconds)
                    c.execute("UPDATE sync_items SET due_at=?,state='PENDING' WHERE id=?",(iso(due),task['id']))
        # Seed recent/live work every day; only add a bounded number of historical days per tick.
        today=today_cn()
        recent_start=max(settings.start_date,today-timedelta(days=settings.recent_days-1)).isoformat()
        with self.store.connect() as c:
            self.store.fence(c,self.epoch)
            c.execute("UPDATE sync_items SET state='COMPLETE' WHERE kind='LIST' AND state!='RUNNING' AND task_key IN (SELECT id FROM sync_partitions WHERE kind='RECENT' AND (day<? OR day>?))",(recent_start,today.isoformat()))
            for business in settings.business_types:
                for status in settings.statuses:
                    if status in HOT_STATUSES:self.enqueue_partition('HOT',business,status,'',connection=c)
                    elif status in WARM_STATUSES:self.enqueue_partition('WARM',business,status,'',connection=c)
                    for offset in range(settings.recent_days):
                        day=today-timedelta(days=offset)
                        if day>=settings.start_date:self.enqueue_partition('RECENT',business,status,day.isoformat(),connection=c)
            existing={(r[0],r[1],r[2]) for r in c.execute("SELECT day,business_type,status FROM sync_partitions WHERE kind='BASE'")}
            day=today;seeded=0
            while day>=settings.start_date and seeded<7:
                value=day.isoformat()
                if any((value,b,s) not in existing for b in settings.business_types for s in settings.statuses):
                    for business in settings.business_types:
                        for status in settings.statuses:self.enqueue_partition('BASE',business,status,value,connection=c)
                    seeded+=1
                day-=timedelta(days=1)
        self.last_seed=utcnow()
        self.seeded_settings=settings.model_dump_json()
        # Existing Excel facts stay available, but also need live components.
        # Seed in small chunks; all known reference applications can be refreshed
        # even when their original day predates the selected backfill range.
        with self.store.connect() as c:
            self.store.fence(c,self.epoch)
            placeholders=','.join('?' for _ in settings.business_types)
            rows=c.execute(f"SELECT business_type,application_no,status,json_extract(record_json,'$.operator_request_state') AS operator_state FROM applications a WHERE business_type IN ({placeholders}) AND NOT EXISTS (SELECT 1 FROM sync_items t WHERE t.task_key='DETAIL:'||a.business_type||':'||a.application_no) LIMIT 200",settings.business_types).fetchall()
            for row in rows:
                kinds=[('DETAIL',15)]
                if row['operator_state']!='NONE':kinds.append(('OPERATORS',16))
                if row['status'] in CARD_COMPLETED_STATUSES:kinds.append(('FINISH',17))
                kinds.append(('FACE',25))
                for kind,priority in kinds:
                    self.store.enqueue(f'{kind}:{row[0]}:{row[1]}',kind,{'business_type':row[0],'application_no':row[1]},priority,connection=c)

    def step(self):
        self.steps+=1
        slot=self.steps%8
        lane='cold' if slot==0 else 'warm' if slot==4 else 'detail' if slot in (1,3,5,7) else None
        task=self.store.claim(self.epoch,lane=lane)
        if not task and lane:task=self.store.claim(self.epoch)
        if not task:return False
        payload=task['payload'];settings=self.store.settings()
        expired_recent=payload.get('scope_kind')=='RECENT' and payload['day']<max(settings.start_date or today_cn(),today_cn()-timedelta(days=settings.recent_days-1)).isoformat()
        # 退单已归终态：不再按 WARM 周期重扫，残留的旧分区直接结项。
        stale_status=bool(payload.get('status')) and (payload['status'] not in settings.statuses or
            (payload.get('scope_kind')=='WARM' and payload['status'] in TERMINAL_STATUSES))
        if expired_recent or payload['business_type'] not in settings.business_types or stale_status:
            self.store.complete(task['id'],self.epoch);return True
        self.settings=settings
        started=time.monotonic()
        try:
            if task['kind']=='LIST':self._list(task)
            else:self._component(task)
        except LoginRequired:
            self.store.record_metric(task['kind'],(time.monotonic()-started)*1000,error=True,rate_limited=True)
            self.store.fail(task,self.epoch,'登录已失效，等待重新登录',delay=5)
            raise
        except (SourceError,ValueError) as error:
            self.store.record_metric(task['kind'],(time.monotonic()-started)*1000,error=True,rate_limited='频控' in str(error))
            if task['kind']=='CHECK':
                record=self.repository.get_record(payload['business_type'],payload['application_no'])
                if record:
                    day=record.application_time.date().isoformat() if record.application_time else ''
                    for status in self.settings.statuses:self.enqueue_partition('RECHECK',payload['business_type'],status,day,priority=4)
            if task['kind']!='LIST':
                self.repository.apply({'申请单编号':payload['application_no']},payload['business_type'],task['kind'],
                    self.epoch,self.store.next_request(self.epoch),quality='ERROR')
            delay=min(1800,15*2**min(task['attempts'],7))
            if task['attempts']+1>=self.settings.retry_limit:delay=max(900,self.settings.warm_interval_seconds)
            self.store.fail(task,self.epoch,str(error),delay=delay)
        else:
            self.store.record_metric(task['kind'],(time.monotonic()-started)*1000)
        return True

    @staticmethod
    def signature(page):
        facts=[(r.get('申请单编号'),r.get('申请单状态'),r.get('_source_modified_at')) for r in page.rows]
        return hashlib.sha256(json.dumps([page.total,facts],ensure_ascii=False).encode()).hexdigest()

    def _validate(self,page,payload):
        if not page.verified or page.total<0:raise FilterMismatch('查询未验证，保留分区断点')
        if page.total and not page.rows:raise SourceError('分页返回空数据但总数不为零，稍后重放')
        for row in page.rows:
            if not row.get('申请单编号') or row.get('申请单状态')!=payload['status']:
                raise FilterMismatch('源状态筛选未生效，未确认分区完成')
            if row.get('申请单类型') not in (BUSINESSES[payload['business_type']],BUSINESSES[payload['business_type']]+'业务'):
                raise FilterMismatch('源业务筛选未生效')
            if payload['day']:
                from card_audit.normalization import parse_datetime
                moment=parse_datetime(row.get('申请时间'))
                if not moment or moment.date().isoformat()!=payload['day']:raise FilterMismatch('源申请日期筛选未生效')

    def _list(self,task):
        p=dict(task['payload']);page_number=p.get('page',1)
        page=self.source.list_page(p['business_type'],p['status'],p['day'],p.get('verify_page',1) if p.get('verify') else page_number,self.settings.page_size)
        self._validate(page,p);seq=self.store.next_request(self.epoch)
        if p.get('verify'):
            verify_page=p.get('verify_page',1)
            if self.signature(page)!=p['signatures'][verify_page-1]:
                raise SourceError('翻页期间源列表变化，已安排从第一页重放')
            if verify_page<len(p['signatures']):
                p['verify_page']=verify_page+1
                self.store.update_task(task['id'],p,self.epoch)
                return
            with self.store.connect() as c:
                self.store.fence(c,self.epoch)
                if p['scope_kind'] in ('HOT','WARM'):
                    # A disappearing record might have finished or been returned. Confirm it by identity.
                    seen=set(p.get('seen',[]))
                    for row in c.execute('SELECT application_no FROM applications WHERE business_type=? AND status=?',(p['business_type'],p['status'])):
                        if row[0] not in seen:
                            self.store.enqueue(f'CHECK:{p["business_type"]}:{row[0]}','CHECK',
                                {'business_type':p['business_type'],'application_no':row[0]},3,connection=c,refresh=True)
                c.execute("UPDATE sync_partitions SET state='COMPLETE',last_success_at=?,error='',row_count=? WHERE id=?",(iso(),len(set(p.get('seen',[]))),p['partition_id']))
                clean={k:v for k,v in p.items() if k not in CURSOR_KEYS}
                self.store.update_task(task['id'],clean,self.epoch,connection=c)
                # 历史按日分区一次爬完即终态，不再每 history_interval 重扫。
                self.store.complete(task['id'],self.epoch,None if p['scope_kind']=='BASE' else self.interval(p['scope_kind'],p.get('status')),connection=c)
            return
        if page_number>=self.settings.max_pages and p.get('raw_seen',0)+len(page.rows)<page.total:
            raise SourceError('达到分页上限，当前范围未完成；请提高分页上限或缩小范围')
        with self.store.connect() as c:
            self.store.fence(c,self.epoch)
            for row in page.rows:self.repository.apply(row,p['business_type'],'LIST',self.epoch,seq,connection=c)
            p['seen']=list(dict.fromkeys([*p.get('seen',[]),*[r['申请单编号'] for r in page.rows]]))
            p['raw_seen']=p.get('raw_seen',0)+len(page.rows)
            p.setdefault('signatures',[]).append(self.signature(page))
            if page_number==1:p['first_signature']=self.signature(page);p['total']=page.total
            elif p['total']!=page.total:raise SourceError('源分页总数变化，稍后从第一页重放')
            if p['raw_seen']>page.total:raise SourceError('源分页行数超出总数，稍后重放')
            if p['raw_seen']==page.total:p['verify']=True
            else:
                if not page.rows:raise SourceError('分页中断，尚未完整读取')
                p['page']=page_number+1
            c.execute("UPDATE sync_partitions SET state='RUNNING',error='' WHERE id=?",(p['partition_id'],))
            self.store.update_task(task['id'],p,self.epoch,connection=c)

    def _component(self,task):
        p=task['payload'];record=self.repository.get_record(p['business_type'],p['application_no'])
        if not record:self.store.complete(task['id'],self.epoch);return
        if task['kind']=='CHECK':result=self.source.lookup(record)
        else:result=self.source.component(task['kind'],record)
        if result.quality not in ('COMPLETE','NOT_APPLICABLE'):raise SourceError('该组件资料尚未完整取得，保留原有资料并重试')
        seq=self.store.next_request(self.epoch)
        with self.store.connect() as c:
            self.repository.apply(result.fields,p['business_type'],task['kind'],self.epoch,seq,quality=result.quality,connection=c)
            if task['kind']=='CHECK':
                status=result.fields.get('申请单状态')
                # 只有已处理/强制办结存在办结资料；退单不能排 FINISH，否则会永久重试。
                if status in CARD_COMPLETED_STATUSES:
                    self.store.enqueue(f'FINISH:{p["business_type"]}:{p["application_no"]}','FINISH',p,17,connection=c,refresh=True)
                interval=self.settings.final_detail_interval_seconds if status in TERMINAL_STATUSES else self.settings.hot_interval_seconds if status in HOT_STATUSES else self.settings.warm_interval_seconds
            elif task['kind']=='FINISH':
                # 办结资料是终态快照，成功取得后不再按天重取；失败仍走重试。
                interval=None
            elif task['kind']=='FACE':
                # 人脸明细不参与审核质量规则：终态只取一次，活跃申请按较长周期复核。
                interval=None if record.application_status in TERMINAL_STATUSES else self.settings.face_refresh_interval_seconds
            else:interval=self.settings.final_detail_interval_seconds if record.application_status in TERMINAL_STATUSES else self.settings.active_detail_interval_seconds
            self.store.complete(task['id'],self.epoch,interval,connection=c)

    def request_reconcile(self):
        self.seed_schedule()
        with self.store.connect() as c:
            self.store.fence(c,self.epoch)
            c.execute("UPDATE sync_items SET due_at=? WHERE kind='LIST' AND state='PENDING'",(iso(),))

    def recover_schedule(self):
        self.seed_schedule()
        if not self.settings.start_date:return
        today=today_cn()
        with self.store.connect() as c:
            self.store.fence(c,self.epoch)
            for business in self.settings.business_types:
                row=c.execute("SELECT MAX(day) FROM sync_partitions WHERE kind='BASE' AND business_type=? AND last_success_at IS NOT NULL",(business,)).fetchone()
                boundary=date.fromisoformat(row[0]) if row and row[0] else today
                boundary=max(self.settings.start_date,boundary-timedelta(days=self.settings.resume_overlap_days))
                c.execute("UPDATE sync_items SET due_at=? WHERE kind='LIST' AND state='PENDING' AND task_key IN (SELECT id FROM sync_partitions WHERE business_type=? AND (day='' OR day>=?))",(iso(),business,boundary.isoformat()))
            for record in c.execute("SELECT business_type,application_no FROM applications WHERE status NOT IN ('已处理','强制办结')"):
                if record[0] in self.settings.business_types:
                    self.store.enqueue(f'CHECK:{record[0]}:{record[1]}','CHECK',{'business_type':record[0],'application_no':record[1]},3,connection=c,refresh=True)
