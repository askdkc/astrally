<h1 align="center">symplect3d</h1>

<p align="center"><i>Mathematics as Truth. Motion as Art.</i></p>

<p align="center"><a href="#cover-film"><picture>
  <source type="image/webp" srcset="docs/images/cover-film.webp">
  <img src="docs/images/cover-film.jpg" width="100%" alt="海浪拍打着黑色闪光的岩石海岸。">
</picture></a></p>

<h3 align="center"><a href="#cover-film">▶ 观看封面影片（15秒，带声音）</a></h3>

<a id="cover-film"></a>

https://github.com/user-attachments/assets/f676bf66-6932-4edc-9169-6775276110dd

<p align="center"><sub>封面影片：同一片岩石海岸，以 Beauty 与 Clay 两种方式描绘。</sub></p>

<h3 align="center">没有 NVIDIA GPU 也能享受的 3D</h3>

<p align="center">symplect3d 只凭公式绘制画面和影像，用普通的 CPU 就能运行。<br>每次绘制都会得到一对图：完成的画面，以及它下面像黏土模型一样的形体。</p>

<p align="center"><a href="README.md">English</a> · <a href="README.ja.md">日本語</a> · <b>简体中文</b><br><br>
<a href="https://github.com/tuzuminami/symplect3d/actions/workflows/checks.yml"><img src="https://github.com/tuzuminami/symplect3d/actions/workflows/checks.yml/badge.svg" alt="Checks"></a></p>

**第一次来？** 请继续往下读，或直接前往[绘制第一张图](#绘制第一张图)。<br>**想了解细节？** 请看[详细指南](docs/guide.zh-CN.md)，其中有全部命令、公式与代码的对应关系以及实测数据。

## 仅用引擎，还是加上可选模型与外部 CC0 素材

您可以决定哪些内容进入自己的项目。默认只有引擎本身。

| 选择 | 增加的内容 | 许可证 |
| --- | --- | --- |
| [仅引擎](#1-仅引擎默认)（默认） | Rust 引擎 | MIT；Cargo 依赖库采用各自的宽松许可证 |
| [引擎加可选功能](#2-引擎加可选功能) | `--features wgpu`、`--features adult-motion` | MIT（`wgpu` 带来宽松许可的 Cargo 依赖库，`adult-motion` 需附 NatuPy 声明） |
| [外部 CC0 素材](#3-保存在-symplect3d-之外的-cc0-素材) | 您自行下载的文件 | CC0 1.0（各自作者） |

### 1. 仅引擎（默认）

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
cargo build --release
```

作为库使用时，请在您自己的项目中运行下面的命令。symplect3d 没有发布到 crates.io，因此 Cargo 从 Git 标签获取。

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0
```

默认构建只直接依赖 `crc32fast`、`glam`、`png`、`rayon` 四个库，并且不启用 `wgpu` 和 `adult-motion`。symplect3d 不附带任何 3D 网格文件、图像纹理或动作文件。自有代码为 MIT，移植自 Arm Optimized Routines 的部分同样是 MIT（[声明](LICENSES/Arm-MIT.txt)）。直接和间接依赖库声明的是 MIT、Apache-2.0、Zlib 或 0BSD 条款，清单见 [LICENSES/dependencies.txt](LICENSES/dependencies.txt)。

您可以在克隆下来的目录中自行核对（需要 Python 3.10 或更高版本）：

```bash
python3 scripts/check_provenance.py --check        # 源码文件与第三方声明（离线）
python3 scripts/check_provenance.py --check-deps   # Cargo 依赖库声明的许可证
cargo tree --depth 1 --edges normal                # 默认构建的直接依赖
```

### 2. 引擎加可选功能

两个特性默认都关闭，需要分别选择：

```bash
cargo build --release --features wgpu           # GPU 预览与比对
cargo build --release --features adult-motion   # 次级运动
```

`wgpu` 会加入 `wgpu` 和 `pollster` 两个 crate 及其依赖，运行时需要支持 Metal、Vulkan 或 DirectX 12 的 GPU。新增依赖库的宽松许可条款列在 [LICENSES/dependencies.txt](LICENSES/dependencies.txt) 中，其中包括 Apache-2.0、ISC、Unicode-3.0，以及一个 crate 采用的 CC0-1.0。详见 [GPU 验证指南](docs/gpu-verification.zh-CN.md)。

**▶ 在浏览器中用 NVIDIA GPU 试用：**[Google Colab 分步指南](examples/colab/README.zh-CN.md)面向第一次使用 Colab 的读者。

在您自己的项目中使用次级运动：

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0 --features adult-motion
```

这会增加 `symplect3d::soft_tissue`，仅限用于已明确确认为成年人的虚拟形象。它移植自 `mino-minomushi` 的 [NatuPy](https://github.com/mino-minomushi/NatuPy) 中的 `400_bra`，采用 MIT 许可证，Copyright (c) 2026 るー (`@ru__ru__ru__ru`)；完整声明见 [LICENSES/NatuPy-MIT.txt](LICENSES/NatuPy-MIT.txt)。不附带第三方的验证用 CSV。无论哪种选择，系数文件 `src/soft_tissue/400_bra.bin` 都包含在您下载的源码中，但只有启用该 feature 时才会编译进程序。

### 3. 保存在 symplect3d 之外的 CC0 素材

`symplect3d` 的 crate 和仓库中没有任何外部 3D 素材，这里的命令也不会下载它们。只需要引擎的用户不会拿到这些素材。

在本仓库之外制作的展示影片可以使用例如 Human Base Meshes bundle v1.4.1 的网格。它由 Blender 社区和 Blender Studio 提供（其中写实网格署名作者为 Dan Ulrich），采用 [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/)。如需使用同一个压缩包，请下载到克隆目录之外的文件夹，并在打开前先校验：

```bash
mkdir ../human-base-meshes && cd ../human-base-meshes
curl -LO https://download.blender.org/demo/asset-bundles/human-base-meshes/human-base-meshes-bundle-v1.4.1.zip
shasum -a 256 human-base-meshes-bundle-v1.4.1.zip   # Linux 上用 sha256sum
```

结果应为 `811f43accbb31a88266d932f8f5563b2d13586fca0ba2693aad1f5fe582b3515`。该值由本项目于 2026-12-30 根据官方下载文件计算，并非 Blender 公布的校验值。`.blend` 文件内的说明将所提供的素材置于 CC0 之下。同一文件中还有一段文字，称“Rain Rig”采用 CC BY 4.0（Blender Foundation，cloud.blender.org），使用前请两段都阅读。请在作品中注明 CC0 1.0 和作者。

symplect3d 不能读取 `.blend` 文件：由您自己的代码把顶点和三角形数组传给 `mesh::TriangleMesh`。它不需要任何 Blender 插件（包括 GPL 插件）。

## 按目的挑选第一条命令

在克隆下来的仓库目录中运行（[获取方法](#绘制第一张图)）。图像写入 `out/`。

| 想做什么 | 命令 |
| --- | --- |
| 分阶段查看一张画面是怎样完成的 | `cargo run --release --example render_stages` |
| 把内置场景绘制成 Beauty 和 Clay | `cargo run --release -- render --scene pole --samples 4 --out out/pole` |
| 观看水气球破裂 | `cargo run --release --example water_balloon -- --scene burst 960 540 4 out/balloon` |
| 观看蛞蝓和它留下的痕迹 | `cargo run --release --example garden_slug -- 1 960 540 4 out/slug` |
| 试用镜头景深、泛光和 HDR 文件 | `cargo run --release --example lens_and_light` |
| 了解在自己的电脑上渲染需要多长时间 | `cargo run --release -- benchmark` |

## 一次计算，两张画面

<p><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/versus.jpg">
  <img src="docs/images/versus.webp" width="100%" alt="岩石海岸。一条分界线扫过画面，左侧是完成的画面，右侧是同一帧的灰色黏土效果。">
</picture></p>

左边是完成的画面 **Beauty**，右边是同一瞬间去掉颜色与质感的 **Clay**。引擎只计算一次“哪里能看到什么”，再把结果用两种方式上色，因此两者的轮廓绝不会错开。画面看起来不对劲时，看一眼 Clay 就知道问题出在形体还是上色。

## 水、冰、雪、岩石

<p align="center">
  <img src="docs/images/gallery/11-waterfall.jpg" width="98.5%" alt="木座上的庭园模型般的小瀑布，流过长满青苔的岩石。">
  <img src="docs/images/gallery/04-shampoo.jpg" width="49%" alt="沿绿色瓷砖流下的洗发水泡沫与水滴。">
  <img src="docs/images/gallery/05-rocks.jpg" width="49%" alt="巨石扬起尘土，滚下碎石斜坡。">
  <img src="docs/images/gallery/02-coast.jpg" width="32.3%" alt="厚重云层下矗立着海蚀柱的海岸。">
  <img src="docs/images/gallery/03-tropical.jpg" width="32.3%" alt="清澈浅滩下可见白沙与海星。">
  <img src="docs/images/gallery/07-glacier.jpg" width="32.3%" alt="冰块从冰川前缘崩落入海。">
  <img src="docs/images/gallery/06-avalanche.jpg" width="49%" alt="在树林间奔涌的粉雪雪崩。">
  <img src="docs/images/gallery/01-shoreline.jpg" width="49%" alt="浪沫在湿沙上画出蕾丝般的花纹。">
  <br><sub>瀑布 · 泡沫与水滴 · 滚落的岩石 · 海岸 · 清澈浅滩 · 冰川 · 雪崩 · 岸边</sub>
</p>

以 symplect3d 为基础制作的 8 个示例。绘制、判断可见物体、写出文件和检查由引擎完成；而质感与运动大多是为各个示例单独编写的，**这些源代码不在本仓库中**。

浏览 [10 张静帧与留存的请求文](prompts/README.zh-CN.md)，或试试 [14 个可直接复制的复现用提示词](prompts/recipes.zh-CN.md)，包括水气球破裂、庭园蛞蝓和[雨中木甲板上的蛞蝓](prompts/recipes.zh-CN.md#雨中木甲板上的蛞蝓)。

## 一张画面是怎样完成的

<p><picture>
  <source media="(max-width: 600px)" srcset="docs/images/stages-narrow.jpg">
  <img src="docs/images/stages.jpg" width="100%" alt="水中石环的画面被纵向分为七条，从左到右依次为距离、步数、深度、法线、Clay、光和 Beauty。">
</picture></p>

把立在水中的石环按制作的七个阶段切开。这个场景全部在本仓库中，[一条命令](#绘制第一张图)就能画出全部七张。

1. **距离** — 空间中的每个点都知道离最近的表面有多远。
2. **步数** — 视线按这个距离前进，反复进行，直到碰到物体。越亮表示步数越多。
3. **深度** — 视线碰到物体之前走过的长度。
4. **法线** — 用颜色表示表面朝向哪里。
5. **Clay** — 只用灰色的光照出形体本身。
6. **光** — 加入材质、太阳、天空和阴影。过亮的部分此时仍被截成白色。
7. **Beauty** — 把亮度平滑地收进屏幕能显示的范围，画面完成。

画面与运动由项目所有者和 AI 智能体想象并构建而成。据所有者说明，最初的请求交给了 GrokBot，由 Codex 的 GPT-6.3-Astra 负责实现；随后 Astra 与 Claude Opus 很快把它改写成适合 GrokBot 虚拟机环境的内容，实现工作由此推进。详情见[最初的请求文](prompts/origin/README.zh-CN.md)。

## 用本仓库就能画出的图

与上面的 8 件作例不同，**这里的每一张图都可以用本仓库里的示例画出来**。请在[绘制第一张图](#绘制第一张图)中取得的文件夹里运行命令，图片会生成在指定的 `out/` 目录下。

### 延伸到地平线的海

<p><img src="docs/images/examples/open-sea.jpg" width="100%" alt="一直延伸到地平线的蓝色大海。右侧远处天空明亮，波浪反射着这片光。"></p>

大小不同的波叠加成海面。远处的像素里看不出的细小波纹会被省去，画面因此不会闪烁。

```bash
cargo run --release --example open_sea -- 1 1280 720 8 out/open_sea
```

### 清澈的浅滩

<p align="center">
  <img src="docs/images/examples/clear-water.jpg" width="100%" alt="从上方看到的清澈浅滩。红白相间的木桩在水面处看起来弯折，沙底上晃动着网状的光，还有岩石和沙岸。">
  <img src="docs/images/examples/clear-water-clay.jpg" width="49%" alt="同一片浅滩的 Clay。水面是不透明的灰色，只能看到波浪的起伏。">
  <img src="docs/images/examples/clear-water-below.jpg" width="49%" alt="水下的 Clay：用灰色画出水中的木桩、岩石和底部的光纹。">
</p>

光线和视线进入水中时会弯折，水底因此出现网状的光。左下是水面本身的 Clay，右下是透过水面所见之物的 Clay。

```bash
cargo run --release --example clear_water -- 1280 720 16 out/clear_water
```

### 贴地的云

<p><img src="docs/images/examples/ground-cloud.jpg" width="100%" alt="低低的白云中立着橙色圆环、灰色柱子和蓝色圆球。"></p>

云用细密网格中存放的浓度来表示。物体在云上投下影子，云又在地面上投下影子。

```bash
cargo run --release --example ground_cloud -- 1280 720 8 out/ground_cloud
```

### 滚下斜坡的岩石

<p><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/examples/rolling-rocks.jpg">
  <img src="docs/images/examples/rolling-rocks.webp" width="100%" alt="大小不一的岩石沿土坡滚落的短动画。">
</picture></p>

大小不同的岩石一边碰撞一边滚动，最后停下来。上面的命令画出其中一帧。

```bash
cargo run --release --example rolling_rocks -- 120 120 1 1280 720 out/rolling_rocks
```

### 布满巨石的山坡

<p><img src="docs/images/examples/boulder-field.jpg" width="100%" alt="宽阔的山坡上布满大小不一的灰色和棕色巨石，向地平线方向逐渐隐入薄雾。"></p>

少数几种岩石形状被放置了数万次。每条视线最先碰到的三角形，由层层嵌套的包围盒树查找。

```bash
cargo run --release --example boulder_field -- 1280 720 16 out/boulder_field
```

### 瓷砖墙上的泡沫

<p><img src="docs/images/examples/lather.jpg" width="100%" alt="青绿色瓷砖墙上，由无数小气泡组成的几团白色泡沫和水珠。"></p>

每个气泡各自运动，整团泡沫沿墙面下滑。膜上的颜色来自光的干涉。

```bash
cargo run --release --example lather -- 1 1280 720 16 out/lather
```

### 运动模糊

<p><img src="docs/images/examples/motion-blur.jpg" width="100%" alt="四格对比图。左上没有模糊，右上是颗粒状模糊，左下的圆点分成几个重影，右下是平滑的模糊。"></p>

从左上起依次是：没有模糊、每条光线取随机时刻、按采样决定时刻（4 次采样和 16 次采样）。引擎的 `--shutter` 采用下排的方法：没有颗粒感，但高速物体会分成与采样数相同的重影。

```bash
cargo run --release --example motion_blur -- out/motion_blur
```

### 惊鹿

<p><img src="docs/images/examples/shishi-odoshi.jpg" width="100%" alt="草地上的惊鹿：水注入竹筒，旁边有石钵和石头。"></p>

命令画出出水最急的一帧，同时把敲击声写成 WAV 文件。

```bash
cargo run --release --example shishi_odoshi -- 20 1280 720 4 out/shishi_odoshi
```

## 画面背后的思路

这里没有公式。图中的曲线和形状都来自引擎实际计算的结果。公式与代码在各自的链接中。

### 用圆来行走

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/march-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/march-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/march-dark.svg">
  <img src="docs/images/plates/march-light.svg" width="100%" alt="从侧面看同一只眼睛发出的两条光线。沿光线排列的圆表示可以安全前进的距离。一条光线逐步缩短步长并击中岩石，另一条从横杆下方穿过，没有击中任何物体。">
</picture></p>

圆表示“里面确定什么都没有”的范围。走到圆的边缘，再问一次，如此反复，就能到达表面而不会穿过它。<br>[阅读公式 →](docs/guide.zh-CN.md#42-距离场与球体追踪)

### 互相融合的形状

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/union-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/union-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/union-dark.svg">
  <img src="docs/images/plates/union-light.svg" width="100%" alt="用三种 k 值连接两个圆。k 为 0 时两圆分开，0.5 时出现细颈，1.0 时融为一体。虚线是原来的圆。">
</picture></p>

让两个形状靠近，它们会像水滴一样连在一起。有多容易相连，由一个数字决定。<br>[阅读公式 →](docs/guide.zh-CN.md#43-平滑并集)

### 从噪声到云

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/clouds-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/clouds-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/clouds-dark.svg">
  <img src="docs/images/plates/clouds-light.svg" width="100%" alt="从噪声到云的四个步骤：原始噪声、在云层上下边缘淡出、只保留超过阈值的部分、再用更细的噪声侵蚀边缘。">
</picture></p>

从随机的浓淡开始，只留下浓的部分，再用更细的浓淡侵蚀边缘。剩下的看起来就是云。<br>[阅读公式 →](docs/guide.zh-CN.md#45-噪声与云)

### 用加法得到的海

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/waves-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/waves-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/waves-dark.svg">
  <img src="docs/images/plates/waves-light.svg" width="100%" alt="长涌浪、斜向交叉的短涌浪和细小波纹相加，形成一个水面。泡沫出现在波峰附近。">
</picture></p>

一道长涌浪、一道斜向交叉的短涌浪，再加上细小的波纹。三者相加就是水面。<br>[阅读公式 →](docs/guide.zh-CN.md#46-波的叠加)

### 不会失控的运动

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/phase-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/phase-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/phase-dark.svg">
  <img src="docs/images/plates/phase-light.svg" width="100%" alt="以位置和速度为坐标绘制的振动物体。显式欧拉法向外螺旋扩散，60 步后能量约增至 10 倍。本引擎的半隐式方法保持在闭合轨道上，能量只有小幅波动。">
</picture></p>

计算机用很小的步长计算运动，微小的误差会不断累积。如果用旧的速度移动，摆动的重物会不断获得能量；先更新速度再移动，它就会一直正常摆动。后一类方法称为“辛”（symplectic）方法，symplect3d 的名字也与这个词相呼应。蓝色的环是本引擎移动粒子的方式，橙色的螺旋是仅供比较的旧速度方法。<br>[阅读公式 →](docs/guide.zh-CN.md#47-积分方法与名称)

### 布是一张线网

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/cloth-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/cloth-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/cloth-dark.svg">
  <img src="docs/images/plates/cloth-light.svg" width="100%" alt="一块亚麻布落在球上的三个瞬间：展平、沿球面弯折、形成褶皱垂下。">
</picture></p>

让网落下一点，把每根线拉回原来的长度，如此反复，褶皱就会自然出现。<br>[阅读公式 →](docs/guide.zh-CN.md#48-布料与线绳)

### 听得见的惊鹿

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/shishi-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/shishi-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/shishi-dark.svg">
  <img src="docs/images/plates/shishi-light.svg" width="100%" alt="竹筒注满水、倾倒、回落并敲击石头。下方是 28 秒内的倾角变化和每次敲击的声音，均来自同一次模拟。">
</picture></p>

惊鹿是日本庭园中的竹筒装置：竹筒注满水后倾倒，再落回来敲击石头。倾角与声音来自同一次计算，因此竹筒碰到石头的瞬间就会发出声音。<br>[阅读公式 →](docs/guide.zh-CN.md#410-惊鹿)

### 从场景到影像

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/pipeline-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/pipeline-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/pipeline-dark.svg">
  <img src="docs/images/plates/pipeline-light.svg" width="100%" alt="从场景（Scene）到场（Fields）再到一次求交（One hit），随后分为 Beauty 与 Clay，在质检（QA）处汇合，最后输出影像（Film）。每一站都标有源文件名。">
</picture></p>

场景用公式描述。沿着视线只计算一次能看到什么，再据此绘制 Beauty 与 Clay，对照检查两张图，最后把各帧连成影像。

详细指南中还有[软阴影](docs/guide.zh-CN.md#44-软阴影)、[皮肤下扩散的光](docs/guide.zh-CN.md#49-次表面散射)、[色调曲线](docs/guide.zh-CN.md#411-色调曲线)和[抖动](docs/guide.zh-CN.md#412-抖动)的插图。

## 绘制第一张图

**需要准备** — [Rust](https://rustup.rs/) 1.85 或更高版本（包括安装程序提示的 C 链接器）和 [Git](https://git-scm.com/)。不需要独立显卡。<br>
**命令** — 在终端中输入以下三行。首次运行时还会下载并构建所需的库。

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
cargo run --release --example render_stages
```

**得到的图像** — `out/render_stages/` 中会出现七张图。下面是 `7_beauty.png` 和 `5_clay.png`。最后显示的文字是检查结果，`"pass": true` 表示两张图的形体一致。

<p align="center">
  <img src="docs/images/stage-beauty.jpg" width="49%" alt="粉色晚霞下，立在平静水面中的石环。">
  <img src="docs/images/stage-clay.jpg" width="49%" alt="只用灰色绘制的同一个石环。">
</p>

接下来，试试两个内置场景之一：立着电线杆的傍晚天空。

```bash
cargo run --release -- render --scene pole --samples 4 --out out/pole
```

`out/pole/` 中会生成 Beauty 和 Clay 图像。改用 `--scene shore` 则是雪中的海岸。影像、声音和检查方法请接着看[详细指南](docs/guide.zh-CN.md#3-安装与快速开始)。

### 0.5.0 版新增内容

- **GPU 预览** — 启用 cargo 特性 `wgpu` 的构建可以用 GPU 绘制两个内置场景（`render --gpu`），并与 CPU 的画面做比较（`parity`）。基准仍然是 CPU，详见 [GPU 验证指南](docs/gpu-verification.zh-CN.md)。如需在 NVIDIA GPU 上运行，请参照 [Google Colab 指南](examples/colab/README.zh-CN.md)。
- **渲染证明** — `render --proof` 记录设置、构建信息和每个输出的 SHA-256，`verify` 会重新渲染并逐位比对。
- **雪、海水与湿润岩石** — `snow::Snowfall` 与 `SnowCover`、两种清澈海水颜色、湿润材质和干燥石灰岩，可用于您自己的场景。
- **近距离声音** — `audio --profile asmr-snow` 和 `asmr-surf` 合成落雪与岩岸波浪的安静环境音。
- **步态与表面** — `gait::Gait` 给出合成的步行与慢跑运动，`surface::Surface` 给出混凝土、石材、积雪、灰泥和织物的程序化表面。
- **指南** — 新增[制作技巧](docs/craft-tips.zh-CN.md)和[着装柔体镜头制作技巧](prompts/dressed-softbody-tips.zh-CN.md)。

CPU 默认生成的图像和声音与 0.4.0 逐字节相同。在本次发布所用的 Mac 上，默认构建的 1078 项 Rust 测试通过（另有 11 项 ignored），242 项 Python 测试通过（[实测数据](docs/guide.zh-CN.md#macos-实测--2026-12-31-jst)）。全部改动及其限制见[更新日志](CHANGELOG.md)（英文）。

## 项目所有者的作品

所有者创作的 8 幅作品。**它们都不是内置场景的输出**，内置场景要简单得多。雪中海岸与傍晚天空由所有者用自制的专用渲染器创作。彩色画面与灰色画面分别取自不同的帧。

<p align="center">
  <img src="docs/images/work-winter-shore.jpg" width="98.5%" alt="群山之下，海浪涌向积雪的沙滩。">
  <img src="docs/images/work-snow-edge.jpg" width="49%" alt="低斜的阳光中，湿沙上正在融化的雪缘。">
  <img src="docs/images/work-evening.jpg" width="49%" alt="橙色与紫色云层前的电线杆和电线。">
  <img src="docs/images/work-winter-shore-clay.jpg" width="32.3%" alt="雪中海岸的灰色 Clay。">
  <img src="docs/images/work-snow-edge-clay.jpg" width="32.3%" alt="雪缘的灰色 Clay。">
  <img src="docs/images/work-evening-clay.jpg" width="32.3%" alt="电线杆与云的灰色 Clay。">
</p>

<p align="center">
  <img src="docs/images/work-breaker.jpg" width="49%" alt="海浪在湿黑的岩石上溅起水花。">
  <img src="docs/images/work-breaker-clay.jpg" width="49%" alt="同一帧水花与岩石的灰色 Clay。">
</p>

拍打岩石的海浪，同一帧的 Beauty 与 Clay。所有者的作品（用 GrokBot 制作，请求文没有保留下来）。

## 目前还做不到的事

- **破碎的浪** — 海面是用公式驱动的一个曲面，本身不会产生破碎的浪。在自己的场景中，可以用 `shore::Whitewater` 在水冲击岩石处加上飞沫和泡沫；`rock_pool` 示例做了演示，但其中的波浪由公式驱动，不是流体求解。
- **水的流动** — 流体计算只涉及箱内空气的流动，以及被它带动的颗粒。不求解会流动、飞溅的水。`liquid_threads` 示例只处理液滴和细液丝。
- **碎裂的岩石** — 刚体计算只做到岩石滚动和碰撞。岩石不会开裂或崩塌，让堆叠保持纹丝不动也不在目标之内。
- **使用现成的模型** — 不能读取 glTF、OBJ、USD 等 3D 模型或场景文件，也不能读取照片纹理。形状用 Rust 编写。可以从外部引入的是光：在自己的场景中，`envmap::EnvMap` 能读取 Radiance `.hdr` 或 OpenEXR 的 HDRI 环境贴图。
- **用 GPU 绘制最终画面** — 最终画面由 CPU 绘制，在任何环境中字节都相同。可选的构建能用 GPU 快速绘制两个内置场景的预览。预览与最终画面接近，但字节不同，而且只在一台 Mac 上测试过。您自己的场景由 CPU 绘制。

水的折射、海、云和烟、空气流动、岩石、三角形网格、布料、线与绳索、树叶、皮肤、液膜、泡沫、液滴、水气球、岩石上的白沫、蛞蝓和惊鹿，都是供你自己的场景使用的部件，各有示例程序。路径追踪器、环境贴图、新的材质模型、自适应采样、降噪器和多层布料是库的功能，没有专门的示例。两个内置场景都没有使用它们。

## 致谢

- **移植的代码与数据** — `adult-motion` 模型是 mino-minomushi（るー，`@ru__ru__ru__ru`）的 [NatuPy](https://github.com/mino-minomushi/NatuPy)（MIT）的 Rust 译本。正弦、余弦、指数和幂函数依据 [Arm Optimized Routines](https://github.com/ARM-software/optimized-routines)（MIT）。
- **设计灵感**（不含其代码、数据或素材） — 白沫参考 Yong Su 的 [Intertidal](https://github.com/jeantimex/Intertidal)（MIT），烘焙与回放参考 voyager-so 的 [Physika](https://github.com/voyager-so/physika)（Nullframe, Inc.，MIT 或 Apache-2.0），多层布料参考 Jingyu Zhou 等人的 [NeDO](https://github.com/zhojyu/nedo)（Apache-2.0）。
- **社区验证** — `@kininarunote34`（きになるノート LAB）在 Linux 的 Ryzen 9 5950X（32 线程）上做了验证，并对 `--motion` 和 `audio` 提出反馈。`@proxyhikaru` 在搭载 Core i7-13620H 的 Windows 11 上，仅用 CPU 并用自定义场景做了验证。JukaStudio 使用 Rust 1.85.1 仅在 CPU 上验证了 v0.3.0：Linux（4 线程）和搭载 Ryzen 7 9700X 的 Windows（16 线程），并与 Blender 4.5.9 LTS 的 Cycles（CPU）做了对比（[#132](https://github.com/tuzuminami/symplect3d/issues/132)）。
- **AI 工作流** — 0.5.0 版在所有者指导下，使用 Codex Astra、Claude Opus 5.6、Claude Sonnet 5.6 和 Gemini 4 Neon 开发。

版权声明、许可证和固定的修订版本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 参与和许可

欢迎提交 Issue 和 Pull Request，使用 AI 制作的也同样欢迎。提交前的检查见 [CONTRIBUTING.md](CONTRIBUTING.md)，与 AI 智能体协作的方法见 [AGENTS.md](AGENTS.md) 和[智能体工作流程](docs/agent-workflow.md)，变更记录见 [Releases](https://github.com/tuzuminami/symplect3d/releases)。symplect3d 采用 [MIT License](LICENSE)，可自由使用。
