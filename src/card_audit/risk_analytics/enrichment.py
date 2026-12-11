"""Manual, capped look-ups of Qichacha registration status (interface 2001 only, one call per company).

Nothing here runs by itself: an administrator creates a job after seeing the estimated number of paid calls. A job never
exceeds ``max_calls``, never retries a failed call, and can be cancelled. It does not schedule itself, never calls
739/740/741, and makes no call at all when Qichacha is not configured."""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, UTC

from card_audit.providers.qcc import ACCOUNT_ISSUES, QccQuery
from card_audit.risk_analytics import flash
from card_audit.risk_analytics.common import credit_key

log = logging.getLogger('card_audit.risk_analytics')
RECHECK = ('NOT_CHECKED', 'CHECKED_BEFORE_WINDOW_END')
MAX_CALLS_LIMIT = 5000
_RUN_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def configured(client) -> bool:
    return bool(client is not None and getattr(client, '_api_key', True) and getattr(client, '_secret_key', True))


class EnrichmentManager:
    def __init__(self, service, get_client):
        self.service, self.get_client = service, get_client
        self.now = _now                       # replaceable in tests

    # ------------------------------------------------------------ planning
    def candidates(self, p: flash.Params) -> list[dict]:
        results = self.service.flash_results(p)
        out = []
        for r in results:
            if r['state'] == 'UNVERIFIED' and r['reason'] in RECHECK:
                out.append(dict(credit_code=r['timeline']['credit_code'], company_name=r['timeline']['company_name'],
                                priority=0 if r['all_cancels'] else 1, start=r['timeline']['latest_apply_at']))
        out.sort(key=lambda x: x['start'], reverse=True)       # newest applications first ...
        out.sort(key=lambda x: x['priority'])                  # ... but companies that already have a cancellation order go first
        return out

    def estimate(self, p: flash.Params) -> dict:
        items = self.candidates(p)
        return dict(companies=len(items), calls_per_company=1, estimated_calls=len(items), max_allowed=MAX_CALLS_LIMIT,
                    configured=configured(self.get_client()), interface='企业信息核验（2001）',
                    with_cancel_order=sum(1 for i in items if i['priority'] == 0))

    # ------------------------------------------------------------ jobs
    def create(self, p: flash.Params, max_calls: int, by: str = '', start: bool = True) -> dict:
        if isinstance(max_calls, bool) or not isinstance(max_calls, int) or not 1 <= max_calls <= MAX_CALLS_LIMIT:
            raise ValueError(f'调用次数上限必须是 1 到 {MAX_CALLS_LIMIT} 之间的整数')
        if not configured(self.get_client()):
            raise PermissionError('企查查 Key 或 SecretKey 未配置，请先到「设置」里配置')
        items = self.candidates(p)
        if not items:
            raise ValueError('没有需要补查的企业')
        with self.service.connect() as c:
            if c.execute("SELECT 1 FROM enterprise_check_jobs WHERE status IN ('PENDING','RUNNING','CANCELLING')").fetchone():
                raise ValueError('已有补查任务在进行，请等待完成或先取消')
            paused = c.execute("SELECT job_id FROM enterprise_check_jobs WHERE status='PAUSED_ACCOUNT' ORDER BY created_at DESC LIMIT 1").fetchone()
            if paused:
                raise ValueError('有一个因企查查账户问题暂停的补查任务，请先继续它或取消它')
            job_id, now = str(uuid.uuid4()), _now()
            scope = dict(since=p.since.isoformat(), threshold_days=p.threshold_days)
            c.execute('INSERT INTO enterprise_check_jobs (job_id,kind,status,scope_json,max_calls,total,created_at,updated_at,created_by) '
                      "VALUES (?,?,?,?,?,?,?,?,?)", (job_id, 'REGISTRATION', 'PENDING', json.dumps(scope), max_calls, min(len(items), max_calls), now, now, by))
            c.executemany("INSERT INTO enterprise_check_job_items (job_id,credit_code,priority,status) VALUES (?,?,?,'PENDING')",
                          [(job_id, i['credit_code'], n) for n, i in enumerate(items[:max_calls])])
        if start:
            threading.Thread(target=self.run, args=(job_id,), daemon=True, name=f'qcc-enrich-{job_id[:8]}').start()
        return self.get(job_id)

    def get(self, job_id: str) -> dict | None:
        with self.service.connect() as c:
            job = c.execute('SELECT * FROM enterprise_check_jobs WHERE job_id=?', (job_id,)).fetchone()
            if job is None:
                return None
            errors = c.execute("SELECT credit_code,error FROM enterprise_check_job_items WHERE job_id=? AND status='FAILED' ORDER BY rowid LIMIT 20", (job_id,)).fetchall()
        data = dict(job)
        data['scope'] = json.loads(data.pop('scope_json'))
        data['errors'] = [dict(r) for r in errors]
        return data

    def recent(self, limit=10) -> list[dict]:
        with self.service.connect() as c:
            ids = [r['job_id'] for r in c.execute('SELECT job_id FROM enterprise_check_jobs ORDER BY created_at DESC LIMIT ?', (limit,))]
        return [self.get(i) for i in ids]

    def cancel(self, job_id: str) -> dict | None:
        with self.service.connect() as c:
            row = c.execute('SELECT status FROM enterprise_check_jobs WHERE job_id=?', (job_id,)).fetchone()
            if row and row['status'] == 'PAUSED_ACCOUNT':          # nothing is running: close it right away, the rest stays unchecked
                c.execute("UPDATE enterprise_check_jobs SET status='CANCELLED',message='已取消',updated_at=? WHERE job_id=?", (_now(), job_id))
            else:
                c.execute("UPDATE enterprise_check_jobs SET status='CANCELLING',updated_at=? WHERE job_id=? AND status IN ('PENDING','RUNNING')", (_now(), job_id))
        return self.get(job_id)

    def resume(self, job_id: str, start: bool = True) -> dict:
        """Continue a job that stopped on an account problem. Only the companies still PENDING are called, and the call
        budget that is left is what the job had not used yet; finished companies are never called again."""
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job['status'] not in ('PAUSED_ACCOUNT', 'INTERRUPTED'):
            raise ValueError('只有因企查查账户问题暂停、或服务重启而中断的任务可以继续')
        if not configured(self.get_client()):
            raise PermissionError('企查查 Key 或 SecretKey 未配置，请先到「设置」里配置')
        with self.service.connect() as c:
            left = c.execute("SELECT count(*) FROM enterprise_check_job_items WHERE job_id=? AND status='PENDING'", (job_id,)).fetchone()[0]
            if not left:
                raise ValueError('没有需要继续的企业')
            if job['used_calls'] >= job['max_calls']:
                raise ValueError('该任务的调用次数上限已用完，请新建任务')
            c.execute("UPDATE enterprise_check_jobs SET status='PENDING',message='',updated_at=? WHERE job_id=? AND status IN ('PAUSED_ACCOUNT','INTERRUPTED')", (_now(), job_id))
        if start:
            threading.Thread(target=self.run, args=(job_id,), daemon=True, name=f'qcc-enrich-{job_id[:8]}').start()
        return self.get(job_id)

    def interrupt_unfinished(self) -> int:
        """At start-up: a job that was running when the process stopped is marked interrupted, never silently resumed."""
        with self.service.connect() as c:
            return c.execute("UPDATE enterprise_check_jobs SET status='INTERRUPTED',message='服务重启，任务已中断',updated_at=? "
                             "WHERE status IN ('PENDING','RUNNING','CANCELLING')", (_now(),)).rowcount

    # ------------------------------------------------------------ worker
    def run(self, job_id: str) -> None:
        with _RUN_LOCK:
            try:
                self._run(job_id)
            except Exception as exc:                            # a worker thread must never die silently
                log.exception('enrichment job failed')
                self._finish(job_id, 'FAILED', f'任务异常：{type(exc).__name__}')

    def _status(self, job_id):
        with self.service.connect() as c:
            return dict(c.execute('SELECT * FROM enterprise_check_jobs WHERE job_id=?', (job_id,)).fetchone())

    def _finish(self, job_id, status, message=''):
        with self.service.connect() as c:
            c.execute('UPDATE enterprise_check_jobs SET status=?,message=?,updated_at=? WHERE job_id=?', (status, message, _now(), job_id))
        try:
            self.service.rebuild(['enterprise_status_facts'])
        except Exception:
            log.exception('could not refresh enterprise status facts after the job')

    def _run(self, job_id):
        client = self.get_client()
        with self.service.connect() as c:
            c.execute("UPDATE enterprise_check_jobs SET status='RUNNING',updated_at=? WHERE job_id=? AND status='PENDING'", (_now(), job_id))
            codes = [r['credit_code'] for r in c.execute("SELECT credit_code FROM enterprise_check_job_items WHERE job_id=? AND status='PENDING' ORDER BY priority", (job_id,))]
        for code in codes:
            job = self._status(job_id)
            if job['status'] == 'CANCELLING':
                return self._finish(job_id, 'CANCELLED', '已取消')
            if job['used_calls'] >= job['max_calls']:
                return self._finish(job_id, 'COMPLETED', '已达到调用次数上限，其余企业留待下次')
            if not configured(client):
                return self._finish(job_id, 'FAILED', '企查查未配置')
            ok, message, issue = self._check_one(client, code)
            with self.service.connect() as c:
                if issue:
                    # The account is the problem, not this company: leave it PENDING for the resume, and do not count it as a
                    # failure of the company. The call is still counted as used (it may have been billed).
                    c.execute('UPDATE enterprise_check_jobs SET used_calls=used_calls+1,updated_at=? WHERE job_id=?', (_now(), job_id))
                else:
                    c.execute("UPDATE enterprise_check_job_items SET status=?,error=?,finished_at=? WHERE job_id=? AND credit_code=?",
                              ('DONE' if ok else 'FAILED', '' if ok else message, _now(), job_id, code))
                    c.execute('UPDATE enterprise_check_jobs SET used_calls=used_calls+1,completed=completed+?,failed=failed+?,updated_at=? WHERE job_id=?',
                              (int(ok), int(not ok), _now(), job_id))
            if issue:
                if issue == 'not_configured':
                    return self._finish(job_id, 'FAILED', message)
                return self._finish(job_id, 'PAUSED_ACCOUNT', f'{message}。其余企业保持待补查，处理好后点「继续」即可，已查过的不会重复调用')
        self._finish(job_id, 'COMPLETED', '')

    def _check_one(self, client, code):
        """One paid call. Returns (succeeded, message, account_issue): a non-empty account_issue stops the whole job."""
        started = self.now()
        response = client.query(QccQuery(api_code='2001', search_key=code, refresh=True))
        if response.account_issue:
            return False, response.message or ACCOUNT_ISSUES[response.account_issue], response.account_issue
        profile = response.data if response.success and response.has_data and isinstance(response.data, dict) else None
        if profile is not None and credit_key(profile.get('CreditCode')) != code:
            profile = None
        status = str(profile.get('Status') or '').strip() if profile else ''
        complete = bool(profile and status)
        check = dict(check_id=str(uuid.uuid4()), credit_code=code, started_at=started, finished_at=started, complete=complete,
                     kind='registration_only', responses={'2001': [response.model_dump(mode='json')]})
        self.service.profiles.save(check, profile)
        if complete:
            return True, '', None
        return False, response.message or ('企业资料未查到或信用代码不一致' if response.success else '查询失败'), None
