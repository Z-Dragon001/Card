# Ubuntu ARM64 安装与更新

本方案将审核系统安装为服务器上的 systemd 服务。运行服务器不需要 VS Code、Git、uv 或另外安装 Python 3.12；浏览器用户无需安装客户端。应用运行环境随版本包提供，系统原有 Python 3.10 保持不变。

**交付状态：**实际安装包与验证记录以交付目录中的说明为准。构建运行环境必须为 Ubuntu 22.04 ARM64；在 x86 主机上使用 ARM64 仿真环境构建时，应明确记录这一点。用户态运行测试不代替目标服务器上的 systemd、硬件推理、升级及恢复验收。

## 1. 发布人员制作安装包

使用 Ubuntu 22.04 ARM64 构建机，准备本项目代码、uv、OpenSSL、系统 Python 3.10。构建机可以联网，构建工具通过 uv 取得独立 Python 3.12，并按 `uv.lock` 安装 ARM64 依赖。生产服务器不会在安装时下载 Python 依赖。

首次由发布负责人生成签名私钥，妥善备份，后续版本使用同一私钥。私钥只保留在受控发布环境，不传到生产服务器，也不放入安装包。

```sh
umask 077
mkdir -p "$HOME/.config/card-audit-signing"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 \
  -out "$HOME/.config/card-audit-signing/release-private.pem"

uv run python tools/build_linux_release.py --version 1.0.0 \
  --signing-key "$HOME/.config/card-audit-signing/release-private.pem"
```

已有独立 Python 3.12 时，增加 `--python-home /path/to/standalone-python`，避免重新下载运行时。不能传入 `.venv` 或系统 Python 目录。

构建新版本（`--upgrade-from` 可以重复填写）：

```sh
uv run python tools/build_linux_release.py --version 1.1.0 --upgrade-from 1.0.0 \
  --signing-key "$HOME/.config/card-audit-signing/release-private.pem"
```

输出至 `dist/linux/`：

```text
card-audit-1.0.0-ubuntu22.04-arm64.tar.gz
card-audit-1.0.0-ubuntu22.04-arm64.tar.gz.sig
card-audit-1.0.0-ubuntu22.04-arm64.tar.gz.sha256
release-public-1.0.0.pem
```

版本包包含独立 Python、应用及静态页面、依赖、规则基线、爬虫核心代码、管理工具、浏览器扩展源码、说明和发布清单。浏览器扩展安装在需要使用电子口岸悬浮助手的客户端电脑上，不安装到 Linux 服务；客户端分发前需将 `browser_extension/manifest.json` 的 `host_permissions` 改为审核服务器地址，并保留端口 `8010`。排除开发环境、业务数据库、`.env`、模型和密钥。第三方 Python 依赖的许可证保留在各自 `dist-info` 中，独立 Python 发行版的许可证随运行时复制；发布负责人还应核对所有再分发许可。

构建会检查依赖、在临时数据目录启动应用、验证维护状态及页面，并校验签名后的最终包。构建记录位于包内 `build-info.json`。`--schema` 是数据库兼容代号：只有旧、新程序都可读写同一数据结构时才能保持相同代号；发生不兼容变更必须递增，并实现和测试应用中的迁移逻辑。安装器不推测未知数据库迁移。

## 2. 首次安装

适用服务器：Ubuntu 22.04 ARM64/aarch64，使用 systemd，具有系统 Python 3.10、OpenSSL 和管理员 sudo 权限。安装器不修改 CANN、驱动、固件或 Toolbox。运行前检查磁盘空间、端口、运行依赖及目录权限。

将安装包、分离签名和**已经通过独立可信渠道核对的发布公钥**放到服务器。同一个下载目录中的公钥本身不能证明发布者身份。可通过另一可信渠道核对公钥 DER 的 SHA256 指纹：

```sh
openssl pkey -pubin -in release-public-1.0.0.pem -outform DER | openssl dgst -sha256
```

先验证整个包，再提取并执行安装器；不要跳过第一条命令：

```sh
openssl dgst -sha256 -verify release-public-1.0.0.pem \
  -signature card-audit-1.0.0-ubuntu22.04-arm64.tar.gz.sig \
  card-audit-1.0.0-ubuntu22.04-arm64.tar.gz
```

只有输出 `Verified OK` 才继续：

```sh
mkdir card-audit-installer-1.0.0
tar -xzf card-audit-1.0.0-ubuntu22.04-arm64.tar.gz -C card-audit-installer-1.0.0
sudo sh card-audit-installer-1.0.0/install.sh \
  --bundle "$PWD/card-audit-1.0.0-ubuntu22.04-arm64.tar.gz" \
  --public-key "$PWD/release-public-1.0.0.pem"
sudo card-audit-admin status
```

安装器再次验证签名并进行安全解包，固定发布公钥，创建非登录服务账号 `card-audit`，注册开机启动服务。首次安装失败时，可用安装目录中的稳定管理工具继续恢复，不依赖一个已经成功启动的应用。

默认访问 `http://127.0.0.1:8010`。服务器管理员可通过 SSH 转发访问设置页面：

```sh
ssh -L 8010:127.0.0.1:8010 管理员@服务器地址
```

从 1.0.1 起，模型与企查查设置也支持 `http://服务器IP:端口` 直接管理：将 `shared/.env` 中的 `CARD_AUDIT_HOST` 改为 `0.0.0.0` 后重启服务，并按实际网络范围放行端口即可。访问工作台和修改共享设置前需先登录管理员账号；`/api/operations/status` 运维接口继续由服务端限制为服务器本机使用。浏览器跨站请求仍会被拒绝，地址需使用服务器 IP 或 localhost，不能使用任意 DNS 域名。

在管理员电脑打开 `http://127.0.0.1:8010`。团队上线入口应配置身份认证；当前应用尚无账号权限体系，安装器不会自动开放公网或防火墙。端口和监听地址在 `/opt/card-audit/shared/.env` 中修改，修改后执行 `sudo systemctl restart card-audit`。安装版支持 `127.0.0.1` 和 `0.0.0.0`；端口需直接填写数字。程序启动成功不等于模型、企查查或采集端已经完成业务配置。

## 3. 安装后的目录

```text
/opt/card-audit/
├── admin/                 # 稳定管理引导与应急恢复工具
├── state/                 # 固定公钥、升级状态、维护标记、硬件检查记录
├── releases/
│   ├── 1.0.0/             # Python、应用、静态资源、该版本管理工具
│   └── 1.1.0/
├── current -> releases/1.1.0
├── shared/
│   ├── .env               # 实例配置，升级不覆盖
│   ├── data/              # 全部数据库、人工记录、设置、加密密钥
│   ├── models/            # 从 U 盘等渠道复制的模型
│   ├── runtime/llama/     # 模型运行组件
│   ├── spider_data/       # 原始导入文件
│   └── logs/
├── backups/               # 升级前的完整数据和配置快照
└── spool/                 # root 私有下载和解包暂存目录
```

程序和版本指针由 root 管理，服务账号只能写入所需持久目录。模型文件不随应用升级复制或删除。管理员导入模型后要确保服务账号可读取，例如将模型复制到 `shared/models/` 并赋予 `card-audit` 所有权；不要把 Windows 运行组件复制给 Linux 使用。

数据库、Excel 输入和快照路径必须位于 `shared/data` 内，原始爬虫文件位于 `shared/spider_data`；不允许通过配置指向备份范围外的数据库或链接。配置中的相对路径始终相对于 `shared`。程序升级只替换 `releases/` 下的程序文件，保留 `shared/data`、`shared/.env`、`shared/spider_data`、模型和运行组件。新服务器要沿用现有业务数据时，应在停机并完成备份后迁移活动数据库；不要用安装包里的空目录覆盖服务器数据。

## 4. 联网更新和本地更新

发布人员将经过验收的新包及 `.sig` 放在同一个 HTTPS 发布站点。系统不内置虚构的更新服务器，也不自动轮询或自动安装新版。管理员取得真实发布地址后执行：

```sh
sudo card-audit-admin update --url 'https://你的发布站点/releases/card-audit-1.1.0-ubuntu22.04-arm64.tar.gz'
```

默认从同路径追加 `.sig` 取得签名；必要时使用 `--signature-url` 指定同来源 HTTPS 地址。跨来源或降级至 HTTP 的跳转会被拒绝。下载不完整不会进入更新流程。

已经下载或用 U 盘带来的包：

```sh
sudo card-audit-admin update --bundle /path/card-audit-1.1.0-ubuntu22.04-arm64.tar.gz
```

更新先校验和准备新版，再阻止新业务，等待当前请求、批量审核和模型管理任务完成。默认最多等待 300 秒，可增加 `--wait 900`；超时则取消更新，现有任务继续运行。随后停止服务及子进程，备份所有数据库、配置和密钥，启动新版维护检查，成功后恢复业务。更新会短暂停机，不能作为零停机部署使用。

同版本同内容重复安装不会重置数据；同版本不同内容会拒绝。更新不支持未声明来源的跨版本跳跃。所有版本仍使用单个应用进程，不能额外启用多 worker。

## 5. 状态、恢复、回退和卸载

```sh
sudo card-audit-admin status
sudo card-audit-admin logs --lines 200
sudo card-audit-admin recover
sudo card-audit-admin rollback 1.0.0
sudo card-audit-admin uninstall
```

未开放新版业务前失败：恢复升级前数据库、密钥与旧程序。已经开放业务后失败：恢复命令重试当前版本并保留所有新数据，不会静默用旧备份覆盖。恢复旧版本后开放业务也有相同保护。恢复过程中断时可再次执行 `recover`；备份不完整或校验失败时不会用于恢复。

`rollback` 仅允许选择仍保留、文件校验正确且 schema 兼容的旧版本，保留当前数据。不兼容的数据库回退需要另行制定数据恢复方案。

管理命令随 `current` 使用当前版本的管理实现；若新版管理工具本身不能启动，可使用首次固定的应急引导：

```sh
sudo /usr/bin/python3 -I -B /opt/card-audit/admin/run.py --bootstrap status
sudo /usr/bin/python3 -I -B /opt/card-audit/admin/run.py --bootstrap recover
```

应急工具支持本交付格式（format=1）的事务。未来若变更管理协议，必须同时设计引导工具迁移，不能仅改变包内格式。

卸载会停止并移除服务、管理命令和版本程序，保留 `shared`、密钥、备份及应急管理工具。删除持久数据需要管理员另外明确执行。升级快照只备份本实例的数据和配置；模型及原始导入文件保持原处，应由运维另做灾备。

## 6. 目标机验收清单

以下步骤在新建的独立 Ubuntu 22.04 ARM64 验收机完成，不能直接对生产数据做故障注入：

- 构建 1.0.0 和声明从 1.0.0 升级的 1.1.0，确认构建记录的运行时检查通过。
- 断网首次安装，检查原系统 Python 3.10 未改变；检查 systemd 开机启动、网页、本机及局域网 IP 设置入口。
- 创建合成申请、审核记录、风险名单、集成配置与模型占位文件，记录数据库/密钥和模型摘要；更新后逐项确认保留。
- 验证篡改签名、错误架构、磁盘空间不足、未知升级来源、同版本内容不同及并发更新均会拒绝。
- 在审核任务运行中触发升级并验证等待/超时行为；确认停止后没有本实例遗留写入进程。
- 在备份、切换、新版启动阶段模拟中断，执行恢复；在开放后写入新记录，再模拟健康检查失败，确认恢复不丢新记录。
- 验证兼容程序回退与卸载保留数据。执行 `uv run pytest tests/test_delivery* tests/test_deployment_paths.py tests/test_release_build.py tests/test_operations.py`，其中 POSIX root 目录权限测试需在隔离环境以 root 运行。

1.0.2 增加 Linux 昇腾 CANN 后端：检测 NPU 与 Toolkit，导入已编译运行器或在服务器编译固定版本 llama.cpp。首次使用需准备 CANN Toolkit 和编译工具；本应用包不包含 CANN 驱动、预编译 NPU 运行器及模型权重。初次接入可执行 `sudo card-audit-admin configure-cann`，刷新服务设备组权限并重启。

1.0.3 默认以 `--reasoning off` 启动本地模型，增加 JSON 验证预算和重试，汇总设备卸载证据。生成成功但缺少原生权重加载日志时显示警告并允许继续，现场仍需通过 npu-smi 确认模型进程和 HBM 占用。已可用的 CANN 组件与模型无需替换。详细操作及停用临时补丁的说明见交付目录《更新说明.txt》。

验证边界：代码测试和安装包完整性校验不能替代目标服务器上的 CANN 编译、模型生成与真实 NPU 占用验收。无桌面 Linux 的物理卡登录、浏览器及爬虫适配也须另行验收。Windows 的 DPAPI 凭据首次迁移到 Linux 时需要重新填写；后续 Linux 更新保留主密钥和配套数据库。
