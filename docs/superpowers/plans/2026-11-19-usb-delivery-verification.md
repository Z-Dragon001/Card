# U 盘交付与远程验证记录

用户要求将离线安装包整理到 `S:/Workfile/VScode/Card2`，并授权使用免密可达的 `222.20.98.63` 验证。

- [x] 检查目标目录：初始为空；写入时使用用户明确授权的路径，不覆盖其它文件。
- [x] 检查远程环境：SSH 用户 zxl；宿主 x86_64、Tongwandou/atzlinux 12（Debian 衍生），不是目标 ARM64 服务器；无免密 sudo，已有 Docker 权限。
- [x] 建立隔离构建目录 `/home/zxl/card-audit-delivery.f57yuZWl`。不使用宿主 `/opt/card-audit`，不修改宿主 systemd、驱动或内核仿真注册。
- [x] 验证 Ubuntu 22.04.5 ARM64 用户态：通过官方 BuildKit 提供的用户态仿真器执行 ARM64 程序及子进程成功。Docker 自带平台列表不等于实际可执行；默认探测的 exec format error 已通过显式仿真解决。
- [x] 源码白名单打包：138 文件，排除 .env、数据库、现有模型、私钥与缓存。暂存于项目 `build/usb-delivery-20261119`。
- [x] 在隔离环境生成包含独立 Python 和锁定依赖的 ARM64 版本包，并运行 Linux 测试。
- [x] 禁网验证解包、签名、专用服务账号运行、网页/API、维护阻断、SQLite WAL 备份恢复与凭据解密。systemd 仅静态验证，不把它报告为真实开机运行验证。
- [x] 将生成的包下载回本机、使用本次本地发布密钥签名、验证 SHA256 和归档平台。
- [x] 将包、签名、公钥、安装入口和中文说明放入 Card2，并逐文件校验副本。

公开镜像来源：Canonical `public.ecr.aws/ubuntu/ubuntu:22.04`；构建工具 `ghcr.io/astral-sh/uv:0.10.12`。服务器原 Docker Hub 镜像配置返回 401，未更改其配置或读取代理凭据。

发布私钥单独保存在项目 `.codex_tmp/release-signing/release-private.pem`，不放入交付目录或传到服务器。公钥 DER SHA256：`281A6A7F47E0FB155DF4DA3ACCEF6FF15C148D5B771A069E29B090318D564C5A`。

第一轮测试未完成，进程多次处于磁盘等待状态；仅停止了已确认属于本任务的 Docker 构建客户端。第二轮使用独立 tmpfs 测试临时目录，并输出每项测试结果及超时线程栈；应用代码没有因这次环境诊断而改动。最终安装包的禁网解包、服务账号启动和备份恢复仍在普通容器文件系统执行。

构建日志：远程任务目录 `build.log`（首次中止）、`fixed-package-build.log`（最终构建）；测试记录为 `fixed-native-output/linux-native-tests.txt` 和 `arm64-final-regression.txt`。目标机的真实 systemd 生命周期、昇腾推理、硬件兼容和断电验收仍需单独完成。

## Linux 验证发现的问题

- 内存测试目录必须为挂载点下的子目录，不能将 pytest 的 basetemp 直接设为挂载点；后者会导致目录清理失败。已修正构建验证配置。
- ARM64 原始完整测试：252 passed、25 skipped（Node 未安装）、13 failed。12 项与模型停止后的重启端口误判有关，另 1 项为同步子进程未在 15 秒内进入登录等待；不能将此轮报告为全通过。
- 最小子进程退出检查通过，否定了“所有仿真子进程都不能终止”的假设。
- 最小 TCP 重绑定复现：服务和连接均已关闭时，普通 bind 返回 errno 98；设置 SO_REUSEADDR 后 bind 成功。应用此前在 Linux 将 TIME_WAIT 当成实际占用。已在 POSIX 模型端口预检查添加 SO_REUSEADDR，保留 Windows 行为，并继续验证真实监听端口仍被拒绝。
- 修正后 Windows 全量测试：287 passed、3 skipped、1 warning，51.05 秒。缺少 Node 而在远程跳过的 25 项页面/浏览器协议测试由本次 Windows 测试覆盖。
- 新版构建入口为 `Dockerfile.fixed-package`，打包临时文件在 4 GiB tmpfs 中生成，最终包仍写入 `/out`。源码白名单包额外叠加本次 `runtime_fix.py` 修正；发布私钥仍仅在本机。

## 最终证据

- 原生 Ubuntu 22.04 x86_64：修复前 12 failed / 253 passed / 25 skipped；修复后 265 passed / 25 skipped，43.63 秒。均使用项目原始测试时限。
- ARM64 仿真：最终 264 passed / 25 skipped / 1 failed，305.85 秒。暂存测试副本将模型提交入口等待 5 秒改为 30 秒、同步进程启动等待 15 秒改为 90 秒。剩余失败为子进程内部和父进程读取的 `/proc` 创建标识不同。独立最小检查复现（59581149 vs 59581147）。不更改生产进程身份保护，不声称 ARM64 完整回归全部通过；真实 ARM64 仍需验收同步生命周期。
- 禁网包验收通过：Python 3.12.13、服务账号启动、HTTP、2 MiB 临时上传、维护阻断、WAL 备份恢复、密钥及凭据保留、重新启动、systemd 静态验证。
- 包体积 115223652 字节；SHA256 `7018f42c9bd1edb23527855a219182ec1f38dab73da890668b374ea5a7c45a3c`。
- 本机 RSA 3072 位重新签名后验证通过；全部 9801 文件与清单相符，119 个 ARM64 ELF 核验通过，包内 runtime.py 与已验证工作区一致。
- 本机平台检查首次过严，拒绝了 Selenium 上游多平台依赖内附的备用 x86_64 管理器；核查选择代码实际在 aarch64 使用 linux-arm64，并要求该 ARM64 ELF 存在后通过。未修改安装包内容或上游依赖。
- 交付说明与报告位于暂存目录 `build/usb-delivery-20261119`，仅按白名单复制成品至 Card2。
- 最终交付目录 `S:/Workfile/VScode/Card2`，共 14 个文件、115244838 字节；全部副本 SHA256 与已验证暂存文件相符，Card2 内安装包最终签名再次验证通过。包含包、签名、校验值、公钥、安装脚本、中文说明、验证报告、原始验证记录和 SHA256SUMS；不含私钥、业务数据或构建环境。
