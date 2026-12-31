//! # symplect3d
//!
//! CUDA-independent procedural 3D physics and photoreal CGI rendering engine in Rust.
//!
//! Inspired by NVIDIA Warp's modular, composable physics-kernel design, `symplect3d`
//! runs portably on multi-core CPUs (Rust + Rayon + SoA layouts) with zero NVIDIA/CUDA
//! dependency. The cargo feature `wgpu` adds the `gpu` module, whose WGSL kernels run on
//! any vendor's GPU (Metal / Vulkan / DirectX 12 / OpenGL ES). Its noise and particle kernels
//! return the bits of the CPU. It also draws the built-in scenes for quick previews, close to
//! the pictures of the CPU but not with the same bits.
//!
//! ## Module map
//!
//! The public modules, including `gpu` (feature `wgpu`), in four layers. The layers are
//! a reading guide, not a dependency rule.
//!
//! **1. Foundation and drawing**: numbers, compute, shapes and the Beauty/Clay renderer.
//! - [`math`], [`backend`], `gpu`
//! - [`sdf`], [`bvh`], [`mesh`], [`heightmap`]
//! - [`camera`], [`render`], [`motion`], [`color`]
//!
//! **2. Appearance and light transport**: what light does at surfaces and between them.
//! - [`material`], [`surface`], [`subsurface`], [`refraction`], [`caustics`], [`medium`]
//! - [`envmap`], [`path`], [`sampling`], [`denoise`], [`hdr`], [`post`]
//!
//! **3. Physics simulation**: things that move, independent of the built-in scenes.
//! - [`field`], [`sea`], [`shore`], [`fluid`], [`film`], [`drip`], [`foam`]
//! - [`cloth`] (including [`cloth::LayeredClothWorld`]), [`strand`], [`rope`], [`leaf`], [`foliage`]
//! - [`rigid`], [`balloon`], [`slug`], [`snow`], [`shishi_odoshi`], [`gait`]
//! - `soft_tissue` (feature `adult-motion`, adult avatars only)
//!
//! **4. Built-in scenes and verification**
//! - [`scenes`], [`audio`], [`qa`]
//!
//! ## Core Invariants
//! - **0 px Beauty/Clay Geometry Parity**: [render::render_dual] evaluates one primary ray
//!   and at most one [sdf::Hit] per sample, passing the exact same geometry to both Beauty and Clay.
//! - **0 Chroma Offset on Clay**: [color::clay_to_u8] guarantees `R == G == B` for every pixel.
//! - **Same Bits Everywhere**: kernels take sines, exponentials and powers from
//!   [math::portable] and never from the C math library of the platform.
//! - **1-Frame Hard-Cut Timeline**: [render::TimelineSchedule] switches Beauty <=> Clay
//!   with zero cross-fade.

// Tests may compare with the C math library. Kernels must not depend on it.
#![cfg_attr(test, allow(clippy::disallowed_methods))]

/// Vector types used by the public API, re-exported so custom scenes match versions.
pub use glam;

pub mod audio;
pub mod backend;
pub mod balloon;
pub mod bvh;
pub mod camera;
pub mod caustics;
pub mod cloth;
pub mod color;
pub mod denoise;
mod device;
pub mod drip;
pub mod envmap;
pub mod field;
pub mod film;
pub mod fluid;
pub mod foam;
pub mod foliage;
pub mod gait;
#[cfg(feature = "wgpu")]
pub mod gpu;
pub mod hdr;
pub mod heightmap;
pub mod leaf;
pub mod material;
pub mod math;
pub mod medium;
pub mod mesh;
pub mod motion;
mod output;
pub mod path;
pub mod post;
pub mod qa;
pub mod refraction;
pub mod render;
pub mod rigid;
pub mod rope;
pub mod sampling;
pub mod scenes;
pub mod sdf;
pub mod sea;
pub mod shishi_odoshi;
pub mod shore;
pub mod slug;
pub mod snow;
#[cfg(feature = "adult-motion")]
pub mod soft_tissue;
pub mod strand;
pub mod subsurface;
pub mod surface;
mod yarn;

/// Compiles the Rust examples in every README and guide, so the documentation cannot go stale.
#[cfg(doctest)]
mod readme_examples {
    #[doc = include_str!("../README.md")]
    struct English;
    #[doc = include_str!("../README.ja.md")]
    struct Japanese;
    #[doc = include_str!("../README.zh-CN.md")]
    struct SimplifiedChinese;
    #[doc = include_str!("../docs/guide.md")]
    struct EnglishGuide;
    #[doc = include_str!("../docs/guide.ja.md")]
    struct JapaneseGuide;
    #[doc = include_str!("../docs/guide.zh-CN.md")]
    struct SimplifiedChineseGuide;
}

#[cfg(test)]
mod integration_tests {
    use crate::backend::CpuRayonBackend;
    use crate::qa::QaReport;
    use crate::render::{compose_split, render_dual, RenderConfig};
    use crate::scenes::BuiltinScene;

    #[test]
    fn both_builtin_scenes_pass_parity_and_zero_chroma_clay() {
        let backend = CpuRayonBackend::new();
        for scene_id in BuiltinScene::all() {
            let scene = scene_id.build();
            let cfg = RenderConfig {
                width: 96,
                height: 54,
                frame: 0,
                fps: 30,
                samples: 1,
            };
            let out = render_dual(scene.as_ref(), &backend, cfg);
            let qa = QaReport::evaluate(scene.name(), cfg.frame, &out);
            assert!(qa.pass, "QA failed for {}: {}", scene.name(), qa.to_json());
            assert_eq!(qa.geometry_parity_mismatch_px, 0);
            assert_eq!(qa.clay_max_chroma_diff, 0);
            assert_eq!(qa.clay_non_neutral_px, 0);
            assert!(qa.beauty_mean_luma > 5.0);
            assert!(qa.clay_mean_luma > 5.0);

            // Deterministic geometry hash on repeat render
            let out2 = render_dual(scene.as_ref(), &backend, cfg);
            assert_eq!(out.geometry_hash, out2.geometry_hash);
            assert_eq!(out.beauty.rgb, out2.beauty.rgb);
            assert_eq!(out.clay.rgb, out2.clay.rgb);

            // Split comparison composition works cleanly
            let split = compose_split(&out.beauty, &out.clay);
            assert_eq!(split.width, 96);
            assert_eq!(split.height, 54);
        }
    }
}
