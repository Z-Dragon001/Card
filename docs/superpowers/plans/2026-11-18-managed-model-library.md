# 固定模型目录与 Linux 运行组件实施计划

**Goal:** 隐藏运行路径，模型从项目目录下拉选择，支持 Windows/Linux，启动成功自动接入审核。

**Architecture:** 由独立 ModelLibrary 管理 `runtime/llama` 与 `models`；下载器匹配宿主系统和架构，安全解压 ZIP/TAR。运行器只执行受管目录中的组件，并在成功启动后由配置服务原子更新审核来源。

**Tech Stack:** Python / FastAPI / pathlib / tarfile / 原生 JavaScript。

**Spec:** 用户本轮明确的目录、Linux、下拉选择、移除“用于审核”按钮要求，取代上一版设计中的手填路径和单独启用步骤。

## Global Constraints
- 项目根目录默认为启动工作目录；所有路径在服务创建时固定，部署记录使用相对文件标识。
- 组件目录 `runtime/llama`，模型目录 `models`；前端不提供运行路径或模型路径输入。
- 支持 Windows x64、Linux x64/ARM64；CPU 与 NVIDIA CUDA 按官方发布资产匹配。
- 模型由管理员放入 models 文件夹，支持子目录；刷新列表后选择单文件 GGUF，部署前检查硬件与文件。
- 启动通过健康和生成检查后自动供新审核使用；启动期间配置发生变化时不覆盖新配置；失败或取消不切换来源。
- 系统重启自动启动只恢复已启用的本地模型，不覆盖外部 API。

## Review Focus
- 模型文件被删除、目录穿越、目录外链接：阻止部署，提示刷新。
- Linux TAR 中的相对共享库链接与 CUDA 附件目录：安全展开，依赖置于二进制旁。
- 更换平台或搬迁项目：不继续使用旧绝对路径或不匹配的组件。
- 安装取消、半包、启动失败：保留已验证的组件和审核来源。
- 启动与外部配置并发更新：配置版本冲突必须可见，不覆盖新选择。

## Task 1: 固定目录与 Linux 安装
- [x] 增加目录扫描/安全路径、Linux 资产与归档解压的失败测试。
- [x] 实现 integrations/library.py、archives.py；修改 downloads.py、config.py、runtime.py、schemas.py 和 api.py。
- [x] 验证 Windows/Linux 包选择、路径边界、软链接实体化、执行权限处理以及目录扫描。

## Task 2: 启动即接入审核与页面
- [x] 增加成功启动、失败/取消、并发配置更新的行为测试。
- [x] service.start_local 绑定版本和成功回调；启动提交与取消共用互斥锁；resume 仅恢复已启用的相同部署。
- [x] index.html / integrations.js 移除路径与启用按钮，增加目录下拉和刷新，显示自动匹配的系统/组件状态。
- [x] 更新 README、忽略运行文件；全套 pytest、JS 语法和浏览器检查；独立最终审查。

## 验证记录

- `pytest -o addopts='' -q --tb=short`：250 passed，1 skipped。跳过项为本机不允许创建文件符号链接；目录跳转与归档内部链接安全检查已通过。
- JavaScript 语法检查、git diff --check 通过。
- 隔离浏览器页面验证：空目录与新增模型扫描、子目录模型选择、实际主机硬件检测、外部 API 草稿保存、多页面版本冲突、390px 宽度控件无横向越界。
- 最终独立审查指出的恢复部署 ID、轮询版本、提交取消竞态均已修复并复核。
- 本机为 Windows；Linux 发行包匹配和 TAR/CUDA 库布局使用自动化测试验证，未在 Linux 实机执行大模型。未下载真实模型、未调用收费 API。
