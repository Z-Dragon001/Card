"""Read-only Selenium adapter. Browser imports and startup happen only in the worker."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import time
from datetime import datetime,UTC
from email.utils import parsedate_to_datetime
from math import isfinite

from .models import BUSINESSES,STATUSES,CARD_COMPLETED_STATUSES,Component,ListPage,SourceError,LoginRequired,FilterMismatch
from .browser_scripts import QUERY_PAGE_JS,BUSINESS_API_JS


def retry_seconds(value,now=None):
    try:delay=float(value)
    except (ValueError,TypeError):
        try:
            moment=parsedate_to_datetime(value)
            if moment.tzinfo is None:moment=moment.replace(tzinfo=UTC)
            delay=(moment-(now or datetime.now(UTC))).total_seconds()
        except (ValueError,TypeError,AttributeError,OverflowError):delay=60
    return max(60,delay) if isfinite(delay) else 60


def decode_result(raw,field=None):
    try:value=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError):raise LoginRequired('源响应不是业务 JSON，请检查登录状态') from None
    if isinstance(value,dict) and value.get('login'):raise LoginRequired('源响应未通过登录校验，请重新登录')
    if not isinstance(value,dict) or not value.get('ok'):raise SourceError('源查询未成功或等待超时，保留当前进度')
    if field:
        if str(value.get('resultCode')) not in ('0000','0'):raise SourceError('源业务响应未成功，保留原有资料并重试')
        if field not in value or value[field] is None:raise SourceError('源响应缺少必要的数据对象')
    return value


class CrawlerSource:
    def __init__(self,directory,settings,log,stop):
        self.directory=Path(directory);self.settings=settings;self.log=log;self.stop=stop
        self.ctx=None;self.core=None;self.query=None
        self.cooldown_until=0

    @property
    def cooldown_remaining(self):return max(0,self.cooldown_until-time.monotonic())

    def _run(self,script,*args,field=None,timeout=30):
        while self.cooldown_remaining:
            if self.stop():raise SourceError('已请求停止')
            time.sleep(min(.25,self.cooldown_remaining))
        raw=self.ctx.run_async_js(script,*args,timeout=timeout)
        try:value=json.loads(raw) if isinstance(raw,str) else raw
        except (ValueError,TypeError):value={}
        if (isinstance(value,dict) and value.get('rate_limited')) or self.core.looks_rate_limited(str(raw)):
            delay=retry_seconds(value.get('retry_after') if isinstance(value,dict) else None)
            self.cooldown_until=time.monotonic()+delay
            self.log(f'源站请求频控，所有采集任务统一冷却至少 {int(delay)} 秒，已保存当前进度')
            raise SourceError('源站请求频控，已启用全局冷却，稍后自动重试')
        return decode_result(raw,field)

    def _api(self,name,no,field):
        self.ctx.throttle.wait()
        return self._run(BUSINESS_API_JS,'/rasucwebserver/nra/applyForm/query/'+name,{'apfSeqNo':no},field=field,timeout=25)

    def open(self):
        path=self.directory/'spider_core.py'
        if not path.is_file():raise SourceError('找不到 spider/spider_core.py，请检查爬虫文件夹')
        spec=importlib.util.spec_from_file_location('card_audit_crawler_core',path)
        core=importlib.util.module_from_spec(spec);spec.loader.exec_module(core)
        # Reuse the tested mappings/JS, without executing the old full-crawl aggregation or Excel writer.
        self.core=core
        self.ctx=core.SpiderContext(log=lambda _message:None,stop_flag=self.stop,browser_order=[self.settings.browser],
            min_interval=self.settings.min_request_interval_seconds,pause_every=self.settings.pause_every,
            pause_seconds=self.settings.pause_seconds,crawl_mode='page',target_count=1)
        if not self.ctx.start_browser():raise SourceError('浏览器启动失败，请检查本机浏览器和已缓存的驱动')
        self.ctx.open_login_page();self.query=None

    def login_ready(self):
        if not self.ctx or not self.ctx.driver:return False
        try:
            url=self.ctx.driver.current_url or ''
            if '/cas/' in url or 'singlewindow.cn/cas' in url:return False
            if self.ctx.driver.execute_script("return !!(window.jQuery && document.getElementById('apfType') && document.getElementById('table'))"):
                # A positive business response is needed; a non-login URL alone is insufficient.
                self.ctx.throttle.wait()
                result=self._run(BUSINESS_API_JS,'/rasucwebserver/nra/applyForm/query/apfListRa/all',{'currentPage':1,'pageSize':1,'apfType':'newly','status':'apply'},field='rows',timeout=15)
                return isinstance(result['rows'],list)
            if 'chinaport.gov.cn' in url:
                self.ctx.driver.get(self.core.QUERY_URL)
                return False
        except Exception:return False
        return False

    def relogin(self):
        if not self.ctx:self.open()
        else:self.ctx.open_login_page();self.query=None

    def configure(self,settings):
        self.settings=settings
        if self.core:
            self.core.MIN_REQUEST_INTERVAL=settings.min_request_interval_seconds
            self.core.MAX_REQUEST_INTERVAL=max(3,settings.min_request_interval_seconds)
            self.core.PAUSE_EVERY=settings.pause_every;self.core.PAUSE_SECONDS=settings.pause_seconds

    def _ready_page(self):
        if self.stop():raise SourceError('已请求停止')
        if not self.ctx or not self.ctx.driver:raise LoginRequired('浏览器未连接')
        url=self.ctx.driver.current_url or ''
        if '/cas/' in url or 'singlewindow.cn/cas' in url:raise LoginRequired('请重新插卡登录')
        if not self.ctx.driver.execute_script("return !!(window.jQuery && document.getElementById('table'))"):
            self.ctx.driver.get(self.core.QUERY_URL);self.query=None
            deadline=time.monotonic()+15
            while time.monotonic()<deadline and not self.stop():
                if self.ctx.driver.execute_script("return !!(window.jQuery && document.getElementById('table'))"):return
                if '/cas/' in (self.ctx.driver.current_url or ''):raise LoginRequired('请重新插卡登录')
                time.sleep(.3)
            raise SourceError('业务列表尚未就绪，请检查登录或网络')

    def _set_scope(self,business,status,day):
        self.ctx.apf_type={'NEW':'newly','REPLACE':'reissue','CANCEL':'cancel','CHANGE':'modify'}[business]
        self.ctx.status=STATUSES[status];self.ctx.status_label=status
        self.ctx.date_start=day or None;self.ctx.date_end=day or None
        self.ctx.accept_date_start=None;self.ctx.accept_date_end=None;self.ctx.card_type='';self.ctx.acceptance=''
        # Clear identity/agency/date filters left by a previous query, then verify the intended scope.
        self.ctx.driver.execute_script("""
            var $=window.jQuery;
            ['#apfSeqNo','#unitedNo','#entFullName','#concatMobile','#concatIdNumber','#districtCode',
             '#acceptance','#acceptanceRaCode','#acceptOpName','#sourceType'].forEach(s=>$(s).val('').trigger('change'));
        """)
        if not self.ctx.page_apply_filters():raise FilterMismatch('页面筛选未回读成功，当前分区未完成')

    def list_page(self,business,status,day,page,page_size):
        self._ready_page();scope=(business,status,day)
        if page==1 or self.query!=scope:self._set_scope(business,status,day)
        if page!=1 and self.query!=scope:
            self.ctx.throttle.wait()
            self._run(QUERY_PAGE_JS,1,page_size,field='rows')
        self.ctx.throttle.wait()
        data=self._run(QUERY_PAGE_JS,page,page_size,field='rows')
        self.query=scope
        if int(data.get('pageNumber',0))!=page:raise SourceError('读取页码与目标页码不一致，等待重放')
        if not isinstance(data.get('rows'),list) or not isinstance(data.get('total'),(int,float)):
            raise SourceError('无法确认列表总数，不推进同步断点')
        rows=[]
        for item in data['rows']:
            row=self.core.SpiderContext.normalize_list_row(item)
            row['_source_modified_at']=str(item.get('modifyTime') or '')
            rows.append(row)
        return ListPage(rows,int(data['total']))

    def _detail(self,record):
        self._ready_page()
        data=self._api('apfAuditPageInfo',record.application_no,'apfInfo')
        info=data['apfInfo']
        if not isinstance(info,dict) or str(info.get('apfSeqNo') or '')!=record.application_no:
            raise SourceError('详情申请单身份未核对，保留原资料')
        fields=self.core.SpiderContext.apf_info_to_detail(info)
        fields.update({'申请单编号':record.application_no,'_source_modified_at':str(info.get('modifyTime') or '')})
        status=next((label for label,code in STATUSES.items() if code==info.get('status') or label==info.get('status')),None)
        if not status:raise SourceError('详情未返回可识别当前状态，未确认状态变化')
        fields['申请单状态']=status
        return fields

    def lookup(self,record):
        # This lookup does not retain the old status/date restriction.
        return Component(self._detail(record))

    def component(self,kind,record):
        self._ready_page();no=record.application_no
        if kind=='DETAIL':return Component(self._detail(record))
        if kind=='OPERATORS':
            data=self._api('initOpAuditPage',no,'list')
            if not isinstance(data['list'],list):raise SourceError('操作员列表结构异常')
            operators=[self.core.SpiderContext.normalize_operator(item) for item in data['list']]
            if record.operator_request_state=='REQUESTED' and not operators:raise SourceError('申请了操作员卡但未取得人员明细')
            # Preserve known physical card numbers when this endpoint only returns internal IDs.
            cards={o.person_id:o.card_no for o in record.operators if o.card_no}
            for item in operators:item['卡号']=cards.get(item['证件号码'],'')
            return Component({'申请单编号':no,'操作员_JSON':json.dumps(operators,ensure_ascii=False),'操作员数量':len(operators)})
        if kind=='FINISH':
            if record.application_status not in CARD_COMPLETED_STATUSES:return Component({'申请单编号':no},'NOT_APPLICABLE')
            data=self._api('initFinishPage2',no,'applyInfo')
            info=data['applyInfo']
            if not isinstance(info,dict) or not any(value is not None and value!='' and value!=[] for value in info.values()):
                raise SourceError('办结资料暂未取得')
            fields=self.core.SpiderContext.finish_info_to_fields(info)
            operators={'操作员_JSON':json.dumps([o.raw_data for o in record.operators],ensure_ascii=False)}
            operators=self.core.SpiderContext.apply_card_numbers(operators,fields)
            return Component({**fields,**operators,'申请单编号':no})
        if kind=='FACE':
            self._set_scope(record.business_type.value,record.application_status,'')
            self.ctx.driver.execute_script("window.jQuery('#apfSeqNo').val(arguments[0]).trigger('change')",no)
            self.ctx.throttle.wait()
            self._run(QUERY_PAGE_JS,1,self.settings.page_size,field='rows')
            self.query=None
            row=self.ctx.wait_for_row(no,budget=2)
            if row is None:raise SourceError('未定位到该申请的人脸核验入口')
            button=self.ctx.find_face_button(row)
            if button is None:return Component({'申请单编号':no},'NOT_APPLICABLE')
            try:
                self.ctx.safe_click(button);self.ctx.throttle.wait()
                fields=self.ctx.fetch_face_verification()
                if not fields or not any(fields.values()):raise SourceError('人脸核验详情暂未读取完整')
                return Component({**fields,'申请单编号':no})
            finally:self.ctx.close_face_modal()
        raise SourceError('不支持的资料组件')

    def close(self):
        if self.ctx:self.ctx.quit()
