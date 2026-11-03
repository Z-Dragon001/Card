import json
from pathlib import Path
import shutil
import subprocess

import pytest

from card_audit.data_sync.browser_scripts import QUERY_PAGE_JS
from card_audit.data_sync.source import decode_result
from card_audit.data_sync.models import SourceError,LoginRequired


def test_strict_source_response_never_accepts_failure_or_login_as_empty():
    for value in ({'ok':False,'error':'timeout'},{'ok':True,'resultCode':'0000'}):
        with pytest.raises(SourceError):decode_result(value,'rows')
    for value in ('<html>登录</html>',{'ok':False,'login':True}):
        with pytest.raises(LoginRequired):decode_result(value,'rows')
    with pytest.raises(SourceError):decode_result({'ok':True,'resultCode':'1001','rows':[]},'rows')
    assert decode_result({'ok':True,'resultCode':'0000','rows':[]},'rows')['rows']==[]


@pytest.mark.parametrize('mode,expected',[('timeout',False),('network',False),('login',False),('empty',True)])
def test_page_action_requires_its_successful_business_response(tmp_path,mode,expected):
    node=shutil.which('node') or ('D:/Tools/Node/node.exe' if Path('D:/Tools/Node/node.exe').exists() else None)
    if not node:pytest.skip('Node is required for the browser-script protocol check')
    # The old cached table is always empty. Only an actual successful response
    # can acknowledge this partition, including a legitimate empty result.
    script=r'''
const mode=process.argv[2]; let complete,send,timeout;
const table={length:1,bootstrapTable(action){if(action==='getOptions')return {pageNumber:1,pageSize:100};}};
global.window={jQuery:function(selector){
  if(selector===document)return {off(){return this},on(name,fn){if(name.startsWith('ajaxSend'))send=fn;else complete=fn;return this}};
  if(selector==='#table')return table;
  return {click(){if(mode==='timeout'){timeout();return;}
    const xhr={status:mode==='network'?500:200,responseText:mode==='login'?'<html>login</html>':JSON.stringify({resultCode:'0000',resultData:{rows:[],total:0}})};
    const settings={url:'/rasucwebserver/nra/applyForm/query/apfListRa/all'};
    send(null,xhr,settings);complete(null,xhr,settings);}};
}};
global.document={};global.setTimeout=fn=>{timeout=fn;return 1};global.clearTimeout=()=>{};
new Function(process.argv[1])(1,100,output=>process.stdout.write(output));
'''
    result=subprocess.run([node,'-e',script,QUERY_PAGE_JS,mode],capture_output=True,text=True,check=True)
    assert json.loads(result.stdout)['ok'] is expected


def test_rate_limit_cools_all_tasks_and_does_not_request_next_scope(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from card_audit.data_sync.source import CrawlerSource
    from card_audit.data_sync.models import SyncSettings
    clock=[0];calls=[];stopped=[False]
    monkeypatch.setattr('card_audit.data_sync.source.time.monotonic',lambda:clock[0])
    def sleep(seconds):clock[0]+=seconds
    monkeypatch.setattr('card_audit.data_sync.source.time.sleep',sleep)
    source=CrawlerSource(tmp_path,SyncSettings(),lambda message:None,lambda:stopped[0])
    def execute(*args,**kwargs):calls.append(clock[0]);return {'ok':False,'rate_limited':True,'retry_after':'90'}
    source.ctx=SimpleNamespace(run_async_js=execute)
    source.core=SimpleNamespace(looks_rate_limited=lambda raw:False)
    with pytest.raises(SourceError,match='频控'):source._run('query')
    assert source.cooldown_remaining==90
    with pytest.raises(SourceError,match='频控'):source._run('another scope')
    assert calls==[0,90]
    stopped[0]=True
    with pytest.raises(SourceError,match='停止'):source._run('query')
    assert calls==[0,90]


def test_retry_after_http_date_is_respected_and_bad_values_are_safe():
    from datetime import datetime,UTC
    from card_audit.data_sync.source import retry_seconds
    now=datetime(2026,10,28,8,0,tzinfo=UTC)
    assert retry_seconds('Wed, 28 Oct 2026 08:05:00 GMT',now)==300
    assert retry_seconds('120',now)==120
    assert retry_seconds('NaN',now)==60
