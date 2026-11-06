import json
import sqlite3

import httpx

from card_audit.config import Settings
from card_audit.providers.qcc import QccClient
from card_audit.qcc_probe import run_probe


def test_probe_reads_one_company_and_persists_real_client_results(tmp_path):
    database = tmp_path / 'source.db'
    with sqlite3.connect(database) as conn:
        conn.execute('create table applications(company_name,credit_code,application_time,application_no)')
        conn.execute("insert into applications values('测试企业','913101010000000001','2026-11-01','A001')")
    settings = Settings(_env_file=None, spider_db_path=database)
    output = tmp_path / 'report'
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'Status': '214', 'Message': '未购买', 'OrderNumber': 'SYNTHETIC', 'Result': None})

    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(handler))
    assert run_probe(settings, output, ['410', '2001'], client=client) == 1
    manifest = json.loads((output / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['sample']['company_name'] == '测试企业'
    assert len(calls) == 2
    assert [call['status'] for call in manifest['calls']] == ['214', '214']
    assert json.loads((output / '410.json').read_text(encoding='utf-8'))['Status'] == '214'
    assert 'test-secret' not in (output / 'manifest.json').read_text(encoding='utf-8')
    with sqlite3.connect(database) as conn:
        assert conn.execute('select count(*) from applications').fetchone()[0] == 1


def test_probe_explicit_query_does_not_require_database(tmp_path):
    settings = Settings(_env_file=None, spider_db_path=tmp_path / 'missing.db')
    client = QccClient('test-key', 'test-secret', transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json={'Status': '201', 'Result': None})))
    assert run_probe(settings, tmp_path / 'report', ['741'], search_key='测试企业', client=client) == 0
    assert not settings.spider_db_path.exists()
