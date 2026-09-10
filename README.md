# 海关制卡智能辅助审核系统

第一阶段以原始 Excel 为唯一业务数据源，提供申请单号驱动的单笔审核、可筛选的批量审核、历史审核查询、15 项风险规则、关联分析、企业信息接口以及可替换的大模型摘要能力。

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

打开 `.env`，至少修改 Excel 路径：

```dotenv
CARD_AUDIT_EXCEL_PATH=W:/海关项目/制卡业务数据.xlsx
```

启动系统：

```powershell
uv run card-audit
```

浏览器打开：

```text
http://127.0.0.1:8000
```

接口文档：

```text
http://127.0.0.1:8000/docs
```

如果暂时没有业务 Excel，可以生成一份只包含脱敏演示数据的文件：

```powershell
uv run python scripts/create_demo_excel.py
```

然后在 `.env` 中设置：

```dotenv
CARD_AUDIT_EXCEL_PATH=data/demo_applications.xlsx
```

## 3. Excel 数据如何提供

系统不上传、不回写业务 Excel，而是通过 `.env` 中的绝对路径只读访问：

```dotenv
CARD_AUDIT_EXCEL_PATH=W:/海关项目/制卡业务数据.xlsx
```

Windows 路径建议使用 `/`，也可以使用转义后的反斜杠。运行系统的 Windows 账号必须对该文件拥有读取权限。

系统读取工作簿的第一个工作表，并把第一行识别为表头。最低必要字段：

- 申请单编号
- 统一社会信用代码
- 单位名称

完整推荐字段：

```text
申请单编号、统一社会信用代码、单位名称、申请单类型、申请卡类型、
数据来源、申请单状态、申请时间、制卡机构、法人卡号、操作员卡号、
经办人、经办人身份证、经办人电话、企业地址、法定代表人姓名、
法人身份证号码、法人电话、操作员姓名、操作员证件号码、操作员电话、
邮寄信息、政务平台核验结果、人脸识别核验结果、公章核验结果、字迹核验结果
```

后四个核验结果字段允许不存在。不存在时，对应规则显示“未核验”，不会被误判为通过。

读取过程：

1. 一次性读取原文件字节；
2. 计算 SHA-256 数据版本；
3. 在 `data/snapshots/` 保存只读审核快照；
4. 在内存中建立法人、操作员、经办人、电话、地址和时间关联索引；
5. 原始 Excel 保持不变。

Excel 更新后，可在页面左侧点击“重新读取数据源”，或调用：

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/data-source/refresh
```

审核结果、批量任务和人工结论保存在 `data/system.db`。该文件是系统状态库，不是业务数据源，也不替代 Excel。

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

开发阶段必须保持 `CARD_AUDIT_LLM_ALLOW_RAW_PII=false`，系统会对证件号和电话号码脱敏后再发送。模型只生成解释和建议，不决定最终风险等级。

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

正式内网无法访问互联网时，可让海关内部企业信息服务实现相同协议，系统配置保持不变。

## 7. 单笔与批量审核

- 单笔审核：输入申请单号后自动获取完整数据，分别生成经办人、公司、操作员三个环节的风险级别和审核意见。
- 历史审核：左侧保留每个申请单的最新审核记录，可按申请单号或公司名称检索；重新审核会生成新版本，不覆盖旧记录。
- 批量审核：勾选申请单并创建任务。每一条记录调用与单笔审核相同的审核服务，不存在两套规则。
- 批量筛选：支持按申请日期、申请单状态和关键词筛选，并以表格展示三个审核环节的风险级别及意见。
- 风险展示：颜色图标与风险文字同时显示，绿色为无明显风险、蓝色为低风险提醒、橙色为较高风险、红色为高风险、灰色为未核验或信息不足。
- 展示样例：单笔和批量页面初次打开时显示虚构审核样例，便于在企业信息接口尚未接入时演示完整结果界面；样例不会写入数据库、调用外部接口或参与统计，真实审核结果会自动替换样例。
- 高风险、未核验和执行异常分别展示。
- 人工结论只允许“无异常”“进一步核查”“退回补充材料”，并独立留痕。

## 8. 主要 API

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/health` | 服务与 Excel 状态 |
| POST | `/api/data-source/refresh` | 重新读取 Excel |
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

覆盖重点包括：Excel 原文件不变、跨记录关联规则、15 项规则完整执行、单笔/批量结果以及人工结论留痕。

## 10. 第二阶段数据 API

审核逻辑只依赖 `ApplicationDataSource` 接口，当前启用的是 `ExcelApplicationDataSource`。项目已经预留 `CustomsApiApplicationDataSource`；规则引擎、批量任务、模型和页面无需改写。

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
