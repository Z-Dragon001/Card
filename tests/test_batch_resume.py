"""Bulk audits with the enterprise check on: stop the moment Qichacha reports an account problem (out of balance, not purchased,
bad key, rate limited), keep exactly what is left, and continue from there once it works again."""
import time

import httpx
import pytest

from card_audit.providers.qcc import ENDPOINTS
from test_enterprise_audit import enterprise_rule
from test_enterprise_risk import fixtures
from test_workflows import client_for


@pytest.fixture(autouse=True)
def logged_in(monkeypatch):
    """These tests drive the protected API with TestClient; skip the sign-in screen exactly as the other API tests do in CI."""
    from card_audit.auth import AuthService
    monkeypatch.setattr(AuthService, 'is_authenticated', lambda self, token: True)


class Qcc:
    """Fake Qichacha. ``broke_after`` calls succeed, then every call answers with the given account failure."""

    def __init__(self, client, broke_after=None, failure=None):
        self.data, self.calls, self.broke_after = fixtures(), [], broke_after
        self.failure = failure or {'Status': '215', 'Message': '账户余额不足，请充值'}
        self.data['2001']['Result']['Data']['Status'] = '存续'
        qcc = client.app.state.qcc_client
        qcc._api_key, qcc._secret_key = 'test-key', 'test-secret'
        qcc.transport = httpx.MockTransport(self.handle)
        self.client = qcc

    def handle(self, request):
        code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
        self.calls.append((code, request.url.params.get('searchKey')))
        if self.broke_after is not None and len(self.calls) > self.broke_after:
            return httpx.Response(200, json=self.failure)
        body = self.data[code]
        if code == '2001':                                    # answer about the company that was asked for
            body = {**body, 'Result': {**body['Result'], 'Data': {**body['Result']['Data'], 'CreditCode': request.url.params.get('searchKey')}}}
        return httpx.Response(200, json=body)

    def top_up(self):
        self.broke_after = None


def wait(client, job_id, states=('COMPLETED', 'COMPLETED_WITH_ERRORS', 'PAUSED_ACCOUNT', 'CANCELLED', 'INTERRUPTED')):
    for _ in range(100):
        job = client.get(f'/api/audit-jobs/{job_id}?include_audits=false').json()['job']
        if job['status'] in states:
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def start(client, **extra):
    body = {'business_type': 'NEW', 'include_enterprise_check': True, 'include_llm_summary': False, **extra}
    r = client.post('/api/audits/batch', json=body)
    assert r.status_code == 202, r.text
    return r.json()['job_id']


def test_runs_to_the_end_when_the_account_is_fine(tmp_path):
    with client_for(tmp_path, count=3) as client:
        qcc = Qcc(client)
        job = wait(client, start(client))
        assert job['status'] == 'COMPLETED' and job['completed'] == 3 and job['failed'] == 0
        assert job['pending_nos'] == [] and job['unverified_nos'] == [] and job['pause_reason'] == ''
        assert len(qcc.calls) == 12                         # 3 companies x (2001 + 739 + 740 + 741)


def test_out_of_balance_pauses_the_job_and_stops_paying_for_doomed_calls(tmp_path):
    with client_for(tmp_path, count=6) as client:
        client.app.state.audit_service.batch_max_workers = 1
        qcc = Qcc(client, broke_after=8)                    # companies 1-2 are fully checked, company 3 fails on its first call
        job = wait(client, start(client))
        assert job['status'] == 'PAUSED_ACCOUNT' and job['pause_reason'] == 'quota'
        assert '余额' in job['pause_message']
        assert len(job['unverified_nos']) == 1 and len(job['pending_nos']) == 3
        assert job['completed'] == 2
        # company 3: the first call failed and the other three were not even attempted; companies 4-6: untouched
        assert len(qcc.calls) == 9
        assert [n for _, n in qcc.calls[8:]] == [qcc.calls[8][1]]
        assert job['completed'] + len(job['unverified_nos']) + len(job['pending_nos']) == job['total']


def test_with_parallel_workers_at_most_one_extra_call_per_worker_is_wasted_and_nothing_is_lost(tmp_path):
    with client_for(tmp_path, count=20) as client:
        workers = client.app.state.audit_service.batch_max_workers
        qcc = Qcc(client, broke_after=8)
        job = wait(client, start(client))
        assert job['status'] == 'PAUSED_ACCOUNT'
        assert len(qcc.calls) - 8 <= workers, 'after the balance ran out, no more than one doomed call per running worker'
        assert job['completed'] + len(job['unverified_nos']) + len(job['pending_nos']) == 20, 'every application is accounted for'
        assert len(job['unverified_nos']) <= workers and len(job['pending_nos']) >= 20 - 8


def test_the_unverified_application_is_saved_as_pending_never_as_no_risk(tmp_path):
    with client_for(tmp_path, count=3) as client:
        client.app.state.audit_service.batch_max_workers = 1
        Qcc(client, broke_after=0)
        job_id = start(client)
        job = wait(client, job_id)
        assert job['status'] == 'PAUSED_ACCOUNT' and job['completed'] == 0
        audit = client.get(f'/api/audit-jobs/{job_id}').json()['audits'][0]
        assert enterprise_rule(audit)['status'] != 'NOT_HIT'
        assert audit['verification_status'] == 'PENDING'
        assert audit['risk_level'] != 'NONE', 'an unanswered check must never read as no risk'


def test_resume_audits_only_what_is_left_and_finished_ones_are_never_repeated(tmp_path):
    with client_for(tmp_path, count=6) as client:
        client.app.state.audit_service.batch_max_workers = 1
        qcc = Qcc(client, broke_after=8)
        job_id = start(client)
        paused = wait(client, job_id)
        done_before = {c for _, c in qcc.calls[:8]}
        qcc.top_up()
        calls_before = len(qcc.calls)
        r = client.post(f'/api/audit-jobs/{job_id}/resume')
        assert r.status_code == 202 and r.json()['resume_count'] == 1
        job = wait(client, job_id)
        assert job['status'] == 'COMPLETED' and job['completed'] == 6 and job['pending_nos'] == [] and job['unverified_nos'] == []
        assert job['pause_reason'] == ''
        resumed = {c for _, c in qcc.calls[calls_before:]}
        assert len(qcc.calls) - calls_before == 16           # the unverified company again + the 3 never started = 4 x 4 calls
        assert not (resumed & done_before), 'a company that was fully checked must not be queried again'
        full = client.get(f'/api/audit-jobs/{job_id}').json()
        assert {a['application_no'] for a in full['audits']} == {f'N{i}' for i in range(1, 7)}
        # the application that was saved as unverified when the balance ran out is audited a second time on resume;
        # the history shows the latest of the two, so the stale unverified one is superseded
        per_application = [a['application_no'] for a in full['audits']]
        assert len(per_application) == 7 and per_application.count(paused['unverified_nos'][0]) == 2
        latest = client.get('/api/batch-history', params={'job_id': job_id, 'risk_only': 'false', 'page_size': 50}).json()
        assert latest['total'] == 6, 'the job history lists each application once (its latest audit)'


def test_resume_while_still_out_of_balance_pauses_again_after_one_call(tmp_path):
    with client_for(tmp_path, count=4) as client:
        client.app.state.audit_service.batch_max_workers = 1
        qcc = Qcc(client, broke_after=0)
        job_id = start(client)
        wait(client, job_id)
        calls_before = len(qcc.calls)
        assert client.post(f'/api/audit-jobs/{job_id}/resume').status_code == 202
        job = wait(client, job_id)
        assert job['status'] == 'PAUSED_ACCOUNT' and job['resume_count'] == 1
        assert len(qcc.calls) - calls_before == 1, 'one probe call, then it stops again'
        assert len(job['unverified_nos']) + len(job['pending_nos']) == 4


def test_each_kind_of_account_problem_pauses_with_its_own_reason(tmp_path):
    cases = {'quota': {'Status': '215', 'Message': '余额不足'}, 'permission': {'Status': '101', 'Message': '权限不足'},
             'not_purchased': {'Status': '214', 'Message': '您还未购买过该接口，请先购买'}, 'rate_limited': {'Status': '220', 'Message': '请求过于频繁'}}
    for reason, failure in cases.items():
        (tmp_path / reason).mkdir()
        with client_for(tmp_path / reason, count=2) as client:
            Qcc(client, broke_after=0, failure=failure)
            job = wait(client, start(client))
            assert job['status'] == 'PAUSED_ACCOUNT' and job['pause_reason'] == reason, (reason, job['pause_reason'])


def test_an_ordinary_per_company_failure_does_not_pause_the_job(tmp_path):
    with client_for(tmp_path, count=3) as client:
        client.app.state.audit_service.batch_max_workers = 1
        Qcc(client, broke_after=0, failure={'Status': '202', 'Message': '无效的参数'})
        job = wait(client, start(client))
        assert job['status'] == 'COMPLETED' and job['completed'] == 3 and job['pause_reason'] == ''


def test_nothing_to_resume_and_unknown_job(tmp_path):
    with client_for(tmp_path, count=2) as client:
        Qcc(client)
        job_id = start(client)
        wait(client, job_id)
        assert client.post(f'/api/audit-jobs/{job_id}/resume').status_code == 409
        assert client.post('/api/audit-jobs/nope/resume').status_code == 404


def test_resume_is_refused_while_the_key_is_not_configured(tmp_path):
    with client_for(tmp_path, count=3) as client:
        client.app.state.audit_service.batch_max_workers = 1
        qcc = Qcc(client, broke_after=0)
        job_id = start(client)
        wait(client, job_id)
        qcc.client._api_key = ''
        r = client.post(f'/api/audit-jobs/{job_id}/resume')
        assert r.status_code == 409 and 'Key' in r.json()['detail']
        assert client.get(f'/api/audit-jobs/{job_id}?include_audits=false').json()['job']['status'] == 'PAUSED_ACCOUNT'


def test_a_restart_in_the_middle_leaves_a_job_that_can_be_resumed(tmp_path):
    from card_audit.models import BatchJob
    with client_for(tmp_path, count=4) as client:
        store = client.app.state.store
        service = client.app.state.audit_service
        job = service.create_batch(__import__('card_audit.models', fromlist=['BatchAuditRequest']).BatchAuditRequest(
            application_nos=['N1', 'N2', 'N3', 'N4'], include_enterprise_check=True, include_llm_summary=False))
        job.status = 'RUNNING'
        job.pending_nos = ['N3', 'N4']                       # the process died after N1 and N2
        job.completed = 2
        store.save_batch(job)
    # reopen the very same databases: start-up marks the running job interrupted and keeps what is left
    from fastapi.testclient import TestClient
    from card_audit.config import Settings
    from card_audit.main import create_app
    from test_workflows import ROOT
    with TestClient(create_app(Settings(_env_file=None, data_source_type='spider', spider_data_dir=tmp_path / 'spider',
            spider_db_path=tmp_path / 'business.db', system_db_path=tmp_path / 'audit.db', enterprise_cache_db_path=tmp_path / 'enterprise.db',
            rule_config_path=ROOT / 'config/rules.json', llm_provider='disabled', enterprise_provider='disabled'))) as client:
        again = client.get(f'/api/audit-jobs/{job.job_id}?include_audits=false').json()['job']
        assert again['status'] == 'INTERRUPTED' and again['pending_nos'] == ['N3', 'N4']
        qcc = Qcc(client)
        assert client.post(f'/api/audit-jobs/{job.job_id}/resume').status_code == 202
        done = wait(client, job.job_id)
        assert done['status'] == 'COMPLETED' and done['completed'] == 4
        assert {c for _, c in qcc.calls} == {'914201000000000003', '914201000000000004'}


def test_without_a_qichacha_key_a_batch_still_runs_to_the_end_as_before(tmp_path):
    """No key is configured on a fresh installation. The enterprise check then shows as pending for every application, but the
    bulk audit of everything else must not stop (and there is nothing to 'resume' that a top-up would fix)."""
    with client_for(tmp_path, count=3) as client:
        job = wait(client, start(client))
        assert job['status'] == 'COMPLETED' and job['completed'] == 3 and job['pause_reason'] == ''
        assert job['pending_nos'] == [] and job['unverified_nos'] == []
        audits = client.get(f"/api/audit-jobs/{job['job_id']}").json()['audits']
        assert len(audits) == 3 and all(a['verification_status'] == 'PENDING' for a in audits)
