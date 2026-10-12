# 海关制卡智能辅助审核系统

当前版本将四类只读 Excel 导入本地业务数据库：表A为已审核新办历史，表B为待审核新办申请，表C为已审核注销历史，表D为待审核注销申请。新办与注销使用独立规则集，支持单笔/批量审核、历史查询、企业信息缓存以及可替换的大模型分析。

系统不会修改原始 Excel，也不会自动操作中国电子口岸。最终审核结论由海关人员作出。

## 1. 环境要求

- Windows 或 Linux
- Python 3.12
- [uv](https://docs.astral.sh/uv/)

项目通过 `.python-version` 和 `pyproject.toml` 将 Python 限定为 3.12。

## 2. 首次启动

在项目根目录执行：

```powershell
uv sync --python 3.12 --extra dev
Copy-Item .env.example .env
```

打开 `.env`，至少修改四类业务表路径：

```dotenv
CARD_AUDIT_DATA_SOURCE_TYPE=database
CARD_AUDIT_NEW_HISTORY_EXCEL_PATH=W:/海关项目/业务表A.xlsx
CARD_AUDIT_NEW_PENDING_EXCEL_PATH=W:/海关项目/业务表B.xlsx
CARD_AUDIT_CANCEL_HISTORY_EXCEL_PATH=W:/海关项目/业务表C.xlsx
CARD_AUDIT_CANCEL_PENDING_EXCEL_PATH=W:/海关项目/业务表D.xlsx
```

启动系统：

```powershell
uv run card-audit
```

浏览器打开：

```text
http://127.0.0.1:8010
```

接口文档：

```text
http://127.0.0.1:8010/docs
```

如果暂时没有业务 Excel，可以生成一份只包含脱敏演示数据的文件：

```powershell
uv run python scripts/create_demo_excel.py
```

然后在 `.env` 中设置：

```dotenv
CARD_AUDIT_DATA_SOURCE_TYPE=database
CARD_AUDIT_NEW_HISTORY_EXCEL_PATH=data/demo_applications.xlsx
CARD_AUDIT_NEW_PENDING_EXCEL_PATH=data/demo_applications.xlsx
```

## 3. A/B/C/D业务数据与数据库

系统不上传、不回写业务 Excel。Excel作为导入源，规范化记录存入 `data/business.db`：

```dotenv
CARD_AUDIT_BUSINESS_DB_PATH=data/business.db
CARD_AUDIT_NEW_HISTORY_EXCEL_PATH=W:/海关项目/业务表A.xlsx
CARD_AUDIT_NEW_PENDING_EXCEL_PATH=W:/海关项目/业务表B.xlsx
CARD_AUDIT_CANCEL_HISTORY_EXCEL_PATH=W:/海关项目/业务表C.xlsx
CARD_AUDIT_CANCEL_PENDING_EXCEL_PATH=W:/海关项目/业务表D.xlsx
```

Windows 路径建议使用 `/`，也可以使用转义后的反斜杠。运行系统的 Windows 账号必须对该文件拥有读取权限。

系统读取工作簿中的所有有效工作表，并把每张表第一行识别为表头。最低必要字段：

- 申请单编号
- 统一社会信用代码
- 单位名称

新办业务完整推荐字段（`企业成立日期`用于 R016；没有该列时该规则显示“未核验”）：

```text
申请单编号、统一社会信用代码、单位名称、企业成立日期、申请单类型、申请卡类型、
数据来源、申请单状态、申请时间、制卡机构、法人卡号、操作员卡号、
经办人、经办人身份证、经办人电话、企业地址、法定代表人姓名、
法人身份证号码、法人电话、操作员姓名、操作员证件号码、操作员电话、
邮寄信息、政务平台核验结果、人脸识别核验结果、公章核验结果、字迹核验结果
```

后四个核验结果字段允许不存在。不存在时，对应规则显示“未核验”，不会被误判为通过。

注销表D至少需要：

```text
申请单编号、统一社会信用代码、单位名称、申请时间或注销卡时间
```

注销规则包括：

- R009：使用统一社会信用代码从表A查询最近一次申请制卡时间，与表D注销卡时间比较；
- R010：通过企查查或内部企业信息代理核验企业工商注销状态。

读取过程：

1. 读取A/B/C/D中所有有效工作表；
2. 计算每个文件的 SHA-256 数据版本；
3. 按业务类型和数据角色导入 `data/business.db`；
4. 表B、表D只作为当前待审核申请，表A、表C作为历史依据；
5. 在内存中建立法人、操作员、经办人、电话、地址和时间关联索引；
6. 原始 Excel 保持不变，重复导入相同版本不会产生重复记录。

Excel 更新后，可在页面左侧点击“重新导入业务表”，或调用：

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8010/api/data-source/refresh
```

业务原始记录保存在 `data/business.db`；审核结果、批量任务和人工结论保存在 `data/system.db`。两类数据库职责分离。

## 4. 开发阶段模型 API 配置

系统默认关闭模型，仅用规则生成确定性摘要：

```dotenv
CARD_AUDIT_LLM_PROVIDER=disabled
```

使用开发阶段外部模型 API 时，在 `.env` 配置 OpenAI 兼容接口：

```dotenv
CARD_AUDIT_LLM_PROVIDER=openai_compatible
CARD_AUDIT_LLM_BASE_URL=https://your-model-service.example/v1
CARD_AUDIT_LLM_API_KEY=your-api-key
CARD_AUDIT_LLM_MODEL=deepseek-chat
CARD_AUDIT_LLM_ALLOW_RAW_PII=false
CARD_AUDIT_LLM_TIMEOUT_SECONDS=60
```

`CARD_AUDIT_LLM_BASE_URL` 填到 `/v1` 层级。系统会请求：

```text
POST {CARD_AUDIT_LLM_BASE_URL}/chat/completions
```

开发阶段必须保持 `CARD_AUDIT_LLM_ALLOW_RAW_PII=false`，系统会对证件号和电话号码脱敏后再发送。系统按规则逐条调用模型生成解释和建议，再生成最终汇总；确定性规则负责匹配、计数和阈值判断，模型不能改变规则状态或降低系统计算的风险等级。

## 5. 海关本地 DeepSeek 配置

本地 DeepSeek 服务只要提供 OpenAI 兼容的 `/v1/chat/completions` 接口，无需修改业务代码：

```dotenv
CARD_AUDIT_LLM_PROVIDER=openai_compatible
CARD_AUDIT_LLM_BASE_URL=http://deepseek-internal:8000/v1
CARD_AUDIT_LLM_API_KEY=local
CARD_AUDIT_LLM_MODEL=deepseek
CARD_AUDIT_LLM_ALLOW_RAW_PII=true
```

如果内网安全要求即使本地模型也不接收原始证件信息，继续保持 `false`。

模型接口不可用、超时或返回格式错误时，系统自动回退到规则摘要，审核任务不会因此中断。审核结果中的 `generated_by` 可用于区分模型摘要和回退摘要。

## 6. 企业信息 API 配置

默认不调用企业信息接口：

```dotenv
CARD_AUDIT_ENTERPRISE_PROVIDER=disabled
```

开发阶段如果使用企查查，应在系统外建立一个“企查查代理/适配服务”，再配置：

```dotenv
CARD_AUDIT_ENTERPRISE_PROVIDER=http
CARD_AUDIT_ENTERPRISE_BASE_URL=http://enterprise-proxy.internal
CARD_AUDIT_ENTERPRISE_API_KEY=your-token
CARD_AUDIT_ENTERPRISE_TIMEOUT_SECONDS=20
CARD_AUDIT_ENTERPRISE_CACHE_DB_PATH=data/enterprise_cache.db
CARD_AUDIT_ENTERPRISE_CACHE_TTL_DAYS=30
CARD_AUDIT_ENTERPRISE_API_CODE=410
```

系统请求约定：

```http
GET /company-check?credit_code=统一社会信用代码&legal_person_name=法人姓名
Authorization: Bearer your-token
```

返回示例：

```json
{
  "available": true,
  "provider": "qichacha-proxy",
  "company_status": "注销",
  "established_at": "2026-01-01T00:00:00",
  "cancelled_at": "2026-03-15T00:00:00",
  "legal_person_company_count": 4,
  "repeated_registration_count": 3,
  "message": "核验完成"
}
```

企业数据按“统一社会信用代码 + ApiCode”唯一缓存到 `data/enterprise_cache.db`，默认有效期30天；过期后才重新请求，并保留历史快照与调用日志。正式内网无法访问互联网时，可让海关内部企业信息服务实现相同协议，系统配置保持不变。

## 7. 单笔与批量审核

- 单笔审核：先选择新办/注销，再输入表B或表D申请单号。新办生成经办人、公司、操作员三个环节；注销生成公司注销审核意见。页面只展示命中、未核验或执行异常规则，已通过规则不显示。
- 悬浮审核助手：点击页面右下角“审核助手”，选择新办/注销并发送申请单编号；聊天框按经办人、公司、操作员阶段分别展示风险等级、审核意见及对应需关注规则，并可跳转到完整审核记录。
- 真实管理页面助手：`browser_extension` 提供 Edge/Chrome 扩展，可在 `https://i.chinaport.gov.cn/*` 注入同样的悬浮助手并调用本机 8010 服务；安装说明见 [browser_extension/README.md](browser_extension/README.md)。
- 历史审核：左侧保留每个申请单的最新审核记录，可按申请单号或公司名称检索；重新审核会生成新版本，不覆盖旧记录。
- 批量审核：勾选申请单并创建任务。每一条记录调用与单笔审核相同的审核服务，不存在两套规则。
- 批量筛选：支持按业务类型、申请日期、申请单状态和关键词筛选，并以表格展示三个审核环节的风险级别及意见。
- 风险展示：颜色图标与风险文字同时显示，绿色为无明显风险、蓝色为低风险提醒、橙色为较高风险、红色为高风险、灰色为未核验或信息不足。
- 结果展示：单笔和批量页面初次打开时仅显示审核操作界面；提交正常审核或打开历史审核记录后才展示对应结果。
- 高风险、未核验和执行异常分别展示。
- 人工结论只允许“无异常”“进一步核查”“退回补充材料”，并独立留痕。

## 8. 主要 API

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/health` | 服务、数据库与业务表导入状态 |
| POST | `/api/data-source/refresh` | 重新导入 A/B/C/D 业务表 |
| GET | `/api/applications` | 查询申请单 |
| GET | `/api/applications/{申请单编号}` | 单笔申请详情 |
| POST | `/api/audits/single` | 执行单笔审核 |
| POST | `/api/audits/batch` | 创建批量审核任务 |
| GET | `/api/audit-jobs/{任务ID}` | 查询批量进度和结果 |
| GET | `/api/audits/{审核ID}` | 查看审核证据和人工结论 |
| GET | `/api/audits/history/search` | 按申请单号或公司名称查询历史审核 |
| GET | `/api/audits/by-application/{申请单编号}` | 查询同一申请的全部审核版本 |
| POST | `/api/audits/{审核ID}/decision` | 保存人工结论 |
| GET | `/api/rules` | 查看规则版本和配置 |

## 9. 测试

```powershell
uv run pytest
```

覆盖重点包括：多工作表导入、A/B/C/D数据库隔离、历史窗口不读取未来记录、11项新办规则、2项注销规则、企查查状态核验、单笔/批量结果以及人工结论留痕。

## 10. 第二阶段数据 API

审核逻辑只依赖 `ApplicationDataSource` 接口，当前启用的是 `DatabaseApplicationDataSource`。项目同时保留兼容的 `ExcelApplicationDataSource` 和预留的 `CustomsApiApplicationDataSource`。

当电子口岸正式接口可用时，可配置：

```dotenv
CARD_AUDIT_DATA_SOURCE_TYPE=customs_api
CARD_AUDIT_CUSTOMS_API_BASE_URL=http://customs-data.internal
CARD_AUDIT_CUSTOMS_API_API_KEY=internal-token
```

预留接口约定为：

```http
GET /audit-data/snapshot
Authorization: Bearer internal-token
```

返回一个带 `source_version`、`generated_at` 和 `items` 的完整分析快照。使用完整快照是因为法人、操作员、电话和地址关联规则必须查询其他申请记录。
