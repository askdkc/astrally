[English](guide.md) | [日本語](guide.ja.md) | 简体中文 | [返回入门页](../README.zh-CN.md)

# symplect3d 详细指南 (v0.5.0)

> **symplect3d** 是一套独立于 CUDA 的 Rust 库和命令行工具，用于构建程序化 3D 场景、同步渲染 Beauty 与 Clay，并合成自然环境音。

本指南是[入门 README](../README.zh-CN.md) 的延续，内容包括实测环境、全部命令、数学公式及其对应代码、架构与不变量，以及与 AI 智能体协作的流程。

## 目录

- [1. 概述与设计理念](#1-概述与设计理念)
- [2. 前置环境与已验证运行环境](#2-前置环境与已验证运行环境)
  <br>[macOS 实测 · 2026-12-31 JST](#macos-实测--2026-12-31-jst) · [Linux 与 Windows](#linux-与-windows) · [冒烟渲染 · 640×360](#冒烟渲染--640360)
- [3. 安装与快速开始](#3-安装与快速开始)
  <br>[构建并查看内置场景](#构建并查看内置场景) · [分七个阶段绘制一张画面](#分七个阶段绘制一张画面) · [渲染两个场景并导出 QA JSON](#渲染两个场景并导出-qa-json) · [用 OpenCV 检查两组图像](#用-opencv-检查两组图像) · [性能测试与可复现性检查](#性能测试与可复现性检查) · [预览单帧硬切](#预览单帧硬切) · [布料模拟](#布料模拟) · [保存碰撞过程并绘制任意一步](#保存碰撞过程并绘制任意一步) · [线绳模拟](#线绳模拟) · [皮肤着色](#皮肤着色) · [为成人虚拟形象添加次级运动](#为成人虚拟形象添加次级运动) · [皮肤上流淌的液体](#皮肤上流淌的液体) · [台风中的飞叶](#台风中的飞叶) · [模拟惊鹿并听取敲击声](#模拟惊鹿并听取敲击声) · [把水面画到地平线](#把水面画到地平线) · [看进清水](#看进清水) · [让海浪冲进岩石潮池](#让海浪冲进岩石潮池) · [在地面上铺一团云](#在地面上铺一团云) · [让粉尘云沿斜坡流下](#让粉尘云沿斜坡流下) · [让岩石滚下斜坡](#让岩石滚下斜坡) · [让运动的物体模糊](#让运动的物体模糊) · [让地平线蒙上雾气](#让地平线蒙上雾气) · [放置数万块岩石](#放置数万块岩石) · [平滑地绘制垂落的布](#平滑地绘制垂落的布) · [让泡沫沿墙滑落](#让泡沫沿墙滑落) · [追踪两帧之间的运动](#追踪两帧之间的运动) · [水气球模拟](#水气球模拟) · [让蛞蝓爬行](#让蛞蝓爬行) · [让液体滴落并拉丝](#让液体滴落并拉丝) · [捻一根绳](#捻一根绳) · [让秋叶飘落](#让秋叶飘落) · [透过镜头观看](#透过镜头观看) · [从保存的状态渲染](#从保存的状态渲染) · [在 GPU 上运行内核](#在-gpu-上运行内核) · [合成自然环境音并编码预览视频](#合成自然环境音并编码预览视频) · [CLI 命令参考](#cli-命令参考) · [Rust 库调用示例](#rust-库调用示例) · [区域、附加图像与状态保存](#区域附加图像与状态保存)
- [4. 数学公式与代码的对应关系](#4-数学公式与代码的对应关系)
  <br>[4.1 一张画面的七个阶段](#41-一张画面的七个阶段) · [4.2 距离场与球体追踪](#42-距离场与球体追踪) · [4.3 平滑并集](#43-平滑并集) · [4.4 软阴影](#44-软阴影) · [4.5 噪声与云](#45-噪声与云) · [4.6 波的叠加](#46-波的叠加) · [4.7 积分方法与名称](#47-积分方法与名称) · [4.8 布料与线绳](#48-布料与线绳) · [4.9 次表面散射](#49-次表面散射) · [4.10 惊鹿](#410-惊鹿) · [4.11 色调曲线](#411-色调曲线) · [4.12 抖动](#412-抖动) · [4.13 穿过水的光](#413-穿过水的光) · [4.14 海浪](#414-海浪) · [4.15 烟中的光](#415-烟中的光) · [4.16 保持体积的空气](#416-保持体积的空气) · [4.17 相互接触的岩石](#417-相互接触的岩石) · [4.18 运动模糊](#418-运动模糊) · [4.19 寻找最先碰到的三角形](#419-寻找最先碰到的三角形) · [4.20 肥皂膜的颜色](#420-肥皂膜的颜色) · [4.21 画面上的运动](#421-画面上的运动)
- [5. 架构与核心不变量（AI 智能体契约）](#5-架构与核心不变量ai-智能体契约)
  <br>[水流、运动与声音的耦合](#水流运动与声音的耦合) · [模块地图](#模块地图) · [核心不变量](#核心不变量)
- [6. AI 工作流与多智能体编排经验](#6-ai-工作流与多智能体编排经验)
  <br>[6.1 分层多智能体编排](#61-分层多智能体编排) · [6.2 结合 OpenCV 进行视觉评审](#62-结合-opencv-进行视觉评审) · [6.3 分阶段质检与迭代](#63-分阶段质检与迭代) · [6.4 纹理与外部素材](#64-纹理与外部素材)
- [7. 路线图](#7-路线图)
- [致谢](#致谢)
- [参与贡献](#参与贡献)
- [许可证](#许可证)

## 1. 概述与设计理念

设计灵感来自 **NVIDIA Warp**。可在 Rust 中组合物理场、有符号距离函数（SDF）和粒子计算内核。CPU 后端采用 Rayon 和按分量分开存储的数组（`Vec3SoA`），无需 GPU、CUDA、外部网格、照片纹理、实拍视频或音频采样。

每个采样点只做一次主光线求交，两个通道共享命中或未命中的结果，几何偏差为 **0 px**。Clay 的三个通道由同一个亮度值生成，确保 **R == G == B**。CLI 和 JSON 报告便于人工复核和 AI 智能体自动检查。

一帧画面的完整流程：

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/pipeline-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/pipeline-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/pipeline-dark.svg">
  <img src="images/plates/pipeline-light.svg" width="100%" alt="从场景（Scene）到场（Fields）再到一次求交（One hit），随后分为 Beauty 与 Clay，在质检（QA）处汇合，最后输出影像（Film）。每一站都标有源文件名。">
</picture></p>

## 2. 前置环境与已验证运行环境

构建库和 CLI 需要 Rust 与 Cargo **1.85 或更高版本**（Edition 2021）。可选工具包括用于诊断的 Python **3.10 或更高版本**、OpenCV 和 NumPy，以及用于视频的 FFmpeg（含 libx265）和 FFprobe。

### macOS 实测 · 2026-12-31 JST

本章的数值都来自一台 Mac。测试数量和工具版本对应 v0.5.0。音频耗时用 v0.4.0 的代码测得，冒烟渲染耗时在 v0.3.0 和 v0.2.0 上测得，两者都没有重新测量。音频计时期间的 load average 约为 4。

| 项目 | 本机实测结果 |
| --- | --- |
| OS / Kernel | macOS 27.2.1 · `Darwin 27.2.0 arm64` |
| CPU / GPU / RAM | Apple M3 Pro · 5 个性能核心 + 6 个能效核心 · 14 核 GPU · 18 GB RAM |
| Rust / Cargo | `1.101.0` · Clippy 和测试在 `1.85.1` 上同样通过 |
| Python / OpenCV / NumPy | `Python 3.10.11` / `OpenCV 5.1.0` / `NumPy 2.2.6` |
| `cargo test --locked` | **1078 passed, 0 failed**，11 ignored · 库 335 + 命令行 38 + 集成 631 + 示例 7 + 文档 67 · 编译器警告 0 |
| `cargo test --locked --features adult-motion` | **1086 passed, 0 failed**，11 ignored |
| `SYMPLECT3D_REQUIRE_GPU=1 cargo test --locked --features wgpu` | **1118 passed, 0 failed**，11 ignored · 包含在 Apple M3 Pro 上通过 Metal 运行的 `tests/gpu.rs` 中 13 项和 `tests/gpu_render.rs` 中 6 项测试 |
| `cargo fmt` / `cargo clippy` / `cargo doc` | **PASS** · `-D warnings` · Clippy 在 `--features wgpu`、`--features adult-motion`、`--all-features` 下同样通过，rustdoc 在 `--features wgpu` 和 `--all-features` 下同样通过 |
| `python3 -m unittest scripts/test_qa_diagnostics.py scripts/test_bench.py scripts/test_release_check.py scripts/test_pgo.py scripts/test_farm.py scripts/test_review_sheet.py scripts/test_provenance.py scripts/test_compare_artifacts.py scripts/test_check_gpu_env.py` | **242 passed, 0 failed** |
| `python3 scripts/check_provenance.py --check` | **PASS** · `--check-deps` 同样通过 |
| 风声 · `sunset_pole_clouds` · 3.00 秒 | `9.7 ms`（9 次的中位数） · 48 kHz / 24-bit / stereo PCM WAV · RMS `-17.00 dBFS` · Peak `-4.02 dBFS` |
| 风声 · `snow_shore_macro` · 3.00 秒 | `7.9 ms`（9 次的中位数） · RMS `-17.27 dBFS` · Peak `-3.00 dBFS` |

两个 WAV 文件都与 v0.3.0 的逐字节一致。

### Linux 与 Windows

本版本没有在 Linux 上重新测量。GitHub Actions 会在每个 Pull Request 上运行 [`.github/workflows`](../.github/workflows) 中的检查：在 Linux x86-64 上使用 Rust 1.85.0 和 stable 进行格式、测试、文档和 Clippy 检查，在 Windows 上运行测试，并在 Linux 上运行 Python 测试。macOS 上的测试在合并到 `main` 后以及每天运行一次。这些运行环境没有 GPU。Linux ARM64 和 Intel Mac 尚未测试。

在任一平台运行 `cargo test --lib portable`，即可检查正弦、指数和幂函数返回的比特是否与参考值相同。

### 冒烟渲染 · 640×360

设置为 `--pass both --frame 0 --frames 1 --fps 30 --samples 1`。耗时是在 v0.3.0 上测得的：`scripts/bench.py` 将该版本与 v0.2.0 交替运行，每种 Rayon 线程数各渲染 11 次。表中的中位数按“渲染耗时 / CPU 时间”列出，单位为 ms。渲染耗时包括光线追踪、着色和几何哈希计算。CPU 时间是整个进程中所有线程使用时间之和，包括 QA 和 PNG 写入。

| 场景与线程数 | v0.2.0 | v0.3.0 |
| --- | --- | --- |
| `sunset_pole_clouds` · 1 | 103.6 / 108.6 | 47.6 / 52.6 |
| `sunset_pole_clouds` · 2 | 53.7 / 111.8 | 25.3 / 55.6 |
| `sunset_pole_clouds` · 4 | 29.5 / 121.4 | 13.7 / 59.6 |
| `snow_shore_macro` · 1 | 231.2 / 237.0 | 111.2 / 117.2 |
| `snow_shore_macro` · 2 | 142.4 / 252.8 | 59.8 / 124.4 |
| `snow_shore_macro` · 4 | 66.5 / 265.6 | 34.2 / 139.7 |

在 2026-12-30 的发布检查中，v0.4.0 写出的基准图像和 QA 报告与 v0.3.0 逐字节一致。在这组测量中，v0.3.0 的 CPU 时间比 v0.2.0 少 47% 到 52%。两个版本的图像有意地有所不同：v0.3.0 用 GGX 绘制太阳高光，金属不再接收来自天空和地面的漫反射光，软阴影也不再跳过薄物体（[#91](https://github.com/tuzuminami/symplect3d/issues/91)、[#95](https://github.com/tuzuminami/symplect3d/issues/95)）。在 640×360、第 0 帧下，电线杆场景 2.2%、海岸场景 9.6% 的 Beauty 像素相差超过 255 级中的 2 级。海岸场景的 Clay PNG 与 v0.2.0 逐字节一致，电线杆场景的 Clay 有 0.003% 的像素相差 1 级，两个 `geometry_hash` 值没有变化。

| 指标（2 线程） | `sunset_pole_clouds` | `snow_shore_macro` |
| --- | --- | --- |
| `total_pixels` | `230,400` | `230,400` |
| `geometry_parity_mismatch_px` | `0 px` | `0 px` |
| `clay_max_chroma_diff` | `0` | `0` |
| `clay_non_neutral_px` | `0` | `0` |
| `clay_pct_neutral` | `100.0%` | `100.0%` |
| `clay_edge_overlap_ratio` | `0.9660` | `0.8249` |
| `sobel_gradient_correlation` | `0.913211` | `0.547504` |
| `beauty_mean_luma` | `202.024` | `173.103` |
| `clay_mean_luma` | `124.997` | `137.001` |
| `beauty_clipped_white_pct` | `0.0000%` | `0.8494%` |
| `geometry_hash` | `d3ae9c45d33a497d` | `a1bea83164558379` |
| `engine_matches_images` | `true` | `true` |
| Rust + OpenCV | **PASS** | **PASS** |

## 3. 安装与快速开始

如何在仅用引擎、可选的 `wgpu`、`adult-motion` feature 和外部 CC0 素材之间选择，以及如何在本机核对许可证，请见 README 的[仅用引擎，还是加上可选模型与外部 CC0 素材](../README.zh-CN.md#仅用引擎还是加上可选模型与外部-cc0-素材)。

下文部分小节的耗时和负载，来自 v0.1.2 使用的共享 Linux 虚拟机（Debian 13、Linux 6.12、x86-64、Intel Xeon、8 个 vCPU、15 GiB 内存、无硬件 GPU）。相应位置都注明了这一点，此后没有重新测量。第 2 章的数值以及标明 Apple M3 Pro 的数值来自 Mac。

### 构建并查看内置场景

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
export RAYON_NUM_THREADS=2
CARGO_BUILD_JOBS=2 cargo test
CARGO_BUILD_JOBS=2 cargo build --release
./target/release/symplect3d info
./target/release/symplect3d list-scenes
```

### 分七个阶段绘制一张画面

这条命令绘制立在水中的石环，从距离场一直到完成图，并输出 QA 报告。除 Rust 外无需其他工具。参数依次为宽度、高度、每像素采样数和输出目录。

```bash
cargo run --release --example render_stages -- 1280 720 4 out/render_stages
```

以上数值即默认值。输出为 `1_distance.png` 至 `7_beauty.png` 七个文件，各自的含义见 [4.1 节](#41-一张画面的七个阶段)。

### 渲染两个场景并导出 QA JSON

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene sunset_pole_clouds --pass both \
  --width 640 --height 360 --frame 0 --frames 1 --fps 30 --samples 1 \
  --out ./out/pole --qa-json ./out/pole/qa.json

RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene snow_shore_macro --pass both \
  --width 640 --height 360 --frame 0 --frames 1 --fps 30 --samples 1 \
  --out ./out/shore --qa-json ./out/shore/qa.json
```

### 用 OpenCV 检查两组图像

请在 Python 虚拟环境中运行。若已安装所需软件包，可跳过首行。

```bash
python3 -m pip install opencv-python-headless numpy
python3 -m unittest scripts/test_qa_diagnostics.py

python3 scripts/qa_diagnostics.py \
  --beauty ./out/pole/beauty_0000.png \
  --clay ./out/pole/clay_0000.png \
  --qa-json ./out/pole/qa.json \
  --diag-out ./out/pole/diag &&
python3 scripts/qa_diagnostics.py \
  --beauty ./out/shore/beauty_0000.png \
  --clay ./out/shore/clay_0000.png \
  --qa-json ./out/shore/qa.json \
  --diag-out ./out/shore/diag
```

输入需为分辨率相同的两张 RGB8 图像。指定 `--qa-json` 时，脚本会比对分辨率与两张图像解码后 RGB 数据的 CRC32，报告与图片不匹配时判定失败。省略报告时，`pass` 只检查 Clay 是否为中性灰，几何字段为 `null`。退出码 `0` 表示通过，`1` 表示 QA 失败，`2` 表示输入或读写错误。旧报告若缺少两个 CRC32 字段，请重新生成。

Canny 重合率表示距 Beauty 边缘 1 px 以内的 Clay 边缘比例。Sobel 值为梯度幅值的皮尔逊相关系数。两项均受着色影响，无定义时返回 `null`。平均亮度按 Rec.709 权重计算编码后的像素值，纯白溢出率统计三个通道均不低于 250 的像素。色调曲线不会使三个通道同时达到 255，而从 250 起高光细节已经丢失。

能看到透明表面之后内容的场景，还可以把那部分内容另存为 Clay 图像。把它传给 `--clay-behind`，报告中会增加 `clay_behind_max_chroma_diff`、`clay_behind_non_neutral_px` 和 `clay_behind_edge_overlap_ratio`，图像不是中性灰时判为不通过。

| `--diag-out` | 诊断图说明 |
| --- | --- |
| `diag_edge_overlay.png` | 绿色为 Clay，红色为 Beauty，黄色为边缘完全重合 |
| `diag_clay_chroma_heatmap.png` | 通道差放大 32 倍，中性灰显示为黑色 |
| `diag_split_beauty_clay.png` | 左侧 Beauty，右侧 Clay，按原尺寸对比 |

要检查闪烁，请渲染两帧及其运动。指定 `--next-beauty` 和 `--motion` 后，脚本沿运动把下一帧移回当前帧，在 `temporal` 中报告每个表面的平均差异，并把差异分布保存为 `diag_temporal_diff.png`。只有本身及周围 8 个像素都可见且属于同一表面的像素才参与比较。`--overlay-out` 把 Clay 的边缘叠加到 Beauty 上，并利用 `--surface-ids` 或运动的 ID 区分物体外形。`--grid LABEL=PATH` 每张图指定一次，生成带标签的对比图，没有成对图像时也能使用。这些检查不改变 `pass`。

```bash
cargo run --release -- render --scene pole --frame 30 --frames 2 --samples 16 \
  --motion ./out/flow/motion.flo --out ./out/flow

python3 scripts/qa_diagnostics.py \
  --beauty ./out/flow/beauty_0030.png \
  --clay ./out/flow/clay_0030.png \
  --next-beauty ./out/flow/beauty_0031.png \
  --motion ./out/flow/motion_0030.flo \
  --diag-out ./out/flow/diag \
  --overlay-out ./out/flow/overlay.png

python3 scripts/qa_diagnostics.py \
  --grid "Frame 30=./out/flow/beauty_0030.png" \
  --grid "Frame 31=./out/flow/beauty_0031.png" \
  --grid-out ./out/flow/grid.png
```

### 性能测试与可复现性检查

```bash
python3 scripts/bench.py --threads 1 2 4 --runs 5
python3 scripts/bench.py --baseline ../older/target/release/symplect3d --json ./out/bench.json
```

脚本渲染两个场景，并在所有运行次数和线程数之间比较两张 PNG 与 QA JSON 的 SHA-256。指定 `--baseline` 时会交替运行两个构建，并检查两者的输出是否一致。脚本会输出渲染耗时的中位数和最小值，以及在共享主机上波动较小的 CPU 时间。`--json` 需要指定文件名。退出码 `0` 表示输出全部一致，`1` 表示输出不一致、渲染失败或报告写入失败，`2` 表示参数无效。

程序本身也能测量这台计算机。`symplect3d benchmark` 对两个场景的小画面计时，并估算计划中画面的耗时（`--estimate W,H,SPP`）；`symplect3d autotune` 在不修改任何设置的情况下推荐线程数。两者都可用 `--json <path>` 写出结果。[`scripts/pgo.py`](../scripts/pgo.py) 使用性能分析引导优化（PGO）构建，并检查输出的字节保持不变。

在 v0.1.2 的 Linux 虚拟机上，使用 `RUSTFLAGS="-C target-cpu=native"` 的构建与默认构建输出的文件完全一致。在 640×360 分辨率下使用 2 个线程，交替运行两种构建各 5 次，海岸场景的 CPU 时间中位数减少了 10.5%，电线杆场景减少了 8.2%。分发二进制文件时建议使用可移植的默认构建。

### 预览单帧硬切

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene pole --pass timeline --width 160 --height 90 \
  --frame 239 --frames 2 --fps 30 --samples 7 \
  --out ./out/cut --qa-json ./out/cut/qa.json
```

`--pass timeline` 每帧输出一张 PNG。在 30 fps 下，`timeline_0239.png` 是 Beauty，`timeline_0240.png` 是 Clay。30 秒预设根据 `--fps` 调整帧号，在 `[8, 13)` 秒和 `[21, 25)` 秒使用 Clay。30 fps 时，第 240–389 帧和第 630–749 帧为 Clay，0–899 帧中的其余帧为 Beauty。超出预设范围的请求会被拒绝。

多帧渲染时，示例中的 `--qa-json ./out/cut/qa.json` 会生成 `qa_0239.json` 和 `qa_0240.json`。每份报告都描述内部计算的两个通道。若要为 OpenCV 保存两张 PNG，请使用 `--pass both`。

### 布料模拟

```bash
RAYON_NUM_THREADS=2 cargo run --release --example cloth_drape -- 64 60 ./out/cloth
```

示例让丝绸、亚麻、羊毛和湿棉布的方巾在阵风中落到球上，共模拟 60 帧，输出每帧耗时的中位数和最小值以及状态哈希，并为每种布料写出一个 OBJ 网格。改变线程数时哈希必须保持不变。参数依次为每边顶点数、帧数和可选的输出目录。内置场景目前还不会渲染布料。

在 v0.1.2 的 Linux 虚拟机上，64×64 顶点的布料每帧耗时中位数为 3.3～3.5 ms（16 个子步，包含风场噪声计算）。达到 65,536 个顶点的布料会使用 Rayon 工作线程。在 8 个 vCPU、平均负载约为 20 时，256×256 顶点的耗时中位数在单线程下为 54～79 ms，在 4 线程下为 33～148 ms，最快的一帧分别为 46 ms 和 26 ms。每个子步有三个短暂的并行阶段，都要等待最慢的线程，因此在繁忙的机器上请用单线程计算大块布料。

### 保存碰撞过程并绘制任意一步

```bash
cargo run --release --example impact_take
cargo run --release --example impact_take -- bake out/impact
cargo run --release --example impact_take -- render out/impact 60 48 56
```

两个方块在空中相撞。碰撞只计算一次，每个 1/240 秒的步长都把姿态和接触写入一个文件。之后任意一步都可以只凭自己的文件按任意顺序绘制。不带参数时，会把首次接触前后的帧按倒序画到 `out/impact_take`。这些文件只用于绘制；若要继续模拟，请从头重新计算。保存后重放的思路借鉴自 [Physika](https://github.com/voyager-so/physika)，未包含任何 Physika 代码。

### 线绳模拟

```bash
RAYON_NUM_THREADS=2 cargo run --release --example thread_curtain -- 200 45 ./out/threads 960 540 4
```

示例把羊毛、丝绸、棉、尼龙线和头发挂在横杆上，让风把它们吹向一个球。在同样的风中，头发比毛线飘得远得多。程序输出每种纤维每帧耗时的中位数和最小值以及状态哈希，改变线程数时哈希必须保持不变。指定输出目录后，还会把最后一帧渲染为 Beauty 和 Clay，写出 QA JSON，如果有任何一种纤维不可见则报错退出。比一个像素更细的纤维按一个像素的宽度绘制。参数依次为线的总数、帧数、可选的输出目录、宽度、高度和每像素采样数。内置场景目前还没有使用线绳。

在 v0.1.2 的 Linux 虚拟机上，2,000 根各有 49 个顶点的线推进一帧，耗时中位数在单线程下为 43～49 ms，2 线程为 26～43 ms，4 线程为 12～34 ms（16 个子步，包含风场噪声计算，每种纤维和线程数各运行 3 次）。最快的一帧分别为 42、21 和 11 ms。1、2、4 线程的状态哈希、PNG 和 QA JSON 完全一致。

### 皮肤着色

```bash
RAYON_NUM_THREADS=2 cargo run --release --example skin_fingers -- 960 540 4 ./out/skin
```

示例从侧面照亮四根手指，并渲染 Beauty 和 Clay。浅色、泛红、中等和深色皮肤的颜色完全由黑色素和血液含量决定。红光会越过明暗交界线，并透过指间的薄蹼。参数依次为宽度、高度、每像素采样数和可选的输出目录，目录中会保存两张 PNG 和 QA JSON。程序会输出 QA 报告。两张空白图像也能达到 0 px 一致，因此画面中没有皮肤时程序会以失败退出。内置场景目前还没有使用皮肤。

在 v0.1.2 的 Linux 虚拟机上，每种皮肤的查找表计算约需 5 ms。以 640×360、每像素 1 个采样渲染一帧，在主机繁忙时运行 5 次，中位数为单线程 442 ms、2 线程 206 ms、4 线程 126 ms，最快分别为 225 ms、114 ms 和 71 ms。各线程数生成的 PNG 逐字节一致。

### 为成人虚拟形象添加次级运动

```bash
cargo test --locked --features adult-motion --lib soft_tissue
```

cargo 特性 `adult-motion` 默认关闭，它提供 `soft_tissue::SwayModel`，即 [NatuPy](https://github.com/mino-minomushi/NatuPy) 中 `400_bra` 这一个算例的 Rust 移植。它**仅用于成人虚拟形象**，调用方必须确认对象为成年人。它不保证医学准确性，也不评价服装性能。上面的命令运行该模型的测试。在自己的 crate 中使用时，请运行 `cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0 --features adult-motion`。

### 皮肤上流淌的液体

```bash
RAYON_NUM_THREADS=2 cargo run --release --example shower_film -- 30 960 540 4 ./out/film
```

示例用两股细流把等量的水、黏液和洗发水浇到三条凹凸不平、向后倾斜 20 度的皮肤上。1 秒后，水已铺成薄膜并大部分流走，黏液和洗发水仍以厚厚的一团缓慢下滑。程序会输出每种液体每帧耗时的中位数和最短值、剩余体积，以及原始状态的哈希，哈希不得随线程数变化。最后一帧会渲染为 Beauty 和 Clay 并输出 QA 报告，如果画面中缺少任何一条皮肤则以失败退出。参数依次为帧数、宽度、高度、每像素采样数和可选的输出目录，目录中会保存两张 PNG 和 QA JSON。内置场景目前还没有使用液膜。

在 v0.1.2 的 Linux 虚拟机上（8 个 vCPU，平均负载约为 15），72×144 个网格推进一帧的中位数，水在单线程下为 38 ms、2 线程为 28 ms、4 线程为 24 ms，两种稠液体依次为 159–169 ms、100–116 ms 和 91–93 ms（各 24 帧）。最快的一帧在单线程下为水 30 ms、稠液体 87 ms，4 线程下为 16 ms 和 48 ms。网格为 0.5 mm 时，水每帧约需 230 个子步，稠液体约需 700 个。1、2、4 线程的状态哈希、PNG 和 QA JSON 完全一致。

### 台风中的飞叶

```bash
RAYON_NUM_THREADS=2 cargo run --release --example typhoon_leaves -- 600 30 ./out/leaves 960 540 4
```

示例让枫叶、樟树叶和竹叶在 18 m/s 并伴有强阵风的风中飞过一根柱子。程序会输出每种叶子每帧耗时的中位数和最短值，以及原始状态的哈希，哈希不得随线程数变化。指定输出目录后，还会把最后一帧渲染为 Beauty 和 Clay，保存 QA JSON，如果画面中没有叶子则以失败退出。参数依次为叶子总数、帧数、可选的输出目录、宽度、高度和每像素采样数。内置场景目前还没有使用叶子。

在 v0.1.2 的 Linux 虚拟机上，10,000 片叶子推进一帧，无论线程数多少都消耗约 27 ms 的 CPU 时间（64 个子步，包含风场噪声计算）。默认的 16 个子步约为 9 ms。最快的一帧在单线程下为 12.7 ms，2 线程为 12.3 ms，4 线程为 3.5 ms。其他任务使 8 个 vCPU 的平均负载保持在 11 左右，因此每种线程数各 9 次运行的中位数波动很大，单线程为 21～35 ms，2 线程为 24～36 ms，4 线程为 7～25 ms。各线程数的状态哈希、PNG 和 QA JSON 完全一致。

### 模拟惊鹿并听取敲击声

```bash
RAYON_NUM_THREADS=2 cargo run --release --example shishi_odoshi -- 20 640 360 1 ./out/garden
```

水以每秒 0.1 L 的流量注入竹筒。竹筒绕支点倾斜，将水倒入石盆，随后回摆并敲击石头。参数依次为整秒数、宽度、高度、每像素采样数和可选的输出目录。首次碰撞需要至少 7 秒，要听到回摆的敲击声请指定至少 8 秒。示例渲染出水流量最大的时刻，写入 `beauty.png`、`clay.png`、`qa.json` 和 `knock.wav`。如果没有发生碰撞、画面中缺少某种材质或 QA 未通过，程序会报错。

运行上述命令得到的状态哈希为 `e96d8358d1f493f5`，单声道采样哈希为 `b30837ca51bfc773`。使用 1、2、4 个线程时，四个文件均逐字节一致。在这台主机上，每种线程数各运行三次，耗时中位数为模拟 20 秒运动 22.4–22.5 ms，合成音频并计算哈希 14.2–14.6 ms，渲染按线程数依次为 1544.3、791.9、392.1 ms。

### 把水面画到地平线

```bash
cargo run --release --example open_sea -- 1 1280 720 8 ./out/sea
cargo run --release --example open_water -- 1 1280 720 8 ./out/water
```

`open_sea` 用 `HeightMap` 把 `Sea` 一直画到地平线，`Sea` 是用 FFT 生成的多种波长的波浪。`open_water` 用同样的方法绘制由三道波组成的、较轻量的 `WaveField`。参数依次为帧数、宽、高、每像素采样数和可选的输出目录。两者都会打印耗时和几何哈希，哈希不随线程数改变。

### 看进清水

```bash
cargo run --release --example clear_water -- 1280 720 16 ./out/clear
```

岩石和两根木桩位于起伏的清水之下，水向沙岸渐渐变浅，水底映着光的花纹。为了便于观察波形，Clay 把水面画成不透明的灰色；输出目录中还会保存 `clay_behind.png`，即水面以下内容的 Clay 视图。参数依次为宽、高、采样数和可选的输出目录。

### 让海浪冲进岩石潮池

```bash
cargo run --release --example rock_pool -- --width 960 --height 540 --start 0 --frames 8 --fps 3 --diagnostics --out ./out/rock_pool
```

海浪撞上岩石潮池的边缘，激起飞沫，从缺口涌入，退去时留下泡沫、气泡和湿润的岩石。这一切由同一个 `shore::Whitewater` 驱动。泡沫的起伏和飞沫的水滴是 Beauty 与 Clay 共用的几何；泡沫的白色、水下气泡和湿润程度只影响 Beauty 的着色。该命令为间隔 1/3 秒的 8 个时刻写出 `beauty_NNNN.png`、`clay_NNNN.png` 和 `qa_NNNN.json`。加上 `--diagnostics` 还会写出 `particles_NNNN.png`（气泡为蓝色，泡沫为黄色，飞沫为红色）和 `wetness_NNNN.png`（橙色为干，蓝色为湿），它们不属于这对图像，也不参与 QA。已有文件会被替换，但如果输出位置是符号链接或无法写入的文件，程序会报错。在 Unix 上，硬链接以及所有者或用户组不同的文件也会报错。不带选项时渲染一帧 640×360 的图像。帧率必须能整除 60。海浪由公式给出，不是流体求解。

### 在地面上铺一团云

```bash
cargo run --release --example ground_cloud -- 1280 720 8 ./out/cloud
```

一团云铺在圆环、柱子和球的周围。物体在云上投下阴影，云在自身和地面上投下阴影。参数依次为宽、高、采样数、可选的输出目录、光线步进的步长（米）以及第一步的结束方式（`spread`、`same` 或 `plain`）。

### 让粉尘云沿斜坡流下

```bash
cargo run --release --example powder_slope -- ./out/powder
```

在 30 度斜坡上释放一团沉重的颗粒云，由保持空气体积的求解器 `FluidGrid` 输运。`powder_slope.png` 给出四个时刻，每个时刻包括沿坡面的剖面和从上方看到的厚度。参数依次为输出目录、三个方向的单元数和步数。程序打印每步耗时、总量和状态哈希。

### 让岩石滚下斜坡

```bash
cargo run --release --example rolling_rocks -- 120 120 1 1280 720 ./out/rocks
```

大小不一的岩石滚下斜坡、相互碰撞并停下来，由 `RigidWorld` 求解。参数依次为起始帧、结束帧、间隔、宽、高和输出目录。程序为 30 fps 序列中选定的帧写出 Beauty 和 Clay PNG，并打印不随线程数改变的哈希。

### 让运动的物体模糊

```bash
cargo run --release --example motion_blur -- ./out/blur
```

用 180 度快门拍摄风中的圆片和旋转的轮子。像素的每个采样取各自的瞬间，程序打印各种方法与 64 个等间隔瞬间之间的差距。`motion_blur.png` 比较无模糊、每条光线随机时刻、以及每个采样一个瞬间（4 个和 16 个采样）。

### 让地平线蒙上雾气

```bash
cargo run --release --example horizon_haze -- 1280 720 ./out/haze
```

一个灰色平面延伸到地平线，分别用默认雾气和让地面与天空颜色相接的 `AerialPerspective::horizon` 绘制。程序打印地平线附近各行的颜色，若后者仍留有一级及以上的色阶差就会失败。

### 放置数万块岩石

```bash
cargo run --release --example boulder_field -- 1280 720 16 ./out/boulders
```

少数几种岩石网格在山坡上放置 44,000 次，由两层 `Bvh` 查找每条光线碰到的三角形。程序写出 Beauty、Clay 和 QA 报告，并打印构建与渲染时间。

### 平滑地绘制垂落的布

```bash
cargo run --release --example smooth_cloth -- 4 1280 720 ./out/smooth
```

一块方形丝绸落到球上。参数依次是细分倍数、宽、高和输出目录。倍数为 0 时直接绘制模拟的三角形，阴影轮廓呈锯齿状；其他倍数则绘制 `Cloth::refined_mesh` 的细网格。

### 让泡沫沿墙滑落

```bash
cargo run --release --example lather -- 1 1280 720 16 ./out/lather
cargo run --release --example lather -- bubble 1280 720 16 ./out/bubble
```

由 `Lather` 求解的一堆气泡沿潮湿的瓷砖墙滑落。参数依次是帧数、宽、高、每像素采样数和输出目录。指定 `bubble` 时只画一个肥皂泡，指定 `bench` 时打印在 1、2、4、10 个线程上的状态哈希。

### 追踪两帧之间的运动

```bash
cargo run --release --example moving_shapes -- ./out/moving
```

刚体和相机都在运动。程序写出两帧画面及其间的运动，并另存一张图案错开 3 个像素的下一帧，作为供诊断发现的缺陷。它还打印预测位置的误差。

CLI 也可以写出运动数据。下面的命令渲染电线杆场景的第 1 帧和第 2 帧，同时输出向前和向后的运动以及有效性掩码。加上 `--motion-background` 后，天空、云和水面也会带有运动。各选项的含义见 [CLI 命令参考](#cli-命令参考)。

```bash
./target/release/symplect3d render --scene sunset_pole_clouds --pass beauty \
  --width 640 --height 360 --frame 1 --frames 2 --fps 30 --samples 1 \
  --out ./out/motion --motion ./out/motion/m.flo \
  --motion-background --motion-backward --motion-masks
```

### 水气球模拟

```bash
cargo run --release --example water_balloon -- --scene burst 960 540 4 out/balloon
cargo run --release --example water_balloon -- --bench
```

`balloon::Balloon` 是包裹着体积不变的水的封闭橡胶膜。`--scene` 可选 `squash`（默认）、`rebound` 或 `burst`，`--frames N` 写出间隔 1/240 秒的编号图像。只有指定了输出目录才会写图像。`--bench` 打印在 642 和 2,562 个顶点下，仅求解器推进 1/30 秒所需的毫秒数。

### 让蛞蝓爬行

```bash
cargo run --release --example garden_slug -- 1 960 540 4 out/slug
```

`slug::Slug` 靠足部肌肉的收缩波在黏液上爬行，并留下由 `film::Film` 构成的光亮痕迹。参数为 `[FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]`。它打印速度和状态哈希，哈希与 `RAYON_NUM_THREADS` 无关。

### 让液体滴落并拉丝

```bash
cargo run --release --example liquid_threads -- 960 540 4 out/threads
```

水从玻璃棒的平端滴落，两根逐渐分开的棒之间，黏而有弹性的液体拉出细丝（`drip::Drip`）。第五个参数为 `8` 时，渲染一小段慢动作序列而不是单个瞬间。落下的液滴在碰到石头处被移除，不模拟飞溅。

### 捻一根绳

```bash
cargo run --release --example twisted_rope -- out/rope
cargo run --release --example twisted_rope -- bench
```

把由 19 根纤维捻成的绳搭在圆棒上并做近景渲染。`rope` 与 `Strands::step_with_contacts` 以带摩擦的接触保持各股不相互穿透。`bench` 则打印一束悬垂线绳推进一步的耗时中位数，分别给出无接触和有接触的结果。

### 让秋叶飘落

```bash
cargo run --release --example autumn_leaves -- 420 60 out/leaves
```

叶子相互接触着堆积起来，另有叶子在低垂的太阳前飘落，轮廓、叶脉和透光由 `foliage` 提供。参数为 `[LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]`。它打印每帧耗时和原始状态的哈希。

### 透过镜头观看

```bash
cargo run --release --example lens_and_light
```

夜晚的玻璃弹珠和灯，分别在没有和有薄透镜的情况下各追踪一次。色调曲线、泛光（`post`）和超过 8 位的文件（`hdr`）都来自这两次渲染的线性辐射亮度。默认 1280×720、64 次采样，写入 `out/lens_and_light`。

### 从保存的状态渲染

```bash
cargo run --release --example saved_states -- simulate 60
cargo run --release --example saved_states -- render --frame 45 --out out/from_state
```

只模拟一次下落的丝绸，并把每一帧的状态保存到文件中，目录为 `out/states` 或 `SAVED_STATES` 指定的文件夹。之后每一帧都从自己的文件绘制，顺序任意，机器任意。[在多台机器上渲染一个序列](distributed-rendering.md)（英文）用 `scripts/farm.py` 做这件事。

### 在 GPU 上运行内核

```bash
cargo run --release --features wgpu -- info
RAYON_NUM_THREADS=2 cargo run --release --features wgpu --example gpu_particles -- 100000 30
```

启用 cargo 特性 `wgpu` 后，可通过 Vulkan、Metal、DirectX 12 或 OpenGL ES 进行 GPU 计算。该特性默认关闭，因此普通构建依然小巧，也不需要图形驱动。示例先在 CPU 上推进阵风中的雪花，再在 GPU 上把同样的计算做两遍：第一遍使用原生 `f32`，第二遍只用整数运算。它会输出每次运行的每步耗时和原始状态哈希，只要有一位不同就会失败。参数依次为粒子数和步数。下一节介绍如何用 GPU 绘制画面。

如果没有 GPU，可以安装软件驱动（Debian 或 Ubuntu 上为 `mesa-vulkan-drivers`），并将第三个参数设为 `any`。运行以下命令可复现单线程 Vulkan 测试。

```bash
WGPU_BACKEND=vulkan LP_NUM_THREADS=1 RAYON_NUM_THREADS=1 \
  cargo run --release --features wgpu --example gpu_particles -- 20000 20 any
```

将 20,000 个粒子推进 20 步后，CPU 和 Mesa 25.0.7 的两种软件驱动在 1、2、4 个线程下，无论采用哪种运算方式，都得到相同的状态哈希 `bc81b0a03c94d436`。示例逐位比较位置和速度，包括零的符号位。单线程下，Rust 每步实际耗时的中位数为 3.43 ms（10 次）。两种驱动的耗时如下（各 5 次，含数据传输）：

| 驱动 | 原生 `f32` | 仅整数运算 |
| --- | --- | --- |
| lavapipe (Vulkan) | 3.79 ms | 13.43 ms |
| llvmpipe (OpenGL) | 3.51 ms | 13.53 ms |

两种驱动均在 CPU 上运行，本身都不会融合或重排运算。Apple M3 Pro 的 GPU 通过 Metal 运行时，这两种情况都会发生：直接用 WGSL 运算符编写的 `a * b + c` 在 50,000 组输入中有 8,703 组与 CPU 不同，且每次都等于融合乘加的结果。改用 `gpu::NATIVE` 的运算后，所有结果都与 CPU 一致。该示例在两种运算方式下也都与 CPU 逐位一致，每步耗时如下（含数据传输，10 次的中位数 / 最小值，期间有其他任务在运行）：

| 粒子数 × 步数 | CPU | 原生 `f32` | 仅整数运算 |
| --- | --- | --- | --- |
| 20,000 × 20 | 2.37 / 1.41 ms（1 个线程） | 0.27 / 0.26 ms | 0.42 / 0.41 ms |
| 100,000 × 30 | 4.90 / 3.55 ms（2 个线程） | 0.47 / 0.45 ms | 1.25 / 1.25 ms |
| 1,000,000 × 30 | 21.42 / 17.07 ms（11 个线程） | 3.76 / 3.71 ms | 11.40 / 11.37 ms |

其他厂商的 GPU 尚未验证。

`ParticleField::step` 每步只计算一次随时间变化的阵风分量，供所有粒子共享。将 20,000 个粒子推进 40 步时，与逐粒子计算相比，1、2、4 个线程下的 CPU 时间中位数降低了 7.5%～8.9%（每种线程数交替运行两个版本，各 7 次）。实际耗时随主机负载波动。

### 用 GPU 预览内置场景

```bash
cargo build --release --features wgpu
./target/release/symplect3d render --gpu --scene shore --width 1920 --height 1080 --samples 4 --out ./out/preview
./target/release/symplect3d parity --json ./out/parity.json
```

`render --gpu` 用硬件 GPU 绘制两个内置场景，不需要窗口。CPU 的画面仍是基准：GPU 的画面与它接近，但字节不同，也可能因 GPU 和驱动而异。请用它试验光照、相机和时间，最终画面则不加 `--gpu` 渲染。找不到硬件 GPU 时命令会失败，不会改用 CPU。加上 `--gpu-allow-software` 后，也接受 lavapipe 等在 CPU 上运行的驱动；它们用于测试，并不会更快。GPU 每像素最多接受 4096 个样本，超过时会在渲染或写入任何内容之前报错。macOS 与 Google Colab 上的准备步骤见 [GPU 验证指南](gpu-verification.zh-CN.md)。

`parity` 用两者渲染同一帧，输出耗时，并比较画面、表面 ID 和深度。它会比较每一次运行的画面，包括计时的各次。只要有一次的 PSNR 低于 50 dB、SSIM 低于 0.99、相差 2 个色阶以上的像素超过 0.1%，或者显示另一个表面的像素与深度相差超过 1% 的像素合计超过 0.1%，就以退出码 `1` 失败。显示的数值来自第一次失败的运行；如果没有失败，则来自第一次运行。通道的最大差值只显示，不设上限，因为擦过边缘的光线可能在一边命中、在另一边未命中，使个别像素变化很大。

在 Apple M3 Pro 上通过 Metal 渲染第 0 帧的耗时如下（CPU 11 线程 / GPU，中位数，毫秒；10 次，4K 为 5 次；Beauty 与 Clay 合计，不含写文件）：

| 尺寸、采样数 | `sunset_pole_clouds` | `snow_shore_macro` |
| --- | --- | --- |
| 640×360, 1 | 8.1 / 9.7 | 21.4 / 11.4 |
| 1920×1080, 1 | 62.3 / 39.4 | 168.4 / 61.0 |
| 1920×1080, 4 | 214.2 / 98.6 | 656.8 / 165.3 |
| 3840×2160, 4 | 841.0 / 385.3 | 2651.8 / 638.3 |

在 640×360、1 次采样下，GPU 渲染日落场景反而更慢。测量时还有其他程序在运行。进程的第一帧还要编译着色器。在这八组比较中，PSNR 不低于 70.6 dB，SSIM 不低于 0.99998，相差 2 个色阶以上的像素不超过 0.0005%，显示另一个表面的像素不超过 2 个。通道的最大差值为 165。Vulkan、DirectX 12、OpenGL ES 以及其他厂商的 GPU 上的渲染尚未验证。

### 合成自然环境音并编码预览视频

音频命令复现上表的风声。可选的视频示例渲染 90 帧，生成 3 秒的 HEVC 预览。若要输出 4K，请在渲染时使用 `--width 3840 --height 2160`。`-vf` 一行会转换为 BT.709 并写入标记，省略后高清和 4K 播放器会出现偏色。

```bash
./target/release/symplect3d audio --scene sunset_pole_clouds \
  --duration 3.0 --out ./out/pole_wind.wav
```

`--profile balanced` 为小型扬声器降低 200 Hz 以下的能量，渲染同一场景的声音。默认的 `legacy` 与 v0.3.0 的声音相同。

```bash
./target/release/symplect3d audio --scene sunset_pole_clouds \
  --profile balanced --duration 3.0 --out ./out/pole_wind_balanced.wav
```

另有两个配置是独立的场所，近距离聆听，不需要指定场景：落在树叶上的湿雪，以及岩石海岸边的轻柔波浪。

```bash
./target/release/symplect3d audio --profile asmr-snow --duration 30 --out ./out/snow.wav
./target/release/symplect3d audio --profile asmr-surf --duration 30 --out ./out/surf.wav
```

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene pole --pass beauty --width 320 --height 180 \
  --frame 0 --frames 90 --fps 30 --samples 1 --out ./out/clip

ffmpeg -n -threads 2 -filter_threads 2 -framerate 30 -i ./out/clip/beauty_%04d.png -i ./out/pole_wind.wav \
  -vf "scale=out_color_matrix=bt709:out_range=tv,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709" \
  -c:v libx265 -x265-params pools=2:frame-threads=1 \
  -crf 18 -pix_fmt yuv420p10le -tag:v hvc1 \
  -c:a aac -b:a 192k -movflags +faststart ./out/preview.mp4
```

### CLI 命令参考

| 命令 | 选项 | 输出 |
| --- | --- | --- |
| `info` | `--json` | 版本、后端、线程数和 CUDA 需求；启用特性 `wgpu` 时还会列出 GPU 适配器。JSON 还包含构建、CPU 和内存信息 |
| `list-scenes` | — | 场景名称和描述 |
| `render` | `--scene`, `--pass`, `--width`, `--height`, `--region`, `--frame`, `--frames`, `--fps`, `--samples`, `--shutter`, `--out`, `--qa-json`, `--motion`, `--motion-background`, `--motion-backward`, `--motion-masks`, `--threads`, `--progress`, `--proof`, `--gpu`, `--gpu-allow-software` | PNG 序列、可选的 QA 报告、运动数据与证明文件 |
| `verify` | `<proof.json>`, `--threads`, `--max-work` | 每个文件一行，显示是否与证明逐比特一致 |
| `audio` | `--scene`, `--duration`, `--profile`, `--out` | 48 kHz / 24-bit / stereo WAV |
| `benchmark` | `--width`, `--height`, `--runs`, `--threads`, `--estimate`, `--json` | 本机的渲染耗时，以及计划画面的估算 |
| `autotune` | `--width`, `--height`, `--runs`, `--json` | 推荐线程数；不修改任何设置 |
| `parity` | `--scene`, `--width`, `--height`, `--frame`, `--samples`, `--runs`, `--threads`, `--json`, `--gpu-allow-software` | 同一帧在 CPU 和 GPU 上的耗时，以及两幅画面的差距。需要特性 `wgpu` |

- `--scene` 可选 `sunset_pole_clouds`（`pole`，默认）或 `snow_shore_macro`（`shore`）。`--pass` 可选 `beauty`、`clay`、`both`（默认）、`split` 或 `timeline`。
- 宽、高、帧数、帧率与采样数必须为正整数。单边上限为 32,768 px，单帧最多 67,108,864 个像素，每像素最多 16,777,216 次采样。帧号从 0 开始，必须在 `u32` 范围内。
- `--region X,Y,W,H` 只渲染画面的这一部分。像素的比特与渲染整帧时相同，报告和 `geometry_hash` 描述的是该区域。
- `--shutter` 接受能整除 360 的角度，例如 180 表示半帧。像素的每个采样取各自的瞬间。只有 1 个采样时没有模糊。运动的形状最多呈现为与采样数相同的若干清晰副本，相机保持静止，所有瞬间会一次性准备好。
- `--gpu` 用 GPU 绘制，需要特性 `wgpu`。它支持所有 `--pass` 以及 `--region`、`--shutter` 和 `--qa-json`，采样数最多 4,096。运动文件仍由 CPU 计算。没有该特性的构建中，`--gpu` 和 `parity` 以退出码 `2` 结束，并给出构建命令。它不能与 `--proof` 同时使用，否则以退出码 `2` 结束，因为证明记录的是 CPU 输出的字节。
- `--motion <path.flo>` 把每个像素到下一帧的运动写成 Middlebury 格式的 `.flo` 文件，并附带 `_mask.png`（0 未知，64 画面外，128 被遮挡，255 可见）和 `_ids.png`（表面 ID）。多帧时每个文件名都带帧号。除非指定 `--motion-background`，水面和天空没有运动数据。
- 另有三个选项可与 `--motion` 搭配。单独使用 `--motion` 时写出的文件保持不变；只有 `--motion-background` 会填补原先未知的像素。`--motion-background` 为天空、云和水面提供运动。这是近似值：云按位于平均深度的一个点移动，水面随细波漂移，同时被波浪抬升。`--motion-backward` 增加到上一帧的运动 `_back.flo` 和 `_back_mask.png`，第 0 帧全部为未知。`--motion-masks` 增加 `_validity.png`（有反向运动时还有 `_back_validity.png`）：255 可安全扭曲对齐，192 在任一帧中位于物体边缘，128 被遮挡，64 画面外，0 未知。比较对齐后的画面时，只使用值为 255 的像素。
- `--profile` 可选 `legacy`（默认，即 v0.3.0 的声音）或 `balanced`。legacy 声音的大部分能量低于 200 Hz，小型扬声器无法播放。`balanced` 削弱低频轰鸣，并加入随阵风和波浪变化的流动声与嘶声。在 30 秒的音频中，200 Hz 以下的能量占比，风声从 81% 降至 31%，浪声从 88% 降至 16%。`asmr-snow` 和 `asmr-surf` 是近距离的安静场所，不能与 `--scene` 同时使用。其 200 Hz 以下的能量占比低于 0.3%。它们由模型合成，并非录音。
- `--duration` 必须为有限正数，四舍五入后至少有一个立体声采样帧，并符合 32 位 RIFF 的容量限制。用 `--help` 查看默认值，用 `--version` 查看版本。
- `--threads` 设置 `render` 的工作线程数，输出文件与它无关。`--progress` 在每帧之后向标准错误输出一行 JSON。所有命令都可以在命令名之后加 `--errors json`，把错误以一行带固定代码的 JSON 输出到标准错误。
- `render --proof`（或 `--proof <path.json>`）在最后一帧之后写出证明文件，默认为 `<out>/proof.json`，内容包括：模式版本、构建的版本号与 git 提交、设置、线程数、每帧的 QA，以及每个输出文件的大小和 SHA-256。所有输出都必须位于证明文件所在目录或其子目录中，且最多 10,000 帧，否则程序在写入任何内容之前以退出码 `2` 停止。证明文件中的路径是相对路径，因此整个目录可以移动或分享。证明文件与输出之间的目录名会出现在路径中，因此请把证明文件放在输出旁边，或在分享前检查这些名称。渲染器不接受随机种子，所以 `rng.user_seed` 为 null。每个文件的 `data_origin` 为 `computed`；由 `--motion-background` 填补的运动文件标记为 `computed_approximate`。只要有任何一个文件如此，整个证明的 `data_origin` 也为 `computed_approximate`。
- `verify <proof.json>` 在临时目录中按记录的设置重新渲染。除非指定 `--threads`，否则使用记录的线程数，因此耗时与渲染大致相同。程序为每个文件输出 `ok` 或 `FAIL`，只有当证明文件旁的文件、重新渲染的结果与证明三者逐比特一致时，退出码才为 `0`。指向证明目录之外或经过符号链接的路径，会在开始渲染之前就失败；与证明记录不一致的文件也是如此。此外，若证明要求超过 2^34 个像素采样（region 的像素数 × 采样数 × 帧数，约相当于 1920×1080、16 采样的 500 帧），除非用 `--max-work` 放行，否则不进行渲染，并以退出码 `2` 停止。使用 `--shutter` 时，每个采样还要准备一帧场景，并一直保留在内存中直到该画面完成。因此每个采样另计 256 个像素，总量不低于每像素采样数的 2^18 倍，即默认上限下最多 65,536 采样。临时目录中同一时间只保留一帧。如果运行被中断，系统临时目录中会留下一个 `symplect3d-verify-*` 目录。`--errors json` 的错误代码为 `verify_failed` 或 `invalid_proof`。
- 证明文件没有签名：它只能说明用进行验证的构建按这些设置能得到这些文件，不能说明由谁制作。不影响输出的设置（例如只有 1 个采样时的 `--shutter`）即使被改动，文件仍然一致。构建信息中只比较版本号和 git 提交，且不一致时仅输出提示。PNG 的字节取决于 `Cargo.lock` 中的依赖版本，因此其他发布版本可能无法验证旧的证明。音频和通过库进行的渲染没有证明文件。转换 `proof.json` 的换行符会使封印失效。
- 退出码 `0` 表示成功，`1` 表示渲染、QA、验证或读写失败，`2` 表示参数无效。即使 `| head` 等命令提前关闭标准输出，渲染也会继续完成。
- PNG、报告与 WAV 只有在写入完成后才会以指定的文件名出现。运行失败或中断时不会留下不完整的文件，原有文件也会保留。如果写好的文件无法重命名为目标名称，运行会失败，错误信息中会给出保存新内容的隐藏文件 `.symplect3d-*.tmp` 的名称。强制结束进程也可能留下这类文件。请在确认没有任务正在使用该目录后再删除，并且不要用这种名称作为输出文件名。如果 `render` 的两个输出通过符号链接（在 Linux 和 macOS 上还包括硬链接）指向同一个文件，或者无法检查某个输出位置，程序会停止。
- 替换已有文件时会保留权限位，但不会保留访问控制列表（ACL）和扩展属性。在 Linux 上，原本通过 ACL 只共享给某个用户的私有文件，替换后整个用户组都能读取。请改用目录的默认 ACL 设置这类限制，新文件会继承它。链接、设备、有多个硬链接的文件、所有者或用户组与新建文件不同的文件，以及无法在旁边创建新文件的文件（例如位于只读目录中），都会直接写入，因此中断时可能留下不完整的内容。

### Rust 库调用示例

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0
```

Cargo 会忽略依赖包的 release 配置。要达到上述速度，请在自己工作区的 `[profile.release]` 中设置 `codegen-units = 1` 和 `lto = "fat"`。输出不受这些设置影响。

```rust,no_run
use symplect3d::backend::CpuRayonBackend;
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig};
use symplect3d::scenes::SunsetPoleCloudsScene;

fn main() -> std::io::Result<()> {
    let scene = SunsetPoleCloudsScene::new();
    let cfg = RenderConfig { width: 640, height: 360, frame: 0, fps: 30, samples: 1 };
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    let qa = QaReport::evaluate("sunset_pole_clouds", cfg.frame, &pair);
    assert!(qa.pass && qa.geometry_parity_mismatch_px == 0 && qa.clay_max_chroma_diff == 0);

    std::fs::create_dir_all("out/example")?;
    pair.beauty.save_png("out/example/beauty.png")?;
    pair.clay.save_png("out/example/clay.png")?;
    qa.save_json("out/example/qa.json")
}
```

实现 `render::Scene` 即可绘制自定义几何体，向 `ParticleField::step_with` 传入闭包即可运行自定义受力内核。本 crate 重新导出了向量类型库 `glam`。

### 区域、附加图像与状态保存

`try_render_with` 通过 `RenderOptions` 指定区域或快门。`try_render_layers` 还会返回透明表面之后的 Clay 图像：

```rust,no_run
use symplect3d::backend::CpuRayonBackend;
use symplect3d::render::{try_render_layers, RenderConfig, RenderOptions};
use symplect3d::scenes::SunsetPoleCloudsScene;

fn main() -> std::io::Result<()> {
    let scene = SunsetPoleCloudsScene::new();
    let cfg = RenderConfig { width: 640, height: 360, frame: 0, fps: 30, samples: 1 };
    let options = RenderOptions::default().clay_behind();
    let layers = try_render_layers(&scene, &CpuRayonBackend::new(), cfg, options)?;
    layers.pair.beauty.save_png("beauty.png")?;
    if let Some(behind) = layers.clay_behind {
        behind.save_png("clay_behind.png")?;
    }
    Ok(())
}
```

`SceneFrame` 会收到每个采样的编号。如果场景需要根据采样而不是调用顺序来决定瞬间或随机偏移，请重写 `trace_samples` 和 `shade_sample`；要填充附加图像，请重写 `shade_clay_behind`。默认实现仍然调用 `trace_batch` 和 `shade_pair`。

要从中途恢复长时间的模拟，请用相同的设置创建求解器并还原状态：`Cloth` 和 `Strands` 用 `positions` 与 `velocities`（先固定），`Leaves` 还需要角速度和朝向（`set_orientation`），`Film` 用 `state` 与 `set_state`，`ShishiOdoshi` 用 `state` 与 `set_state`（同时传入 `strikes()`）。本 crate 不规定保存文件的格式。

## 4. 数学公式与代码的对应关系

每一部分都按“图 → 一句话说明 → 公式 → 对应代码”的顺序排列。跳过公式也能读懂。函数名链接指向 v0.2.0 的对应行，旁边的文件名链接指向当前文件。

图中的曲线、等值线和网格都来自公开 API 的实际输出。运行 `python3 docs/figures/build.py` 会执行 [`examples/figure_data.rs`](../examples/figure_data.rs) 并重新绘制。绘图规范见 [`docs/figures/STYLE.md`](figures/STYLE.md)（英文）。

### 4.1 一张画面的七个阶段

运行 `cargo run --release --example render_stages` 即可绘制全部七张。场景是立在水中的石环，代码见 [`examples/render_stages.rs`](../examples/render_stages.rs)。

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;阶&#8288;段&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | 画面内容 | 计算函数 |
|---|---|---|
| <img src="images/stage-distance.jpg" width="260" alt="石环剖面周围的等距线"> | **1 距离。** 石环的剖面。每个点都知道离最近的表面有多远。 | `op_smooth_union`、`fbm3` |
| <img src="images/stage-steps.jpg" width="260" alt="步数较多的轮廓呈亮色的石环"> | **2 步数。** 每条光线询问距离的次数。擦过边缘的光线次数最多。 | `sphere_trace` |
| <img src="images/stage-depth.jpg" width="260" alt="近处明亮、远处较暗的深度图"> | **3 深度。** 光线击中表面前走过的长度。 | `Hit::t` |
| <img src="images/stage-normal.jpg" width="260" alt="用颜色表示表面朝向的图"> | **4 法线。** 用颜色表示表面的朝向。 | `estimate_normal` |
| <img src="images/stage-clay.jpg" width="260" alt="像灰色黏土模型的石环"> | **5 Clay。** 在同一次求交结果上只打灰色的光。 | `Scene::shade_clay`、`clay_to_u8` |
| <img src="images/stage-light.jpg" width="260" alt="高光部分过曝的彩色石环"> | **6 光照。** 材质、太阳、天空与阴影，过亮处直接截断为白色。 | `Scene::shade_beauty`、`soft_shadow` |
| <img src="images/stage-beauty.jpg" width="260" alt="高光柔和的完成图"> | **7 Beauty。** 同样的光照经过色调曲线和抖动后的完成图。 | `tonemap_agx`、`triangular_dither` |

第 5 与第 7 阶段由同一次调用得到。每个采样点只追踪一次光线，并把同一个命中结果交给两种着色。

[`try_render_layers`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L595-L743), [`save_png`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L119-L123) · [`src/render.rs`](../src/render.rs)

### 4.2 距离场与球体追踪

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/march-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/march-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/march-dark.svg">
  <img src="images/plates/march-light.svg" width="100%" alt="从侧面看同一只眼睛发出的两条光线。沿光线排列的圆表示可以安全前进的距离。一条光线逐步缩短步长并击中岩石，另一条从横杆下方穿过，没有击中任何物体。">
</picture></p>

光线先询问离最近的表面还有多远，然后放心地前进这段距离。如此反复，直到距离接近零。

```math
\begin{aligned}
t_{i+1} &= t_i + \max\left(d_i,\ \tfrac{1}{2}\tau_i\right) \\
\tau_i &= \varepsilon\,(1 + 0.015\,t_i) \\
\text{hit when}\quad d_i &\lt \tau_i
\end{aligned}
```

$`d_i`$：第 $`i`$ 步的距离。$`t_i`$：已经走过的长度。$`\varepsilon`$：容差。远处的一个像素会覆盖更大的表面，因此容差随 $`t_i`$ 增大。

法线是距离增长最快的方向。只需在四面体的四个顶点上取样即可求得。

```math
\mathbf n = \frac{\mathbf g}{\lVert \mathbf g \rVert}, \qquad \mathbf g = \sum_{j=1}^{4} \mathbf k_j\, d(\mathbf p + \eta\,\mathbf k_j)
```

$`\mathbf k_j`$：四个顶点 $`(1,-1,-1)`$、$`(-1,-1,1)`$、$`(-1,1,-1)`$、$`(1,1,1)`$。$`\eta`$：偏移量，不小于容差 $`\tau_i`$。

[`sphere_trace`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L363-L403), [`estimate_normal`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L506-L511) · [`src/sdf.rs`](../src/sdf.rs)

### 4.3 平滑并集

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/union-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/union-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/union-dark.svg">
  <img src="images/plates/union-light.svg" width="100%" alt="用三种 k 值连接两个圆。k 为 0 时两圆分开，0.5 时出现细颈，1.0 时融为一体。虚线是原来的圆。">
</picture></p>

两个形状像水滴一样融合。$`k`$ 决定它们相距多远时开始相互影响。

```math
\begin{aligned}
h &= \frac{1}{2} + \frac{d_2 - d_1}{2k} \qquad (|d_2 - d_1| \lt k) \\
d &= (1-h)\,d_2 + h\,d_1 - k\,h\,(1-h)
\end{aligned}
```

$`d_1, d_2`$：到两个形状的距离。在 $`|d_2-d_1| \lt k`$ 的范围之外，直接取较小的一个。两个距离相等处，表面会向外鼓起 $`k/4`$。

[`op_smooth_union`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L337-L353) · [`src/sdf.rs`](../src/sdf.rs)

### 4.4 软阴影

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/shadow-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/shadow-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/shadow-dark.svg">
  <img src="images/plates/shadow-light.svg" width="100%" alt="斜光下的球与地面阴影。k = 4 时边缘宽而柔和，离球越远越模糊；k = 12 时变窄；k = 64 时几乎是硬边。下方曲线表示到达地面的光量。">
</picture></p>

射向太阳的光线会记住途中离障碍物最近时有多近。勉强擦过的地方就成为半影。

```math
\begin{aligned}
s &= \min\left(1,\ \min_i \frac{k\,h_i}{t_i}\right) \\
t_{i+1} &= t_i + \mathrm{clamp}(h_i,\ \Delta_{\min},\ 0.3\,t_{\max})
\end{aligned}
```

$`h_i`$：在长度 $`t_i`$ 处到场景的距离。$`k`$：阴影的锐度。$`\Delta_{\min}=\min(t_{\max}/250,\,0.02)`$。距离小于 $`\min(t_{\max}/50000,\,10^{-4})`$ 时视为被遮挡，返回 0。

[`soft_shadow`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L615-L651) · [`src/sdf.rs`](../src/sdf.rs)

### 4.5 噪声与云

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/clouds-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/clouds-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/clouds-dark.svg">
  <img src="images/plates/clouds-light.svg" width="100%" alt="从噪声到云的四个步骤：原始噪声、在云层上下边缘淡出、只保留超过阈值的部分、再用更细的噪声侵蚀边缘。">
</picture></p>

云就是去掉稀薄部分的噪声。粗糙的噪声构成主体，高度分布形成平坦的底部和圆润的顶部，更细的噪声侵蚀边缘。

```math
\begin{aligned}
F_n(\mathbf p) &= \frac{\sum_{i=0}^{n-1} 2^{-i}\, N(\mathbf p_i)}{\sum_{i=0}^{n-1} 2^{-i}} \\
\mathbf p_{i+1} &= 2.03\,\mathbf p_i + (13.7,\,-7.3,\,5.1)
\end{aligned}
```

$`N`$：把格点上 0 到 1 的随机数平滑连接得到的值（`value_noise3`）。每增加一层，细节约细一倍，强度减半。

```math
\begin{aligned}
P(h) &= S(0,\,0.18,\,h) \\
&\times \bigl(1 - S(0.62,\,1,\,h)\bigr) \\
\mathbf q &= 0.018\,(\mathbf p - 0.65\,t\,\mathbf w) \\
b &= F_4(\mathbf q)\,P(h) - (1 - c) \\
r &= b - 0.18\,\bigl(1 - {} \\
&F_2(2.7\,\mathbf q + (0,\,0.03\,t,\,0))\bigr) \\
\rho &= \mathrm{clamp}(\sigma r,\ 0,\ 1.5)
\end{aligned}
```

$`h`$：在云层中的高度（0 到 1）。$`S`$：`smoothstep`。$`c`$：云量（`coverage`）。$`\mathbf w`$：风。$`\sigma`$：`density_scale`。$`\rho`$：密度。这里没有用噪声扭曲坐标（域扭曲）。

[`value_noise3`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L249-L264), [`fbm`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L269-L291), [`shift_octave3`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L314-L319) · [`src/math.rs`](../src/math.rs)<br>[`CloudField::density_from`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L332-L365) · [`src/field.rs`](../src/field.rs)

### 4.6 波的叠加

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/waves-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/waves-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/waves-dark.svg">
  <img src="images/plates/waves-light.svg" width="100%" alt="长涌浪、斜向交叉的短涌浪和细小波纹相加，形成一个水面。泡沫出现在波峰附近。">
</picture></p>

水面是三项之和：一道长涌浪、一道与之斜向交叉的短涌浪，以及形成细波纹的噪声。它不是流体计算，因此无法表现破碎的浪。

```math
\begin{aligned}
\frac{y}{A} = {} & 0.65 \sin(k\,\mathbf d\cdot\mathbf x + \varphi) \\
& + 0.25 \sin(1.65\,k\,\mathbf d'\cdot\mathbf x + 1.25\,\varphi) \\
& + 0.35\left(F_3(1.4\,\mathbf x - 0.6\,t\,\mathbf d) - \tfrac{1}{2}\right)
\end{aligned}
```

$`A`$：振幅。$`k=2\pi/\lambda`$：波数。$`\varphi = k\,s\,t`$：以速度 $`s`$ 前进的相位。$`\mathbf d`$：传播方向。$`\mathbf d'`$：将其旋转约 31° 后的方向。$`F_3`$：三层的 2D 噪声 `fbm2`。泡沫出现在主涌浪较高且另一个噪声也较高的地方。

[`WaveField::at_time`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L131-L155), [`WaveFrame::swell`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L195-L197), [`WaveFrame::ripple`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L219-L224), [`WaveFrame::foam`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L228-L232) · [`src/field.rs`](../src/field.rs)

### 4.7 积分方法与名称

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/phase-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/phase-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/phase-dark.svg">
  <img src="images/plates/phase-light.svg" width="100%" alt="以位置和速度为坐标绘制的振动物体。显式欧拉法向外螺旋扩散，60 步后能量约增至 10 倍。本引擎的半隐式方法保持在闭合轨道上，能量只有小幅波动。">
</picture></p>

模拟以很小的时间步前进。先更新速度，再用新速度移动，摆动的重物就会一直摆动下去。如果用旧速度移动，每一步都会增加能量。

```math
\begin{aligned}
\mathbf v_{n+1} &= \mathbf v_n + \mathbf a(\mathbf p_n, \mathbf v_n)\,\Delta t \\
\mathbf p_{n+1} &= \mathbf p_n + \mathbf v_{n+1}\,\Delta t
\end{aligned}
```

$`\mathbf p, \mathbf v`$：位置与速度。$`\mathbf a`$：加速度。$`\Delta t`$：时间步长。

当力只取决于位置时，这种更新在位置与动量的平面上保持面积不变。具有这种性质的映射称为“辛（symplectic）”映射，symplect3d 这个名称也与该词相呼应。图中是单位弹簧在 $`\Delta t = 0.2`$ 时的结果：$`p^2 + v^2 - \Delta t\,p\,v`$ 保持不变，能量始终在初始值的 0.91 至 1.11 倍之间。显式欧拉法仅用于对比，本 crate 并未使用。

以上结论适用于把无阻力的力传给 `step_with` 的情形。`ParticleField::step` 包含与速度有关的风阻，因此能量会按预期减少。布料和线绳使用下一节介绍的另一种方法。

[`ParticleField::step_with`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L438-L480), [`ParticleField::step`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L415-L421) · [`src/field.rs`](../src/field.rs)

### 4.8 布料与线绳

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/cloth-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/cloth-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/cloth-dark.svg">
  <img src="images/plates/cloth-light.svg" width="100%" alt="一块亚麻布落在球上的三个瞬间：展平、沿球面弯折、形成褶皱垂下。">
</picture></p>

布料是一张由不愿改变长度的纱线织成的网。每一小步先让网下落，再把每根纱线整体拉回原来的长度。

```math
\begin{aligned}
& \bigl((1+\gamma)\,J W J^{\mathsf T} + \tilde\alpha\bigr)\,\lambda \\
& \qquad = -\bigl(C + \gamma\,J\,(\mathbf x - \mathbf x_{\text{old}})\bigr) \\
& \Delta\mathbf x = W J^{\mathsf T} \lambda, \qquad \tilde\alpha = \frac{\alpha}{\Delta t^2}
\end{aligned}
```

$`C`$：每一段超出原长的量。$`J`$：$`C`$ 对位置的导数。$`W`$：质量的倒数。$`\alpha`$：柔度，即刚度的倒数。$`\gamma`$：阻尼。$`\lambda`$：张力。

这种方法称为 XPBD（扩展的基于位置的动力学）。沿一根纱线，矩阵是三对角的，来回各扫一次即可直接求解。随后速度取 $`(\mathbf x - \mathbf x_{\text{old}})/\Delta t`$。图中是 41 × 41 个顶点的 `Fabric::LINEN` 在第 5、13、45 帧的状态。

[`newton`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/yarn.rs#L224-L318), [`finish`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/yarn.rs#L393-L449) · [`src/yarn.rs`](../src/yarn.rs)<br>[`Cloth::step_with`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/cloth.rs#L418-L541), [`springs`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/cloth.rs#L737-L771) · [`src/cloth.rs`](../src/cloth.rs)

### 4.9 次表面散射

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/skin-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/skin-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/skin-dark.svg">
  <img src="images/plates/skin-light.svg" width="100%" alt="三种肤色在侧光下的平面与手指对比。在手指上，偏红的光会越过明暗交界线。曲线显示红光传播得最远。">
</picture></p>

光进入皮肤后会四处游走，再从别处射出。红光传播得最远，所以手指上的明暗交界处会泛红。

```math
\begin{aligned}
E(\cos\theta,\,\kappa) &= \sum_{l} c_l\, P_l(\cos\theta) \\
&\qquad \times R\!\left(\kappa\sqrt{l(l+1)}\right) \\
\max(0, x) &= \sum_{l} c_l\, P_l(x)
\end{aligned}
```

$`\theta`$：法线与光线的夹角。$`\kappa`$：平均曲率。$`P_l`$：勒让德多项式。$`R(k)`$：当光的强度以空间频率 $`k`$ 变化时，平坦的多层介质返回的比例。求和计算到 $`l=128`$，其余各项按相同的衰减处理。

在每一层中，光按以下速率衰减：

```math
q = \sqrt{3\,\mu_a\,(\mu_a + \mu_s') + k^2}
```

$`\mu_a`$：吸收系数。$`\mu_s'`$：约化散射系数。图中针对预设 `Skin::LIGHT`、`MEDIUM` 和 `DARK`，比较平面与半径 8 mm 的手指。

[`Subsurface::new`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L178-L262), [`Subsurface::diffuse`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L274-L284), [`exitance`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L57-L90) · [`src/subsurface.rs`](../src/subsurface.rs)

### 4.10 惊鹿

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/shishi-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/shishi-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/shishi-dark.svg">
  <img src="images/plates/shishi-light.svg" width="100%" alt="竹筒注满水、倾倒、回落并敲击石头。下方是 28 秒内的倾角变化和每次敲击的声音，均来自同一次模拟。">
</picture></p>

水在竹筒口一侧积聚，重量占优时竹筒便会倾倒。水流出后竹筒变轻，回落并敲击石头。回落的速度决定声音的大小和明亮程度。

```math
\begin{aligned}
I\,\dot\omega = {} & g\,\bigl(M\cos\theta \\
& \quad - \rho\,(X\cos\theta - Y\sin\theta)\bigr) \\
& - \text{losses} \\
\dot V = {} & Q_{\text{in}} - \tfrac{1}{2} A \sqrt{g h}
\end{aligned}
```

$`\theta, \omega`$：倾角及其变化速度。$`I`$：竹筒与水的转动惯量。$`M`$：竹筒质量相对支点的一次矩。$`X, Y`$：水的体积 $`V`$ 的一次矩。$`\rho`$：水的密度。$`A`$：筒口边缘以上的开口截面积。$`h`$：水面高出筒口边缘的高度。损失包括水带走的动量和支点的干摩擦。时间推进采用中点法。

```math
\begin{aligned}
\delta &= \left(\frac{5\,m v^2}{4K}\right)^{2/5} \\
T &= 2.943\,\frac{\delta}{v} \\
s(t) &= m v\,(1+e) \\
&\times \sum_i g_i\, e^{-6.908\,t/T_i} \sin(2\pi f_i t)
\end{aligned}
```

$`m, v`$：接触点的有效质量与速度。$`K`$：赫兹接触的刚度。$`\delta`$：压痕深度。$`T`$：接触时间。$`e`$：恢复系数。$`f_i, T_i, g_i`$：各共振的频率、衰减 60 dB 所需的时间和强度。$`s`$ 的公式适用于极短的敲击。接触时间较长时，力会分布在 $`T`$ 内，高频共振随之减弱。

图中仅在 `Tube::BAMBOO` 的筒口抬起时以每秒 0.1 L 注水。水量约 0.54 L 时倾倒，约每 7.2 秒敲击一次。

[`rates`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L823-L853), [`midpoint`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L856-L872), [`spill`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L809-L818), [`Strike::blow`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L227-L237), [`Tube::modes`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L126-L155) · [`src/shishi_odoshi.rs`](../src/shishi_odoshi.rs)<br>[`ring`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/audio.rs#L276-L358) · [`src/audio.rs`](../src/audio.rs)

### 4.11 色调曲线

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/tone-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/tone-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/tone-dark.svg">
  <img src="images/plates/tone-light.svg" width="100%" alt="像素值随亮度变化的曲线。直接截断会突然到达白色，色调曲线则平滑接近。橙色光逐渐变亮时，截断后变成平板的黄色，而色调曲线使其自然过渡到白色。">
</picture></p>

屏幕的白色有上限，夕阳却没有。曲线不会把强光直接截断，而是让它平缓地接近白色，颜色也随之变淡。

```math
\begin{aligned}
y &= \frac{x\,(2.51\,x + 0.03)}{x\,(2.43\,x + 0.59) + 0.14} \\
e &= \max(u - 0.94,\ 0) \\
z &= \min(u,\,0.94) + \frac{0.06\,e}{e + 0.06}
\end{aligned}
```

$`x`$：经过轻微混合三个通道的矩阵后的线性颜色。$`u`$：对 $`y`$ 应用第二个矩阵、抵消大部分混合后的值。$`z`$：sRGB 编码前的值。正是这种混合让鲜艳的光也能趋向白色。这条曲线受 AgX 启发，与其他软件中的 AgX 变换并不相同。无论光有多强，抖动前的像素值都会停在 255 中的约 252。

Clay 对单一亮度 $`L`$ 使用更简单的曲线：

```math
\text{Clay} = \frac{L}{1 + L}
```

[`tonemap_agx`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L11-L33), [`clay_to_u8`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L79-L86) · [`src/color.rs`](../src/color.rs)

### 4.12 抖动

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/dither-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/dither-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/dither-dark.svg">
  <img src="images/plates/dither-light.svg" width="100%" alt="平滑渐变直接舍入为三级灰色会出现明显台阶。舍入前加入噪声后，每列的平均值会贴近原来的渐变。噪声在 −1 到 1 级之间呈三角形分布。">
</picture></p>

屏幕每个通道有 256 级，平滑的天空可能会显出级与级之间的条纹。舍入前加入少量噪声，条纹就会变成细小的颗粒。

```math
\begin{aligned}
v &= \mathrm{round}\bigl(255\,s + u_1 - u_2\bigr) \\
p(x) &= 1 - |x| \quad (|x| \le 1)
\end{aligned}
```

$`s`$：编码后 0 到 1 的值。$`u_1, u_2`$：由像素和帧号生成的两个相互独立的 0 到 1 均匀随机数。$`p`$：两者之差的分布，呈三角形。三个通道加入相同的噪声，因此灰色仍是灰色，Clay 保持 `R == G == B`。

[`triangular_dither`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L58-L64), [`clay_to_u8`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L79-L86) · [`src/color.rs`](../src/color.rs)

### 4.13 穿过水的光

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/refraction-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/refraction-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/refraction-dark.svg">
  <img src="images/plates/refraction-light.svg" width="100%" alt="从侧面看起伏的水面，平行的阳光发生弯折，在水底聚成明亮的条纹。下方是水底亮度曲线，尖峰高出平静水面时的数值。">
</picture></p>

照到水面的光一部分被反射，其余折射进入水中。折射光聚拢的地方，水底就亮。

```math
\begin{aligned}
\mathbf t &= \eta\,\mathbf d + (\eta\,c_i - c_t)\,\mathbf m \\
c_t &= \sqrt{1 - \eta^2 (1 - c_i^2)}
\end{aligned}
```

```math
\begin{aligned}
s &= \frac{\eta\,c_i - c_t}{\eta\,c_i + c_t}, \quad p = \frac{c_i - \eta\,c_t}{c_i + \eta\,c_t} \\
R &= \tfrac{1}{2}\,(s^2 + p^2)
\end{aligned}
```

```math
T(\ell) = e^{-a\,\ell}
```

$`\mathbf d`$：光线方向。$`\mathbf m`$：朝向光线一侧的水面法线。$`\eta`$：折射率之比，进入水中时为 $`1/1.333`$。$`c_i, c_t`$：折射前后与法线夹角的余弦。$`R`$：被反射的比例。根号内为负时，光全部反射。$`T`$：行进 $`\ell`$ 米后剩下的比例，$`a`$ 是各颜色的吸收系数。水底花纹是波浪下到达的光除以平静水面下到达的光。

[`ClearMedium::split`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/refraction.rs#L75-L117), [`transmittance`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/refraction.rs#L121-L137), [`caustics`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/caustics.rs#L414-L430) · [`src/refraction.rs`](../src/refraction.rs), [`src/caustics.rs`](../src/caustics.rs)

花纹计算未包含：返回途中的第二次折射、波浪的阴影、到水底途中的吸收与散射，以及立在水底的物体。

### 4.14 海浪

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/sea-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/sea-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/sea-dark.svg">
  <img src="images/plates/sea-light.svg" width="100%" alt="双对数坐标下波长与波速的关系。最慢的是波长 1.8 cm 的波。波越长越快，在深水中不断增大，在 1 m 深的水中最高约每秒 3 m。">
</picture></p>

长波会超过短波。所以由多种波长组成的海面形状一直在变化。

```math
\omega^2 = (g\,k + \sigma\,k^3)\tanh(k\,h)
```

```math
\hat z(\mathbf k, t) = \hat z_0(\mathbf k)\,e^{-i\omega t} + \overline{\hat z_0(-\mathbf k)}\,e^{+i\omega t}
```

$`k`$：波数，即 $`2\pi`$ 除以波长。$`\omega`$：角频率，波峰以 $`\omega/k`$ 的速度前进。$`g = 9.81`$ m/s²，表面张力项 $`\sigma = 7.2\cdot10^{-5}`$ m³/s²，$`h`$ 为水深。$`\hat z`$：相位推进到时刻 $`t`$ 的单个波的振幅。FFT 把所有波叠加成可重复的图块（Tessendorf, 2001），因此任何时刻都可以直接计算。

[`angular_frequency`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sea.rs#L111-L122), [`Waves::at_time`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sea.rs#L381-L420) · [`src/sea.rs`](../src/sea.rs)

未包含：波与波的相互作用、波浪破碎，以及使波峰变尖的水平运动。

### 4.15 烟中的光

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/smoke-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/smoke-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/smoke-dark.svg">
  <img src="images/plates/smoke-light.svg" width="100%" alt="左图是从左上方照亮的烟球剖面，阳光射入的一侧最亮。右图沿一条光线显示：聚集的光增加，来自后方的光的比例下降。">
</picture></p>

光线在烟中一步步前进。每一步加上此处散射的光，并遮住一部分后面的东西。

```math
\begin{aligned}
T_i &= \exp\Bigl(-\sum_{j \le i} \kappa_j\,\Delta_j\Bigr) \\
L &= \sum_i S_i\,\bigl(T_{i-1} - T_i\bigr)
\end{aligned}
```

```math
p(\cos\theta) = \frac{1 - a^2}{4\pi\,(1 + a^2 - 2a\cos\theta)^{3/2}}
```

$`\kappa_j`$：第 $`j`$ 段的烟削弱光的强度（每米）。$`\Delta_j`$：该段的长度。$`T_i`$：来自后方的光穿过前 $`i`$ 段后剩下的比例。$`S_i`$：该处的烟送向眼睛的光，包括经过烟自身阴影后的阳光，以及天空和地面的光。$`p`$：阳光偏转角度 $`\theta`$ 的多少，$`a`$ 决定偏向前方还是后方。只计一次散射。

[`Medium::march`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/medium.rs#L278-L370), [`henyey_greenstein`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/medium.rs#L374-L379) · [`src/medium.rs`](../src/medium.rs)

### 4.16 保持体积的空气

流入一个单元的空气必须同样流出。输运并施加外力之后，求解器求出一个能恢复这一平衡的压力。

```math
\begin{aligned}
\sum_{n} (q_n - q_c) &= \sum_{f} u^{*}_f \\
u_f &= u^{*}_f - (q_{\text{high}} - q_{\text{low}})
\end{aligned}
```

$`u^{*}_f`$：修正前通过面 $`f`$ 的速度，第一行中以向外为正。$`q`$：换算成速度单位的压力，取单元 $`c`$ 及其相邻单元 $`n`$ 的值。墙壁不透气，开放面之外 $`q`$ 为 0。多重网格求解器运行四个 V 循环，因此仍有微小残差。

[`FluidGrid::project`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/fluid.rs#L473-L517), [`solve`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/fluid.rs#L1004-L1022) · [`src/fluid.rs`](../src/fluid.rs)

未包含：颗粒沉降、黏性和盒内的障碍物。

### 4.17 相互接触的岩石

在每个接触点上，求解器施加一个刚好阻止物体相互嵌入的小冲量，并反复进行直到整体协调。

```math
\begin{aligned}
j &\leftarrow \max\Bigl(j + \frac{v^{+} - v_n}{m_n},\ 0\Bigr) \\
\lVert \mathbf j_t \rVert &\le \mu\,j
\end{aligned}
```

$`j`$：沿接触法线的冲量，只推不拉。$`v_n`$：两点相互远离的速度。$`m_n`$：单位冲量引起的 $`v_n`$ 变化，由质量和转动惯量决定。$`v^{+}`$：目标速度，撞击快于 0.5 m/s 时为接近速度乘以恢复系数，否则为 0。$`\mathbf j_t`$：摩擦冲量，大小不超过 $`\mu`$ 倍的 $`j`$。共迭代 16 次。

[`solve`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/rigid.rs#L867-L935) · [`src/rigid.rs`](../src/rigid.rs)

### 4.18 运动模糊

相机拍到的不是一个瞬间，而是一小段时间。像素的每个采样各取其中的一个瞬间。

```math
\begin{aligned}
t_s &= \frac{f\,k + s}{r\,k}, \quad k = N\,d \\
C &= \frac{1}{N} \sum_{s=0}^{N-1} C_s(t_s)
\end{aligned}
```

$`f`$：帧号。$`r`$：每秒帧数。$`N`$：每像素采样数。$`d`$：360 度除以快门角度，半帧时为 2。$`s`$：采样编号。$`C`$：像素颜色。瞬间只由采样编号决定，因此画面与线程无关。

[`Exposure::prepare`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L412-L429), [`RenderOptions::shutter`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L215-L235) · [`src/render.rs`](../src/render.rs)

### 4.19 寻找最先碰到的三角形

层层嵌套的包围盒树先排除几乎所有三角形。对剩下的少数三角形，把光线变换到 z 轴上，再由三个面积的符号判断光线是否从内部穿过。

```math
\begin{aligned}
x' &= x - \frac{d_x}{d_z}\,z, \quad y' = y - \frac{d_y}{d_z}\,z \\
U &= c'_x\,b'_y - c'_y\,b'_x \\
V &= a'_x\,c'_y - a'_y\,c'_x \\
W &= b'_x\,a'_y - b'_y\,a'_x \\
t &= \frac{U a_z + V b_z + W c_z}{(U + V + W)\,d_z}
\end{aligned}
```

$`d`$：光线方向，取分量绝对值最大的轴为 $`z`$。$`a, b, c`$：从光线起点看到的三角形顶点。$`a', b', c'`$：剪切变换后的顶点。$`U, V, W`$：分别与 $`a, b, c`$ 相对的有向面积。三者中没有符号相反的两个且总和不为零时即为命中。$`t`$：沿光线的距离。两个三角形对共享边算出相同的比特，因此光线不会从中间漏过（Woop, Benthin, Wald, 2013）。光线错过的盒子，以及进入点比当前最近交点更远的盒子，都会被跳过。

[`ray_triangle`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L403-L450), [`Bvh::closest`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L91-L110), [`Bvh::walk`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L126-L185) · [`src/bvh.rs`](../src/bvh.rs)

未模拟：更新已建好的树，以及多线程建树。

### 4.20 肥皂膜的颜色

光在膜的前后两个表面都会反射。两束反射光随波长相互增强或抵消，因此不同厚度呈现不同颜色。

```math
\begin{aligned}
\cos\theta_t &= \sqrt{1 - \sin^2\theta / n^2} \\
\delta &= \frac{4\pi\,n\,h \cos\theta_t}{\lambda} \\
R &= \frac{4r \sin^2(\delta/2)}{(1 - r)^2 + 4r \sin^2(\delta/2)}
\end{aligned}
```

$`\theta`$：气体一侧视线与法线的夹角。$`\theta_t`$：膜内的角度。$`n`$：折射率。$`h`$：厚度。$`\lambda`$：波长。$`\delta`$：两束反射光的相位差。$`r`$：按菲涅耳公式得到的单个表面反射率，两种偏振分别计算。$`R`$：整层膜的反射率。引擎对两种偏振取平均，用 CIE 1931 配色函数在可见波长上对 $`R`$ 加权，结果只制表一次。

[`FilmReflectance::at`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L219-L231), [`airy`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L111-L119), [`polarized`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L234-L256) · [`src/foam.rs`](../src/foam.rs)

余弦小于 0.05 时不准确。未模拟：膜内的吸收。

### 4.21 画面上的运动

场景知道每个表面点接下来会到哪里。因此无需从两张画面估计，就能准确得到每个像素的运动。

```math
\begin{aligned}
\mathbf f &= \Pi_{t'}(\mathbf X_{t'}) - \mathbf p \\
E &= \bigl|\, I_{t'}(\mathbf p + \mathbf f) - I_t(\mathbf p) \,\bigr|
\end{aligned}
```

$`\mathbf p`$：像素中心。$`\mathbf X_{t'}`$：该像素当前显示的点在下一帧的位置。$`\Pi_{t'}`$：下一帧相机的投影。$`\mathbf f`$：以像素为单位的运动。若第二条光线在距离的 0.2% 加 5 mm 的范围内找到相同的表面 ID，则该点可见。$`I`$：画面颜色。$`E`$：抵消运动后剩余的差异。`qa_diagnostics.py` 按表面报告 $`E`$ 的平均值，用来衡量闪烁。

[`Pass::trace`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/motion.rs#L244-L316), [`Scene::position_at`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L517-L520), [`temporal_difference`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/scripts/qa_diagnostics.py#L166-L186) · [`src/motion.rs`](../src/motion.rs), [`scripts/qa_diagnostics.py`](../scripts/qa_diagnostics.py)

`--motion-background` 为水面、天空和云增加近似运动。`--motion-backward` 给出到上一帧的运动。`--motion-masks` 标出 $`E`$ 有意义的像素：边缘像素混合了前景和背景，被遮挡的像素没有可比较的对象。这些选项来自 @kininarunote34（きになるノート LAB）在 Linux 上验证后报告的发现。

未模拟：阴影、反射、泡沫和抖动噪声的运动。

## 5. 架构与核心不变量（AI 智能体契约）

`ComputeBackend::try_for_each_mut` 在互不重叠的图像行或粒子数据块上调度 CPU 内核。如果有多项失败，无论线程数是多少，都会返回索引最小的错误。`ParticleField::step_with` 接受自定义加速度函数，先更新速度再更新位置。任何更新出现非有限值时都会保留原状态。这些闭包只在 CPU 上运行。GPU 内核用 WGSL 编写，并通过 `gpu::Gpu` 启动。

重写 `Scene::prepare_frame` 后，每次渲染在配置验证通过后只构建一次 `render::SceneFrame`。将 `cfg.time_sec()` 对应的状态保存在帧中，即可并发渲染同一场景的不同时间点。默认实现调用原有的场景方法。电线杆场景用 `sdf::CapsuleBatch` 同时计算四段半径相同的电线的距离。海岸场景通过 `WaveField::at_time` 预先计算涌浪方向和相位偏移，在查询波高和泡沫时复用。重写 `SceneFrame::trace_batch` 可一并追踪相邻光线。海岸场景用它以向量运算每次同时追踪四条光线。

使用 `sdf::SdfSample::union_bounded` 时，如果距离下界大于或等于当前距离，就会跳过开销较大的场求值。计算下界时要考虑运动和程序化位移。如果下界可能超过实际距离，请使用 `union`。

沿光线计算低频二维噪声时，在 `trace_primary` 中为每条光线创建一个 `math::Fbm2Memo`。结果与 `fbm2` 逐位一致。它最多同时计算四个倍频，并在离开当前晶格单元之前复用已计算的角点值。如果大多数步进都会切换单元，直接使用 `fbm2` 更快。

`cloth::Cloth` 模拟一块由 `cloth::Fabric` 制成的矩形布料。预设 `SILK`、`LINEN`、`COTTON` 和 `WOOL` 使用有代表性的 SI 单位数值，与网格分辨率无关，`Fabric::wet` 可以打湿任何面料。`Cloth::step_with` 以闭包形式接收风速和碰撞体，因此可以直接传入 `WindField::sample` 和任意场景 SDF。每个子步用直接解法沿整根纱线求解拉伸和弯曲，剪切只做一次高斯-赛德尔迭代。求解器以固定的 8 根纱线为一块，并且只使用精确舍入的运算，因此线程数不会改变任何一位结果。计算失败时保留原状态。布料不处理自碰撞，碰撞体在一个步长内视为静止。强风中请增大 `substeps`，否则纱线会拉伸过度。在平均 5 m/s 的阵风中，一块 41×41 顶点、边长 1 m 的布在默认的 16 个子步下最多拉伸 32%，64 个子步下最多拉伸 14%。

`cloth::LayeredClothWorld` 为运动的身体穿上多层布料。每个 `ClothLayer` 有自己的 `Fabric`，例如在薄衬衫外面套上较硬的 `DENIM`；测试使用的刚度相差 22 至 35 倍。`BodyCollider` 是一个三角形网格，每一步接收各顶点的新位置；身体带动布料，布料不会反过来推动身体。布料与身体、其他布料接触并产生摩擦，除非关闭，也会与自身接触。顶点可以固定、指定目标位置或附着在身体上。求解器在每次迭代中都会在两个表面相遇之前截短位移，因此无论步长多大都不会穿透。`count_body_penetrations` 和 `count_layer_intersections` 用成品帧的 `f32` 位置证明这一点，`layer_mesh` 和 `body_mesh` 给出用于绘制的网格。如果布料在 `max_iterations` 次迭代内没有为身体让出空间，或者固定的顶点仍未移动到位，该步失败，状态不变。假设一步之内所有部分都沿直线匀速移动，如果固定的顶点会穿过身体或布料的固定部分，该步同样失败；这类动作请分成更短的步。线程数不会改变任何一位结果。所有布料在开始时必须彼此分开，布料和身体的每个三角形都必须有面积。较硬的面料请增大 `iterations`，否则拉伸会超过其物性所对应的程度。它的计算量远大于 `Cloth`，SDF 上的单块布料仍应使用 `Cloth`。

`strand::Strands` 模拟由同一种 `strand::Fiber` 构成的线、头发和金属丝。预设 `HAIR`、`SILK`、`COTTON`、`WOOL` 和 `NYLON` 使用有代表性的 SI 单位数值，`Fiber::solid` 可根据直径、密度和杨氏模量得出实心圆形细丝的参数。各根线的长度可以不同，但顶点数相同。`Strands::step_with` 以闭包形式接收风速和碰撞体，并用与布料相同的直接解法求解拉伸和弯曲。线段在一个子步内可能转过很大角度，因此拉伸求解会反复进行，直到每段的长度或张力误差都在 1% 以内。暴风中残留的误差由最后的几何修正加以限制。长 0.7 m、49 个顶点的线在 16 个子步下，在平均 5 m/s 和 30 m/s 的阵风中最多拉伸 2.1%。被 5 m/s 的风吹到球上时，个别线段会短暂拉伸至多 12%，64 个子步时为 3%。空气作用力按圆柱的阻力计算，阻力系数随雷诺数变化。求解器以固定的 8 根线为一组，并且只使用精确舍入的运算，因此线程数不会改变任何一位结果。计算失败时保留原状态。只有顶点会与碰撞体接触，因此线段要比所缠绕的曲面短得多。`Strands::step_with` 不处理线绳之间的接触和扭转。带摩擦的接触由 `Strands::step_with_contacts` 提供，扭转由 `Strands::step_twisted` 提供，`rope` 用来捻绳。静止形状始终是直的。

绘制线绳时，将 `Strands::segments` 传给 `sdf::CapsuleTree`。它能在数千个半径相同的胶囊体中找到最近的一个，返回的距离与逐一检查全部胶囊体的结果逐位相同。如果其他表面更近，`CapsuleTree::distance_below` 会跳过树的大部分。

`subsurface::Subsurface` 用于半透明物体，替代 `LightingRig::shade_beauty` 中的漫反射项。每种材质只需创建一次，不要逐像素创建。`subsurface::Skin` 根据黑色素、血液、血氧饱和度和表皮厚度生成各层，并提供预设 `LIGHT`、`MEDIUM` 和 `DARK`。`Subsurface::new` 也接受以 SI 单位描述的任意 `Layer` 组合，例如蜡。它按空间频率求解扩散方程并保存两张查找表，因此 `Subsurface::shade` 只需查表。场景长度必须以米为单位。法线和平均曲率用 `sdf::normal_and_curvature` 计算，厚度用 `sdf::path_inside` 沿内法线方向计算。不要把物体自身的阴影计入 `shadow`，否则会截断越过明暗交界线的光。与穿过相同各层的随机游走相比，平坦的浅色皮肤偏亮 4–9%。球体受光面在半径 10 mm 时误差不超过 5%，半径 4 mm 时红色偏暗 9–22%。

`refraction::ClearMedium` 在水等透明介质的表面分开光线，`caustics::caustics` 计算水底的光斑花纹。`sea::Sea` 生成多种波长的波浪，`heightmap::HeightMap` 让光线在地平线范围内找到这样的水面。`medium::DensityGrid` 和 `medium::Medium` 保存烟、尘或云并进行光线步进。`fluid::FluidGrid` 在盒子中推动空气及其携带的颗粒，`rigid::RigidWorld` 让带接触、摩擦和反弹的凸刚体运动。各模块在自己的文档中说明其局限。

`snow::Snowfall` 在由近及远的 `SnowLayer` 盒子中放置湿雪（牡丹雪）的成团雪片，可以直接求出任意时刻的雪片，无需计算之前的帧。`Snowfall::frame` 返回 `SnowFrame`，其 `hit` 用于 `Scene::trace_primary`。`Snowfall::cover` 根据同样的雪片得出 `SnowCover`：`mask` 用于在朝上的表面上混合积雪，`depth` 应加入两个通道共用的几何形状。`SnowSurface` 用 `Snowpack` 内部散射的光和 `Sparkle` 的闪光为雪着色，闪光在任何距离都不改变平均光量。雪片之间不会碰撞，也不会避开障碍物，积雪不会融化或滑落。

对于清澈的海湾，`ClearMedium::mediterranean_turquoise` 和 `mediterranean_emerald` 在纯水中加入溶解物质的吸收。其含量是合理的取值，并非某地的测量值。`material::limestone_material` 是干燥的浅色石灰岩，`Material::wetted` 按湿润程度（例如 `shore::Whitewater::wetness`）使任意材质变暗、变光滑。

`bvh::Bvh` 沿光线查找最近的包围盒、三角形或放置的副本，`bvh::ray_triangle` 在相邻三角形之间不留缝隙。`Cloth::refined_mesh` 返回供这类绘制使用的布料细网格。`foam::FilmReflectance` 给出肥皂膜的颜色，`foam::Lather` 计算墙面上气泡的运动。`motion::try_render_motion` 根据 `Scene::position_at` 计算每个像素到下一帧的运动。

`film::Film` 用一种 `film::Liquid` 的薄层覆盖一块划分为正方形网格的平面。预设 `WATER`、`SALIVA`、`MUCUS` 和 `SHAMPOO` 使用有代表性的 SI 单位数值，`Liquid::simple` 用于创建黏度不随剪切变化的液体。这块平面有自己的坐标系，X 向右，Y 沿表面向上，Z 垂直表面向外，因此只需改变重力方向，它就可以是墙面、地面或天花板。`Film::set_relief` 添加平缓的起伏，`Film::pour` 一次性加入液体，传给 `Film::step_with` 的闭包返回每秒落下的液体厚度。边缘默认是挡墙，只有在 `Drains` 中打开的边才会排水。求解器对速度沿膜厚取平均，并计入重力、表面张力、惯性和壁面阻力。测试表明，与理论值相比，Nusselt 和 Ellis 降膜的误差在 0.1% 以内，Jeffreys 排液在 1% 以内，液体沿干壁下流的前沿（Huppert）在 3% 以内，波纹变平的速率在 1% 以内。子步数由求解器自动选择，体积在舍入误差范围内守恒。存在表面张力时，子步数与每米网格数的平方以及最大厚度的平方根成正比，因此较厚的液体请使用 1 mm 或更大的网格。求解器只使用精确舍入的运算，因此线程数不会改变任何一位结果。计算失败时保留原状态。在 `film` 中液体会润湿整个表面，因此不会聚成水珠。下落的液滴和两表面间的液丝由另外的 `drip::Drip` 模拟。

绘制液膜时，把 `Film::sample` 的厚度加到下方表面的高度上。它返回平面上任意位置经平滑插值的厚度及其斜率。

`leaf::Leaves` 模拟由同一种 `leaf::Leaf` 组成的一群叶子，每片叶子都是具有六个自由度的椭圆形刚性薄板。预设 `MAPLE`、`GINKGO`、`CAMPHOR` 和 `BAMBOO` 使用有代表性的 SI 单位数值。`Leaves::step_with` 与布料一样，以闭包形式接收风速和碰撞体。叶子位置分散，因此请传入 `WindField::sample`，不要使用 `at_time`。空气作用力采用 Andersen、Pesavento 和 Wang（2005）的准定常模型，并扩展到三维，包含椭圆盘的附加质量。轻的圆盘会左右飘摆，重的圆盘会翻滚下落。与在水中实测的三种铝板相比，横向平均速度相差在 20% 以内，下沉速度和转速相差在两倍以内。默认每帧 16 个子步适合约 10 m/s 以内的风。在暴风中请使用 64 个子步，否则轻的叶子翻滚得太慢。求解器以固定的每组八片叶子为单位计算，只使用精确舍入的运算，因此线程数不会改变任何一位。步进失败时状态保持不变。`Leaves::step_with` 不处理叶子之间的接触；接触由 `Leaves::step_with_contacts` 提供，轮廓、叶脉和透光由 `foliage` 提供。不模拟叶片弯曲和涡脱落。`Leaves::to_blade` 把世界坐标转换到叶片坐标系，可以在其中用 `sdf::sd_leaf_y` 或其他 SDF 赋予叶子形状。

`gpu::Gpu` 用于运行 WGSL 内核，需要启用 cargo 特性 `wgpu`。`Gpu::open` 选择硬件 GPU，并在使用前将 1,024 个点的噪声与 CPU 结果核对。如果没有符合条件的 GPU，它会返回错误，调用方可以改用 CPU 得到相同的位。`Gpu::step_particles` 与 `ParticleField::step` 逐位一致。粒子在各步之间保留在 GPU 上，因此应一次传入多个时刻。`Gpu::fbm3` 可批量计算大量点的噪声。

`Gpu::render` 绘制内置场景，并返回与 CPU 相同的 `DualRenderOutput`，场景的公开字段可以取任意值。它使用普通的 `f32`，结果只是接近 CPU，并非逐位一致。`RenderOptions` 中支持区域、快门、移动相机、曝光和色调映射，其他选项会返回错误。`qa::ParityReport::compare` 测量同一帧两次渲染之间的差距。

对于大批量计算，请先用 `Gpu::check_particle_batch(particles, steps)` 检查设备的大小限制，再分配粒子和时间数组。若某一步被拒绝，请在重试前检查输入。CPU 的 `ParticleField::step` 遇到无效更新会触发 panic。

用 `Gpu::kernel` 编译自定义 WGSL 模块，然后在**同一个 `Gpu` 实例**上调用 `Gpu::launch`。当元素数和轮数都大于零时，至少传入一个数据字，并确保所有读写都在数组范围内。每个元素只能写入其他元素既不读取也不写入的字。如果内核拒绝了某些元素，错误会给出首个失败轮次中编号最小的元素，输入保持不变。

如果内核的结果需要逐位一致，请勿直接书写 `f32` 运算。WGSL 允许驱动自行决定是否将次正规数清零、是否融合乘法与加法，以及向哪个方向舍入。请改为在内核中加入以下两个模块之一。两者提供相同的函数，并且都返回与 CPU 相同的位：

- `gpu::EXACT` 只用 `u32` 运算实现 IEEE 754 的加减乘除和平方根，而 `u32` 运算在任何 GPU 上都只有一个结果。代价是每次 `f32` 运算需要几十次整数运算。
- `gpu::NATIVE` 用原生 `f32` 做加法、减法和乘法，因此更快。它对编译器隐藏每个运算结果，使驱动无法融合或重排运算，并标记结果可能因次正规数清零或溢出而改变的元素。这些元素会在同一轮中用 `gpu::EXACT` 重新计算。

使用 `gpu::NATIVE` 的内核必须在最后一次运算之后、首次写入或调用 `fail` 之前加入 `if retry(item) { return; }`。缺少这一行的内核一旦出现可疑结果就会被拒绝。`Gpu::open` 会用 12,688 对操作数核对设备与 CPU 的舍入结果。只要有一对不同，`Gpu::native` 就返回 false，并由 `gpu::EXACT` 代替该模块。比较速度时，可以用 `Gpu::set_native(false)` 切换到同样的状态。

`gpu::NOISE` 可与任一模块搭配。`Gpu::fbm3` 和 `Gpu::step_particles` 使用 `gpu::NATIVE`。WGSL 文件按相同顺序重复 `math::fbm3`、`WindField` 和 `ParticleField::step` 的运算，修改时两边必须同步。

### 水流、运动与声音的耦合

用 `shishi_odoshi::ShishiOdoshi::new(Tube::BAMBOO)` 初始化。传给 `step_with` 的闭包在每个子步接收一次时间（秒）和倾角（弧度）。请返回进入筒口的流量（m³/s），水流偏离筒口时返回 0。`TubeStep::default()` 用 32 个子步推进 1/30 秒。求解器假设水面水平，忽略入射水流的动量。`Tube::tipping_volume` 假设支点没有摩擦。实际有摩擦时，竹筒会晚一些开始倾倒。步进失败时保留原状态。

绘制时使用 `angle()`、`water_level()` 和 `outflow()`。`poured()` 返回累计流出的水量。用 `Strike::blow` 转换 `strikes()` 中的每次碰撞，与 `Tube::modes()` 一起传给 `audio::ring`。将返回的 48 kHz 单声道采样分配到左右声道，再用 `audio::save_wav` 保存。共振模型包括竹筒壁和空筒内的空气，阻尼采用估计值。运动求解与音频合成各使用一个 CPU 线程。

### 模块地图

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/modules-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/modules-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/modules-dark.svg">
  <img src="images/plates/modules-light.svg" width="100%" alt="模块关系矩阵，行使用列。分为基础、形状、运动、声音和画面五组，几乎所有的点都位于本组左侧。">
</picture></p>

行使用列。横向阅读一行，即可看出该模块依赖哪些模块。图中是 v0.2.0 时的模块；下表还列出了之后新增的模块。

| 模块 | 职责 |
|---|---|
| `src/main.rs` | CLI 命令、输入校验与输出文件命名 |
| `src/backend.rs` | `ComputeBackend` Trait 与 `CpuRayonBackend`（CPU） |
| `src/math.rs` | `Ray`、`Aabb`、确定性 PCG 哈希、2D/3D 噪声与 fBM、`Vec3SoA` |
| `src/math/portable.rs` | 在所有平台上返回相同比特的 `sin`、`cos`、`tan`、`exp` 和 `powf` |
| `src/camera.rs` | 物理针孔 `Camera` 与平滑 `OrbitTrajectory` 轨道轨迹 |
| `src/sdf.rs` | 可组合 SDF 图元、胶囊体树、平滑布尔运算、球体追踪、四面体法线、曲率、厚度、软阴影 |
| `src/field.rs` | 借鉴 Warp 设计的物理场 `WindField`、`WaveField`、`CloudField`、SoA `ParticleField` |
| `src/cloth.rs` | 面料预设 `Fabric` 与 XPBD 求解器 `Cloth`（固定点、风阻、SDF 接触与摩擦） |
| `src/cloth/layered.rs`、`src/cloth/contact.rs` | 让多层布料与运动的身体互不穿透的 `LayeredClothWorld`，以及对成品网格的检查 |
| `src/strand.rs` | 纤维预设 `Fiber` 与线绳和头发的求解器 `Strands`（固定点、风阻、SDF 接触与摩擦） |
| `src/yarn.rs` | 每次求解 8 根纱线拉伸和弯曲的私有求解器，由布料和线绳共用 |
| `src/leaf.rs` | 叶片预设 `Leaf` 与风中薄板的刚体求解器 `Leaves`（SDF 接触与摩擦） |
| `src/shishi_odoshi.rs` | 形状预设 `Tube` 与求解器 `ShishiOdoshi`，模拟竹筒蓄水、倾倒、排空并敲击石头的过程（水量平衡、绕支点的运动、碰撞与共振） |
| `src/film.rs` | 液体预设 `Liquid` 与薄层求解器 `Film`，用于在墙面、地面和天花板上流动、排液和变平的液膜 |
| `src/subsurface.rs` | 皮肤色素 `Skin`、多层扩散求解器 `Subsurface` 与半透明物体着色 |
| `src/snow.rs` | 成团飘落的湿雪 `Snowfall`、覆盖朝上表面的积雪 `SnowCover`，以及表现雪内散射光和闪光的 `SnowSurface` |
| `src/gpu.rs` | 特性 `wgpu`：带逐位核对的 GPU 选择 `Gpu`、内核 `Kernel` 的运行、批量噪声和粒子更新 |
| `src/gpu/render.rs` | 特性 `wgpu`：用于预览的内置场景绘制 `Gpu::render` |
| `src/gpu/*.wgsl` | 基于 `u32` 或原生 `f32` 的精确运算、噪声、粒子更新，每个内核共用的框架，以及内置场景的着色器 |
| `src/heightmap.rs` | `HeightMap`，光线与以地面高度给出的表面求交 |
| `src/refraction.rs` | `ClearMedium`，水等透明介质中的折射、菲涅耳反射和吸收，并提供清澈海水的预设 |
| `src/caustics.rs` | 起伏水面下汇聚到水底的光 |
| `src/sea.rs` | 用 FFT 生成的多种波长的波浪 `Sea` |
| `src/shore.rs` | `Whitewater`，用数量有上限的示踪粒子表示水撞击岩石处的气泡、泡沫和飞沫，并计算岩石的湿润程度 |
| `src/soft_tissue.rs`、`src/soft_tissue/` | 特性 `adult-motion`：仅用于成人虚拟形象的次级运动 `SwayModel` |
| `src/gait.rs` | `Gait`，合成步行与慢跑时胸廓和骨盆的运动以及落脚时刻 |
| `src/medium.rs` | `DensityGrid` 与 `Medium`：带单次散射和阴影的烟、尘与云 |
| `src/fluid.rs` | `FluidGrid`，盒中保持体积、携带颗粒的空气 |
| `src/rigid.rs` | `RigidWorld`，带接触、摩擦和反弹的凸刚体 |
| `src/bvh.rs` | 包围盒树 `Bvh` 与无缝隙的 `ray_triangle` |
| `src/foam.rs` | 液膜颜色 `FilmReflectance` 与墙面泡沫 `Lather` |
| `src/motion.rs` | 每个像素到下一帧的精确运动，含可见性和表面 ID |
| `src/material.rs` | PBR 着色、程序化风化材质（混凝土、锈蚀钢、雪、湿沙、石灰岩）、任意材质的湿润效果、`LightingRig` 与大气透视 |
| `src/color.rs` | 线性 Rec.709 → sRGB 色彩管线、类 AgX 电影色调映射、零色偏 Clay 量化与三角抖动 |
| `src/render.rs` | 锁步双通道 `try_render_dual` / `render_dual`、`TimelineSchedule`（1 帧 Beauty⇔Clay 硬切）、PNG 与分屏输出 |
| `src/audio.rs` | 自然环境音合成、敲击声模态合成与 48 kHz 24-bit 立体声 WAV 输出 |
| `src/audio/asmr.rs` | `synthesize_asmr`：近距离聆听的降雪和岩石海岸环境音 |
| `src/qa.rs` | Rust 原生对齐/色偏/亮度校验器与 JSON 报告导出 |
| `src/qa/parity.rs` | `ParityReport`：同一帧两次渲染的 PSNR、SSIM、最大差值、表面和深度比较 |
| `src/balloon.rs` | 包裹定体积水的橡胶膜 `Balloon` 及其破裂 |
| `src/drip.rs` | `Drip`：缩颈下落的液滴，以及两表面间的液丝 |
| `src/slug.rs` | 在黏液上爬行的 `Slug` 与生成痕迹的 `TrailPatch` |
| `src/rope.rs` | 线绳之间的接触与摩擦、扭转和捻绳 |
| `src/foliage.rs` | 叶子的轮廓、叶脉与透光 |
| `src/mesh.rs` | 带平滑法线的 `TriangleMesh`、薄壳和尖浪水面 |
| `src/material/bsdf.rs` | 分层的清漆、绒光、导体、电介质与玻璃 `Bsdf` |
| `src/surface.rs` | 现成的程序化表面：由空间中的点得到颜色、起伏、法线和 BSDF，可导出 JSON |
| `src/path.rs` | 使用 NEE 与 MIS 的确定性路径追踪器 |
| `src/envmap.rs` | `EnvMap`：读取 `.hdr` 和部分 OpenEXR 的等距柱状 HDRI 环境光 |
| `src/sampling.rs` | 像素内的采样点以及停止采样的条件 |
| `src/denoise.rs` | 面向低采样渲染的保边 À-Trous 滤波器 |
| `src/hdr.rs` | 线性图像、合成缓冲区、16 位 PNG、Radiance HDR 和 OpenEXR |
| `src/post.rs` | 色调曲线之前的曝光与泛光（仅 Beauty） |
| `src/machine.rs` | 命令行内部模块：`info`、`benchmark`、`autotune` 和 `parity` |
| `src/output.rs` | 非公开模块，在写入完成后将 PNG、报告与 WAV 重命名为指定的文件名 |
| `src/scenes/` | 可直接运行的内置场景（`sunset_pole_clouds`、`snow_shore_macro`） |
| `examples/cloth_drape.rs` | 让四种布料落到球上，输出耗时与状态哈希，并写出 OBJ 网格 |
| `examples/thread_curtain.rs` | 把五种纤维吹向一个球，输出耗时与状态哈希，并渲染为 Beauty 和 Clay |
| `examples/typhoon_leaves.rs` | 让三种叶子飞过柱子，输出耗时与状态哈希，并渲染为 Beauty 和 Clay |
| `examples/shishi_odoshi.rs` | 向竹筒注水直到它倾倒并敲击石头，输出敲击、耗时与哈希，并用同一次模拟的结果合成敲击声写成 WAV，把竹筒倒水的画面渲染为 Beauty 和 Clay |
| `examples/skin_fingers.rs` | 在侧光下将四根不同肤色的手指渲染为 Beauty 和 Clay |
| `examples/shower_film.rs` | 把水、黏液和洗发水浇到皮肤上，输出耗时与状态哈希，并渲染为 Beauty 和 Clay |
| `examples/gpu_particles.rs` | 分别在 CPU 和 GPU 上推进粒子，输出耗时与状态哈希，结果不同则失败 |
| `examples/render_stages.rs` | 把同一个场景分七个阶段绘制，从距离场到 Beauty |
| `examples/open_water.rs` | 用 `HeightMap` 把 `WaveField` 画到地平线 |
| `examples/open_sea.rs` | 用 `HeightMap` 把 `Sea` 画到地平线 |
| `examples/clear_water.rs` | 绘制起伏清水下的岩石与木桩，以及水底的光斑 |
| `examples/rock_pool.rs` | 绘制冲进岩石潮池的海浪，包括飞沫、泡沫、气泡和湿润的岩石，并输出诊断视图 |
| `examples/ground_cloud.rs` | 绘制铺在地面、环绕物体的云 |
| `examples/powder_slope.rs` | 让颗粒云沿斜坡流下并绘制 |
| `examples/rolling_rocks.rs` | 让岩石滚下斜坡并渲染 Beauty 与 Clay |
| `examples/motion_blur.rs` | 比较几种运动模糊方法 |
| `examples/horizon_haze.rs` | 比较地平线处的两种雾气 |
| `examples/boulder_field.rs` | 用两层树渲染 44,000 个岩石实例 |
| `examples/smooth_cloth.rs` | 渲染垂落的布，对比有无细分 |
| `examples/lather.rs` | 绘制沿瓷砖墙滑落的泡沫或单个肥皂泡 |
| `examples/moving_shapes.rs` | 写出两帧及其精确运动，并附带待检出的错位图案 |
| `examples/figure_data.rs` | 用公开 API 计算插图所需的曲线、等值线和网格，并写成 JSON |
| `examples/water_balloon.rs` | 两个水气球砸向瓷砖地面，输出 Beauty 与 Clay |
| `examples/garden_slug.rs` | 蛞蝓爬过湿石头并留下痕迹 |
| `examples/liquid_threads.rs` | 水从玻璃棒滴落，黏液拉丝 |
| `examples/twisted_rope.rs` | 搭在棒上的 19 股捻绳，或测量接触的开销 |
| `examples/autumn_leaves.rs` | 叶子堆积并在低垂的太阳前飘落 |
| `examples/lens_and_light.rs` | 薄透镜、色调曲线、泛光和超过 8 位的文件 |
| `examples/surface_gallery.rs` | 用球体和样板绘制 `surface` 的程序化表面预设 |
| `examples/saved_states.rs` | 按帧保存模拟状态并从文件渲染 |
| `examples/impact_take.rs` | 把两个方块的碰撞按步保存到文件，并以任意顺序绘制 |
| `examples/kernel_bench.rs` | 对每种模拟的一步计时并对结果取哈希 |
| `scripts/farm.py` | 把序列拆成多台机器的任务 |
| `scripts/pgo.py` | 检查输出字节一致的 PGO 构建 |
| `scripts/review_sheet.py` | 离线评审用的联系表和裁剪图 |
| `scripts/release_check.py` | 发布前自动检查 |
| `scripts/qa_diagnostics.py` | OpenCV（`cv2`）定量质检与诊断图生成工具 |
| `scripts/bench.py` | 渲染性能测试，并逐字节检查不同运行次数、线程数和构建之间的可复现性 |
| `docs/figures/build.py` | 重新绘制 README 和本指南的图版与七个阶段的画面 |
| `tests/`, `scripts/test_*.py` | Rust 集成测试、OpenCV 与性能测试脚本的回归测试 |

### 核心不变量

1. **C1 · 几何**　每个采样点只求交一次。`SceneFrame::trace_samples` 接收同一行中连续的采样点（启用快门时为相邻像素的同一编号采样点），默认调用 `SceneFrame::trace_batch`，后者对每个采样点调用 `SceneFrame::trace_primary`。命中与否及其结果由 `SceneFrame::shade_sample`（默认是 `SceneFrame::shade_pair`）共享。单次采样使用像素中心，4 次采样使用 2×2 网格，其余采样数使用以 2 和 3 为底的确定性 Halton 序列。
2. **C2 · Clay**　`clay_to_u8` 在抖动和量化后写入 `[v, v, v]`，确保每个像素都满足 `R == G == B`。
3. **C3 · 时间轴**　`TimelineSchedule::is_clay_frame` 每帧选择一个完整通道，切换时不混合。
4. **C4 · 高光**　`tonemap_agx` 在 sRGB 编码前平滑压缩高光，`triangular_dither` 减少渐变色带。
5. **C5 · 音频**　通过两遍确定性计算对 48 kHz 24-bit 立体声 PCM 进行归一化。CLI 使用恒定内存逐步生成环境音。`audio::ring` 返回完整的单声道缓冲区。RMS 目标为 `-17.0 dBFS`，峰值上限为 `-3.0 dBFS`。峰值上限优先，因此内置的 30 秒音频 RMS 约为 `-20 dBFS`。
6. **C6 · 可移植的比特。** 正弦、指数和幂函数一律使用 `math::portable`，不要使用 `f32` 和 `f64` 的方法。这些方法会调用 C 数学库，其舍入因系统和处理器而异。仅就 glibc 2.41 而言，在支持 FMA 的处理器上，`sinf`、`cosf` 和 `expf` 就有共 36 个输入返回不同的比特。`cargo clippy` 会拒绝测试以外的此类调用，也会拒绝 glam 中调用同一数学库或在 ARM64 上舍入不同的方法，例如 `Quat::from_rotation_z` 和 `Quat::normalize`。对于 `0.0` 和 `-0.0`，`f32::min` 和 `f32::max` 可能返回其中任意一个。分别强制返回其中一种的两个测试构建通过了全部测试，图像和声音也完全一致。
7. **C7 · 瞬间。** 使用快门时，采样的瞬间由采样编号决定，与线程和调用顺序无关。

## 6. AI 工作流与多智能体编排经验

修改本仓库的智能体请从 [AGENTS.md](../AGENTS.md) 和[智能体工作流程](agent-workflow.md)（均为英文）开始。[14 个复现用提示词](../prompts/recipes.zh-CN.md)为每个镜头配有 Rust 示例和目视检查的关键时刻，例如水滴脱离的一帧。

只需*使用* symplect3d 的智能体可以安装 [`skills/symplect3d/SKILL.md`](../skills/symplect3d/SKILL.md) 中的技能。它涵盖渲染成对图像、排查 QA 失败以及用场景 API 构建镜头。

```bash
npx skills add tuzuminami/symplect3d
```

### 6.1 分层多智能体编排

由上层编排器（如 Grok Bot、Muse、Dot、Antigravity 或 MuseWonder）管理创意要求、输出路径、CPU 预算和验收标准。为 Codex 和 Claude Code 等编码智能体分配范围明确的实现与交叉评审任务。要求各方返回命令、帧号、报告和图像，便于其他评审者复现。

### 6.2 结合 OpenCV 进行视觉评审

向 Claude Opus 5.6 等多模态评审模型提供原始图像对、三张诊断图，以及电线连接处和水岸交界处的原尺寸裁剪图。若两个通道同时漏掉交点，几何偏差仍会是 0 px，但画面中可能出现露出天空的缝隙。遇到共同缺陷时请检查命中缓冲区。动态画面还可借助额外的深度图或光流定位闪烁。[`scripts/review_sheet.py`](../scripts/review_sheet.py) 只根据 PNG 就能生成这类评审用的联系表和裁剪图。

### 6.3 分阶段质检与迭代

- 在开始 900 帧 4K 渲染前，先以 640×360 或 960×540 检查第 0、270、450、780 帧以及每次切换前后的画面。
- 在共享主机上设置 `CARGO_BUILD_JOBS=2` 与 `RAYON_NUM_THREADS=2`。每个任务使用独立输出目录，Linux 上可用 `flock` 串行执行高负载渲染。
- 在相同设置下对比 `geometry_hash`。它只记录每个像素首次采样的表面 ID 和深度，在这两个场景中深度按 0.1 mm 取整。哈希一致只能验证这部分数据。
- 运行 `cargo test --test render serial_and_rayon`，将 1、2、4 个 Rayon 线程的渲染和粒子更新结果与串行结果对比，检查两个通道的 RGB 缓冲区、表面 ID、取整前的深度以及粒子的位置和速度是否逐位一致。布料、多层布料、线绳、皮肤、叶子、液膜和惊鹿分别用 `cargo test --test cloth`、`cargo test --test layered_cloth`、`cargo test --test strand`、`cargo test --test subsurface`、`cargo test --test leaf`、`cargo test --test film` 和 `cargo test --test shishi_odoshi` 做同样的检查。
- 运行 `cargo test --features wgpu --test gpu`，在本机的每个适配器上检查 GPU 内核与 CPU 的结果是否逐位一致。没有适配器时会跳过这些测试；设置 `SYMPLECT3D_REQUIRE_GPU=1` 后则会失败。`--test gpu_render` 以同样方式检查 GPU 渲染与 CPU 的差距是否在 `ParityReport` 的限度内。
- 收到 `NEEDS_FIX` 时，定位具体帧，补充回归测试并重新渲染。检查报告与原尺寸裁剪图后再标记 `PASS`。

### 6.4 纹理与外部素材

[画面制作技巧：先形体，后表面](craft-tips.zh-CN.md)介绍程序化纹理与图像生成纹理、外部素材的查找途径以及使用前的检查方法。形体、颜色、着色器和光照优先；没有纹理时形体是否成立，用 Clay 通道检查。

该页面中的“公有领域贡献声明”指 [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/)。它在法律允许的范围内放弃著作权及相关权利，但不放弃商标权和专利权，也不会替您取得第三方权利的许可。请逐一确认每个素材的许可证，将外部文件放在仓库之外，并记录来源。

## 7. 路线图

- **v0.1.0** 发布了 CPU 渲染器、物理场、两个场景、音频、时间轴 CLI、OpenCV 诊断和三语文档。
- **v0.2.0** 为库增加了清水中的折射光、海浪、烟和云、空气流动、刚体、运动模糊、三角网格与大量放置、泡沫和画面上的运动，并附带各自的示例。
- **v0.3.0** 增加了水气球、蛞蝓、液滴与拉丝、绳索、相互接触的树叶、支持环境贴图的路径追踪器、分层材质、自适应采样、降噪、HDR 输出、机器可读的命令行和多机渲染。Beauty 的光照也有变化（[CHANGELOG](../CHANGELOG.md)）。
- **v0.4.0** 增加了水冲击岩石处的飞沫、泡沫、气泡和湿润岩面、运动的身体无法穿透的多层布料、指向前一帧的运动和背景运动及有效性掩码、balanced 音频配置、碰撞过程的保存、智能体技能，以及启用 `adult-motion` 时的成人虚拟形象次级运动。默认的图像和声音与 v0.3.0 逐字节一致。
- **v0.5.0** 增加了启用 `wgpu` 时内置场景的 GPU 预览与比对、可用 `verify` 核对的渲染证明、飘落与堆积的雪、清澈的海水、湿润的岩石、两种近距离环境音、程序化步态与表面，以及制作技巧。CPU 的默认输出与 v0.4.0 逐字节一致。
- **进行中：** 不改变任何比特的加速（[#1](https://github.com/tuzuminami/symplect3d/issues/1)）。
- **后续考虑：** 以流体方式求解的破碎浪。以上仅为方向，没有时间表。

## 致谢

- **移植的代码与数据。** `soft_tissue`（特性 `adult-motion`）是 mino-minomushi（るー，`@ru__ru__ru__ru`）的 [NatuPy](https://github.com/mino-minomushi/NatuPy)（MIT）的 Rust 移植。正弦、余弦、指数和幂函数遵循 [Arm Optimized Routines](https://github.com/ARM-software/optimized-routines)（MIT）。
- **仅借鉴设计思路，未包含任何代码或素材。** Yong Su 的 [Intertidal](https://github.com/jeantimex/Intertidal)（MIT）、Nullframe, Inc. 的 [Physika](https://github.com/voyager-so/physika)（MIT OR Apache-2.0），以及 Jingyu Zhou、Chenyang Zhou、Junjie Cao、Miles Macklin、Anka He Chen 的 [NeDO](https://github.com/zhojyu/nedo)（Apache-2.0）。
- **社区验证。** `@kininarunote34`（きになるノート LAB）在 Linux 的 Ryzen 9 5950X（32 线程）上做了验证，并对 `--motion` 和 `audio` 提出了反馈。`@proxyhikaru` 在 Windows 11 的 Core i7-13620H 上验证了纯 CPU 渲染和自定义场景。JukaStudio 使用 Rust 1.85.1 仅在 CPU 上验证了 v0.3.0：Linux（4 线程）和搭载 Ryzen 7 9700X 的 Windows（16 线程），并与 Blender 4.5.9 LTS 的 Cycles（CPU）做了对比（[#132](https://github.com/tuzuminami/symplect3d/issues/132)）。
- **AI 工作流。** 本项目的开发有 Codex Astra、Claude Opus 5.6、Claude Sonnet 5.6 和 Gemini 4 Neon 参与。

固定的提交和许可证见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。

## 参与贡献

欢迎任何人提交 Issue 和 Pull Request，也欢迎借助 AI 完成的贡献。提交前需要运行的检查见 [CONTRIBUTING.md](../CONTRIBUTING.md)。

## 许可证

MIT License — 详见 [LICENSE](../LICENSE)。
