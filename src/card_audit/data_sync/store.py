from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
import uuid

from .models import SyncSettings, TERMINAL_STATUSES


def utcnow():
    return datetime.now(UTC)


def iso(value=None):
    return (value or utcnow()).isoformat()


def redact(message):
    value=re.sub(r'(?<![A-Za-z0-9])(?:\d{17}[\dXx]|\d{15}|1[3-9]\d{9})(?![A-Za-z0-9])','[已隐藏]',str(message))
    value=re.sub(r'(?i)(cookie|token|password|pin|authorization)\s*[:=]\s*[^\s,;]+',r'\1=[已隐藏]',value)
    return value[:1500]


class LeaseLost(RuntimeError):
    pass


class SyncStore:
    def __init__(self,db_path):
        self.db_path=Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS sync_settings(id INTEGER PRIMARY KEY CHECK(id=1),settings_json TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,live_enabled INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sync_runtime(id INTEGER PRIMARY KEY CHECK(id=1),epoch INTEGER NOT NULL DEFAULT 0,
                    owner TEXT NOT NULL DEFAULT '',pid INTEGER,parent_pid INTEGER,heartbeat TEXT,
                    desired_running INTEGER NOT NULL DEFAULT 0,shutdown_requested INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'STOPPED',message TEXT NOT NULL DEFAULT '',run_id TEXT NOT NULL DEFAULT '');
                INSERT OR IGNORE INTO sync_runtime(id) VALUES(1);
                CREATE TABLE IF NOT EXISTS sync_runs(id TEXT PRIMARY KEY,epoch INTEGER NOT NULL,started_at TEXT NOT NULL,
                    finished_at TEXT,state TEXT NOT NULL,message TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS sync_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT NOT NULL,
                    level TEXT NOT NULL,message TEXT NOT NULL,epoch INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sync_partitions(id TEXT PRIMARY KEY,kind TEXT NOT NULL,business_type TEXT NOT NULL,
                    status TEXT NOT NULL,day TEXT NOT NULL DEFAULT '',state TEXT NOT NULL DEFAULT 'QUEUED',
                    last_success_at TEXT,error TEXT NOT NULL DEFAULT '',row_count INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS idx_sync_partition_scope ON sync_partitions(business_type,status,day);
                CREATE TABLE IF NOT EXISTS sync_items(id INTEGER PRIMARY KEY AUTOINCREMENT,task_key TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,payload_json TEXT NOT NULL,priority INTEGER NOT NULL,state TEXT NOT NULL DEFAULT 'PENDING',
                    due_at TEXT NOT NULL,last_success_at TEXT,attempts INTEGER NOT NULL DEFAULT 0,epoch INTEGER,
                    error TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS idx_sync_due ON sync_items(state,due_at,priority);
                CREATE TABLE IF NOT EXISTS sync_metrics(bucket TEXT NOT NULL,kind TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,errors INTEGER NOT NULL DEFAULT 0,
                    total_ms INTEGER NOT NULL DEFAULT 0,rate_limited INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(bucket,kind));
                CREATE TABLE IF NOT EXISTS business_state(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL DEFAULT 0,
                    reference_revision INTEGER NOT NULL DEFAULT 0,updated_at TEXT);
                INSERT OR IGNORE INTO business_state(id) VALUES(1);
            ''')
            c.execute('INSERT OR IGNORE INTO sync_settings(id,settings_json) VALUES(1,?)',
                      (SyncSettings().model_dump_json(),))
            if 'request_seq' not in {row[1] for row in c.execute('PRAGMA table_info(sync_runtime)')}:
                c.execute('ALTER TABLE sync_runtime ADD COLUMN request_seq INTEGER NOT NULL DEFAULT 0')
            columns={row[1] for row in c.execute('PRAGMA table_info(sync_runtime)')}
            for name,definition in {'relogin_requested':'INTEGER NOT NULL DEFAULT 0','reconcile_requested':'INTEGER NOT NULL DEFAULT 0',
                                    'worker_birth':"TEXT NOT NULL DEFAULT ''",'parent_birth':"TEXT NOT NULL DEFAULT ''",'driver_pid':'INTEGER','driver_birth':"TEXT NOT NULL DEFAULT ''"}.items():
                if name not in columns:c.execute(f'ALTER TABLE sync_runtime ADD COLUMN {name} {definition}')

    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.db_path,timeout=30)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA synchronous=FULL')
        try:
            with c:yield c
        finally:c.close()

    def settings(self):
        with self.connect() as c:
            return SyncSettings.model_validate_json(c.execute('SELECT settings_json FROM sync_settings WHERE id=1').fetchone()[0])

    def save_settings(self,settings):
        settings=SyncSettings.model_validate(settings.model_dump(mode='json') if isinstance(settings,SyncSettings) else settings)
        with self.connect() as c:
            c.execute('UPDATE sync_settings SET settings_json=?,revision=revision+1 WHERE id=1',(settings.model_dump_json(),))
        return settings

    def application_counts(self):
        placeholders=','.join('?' for _ in TERMINAL_STATUSES)
        with self.connect() as c:
            row=c.execute(f"SELECT COUNT(*),SUM(CASE WHEN status IN ({placeholders}) THEN 1 ELSE 0 END) FROM applications",TERMINAL_STATUSES).fetchone()
        return {'total':int(row[0] or 0),'terminal':int(row[1] or 0)}

    def record_metric(self,kind,duration_ms,error=False,rate_limited=False):
        bucket=utcnow().replace(second=0,microsecond=0).isoformat()
        with self.connect() as c:
            c.execute('''INSERT INTO sync_metrics(bucket,kind,requests,errors,total_ms,rate_limited)
                VALUES(?,?,1,?,?,?)
                ON CONFLICT(bucket,kind) DO UPDATE SET requests=requests+1,errors=errors+excluded.errors,
                    total_ms=total_ms+excluded.total_ms,rate_limited=rate_limited+excluded.rate_limited''',
                (bucket,kind,int(bool(error)),max(0,int(duration_ms)),int(bool(rate_limited))))

    def metrics(self,minutes=60):
        since=utcnow()-timedelta(minutes=max(1,min(1440,int(minutes))))
        with self.connect() as c:
            rows=[dict(row) for row in c.execute("SELECT * FROM sync_metrics WHERE bucket>=? ORDER BY bucket,kind",(since.isoformat(),))]
        return {'since':since.isoformat(),'buckets':rows}

    def live_enabled(self):
        with self.connect() as c:return bool(c.execute('SELECT live_enabled FROM sync_settings WHERE id=1').fetchone()[0])

    def enable_live(self):
        with self.connect() as c:c.execute('UPDATE sync_settings SET live_enabled=1 WHERE id=1')

    def runtime(self):
        with self.connect() as c:return dict(c.execute('SELECT * FROM sync_runtime WHERE id=1').fetchone())

    def acquire(self,owner,now=None,parent_pid=None,parent_birth=''):
        now=now or utcnow()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT * FROM sync_runtime WHERE id=1').fetchone()
            active=row['owner'] and row['state'] not in ('STOPPED','ERROR','INTERRUPTED') and row['heartbeat'] and datetime.fromisoformat(row['heartbeat'])>now-timedelta(seconds=45)
            if active:raise ValueError('同步进程正在运行，请等待或停止当前任务')
            epoch=row['epoch']+1;run_id=str(uuid.uuid4())
            c.execute("UPDATE sync_runs SET finished_at=?,state='INTERRUPTED',message='上次进程已中断，按日期分区恢复' WHERE finished_at IS NULL",(iso(now),))
            c.execute("UPDATE sync_runtime SET epoch=?,owner=?,pid=NULL,parent_pid=?,heartbeat=?,desired_running=1,shutdown_requested=0,state='STARTING',message='正在启动同步进程',run_id=? WHERE id=1",
                      (epoch,owner,parent_pid,iso(now),run_id))
            c.execute("UPDATE sync_runtime SET parent_birth=?,worker_birth='',driver_pid=NULL,driver_birth='' WHERE id=1",(parent_birth,))
            c.execute('INSERT INTO sync_runs(id,epoch,started_at,state) VALUES(?,?,?,?)',(run_id,epoch,iso(now),'STARTING'))
            c.execute('UPDATE sync_settings SET live_enabled=1 WHERE id=1')
            self._recover(c)
        return epoch

    @staticmethod
    def fence(c,epoch):
        # sqlite SELECT does not open a transaction. Hold the writer lock before
        # checking the lease so acquire() cannot overtake this write afterwards.
        if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT epoch FROM sync_runtime WHERE id=1').fetchone()
        if not row or row[0]!=epoch:raise LeaseLost('同步进程代次已失效')

    def heartbeat(self,epoch,state=None,message=None,pid=None):
        with self.connect() as c:
            self.fence(c,epoch)
            c.execute('UPDATE sync_runtime SET heartbeat=?,state=COALESCE(?,state),message=COALESCE(?,message),pid=COALESCE(?,pid) WHERE id=1',
                      (iso(),state,redact(message) if message is not None else None,pid))

    def next_request(self,epoch):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');self.fence(c,epoch)
            c.execute('UPDATE sync_runtime SET request_seq=request_seq+1 WHERE id=1')
            return c.execute('SELECT request_seq FROM sync_runtime WHERE id=1').fetchone()[0]

    def request_stop(self,preserve_desired=False):
        with self.connect() as c:
            c.execute("UPDATE sync_runtime SET desired_running=CASE WHEN ? THEN desired_running ELSE 0 END,shutdown_requested=1,state=CASE WHEN pid IS NULL THEN 'STOPPED' ELSE 'STOPPING' END,message='已请求停止，正在保存进度' WHERE id=1",(int(preserve_desired),))

    def finish(self,epoch,state='STOPPED',message='',preserve_desired=False):
        with self.connect() as c:
            self.fence(c,epoch)
            c.execute('UPDATE sync_runtime SET state=?,message=?,pid=NULL,heartbeat=?,desired_running=CASE WHEN ? THEN desired_running ELSE 0 END WHERE id=1',
                      (state,redact(message),iso(),int(preserve_desired)))
            c.execute('UPDATE sync_runs SET state=?,message=?,finished_at=? WHERE epoch=?',(state,redact(message),iso(),epoch))

    @staticmethod
    def _recover(c):
        for row in c.execute("SELECT id,kind,payload_json FROM sync_items WHERE state='RUNNING' OR (kind='LIST' AND state='PENDING')").fetchall():
            payload=json.loads(row['payload_json'])
            if row['kind']=='LIST':
                for key in ('page','seen','raw_seen','first_signature','total','verify','replays','signatures','verify_page'):payload.pop(key,None)
            c.execute("UPDATE sync_items SET state='PENDING',payload_json=?,epoch=NULL WHERE id=?",(json.dumps(payload,ensure_ascii=False),row['id']))
        c.execute("UPDATE sync_partitions SET state='QUEUED' WHERE state='RUNNING'")

    def recover(self,epoch):
        with self.connect() as c:self.fence(c,epoch);self._recover(c)

    def enqueue(self,key,kind,payload,priority=50,due=None,connection=None,refresh=False):
        def write(c):
            c.execute("INSERT OR IGNORE INTO sync_items(task_key,kind,payload_json,priority,due_at) VALUES(?,?,?,?,?)",
                      (key,kind,json.dumps(payload,ensure_ascii=False),priority,iso(due)))
            if refresh:
                c.execute("UPDATE sync_items SET state='PENDING',due_at=MIN(due_at,?),priority=MIN(priority,?) WHERE task_key=? AND state!='RUNNING'",(iso(due),priority,key))
        if connection is not None:write(connection)
        else:
            with self.connect() as c:write(c)

    def claim(self,epoch,now=None,cold=False,lane=None):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE');self.fence(c,epoch)
            condition={'detail':" AND kind NOT IN ('LIST','CHECK')",'cold':" AND kind='LIST' AND priority>=20",'warm':" AND kind='LIST' AND priority>=5 AND priority<15"}.get(lane,'')
            row=c.execute("SELECT * FROM sync_items WHERE state='PENDING' AND due_at<=?"+condition+" ORDER BY "+('priority DESC,' if cold else 'priority,')+'due_at,id LIMIT 1',(iso(now),)).fetchone()
            if not row:return None
            c.execute("UPDATE sync_items SET state='RUNNING',epoch=? WHERE id=?",(epoch,row['id']))
            result=dict(row);result['payload']=json.loads(result.pop('payload_json'));return result

    def update_task(self,task_id,payload,epoch,connection=None):
        def write(c):
            self.fence(c,epoch)
            c.execute("UPDATE sync_items SET payload_json=?,state='PENDING',due_at=? WHERE id=?",(json.dumps(payload,ensure_ascii=False),iso(),task_id))
        if connection is not None:write(connection)
        else:
            with self.connect() as c:write(c)

    def complete(self,task_id,epoch,interval=None,connection=None):
        def write(c):
            self.fence(c,epoch)
            c.execute("UPDATE sync_items SET state=?,last_success_at=?,due_at=?,attempts=0,error='' WHERE id=?",
                      ('PENDING' if interval is not None else 'COMPLETE',iso(),iso(utcnow()+timedelta(seconds=interval or 0)),task_id))
        if connection is not None:write(connection)
        else:
            with self.connect() as c:write(c)

    def fail(self,task,epoch,error,delay=30):
        payload=dict(task['payload'])
        if task['kind']=='LIST':
            payload={k:v for k,v in payload.items() if k not in ('page','seen','raw_seen','first_signature','total','verify','replays','signatures','verify_page')}
        with self.connect() as c:
            self.fence(c,epoch)
            c.execute("UPDATE sync_items SET state='PENDING',payload_json=?,due_at=?,attempts=attempts+1,error=? WHERE id=?",
                      (json.dumps(payload,ensure_ascii=False),iso(utcnow()+timedelta(seconds=delay)),redact(error),task['id']))
            if payload.get('partition_id'):
                c.execute("UPDATE sync_partitions SET state='RETRY',error=? WHERE id=?",(redact(error),payload['partition_id']))
        self.log('ERROR',error,epoch)

    def log(self,level,message,epoch=0):
        with self.connect() as c:
            c.execute('INSERT INTO sync_logs(created_at,level,message,epoch) VALUES(?,?,?,?)',(iso(),level,redact(message),epoch))
            c.execute('DELETE FROM sync_logs WHERE id<(SELECT COALESCE(MAX(id),0)-10000 FROM sync_logs)')

    def logs(self,page=1,page_size=30,level=''):
        return self.list_rows('sync_logs',page,page_size,'level=?' if level else '',[level] if level else [],'id DESC')

    def list_rows(self,table,page=1,page_size=30,where='',params=(),order='started_at DESC'):
        if table not in {'sync_logs','sync_runs','application_status_history','sync_items'}:raise ValueError('无效记录类型')
        with self.connect() as c:
            suffix=' WHERE '+where if where else ''
            total=c.execute('SELECT COUNT(*) FROM '+table+suffix,params).fetchone()[0]
            rows=c.execute('SELECT * FROM '+table+suffix+' ORDER BY '+order+' LIMIT ? OFFSET ?',[*params,page_size,(page-1)*page_size]).fetchall()
        return {'items':[dict(row) for row in rows],'total':total,'page':page,'page_size':page_size}

    def status(self):
        from .models import BUSINESSES,STATUSES,today_cn
        settings=self.settings();runtime=self.runtime()
        if runtime['desired_running'] and runtime['heartbeat'] and datetime.fromisoformat(runtime['heartbeat'])<utcnow()-timedelta(seconds=45):
            runtime['state']='INTERRUPTED';runtime['message']='同步心跳已中断，等待恢复；未完成范围不会标记为成功'
        with self.connect() as c:
            state=dict(c.execute('SELECT * FROM business_state WHERE id=1').fetchone())
            counts={row[0]:row[1] for row in c.execute('SELECT state,COUNT(*) FROM sync_items GROUP BY state')}
            pending=c.execute("SELECT COUNT(*) FROM sync_items WHERE state='PENDING' AND error!=''").fetchone()[0]
            total=c.execute('SELECT COUNT(*) FROM applications').fetchone()[0]
            cells={(row['business_type'],row['status']):dict(row) for row in c.execute("SELECT business_type,status,MAX(last_success_at) last_success_at,SUM(CASE WHEN state='RETRY' THEN 1 ELSE 0 END) errors FROM sync_partitions GROUP BY business_type,status")}
            quality_rows=c.execute('SELECT quality_json FROM application_sync').fetchall()
            busy=c.execute("SELECT kind,payload_json FROM sync_items WHERE state='RUNNING' ORDER BY id LIMIT 1").fetchone()
            completed=[]
            if settings.start_date:
                business_placeholders=','.join('?' for _ in settings.business_types);status_placeholders=','.join('?' for _ in settings.statuses)
                completed=[row[0] for row in c.execute(f"SELECT day FROM sync_partitions WHERE kind='BASE' AND last_success_at IS NOT NULL AND business_type IN ({business_placeholders}) AND status IN ({status_placeholders}) AND day>=? AND day<=? GROUP BY day HAVING COUNT(*)=?",[*settings.business_types,*settings.statuses,settings.start_date.isoformat(),today_cn().isoformat(),len(settings.business_types)*len(settings.statuses)])]
        covered=set(completed);continuous=None
        if settings.start_date:
            day=settings.start_date
            while day.isoformat() in covered:continuous=day.isoformat();day+=timedelta(days=1)
        detail_pending=sum(any(json.loads(row[0]).get(kind) not in ('COMPLETE','NOT_APPLICABLE') for kind in ('DETAIL','OPERATORS')) for row in quality_rows)
        if self.live_enabled():detail_pending+=max(0,total-len(quality_rows))
        coverage=[]
        for business in BUSINESSES:
            for status in STATUSES:
                cell=cells.get((business,status),{})
                coverage.append({'business_type':business,'status':status,'enabled':business in settings.business_types and status in settings.statuses,
                                 'last_success_at':cell.get('last_success_at'),'errors':cell.get('errors',0)})
        current=None
        if busy:
            p=json.loads(busy['payload_json']);current={'kind':busy['kind'],**{k:p.get(k,'') for k in ('business_type','status','day','application_no','page')}}
        return {'runtime':{key:runtime[key] for key in ('state','message','heartbeat','epoch','desired_running')},'live_enabled':self.live_enabled(),
                'revision':state['revision'],'reference_revision':state['reference_revision'],'updated_at':state['updated_at'],
                'total_applications':total,'tasks':counts,'retry_pending':pending,'detail_pending':detail_pending,'current':current,
                'history':{'start_date':settings.start_date.isoformat() if settings.start_date else None,
                           'total_days':(today_cn()-settings.start_date).days+1 if settings.start_date else 0,
                           'completed_days':len(completed),'continuous_through':continuous},'coverage':coverage,
                'scope_note':'当前登录卡和机构权限可见范围；状态与完整资料分别记录同步进度'}

    @staticmethod
    def review_context(c):
        from .models import SyncSettings,today_cn
        setting_row=c.execute('SELECT * FROM sync_settings WHERE id=1').fetchone()
        settings=SyncSettings.model_validate_json(setting_row['settings_json'])
        revision=c.execute('SELECT reference_revision FROM business_state WHERE id=1').fetchone()[0]
        expected=(today_cn()-settings.start_date).days+1 if settings.start_date else 0
        days=c.execute("SELECT COUNT(*) FROM (SELECT day FROM sync_partitions WHERE kind='BASE' AND business_type='NEW' AND status IN ('已处理','制卡中') AND last_success_at>=? AND day>=? AND day<=? GROUP BY day HAVING COUNT(*)=2)",
                       (iso(utcnow()-timedelta(seconds=2*settings.history_interval_seconds)),settings.start_date.isoformat() if settings.start_date else '9999',today_cn().isoformat())).fetchone()[0]
        from .quality import sync_metadata
        reference_pending=0
        for row in c.execute("SELECT a.status,json_extract(a.record_json,'$.operator_request_state') AS operator_request_state,s.* FROM applications a LEFT JOIN application_sync s ON a.business_type=s.business_type AND a.application_no=s.application_no WHERE a.business_type='NEW' AND a.status IN ('已处理','制卡中')"):
            if not row['quality_json']:reference_pending+=1;continue
            meta=sync_metadata(row,settings,row['status'])
            if meta['quality'].get('DETAIL')!='COMPLETE' or 'DETAIL' in meta['expired_components'] or (row['operator_request_state']=='REQUESTED' and
                (meta['quality'].get('OPERATORS')!='COMPLETE' or 'OPERATORS' in meta['expired_components'])):reference_pending+=1
        return {'live_enabled':bool(setting_row['live_enabled']),'reference_version':str(revision),
                'reference_coverage_complete':bool(expected and days>=expected and not reference_pending and 'NEW' in settings.business_types and {'已处理','制卡中'}<=set(settings.statuses)),
                'reference_details_pending':reference_pending,
                'history_start_date':settings.start_date.isoformat() if settings.start_date else None,
                'history_end_date':today_cn().isoformat(),'history_completed_days':days,'history_total_days':expected,
                'status_max_age_seconds':max(300,settings.hot_interval_seconds*2)}
