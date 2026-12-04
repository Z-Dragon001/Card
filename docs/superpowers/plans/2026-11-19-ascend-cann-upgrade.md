# 昇腾 CANN 本地部署升级 Implementation Plan

> 用户已在前一轮确认方案并要求完成升级。本会话直接实施，不重复请求批准；不连接任何远程服务器。

**Goal:** 将昇腾接入本地模型检测、组件准备、部署、启动/停止和自动恢复，并交付 1.0.2 签名升级包。

**Architecture:** 新增独立 CANN 适配模块，沿用现有 RuntimeManager 的任务、进程所有权和配置激活机制。组件位于 shared/runtime/llama-cann，模型仍位于 shared/models；支持标准目录已有组件、离线包导入和固定源码构建，全部先检查后登记，失败保留旧记录。

**Tech Stack:** Python / FastAPI / 原生 JavaScript；Linux ARM64，llama.cpp CANN。

**Spec:** 本会话上一条已批准的四步接入说明。

## Global Constraints

- 模型来源保持本地部署、外部 API 两种；CPU/CUDA 保留；不新增网页管理员权限。
- 不覆盖驱动、固件、CANN、系统 Python 或业务数据；运行路径由项目管理。
- 无真实 NPU 时只验证适配与生命周期，不宣称 CANN 9.2 实机兼容或推理已验收。
- 组件源码固定版本及提交；页面安装不执行 apt/sudo。依赖不足时给出服务器准备指引。
- 交付采用已验证 ARM64 基础包更新 Python/静态资源和安装器，原生依赖保持不变，说明验证边界。

## Review Focus

- NPU 不可见/无权限/内存未知时禁止误判为可部署，不退回 CPU。
- 多卡物理编号、芯片编号与逻辑编号对应正确；屏蔽 MCU 行。
- 组件后端不匹配、离线包错误、构建失败和取消不破坏已安装组件。
- CANN 环境只传给子进程；安装/探测子进程可取消、退出时回收。
- 词表、零张量、损坏及分片 GGUF 不出现在可部署列表；测试使用有张量的最小文件。

## Tasks

- [x] 1. 新增 tests/test_cann_runtime.py 的硬件/环境/资源与生命周期失败用例，再实现 integrations/cann.py、hardware.py、schemas.py。
- [x] 2. 先测试组件识别、导入、固定源码构建失败及取消，再实现 cann_install.py 与 RuntimeManager 集成，保留既有 CPU/CUDA 行为。
- [x] 3. 先增加模型过滤回归，再增强 GGUF 检查和目录扫描；修改静态页面的 CANN 选项、设备说明与安装反馈。
- [x] 4. 更新 Linux 安装器的昇腾设备组权限及可写缓存目录，并验证安装器行为；补充管理员使用说明。
- [x] 5. 完整 pytest、JavaScript 语法及页面交互检查、差异复查；修正发现的问题。
- [x] 6. 以已签名 ARM64 1.0.1 包为基础组装 1.0.2，更新清单和 wheel RECORD，签名并核对摘要与原生文件一致性。在本地 Linux 验证安装器解包，交付 Card2/update-1.0.2。

不自动提交混有前次交付修改的工作区。

## 完成记录

- 完整回归：318 passed、3 skipped；JavaScript 语法及 git diff --check 通过。
- 浏览器交互检查：模拟昇腾硬件识别、组件与推理设备联动、词表过滤通过；未使用真实 NPU。
- 独立代码复查：未发现阻断项。
- 1.0.2 使用既有公钥验签成功；9802 个包内文件摘要通过，120 个 ELF 文件与 1.0.1 完全一致。
- 本机 WSL Ubuntu 24.04 x86_64 验证 Linux 解包、管理 CLI 帮助、升级来源和更新脚本语法；未执行 ARM64 程序或 systemd 升级。
- 已交付 `S:/Workfile/VScode/Card2/update-1.0.2`，包含签名包、说明、更新脚本和验证记录；复制后摘要一致。
- 包 SHA256：`235bfdfdb5b23b8a792e6cce9f008ff7ab6422c0a8844b373cc44461569b1044`。
- 真实 CANN 编译、模型推理与设备占用仍须目标服务器验收；本次没有连接远程服务器。
