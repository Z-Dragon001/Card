# 中国电子口岸申请单采集模块集成说明（Vibe Coding 版）

> 源脚本：`spider_1.py`  
> 目标：把现有 Selenium 脚本封装成可被分析系统调用的数据采集模块。  
> 推荐模块名：`china_port_spider`  
> 推荐接口文档文件名：`spider_integration_spec.md`

---

## 1. 模块定位

该模块用于：

1. 通过 Firefox + Selenium 打开中国电子口岸相关页面；
2. 由人工完成登录；
3. 进入申请单查询页；
4. 按条件筛选申请单；
5. 逐页、逐条打开“继续办理”详情；
6. 抽取列表字段与详情字段；
7. 汇总为结构化数据；
8. 输出 Excel 文件，或返回 JSON 列表给分析系统。

原脚本是单文件脚本，集成时需要改造成：

- 可配置；
- 可回调；
- 可返回结构化结果；
- 不依赖全局变量；
- 不直接使用 `input()` 阻塞；
- 不直接 `driver.quit()` 退出；
- 日志、进度、错误可被外部系统接管。

---

## 2. 运行环境与依赖

### 2.1 Python 依赖

```txt
python>=3.9
selenium>=4.x
pandas>=1.5
openpyxl>=3.0
```

### 2.2 浏览器依赖

- Firefox 浏览器。
- geckodriver 需在 PATH 中，或由 `webdriver-manager` 管理。
- 需要图形界面或可交互环境，因为存在人工登录。
- 如果部署在服务器，建议使用带 VNC 的远程桌面，或把采集端放在用户本机。

### 2.3 原脚本配置常量

```python
HOME_URL = "https://i.chinaport.gov.cn/deskserver/sw/deskIndex?menu_id=nrasuc"
QUERY_URL = "https://i.chinaport.gov.cn/rasucwebserver/pages/rasuc/nuraList/html/apfListRaAll.html?ngBasePath=https%3A%2F%2Fi.chinaport.gov.cn%3A443%2Frasucwebserver%2F"

APF_TYPE = "newly"
STATUS = "受理中"
ACCEPTANCE = "24"

TIMEOUT = 25
TARGET_COUNT = 20
MAX_RETRY_PER_PAGE = 10
MAX_PAGES = 50
OUTPUT_FILE = "2026年业务表.xlsx"
```

---

## 3. 对外接口设计

### 3.1 推荐主入口

```python
def run_spider(
    config: SpiderConfig | dict | None = None,
    callbacks: SpiderCallbacks | None = None,
) -> SpiderResult:
    """
    阻塞式执行一次采集任务。
    返回 SpiderResult。
    """
```

### 3.2 推荐配置对象

```python
from dataclasses import dataclass
from typing import Optional

@dataclass
class SpiderConfig:
    home_url: str = "https://i.chinaport.gov.cn/deskserver/sw/deskIndex?menu_id=nrasuc"
    query_url: str = "https://i.chinaport.gov.cn/rasucwebserver/pages/rasuc/nuraList/html/apfListRaAll.html?ngBasePath=https%3A%2F%2Fi.chinaport.gov.cn%3A443%2Frasucwebserver%2F"

    apf_type: str = "newly"
    status: str = "受理中"
    acceptance: str = "24"

    timeout: int = 25
    target_count: int = 20
    max_retry_per_page: int = 10
    max_pages: int = 50

    output_file: str = "2026年业务表.xlsx"
    save_excel: bool = True

    headless: bool = False
    manual_login: bool = True
    login_timeout_seconds: Optional[int] = None
```

### 3.3 推荐回调对象

```python
from dataclasses import dataclass
from typing import Callable, Optional

@dataclass
class SpiderCallbacks:
    on_log: Optional[Callable[[str], None]] = None
    on_progress: Optional[Callable[[dict], None]] = None
    on_item: Optional[Callable[[dict], None]] = None
    on_wait_login: Optional[Callable[[], None]] = None
    on_error: Optional[Callable[[Exception, dict], None]] = None
```

说明：

| 回调 | 用途 | 调用时机 |
|---|---|---|
| `on_log` | 输出普通日志 | 各步骤开始、结束、失败 |
| `on_progress` | 输出进度 | 每处理一条、每翻一页 |
| `on_item` | 实时返回单条数据 | 单条采集成功后 |
| `on_wait_login` | 替代原脚本 `input()` | 需要人工登录时 |
| `on_error` | 错误上报 | 捕获异常时 |

### 3.4 推荐返回对象

```python
from dataclasses import dataclass
from typing import Optional

@dataclass
class SpiderResult:
    success: bool
    records: list[dict]
    total: int
    output_file: Optional[str]
    failed_seqs: list[str]
    errors: list[dict]
    started_at: str
    ended_at: str
```

返回 JSON 示例：

```json
{
  "success": true,
  "total": 20,
  "output_file": "2026年业务表.xlsx",
  "failed_seqs": [],
  "errors": [],
  "records": [
    {
      "序号": "1",
      "申请单编号": "xxxx",
      "统一社会信用代码": "91xxxx",
      "单位名称": "xxxx公司",
      "申请单类型": "newly",
      "申请卡类型": "法人卡",
      "数据来源": "xxxx",
      "申请单状态": "受理中",
      "申请时间": "2026-01-01 10:00:00",
      "制卡机构": "xxxx",
      "法人卡号": "",
      "操作员卡号": "",
      "经办人": "张三",
      "经办人身份证": "xxxx",
      "经办人电话": "138xxxx",
      "企业地址": "xxxx",
      "法定代表人姓名": "李四",
      "法人身份证号码": "xxxx",
      "法人电话": "139xxxx",
      "操作员姓名": "王五",
      "操作员证件号码": "xxxx",
      "操作员电话": "137xxxx",
      "备注": ""
    }
  ]
}
```

---

## 4. 推荐类与方法契约

推荐封装类：

```python
class ChinaPortSpider:
    def __init__(self, config: SpiderConfig, callbacks: SpiderCallbacks | None = None): ...
    def start_browser(self) -> None: ...
    def wait_manual_login(self) -> None: ...
    def go_to_query_page(self) -> bool: ...
    def apply_filters(self) -> bool: ...
    def reset_to_list_page(self) -> bool: ...
    def go_to_page(self, target_page: int) -> bool: ...
    def get_all_seqs_in_current_page(self) -> list[str]: ...
    def extract_row_data(self, row) -> dict | None: ...
    def extract_detail_from_current_page(self) -> dict: ...
    def process_single_application(self, seq: str) -> tuple[dict | None, bool]: ...
    def crawl(self) -> list[dict]: ...
    def save_to_excel(self, records: list[dict]) -> str: ...
    def close(self) -> None: ...
```

### 4.1 方法契约表

| 方法 | 输入 | 输出 | 副作用 | 失败处理 |
|---|---|---|---|---|
| `start_browser` | 无 | 无 | 启动 Firefox | 抛出异常 |
| `wait_manual_login` | 无 | 无 | 等待人工登录 | 超时抛异常 |
| `go_to_query_page` | 无 | `bool` | 打开查询页 | 超时返回 False |
| `apply_filters` | 无 | `bool` | 设置筛选并搜索 | 最多重试 3 次 |
| `reset_to_list_page` | 无 | `bool` | 重新加载查询页并筛选 | 返回 False |
| `go_to_page` | 目标页 | `bool` | 翻页 | 返回 False |
| `get_all_seqs_in_current_page` | 无 | `list[str]` | 无 | 失败返回空列表 |
| `extract_row_data` | 行元素 | `dict` 或 `None` | 无 | 字段不足返回 None |
| `extract_detail_from_current_page` | 无 | `dict` | 点击详情 tab | 单字段失败置空 |
| `process_single_application` | 申请单编号 | `(dict 或 None, bool)` | 点击继续办理、提取详情 | 失败返回 `(None, False)` |
| `crawl` | 无 | `list[dict]` | 翻页、处理、去重 | 尽量不中断 |
| `save_to_excel` | 记录列表 | 文件路径 | 写 Excel | 文件占用则另存 |
| `close` | 无 | 无 | 关闭浏览器 | 不抛关键异常 |

---

## 5. 数据字段定义

最终 Excel 列顺序必须保持：

```python
EXCEL_COLUMNS = [
    "序号",
    "申请单编号",
    "统一社会信用代码",
    "单位名称",
    "申请单类型",
    "申请卡类型",
    "数据来源",
    "申请单状态",
    "申请时间",
    "制卡机构",
    "法人卡号",
    "操作员卡号",
    "经办人",
    "经办人身份证",
    "经办人电话",
    "企业地址",
    "法定代表人姓名",
    "法人身份证号码",
    "法人电话",
    "操作员姓名",
    "操作员证件号码",
    "操作员电话",
    "备注",
]
```

### 5.1 列表页字段来源

| 字段 | 来源 | 说明 |
|---|---|---|
| 序号 | `tds[0]` | 列表序号 |
| 申请单编号 | `tds[1]` | 唯一定位字段 |
| 统一社会信用代码 | `tds[2]` | 企业信用代码 |
| 单位名称 | `tds[3]` | 企业名称 |
| 申请单类型 | `tds[4]` | 列表显示值 |
| 申请卡类型 | `tds[5]` | 列表显示值 |
| 数据来源 | `tds[6]` | 列表显示值 |
| 申请单状态 | `tds[7]` | 列表显示值 |
| 申请时间 | `tds[8]` | 列表显示值 |
| 制卡机构 | `tds[11]` | 注意不是 `tds[9]` |

### 5.2 详情页字段来源

| 字段 | 页面 tab | 元素 ID / 来源 |
|---|---|---|
| 经办人 | `data-page='1'` | `contactName` |
| 经办人身份证 | `data-page='1'` | `contactIdNumber` |
| 经办人电话 | `data-page='1'` | `contactMobile` |
| 企业地址 | `data-page='2'` | `entAddress` |
| 法定代表人姓名 | `data-page='2'` | `lawManName` |
| 法人身份证号码 | `data-page='2'` | `lawManIdNumber` |
| 法人电话 | `data-page='2'` | `lawManMobile` |
| 法人卡号 | `data-page='2'` | `legalCardNo`，可能不存在 |
| 操作员姓名 | `data-page='3'` | `legalTbale` 表格首行 `cells[1]` |
| 操作员证件号码 | `data-page='3'` | `legalTbale` 表格首行 `cells[3]` |
| 操作员电话 | `data-page='3'` | `legalPhone` |
| 操作员卡号 | 预留 | 原脚本固定为空字符串 |
| 备注 | `data-page='4'` | `remarks` |

---

## 6. 页面元素依赖表

建议集中到 `Selectors` 类，便于维护：

```python
from selenium.webdriver.common.by import By

class Selectors:
    APF_TYPE = (By.ID, "apfType")
    STATUS = (By.ID, "status")
    ACCEPTANCE = (By.ID, "acceptance")
    SEARCH_BTN = (By.ID, "searchBtn")
    LOADING = (By.CLASS_NAME, "fixed-table-loading")
    TABLE = (By.ID, "table")
    TABLE_ROWS = (By.XPATH, "//table[@id='table']/tbody/tr")
    NEXT_PAGE = (By.XPATH, "//li[contains(@class,'page-next')]/a")
    CONTINUE_BTN = (
        By.XPATH,
        ".//button[contains(@id,'continue') or contains(@id,'goOn') or contains(text(),'继续办理')]"
    )
    TAB_1 = (By.XPATH, "//div[@data-page='1']")
    TAB_2 = (By.XPATH, "//div[@data-page='2']")
    TAB_3 = (By.XPATH, "//div[@data-page='3']")
    TAB_4 = (By.XPATH, "//div[@data-page='4']")
```

| 用途 | 定位方式 | 值 |
|---|---|---|
| 申请单类型下拉框 | ID | `apfType` |
| 状态下拉框 | ID | `status` |
| 受理机构下拉框 | ID | `acceptance` |
| 搜索按钮 | ID | `searchBtn` |
| 加载遮罩 | class | `fixed-table-loading` |
| 列表表格 | ID | `table` |
| 下一页 | XPath | `//li[contains(@class,'page-next')]/a` |
| 继续办理按钮 | XPath | 包含 `continue`、`goOn` 或文本“继续办理” |
| 详情页 tab | XPath | `//div[@data-page='1']` 到 `4` |

---

## 7. 采集流程状态机

```text
INIT
  -> BROWSER_STARTED
  -> WAITING_LOGIN
  -> QUERY_PAGE_LOADED
  -> FILTER_APPLIED
  -> CRAWLING_PAGE
  -> PROCESSING_ITEM
  -> RESETTING_TO_LIST_PAGE
  -> SAVING
  -> DONE / FAILED
```

主流程：

1. 创建 `SpiderConfig`、`SpiderCallbacks`；
2. 启动 Firefox；
3. 打开 `HOME_URL`；
4. 调用 `on_wait_login()`，由外部系统提示用户完成扫码、插卡、登录；
5. 重新打开 `HOME_URL`，确认登录态；
6. 打开 `QUERY_URL`；
7. 设置 `apfType`、`status`、`acceptance`；
8. 点击搜索；
9. 从第 1 页开始循环；
10. 获取当前页所有申请单编号；
11. 过滤已处理编号；
12. 对每条记录：
    - 定位行；
    - 抽取列表字段；
    - 点击“继续办理”；
    - 依次点击详情 tab；
    - 抽取经办人、单位、法人、操作员、备注；
    - 合并列表字段与详情字段；
    - 写入结果；
    - 通过 `on_item` 回调上报；
    - 重置回列表页并翻回当前页；
13. 达到 `target_count` 或 `max_pages` 后停止；
14. 保存 Excel；
15. 返回 `SpiderResult`；
16. `close()` 关闭浏览器。

---

## 8. 筛选条件接口

原脚本筛选逻辑：

```python
APF_TYPE = "newly"
STATUS = "受理中"
ACCEPTANCE = "24"
```

集成时建议支持外部传入：

```json
{
  "apf_type": "newly",
  "status": "受理中",
  "acceptance": "24"
}
```

注意：

- `apfType` 使用 `option[@value='{APF_TYPE}']`；
- `status` 使用 `option[contains(text(), '{STATUS}')]`；
- `acceptance` 使用 `option[@value='{ACCEPTANCE}']`；
- 如果页面文案或 value 变化，需要更新选择器或配置。

---

## 9. 错误处理与重试策略

### 9.1 原脚本策略

| 场景 | 原脚本处理 |
|---|---|
| 进入查询页超时 | 返回 False |
| 设置筛选失败 | 最多重试 3 次 |
| 翻页失败 | 返回 False |
| 单条处理失败 | 记录失败，继续 |
| 连续失败 | `MAX_RETRY_PER_PAGE` 后强制翻页 |
| 保存 Excel 被占用 | 另存为时间戳文件 |

### 9.2 集成建议错误码

```python
ERROR_CODES = {
    "LOGIN_TIMEOUT": "人工登录超时",
    "QUERY_PAGE_LOAD_FAILED": "查询页加载失败",
    "FILTER_APPLY_FAILED": "筛选条件应用失败",
    "PAGE_NAVIGATION_FAILED": "翻页失败",
    "ITEM_PROCESS_FAILED": "单条申请单处理失败",
    "NO_DATA": "无数据",
    "SAVE_PERMISSION_DENIED": "Excel 文件被占用",
    "UNKNOWN": "未知错误",
}
```

### 9.3 去重策略

原脚本使用：

```python
global_processed_seqs = set()
```

集成后建议改为实例变量：

```python
self.processed_seqs: set[str] = set()
```

失败记录也应加入 `processed_seqs`，避免同一轮反复失败导致死循环。

---

## 10. Excel 输出契约

默认输出：

```text
2026年业务表.xlsx
```

如果文件被占用：

```text
2026年业务表_YYYYMMDD_HHMMSS.xlsx
```

保存函数签名：

```python
def save_to_excel(records: list[dict], output_file: str) -> str:
    """
    返回实际保存路径。
    """
```

要求：

- 使用 `pandas.DataFrame.to_excel`；
- `index=False`；
- 只保留存在的列；
- 按固定列顺序输出；
- 中文文件名保持原样；
- 捕获 `PermissionError` 并另存。

---

## 11. 集成方式示例

### 11.1 Python 模块调用

```python
from china_port_spider import run_spider, SpiderConfig, SpiderCallbacks

def log(msg):
    print(msg)

def progress(p):
    print(p)

callbacks = SpiderCallbacks(
    on_log=log,
    on_progress=progress,
    on_wait_login=lambda: input("请完成登录后按回车继续...")
)

config = SpiderConfig(
    target_count=20,
    apf_type="newly",
    status="受理中",
    acceptance="24",
    output_file="2026年业务表.xlsx"
)

result = run_spider(config, callbacks)
print(result.total)
print(result.output_file)
```

### 11.2 CLI 调用

```bash
python -m china_port_spider \
  --target-count 20 \
  --apf-type newly \
  --status 受理中 \
  --acceptance 24 \
  --output 2026年业务表.xlsx
```

### 11.3 分析系统任务化调用

建议分析系统不要把 Selenium 采集直接放在 Web 请求线程里，而是做成后台任务。

接口草案：

```http
POST /api/spider/tasks
Content-Type: application/json
```

请求体：

```json
{
  "target_count": 20,
  "apf_type": "newly",
  "status": "受理中",
  "acceptance": "24",
  "output_file": "2026年业务表.xlsx"
}
```

响应：

```json
{
  "task_id": "task_20260916_001",
  "status": "waiting_login",
  "message": "请在弹出的 Firefox 中完成登录"
}
```

查询任务：

```http
GET /api/spider/tasks/{task_id}
```

响应：

```json
{
  "task_id": "task_20260916_001",
  "status": "running",
  "current": 8,
  "target": 20,
  "page": 2,
  "message": "正在处理第 2 页"
}
```

下载结果：

```http
GET /api/spider/tasks/{task_id}/result
```

返回：

- JSON 记录列表；
- 或 Excel 文件流。

---

## 12. 人工登录处理要求

原脚本：

```python
print("请手动完成登录（如扫码、插卡等），然后按回车继续...")
input()
```

集成时必须改造：

- 不要直接使用 `input()`；
- 通过 `callbacks.on_wait_login()` 通知外部系统；
- 外部系统可以：
  - 弹窗提示；
  - 等待用户点击“已完成登录”；
  - 或轮询某个登录状态；
- 如果 `login_timeout_seconds` 超时，返回 `LOGIN_TIMEOUT`。

推荐：

```python
def wait_manual_login(self):
    if self.callbacks and self.callbacks.on_wait_login:
        self.callbacks.on_wait_login()
    else:
        input("请完成登录后按回车继续...")
```

---

## 13. 适合 Vibe Coding 的重构指令

可以把下面这段直接交给 AI 编码助手：

```text
请根据 spider_integration_spec.md 重构 spider_1.py。

要求：
1. 保留原有页面地址、筛选条件、列表字段、详情字段、XPath/ID 选择器。
2. 移除全局变量 all_data、page_num、global_processed_seqs。
3. 封装为 ChinaPortSpider 类。
4. 提供 SpiderConfig、SpiderCallbacks、SpiderResult 数据类。
5. 提供 run_spider(config, callbacks) -> SpiderResult 主入口。
6. 所有 print 改为 callbacks.on_log。
7. input() 改为 callbacks.on_wait_login。
8. driver.quit() 改为 close() 方法。
9. 支持返回 records 列表，也支持保存 Excel。
10. 保持原有重试、去重、翻页、重置页面逻辑。
11. 对单条失败不中断整体任务。
12. 保存 Excel 时遇到 PermissionError 自动加时间戳另存。
13. 输出字段顺序必须与文档一致。
14. 不要改变实际采集行为，只做工程化封装。
```

---

## 14. 验收标准

集成后的模块应满足：

- [ ] 可以通过 `run_spider(config, callbacks)` 调用；
- [ ] 可以配置 `target_count`、`apf_type`、`status`、`acceptance`、`output_file`；
- [ ] 人工登录不再阻塞在 `input()`，而是通过回调；
- [ ] 每成功采集一条，能通过 `on_item` 返回该条数据；
- [ ] 能返回 `SpiderResult.records`；
- [ ] 能保存 Excel；
- [ ] Excel 列顺序与本文档一致；
- [ ] 单条失败不会导致整个任务崩溃；
- [ ] 连续失败后能按策略翻页或结束；
- [ ] 文件被占用时能另存时间戳文件；
- [ ] 浏览器最终能被 `close()` 正确关闭；
- [ ] 日志、进度、错误均可被分析系统接管。

---

## 15. 风险与注意事项

1. 该流程依赖中国电子口岸页面结构，页面改版会导致选择器失效。
2. 必须使用有图形界面的环境完成人工登录。
3. Selenium 采集速度受页面加载和翻页重置影响，不适合高频并发。
4. 同一账号不建议并发多个采集任务。
5. `status` 筛选使用文本“受理中”，如果页面语言或文案变化需要调整。
6. “继续办理”按钮选择器目前是模糊匹配，建议实际页面确认后固定为更精确的 ID。
7. `操作员卡号` 原脚本为空，如需采集需补充页面字段定位。
8. 仅用于授权账号、授权数据与合规场景。