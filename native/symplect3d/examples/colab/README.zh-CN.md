# 在 Google Colab 上运行 GPU 验证

[English](README.md) | [日本語](README.ja.md) | **简体中文**

本指南面向第一次使用 Google Colab 的读者，按顺序说明从打开笔记本到保存结果、释放 GPU 的全部操作。

**[▶ 在 Google Colab 中打开笔记本](https://colab.research.google.com/github/tuzuminami/symplect3d/blob/main/examples/colab/symplect3d_gpu_verify.ipynb)**

## 运行前须知

- Google Colab 在 Google 的服务器上运行笔记本，您通过浏览器操作，无需在自己的电脑上安装任何软件。需要 Google 账号。
- 本笔记本通过无头 Vulkan（不需要显示器的 Vulkan）使用 NVIDIA GPU，不使用 CUDA。
- 由于无头 NVIDIA 580+ 的 `libEGL_nvidia.so.0` 在多线程并发创建 Vulkan 实例/设备时可能触发 `SIGSEGV`，Cell 3 中的 `cargo test` 使用 `--test-threads=1` 串行运行。
- 请先使用 T4 GPU。它是免费版中常见的选项，消耗的算力单元（付费套餐的额度）也比高端 GPU 少。免费 GPU 并非随时可用。
- 在 2 vCPU 的 T4 运行时上，完整运行（安装 Rust、以 `--features wgpu` 进行 release 构建、测试和 `parity`）可能需要大约 15–25 分钟。此为尚未实测的估计值，实际时间取决于分配到的运行时。

## 页面结构

笔记本是一个从上到下阅读的长页面，页面分成若干称为**单元格**的区块。本笔记本设有 **Cell 1** 至 **Cell 5** 的标题，每个标题下方是一个代码框，框的左侧有 ▶（运行）按钮。运行结果显示在代码框下方。

您无需阅读或修改代码。部分单元格在代码旁边或下方提供输入框和复选框。

## 第 1 步：检查 GPU 运行时

笔记本通常会自动选择 T4 GPU。如需确认，请打开菜单 **代码执行程序 → 更改运行时类型**（`Runtime → Change runtime type`），核对以下设置：

| 项目 | 值 |
| --- | --- |
| 运行时类型 | `Python 3` |
| 硬件加速器 | `T4 GPU` |
| 高 RAM（如有显示） | 关闭 |
| 运行时版本（如有显示） | 最新（推荐） |

如有修改，请点击 **保存**。

## 第 2 步：确认 Cell 3 的设置

向下滚动到标题 **Cell 3**。其下方代码框的标题为 **Build & Verification Parameters**。

`GIT_REF` 用于指定要构建的 symplect3d 版本：

- `main`（默认）：最新代码。
- 发布标签（例如 `v0.5.0`，须在该标签发布之后）或提交 SHA：需要验证某个固定版本时使用。

其他值请保持默认：

| 字段 | 默认值 |
| --- | --- |
| `PARITY_WIDTH` | `1920` |
| `PARITY_HEIGHT` | `1080` |
| `PARITY_SAMPLES` | `4` |
| `PARITY_RUNS` | `3` |
| `RUN_GPU_RENDER_TESTS` | 已勾选（`True`） |
| `RUN_FULL_TEST_SUITE` | 未勾选（`False`） |

## 第 3 步：在 Cell 4 中启用保存

向下滚动到标题 **Cell 4**（**Report Export Options**），并在**运行之前**完成以下设置：

- 勾选 `DOWNLOAD_FILES`，运行结束时浏览器会下载 `symplect3d_gpu_report.json` 和 `symplect3d_gpu_report.md`。
- 如果还想在 Google Drive 中保存一份（或以此代替下载），请勾选 `SAVE_TO_DRIVE`。Colab 会在运行接近结束、执行 Cell 4 时请求访问您的 Drive，请留意提示。副本保存在 `MyDrive/symplect3d_gpu_reports/`，文件名为 `symplect3d_<gpu>_<commit>_<time>.json` 和 `.md`。

断开连接后，运行时上的文件会被删除，请务必先保存报告。

## 第 4 步：运行全部单元格

1. 在顶部菜单中选择 **代码执行程序 → 全部运行**（`Runtime → Run all`）。
2. 如果出现“此笔记本并非由 Google 创作”的警告，请选择 **仍然运行**（`Run anyway`）。该笔记本从 GitHub 上的 symplect3d 仓库加载。
3. 请保持标签页打开。大部分时间花在 Cell 3 上。
4. 最后，如果浏览器询问是否允许下载多个文件，请选择 **允许**。

### 如何查看进度

请看每个单元格的左侧：

| 显示 | 含义 |
| --- | --- |
| 旋转的图标 | 正在运行。单元格下方的日志会出现 `Building`、`Compiling`、`Running` 等信息，但也可能数分钟没有变化。 |
| 绿色对勾 | 已完成。 |
| 红色标记或错误信息 | 已停止。请复制错误信息或截图。 |

### 如果没有开始下载

浏览器可能会拦截自动下载（例如拦截弹出窗口或多文件下载）。如果 Cell 4 已显示绿色对勾但没有收到文件，请在断开连接**之前**手动下载：

1. 点击 Colab 左侧边栏中的 **文件**（文件夹）图标。
2. 找到 `/content/symplect3d_gpu_report.json` 和 `/content/symplect3d_gpu_report.md`。面板通常会打开 `/content` 目录；如果列表中没有这些文件，请点击面板的刷新按钮。
3. 打开每个文件的三点菜单（⋮），选择 **下载**。

## 第 5 步：检查结果并分享

运行成功时，应出现以下全部内容：

| 单元格 | 应看到的内容 |
| --- | --- |
| 1 | 列出分配到的 NVIDIA GPU 的表格，以及 `Detected GPU(s):` |
| 2 | `PASS: Verified real NVIDIA hardware Vulkan device(s):` |
| 3 | `scripts/check_gpu_env.py: PASS`；`test result: ok.` 行中分别为 13 passed（`tests/gpu.rs`）、6 passed（`tests/gpu_render.rs`）和 4 passed（`gpu::tests`）；`parity` 输出中，两个场景的 `Hits` 行均以 `pass=true` 结尾；最后是 `Cell 3 complete.` |
| 4 | 报告正文，以及 `Saved JSON report to:` 和 `Saved Markdown report to:` |

上述测试数量对应当前的 `main`，其他版本可能不同。报告的 **Pending / Unverified Items** 会注明仅运行了 GPU 测试。在默认设置下这是正常现象，并非失败。

如果 Cell 1 失败，说明没有分配到 GPU，请检查第 1 步。如果 Colab 提议在没有 GPU 的情况下连接，请拒绝并稍后重试。如果只找到 `llvmpipe` 等软件渲染器，Cell 2 会有意报错停止，此时请检查第 1 步后重新运行。

**分享结果时**（交给 AI 代理，或发布到 [GitHub Issue](https://github.com/tuzuminami/symplect3d/issues)），请附上或粘贴 `symplect3d_gpu_report.json` 和 `symplect3d_gpu_report.md` 两个文件。

**如果某个单元格失败**，运行会在该处停止，并显示红色错误信息。请将该单元格的输出从第一行到最后一行**完整**复制后分享。如果失败的是 **Cell 4**，请先不要断开连接：取消勾选 `SAVE_TO_DRIVE`，勾选 `DOWNLOAD_FILES`，然后只点击 Cell 4 的 ▶。

## 第 6 步：断开运行时（重要）

`Saved JSON report to:` 和 `Saved Markdown report to:` 表示报告**仅保存在运行时上**，断开连接后运行时上的文件会被删除。请先确认下载文件夹或 Google Drive 中已有这些文件。如果没有，请[从文件面板下载](#如果没有开始下载)，或在 Cell 4 中勾选 `DOWNLOAD_FILES` 后只点击 Cell 4 的 ▶，无需全部重新运行。

拿到副本后，请立即执行 **代码执行程序 → 断开连接并删除运行时**（`Runtime → Disconnect and delete runtime`）。GPU 运行时即使空闲，也会持续消耗算力单元或免费配额。关闭浏览器标签页不一定能停止它。

运行失败时，也请在复制错误信息后执行同样的操作。

## 本指南能说明什么、不能说明什么

本指南说明笔记本的行为，并非运行记录。只有当有人在 Google Colab 上实际运行笔记本并保存报告后，NVIDIA 的 Vulkan 支持才算得到验证。

## 相关资料

- [GPU 验证指南](../../docs/gpu-verification.zh-CN.md)：各项检查的内容，以及 macOS 上的验证方法
- [symplect3d README](../../README.zh-CN.md)
