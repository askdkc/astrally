//! Built-in procedural 3D scenes shipped with symplect3d v0.1.0.

pub mod snow_shore_macro;
pub mod sunset_pole_clouds;

pub use snow_shore_macro::SnowShoreMacroScene;
pub use sunset_pole_clouds::SunsetPoleCloudsScene;

use crate::audio::AmbiencePreset;
use crate::render::Scene;

/// Identifiers for the built-in example scenes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BuiltinScene {
    SunsetPoleClouds,
    SnowShoreMacro,
}

impl BuiltinScene {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "sunset_pole_clouds" | "pole" => Some(Self::SunsetPoleClouds),
            "snow_shore_macro" | "shore" => Some(Self::SnowShoreMacro),
            _ => None,
        }
    }

    pub fn all() -> &'static [BuiltinScene] {
        &[BuiltinScene::SunsetPoleClouds, BuiltinScene::SnowShoreMacro]
    }

    pub fn name(&self) -> &'static str {
        match self {
            Self::SunsetPoleClouds => "sunset_pole_clouds",
            Self::SnowShoreMacro => "snow_shore_macro",
        }
    }

    pub fn ambience(&self) -> AmbiencePreset {
        match self {
            Self::SunsetPoleClouds => AmbiencePreset::SunsetWind,
            Self::SnowShoreMacro => AmbiencePreset::SnowShoreSurf,
        }
    }

    pub fn build(&self) -> Box<dyn Scene> {
        match self {
            Self::SunsetPoleClouds => Box::new(SunsetPoleCloudsScene::new()),
            Self::SnowShoreMacro => Box::new(SnowShoreMacroScene::new()),
        }
    }

    /// The scene of [Self::build] for [Gpu::render](crate::gpu::Gpu::render).
    #[cfg(feature = "wgpu")]
    pub fn build_gpu(&self) -> Box<dyn crate::gpu::GpuScene> {
        match self {
            Self::SunsetPoleClouds => Box::new(SunsetPoleCloudsScene::new()),
            Self::SnowShoreMacro => Box::new(SnowShoreMacroScene::new()),
        }
    }
}
