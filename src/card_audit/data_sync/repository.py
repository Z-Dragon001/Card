from __future__ import annotations

import json
import uuid
from datetime import datetime
from types import SimpleNamespace

from card_audit.models import ApplicationRecord, BusinessType
from card_audit.normalization import identifier, parse_datetime
from card_audit.review_state import application_fingerprint
from .models import BUSINESSES,STATUSES,CARD_COMPLETED_STATUSES
from .normalization import normalize_fields
from .store import SyncStore,iso


class BusinessRepository:
    def __init__(self,db_path):
        self.store=SyncStore(db_path)
        with self.store.connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS applications(business_type TEXT NOT NULL,application_no TEXT NOT NULL,
                    credit_code TEXT NOT NULL,company_name TEXT NOT NULL,status TEXT NOT NULL,application_time TEXT,
                    company_address TEXT NOT NULL,region_address TEXT NOT NULL,source_version TEXT NOT NULL,record_json TEXT NOT NULL,
                    PRIMARY KEY(business_type,application_no));
                CREATE TABLE IF NOT EXISTS application_people(business_type TEXT NOT NULL,application_no TEXT NOT NULL,
                    role TEXT NOT NULL,sequence INTEGER NOT NULL,name TEXT NOT NULL,person_id TEXT NOT NULL,phone TEXT NOT NULL,card_no TEXT NOT NULL,
                    PRIMARY KEY(business_type,application_no,role,sequence));
                CREATE TABLE IF NOT EXISTS application_sync(business_type TEXT NOT NULL,application_no TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,status_checked_at TEXT,detail_checked_at TEXT,
                    component_order TEXT NOT NULL DEFAULT '{}',quality_json TEXT NOT NULL DEFAULT '{}',source_modified_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(business_type,application_no));
                CREATE TABLE IF NOT EXISTS application_observations(id TEXT PRIMARY KEY,business_type TEXT NOT NULL,
                    application_no TEXT NOT NULL,component TEXT NOT NULL,observed_at TEXT NOT NULL,epoch INTEGER NOT NULL,
                    request_seq INTEGER NOT NULL,quality TEXT NOT NULL,record_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS application_status_history(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    business_type TEXT NOT NULL,application_no TEXT NOT NULL,old_status TEXT NOT NULL,new_status TEXT NOT NULL,
                    observed_at TEXT NOT NULL,observation_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS idx_sync_application_status ON application_status_history(business_type,application_no,observed_at);
            ''')
            if 'component_checked_json' not in {r[1] for r in c.execute('PRAGMA table_info(application_sync)')}:
                c.execute("ALTER TABLE application_sync ADD COLUMN component_checked_json TEXT NOT NULL DEFAULT '{}'")

    def apply(self,fields,business_type,component,epoch,request_seq,*,quality='COMPLETE',connection=None):
        if business_type not in BUSINESSES:raise ValueError('无效业务类型')
        no=identifier(fields.get('申请单编号'))
        if not no:raise ValueError('申请单号缺失')
        if connection is None:
            with self.store.connect() as c:return self.apply(fields,business_type,component,epoch,request_seq,quality=quality,connection=c)
        c=connection;self.store.fence(c,epoch)
        existing=c.execute('SELECT record_json FROM applications WHERE business_type=? AND application_no=?',(business_type,no)).fetchone()
        old=ApplicationRecord.model_validate_json(existing[0]) if existing else None
        meta=c.execute('SELECT * FROM application_sync WHERE business_type=? AND application_no=?',(business_type,no)).fetchone()
        order=json.loads(meta['component_order']) if meta else {};qualities=json.loads(meta['quality_json']) if meta else {}
        if list((epoch,request_seq))<=order.get(component,[-1,-1]):return False
        order[component]=[epoch,request_seq];quality_changed=qualities.get(component)!=quality;qualities[component]=quality
        now=iso();raw=dict(old.raw_data) if old else {}
        checked=json.loads(meta['component_checked_json']) if meta else {}
        if quality in ('COMPLETE','NOT_APPLICABLE'):checked[component]=now
        changed=False;record=old;status_updated=False
        if quality in ('COMPLETE','NOT_APPLICABLE'):
            incoming=dict(fields)
            status=incoming.get('申请单状态')
            if status:
                if status not in STATUSES:raise ValueError('未知申请单状态，未提交入库')
                if [epoch,request_seq]>order.get('STATUS',[-1,-1]):order['STATUS']=[epoch,request_seq];status_updated=True
                else:incoming.pop('申请单状态',None)
            raw.update(incoming)
            status=raw.get('申请单状态') or (old.application_status if old else '')
            if not status:raise ValueError('新申请缺少有效状态')
            raw['申请单编号']=no;raw['申请单类型']=BUSINESSES[business_type]
            record=normalize_fields(raw,business_type,status,source_version=f'live:{epoch}:{request_seq}')
            changed=old is None or application_fingerprint(old.model_dump(mode='json'))!=application_fingerprint(record.model_dump(mode='json'))
            c.execute('INSERT INTO applications VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(business_type,application_no) DO UPDATE SET credit_code=excluded.credit_code,company_name=excluded.company_name,status=excluded.status,application_time=excluded.application_time,company_address=excluded.company_address,region_address=excluded.region_address,source_version=excluded.source_version,record_json=excluded.record_json',
                (business_type,no,record.unified_social_credit_code,record.company_name,status,record.application_time.isoformat() if record.application_time else None,
                 record.company_address,record.company_address_region,record.source_version,record.model_dump_json()))
            if component in ('DETAIL','OPERATORS','FINISH') or old is None:
                c.execute('DELETE FROM application_people WHERE business_type=? AND application_no=?',(business_type,no))
                people=[('AGENT',0,record.agent_name,record.agent_id,record.agent_phone,''),('LEGAL',0,record.legal_person_name,record.legal_person_id,record.legal_person_phone,record.legal_card_no)]
                people += [('OPERATOR',o.sequence,o.name,o.person_id,o.phone,o.card_no) for o in record.operators]
                c.executemany('INSERT INTO application_people VALUES(?,?,?,?,?,?,?,?)',[(business_type,no,*p) for p in people])
        if record is None:return False
        c.execute('INSERT INTO application_sync(business_type,application_no,first_seen_at,last_seen_at,status_checked_at,detail_checked_at,component_order,quality_json,source_modified_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(business_type,application_no) DO UPDATE SET last_seen_at=excluded.last_seen_at,status_checked_at=COALESCE(excluded.status_checked_at,application_sync.status_checked_at),detail_checked_at=COALESCE(excluded.detail_checked_at,application_sync.detail_checked_at),component_order=excluded.component_order,quality_json=excluded.quality_json,source_modified_at=CASE WHEN excluded.source_modified_at!=\'\' THEN excluded.source_modified_at ELSE application_sync.source_modified_at END',
            (business_type,no,now,now,now if status_updated else None,now if component=='DETAIL' and quality=='COMPLETE' else None,
             json.dumps(order),json.dumps(qualities),str(fields.get('_source_modified_at') or '')))
        c.execute('UPDATE application_sync SET component_checked_json=? WHERE business_type=? AND application_no=?',(json.dumps(checked),business_type,no))
        if changed or quality_changed:
            observation=str(uuid.uuid4())
            c.execute('INSERT INTO application_observations VALUES(?,?,?,?,?,?,?,?,?)',
                      (observation,business_type,no,component,now,epoch,request_seq,quality,record.model_dump_json()))
            if old is None or old.application_status!=record.application_status:
                c.execute('INSERT INTO application_status_history(business_type,application_no,old_status,new_status,observed_at,observation_id) VALUES(?,?,?,?,?,?)',
                          (business_type,no,old.application_status if old else '',record.application_status,now,observation))
            c.execute('UPDATE business_state SET revision=revision+1,reference_revision=reference_revision+1,updated_at=? WHERE id=1',(now,))
        if component=='LIST' and quality=='COMPLETE':
            # Persist work before acknowledging this list page. No failed component is treated as complete.
            # OPERATORS 只对申请了操作员卡的记录有意义；NONE 不产生任务，质量规则也不会要求。
            kinds=[('DETAIL',15)]
            if record.operator_request_state.value!='NONE':kinds.append(('OPERATORS',16))
            if record.application_status in CARD_COMPLETED_STATUSES:kinds.append(('FINISH',17))
            kinds.append(('FACE',25))
            for kind,priority in kinds:
                self.store.enqueue(f'{kind}:{business_type}:{no}',kind,{'business_type':business_type,'application_no':no},priority,
                                   connection=c,refresh=changed or quality_changed)
        return changed

    def read_snapshot(self):
        with self.store.connect() as c:
            c.execute('BEGIN')
            state=dict(c.execute('SELECT * FROM business_state WHERE id=1').fetchone())
            state['sync_context']=self.store.review_context(c)
            from .models import SyncSettings
            settings=SyncSettings.model_validate_json(c.execute('SELECT settings_json FROM sync_settings WHERE id=1').fetchone()[0])
            rows=c.execute('SELECT a.record_json,s.* FROM applications a LEFT JOIN application_sync s ON a.business_type=s.business_type AND a.application_no=s.application_no').fetchall()
            records=[]
            for row in rows:
                record=ApplicationRecord.model_validate_json(row['record_json'])
                if row['quality_json'] is not None:
                    from .quality import sync_metadata
                    record.sync_metadata=sync_metadata(row,settings,record.application_status,state['reference_revision'],state['sync_context']['live_enabled'])
                record.sync_metadata['reference_version']=str(state['reference_revision'])
                record.sync_metadata['live_enabled']=state['sync_context']['live_enabled']
                record.sync_metadata['reference_coverage_complete']=state['sync_context']['reference_coverage_complete']
                records.append(record)
        return records,state

    @staticmethod
    def _analytics_records(c):
        rows=c.execute('''SELECT business_type,application_no,credit_code,status,application_time,
            company_address,region_address FROM applications''').fetchall()
        def application_time(value):
            parsed=parse_datetime(value)
            if parsed is not None or not value:return parsed
            try:return datetime.fromisoformat(str(value).replace('Z','+00:00'))
            except ValueError:return None
        return [SimpleNamespace(business_type=BusinessType(row['business_type']),
            application_no=row['application_no'],unified_social_credit_code=row['credit_code'],
            application_status=row['status'],application_time=application_time(row['application_time']),
            company_address=row['company_address'],company_address_region=row['region_address']) for row in rows]

    def read_analytics_snapshot(self,keys):
        """Read compact statistics and audited full records from one SQLite snapshot."""
        keys=list(dict.fromkeys((kind.value if isinstance(kind,BusinessType) else str(kind),str(no)) for kind,no in keys))
        with self.store.connect() as c:
            c.execute('BEGIN')
            analytics=self._analytics_records(c)
            if not keys:return analytics,{}
            state=dict(c.execute('SELECT * FROM business_state WHERE id=1').fetchone())
            state['sync_context']=self.store.review_context(c)
            from .models import SyncSettings
            settings=SyncSettings.model_validate_json(c.execute('SELECT settings_json FROM sync_settings WHERE id=1').fetchone()[0])
            records={}
            for offset in range(0,len(keys),400):
                chunk=keys[offset:offset+400]
                where=' OR '.join('(a.business_type=? AND a.application_no=?)' for _ in chunk)
                params=[value for pair in chunk for value in pair]
                rows=c.execute(f'''SELECT a.record_json,s.* FROM applications a LEFT JOIN application_sync s
                    ON a.business_type=s.business_type AND a.application_no=s.application_no WHERE {where}''',params).fetchall()
                for row in rows:
                    record=ApplicationRecord.model_validate_json(row['record_json'])
                    if row['quality_json'] is not None:
                        from .quality import sync_metadata
                        record.sync_metadata=sync_metadata(row,settings,record.application_status,state['reference_revision'],state['sync_context']['live_enabled'])
                    record.sync_metadata['reference_version']=str(state['reference_revision'])
                    record.sync_metadata['live_enabled']=state['sync_context']['live_enabled']
                    record.sync_metadata['reference_coverage_complete']=state['sync_context']['reference_coverage_complete']
                    records[(record.business_type,record.application_no)]=record
            return analytics,records

    def get_record(self,business_type,application_no,include_context=False):
        with self.store.connect() as c:
            c.execute('BEGIN')
            row=c.execute('SELECT a.record_json,s.* FROM applications a LEFT JOIN application_sync s ON a.business_type=s.business_type AND a.application_no=s.application_no WHERE a.business_type=? AND a.application_no=?',(business_type,application_no)).fetchone()
            if row is None:return None
            record=ApplicationRecord.model_validate_json(row['record_json'])
            revision=c.execute('SELECT reference_revision FROM business_state WHERE id=1').fetchone()[0]
            setting_row=c.execute('SELECT settings_json,live_enabled FROM sync_settings WHERE id=1').fetchone()
            from .models import SyncSettings
            from .quality import sync_metadata
            settings=SyncSettings.model_validate_json(setting_row['settings_json'])
            if row['quality_json'] is not None:
                record.sync_metadata=sync_metadata(row,settings,record.application_status,revision,bool(setting_row['live_enabled']))
            else:record.sync_metadata={'reference_version':str(revision),'live_enabled':bool(setting_row['live_enabled'])}
            if include_context:record.sync_metadata['reference_coverage_complete']=self.store.review_context(c)['reference_coverage_complete']
            return record
