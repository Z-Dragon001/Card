"""Run the real server against a local Qichacha stub, let a bulk audit run out of balance half way, then resume it over HTTP.
Nothing under data/ is touched and no paid call can be made.

    uv run --extra dev python scripts/demo_batch_resume.py
"""
import pathlib
import socket
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
import httpx  # noqa: E402
import uvicorn  # noqa: E402
from card_audit.config import Settings  # noqa: E402
from card_audit.main import create_app  # noqa: E402
from card_audit.providers.qcc import ENDPOINTS  # noqa: E402
from test_enterprise_risk import fixtures  # noqa: E402
from test_spider_source import write_spider  # noqa: E402

tmp = pathlib.Path(tempfile.mkdtemp())
d = tmp / 'spider'
d.mkdir()
write_spider(d / '新办_已处理_20260901.xlsx', [
    {'申请单编号': f'N{i:02d}', '统一社会信用代码': f'914201000000000{i:03d}', '单位名称': f'公司{i}', '申请卡类型': '法人卡', '申请时间': '2026-09-01 10:00:00',
     '经办人身份证': f'P{i:07d}', '经办人电话': f'138000000{i:02d}', '法人身份证号码': f'E{i:07d}', '法人电话': f'139000000{i:02d}',
     '企业地址': '湖北省武汉市洪山区测试路1号', '企业地址（含省市区）': '湖北省 武汉市 洪山区 测试路1号'} for i in range(1, 13)])
app = create_app(Settings(_env_file=None, data_source_type='spider', spider_data_dir=d, spider_db_path=tmp / 'b.db', system_db_path=tmp / 'a.db',
    enterprise_cache_db_path=tmp / 'e.db', rule_config_path=ROOT / 'config/rules.json', llm_provider='disabled', enterprise_provider='disabled', batch_max_workers=2))
state = {'budget': 20, 'calls': []}
data = fixtures()
data['2001']['Result']['Data']['Status'] = '存续'


def handler(request):
    code = next(k for k, v in ENDPOINTS.items() if v[0] == request.url.path)
    key = request.url.params.get('searchKey')
    state['calls'].append((code, key))
    if len(state['calls']) > state['budget']:
        return httpx.Response(200, json={'Status': '215', 'Message': '账户余额不足，请充值'})
    body = data[code]
    if code == '2001':
        body = {**body, 'Result': {**body['Result'], 'Data': {**body['Result']['Data'], 'CreditCode': key}}}
    return httpx.Response(200, json=body)


q = app.state.qcc_client
q._api_key, q._secret_key, q.transport = 'demo-key-0001', 'demo-secret-0001', httpx.MockTransport(handler)
with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started:
    time.sleep(.1)
h = httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=60)
assert h.post('/api/auth/login', json={'username': 'root', 'password': '123456'}).status_code == 200


def wait(job_id):
    for _ in range(300):
        j = h.get(f'/api/audit-jobs/{job_id}?include_audits=false').json()['job']
        if j['status'] not in ('PENDING', 'RUNNING'):
            return j
        time.sleep(.1)


jid = h.post('/api/audits/batch', json={'business_type': 'NEW', 'include_enterprise_check': True, 'include_llm_summary': False}).json()['job_id']
j = wait(jid)
print(f"1) first run : {j['status']} | reason {j['pause_reason']} | done {j['completed']}/{j['total']} | not started {len(j['pending_nos'])} | redo {len(j['unverified_nos'])} | qcc calls {len(state['calls'])} (the balance covered 20)")
n1 = len(state['calls'])
j0 = {**j, 'unverified_nos_codes': j['unverified_nos']}
state['budget'] = 10 ** 9
r = h.post(f'/api/audit-jobs/{jid}/resume')
print(f"2) resume    : HTTP {r.status_code} {r.json()['status']} (resume_count {r.json()['resume_count']})")
j = wait(jid)
again = {k for _, k in state['calls'][n1:]}
print(f"3) after     : {j['status']} | done {j['completed']}/{j['total']} | left {len(j['pending_nos']) + len(j['unverified_nos'])} | calls made on resume {len(state['calls']) - n1}")
fully = {k for c, k in state['calls'][:n1]}
redone = sorted(again & set(j0['unverified_nos_codes']))
print(f"4) companies called again on resume: {len(again & fully)} (exactly the ones the balance had cut off mid-check: {sorted(j0['unverified_nos'])}); never-failed ones called again: {len((again & fully) - set('914201000000000' + n[1:].zfill(3) for n in j0['unverified_nos']))}")
hist = h.get('/api/batch-history', params={'job_id': jid, 'risk_only': 'false', 'page_size': 50}).json()
print(f"5) job history lists {hist['total']} applications (12 expected, one latest audit each)")
