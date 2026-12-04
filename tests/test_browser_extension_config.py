"""Exercise the actual extension worker with controlled browser/network boundaries."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def request_from_worker(host_permissions, message=None, *, network_error=False, status=200):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required')
    script = r'''
const fs = require('node:fs'), vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const requests = [];
let listener;
const context = vm.createContext({
  URL,
  chrome: {runtime: {
    getManifest: () => ({host_permissions: input.host_permissions}),
    onMessage: {addListener(callback) {listener = callback;}}
  }},
  fetch: async (url, options) => {
    requests.push({url, options});
    if (input.network_error) throw new TypeError('Failed to fetch');
    return {ok: input.status === 200, status: input.status,
      json: async () => input.status === 200 ? {status: 'ok'} : {detail: '申请单不存在'}};
  }
});
vm.runInContext(fs.readFileSync('browser_extension/service_worker.js', 'utf8'), context);
listener(input.message, {}, (response) => {
  process.stdout.write(JSON.stringify({requests, response}));
});
'''
    result = subprocess.run(
        [node, '-e', script], cwd=ROOT, capture_output=True, encoding='utf-8', timeout=10,
        input=json.dumps({'host_permissions': host_permissions,
                         'message': message or {'type': 'health'},
                         'network_error': network_error, 'status': status}),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(('permission', 'url'), [
    ('http://127.0.0.1:8010/*', 'http://127.0.0.1:8010/api/health'),
    ('http://192.168.10.20:8020/*', 'http://192.168.10.20:8020/api/health'),
    ('https://audit.example.test/*', 'https://audit.example.test/api/health'),
])
def test_health_uses_only_the_server_configured_in_manifest(permission, url):
    result = request_from_worker([permission])
    assert [request['url'] for request in result['requests']] == [url]
    assert result['response'] == {'ok': True, 'data': {'status': 'ok'}}


def test_shipped_manifest_is_a_usable_worker_configuration():
    manifest = json.loads((ROOT/'browser_extension/manifest.json').read_text(encoding='utf-8'))
    result = request_from_worker(manifest['host_permissions'])
    assert result['response']['ok']
    assert result['requests'][0]['url'] == 'http://127.0.0.1:8010/api/health'


@pytest.mark.parametrize('business_type', ['NEW', 'CANCEL'])
def test_audit_posts_the_application_to_the_configured_server(business_type):
    result = request_from_worker(['https://audit.example.test:8443/*'], {
        'type': 'audit', 'applicationNo': ' A001 ', 'businessType': business_type,
    })
    assert len(result['requests']) == 1
    request = result['requests'][0]
    assert request['url'] == 'https://audit.example.test:8443/api/audits/single'
    assert request['options']['method'] == 'POST'
    assert json.loads(request['options']['body']) == {
        'application_no': 'A001', 'business_type': business_type,
        'include_enterprise_check': True, 'include_llm_summary': True,
    }
    assert result['response']['ok']


@pytest.mark.parametrize('permissions', [
    [], None, ['http://one.test/*', 'http://two.test/*'],
    ['<all_urls>'], ['https://*/*'], ['http://localhost:*/*'], ['file:///tmp/*'],
    ['https://user:password@audit.test/*'], ['https://audit.test/prefix/*'],
    ['https://audit.test/*?token=x'], ['https://audit.test/*#fragment'],
])
def test_invalid_server_configuration_fails_without_contacting_any_server(permissions):
    result = request_from_worker(permissions)
    assert result['requests'] == []
    assert result['response']['ok'] is False
    assert 'manifest.json' in result['response']['error']


def test_connection_failure_identifies_the_configured_server():
    result = request_from_worker(['http://192.168.10.20:8020/*'], network_error=True)
    assert result['response']['ok'] is False
    assert 'http://192.168.10.20:8020' in result['response']['error']
    assert '127.0.0.1' not in result['response']['error']


def test_server_error_is_preserved_after_configuring_remote_access():
    result = request_from_worker(['https://audit.example.test/*'], status=404)
    assert result['response'] == {'ok': False, 'error': '申请单不存在'}
