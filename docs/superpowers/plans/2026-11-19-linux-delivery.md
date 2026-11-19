# Linux 安装与更新 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 交付自带 Python 的 Ubuntu 22.04 ARM64 安装与更新工具，支持签名校验、HTTPS 下载、数据保留、维护及失败恢复。

**Architecture:** root 管理的版本目录与持久数据分离，systemd 托管单应用进程。标准库管理工具在切换版本前校验、排空请求、停服备份，维护模式验证新版本后才开放业务。

**Tech Stack:** Python 3.10+ 管理工具、Python 3.12 应用、OpenSSL RSA/SHA256 签名、systemd、uv 锁定构建、pytest。

**Spec:** `docs/superpowers/specs/2026-11-19-linux-offline-delivery-design.md`

## Global Constraints

- 用户已批准开发并补充服务器可联网下载更新包；本次不再次请求执行许可。
- 本会话原生实现，最后使用独立审查；可选执行技能未安装时使用本会话原生工具，不因此中断已授权工作。
- 固定生产根目录 `/opt/card-audit`，Ubuntu 22.04 / aarch64；不替换系统 Python 或昇腾驱动。
- 不向现有业务数据库、运行服务或真实第三方接口执行测试；使用临时合成数据。
- 不提交已有未提交修改；应用包排除真实业务资料、密钥、模型和运行缓存。
- 不将 Windows 检查结果描述为 Linux ARM64/systemd/NPU 实机验收。

## Review Focus

- 维护开始时后台批次尚未结束：拒绝新业务并等待已有任务，不提前备份。
- 新版本修改数据库后启动失败：连同密钥恢复升级前快照；已开放写入后不静默恢复旧数据。
- 恶意归档、错误签名、重定向与半下载：验证失败不停止旧服务、不执行包内代码。
- 断电发生在停止、备份、切换或开放时：持久状态可识别并恢复，不把不完整备份用于恢复。
- 路径越界、空间不足、同版本及旧版本：在破坏性步骤前拒绝或明确幂等返回。

### Task 1: 应用维护与就绪检查

**Files:** 新增 `src/card_audit/operations.py`、`tests/test_operations.py`；修改 `main.py`、`config.py`。
**Interfaces:** `MaintenanceMiddleware` 从 root 管理的标记文件判断维护状态，完整跟踪 ASGI 请求（含后台任务）；`GET /api/operations/status` 仅本机访问，报告维护、版本、活动请求、批次、模型任务、数据库就绪；维护启动禁止同步/模型自动恢复与数据源自动导入。
- [x] 先写请求阻断、后台任务计数、状态访问控制和维护启动无副作用测试，运行确认缺失行为。
- [x] 实现中间件及状态接口，补充路径验证入口供安装器使用。
- [x] 运行针对性测试并检查正常启动与已有接口兼容。

### Task 2: 签名发布包与一致性备份

**Files:** `deploy/linux/card_audit_admin/{bundle,storage}.py`、`tests/test_delivery_bundle.py`、`tests/test_delivery_storage.py`。
**Interfaces:** 完整 tar.gz 分离签名校验后安全解包到新目录；清单声明版本、支持来源、schema 和文件摘要；本地持久文件备份及校验，拒绝链接/越界，SQLite 备份保证一致性。
- [x] 编写实际签名、篡改、目录穿越、特殊文件、错误架构、密钥保留、WAL 恢复测试并观察失败。
- [x] 实现标准库与 OpenSSL 支持的校验、提取和备份恢复接口。
- [x] 针对性验证正确包可用，错误包不产生服务副作用。

### Task 3: 服务器管理、更新与中断恢复

**Files:** `deploy/linux/card_audit_admin/{host,manager,cli}.py`、`deploy/linux/run.py`、`deploy/linux/install.sh`、`tests/test_delivery_manager.py`。
**Interfaces:** `install/update --bundle/--url`、`status`、`logs`、`recover`、兼容 schema 的 `rollback`、保留数据的 `uninstall`。Linux host 适配层集中 systemd/账号/原子指针；升级状态与排他锁位于 root 管理目录。
- [x] 使用真实临时文件及 SQLite、受控服务适配器覆盖成功更新、迁移后失败、维护超时、断电恢复、错误版本和回退保护。
- [x] 实现 Linux 预检、root 权限、内置运行时就绪、受管路径校验、systemd 安装、更新状态机与保留数据卸载。
- [x] 实现有界 HTTPS 下载与同来源重定向限制，使用首次固定公钥验证；在线离线共用更新流程。
- [x] 检查第一次安装与失败重试、已开放写入后的恢复边界、专用服务用户权限。

### Task 4: 构建交付与验证文档

**Files:** `tools/build_linux_release.py`、`deploy/linux/README.md`、必要构建脚本、`README.md`、`tests/test_release_build.py`。
**Interfaces:** 从锁文件与 Python 3.12 分发构建目标包、发布清单、签名和哈希；不包含开发数据；构建机必须明确架构及验证范围。
- [x] 先用可控构建输入验证资源白名单、版本与路径、危险链接、数据排除及不匹配平台拒绝。
- [x] 实现本机 Linux ARM64 构建与可执行检查；若当前环境不具备目标执行能力，提供可直接执行的目标构建流程并如实标明未实机验证。
- [x] 编写首次信任公钥、安装、HTTPS 更新、本地更新、状态、恢复与卸载说明。
- [x] 运行项目完整 pytest、脚本检查、差异检查；可用时在隔离 Linux 环境验证。
- [x] 独立全量审查，修复重要问题并复验；记录实际交付物与未验证事项。

## 验证记录

- 已完成全部代码步骤；目标服务器验收仍未执行，不计为完成的服务器部署。
- 项目全量测试：287 passed, 3 skipped, 1 warning（49.71 秒）。跳过项包含 POSIX root 权限、Windows 未授权符号链接，以及原有的平台测试；警告为现有 Starlette/httpx 弃用提示。
- 全量测试后对独立 Python 的 EXTERNALLY-MANAGED 暂存副本处理进行了专项复验，4 个构建测试通过；源运行时保持不变。
- 应用 wheel 本机构建成功，检查了维护入口、页面和地区资源，以及无数据库/密钥/模型载荷。该 wheel 不等于包含 ARM64 Python 和依赖的完整 Linux 安装包。
- 管理工具通过 Python 3.10 语法检查，命令帮助可运行；安装 shell 文件为 LF，git diff --check 无错误。
- 已完成独立审查并修复：目录穿越权限、恢复旧版本再次开放后的数据边界、备份/恢复 fsync、管理器跟随版本、字节码污染、下载/解包前空间预检、临时目录、独立 Python 标记问题。
- 补充故障注入验证：首次安装失败可重试；排空请求期间管理器中断后的恢复不会终止旧任务；恢复后新增业务写入不会再次被旧备份覆盖。
- 当前交付物为构建工具、安装器、管理器、说明和测试。无可用 Ubuntu 22.04 ARM64/systemd 目标机，因此没有生成或宣称已验收的正式 ARM64 安装包；没有修改主机系统服务或昇腾组件。
- 实机验收步骤记录于 deploy/linux/README.md，包含断网首装、开机启动、大文件导入、升级、断电恢复、回退和卸载。
