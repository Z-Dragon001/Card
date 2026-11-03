# -*- coding: utf-8 -*-
"""
制卡申请单爬虫 —— 共用核心

被两个入口调用：
  spider_0.py      命令行版（保持原用法，默认抓已处理）
  制卡爬虫.py        图形界面版（按钮选择状态与日期，可打包成 exe）

数据来源（全部是页面自身正常流程就在调的接口，只读）：
  列表    POST /rasucwebserver/nra/applyForm/query/apfListRa/all
  操作员  POST /rasucwebserver/nra/applyForm/query/initOpAuditPage
  详情    POST /rasucwebserver/nra/applyForm/query/apfAuditPageInfo
  办结    POST /rasucwebserver/nra/applyForm/query/initFinishPage2
不做任何提交/审核/制卡写操作。
"""

import json as _json
import os
import random
import sys
import time

import pandas as pd
from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# ========== 常量 ==========
# 版本标识：用于确认运行的是哪一版代码，排查问题时会要求提供此版本号
VERSION = "3.6 (2026-10-22)"
VERSION_NOTE = "页面筛选 + 九状态 + 自动重试 + 按状态判定数据完整性"

HOME_URL = "https://i.chinaport.gov.cn/deskserver/sw/deskIndex?menu_id=nrasuc"
QUERY_URL = (
    "https://i.chinaport.gov.cn/rasucwebserver/pages/rasuc/nuraList/html/apfListRaAll.html"
    "?ngBasePath=https%3A%2F%2Fi.chinaport.gov.cn%3A443%2Frasucwebserver%2F"
)

APF_TYPE = "newly"

# 申请单类型（实测页面下拉值：newly / reissue / cancel / modify）
APF_TYPE_CHOICES = {
    "全部": "",
    "新办": "newly",
    "补办": "reissue",
    "注销": "cancel",
    "变更": "modify",
}

# 申请单状态（实测页面下拉值）
STATUS_CHOICES = {
    "已处理": "ok",        # 页面显示「已处理」
    "受理中": "accept",
    "已提交": "apply",
    "制卡中": "docard",
    "需提供介质": "nocard",
    "暂存": "temp",
    "导入中": "imp",
    "退单": "reject",
    "强制办结": "pass",
}

# 申请卡类型（实测页面下拉值：LE / LEOP / OP，不是 1/2/3）
CARD_TYPE_CHOICES = {
    "全部": "",
    "法人卡": "LE",
    "法人卡、操作员卡": "LEOP",
    "操作员卡": "OP",
}

# 抓取方式：
#   page = 在制卡系统页面里设置筛选→点查询→读页面表格数据（默认）
#   api  = 直接调列表接口（备用）
#   auto = 先 page，页面筛选未生效时自动降级 api
CRAWL_MODE = "page"

# 码值 → 中文名（接口只返回码值时用于显示，与页面下拉一致）
APF_TYPE_NAME_BY_CODE = {v: k for k, v in APF_TYPE_CHOICES.items() if v}
STATUS_NAME_BY_CODE = {v: k for k, v in STATUS_CHOICES.items() if v}
CARD_TYPE_NAME_BY_CODE = {v: k for k, v in CARD_TYPE_CHOICES.items() if v}
SOURCE_TYPE_NAME_BY_CODE = {"ra": "分中心录入", "bank": "代理点录入", "ent": "企业录入"}

TIMEOUT = 25
MAX_SEQ_ATTEMPTS = 3
MAX_PAGE_RETRY = 4
MAX_PAGES = 200

# 频控（避免触发服务端“请求异常，请稍后重试”）
MIN_REQUEST_INTERVAL = 1.5
MAX_REQUEST_INTERVAL = 3.0
PAUSE_EVERY = 6
PAUSE_SECONDS = 12
BETWEEN_ITEMS = 2.0
RETRY_BACKOFF = 4.0
RATE_LIMIT_COOLDOWN = 60

# 列表接口每页条数（接口直调模式使用）
LIST_PAGE_SIZE = 100
# 服务端未按条件过滤时，连续多少页无命中就停止翻页（防止无效请求打爆接口）
UNFILTERED_PAGE_LIMIT = 5
# 连续多少条「数据不完整」就判定会话失效并停止（防止写入大批空数据）
INCOMPLETE_BREAK = 5
# 单条数据不完整时，最多再重试几次（总尝试次数 = INCOMPLETE_RETRY + 1）
INCOMPLETE_RETRY = 2
# 详情/办结/操作员这类接口的单次等待上限（秒）；超时即视为失败并进入重试
API_TIMEOUT = 25
# 只有这些状态才「必须有办结数据」；其它状态（受理中/已提交/暂存等）
# 本来就没有办结信息，办结接口取不到属正常，不重试也不标记不完整
FINISH_REQUIRED_STATUS = ("ok", "pass")
# 「不指定条数 = 抓完该条件下全部」时的安全上限，防止误操作拉爆接口
MAX_TOTAL_RECORDS = 5000

RATE_LIMIT_TEXT = (
    "请求异常", "请稍后重试", "操作太频繁", "访问频繁", "限流", "too many requests",
)

ID_TYPE_NAMES = {
    "01": "居民身份证", "02": "军官证", "03": "士兵证", "04": "护照",
    "05": "港澳居民来往内地通行证", "06": "台湾居民来往大陆通行证",
    "07": "外国人永久居留证", "08": "港澳居民居住证",
    "09": "台湾居民居住证", "10": "中国护照",
}

HEADER_TO_FIELD = {
    "序号": "序号",
    "申请单编号": "申请单编号",
    "统一社会信用代码": "统一社会信用代码",
    "单位名称": "单位名称",
    "申请单类型": "申请单类型",
    "申请卡类型": "申请卡类型",
    "数据来源": "数据来源",
    "申请单状态": "申请单状态",
    "申请时间": "申请时间",
    "受理人姓名": "受理人姓名",
    "受理时间": "受理时间",
    "制卡机构": "制卡机构",
    "操作提醒": "操作提醒",
    "人脸核验结果": "人脸核验结果",
}

# 输出列顺序
COLS = [
    "序号", "申请单编号", "数据完整性", "统一社会信用代码", "单位名称", "申请单类型",
    "申请卡类型",
    "数据来源", "申请单状态", "申请时间", "受理人姓名", "受理时间", "制卡机构", "操作提醒",
    "人脸核验结果",
    "_接口_申请单编号", "_接口_状态码", "_接口_状态名", "_接口_卡类型码", "_接口_卡类型名",
    "_接口_申请时间", "_接口_单位名称", "_接口_原始行JSON",
    "人脸核验_人员姓名", "人脸核验_结果", "人脸核验_明细",
    "操作员信息状态", "操作员数量", "操作员_数据来源",
    "操作员姓名", "操作员证件类型", "操作员证件号码", "操作员电话",
    "操作员卡号", "操作员_内部序号",
    "操作员_明细", "操作员_JSON",
    "详情_数据来源",
    "经办人", "经办人身份证", "经办人电话",
    "企业名称", "企业地址", "企业地址（含省市区）",
    "法定代表人姓名", "法人身份证类型", "法人身份证号码",
    "法人身份证有效期起", "法人身份证有效期止",
    "法人电话", "法人国籍",
    "法人卡号", "法人卡号_来源", "法人卡号_姓名", "法人卡制卡状态",
    "法人内部序号", "法人申请单序号",
    "操作员卡号_办结页", "办结页状态", "办结页_操作员卡数", "办结页核实名单",
    "备注",
    "申请单_apfInfo字段数", "申请单_apfInfo原始JSON",
    "_重复行",
]

# ========== JS 片段 ==========
FILTER_JS = """
var done = arguments[arguments.length - 1];
var want = arguments[0];
try {
    var $ = window.jQuery;
    if (!$) { done(JSON.stringify({ok: false, reason: 'jQuery 未加载'})); }
    else {
        var log = {};
        function setSel(sel, val) {
            var el = $(sel);
            if (!el.length) { log[sel] = 'no-element'; return; }
            if (val === undefined || val === null || val === '') {
                el.val('').trigger('change');
                log[sel] = 'cleared'; return;
            }
            if (el.find("option[value='" + val + "']").length === 0) {
                log[sel] = 'no-option:' + val; return;
            }
            el.val(val).trigger('change');
            log[sel] = 'set:' + (el.val() || '');
        }
        // 日期：直接写值 + 触发 jQuery change；不经过 laydate 的 done 回调（它会清空）
        function setDate(sel, text) {
            var el = $(sel);
            if (!el.length) { log[sel] = 'no-element'; return; }
            el.val(text || '');
            el.trigger('change');
            log[sel] = 'set:' + (el.val() || '');
        }
        setSel('#apfType', want.apfType);
        setSel('#status', want.status);
        setSel('#apfCardType', want.apfCardType);
        if (want.acceptance) { setSel('#acceptance', want.acceptance); }
        setDate('#laydateinput', want.applyDateText || '');
        setDate('#laydateinputAccept', want.acceptDateText || '');
        done(JSON.stringify({
            ok: true,
            log: log,
            readback: {
                apfType: $('#apfType').val() || '',
                status: $('#status').val() || '',
                apfCardType: $('#apfCardType').val() || '',
                applyDate: $('#laydateinput').val() || '',
                acceptDate: $('#laydateinputAccept').val() || ''
            }
        }));
    }
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

# 点「查询」并等待表格刷新（记录刷新前后 totalRows / 首页首行，用于判断真的刷新了）
SEARCH_JS = """
var done = arguments[arguments.length - 1];
try {
    var $ = window.jQuery;
    var $t = $('#table');
    var before = { total: $t.bootstrapTable('getOptions').totalRows,
                   rows: $t.bootstrapTable('getData').length };
    $('#searchBtn').click();
    var waited = 0;
    var timer = setInterval(function () {
        waited += 300;
        var opts = $t.bootstrapTable('getOptions');
        var data = $t.bootstrapTable('getData');
        var loading = $('#table').closest('.bootstrap-table').find('.fixed-table-loading').is(':visible');
        var changed = (opts.totalRows !== before.total) || (data.length !== before.rows);
        if ((waited >= 1500 && !loading && changed) || waited >= 20000) {
            clearInterval(timer);
            done(JSON.stringify({
                ok: true,
                waited: waited,
                before: before,
                after: { total: opts.totalRows, rows: data.length, pageSize: opts.pageSize },
                loading: loading
            }));
        }
    }, 300);
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

# 设置每页条数并等待表格真正重载完成（避免改 pageSize 后表格还在渲染就去找行）
SET_PAGE_SIZE_JS = """
var done = arguments[arguments.length - 1];
var target = arguments[0];
try {
    var $ = window.jQuery;
    var $t = $('#table');
    var opts0 = $t.bootstrapTable('getOptions');
    if (opts0.pageSize === target) { done(JSON.stringify({ok: true, changed: false})); }
    else {
        $t.bootstrapTable('refreshOptions', {pageSize: target, pageNumber: 1});
        var waited = 0;
        var lastCount = -1;
        var stable = 0;
        var timer = setInterval(function () {
            waited += 300;
            var opts = $t.bootstrapTable('getOptions');
            var data = $t.bootstrapTable('getData');
            var loading = $t.closest('.bootstrap-table').find('.fixed-table-loading').is(':visible');
            if (opts.pageSize === target && !loading) {
                if (data.length === lastCount) { stable += 1; } else { stable = 0; lastCount = data.length; }
                if (stable >= 1) {
                    clearInterval(timer);
                    done(JSON.stringify({ok: true, changed: true, waited: waited,
                                         pageSize: opts.pageSize, rows: data.length,
                                         total: opts.totalRows}));
                    return;
                }
            }
            if (waited >= 20000) {
                clearInterval(timer);
                done(JSON.stringify({ok: false, waited: waited,
                                     pageSize: opts.pageSize, rows: data.length}));
            }
        }, 300);
    }
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

# 直接读页面表格数据模型（不解析 DOM 文本）
READ_TABLE_JS = """
var done = arguments[arguments.length - 1];
try {
    var $t = window.jQuery('#table');
    if (!$t.length) { done(JSON.stringify({ok: false, error: 'no_table'})); }
    else {
        var data = $t.bootstrapTable('getData');
        var opts = $t.bootstrapTable('getOptions');
        done(JSON.stringify({
            ok: true,
            total: opts.totalRows,
            pageSize: opts.pageSize,
            pageNumber: opts.pageNumber,
            count: data.length,
            rows: data
        }));
    }
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

# 翻页（bootstrap-table 官方 API，不点 DOM 按钮）
PAGE_JS = """
var done = arguments[arguments.length - 1];
var target = arguments[0];
try {
    var $t = window.jQuery('#table');
    $t.bootstrapTable('selectPage', target);
    var waited = 0;
    var timer = setInterval(function () {
        waited += 300;
        var opts = $t.bootstrapTable('getOptions');
        var data = $t.bootstrapTable('getData');
        var loading = $('#table').closest('.bootstrap-table').find('.fixed-table-loading').is(':visible');
        var arrived = String(opts.pageNumber) === String(target);
        if ((arrived && !loading && data.length > 0) || waited >= 15000) {
            clearInterval(timer);
            done(JSON.stringify({ok: true, waited: waited, pageNumber: opts.pageNumber,
                                 count: data.length, total: opts.totalRows}));
        }
    }, 300);
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

OP_API_JS = """
var done = arguments[arguments.length - 1];
var seq = arguments[0];
fetch('/rasucwebserver/nra/applyForm/query/initOpAuditPage', {
    method: 'POST',
    headers: {'Content-Type': 'application/json;charset=UTF-8'},
    body: JSON.stringify({apfSeqNo: seq}),
    credentials: 'same-origin'
}).then(function (r) { return r.text(); })
  .then(function (t) {
      try {
          var j = JSON.parse(t);
          done(JSON.stringify({
              ok: true,
              resultCode: j.resultCode,
              status: (j.resultData || {}).status,
              list: (j.resultData || {}).list || []
          }));
      } catch (e) {
          done(JSON.stringify({ok: false, raw: String(t).slice(0, 300)}));
      }
  })
  .catch(function (e) { done(JSON.stringify({ok: false, error: String(e)})); });
"""

OPERATOR_TABLE_JS = """
var done = arguments[arguments.length - 1];
try {
    var t = document.getElementById('legalTbale');
    if (!t) { done(JSON.stringify({ok: false, reason: 'no_table'})); }
    else {
        var headers = Array.prototype.map.call(t.querySelectorAll('thead th'),
            function (c) { return (c.innerText || '').trim(); });
        var idx = {name: -1, idType: -1, idNumber: -1, status: -1};
        headers.forEach(function (h, i) {
            if (h.indexOf('姓名') >= 0) idx.name = i;
            else if (h.indexOf('证件类型') >= 0) idx.idType = i;
            else if (h.indexOf('证件号') >= 0) idx.idNumber = i;
            else if (h.indexOf('状态') >= 0) idx.status = i;
        });
        var rows = Array.prototype.map.call(t.querySelectorAll('tbody tr'), function (r) {
            if ((r.className || '').indexOf('no-records-found') >= 0) return null;
            var tds = r.querySelectorAll('td');
            if (tds.length < 2) return null;
            function pick(i) {
                if (i < 0 || i >= tds.length) return '';
                var inp = tds[i].querySelector('input,select');
                return inp ? String(inp.value || '').trim() : (tds[i].innerText || '').trim();
            }
            return {name: pick(idx.name), idTypeName: pick(idx.idType),
                    idNumber: pick(idx.idNumber), status: pick(idx.status)};
        }).filter(function (x) { return x && (x.name || x.idNumber); });
        done(JSON.stringify({ok: true, headers: headers, rows: rows}));
    }
} catch (e) { done(JSON.stringify({ok: false, error: String(e)})); }
"""

# ★ 列表查询：直接调接口，筛选参数由脚本完全控制，不再依赖页面控件
LIST_API_JS = """
var done = arguments[arguments.length - 1];
var payload = arguments[0];
fetch('/rasucwebserver/nra/applyForm/query/apfListRa/all', {
    method: 'POST',
    headers: {'Content-Type': 'application/json;charset=UTF-8'},
    body: JSON.stringify(payload),
    credentials: 'same-origin'
}).then(function (r) { return r.text(); })
  .then(function (t) {
      try {
          var j = JSON.parse(t);
          var d = j.resultData || {};
          var rows = d.rows || d.list || d.records || [];
          done(JSON.stringify({
              ok: true,
              resultCode: j.resultCode,
              message: j.resultMessage,
              total: (d.total !== undefined ? d.total : null),
              count: rows.length,
              rows: rows
          }));
      } catch (e) {
          done(JSON.stringify({ok: false, raw: String(t).slice(0, 400)}));
      }
  })
  .catch(function (e) { done(JSON.stringify({ok: false, error: String(e)})); });
"""

APF_INFO_API_JS = """
var done = arguments[arguments.length - 1];
var seq = arguments[0];
fetch('/rasucwebserver/nra/applyForm/query/apfAuditPageInfo', {
    method: 'POST',
    headers: {'Content-Type': 'application/json;charset=UTF-8'},
    body: JSON.stringify({apfSeqNo: seq}),
    credentials: 'same-origin'
}).then(function (r) { return r.text(); })
  .then(function (t) {
      try {
          var j = JSON.parse(t);
          var d = j.resultData || {};
          done(JSON.stringify({ok: true, resultCode: j.resultCode,
                               pageFlag: d.pageFlag, apfInfo: d.apfInfo || null}));
      } catch (e) {
          done(JSON.stringify({ok: false, raw: String(t).slice(0, 300)}));
      }
  })
  .catch(function (e) { done(JSON.stringify({ok: false, error: String(e)})); });
"""

FINISH_API_JS = """
var done = arguments[arguments.length - 1];
var seq = arguments[0];
fetch('/rasucwebserver/nra/applyForm/query/initFinishPage2', {
    method: 'POST',
    headers: {'Content-Type': 'application/json;charset=UTF-8'},
    body: JSON.stringify({apfSeqNo: seq}),
    credentials: 'same-origin'
}).then(function (r) { return r.text(); })
  .then(function (t) {
      try {
          var j = JSON.parse(t);
          var d = j.resultData || {};
          var info = d.applyInfo || {};
          done(JSON.stringify({
              ok: true,
              resultCode: j.resultCode,
              applyInfo: {
                  pageState: info.pageState,
                  legalCard: info.legalCard,
                  legalName: info.legalName,
                  legalIcCode: info.legalIcCode,
                  opCardNum: info.opCardNum,
                  opCardPassNum: info.opCardPassNum,
                  entFullName: info.entFullName,
                  unitedNo: info.unitedNo,
                  opinion: info.opinion,
                  copinion: info.copinion,
                  popinion: info.popinion,
                  opCardResList: (info.opCardResList || []).map(function (x) {
                      return {opName: x.opName, icCode: x.icCode, opSeqNo: x.opSeqNo};
                  })
              }
          }));
      } catch (e) {
          done(JSON.stringify({ok: false, raw: String(t).slice(0, 300)}));
      }
  })
  .catch(function (e) { done(JSON.stringify({ok: false, error: String(e)})); });
"""


# ========== 节流器 ==========
class Throttle:
    """统一管理请求节奏，避免把服务端打爆。"""

    def __init__(self, log=print):
        self.last_request = 0.0
        self.burst = 0
        self.total = 0
        self.log = log

    def wait(self, reason=""):
        gap = random.uniform(MIN_REQUEST_INTERVAL, MAX_REQUEST_INTERVAL)
        since = time.time() - self.last_request
        if self.last_request and since < gap:
            time.sleep(gap - since)

        self.burst += 1
        self.total += 1
        if PAUSE_EVERY and self.burst >= PAUSE_EVERY:
            self.log(f"    已连续请求 {self.burst} 次，冷却 {PAUSE_SECONDS}s ...")
            time.sleep(PAUSE_SECONDS)
            self.burst = 0

        self.last_request = time.time()
        if reason:
            self.log(f"    ~ 请求：{reason}（累计 {self.total}）")

    def penalize(self, reason=""):
        self.log(f"    疑似被限流（{reason}），冷却 {RATE_LIMIT_COOLDOWN}s 后继续 ...")
        time.sleep(RATE_LIMIT_COOLDOWN)
        self.burst = 0
        self.last_request = time.time()


def looks_rate_limited(text):
    if not text:
        return False
    s = str(text)[:2000]
    return any(k in s for k in RATE_LIMIT_TEXT)


# ========== 运行上下文 ==========
class SpiderContext:
    """持有 driver 与运行参数；所有流程函数都通过它工作。"""

    def __init__(self, status_key="已处理", status_value="ok", date_start=None,
                 date_end=None, card_type="", acceptance="",
                 target_count=3, output_file=None, log=print,
                 stop_flag=None, browser_order=("edge", "chrome"),
                 min_interval=None, pause_every=None, pause_seconds=None,
                 item_gap=None, crawl_all=False,
                 apf_type="newly", apf_type_label="新办",
                 crawl_mode=None, date_basis=None,
                 accept_date_start=None, accept_date_end=None,
                 keep_dup=False, statuses=None):
        # statuses: [(中文标签, 接口码), ...] 支持一次登录连续跑多个状态
        if statuses:
            self.status_list = list(statuses)
        else:
            self.status_list = [(status_key, status_value)]
        self.status_label = self.status_list[0][0]
        self.status = self.status_list[0][1]
        self.status_codes = {c for _, c in self.status_list}
        self.date_start = date_start
        self.date_end = date_end
        self.card_type = card_type
        self.acceptance = acceptance
        self.target_count = target_count
        # crawl_all=True：不按条数停，抓完该条件下全部（仍受 target_count 安全上限约束）
        self.crawl_all = crawl_all
        self.apf_type = apf_type
        self.apf_type_label = apf_type_label
        self.crawl_mode = (crawl_mode or CRAWL_MODE)
        # date_basis: apply=按申请时间筛  accept=按受理时间筛
        if date_basis in ("apply", "accept"):
            self.date_basis = date_basis
        else:
            self.date_basis = "apply"
        self.accept_date_start = accept_date_start
        self.accept_date_end = accept_date_end
        # keep_dup=True：页面同一申请单出现多行时，全部保留（条数与系统一致）
        self.keep_dup = bool(keep_dup)
        self.result_by_seq = {}
        self.output_file = output_file or "业务表_爬虫输出.xlsx"
        self.log = log
        self.stop_flag = stop_flag or (lambda: False)
        self.browser_order = list(browser_order)

        global MIN_REQUEST_INTERVAL, PAUSE_EVERY, PAUSE_SECONDS, BETWEEN_ITEMS
        if min_interval is not None:
            MIN_REQUEST_INTERVAL = float(min_interval)
        if pause_every is not None:
            PAUSE_EVERY = int(pause_every)
        if pause_seconds is not None:
            PAUSE_SECONDS = float(pause_seconds)
        if item_gap is not None:
            BETWEEN_ITEMS = float(item_gap)

        self.throttle = Throttle(log=log)
        self.driver = None
        self.wait = None
        self.all_data = []
        self.processed = set()
        self._column_map = None
        self._current_page = 1
        self._variant = 0          # 当前使用的日期参数组索引
        self._probe_done = False   # 是否已做过参数试探
        self.row_wait_budget = 6.0     # 单行定位的等待预算（秒）
        self.face_missing_logged = 0   # 「无核验按钮」提示的打印次数上限
        self.incomplete_count = 0      # 本次数据不完整（接口失败）的条数
        self.consecutive_incomplete = 0  # 连续不完整条数（用于判定会话失效）
        self.aborted = False           # 是否因会话失效而主动中止
        self.retry_times = INCOMPLETE_RETRY  # 单条失败后的重试次数

    # ---- 生命周期 ----
    def start_browser(self):
        errors = []
        for name in self.browser_order:
            try:
                self.log(f"🌐 正在启动浏览器：{name} ...")
                self.driver = create_driver(name)
                self.wait = WebDriverWait(self.driver, TIMEOUT)
                self.log(f"✅ 已启动：{name}")
                return True
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
                self.log(f"⚠️ {name} 启动失败：{str(e)[:200]}")
        for line in errors:
            self.log("   - " + line)
        self.log("❌ 所有候选浏览器都无法启动。请确认已安装 Edge 或 Chrome，"
                 "且首次运行能访问网络下载驱动。")
        return False

    def quit(self):
        try:
            if self.driver:
                self.driver.quit()
        except Exception:
            pass
        self.driver = None

    def open_login_page(self):
        self.log("请在打开的浏览器里用物理卡登录，登录完成后回到本窗口。")
        self.driver.get(HOME_URL)

    def wait_for_login(self, poll_seconds=3, timeout_seconds=600):
        """轮询直到登录成功（页面不再是 CAS 登录页）。"""
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.stop_flag():
                return False
            try:
                url = self.driver.current_url or ""
            except Exception:
                url = ""
            if "/cas/login" not in url and "singlewindow.cn/cas" not in url:
                self.log(f"✅ 已检测到登录成功：{url[:80]}")
                return True
            time.sleep(poll_seconds)
        self.log("⚠️ 等待登录超时。")
        return False

    # ---- 请求 ----
    def run_async_js(self, script, *args, timeout=45):
        self.driver.set_script_timeout(timeout)
        return self.driver.execute_async_script(script, *args)

    def get_column_map(self):
        if self._column_map:
            return self._column_map
        fallback = {
            "序号": 0, "申请单编号": 1, "统一社会信用代码": 2, "单位名称": 3,
            "申请单类型": 4, "申请卡类型": 5, "数据来源": 6, "申请单状态": 7,
            "申请时间": 8, "受理人姓名": 9, "受理时间": 10, "制卡机构": 11,
            "操作提醒": 12, "人脸核验结果": 13,
        }
        try:
            headers = [
                (th.text or "").strip()
                for th in self.driver.find_elements(
                    By.XPATH, "//table[@id='table']/thead/tr[last()]/th")
            ]
            mapping = {}
            for idx, title in enumerate(headers):
                field = HEADER_TO_FIELD.get(title)
                if field and field not in mapping:
                    mapping[field] = idx
            if "申请单编号" in mapping and "单位名称" in mapping:
                self.log(f"  ℹ️ 列表列映射：{mapping}")
                self._column_map = mapping
                return mapping
        except Exception as e:  # noqa: BLE001
            self.log(f"  ⚠️ 读取表头失败（{e}），使用内置列顺序")
        self._column_map = fallback
        return fallback

    # ---- 列表页 ----
    def safe_click(self, element):
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});", element)
            time.sleep(0.2)
            element.click()
        except (ElementClickInterceptedException, StaleElementReferenceException):
            self.driver.execute_script("arguments[0].click();", element)

    def wait_table_loaded(self, timeout=15):
        try:
            WebDriverWait(self.driver, timeout).until(
                EC.invisibility_of_element_located((By.CLASS_NAME, "fixed-table-loading")))
        except TimeoutException:
            pass
        time.sleep(0.8)

    def date_text(self):
        """按申请时间的时间段文本（页面对应 #laydateinput）。"""
        if not self.date_start:
            return ""
        end = self.date_end or self.date_start
        return f"{self.date_start} 至 {end}"

    def accept_date_text(self):
        """按受理时间的时间段文本（页面对应 #laydateinputAccept）。"""
        if not self.accept_date_start:
            return ""
        end = self.accept_date_end or self.accept_date_start
        return f"{self.accept_date_start} 至 {end}"

    def date_summary(self):
        parts = []
        if self.date_text():
            parts.append(f"申请时间={self.date_text()}")
        if self.accept_date_text():
            parts.append(f"受理时间={self.accept_date_text()}")
        return " | ".join(parts) or "不限"

    def _apply_filters_by_click(self):
        for sel_id, value in (("apfType", APF_TYPE), ("status", self.status),
                              ("apfCardType", self.card_type),
                              ("acceptance", self.acceptance)):
            if not value:
                continue
            try:
                el = self.driver.find_element(By.ID, sel_id)
                if el.get_attribute("disabled"):
                    continue
                el.click()
                time.sleep(0.3)
                self.driver.find_element(
                    By.XPATH, f"//select[@id='{sel_id}']/option[@value='{value}']").click()
                time.sleep(0.3)
            except Exception as e:  # noqa: BLE001
                self.log(f"    （{sel_id} 设置跳过：{e}）")

    def apply_filters(self):
        detail = {}
        for attempt in range(3):
            try:
                time.sleep(1)
                self.wait.until(EC.presence_of_element_located((By.ID, "searchBtn")))
                try:
                    raw = self.run_async_js(FILTER_JS, {
                        "apfType": self.apf_type,
                        "status": self.status,
                        "apfCardType": self.card_type,
                        "acceptance": self.acceptance or "",
                        "applyDateText": self.date_text(),
                        "acceptDateText": self.accept_date_text(),
                    }, timeout=30)
                    if raw:
                        parsed = _json.loads(raw)
                        if parsed.get("ok"):
                            detail = parsed.get("detail") or {}
                    self.log(f"  ℹ️ 筛选设置：{detail}")
                except Exception as e:  # noqa: BLE001
                    self.log(f"  ⚠️ JS 设置筛选失败（{e}），退回点击方式")
                    self._apply_filters_by_click()

                if str(detail.get("acceptance", "")).startswith("disabled"):
                    self.log(f"  ℹ️ 制卡机构由页面预置为「{detail.get('acceptanceText', '')}」"
                             f"（{detail.get('acceptanceValue', '')}），按页面默认值查询")

                self.throttle.wait("列表查询")
                self.driver.find_element(By.ID, "searchBtn").click()
                self.wait_table_loaded()
                time.sleep(1)
                return True
            except Exception as e:  # noqa: BLE001
                self.log(f"设置筛选条件第{attempt + 1}次尝试失败: {e}")
                time.sleep(2)
        return False

    def reset_to_list_page(self):
        self.throttle.wait("重新加载列表页")
        self.driver.get(QUERY_URL)
        time.sleep(2)
        try:
            self.wait.until(EC.presence_of_element_located((By.ID, "apfType")))
        except Exception:
            self.log("⚠️ 加载查询页面失败")
            return False
        return self.apply_filters()

    def click_next_page(self):
        try:
            next_li = self.driver.find_element(
                By.XPATH, "//li[contains(@class,'page-next')]")
            cls = next_li.get_attribute("class") or ""
            if "disabled" in cls:
                return False
            clicked = False
            try:
                next_a = next_li.find_element(By.TAG_NAME, "a")
                if "disabled" not in (next_a.get_attribute("class") or ""):
                    self.safe_click(next_a)
                    clicked = True
            except NoSuchElementException:
                pass
            if not clicked:
                self.safe_click(next_li)
            time.sleep(1.3)
            self.wait_table_loaded()
            return True
        except NoSuchElementException:
            return False

    def go_to_page(self, target_page):
        self.log(f"  🔄 翻到第 {target_page} 页...")
        for retry in range(MAX_PAGE_RETRY):
            if self.stop_flag():
                return False
            try:
                if not self.reset_to_list_page():
                    self.log(f"  第{retry + 1}次重置失败")
                    time.sleep(2)
                    continue
                if target_page == 1:
                    return True
                for i in range(target_page - 1):
                    if not self.click_next_page():
                        raise Exception(f"翻到第 {i + 2} 页失败")
                return True
            except Exception as e:  # noqa: BLE001
                self.log(f"  翻到第 {target_page} 页失败（第{retry + 1}次）：{e}")
                time.sleep(2)
        return False

    def get_rows(self):
        mapping = self.get_column_map()
        rows = []
        for i, tr in enumerate(
                self.driver.find_elements(By.XPATH, "//table[@id='table']/tbody/tr")):
            tds = tr.find_elements(By.TAG_NAME, "td")
            if len(tds) < 2:
                continue
            item = {"row_index": i}
            for field in HEADER_TO_FIELD.values():
                idx = mapping.get(field)
                item[field] = (tds[idx].text or "").strip() if idx is not None and idx < len(tds) else ""
            if item.get("申请单编号"):
                rows.append(item)
        return rows

    # ---- 各接口 ----
    def build_list_payload(self, page, variant=0):
        """构造列表查询请求体（接口备用路径）。

        参数名与页面 queryParams() 完全一致；日期按 date_basis 分别填
        startTime/endTime（申请时间）或 startTimeAccept/endTimeAccept（受理时间）。
        """
        apply_start = self.date_start or ""
        apply_end = self.date_end or self.date_start or ""
        acc_start = self.accept_date_start or ""
        acc_end = self.accept_date_end or self.accept_date_start or ""
        if self.date_basis == "accept":
            apply_start = apply_end = ""
        else:
            acc_start = acc_end = ""
        base = {
            "currentPage": page,
            "pageSize": LIST_PAGE_SIZE,
            "unitedNo": "",
            "apfSeqNo": "",
            "entFullName": "",
            "apfType": self.apf_type,
            "status": self.status,
            "acceptanceRaCode": self.acceptance or "",
            "districtCode": "",
            "concatMobile": "",
            "concatIdNumber": "",
            "apfCardType": self.card_type or "",
            "sourceType": "",
            "acceptOpName": "",
            "startTime": apply_start,
            "endTime": apply_end,
            "startTimeAccept": acc_start + (" 00:00:00" if acc_start else ""),
            "endTimeAccept": acc_end + (" 23:59:59" if acc_end else ""),
        }
        return base

    VARIANTS = (
        "startTime/endTime",
        "applyTimeBegin/applyTimeEnd",
        "beginDate/endDate",
        "applyTimeStart/applyTimeStop",
        "startApplyTime/endApplyTime",
        "全部日期字段一起发",
    )

    def fetch_list_page(self, page, variant=None):
        """调列表接口取一页。返回 (是否成功, [行...], 附加信息)。"""
        if variant is None:
            variant = self._variant
        try:
            raw = self.run_async_js(LIST_API_JS, self.build_list_payload(page, variant), timeout=60)
        except Exception as e:  # noqa: BLE001
            self.log(f"  ⚠️ 列表接口调用异常：{e}")
            return False, [], {}
        if not raw:
            return False, [], {}
        if looks_rate_limited(raw):
            self.throttle.penalize("列表接口返回频控文案")
            return False, [], {}
        try:
            data = _json.loads(raw)
        except Exception:
            return False, [], {}
        if not data.get("ok"):
            self.log(f"  ⚠️ 列表接口未按预期返回：{str(data)[:200]}")
            return False, [], {}
        if str(data.get("resultCode")) not in ("0000", "0", "None", ""):
            self.log(f"  ⚠️ 列表接口返回码 {data.get('resultCode')}：{data.get('message')}")
            return False, [], {}
        return True, (data.get("rows") or []), {"total": data.get("total"),
                                                "count": data.get("count")}

    def _count_matching(self, raw_rows):
        rows = [self.normalize_list_row(r) for r in raw_rows]
        matched = []
        for r in rows:
            ok, _ = self._row_matches(r)
            if ok:
                matched.append(r)
        return rows, matched

    def probe_filter_params(self):
        """用第 1 页数据试探哪组日期参数名真正生效（只在服务端未过滤时执行）。

        返回 True 表示找到生效的参数组；整组数据本身没有匹配项时也返回 True。
        """
        if not (self.date_start or self.status):
            return True
        for idx, name in enumerate(self.VARIANTS):
            if self.stop_flag():
                return False
            self.throttle.wait(f"参数试探 {name}")
            ok, raw_rows, _meta = self.fetch_list_page(1, variant=idx)
            if not ok or not raw_rows:
                continue
            _rows, matched = self._count_matching(raw_rows)
            if matched:
                self._variant = idx
                self.log(f"  ✅ 确认生效的筛选参数：{name}（本页命中 {len(matched)} 条）")
                return True
            self.log(f"  · 参数组 {name} 未命中，继续尝试 ...")
        self.log("  ⚠️ 所有日期参数命名都未命中：可能是所选条件下确实没有数据，"
                 "或该状态/日期组合为空。已按客户端过滤严格导出。")
        return False

    @staticmethod
    def normalize_list_row(raw):
        """映射成表格列。原始值另存 _接口 前缀列，避免映射不准时丢数据。"""
        def pick(*keys):
            for k in keys:
                v = raw.get(k)
                if v is not None and str(v).strip() != "":
                    return str(v).strip()
            return ""

        # 去掉内部字段后的原始行
        raw_clean = {k: v for k, v in raw.items() if not str(k).startswith("_")}

        # 接口只返回码值时，用内置映射转成中文（与页面显示一致）
        def cn(code, table):
            c = str(code or "").strip()
            return table.get(c, c)

        row = {
            "序号": pick("index", "seqNo", "rowNo"),
            "申请单编号": pick("apfSeqNo"),
            "统一社会信用代码": pick("unitedNo", "unitedNoStr"),
            "单位名称": pick("entFullName", "entName"),
            "申请单类型": pick("apfTypeName") or cn(pick("apfType"), APF_TYPE_NAME_BY_CODE),
            "申请卡类型": (pick("apfCardTypeName", "apfCardTypeDesc")
                       or cn(pick("apfCardType"), CARD_TYPE_NAME_BY_CODE)),
            "数据来源": pick("sourceTypeName") or cn(pick("sourceType"), SOURCE_TYPE_NAME_BY_CODE),
            "申请单状态": (pick("statusName", "statusDesc")
                       or cn(pick("status"), STATUS_NAME_BY_CODE)),
            "申请时间": pick("applyTime", "apfTime", "applyDate", "createTime"),
            "受理人姓名": pick("acceptOpName", "acceptor", "acceptName"),
            "受理时间": pick("acceptTime", "acceptanceTime"),
            "制卡机构": pick("acceptanceRaName", "acceptanceRa", "raName"),
            "操作提醒": pick("faceScanStsName", "faceScanSts", "remind"),
            "人脸核验结果": pick("faceScanStsName", "faceScanSts"),
            # ---- 接口原始值留档（便于核对字段映射）----
            "_接口_申请单编号": pick("apfSeqNo"),
            "_接口_状态码": pick("status"),
            "_接口_状态名": pick("statusName", "statusDesc"),
            "_接口_卡类型码": pick("apfCardType"),
            "_接口_卡类型名": pick("apfCardTypeName", "apfCardTypeDesc"),
            "_接口_申请时间": pick("applyTime", "apfTime", "applyDate", "createTime"),
            "_接口_单位名称": pick("entFullName", "entName"),
            "_接口_原始行JSON": _json.dumps(raw_clean, ensure_ascii=False),
        }
        return row

    def fetch_operators(self, seq, timeout=API_TIMEOUT):
        try:
            raw = self.run_async_js(OP_API_JS, seq, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            self.log(f"    ⚠️ 操作员接口调用异常：{e}")
            return False, []
        if not raw or looks_rate_limited(raw):
            if raw and looks_rate_limited(raw):
                self.throttle.penalize("操作员接口返回频控文案")
            return False, []
        try:
            data = _json.loads(raw)
        except Exception:
            return False, []
        if not data.get("ok"):
            return False, []
        return True, [self.normalize_operator(x) for x in (data.get("list") or [])]

    def fetch_operators_dom(self):
        try:
            raw = self.run_async_js(OPERATOR_TABLE_JS)
            data = _json.loads(raw)
        except Exception:
            return None
        if not data or not data.get("ok"):
            return None
        return [self.normalize_operator(x) for x in (data.get("rows") or [])]

    @staticmethod
    def normalize_operator(item):
        id_type_name = (item.get("idTypeName") or "").strip()
        if not id_type_name:
            id_type_name = ID_TYPE_NAMES.get(str(item.get("idType") or "").strip(), "")
        return {
            "姓名": (item.get("name") or "").strip(),
            "证件类型": id_type_name,
            "证件号码": (item.get("idNumber") or "").strip(),
            "电话": (item.get("mobile") or "").strip(),
            # opSeqNo 是内部序号，不是实体卡号（卡号来自办结接口）
            "内部序号": (item.get("opSeqNo") or "").strip(),
            "卡号": "",
            "受理状态": (item.get("aprStatus") or "").strip(),
            "制卡状态": (item.get("cardState") or "").strip(),
            "人脸核验状态": (item.get("faceScanSts") or "").strip(),
            "照片文件数": len(item.get("files") or []),
        }

    @staticmethod
    def empty_operator_fields(requested=False, source="无可用数据源"):
        return {
            "操作员信息状态": "申请了操作员卡但未取到明细" if requested else "未申请操作员卡",
            "操作员数量": 0,
            "操作员姓名": "", "操作员证件类型": "", "操作员证件号码": "",
            "操作员电话": "", "操作员卡号": "", "操作员_内部序号": "",
            "操作员_明细": "", "操作员_JSON": "", "操作员_数据来源": source,
        }

    def collect_operator_fields(self, row, seq):
        requested = "操作员卡" in (row.get("申请卡类型") or "")
        self.throttle.wait(f"操作员接口 {seq}")
        ok, ops = self.fetch_operators(seq)
        if ok:
            source = "接口 initOpAuditPage"
        else:
            dom_ops = self.fetch_operators_dom()
            ops, source = (dom_ops, "DOM legalTbale") if dom_ops is not None else ([], "无可用数据源")

        if not ops:
            return self.empty_operator_fields(requested, source)

        def join(key):
            return "、".join(o[key] for o in ops if o.get(key))

        return {
            "操作员信息状态": f"正常（{len(ops)} 名操作员）",
            "操作员数量": len(ops),
            "操作员姓名": join("姓名"),
            "操作员证件类型": join("证件类型"),
            "操作员证件号码": join("证件号码"),
            "操作员电话": join("电话"),
            "操作员卡号": "",
            "操作员_内部序号": join("内部序号"),
            "操作员_明细": " | ".join(
                "{name}({idt}) 证件:{idn} 电话:{tel} 序号:{sq}".format(
                    name=o["姓名"] or "未命名", idt=o["证件类型"] or "-",
                    idn=o["证件号码"] or "-", tel=o["电话"] or "-",
                    sq=o["内部序号"] or "-")
                for o in ops),
            "操作员_JSON": _json.dumps(ops, ensure_ascii=False),
            "操作员_数据来源": source,
        }

    def fetch_apf_info(self, seq, timeout=API_TIMEOUT):
        try:
            raw = self.run_async_js(APF_INFO_API_JS, seq, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            self.log(f"    ⚠️ 详情接口调用异常：{e}")
            return False, None
        if not raw:
            return False, None
        if looks_rate_limited(raw):
            self.throttle.penalize("详情接口返回频控文案")
            return False, None
        try:
            data = _json.loads(raw)
        except Exception:
            return False, None
        if not data.get("ok") or not data.get("apfInfo"):
            return False, None
        return True, data["apfInfo"]

    @staticmethod
    def apf_info_to_detail(info):
        def pick(*keys):
            for k in keys:
                v = info.get(k)
                if v is not None and str(v).strip() != "":
                    return str(v).strip()
            return ""

        addr_parts = " ".join(
            str(info.get(k) or "").strip() for k in ("province", "city", "district")).strip()
        ent_address = pick("entAddress") or addr_parts
        detail_address = "  ".join(x for x in (addr_parts, ent_address) if x)
        return {
            "经办人": pick("contactName"),
            "经办人身份证": pick("contactIdNumber"),
            "经办人电话": pick("contactMobile"),
            "企业名称": pick("entFullName"),
            "统一社会信用代码": pick("unitedNo"),
            "企业地址": ent_address,
            "企业地址（含省市区）": detail_address,
            "法定代表人姓名": pick("lawManName"),
            "法人身份证类型": pick("lawManIdTypeName", "lawManIdType"),
            "法人身份证号码": pick("lawManIdNumber"),
            "法人身份证有效期起": pick("lawManIdIssueDate"),
            "法人身份证有效期止": pick("lawManIdExpireDate"),
            "法人电话": pick("lawManMobile"),
            "法人国籍": pick("lawManNationName", "lawManNation"),
            "法人内部序号": pick("lawManOpSeqNo"),
            "法人申请单序号": pick("lawManApdSeqNo"),
            "备注": pick("remarks"),
            "申请单_apfInfo字段数": len(info.keys()),
            "申请单_apfInfo原始JSON": _json.dumps(info, ensure_ascii=False),
        }

    def fetch_finish_info(self, seq, timeout=API_TIMEOUT):
        self.throttle.wait(f"办结接口 {seq}")
        try:
            raw = self.run_async_js(FINISH_API_JS, seq, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            self.log(f"    ⚠️ 办结接口调用异常：{e}")
            return False, None
        if not raw:
            return False, None
        if looks_rate_limited(raw):
            self.throttle.penalize("办结接口返回频控文案")
            return False, None
        try:
            data = _json.loads(raw)
        except Exception:
            return False, None
        if not data.get("ok") or not data.get("applyInfo"):
            return False, None
        return True, data["applyInfo"]

    @staticmethod
    def empty_finish_fields():
        return {"法人卡号": "", "法人卡号_来源": "办结接口不可用",
                "法人卡号_姓名": "", "法人卡制卡状态": "",
                "操作员卡号_办结页": "", "办结页状态": "",
                "办结页_操作员卡数": "", "办结页核实名单": "",
                "_op_card_by_name": {}}

    @staticmethod
    def finish_info_to_fields(info):
        card_list = info.get("opCardResList") or []
        by_name = {}
        for item in card_list:
            name = (item.get("opName") or "").strip()
            code = (item.get("icCode") or "").strip()
            if name and code and name not in by_name:
                by_name[name] = code
        return {
            "法人卡号": (info.get("legalIcCode") or "").strip(),
            "法人卡号_来源": "办结接口 initFinishPage2",
            "法人卡号_姓名": (info.get("legalName") or "").strip(),
            "法人卡制卡状态": (info.get("legalCard") or "").strip(),
            "操作员卡号_办结页": "、".join(
                "{}({})".format((i.get("opName") or "").strip(), (i.get("icCode") or "").strip())
                for i in card_list),
            "办结页状态": (info.get("pageState") or "").strip(),
            "办结页_操作员卡数": "{}/{}".format(
                info.get("opCardPassNum", ""), info.get("opCardNum", "")),
            "办结页核实名单": _json.dumps(card_list, ensure_ascii=False),
            "_op_card_by_name": by_name,
        }

    def collect_finish_fields(self, seq):
        """办结页：真正的法人卡号 / 操作员卡号（失败时返回空字段）。"""
        ok, info = self.fetch_finish_info(seq)
        if not ok:
            return self.empty_finish_fields()
        return self.finish_info_to_fields(info)

    @staticmethod
    def apply_card_numbers(op_fields, finish_fields):
        by_name = finish_fields.pop("_op_card_by_name", {}) or {}
        names = [n for n in (op_fields.get("操作员姓名") or "").split("、") if n]
        if names:
            cards = [by_name.get(n, "") for n in names]
            if any(cards):
                op_fields["操作员卡号"] = "、".join(cards)
        try:
            parsed = _json.loads(op_fields.get("操作员_JSON") or "[]")
        except Exception:
            parsed = []
        for item in parsed:
            item["卡号"] = by_name.get((item.get("姓名") or "").strip(), "")
        if parsed:
            op_fields["操作员_JSON"] = _json.dumps(parsed, ensure_ascii=False)
            op_fields["操作员_明细"] = " | ".join(
                "{name}({idt}) 证件:{idn} 电话:{tel} 卡号:{card}".format(
                    name=o.get("姓名") or "未命名", idt=o.get("证件类型") or "-",
                    idn=o.get("证件号码") or "-", tel=o.get("电话") or "-",
                    card=o.get("卡号") or "-")
                for o in parsed)
        return op_fields

    # ---- 人脸核验 ----
    def wait_for_table_rows(self, timeout=25):
        """等待列表页表格渲染出行（人脸核验按钮在表格里，不是接口数据）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.driver.find_elements(
                        By.XPATH, "//table[@id='table']/tbody/tr"):
                    return True
            except Exception:
                pass
            time.sleep(0.5)
        return False

    def wait_for_row(self, seq, budget=6.0):
        """定位序号所在行。

        bootstrap-table 会生成固定列副本，同一个序号可能命中 2 个 tr，
        这里优先取主表体（.fixed-table-body 内、且行内确有按钮的那一个）。
        """
        deadline = time.time() + max(0.0, budget)
        xpath = (f"//table[@id='table']/tbody/tr[td[normalize-space()='{seq}']]"
                 f" | //div[contains(@class,'fixed-table-body')]//table/tbody/tr[td[normalize-space()='{seq}']]")
        while True:
            try:
                els = self.driver.find_elements(By.XPATH, xpath)
                for tr in els:
                    try:
                        if not tr.is_displayed():
                            continue
                        if tr.find_elements(By.XPATH, ".//button"):
                            return tr
                    except StaleElementReferenceException:
                        continue
                if els:
                    # 有行但没有按钮（可能该单无需核验），返回第一个可见行
                    for tr in els:
                        try:
                            if tr.is_displayed():
                                return tr
                        except StaleElementReferenceException:
                            continue
            except Exception:
                pass
            if time.time() >= deadline:
                return None
            time.sleep(0.5)

    def find_face_button(self, row):
        try:
            return row.find_element(By.XPATH, ".//button[contains(@class,'faceScanDetails')]")
        except NoSuchElementException:
            return None

    def get_active_layer(self):
        try:
            for l in self.driver.find_elements(
                    By.XPATH, "//div[contains(@class,'layui-layer-iframe')]"):
                try:
                    if l.is_displayed():
                        return l
                except StaleElementReferenceException:
                    continue
        except Exception:
            pass
        return None

    def close_face_modal(self):
        layer = self.get_active_layer()
        if layer is None:
            return False
        try:
            self.safe_click(layer.find_element(
                By.XPATH, ".//a[contains(@class,'layui-layer-close')]"))
            time.sleep(0.8)
            try:
                WebDriverWait(self.driver, 5).until(EC.staleness_of(layer))
            except TimeoutException:
                pass
            return True
        except Exception:
            try:
                self.driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
                time.sleep(0.8)
            except Exception:
                pass
            return False

    def fetch_face_verification(self):
        names, results, details = [], [], []
        try:
            layer = None
            for _ in range(20):
                layer = self.get_active_layer()
                if layer:
                    break
                time.sleep(0.3)
            if layer is None:
                return {"人脸核验_人员姓名": "", "人脸核验_结果": "", "人脸核验_明细": ""}

            self.driver.switch_to.frame(layer.find_element(By.TAG_NAME, "iframe"))
            time.sleep(1.2)
            try:
                tab = WebDriverWait(self.driver, 10).until(EC.element_to_be_clickable(
                    (By.XPATH, "//span[@data-target='face-verification-checklist']")))
                self.safe_click(tab)
                time.sleep(0.8)
            except Exception:
                pass
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.visibility_of_element_located((By.ID, "face_table")))
            except TimeoutException:
                pass
            try:
                WebDriverWait(self.driver, 8).until(EC.invisibility_of_element_located((
                    By.XPATH,
                    "//table[@id='face_table']/ancestor::div[contains(@class,'fixed-table-container')]"
                    "//div[contains(@class,'fixed-table-loading')]")))
            except TimeoutException:
                pass
            time.sleep(0.6)

            headers = [(th.text or "").strip() for th in self.driver.find_elements(
                By.XPATH, "//table[@id='face_table']/thead//th")]

            def col(*kw):
                for i, h in enumerate(headers):
                    if all(k in h for k in kw):
                        return i
                return -1

            i_name = col("姓名")
            i_type = col("证件") if col("证件") >= 0 else col("类型")
            i_result = col("结果") if col("结果") >= 0 else col("状态")
            if i_name < 0:
                i_name, i_type, i_result = 1, 2, 5

            for r in self.driver.find_elements(By.XPATH, "//table[@id='face_table']/tbody/tr"):
                tds = r.find_elements(By.TAG_NAME, "td")
                if len(tds) <= i_name:
                    continue
                name = tds[i_name].text.strip()
                ptype = tds[i_type].text.strip() if 0 <= i_type < len(tds) else ""
                result = tds[i_result].text.strip() if 0 <= i_result < len(tds) else ""
                if name and "没有找到" not in name:
                    names.append(name)
                    results.append(result)
                    details.append(f"{name}({ptype}):{result}")
        except Exception as e:  # noqa: BLE001
            self.log(f"    读取人脸核验失败: {e}")
        finally:
            try:
                self.driver.switch_to.default_content()
            except Exception:
                pass
        self.close_face_modal()
        return {
            "人脸核验_人员姓名": "、".join(names),
            "人脸核验_结果": "、".join(results),
            "人脸核验_明细": " | ".join(details),
        }

    # ---- 失败重试 ----
    def _recover_context(self):
        """刷新列表页，恢复被挂起或已失效的 JS 上下文（超时后常见）。"""
        if self.crawl_mode not in ("page", "auto"):
            return False
        try:
            self.log("    🔄 刷新页面以恢复会话上下文 ...")
            self.driver.get(QUERY_URL)
            time.sleep(2.5)
            self.wait.until(EC.presence_of_element_located((By.ID, "searchBtn")))
            return True
        except Exception as e:  # noqa: BLE001
            self.log(f"    ⚠️ 刷新页面失败：{str(e)[:80]}")
            return False

    def _with_retry(self, desc, fn, is_ok, retries=None):
        """执行 fn()；结果不合格或抛异常时按退避自动重试。

        retries=None 时用 self.retry_times（默认 2 次，即最多尝试 3 次）。
        偶发的 script timeout / 请求挂起通常一次重试即可恢复。
        """
        if retries is None:
            retries = getattr(self, "retry_times", INCOMPLETE_RETRY)
        retries = max(0, int(retries))
        result = None
        for i in range(retries + 1):
            if self.stop_flag():
                return result
            try:
                result = fn()
            except Exception as e:  # noqa: BLE001
                msg = str(e)[:90]
                self.log(f"    ⚠️ {desc} 异常：{msg}")
                if i < retries:
                    wait = RETRY_BACKOFF * (i + 1)
                    self.log(f"    ↻ {desc} {wait:.0f}s 后重试（{i + 1}/{retries}）")
                    self._recover_context()
                    time.sleep(wait)
                continue
            try:
                good = bool(is_ok(result))
            except Exception:
                good = False
            if good:
                if i:
                    self.log(f"    ↻ {desc} 第 {i} 次重试成功")
                return result
            if i < retries:
                wait = RETRY_BACKOFF * (i + 1)
                self.log(f"    ↻ {desc} 未取到数据，{wait:.0f}s 后重试（{i + 1}/{retries}）")
                self._recover_context()
                time.sleep(wait)
        return result

    def _try_detail(self, seq):
        ok, info = self.fetch_apf_info(seq)
        return info if ok else None

    def _try_finish(self, seq):
        ok, info = self.fetch_finish_info(seq)
        return info if ok else None

    # ---- 单条处理 ----
    def process_row(self, row):
        seq = row.get("申请单编号", "")
        requested_op = "操作员卡" in (row.get("申请卡类型") or "")
        op_result = self._with_retry(
            f"操作员接口 {seq}",
            lambda: self.collect_operator_fields(row, seq),
            lambda r: (r or {}).get("操作员_数据来源") not in ("无可用数据源", None),
        )
        op_fields = op_result or self.empty_operator_fields(requested_op)

        face_info = {"人脸核验_人员姓名": "", "人脸核验_结果": "", "人脸核验_明细": ""}
        try:
            tr = self.wait_for_row(seq, self.row_wait_budget)
            if tr is None:
                self.log(f"    ⚠️ 列表页未渲染出 {seq} 所在行（人脸核验按钮在表格里），跳过人脸核验")
                self.log("       （法人/操作员/卡号等字段走接口，不受影响）")
            else:
                btn = self.find_face_button(tr)
                if btn is None:
                    if self.face_missing_logged < 3:
                        self.log(f"    ℹ️ 行内没有人脸核验按钮（该单可能无需核验），跳过")
                        self.face_missing_logged += 1
                else:
                    self.safe_click(btn)
                    self.throttle.wait(f"人脸核验弹窗 {seq}")
                    time.sleep(1.5)
                    face_info = self.fetch_face_verification()
        except (NoSuchElementException, StaleElementReferenceException):
            self.log(f"    ⚠️ 序号 {seq} 定位行失败（人脸核验），跳过该步")
        except Exception as e:  # noqa: BLE001
            self.log(f"    人脸核验处理失败：{e}")
            try:
                self.driver.switch_to.default_content()
            except Exception:
                pass
            self.close_face_modal()

        detail = {}
        self.throttle.wait(f"详情接口 {seq}")
        info = self._with_retry(f"详情接口 {seq}",
                                lambda: self._try_detail(seq),
                                lambda r: bool(r))
        ok_detail = bool(info)
        if ok_detail:
            detail = self.apf_info_to_detail(info)
            detail["详情_数据来源"] = "接口 apfAuditPageInfo"
        else:
            detail = {k: "" for k in (
                "经办人", "经办人身份证", "经办人电话", "企业名称", "企业地址",
                "企业地址（含省市区）", "法定代表人姓名", "法人身份证类型",
                "法人身份证号码", "法人身份证有效期起", "法人身份证有效期止",
                "法人电话", "法人国籍", "法人内部序号", "法人申请单序号", "备注")}
            detail["详情_数据来源"] = "无可用数据源"

        # 只有「已处理/强制办结」才应该有办结数据；其它状态取不到属正常，
        # 因此不做重试、也不计入「不完整」，避免误判和无效等待
        expect_finish = self.status in FINISH_REQUIRED_STATUS
        finish_info = self._with_retry(f"办结接口 {seq}",
                                       lambda: self._try_finish(seq),
                                       lambda r: bool(r),
                                       retries=(self.retry_times if expect_finish else 0))
        ok_finish = bool(finish_info)
        finish_fields = (self.finish_info_to_fields(finish_info) if ok_finish
                         else self.empty_finish_fields())
        op_fields = self.apply_card_numbers(op_fields, finish_fields)

        # ★ 数据完整性标记：区分「真的取到了」与「接口失败留空」
        #    判定依据是接口是否成功返回数据对象，与字段本身是否为空无关
        lacks = []
        if not ok_detail:
            lacks.append("详情")
        if not ok_finish and expect_finish:
            lacks.append("办结")
        detail["数据完整性"] = "完整" if not lacks else ("不完整：" + "/".join(lacks) + "接口失败")

        self.log(f"    📄 法人：{detail.get('法定代表人姓名') or '（空）'} "
                 f"证件:{detail.get('法人身份证号码') or '-'} "
                 f"电话:{detail.get('法人电话') or '-'}")
        self.log(f"    💳 法人卡号:{finish_fields.get('法人卡号') or '-'} "
                 f"操作员卡号:{op_fields.get('操作员卡号') or '-'}")
        if lacks:
            self.log(f"    ⚠️ 本条数据不完整（{'/'.join(lacks)}接口失败），相关字段为空")
        return {**row, **face_info, **op_fields, **finish_fields, **detail}

    # ---- 保存 ----
    def _report_incomplete(self):
        if not self.incomplete_count and not self.aborted:
            return
        if self.incomplete_count:
            self.log(f"⚠️ 注意：本次有 {self.incomplete_count} 条数据不完整"
                     f"（详情或办结接口调用失败，相关字段为空）")
            self.log("   这些行在 Excel 的「数据完整性」列有标记，建议重新跑一次该状态。")
        if self.aborted:
            self.log("⛔ 本次因「连续多条数据不完整」提前停止，可能是登录会话失效（卡被拔出/超时）。")
            self.log("   请重新插卡登录后再执行一次同样命令。")

    def save(self, data=None, quiet=False):
        data = self.all_data if data is None else data
        if not quiet:
            self._report_incomplete()
        if not data:
            self.log("⚠️ 没有抓到任何符合条件的记录，因此不会生成 Excel 文件。")
            self.log(f"   筛选条件：状态={self.status_label}、"
                     f"申请时间={self.date_text() or '不限'}、"
                     f"卡类型={self.card_type or '全部'}")
            self.log("   如果这个条件下确实应该有数据，请把这段日志发给我们。")
            return None
        df = pd.DataFrame(data)
        existing = [c for c in COLS if c in df.columns]
        extra = [c for c in df.columns if c not in existing]
        df = df[existing + extra]
        path = self.output_file
        # 先确保目标目录存在，否则 pandas 会直接报错
        out_dir_abs = os.path.dirname(os.path.abspath(path))
        try:
            os.makedirs(out_dir_abs, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            self.log(f"⚠️ 无法创建输出目录 {out_dir_abs}：{e}")
            return None
        try:
            df.to_excel(path, index=False)
            if not quiet:
                self.log(f"✅ 已保存 {len(data)} 条 → {os.path.abspath(path)}")
            return path
        except PermissionError:
            alt = os.path.splitext(path)[0] + f"_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
            try:
                df.to_excel(alt, index=False)
                self.log(f"⚠️ 文件被 Excel 占用，已另存为 {os.path.abspath(alt)}")
                return alt
            except Exception as e2:  # noqa: BLE001
                self.log(f"⚠️ 保存失败：{e2}")
                return None
        except Exception as e:  # noqa: BLE001
            self.log(f"⚠️ 保存失败：{e}")
            return None

    # ---- 页面驱动（在制卡系统页面里筛选 → 点查询 → 读表格数据）----
    def page_apply_filters(self):
        """在页面筛选控件里设置条件，并回读确认真的设进去了。"""
        want = {
            "apfType": self.apf_type,
            "status": self.status,
            "apfCardType": self.card_type or "",
            "acceptance": self.acceptance or "",
            "applyDateText": self.date_text(),
            "acceptDateText": self.accept_date_text(),
        }
        try:
            raw = self.run_async_js(FILTER_JS, want, timeout=30)
        except Exception as e:  # noqa: BLE001
            self.log(f"  ❌ 设置页面筛选控件失败：{e}")
            return False
        if not raw:
            return False
        data = _json.loads(raw)
        if not data.get("ok"):
            self.log(f"  ❌ 设置页面筛选控件失败：{data}")
            return False

        rb = data.get("readback") or {}
        self.log(f"  ⚙️  页面控件已设置：类型={rb.get('apfType')!r} 状态={rb.get('status')!r} "
                 f"卡类型={rb.get('apfCardType')!r}")
        self.log(f"      申请时间框={rb.get('applyDate')!r}  受理时间框={rb.get('acceptDate')!r}")

        ok = True
        if self.apf_type and rb.get("apfType") != self.apf_type:
            self.log(f"  ❌ 申请单类型未设置成功（期望 {self.apf_type!r}，实际 {rb.get('apfType')!r}）")
            ok = False
        if self.status and rb.get("status") != self.status:
            self.log(f"  ❌ 申请单状态未设置成功（期望 {self.status!r}，实际 {rb.get('status')!r}）")
            ok = False
        if self.date_text() and rb.get("applyDate") != self.date_text():
            self.log(f"  ❌ 申请时间未设置成功（期望 {self.date_text()!r}，实际 {rb.get('applyDate')!r}）")
            ok = False
        if self.accept_date_text() and rb.get("acceptDate") != self.accept_date_text():
            self.log(f"  ❌ 受理时间未设置成功（期望 {self.accept_date_text()!r}，"
                     f"实际 {rb.get('acceptDate')!r}）")
            ok = False
        return ok

    def page_search(self):
        """点页面「查询」并等表格刷新。"""
        try:
            raw = self.run_async_js(SEARCH_JS, timeout=40)
        except Exception as e:  # noqa: BLE001
            self.log(f"  ⚠️ 点击查询失败：{e}")
            return False
        if not raw:
            return False
        d = _json.loads(raw)
        if not d.get("ok"):
            self.log(f"  ⚠️ 查询结果异常：{d}")
            return False
        after = d.get("after") or {}
        self.log(f"  🔎 查询完成（等待 {d.get('waited')}ms）：totalRows={after.get('total')} "
                 f"本页 {after.get('rows')} 条，pageSize={after.get('pageSize')}")
        return True

    def page_read_table(self, page_size=0):
        """读页面表格数据模型。page_size>0 时先改每页条数并等重载完成。"""
        if page_size:
            try:
                raw = self.run_async_js(SET_PAGE_SIZE_JS, page_size, timeout=40)
                if raw:
                    d = _json.loads(raw)
                    if d.get("changed"):
                        self.log(f"  📄 每页条数已改为 {d.get('pageSize')}"
                                 f"（等待 {d.get('waited')}ms，本页 {d.get('rows')} 条）")
                    elif not d.get("ok"):
                        self.log(f"  ⚠️ 调整每页条数未确认成功：{d}")
            except Exception as e:  # noqa: BLE001
                self.log(f"  ⚠️ 调整每页条数异常：{e}")
        try:
            raw = self.run_async_js(READ_TABLE_JS, timeout=40)
        except Exception as e:  # noqa: BLE001
            self.log(f"  ⚠️ 读取页面表格失败：{e}")
            return 0, []
        if not raw:
            return 0, []
        d = _json.loads(raw)
        if not d.get("ok"):
            self.log(f"  ⚠️ 读取页面表格失败：{d}")
            return 0, []
        return d.get("total") or 0, (d.get("rows") or [])

    def page_goto(self, target):
        """用 bootstrap-table API 翻页。"""
        try:
            raw = self.run_async_js(PAGE_JS, target, timeout=30)
        except Exception:
            return False
        if not raw:
            return False
        d = _json.loads(raw)
        return bool(d.get("ok"))

    def page_check_rows(self, rows):
        """校验页面返回的行是否符合所选条件（只告警，不裁决）。"""
        bad_s, bad_d, bad_t = [], [], []
        if self.status:
            for r in rows:
                if (r.get("status") or "") != self.status:
                    bad_s.append((r.get("apfSeqNo"), r.get("status")))
        if self.apf_type:
            for r in rows:
                if (r.get("apfType") or "") != self.apf_type:
                    bad_t.append((r.get("apfSeqNo"), r.get("apfType")))
        if self.date_basis == "accept" and self.accept_date_start:
            s, e = self.accept_date_start, self.accept_date_end or self.accept_date_start
            for r in rows:
                t = (r.get("acceptTime") or "")[:10]
                if t and (t < s or t > e):
                    bad_d.append((r.get("apfSeqNo"), t))
        elif self.date_start:
            s, e = self.date_start, self.date_end or self.date_start
            for r in rows:
                t = (r.get("applyTime") or "")[:10]
                if t and (t < s or t > e):
                    bad_d.append((r.get("apfSeqNo"), t))
        total_bad = len(bad_s) + len(bad_d) + len(bad_t)
        if total_bad == 0:
            return True
        if bad_s:
            self.log(f"  ⚠️ 页面返回的状态与所选不符：{len(bad_s)} 条，示例 {bad_s[:3]}")
        if bad_t:
            self.log(f"  ⚠️ 页面返回的类型与所选不符：{len(bad_t)} 条，示例 {bad_t[:3]}")
        if bad_d:
            self.log(f"  ⚠️ 页面返回的日期与所选不符：{len(bad_d)} 条，示例 {bad_d[:3]}")
        return False

    def crawl_page(self, save=True):
        """页面驱动主流程：设筛选 → 查询 → 读表格数据 → 逐条补详情。"""
        self.throttle.wait("打开列表页")
        self.driver.get(QUERY_URL)
        time.sleep(4)
        try:
            self.wait.until(EC.presence_of_element_located((By.ID, "table")))
        except Exception:
            self.log("❌ 列表页未加载成功")
            return []

        if not self.page_apply_filters():
            self.log("❌ 页面筛选设置失败，无法继续（可改用接口模式）")
            return []

        self.throttle.wait("点查询")
        if not self.page_search():
            self.log("❌ 查询未成功")
            return []

        total, rows = self.page_read_table(page_size=LIST_PAGE_SIZE)
        self.log(f"📋 页面返回 {len(rows)} 条（总数 {total}）")
        if not rows:
            self.log("页面没有符合条件的记录")
            return []

        # 页面上有时会出现同一申请单编号重复的行，按编号去重并显式说明
        seq_count = {}
        for r in rows:
            s = (r.get("apfSeqNo") or "").strip()
            if s:
                seq_count[s] = seq_count.get(s, 0) + 1
        dups = {k: v for k, v in seq_count.items() if v > 1}
        if dups:
            self.log(f"  ℹ️ 页面有 {len(dups)} 个申请单编号重复（{dups}），"
                     f"共 {sum(dups.values())} 行 → 按编号去重后 {len(seq_count)} 条")
            self.log("     这不是漏抓：系统列表里同一申请单出现了多行。")
            if self.keep_dup:
                self.log("     已开启「保留重复行」：重复行会追加到结果并标记「_重复行=是」")
            else:
                self.log("     如需条数与系统一致，可加 --keep-dup 保留重复行")

        consistent = self.page_check_rows(rows)

        if not consistent:
            self.log("  ⚠️ 页面返回的数据与所选条件不一致，请检查页面筛选是否真正生效")
            if self.crawl_mode == "auto":
                self.log("  ↪ auto 模式：降级为接口方式")
                return self.crawl_api()
            self.log("  （当前为 page 模式，不做本地过滤，导出内容以页面为准）")

        page = 1
        pages = max(1, (total + len(rows) - 1) // len(rows)) if rows else 1
        while True:
            if self.stop_flag() or self.aborted or len(self.all_data) >= self.target_count:
                break
            self.log(f"\n===== 页面第 {page}/{pages} 页（已抓 {len(self.all_data)}/{self.target_count}）=====")
            for raw in rows:
                if self.stop_flag() or self.aborted or len(self.all_data) >= self.target_count:
                    break
                seq = (raw.get("apfSeqNo") or "").strip()
                if not seq:
                    continue
                if seq in self.processed:
                    # 重复行：默认跳过；开启 keep_dup 时追加一份并标记
                    if self.keep_dup:
                        base = self.result_by_seq.get(seq)
                        if base:
                            dup = dict(base)
                            dup["_重复行"] = "是"
                            self.all_data.append(dup)
                            self.log(f"  ↺ 重复行已追加: {seq}（累计 {len(self.all_data)}）")
                    continue
                row = self.normalize_list_row(raw)
                self.log(f"\n正在处理: {seq}（{row.get('单位名称') or ''}）")
                got = False
                for attempt in range(MAX_SEQ_ATTEMPTS):
                    if self.stop_flag():
                        break
                    try:
                        result = self.process_row(row)
                    except Exception as e:  # noqa: BLE001
                        self.log(f"  ⚠️ 第{attempt + 1}次处理异常：{e}")
                        result = None
                    if result:
                        self.all_data.append(result)
                        self.processed.add(seq)
                        self.result_by_seq[seq] = result
                        got = True
                        good = (result.get("数据完整性") == "完整")
                        if good:
                            self.consecutive_incomplete = 0
                            self.log(f"  ✅ 成功: {seq}（累计 {len(self.all_data)}）")
                        else:
                            self.incomplete_count += 1
                            self.consecutive_incomplete += 1
                            self.log(f"  ⚠️ 已记录但数据不完整: {seq}"
                                     f"（{result.get('数据完整性')}，累计不完整 {self.incomplete_count}）")
                            if self.consecutive_incomplete >= INCOMPLETE_BREAK:
                                self.log(f"\n⛔ 连续 {self.consecutive_incomplete} 条数据不完整，"
                                         f"通常是登录会话已失效（卡被拔出/会话超时）")
                                self.log("   已停止抓取。请重新插卡登录后再跑一次。")
                                self.aborted = True
                                break
                        break
                    time.sleep(RETRY_BACKOFF * (attempt + 1))
                if not got:
                    self.log(f"  ❌ 放弃: {seq}")
                    self.processed.add(seq)
                if self.all_data and len(self.all_data) % 20 == 0:
                    self.save(quiet=True)
                time.sleep(BETWEEN_ITEMS)

            if len(self.all_data) >= self.target_count or page >= pages:
                break
            page += 1
            self.throttle.wait(f"页面翻到第 {page} 页")
            if not self.page_goto(page):
                self.log("  翻页失败，结束")
                break
            _t, rows = self.page_read_table()
            if not rows:
                self.log("  本页无数据，结束")
                break

        self._final_recheck()
        self.log(f"\n📊 抓取完成，共 {len(self.all_data)} 条")
        if save:
            self.save()
        return self.all_data

    # ---- 主流程 ----
    def _row_matches(self, row):
        """客户端校验：状态码 + 日期（接口路径使用）。返回 (是否通过, 原因)。"""
        if self.status:
            code = (row.get("_接口_状态码") or "").strip()
            name = (row.get("申请单状态") or "").strip()
            if code:
                if code != self.status:
                    return False, f"状态码={code}"
            elif name and self.status_label not in name:
                return False, f"状态={name}"
        if self.date_basis == "accept" and self.accept_date_start:
            t = (row.get("受理时间") or "")[:10]
            s, e = self.accept_date_start, self.accept_date_end or self.accept_date_start
            if t and (t < s or t > e):
                return False, f"受理时间={t}"
        elif self.date_start:
            t = (row.get("申请时间") or "")[:10]
            s, e = self.date_start, self.date_end or self.date_start
            if t and (t < s or t > e):
                return False, f"申请时间={t}"
        return True, ""

    def _verify_rows(self, rows, page_num, tag="接口"):
        """校验状态与申请时间是否真的被服务端过滤了。"""
        bad_status = []
        bad_date = []
        for r in rows:
            code = (r.get("_接口_状态码") or "").strip()
            name = (r.get("申请单状态") or "").strip()
            if self.status:
                ok_status = (code == self.status) if code else (self.status_label in name)
                if not ok_status:
                    bad_status.append((r.get("申请单编号"), code or name))
            if self.date_start:
                t = (r.get("申请时间") or "")[:10]
                end = self.date_end or self.date_start
                if t and (t < self.date_start or t > end):
                    bad_date.append((r.get("申请单编号"), t))

        if bad_status or bad_date:
            self.log(f"  ⚠️ 服务端未按条件过滤（第 {page_num} 页）："
                     f"状态不符 {len(bad_status)} 条、日期不符 {len(bad_date)} 条")
            if bad_status:
                self.log(f"     状态不符示例：{bad_status[:3]}")
            if bad_date:
                self.log(f"     日期不符示例：{bad_date[:3]}")
            self.log("     已启用客户端过滤：这些记录不会写入结果。")
            return False
        self.log(f"  ✅ 第 {page_num} 页 {len(rows)} 条：状态与申请时间均符合筛选条件")
        return True

    def crawl(self):
        """主入口：按 crawl_mode 选择「页面筛选」或「接口直调」。"""
        self.log(f"═══ 制卡申请单爬虫 版本 {VERSION}（{VERSION_NOTE}）═══")
        scope = "抓完该条件下全部记录" if self.crawl_all else f"最多 {self.target_count} 条"
        labels = "、".join(l for l, _ in self.status_list)
        self.log(f"🎯 目标：{scope}")
        self.log(f"   申请单类型：{self.apf_type_label}（{self.apf_type or '全部'}）"
                 f" | 申请单状态：{labels}"
                 f" | 卡类型：{self.card_type or '全部'}")
        self.log(f"   筛选时间：{self.date_summary()}（依据："
                 f"{'受理时间' if self.date_basis == 'accept' else '申请时间'}）")
        self.log(f"   抓取方式：{self.crawl_mode}"
                 f"（page=页面筛选 / api=接口直调）")

        if len(self.status_list) > 1:
            return self._crawl_multi_status()

        if self.crawl_mode in ("page", "auto"):
            data = self.crawl_page()
            if data or self.crawl_mode == "page":
                return data
            self.log("↪ 页面模式未取到数据，自动降级为接口方式")
        return self.crawl_api()

    def _crawl_multi_status(self):
        """一次登录，按状态逐个筛选抓取，最后合并保存。"""
        total = len(self.status_list)
        each_limit = None
        if not self.crawl_all:
            each_limit = max(1, self.target_count // total)
            self.log(f"ℹ️ 多状态模式：共 {total} 个状态，每个状态最多 {each_limit} 条")
        limit_backup = self.target_count

        for idx, (label, code) in enumerate(self.status_list, 1):
            if self.stop_flag():
                break
            self.status_label, self.status = label, code
            self.processed = set()          # 每个状态独立去重
            if each_limit:
                self.target_count = each_limit
            self.log(f"\n{'#' * 60}")
            self.log(f"### 状态 {idx}/{total}：{label}（{code}）")
            self.log(f"{'#' * 60}")
            before = len(self.all_data)
            if self.crawl_mode in ("page", "auto"):
                self.crawl_page(save=False)
            else:
                self.crawl_api(save=False)
            self.log(f"### 状态 {label} 完成：新增 {len(self.all_data) - before} 条")

        self.target_count = limit_backup
        self._final_recheck()
        self.log(f"\n📊 全部状态抓取完成，共 {len(self.all_data)} 条")
        self.save()
        return self.all_data

    def crawl_api(self, save=True):
        """直接调用列表接口逐页取数，逐条补齐操作员/详情/办结信息。"""
        self.log("── 接口直调模式 ──")
        self.log(f"   提交接口的筛选参数：apfType={self.apf_type!r} status={self.status!r} "
                 f"startTime={self.date_start!r} endTime={(self.date_end or self.date_start)!r} "
                 f"startTimeAccept={self.accept_date_start!r} "
                 f"endTimeAccept={(self.accept_date_end or self.accept_date_start)!r}")
        if self.crawl_all and not (self.date_start or self.accept_date_start):
            self.log("⚠️ 未指定时间且不限制条数：将抓取该状态下全部记录，"
                     f"上限 {self.target_count} 条。建议加上 --date 缩小范围。")

        # 先打开列表页：建立会话来源，同时作为人脸核验等页面交互的载体
        self.throttle.wait("打开列表页")
        self.driver.get(QUERY_URL)
        time.sleep(3)
        try:
            self.wait.until(EC.presence_of_element_located((By.ID, "table")))
            self.log("✅ 列表页已加载（数据走接口，页面筛选控件不参与）")
        except Exception:
            self.log("⚠️ 列表页未正常加载，仍尝试直接调用接口")
        # 人脸核验按钮在列表表格里，等它渲染出来（最多 25 秒）
        if self.wait_for_table_rows(timeout=25):
            self.log("✅ 列表表格已渲染，人脸核验结果可抓取")
        else:
            self.log("⚠️ 列表表格 25 秒内未渲染出行：本次将跳过人脸核验，"
                     "其余字段不受影响")

        page = 1
        stop_by_date = False
        empty_filtered_pages = 0   # 连续"服务端没过滤、本页全被剔除"的页数
        server_filter_hits = 0     # 服务端返回过符合条件数据的页数
        while page <= MAX_PAGES:
            if self.stop_flag():
                self.log("⏹ 用户已停止。")
                break
            if len(self.all_data) >= self.target_count:
                break

            self.log(f"\n===== 接口第 {page} 页（已抓 {len(self.all_data)}/{self.target_count}）=====")
            self.throttle.wait(f"列表接口第 {page} 页")
            ok, raw_rows, meta = self.fetch_list_page(page)
            if not ok:
                self.log("❌ 列表接口取数失败，停止")
                break
            if not raw_rows:
                self.log("本页无数据，结束")
                break

            rows = [self.normalize_list_row(r) for r in raw_rows]
            self.log(f"  本页返回 {len(rows)} 条（接口 total={meta.get('total')}）")
            self._verify_rows(rows, page)

            # ★ 客户端强制过滤：无论服务端是否认筛选参数，导出结果一定符合条件
            kept, dropped = [], []
            for r in rows:
                ok, why = self._row_matches(r)
                (kept if ok else dropped).append((r, why))
            if dropped:
                self.log(f"  🛡 客户端过滤：保留 {len(kept)} 条，剔除 {len(dropped)} 条"
                         f"（示例：{[(r.get('申请单编号'), w) for r, w in dropped[:3]]}）")
            rows = [r for r, _ in kept]
            server_looks_unfiltered = bool(dropped) and len(rows) < len(raw_rows)
            if rows:
                server_filter_hits += 1

            # 服务端没认筛选参数时，试探其它参数命名（只用已抓到的数据判断，零额外请求）
            if not rows and not self._probe_done and (self.date_start or self.status):
                self._probe_done = True
                self.log("  🔍 本页无命中，开始试探日期参数命名 ...")
                if self.probe_filter_params():
                    ok2, raw2, meta2 = self.fetch_list_page(page)
                    if ok2 and raw2:
                        rows2 = [self.normalize_list_row(r) for r in raw2]
                        _rr, matched = self._count_matching(raw2)
                        rows = matched
                        raw_rows = raw2
                        self.log(f"  用生效参数重取本页：命中 {len(rows)} 条")

            if not rows:
                self.log("  本页没有符合条件的记录")
                if len(raw_rows) < LIST_PAGE_SIZE:
                    self.log("  本页不足一页，已到末页")
                    break
                if server_looks_unfiltered:
                    # 服务端没做筛选，本页整页被本地剔除：不能无限翻页
                    empty_filtered_pages += 1
                    if server_filter_hits == 0 and empty_filtered_pages >= UNFILTERED_PAGE_LIMIT:
                        self.log(f"  ⛔ 已连续 {empty_filtered_pages} 页均为「服务端未过滤」且无命中，"
                                 f"停止翻页（避免无效请求）。")
                        self.log("     说明：服务端没有按所选状态/日期过滤，且这段时间内没有符合条件的数据。")
                        self.log("     建议：确认所选日期与状态；或先用「不限时间」跑一次，"
                                 "从结果里的「申请时间」列确认数据实际落在哪些日期。")
                        break
                page += 1
                continue

            # 日期边界早停：服务器排序方向未知，升序/降序都判断
            if self.date_start:
                times = sorted((r.get("申请时间") or "")[:10]
                               for r in rows if r.get("申请时间"))
                if times:
                    start = self.date_start
                    end = self.date_end or self.date_start
                    oldest, newest = times[0], times[-1]
                    if newest < start:
                        self.log(f"  本页最新申请时间 {newest} 仍早于起始日期 {start}，后续页不再需要")
                        stop_by_date = True
                    elif oldest > end:
                        self.log(f"  本页最早申请时间 {oldest} 已晚于结束日期 {end}，后续页不再需要")
                        stop_by_date = True
            pending = [r for r in rows if r["申请单编号"] and r["申请单编号"] not in self.processed]
            for row in pending:
                if self.stop_flag() or self.aborted or len(self.all_data) >= self.target_count:
                    break
                seq = row["申请单编号"]
                self.log(f"\n正在处理: {seq}（{row.get('单位名称') or ''}）")
                got = False
                for attempt in range(MAX_SEQ_ATTEMPTS):
                    if self.stop_flag():
                        break
                    try:
                        result = self.process_row(row)
                    except Exception as e:  # noqa: BLE001
                        self.log(f"  ⚠️ 第{attempt + 1}次处理异常：{e}")
                        result = None
                    if result:
                        self.all_data.append(result)
                        self.processed.add(seq)
                        got = True
                        good = (result.get("数据完整性") == "完整")
                        if good:
                            self.consecutive_incomplete = 0
                            self.log(f"  ✅ 成功: {seq}（累计 {len(self.all_data)}）")
                        else:
                            self.incomplete_count += 1
                            self.consecutive_incomplete += 1
                            self.log(f"  ⚠️ 已记录但数据不完整: {seq}"
                                     f"（{result.get('数据完整性')}，累计不完整 {self.incomplete_count}）")
                            if self.consecutive_incomplete >= INCOMPLETE_BREAK:
                                self.log(f"\n⛔ 连续 {self.consecutive_incomplete} 条数据不完整，"
                                         f"通常是登录会话已失效（卡被拔出/会话超时）")
                                self.log("   已停止抓取。请重新插卡登录后再跑一次。")
                                self.aborted = True
                                break
                        break
                    self.log(f"  ⚠️ 第{attempt + 1}次失败，重试中")
                    time.sleep(RETRY_BACKOFF * (attempt + 1))
                if not got:
                    self.log(f"  ❌ 放弃: {seq}")
                    self.processed.add(seq)
                if self.all_data and len(self.all_data) % 20 == 0:
                    self.save(quiet=True)
                    if self.crawl_all:
                        self.log(f"  ⏳ 已抓取 {len(self.all_data)} 条，继续（上限 {self.target_count}）...")
                time.sleep(BETWEEN_ITEMS)

            if self.crawl_all and len(self.all_data) >= self.target_count:
                self.log(f"  ⛔ 已达到安全上限 {self.target_count} 条，停止抓取"
                         f"（如确需更多，请用 --max-total 提高上限）")
                break

            if len(self.all_data) >= self.target_count:
                break
            if stop_by_date:
                break
            if len(rows) < LIST_PAGE_SIZE:
                self.log("  本页不足一页，已到末页")
                break
            page += 1

        # ★ 落盘前最终复核：确保写入 Excel 的每一条都符合所选条件
        self._final_recheck()
        self.log(f"\n📊 抓取完成，共 {len(self.all_data)} 条")
        if save:
            self.save()
        return self.all_data

    def _final_recheck(self):
        """写入前再逐条复核一次；不合格的一律剔除并告警。"""
        if not self.all_data or not (self.status or self.date_start):
            return
        before = len(self.all_data)
        bad, good = [], []
        for r in self.all_data:
            ok, why = self._row_matches(r)
            (good if ok else bad).append((r, why))
        if bad:
            self.log(f"  ⚠️ 导出前复核发现 {len(bad)} 条不符合筛选条件，已剔除："
                     f"{[(r.get('申请单编号'), w) for r, w in bad[:3]]}")
            self.all_data = [r for r, _ in good]
        self.log(f"  🔎 导出前复核：{before} 条 → 最终 {len(self.all_data)} 条"
                 f"（条件：状态={self.status_label}、申请时间={self.date_text() or '不限'}）")


def create_driver(browser):
    """按浏览器类型创建 driver。Selenium 4.6+ 会自动下载并缓存匹配的驱动。"""
    if browser == "edge":
        from selenium.webdriver.edge.options import Options as EdgeOptions
        opts = EdgeOptions()
        opts.add_argument("--start-maximized")
        opts.add_argument("--disable-features=msEdgeFirstRunExperience")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        return webdriver.Edge(options=opts)
    if browser == "chrome":
        from selenium.webdriver.chrome.options import Options as ChromeOptions
        opts = ChromeOptions()
        opts.add_argument("--start-maximized")
        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        return webdriver.Chrome(options=opts)
    raise ValueError(f"不支持的浏览器：{browser}（本机未安装 Firefox，请使用 edge 或 chrome）")


def default_yesterday():
    """默认日期：昨天（yyyy-mm-dd）。"""
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))


def last_n_days(n, include_today=True):
    """最近 N 天（按申请时间）。

    include_today=True 时结束日期为今天，起始为 今天-(N-1)。
    用于「滚动补数」：每天重跑最近 N 天，可把期间才变成「已处理」的单子补回来。
    """
    n = max(1, int(n))
    end_ts = time.time() if include_today else time.time() - 86400
    end = time.strftime("%Y-%m-%d", time.localtime(end_ts))
    start = time.strftime("%Y-%m-%d", time.localtime(end_ts - (n - 1) * 86400))
    return start, end


def build_output_name(status_label, date_start, date_end, out_dir=None, prefix="新办"):
    """按「类型 + 申请时间」命名输出文件。

    文件名必须诚实反映实际筛选条件，避免出现「文件名写 10-13、内容却是 10-14」的误导。
    """
    if not date_start:
        stamp = "不限"
    elif date_end and date_end != date_start:
        stamp = date_start.replace("-", "") + "-" + date_end.replace("-", "")
    else:
        stamp = date_start.replace("-", "")
    name = f"{prefix}_{status_label}_{stamp}.xlsx"
    return os.path.join(out_dir, name) if out_dir else name
