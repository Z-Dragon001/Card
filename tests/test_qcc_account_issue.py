"""Account-level Qichacha failures (out of balance, not purchased, bad key, rate limited) must be told apart from ordinary
per-company failures: a bulk job stops on the former and carries on after the latter."""
import httpx
import pytest

from card_audit.providers.qcc import QccClient, QccQuery, classify_account_issue

CODE = '91420100MA4K000001'


def client(body, status=200):
    def handler(request):
        return httpx.Response(status, json=body)
    return QccClient('key', 'secret', transport=httpx.MockTransport(handler))


@pytest.mark.parametrize('status,message,http,expected', [
    ('214', '【无效请求】您还未购买过该接口，请先购买', None, 'not_purchased'),
    ('215', '账户余额不足，请充值', None, 'quota'),
    ('216', '调用次数已用完', None, 'quota'),
    ('101', '权限不足', None, 'permission'),
    ('300', 'Key无效', None, 'permission'),
    ('220', '请求过于频繁', None, 'rate_limited'),
    ('', 'whatever', 429, 'rate_limited'),
    ('', 'whatever', 402, 'quota'),
    ('', 'whatever', 401, 'permission'),
    # ordinary per-company or transient failures are NOT account problems
    ('202', '无效的参数', None, None),
    ('500', '服务内部错误', None, None),
    ('214', '核验未完成', None, None),
    (None, '企查查请求失败：ReadTimeout，核查未完成', None, None),
    ('200', '查询成功', None, None),
    ('201', '查询无结果', None, None),
])
def test_classification(status, message, http, expected):
    assert classify_account_issue(status, message, http) == expected


def test_client_marks_the_response_and_never_marks_a_success():
    bad = client({'Status': '215', 'Message': '余额不足', 'Result': None}).query(QccQuery(api_code='2001', search_key=CODE))
    assert not bad.success and bad.account_issue == 'quota'
    ordinary = client({'Status': '202', 'Message': '无效的参数', 'Result': None}).query(QccQuery(api_code='2001', search_key=CODE))
    assert not ordinary.success and ordinary.account_issue is None
    ok = client({'Status': '201', 'Message': '无结果', 'Result': None}).query(QccQuery(api_code='2001', search_key=CODE))
    assert ok.success and ok.account_issue is None
    assert client({}, status=429).query(QccQuery(api_code='2001', search_key=CODE)).account_issue == 'rate_limited'


def test_unconfigured_client_is_an_account_issue_and_makes_no_request():
    called = []
    c = QccClient('', '', transport=httpx.MockTransport(lambda r: called.append(r) or httpx.Response(200, json={})))
    r = c.query(QccQuery(api_code='2001', search_key=CODE))
    assert r.account_issue == 'not_configured' and not called
