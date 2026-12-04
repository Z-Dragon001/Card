from __future__ import annotations

import json
import sqlite3
import uuid
import hashlib
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from pathlib import Path

from card_audit.models import AuditResult, BatchJob, BusinessType, HumanDecision
from card_audit.review_state import application_fingerprint
from card_audit import review_outcomes as outcomes


class AuditStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_results (
                    audit_id TEXT PRIMARY KEY,
                    application_no TEXT NOT NULL,
                    business_type TEXT NOT NULL DEFAULT 'NEW',
                    company_name TEXT NOT NULL DEFAULT '',
                    application_status TEXT NOT NULL DEFAULT '',
                    application_time TEXT,
                    source_version TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batch_jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    job_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS human_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    audit_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    comment TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(audit_id) REFERENCES audit_results(audit_id)
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(audit_results)")
            }
            additions = {
                "origin": "TEXT NOT NULL DEFAULT 'SINGLE'",
                "job_id": "TEXT NOT NULL DEFAULT ''",
                "company_name": "TEXT NOT NULL DEFAULT ''",
                "application_status": "TEXT NOT NULL DEFAULT ''",
                "application_time": "TEXT",
                "business_type": "TEXT NOT NULL DEFAULT 'NEW'",
                "origin_sequence": "INTEGER NOT NULL DEFAULT 0",
                "execution_status": "TEXT NOT NULL DEFAULT 'COMPLETED'",
                "application_fingerprint": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE audit_results ADD COLUMN {name} {definition}"
                    )
            connection.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_audit_application
                    ON audit_results(business_type, application_no, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_company
                    ON audit_results(company_name, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_created
                    ON audit_results(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_business_application
                    ON audit_results(business_type, application_no, created_at DESC);
                """
            )
            self._migrate_history(connection)
            connection.executescript('''
                CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_origin_sequence
                    ON audit_results(business_type,application_no,origin,origin_sequence);
                CREATE INDEX IF NOT EXISTS idx_audit_origin_application
                    ON audit_results(origin,business_type,application_no,created_at DESC,audit_id DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_origin_time ON audit_results(origin,created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_job ON audit_results(job_id,created_at DESC);
                CREATE VIEW IF NOT EXISTS application_current_audits AS
                    SELECT a.* FROM audit_results a WHERE a.execution_status='COMPLETED' AND NOT EXISTS (
                        SELECT 1 FROM audit_results b WHERE b.business_type=a.business_type
                        AND b.application_no=a.application_no AND b.execution_status='COMPLETED'
                        AND (b.created_at>a.created_at OR (b.created_at=a.created_at AND b.audit_id>a.audit_id)));
                CREATE VIEW IF NOT EXISTS source_current_audits AS
                    SELECT a.* FROM audit_results a WHERE a.execution_status='COMPLETED' AND NOT EXISTS (
                        SELECT 1 FROM audit_results b WHERE b.business_type=a.business_type
                        AND b.application_no=a.application_no AND b.origin=a.origin AND b.execution_status='COMPLETED'
                        AND (b.created_at>a.created_at OR (b.created_at=a.created_at AND b.audit_id>a.audit_id)));
                CREATE TRIGGER IF NOT EXISTS audit_origin_valid BEFORE INSERT ON audit_results
                    WHEN NEW.origin NOT IN ('SINGLE','BATCH') OR NEW.origin_sequence<1
                    OR (NEW.origin='SINGLE' AND NEW.job_id<>'')
                    OR (NEW.origin='BATCH' AND (NEW.job_id='' OR NOT EXISTS (
                        SELECT 1 FROM batch_jobs WHERE job_id=NEW.job_id)))
                    OR NEW.execution_status NOT IN ('COMPLETED','FAILED','INTERRUPTED')
                    BEGIN SELECT RAISE(ABORT,'invalid audit origin, sequence or batch relationship'); END;
                CREATE TRIGGER IF NOT EXISTS audit_snapshot_immutable BEFORE UPDATE ON audit_results
                    BEGIN SELECT RAISE(ABORT,'audit records are append-only'); END;
            ''')

            outcomes.initialize(connection,self._result)

    @staticmethod
    def _migrate_history(connection):
        connection.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY,applied_at TEXT NOT NULL)')
        if connection.execute("SELECT 1 FROM schema_migrations WHERE version='history-origin-v1'").fetchone():
            return
        connection.execute('BEGIN IMMEDIATE')
        memberships={}
        for job in connection.execute('SELECT job_id,job_json FROM batch_jobs'):
            for audit_id in json.loads(job['job_json']).get('audit_ids',[]):
                memberships[audit_id]=job['job_id']
        sequences={}
        legacy=[]
        for row in connection.execute('SELECT * FROM audit_results').fetchall():
            snapshot=json.loads(row['result_json'])
            moment=datetime.fromisoformat((snapshot.get('created_at') or row['created_at']).replace('Z','+00:00'))
            moment=moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
            legacy.append((row,snapshot,moment))
        for row,snapshot,moment in sorted(legacy,key=lambda item:(item[2],item[0]['audit_id'])):
            job_id=memberships.get(row['audit_id']) or snapshot.get('job_id') or row['job_id'] or ''
            origin='BATCH' if job_id else snapshot.get('origin',row['origin'])
            if origin not in {'SINGLE','BATCH'} or (origin=='BATCH' and not job_id):
                raise ValueError(f"审核记录来源无法确定：{row['audit_id']}")
            business_type=BusinessType(snapshot.get('business_type') or row['business_type']).value
            application_no=snapshot.get('application_no') or row['application_no']
            key=(business_type,application_no,origin)
            sequences[key]=sequences.get(key,0)+1
            connection.execute('''UPDATE audit_results SET business_type=?,application_no=?,company_name=?,
                application_status=?,application_time=?,source_version=?,risk_level=?,origin=?,job_id=?,origin_sequence=?,
                execution_status=?,application_fingerprint=?,created_at=? WHERE audit_id=?''',(
                business_type,application_no,snapshot.get('company_name') or row['company_name'],
                snapshot.get('application_status') or row['application_status'],snapshot.get('application_time') or row['application_time'],
                snapshot.get('source_version') or row['source_version'],snapshot.get('risk_level') or row['risk_level'],
                origin,job_id,sequences[key],snapshot.get('execution_status','COMPLETED'),
                application_fingerprint(snapshot.get('application_snapshot',{})),moment.isoformat(),row['audit_id']))
        connection.execute('INSERT INTO schema_migrations VALUES(?,?)',('history-origin-v1',datetime.now(UTC).isoformat()))
        connection.commit()

    @staticmethod
    def _result(row):
        snapshot=json.loads(row['result_json'])
        for key in ('origin','job_id','origin_sequence','execution_status','application_fingerprint','created_at'):
            snapshot[key]=row[key]
        return AuditResult.model_validate(snapshot)

    def save_audit(self, result: AuditResult) -> None:
        if result.origin not in {'SINGLE','BATCH'}:
            raise ValueError('审核方式必须为单笔或批量')
        if result.origin=='BATCH' and not result.job_id:
            raise ValueError('批量审核必须关联批量任务')
        if result.origin=='SINGLE' and result.job_id:
            raise ValueError('单笔审核不能关联批量任务')
        result.created_at=result.created_at.replace(tzinfo=UTC) if result.created_at.tzinfo is None else result.created_at.astimezone(UTC)
        with self._connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            result.audit_count = connection.execute(
                'SELECT count(*) FROM audit_results WHERE business_type=? AND application_no=?',
                (result.business_type.value,result.application_no)).fetchone()[0] + 1
            result.origin_sequence=connection.execute('''SELECT COALESCE(MAX(origin_sequence),0)+1 FROM audit_results
                WHERE business_type=? AND application_no=? AND origin=?''',
                (result.business_type.value,result.application_no,result.origin)).fetchone()[0]
            result.application_fingerprint=application_fingerprint(result.application_snapshot)
            result.generation_human_review=self._project(connection,result).human_review
            connection.execute(
                """
                INSERT INTO audit_results
                (audit_id, application_no, business_type, company_name, application_status,
                 application_time, source_version, risk_level, created_at, result_json,
                 origin,job_id,origin_sequence,execution_status,application_fingerprint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.audit_id,
                    result.application_no,
                    result.business_type.value,
                    result.company_name,
                    result.application_status,
                    result.application_time.isoformat()
                    if result.application_time
                    else None,
                    result.source_version,
                    result.risk_level.value,
                    result.created_at.isoformat(),
                    result.model_dump_json(),
                    result.origin,result.job_id,result.origin_sequence,result.execution_status,result.application_fingerprint,
                ),
            )

            outcomes.save_dimensions(connection,result)

    @staticmethod
    def _project(connection,result,event=None,outcome=None):
        if outcome is None:
            outcome=connection.execute('SELECT * FROM audit_outcomes WHERE audit_id=?',(result.audit_id,)).fetchone()
        if event is None:
            events=connection.execute("""SELECT * FROM application_review_events
                WHERE business_type=? AND application_no=? ORDER BY created_at DESC, rowid DESC""",
                (result.business_type.value,result.application_no)).fetchall()
            event=next((row for row in events
                if json.loads(row['decision_json']).get('policy_version') == result.rule_set_version),None)
        if event and json.loads(event['decision_json']).get('policy_version') != result.rule_set_version:
            event=None
        if outcome is None:
            return outcomes.project(result,event)
        projected=result.model_copy(deep=True)
        from card_audit.models import RiskLevel
        projected.computed_risk_level=RiskLevel(outcome['computed_risk_level'])
        projected.risk_level=RiskLevel(outcome['query_bucket'])
        projected.verification_status=outcome['verification_status']
        projected.risk_counts={'HIGH':outcome['high_count'],'MEDIUM_HIGH':outcome['medium_count'],
            'LOW':outcome['low_count'],'pending':outcome['pending_count']}
        if event:
            manual=json.loads(event['decision_json'])
            active=event['state']=='ACTIVE'
            from card_audit.review_outcomes import blacklist_keys,enterprise_risk_keys,material_fingerprint
            new_facts=active and (manual.get('material_fingerprint') != material_fingerprint(projected.application_snapshot)
                or bool(set(blacklist_keys(projected))-set(manual.get('blacklist_keys',[])))
                or bool(set(enterprise_risk_keys(projected))-set(manual.get('enterprise_risk_keys',[]))))
            projected.human_review=manual|{'active':active,'event_id':event['event_id'],'new_facts':new_facts,
                'message':'出现新事实，保留人工结论，等待重新认定' if new_facts else ''}
            if active:
                projected.risk_level=RiskLevel(event['risk_level'])
                projected.summary.risk_summary=f"已人工复核：{manual['decision']}。"+(manual.get('comment') or '')
                projected.summary.proposed_level=projected.risk_level
        return projected

    def save_policy(self,policy):
        payload=json.dumps(policy,sort_keys=True,ensure_ascii=False)
        snapshot_id=hashlib.sha256(payload.encode()).hexdigest()
        with self._connect() as c:
            c.execute('INSERT OR IGNORE INTO audit_policy_snapshots VALUES(?,?,?,?)',
                (snapshot_id,policy['rule_set']['version'],payload,datetime.now(UTC).isoformat()))
        return snapshot_id

    def get_audit(self, audit_id: str, effective: bool = True) -> AuditResult | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM audit_results WHERE audit_id = ?", (audit_id,)
            ).fetchone()
            return (self._project(connection,self._result(row)) if effective else self._result(row)) if row else None

    def current_audits(self) -> list[AuditResult]:
        with self._connect() as connection:
            rows=connection.execute('''SELECT a.*,o.computed_risk_level AS outcome_computed_risk_level,
                o.query_bucket AS outcome_query_bucket,o.verification_status AS outcome_verification_status,
                o.pending_count AS outcome_pending_count,o.high_count AS outcome_high_count,
                o.medium_count AS outcome_medium_count,o.low_count AS outcome_low_count,
                e.event_id AS review_event_id,e.state AS review_state,e.risk_level AS review_risk_level,
                e.decision_json AS review_decision_json,e.created_at AS review_created_at
                FROM application_current_audits a JOIN audit_outcomes o ON o.audit_id=a.audit_id
                LEFT JOIN application_review_events e ON e.event_id=(SELECT e2.event_id
                    FROM application_review_events e2 WHERE e2.business_type=a.business_type
                    AND e2.application_no=a.application_no
                    AND json_extract(e2.decision_json,'$.policy_version')=json_extract(a.result_json,'$.rule_set_version')
                    ORDER BY e2.created_at DESC,e2.rowid DESC LIMIT 1)''').fetchall()
            results=[]
            for row in rows:
                result=self._result(row)
                event=({'event_id':row['review_event_id'],'state':row['review_state'],'risk_level':row['review_risk_level'],
                    'decision_json':row['review_decision_json'],'created_at':row['review_created_at']}
                    if row['review_event_id'] else None)
                outcome={'computed_risk_level':row['outcome_computed_risk_level'],'query_bucket':row['outcome_query_bucket'],
                    'verification_status':row['outcome_verification_status'],'pending_count':row['outcome_pending_count'],
                    'high_count':row['outcome_high_count'],'medium_count':row['outcome_medium_count'],'low_count':row['outcome_low_count']}
                results.append(self._project(connection,result,event,outcome))
            return results

    def recent_audits(self, limit: int = 50) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_results WHERE execution_status='COMPLETED' ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._project(connection,self._result(row)) for row in rows]

    def search_audits(
        self, query='', risk_level='', application_status='', date_from='', date_to='', page=1, page_size=30,
        latest_only=True,business_type=None,origin='',job_id='',risk_only=False,application_dates=False,
        reviewed_from='',reviewed_to='',manual_status='',verification_status='',finding_risk='',stage='',
        rule_ids='',rule_mode='any',blacklist_only=False,risk_preset='',freshness='',
        return_summary=False,results_only=False,freshness_resolver=None,sort='reviewed_desc',risk_levels='',
        conclusion_source='',blacklist_status='',
    ):
        # Constrain execution scope BEFORE choosing one version. Outcome predicates follow ranking.
        scope=["execution_status='COMPLETED'"]; params=[]
        for column,value in [('origin',origin),('job_id',job_id)]:
            if value:scope.append(column+'=?');params.append(value)
        lower=reviewed_from or (date_from if not application_dates else '')
        upper=reviewed_to or (date_to if not application_dates else '')
        if lower:scope.append('created_at>=?');params.append(self._review_date(lower))
        if upper:scope.append('created_at<=?');params.append(self._review_date(upper,True))
        predicate=' AND '.join(scope)
        sql=f"""WITH scoped AS (SELECT * FROM audit_results WHERE {predicate}), ranked AS (
            SELECT *,ROW_NUMBER() OVER(PARTITION BY business_type,application_no ORDER BY created_at DESC,audit_id DESC) AS rn
            FROM scoped) SELECT * FROM ranked {'WHERE rn=1' if latest_only else ''}
            ORDER BY created_at DESC,audit_id DESC"""
        with self._connect() as c:
            c.execute('BEGIN')
            rows=c.execute(sql,params).fetchall()
            counts={(r['business_type'],r['application_no']):r['n'] for r in c.execute(
                "SELECT business_type,application_no,count(*) n FROM audit_results WHERE execution_status='COMPLETED'"+
                (' AND origin=?' if origin else '')+' GROUP BY business_type,application_no',(origin,) if origin else ())}
            selected=[];distribution={level:0 for level in ['HIGH','MEDIUM_HIGH','LOW','NONE','UNKNOWN']}
            attention={'pending':0,'stale':0,'blacklist':0,'human_reviewed':0,'new_facts':0}
            grades={v.strip() for v in risk_levels.split(',') if v.strip()}
            if risk_level:grades.add(str(risk_level))
            if risk_only:grades.update({'HIGH','MEDIUM_HIGH','LOW'})
            if risk_preset=='MID_PLUS':grades.update({'HIGH','MEDIUM_HIGH'})
            ids={v.strip() for v in rule_ids.split(',') if v.strip()} if isinstance(rule_ids,str) else set(rule_ids)
            for row in rows:
                raw=self._result(row)
                if business_type is not None and raw.business_type!=business_type:continue
                if application_status and raw.application_status!=application_status:continue
                if query.strip() and query.strip().lower() not in (raw.application_no+' '+raw.company_name).lower():continue
                if application_dates and (date_from or date_to):
                    appdate=raw.application_time.date().isoformat() if raw.application_time else ''
                    if not appdate or (date_from and appdate<date_from) or (date_to and appdate>date_to):continue
                result=self._project(c,raw);data=outcomes.dimensions(raw)
                review_state=freshness_resolver(result) if freshness_resolver else {}
                if review_state.get('new_facts') and result.human_review.get('active'):
                    result.human_review['new_facts']=True
                    result.human_review['message']=review_state.get('message','出现新事实')
                human=result.human_review
                if conclusion_source=='HUMAN' and not human.get('active'):continue
                if conclusion_source=='RULE' and human.get('active'):continue
                if manual_status=='ACTIVE' and not human.get('active'):continue
                if manual_status=='UNREVIEWED' and human.get('active'):continue
                if manual_status=='REVOKED' and (not human or human.get('active')):continue
                if manual_status=='NEW_FACTS' and not human.get('new_facts'):continue
                if verification_status and (data['verification_status'] not in {'PENDING','HISTORY_UNKNOWN'} if verification_status=='PENDING' else data['verification_status']!=verification_status):continue
                if freshness=='STALE' and not review_state.get('needs_reaudit'):continue
                if freshness=='UNVERIFIED' and review_state.get('status') not in {'UNVERIFIED','APPLICATION_MISSING'}:continue
                if freshness=='CURRENT' and review_state.get('needs_reaudit'):continue
                if (blacklist_only or blacklist_status=='HIT') and not data['blacklist']:continue
                if blacklist_status=='NOT_HIT' and data['blacklist']:continue
                if stage or finding_risk or ids:
                    matched=[f for f in data['findings'] if f['status']=='HIT'
                        and (not stage or f['stage']==stage) and (not finding_risk or f['risk_level']==finding_risk)
                        and (not ids or f['rule_id'] in ids)]
                    if not matched or (ids and rule_mode=='all' and not ids.issubset({f['rule_id'] for f in matched})):continue
                distribution[result.risk_level.value]+=1
                attention['pending']+=int(data['verification_status']!='COMPLETE')
                attention['stale']+=int(review_state.get('needs_reaudit',False))
                attention['blacklist']+=int(data['blacklist'])
                attention['human_reviewed']+=int(bool(human.get('active')))
                attention['new_facts']+=int(bool(human.get('new_facts')))
                if grades and result.risk_level not in grades:continue
                selected.append((result,counts.get((result.business_type,result.application_no),1),review_state))
        def moment(r):return r.created_at.timestamp()
        if sort in {'attention','risk'}:
            order={'HIGH':0,'UNKNOWN':1,'MEDIUM_HIGH':2,'LOW':3,'NONE':4} if sort=='attention' else {'HIGH':0,'MEDIUM_HIGH':1,'LOW':2,'UNKNOWN':3,'NONE':4}
            selected.sort(key=lambda v:(order[v[0].risk_level],
                -int(v[0].verification_status!='COMPLETE' or v[2].get('needs_reaudit',False)) if sort=='attention' else 0,
                -moment(v[0]),v[0].audit_id))
        elif sort in {'application_desc','application_asc'}:
            selected.sort(key=lambda v:(v[0].application_time is None,
                (v[0].application_time.timestamp() if sort=='application_asc' else -v[0].application_time.timestamp()) if v[0].application_time else 0,
                -moment(v[0])))
        elif sort=='reviewed_asc':selected.reverse()
        total=len(selected);offset=max(page-1,0)*page_size
        items=[]
        for r,count,review_state in selected[offset:offset+page_size]:
            if results_only:items.append(r);continue
            items.append({'audit_id':r.audit_id,'application_no':r.application_no,'business_type':r.business_type.value,
                'company_name':r.company_name,'application_status':r.application_status,
                'application_time':r.application_time.isoformat() if r.application_time else None,
                'risk_level':r.risk_level.value,'computed_risk_level':r.computed_risk_level.value,
                'human_review':r.human_review,'verification_status':r.verification_status,'risk_counts':r.risk_counts,
                'created_at':r.created_at.isoformat(),'origin':r.origin,'job_id':r.job_id,'audit_count':count,
                'audit_number':r.origin_sequence,'origin_sequence':r.origin_sequence,'execution_status':r.execution_status,
                'opinion':r.summary.risk_summary,'stage_results':[v.model_dump(mode='json') for v in r.stage_results],
                'review_state':review_state})
        if return_summary=='extended':return items,total,distribution,attention
        return (items,total,distribution) if return_summary else (items,total)

    @staticmethod
    def _review_date(value: str, end: bool=False) -> str:
        from zoneinfo import ZoneInfo
        moment=datetime.combine(date.fromisoformat(value),time.max if end else time.min,ZoneInfo('Asia/Shanghai'))
        return moment.astimezone(UTC).isoformat()

    def list_audit_versions(
        self, application_no: str, business_type: BusinessType = BusinessType.NEW, origin: str = ''
    ) -> list[AuditResult]:
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM audit_results
                WHERE application_no = ? AND business_type = ? AND execution_status='COMPLETED'
                {'AND origin=?' if origin else ''}
                ORDER BY created_at DESC, audit_id DESC
                """,
                (application_no, business_type.value,origin) if origin else (application_no,business_type.value),
            ).fetchall()
            return [self._project(connection,self._result(row)) for row in rows]

    def save_batch(self, job: BatchJob) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO batch_jobs
                (job_id, status, created_at, updated_at, job_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.status,
                    job.created_at.isoformat(),
                    job.updated_at.isoformat(),
                    job.model_dump_json(),
                ),
            )

    def get_batch(self, job_id: str) -> BatchJob | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT job_json FROM batch_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return BatchJob.model_validate_json(row["job_json"]) if row else None

    def list_batches(self, limit: int = 20, offset: int = 0) -> list[BatchJob]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT job_json FROM batch_jobs ORDER BY created_at DESC, job_id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [BatchJob.model_validate_json(row["job_json"]) for row in rows]

    def count_batches(self) -> int:
        with self._connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM batch_jobs").fetchone()[0]

    def save_decision(self,audit_id,decision,comment,reviewer):
        with self._connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            return self._save_decision(connection,audit_id,decision,comment,reviewer)

    def save_decisions(self,audit_ids,decision,comment,reviewer):
        with self._connect() as c:
            c.execute('BEGIN IMMEDIATE')
            rows=[];seen=set()
            for audit_id in dict.fromkeys(audit_ids):
                row=c.execute("SELECT * FROM audit_results WHERE audit_id=? AND execution_status='COMPLETED'",(audit_id,)).fetchone()
                if row is None:raise KeyError('选中的审核记录不存在或未完成')
                key=(row['business_type'],row['application_no'])
                if key not in seen:rows.append(audit_id);seen.add(key)
            return [self._save_decision(c,audit_id,decision,comment,reviewer) for audit_id in rows]

    def _save_decision(self,connection,audit_id,decision,comment,reviewer):
        created_at=datetime.now(UTC)
        connection.execute(
            """
            INSERT INTO human_decisions
            (audit_id, decision, comment, reviewer, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (audit_id, decision, comment, reviewer, created_at.isoformat()),
        )
        levels={'无异常':'NONE','低风险':'LOW','中风险':'MEDIUM_HIGH','高风险':'HIGH'}
        if decision in levels or decision=='撤销人工结论':
            audit=self._result(connection.execute('SELECT * FROM audit_results WHERE audit_id=?',(audit_id,)).fetchone())
            event_id=str(uuid.uuid4())
            body={'decision':decision,'comment':comment,'reviewer':reviewer,'created_at':created_at.isoformat(),
                'basis_audit_id':audit_id,'material_fingerprint':outcomes.material_fingerprint(audit.application_snapshot),
                'policy_version':audit.rule_set_version,'blacklist_keys':outcomes.blacklist_keys(audit),
                'enterprise_risk_keys':outcomes.enterprise_risk_keys(audit)}
            connection.execute('INSERT INTO application_review_events VALUES(?,?,?,?,?,?,?,?)',(
                event_id,audit.business_type.value,audit.application_no,audit_id,created_at.isoformat(),
                'ACTIVE' if decision in levels else 'REVOKED',levels.get(decision),json.dumps(body,ensure_ascii=False)))
            connection.execute('INSERT OR REPLACE INTO application_review_current VALUES(?,?,?)',
                (audit.business_type.value,audit.application_no,event_id))
        return HumanDecision(
            audit_id=audit_id,
            decision=decision,
            comment=comment,
            reviewer=reviewer,
            created_at=created_at,
        )

    def get_decisions(self, audit_id: str) -> list[HumanDecision]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT audit_id, decision, comment, reviewer, created_at
                FROM human_decisions WHERE audit_id = ? ORDER BY created_at
                """,
                (audit_id,),
            ).fetchall()
        return [HumanDecision.model_validate(dict(row)) for row in rows]
