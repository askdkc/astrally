//! Ready-made procedural surfaces: colour, relief and BSDF from a point in space.
//!
//! The presets are artistic recipes built from noise. They were not measured from samples of
//! the materials. They need no textures and are evaluated in metres at any distance.
//!
//! ```
//! use symplect3d::glam::Vec3;
//! use symplect3d::surface::{Surface, SurfaceKind, SurfaceParams};
//!
//! // A preset as it comes, and one with a setting changed.
//! let dry = Surface::preset(SurfaceKind::Limestone);
//! let wet = Surface::new(
//!     SurfaceKind::Limestone,
//!     SurfaceParams { wetness: 1.0, ..SurfaceKind::Limestone.defaults() },
//! )?;
//! let (p, n) = (Vec3::new(0.3, 0.0, 0.1), Vec3::Y);
//! assert!(wet.sample(p, n).bsdf.base_color.x < dry.sample(p, n).bsdf.base_color.x);
//! println!("{}", wet.sample(p, n).parameters().to_json());
//! # Ok::<(), symplect3d::surface::SurfaceError>(())
//! ```
//!
//! # Using a sample
//!
//! [SurfaceSample::material] and [SurfaceSample::normal] go to
//! [LightingRig::shade_beauty](crate::material::LightingRig::shade_beauty).
//! [SurfaceSample::bsdf] has every layer, including water films and sheen, for
//! [crate::path] and your own shaders. [Surface::height] can displace a mesh or a height
//! map. Clay shading does not need a surface.
//!
//! # Filtering
//!
//! `footprint` is the width in metres that one pixel or sample covers on the surface, about
//! the hit distance times the angle of a pixel. Detail that is too fine for it fades out,
//! which reduces shimmering and moiré. Noise fades to its mean, so sharp-edged features such
//! as pits and lichen disappear with distance instead of keeping their average colour. The
//! filter does not replace several samples.
//!
//! # Precision
//!
//! The normal of the surfaces that are not woven comes from height differences over about
//! half a millimetre times the scale, more with a footprint. f32 coordinates are 0.06 mm
//! apart 1 km from the origin, so far away or at a small scale those differences are coarse
//! and the normal turns noisy, though it stays finite and deterministic. Keep `p` within
//! about 100 m times the scale, for example by subtracting a local origin. A seed other than
//! 0 shifts the noise by up to 256 m times the scale and costs some of this precision.
//!
//! # Determinism
//!
//! A sample depends only on the arguments, and it is computed only from operations that give
//! the same bits on every platform. Coordinates are kept within 1,000 km of the origin.

use glam::{Vec2, Vec3};

use crate::material::{Bsdf, Material};
use crate::math::{fbm3, hash2, hash3, hash_u32, lerp, max, min, smoothstep};

/// The recipes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SurfaceKind {
    /// Weathered concrete of a utility pole, with rain streaks down -y and lichen.
    PoleConcrete,
    /// Sun-bleached Mediterranean limestone with beds and solution pits. Raise the wetness
    /// for stone at the water line.
    Limestone,
    /// Wet dark coastal basalt with gas bubbles, salt and algae.
    Basalt,
    /// Fresh powder snow with glints.
    Snow,
    /// Off-white studio plaster with brush strokes along x.
    Plaster,
    /// Plain-woven natural fabric.
    PlainWeave,
    /// Two-over-one twill with an indigo warp and an undyed weft.
    TwillWeave,
}

impl SurfaceKind {
    /// Every recipe.
    pub const ALL: [Self; 7] = [
        Self::PoleConcrete,
        Self::Limestone,
        Self::Basalt,
        Self::Snow,
        Self::Plaster,
        Self::PlainWeave,
        Self::TwillWeave,
    ];

    /// The name in [Surface::to_json].
    pub const fn name(self) -> &'static str {
        match self {
            Self::PoleConcrete => "pole_concrete",
            Self::Limestone => "limestone",
            Self::Basalt => "basalt",
            Self::Snow => "snow",
            Self::Plaster => "plaster",
            Self::PlainWeave => "plain_weave",
            Self::TwillWeave => "twill_weave",
        }
    }

    /// The recipe with this [Self::name].
    pub fn from_name(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|kind| kind.name() == name)
    }

    /// The settings of the recipe as it comes.
    pub const fn defaults(self) -> SurfaceParams {
        let (wetness, weathering) = match self {
            Self::PoleConcrete => (0.0, 0.6),
            Self::Limestone => (0.0, 0.35),
            Self::Basalt => (0.85, 0.35),
            Self::Snow => (0.0, 0.5),
            Self::Plaster => (0.0, 0.2),
            Self::PlainWeave | Self::TwillWeave => (0.0, 0.5),
        };
        SurfaceParams {
            scale: 1.0,
            wetness,
            weathering,
            relief: 1.0,
            tint: Vec3::ONE,
            seed: 0,
        }
    }
}

/// Settings of a [Surface]. Start from [SurfaceKind::defaults].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SurfaceParams {
    /// Size of all features, `0.01..=100`. 2 doubles them.
    pub scale: f32,
    /// Water on and in the surface, `0..=1`.
    pub wetness: f32,
    /// `0..=1`: streaks and lichen on concrete, stains on limestone, salt and algae on
    /// basalt, the share of glints on snow, stroke depth on plaster and unevenness of the
    /// yarn in fabrics.
    pub weathering: f32,
    /// Factor on the relief height, `0..=4`. It changes normals and [Surface::height].
    pub relief: f32,
    /// Factor on the colour, each channel in `0..=4`. The result is kept in `0..=1`.
    pub tint: Vec3,
    /// Picks another patch of the same surface.
    pub seed: u32,
}

/// Why a [Surface] was refused: the named field is not finite or outside its range.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SurfaceError(pub &'static str);

impl std::fmt::Display for SurfaceError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "surface field {} is out of range", self.0)
    }
}

impl std::error::Error for SurfaceError {}

/// The surface at one point.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SurfaceSample {
    /// All layers. A water film is its clearcoat.
    pub bsdf: Bsdf,
    /// Unit normal with the relief.
    pub normal: Vec3,
    /// Relief above the given point in m.
    pub height: f32,
}

impl SurfaceSample {
    /// The parameters for [LightingRig::shade_beauty](crate::material::LightingRig::shade_beauty).
    /// [Material] has no layers, so a water film only smooths and brightens the highlight,
    /// and sheen and anisotropy are left out.
    pub fn material(&self) -> Material {
        let bsdf = &self.bsdf;
        let root = (bsdf.ior - 1.0) / (bsdf.ior + 1.0);
        Material {
            albedo: bsdf.base_color,
            roughness: lerp(
                bsdf.roughness,
                bsdf.clearcoat_roughness,
                bsdf.clearcoat * 0.85,
            )
            .clamp(0.05, 1.0),
            metallic: bsdf.metallic,
            specular: lerp(root * root, max(root * root, 0.09), bsdf.clearcoat),
        }
    }

    /// The layers under their exchange names.
    pub fn parameters(&self) -> BsdfParameters {
        BsdfParameters::from(&self.bsdf)
    }
}

/// [Bsdf] as plain numbers under snake-case names common in physically based shaders, for
/// tools and agents. The fields can be changed and turned back into a [Bsdf] with
/// [Self::to_bsdf]. [Self::to_json] only writes: there is no JSON parser here.
///
/// This is an export of the model of this crate. It is not a MaterialX or OpenPBR document,
/// and another renderer may give the same numbers another look.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BsdfParameters {
    pub base_color: [f32; 3],
    pub metalness: f32,
    pub specular_roughness: f32,
    pub specular_ior: f32,
    pub specular_anisotropy: f32,
    pub tangent: [f32; 3],
    pub diffuse_roughness: f32,
    pub transmission: f32,
    pub thin_walled: bool,
    pub coat: f32,
    pub coat_roughness: f32,
    pub coat_ior: f32,
    pub sheen_color: [f32; 3],
    pub sheen_roughness: f32,
}

impl From<&Bsdf> for BsdfParameters {
    fn from(b: &Bsdf) -> Self {
        Self {
            base_color: b.base_color.to_array(),
            metalness: b.metallic,
            specular_roughness: b.roughness,
            specular_ior: b.ior,
            specular_anisotropy: b.anisotropy,
            tangent: b.tangent.to_array(),
            diffuse_roughness: b.diffuse_roughness,
            transmission: b.transmission,
            thin_walled: b.thin_walled,
            coat: b.clearcoat,
            coat_roughness: b.clearcoat_roughness,
            coat_ior: b.clearcoat_ior,
            sheen_color: b.sheen_color.to_array(),
            sheen_roughness: b.sheen_roughness,
        }
    }
}

impl BsdfParameters {
    /// The BSDF with these numbers. [Bsdf] brings values outside its ranges back into them
    /// when it is evaluated.
    pub fn to_bsdf(&self) -> Bsdf {
        Bsdf {
            base_color: Vec3::from_array(self.base_color),
            metallic: self.metalness,
            roughness: self.specular_roughness,
            ior: self.specular_ior,
            anisotropy: self.specular_anisotropy,
            tangent: Vec3::from_array(self.tangent),
            diffuse_roughness: self.diffuse_roughness,
            transmission: self.transmission,
            thin_walled: self.thin_walled,
            clearcoat: self.coat,
            clearcoat_roughness: self.coat_roughness,
            clearcoat_ior: self.coat_ior,
            sheen_color: Vec3::from_array(self.sheen_color),
            sheen_roughness: self.sheen_roughness,
        }
    }

    /// One JSON object with a member per field. A number that is not finite is `null`.
    pub fn to_json(&self) -> String {
        format!(
            concat!(
                "{{\"base_color\":{},\"metalness\":{},\"specular_roughness\":{},",
                "\"specular_ior\":{},\"specular_anisotropy\":{},\"tangent\":{},",
                "\"diffuse_roughness\":{},\"transmission\":{},\"thin_walled\":{},",
                "\"coat\":{},\"coat_roughness\":{},\"coat_ior\":{},",
                "\"sheen_color\":{},\"sheen_roughness\":{}}}"
            ),
            json_triple(self.base_color),
            json_number(self.metalness),
            json_number(self.specular_roughness),
            json_number(self.specular_ior),
            json_number(self.specular_anisotropy),
            json_triple(self.tangent),
            json_number(self.diffuse_roughness),
            json_number(self.transmission),
            self.thin_walled,
            json_number(self.coat),
            json_number(self.coat_roughness),
            json_number(self.coat_ior),
            json_triple(self.sheen_color),
            json_number(self.sheen_roughness),
        )
    }
}

fn json_number(x: f32) -> String {
    if x.is_finite() {
        x.to_string()
    } else {
        "null".to_string()
    }
}

fn json_triple(v: [f32; 3]) -> String {
    let [a, b, c] = v.map(json_number);
    format!("[{a},{b},{c}]")
}

/// A recipe with validated settings. See the [module documentation](self).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Surface {
    kind: SurfaceKind,
    params: SurfaceParams,
    /// Shift of the noise that the seed picks.
    offset: Vec3,
}

/// The dry surface before water and tint.
struct Dry {
    color: Vec3,
    roughness: f32,
    ior: f32,
    diffuse_roughness: f32,
    sheen: f32,
    /// How much water darkens the colour.
    soak: f32,
    /// How much of a water film stays on top.
    film: f32,
}

impl Surface {
    /// Checks every setting.
    pub fn new(kind: SurfaceKind, params: SurfaceParams) -> Result<Self, SurfaceError> {
        let check = |ok: bool, name| ok.then_some(()).ok_or(SurfaceError(name));
        check((0.01..=100.0).contains(&params.scale), "scale")?;
        check((0.0..=1.0).contains(&params.wetness), "wetness")?;
        check((0.0..=1.0).contains(&params.weathering), "weathering")?;
        check((0.0..=4.0).contains(&params.relief), "relief")?;
        let tint = params.tint.to_array();
        check(tint.iter().all(|x| (0.0..=4.0).contains(x)), "tint")?;
        Ok(Self::unchecked(kind, params))
    }

    /// The recipe as it comes.
    pub fn preset(kind: SurfaceKind) -> Self {
        Self::unchecked(kind, kind.defaults())
    }

    fn unchecked(kind: SurfaceKind, params: SurfaceParams) -> Self {
        let shift = |axis: u32| {
            if params.seed == 0 {
                0.0
            } else {
                let h = hash_u32(params.seed.wrapping_mul(3).wrapping_add(axis));
                (h >> 16) as f32 / 256.0
            }
        };
        Self {
            kind,
            params,
            offset: Vec3::new(shift(0), shift(1), shift(2)),
        }
    }

    pub fn kind(&self) -> SurfaceKind {
        self.kind
    }

    pub fn params(&self) -> &SurfaceParams {
        &self.params
    }

    /// The recipe and its settings as one JSON object.
    pub fn to_json(&self) -> String {
        let p = &self.params;
        format!(
            concat!(
                "{{\"surface\":\"{}\",\"scale\":{},\"wetness\":{},\"weathering\":{},",
                "\"relief\":{},\"tint\":{},\"seed\":{}}}"
            ),
            self.kind.name(),
            json_number(p.scale),
            json_number(p.wetness),
            json_number(p.weathering),
            json_number(p.relief),
            json_triple(p.tint.to_array()),
            p.seed,
        )
    }

    /// Relief in m above the point `p` in m. A woven surface is projected as in
    /// [Self::sample], along +y. A point that is not finite counts as the origin.
    pub fn height(&self, p: Vec3, footprint: f32) -> f32 {
        let (p, footprint) = (finite_point(p), finite_footprint(footprint));
        match self.weave() {
            Some(float) => {
                let uv = Vec2::new(p.x, p.z);
                self.weave_at(float, uv, footprint).height
            }
            None => self.relief_at(p, footprint),
        }
    }

    /// The surface at the point `p` in m with the geometric `normal`, without filtering.
    pub fn sample(&self, p: Vec3, normal: Vec3) -> SurfaceSample {
        self.sample_filtered(p, normal, 0.0)
    }

    /// The surface at `p` as seen with `footprint` m per sample. A woven surface is laid on
    /// `p` by dropping the axis closest to the normal; use [Self::sample_weave] for cloth
    /// with its own coordinates. A point that is not finite counts as the origin, a normal
    /// that cannot be normalized as +y and an unusable footprint as 0.
    pub fn sample_filtered(&self, p: Vec3, normal: Vec3, footprint: f32) -> SurfaceSample {
        let (p, footprint) = (finite_point(p), finite_footprint(footprint));
        let n = unit_normal(normal);
        if let Some(float) = self.weave() {
            let a = n.abs();
            // The coordinates on the cloth and the directions in space in which they grow.
            // Both sides of an axis share them.
            let (uv, du, dv) = if a.y >= a.x && a.y >= a.z {
                (Vec2::new(p.x, p.z), Vec3::X, Vec3::Z)
            } else if a.x >= a.z {
                (Vec2::new(p.z, p.y), Vec3::Z, Vec3::Y)
            } else {
                (Vec2::new(p.x, p.y), Vec3::X, Vec3::Y)
            };
            return self.woven(float, uv, n, du, dv, footprint);
        }

        let height = self.relief_at(p, footprint);
        // Forward differences over about half a millimetre of the unscaled surface.
        let step = max(0.0005 * self.params.scale, 0.5 * footprint);
        let slope = |axis: Vec3| (self.relief_at(p + axis * step, footprint) - height) / step;
        let gradient = Vec3::new(slope(Vec3::X), slope(Vec3::Y), slope(Vec3::Z));
        let along = gradient - n * n.dot(gradient);
        let mut shaded = (n - along).normalize_or(n);

        let q = self.local(p);
        let mut dry = self.dry(q, footprint / self.params.scale);
        if self.kind == SurfaceKind::Snow {
            (dry, shaded) = self.glint(q, footprint / self.params.scale, dry, n, shaded);
        }
        self.finish(dry, n, shaded, height, Vec3::X, 0.0)
    }

    /// A woven surface at `uv` in metres on the cloth, such as [ClothWeave::uvs] times the
    /// size of the sheet, with the normal and the direction of the warp yarns. Returns
    /// `None` for a surface that is not woven.
    ///
    /// `u` grows towards `normal.cross(warp)`, as in [ClothWeave](crate::cloth::ClothWeave),
    /// so give the normal of the side on which that holds. To shade the back of a sheet, turn
    /// the returned normal around rather than the given one.
    ///
    /// [ClothWeave::uvs]: crate::cloth::ClothWeave::uvs
    pub fn sample_weave(
        &self,
        uv: Vec2,
        normal: Vec3,
        warp: Vec3,
        footprint: f32,
    ) -> Option<SurfaceSample> {
        let float = self.weave()?;
        let uv = finite_point(uv.extend(0.0)).truncate();
        let n = unit_normal(normal);
        let dv = warp_tangent(n, warp);
        let du = n.cross(dv);
        Some(self.woven(float, uv, n, du, dv, finite_footprint(footprint)))
    }

    /// Weft yarns that a warp yarn passes over before it dips under one.
    fn weave(&self) -> Option<i64> {
        match self.kind {
            SurfaceKind::PlainWeave => Some(1),
            SurfaceKind::TwillWeave => Some(2),
            _ => None,
        }
    }

    /// The point in the coordinates of the recipe.
    fn local(&self, p: Vec3) -> Vec3 {
        p / self.params.scale + self.offset
    }

    fn relief_at(&self, p: Vec3, footprint: f32) -> f32 {
        let q = self.local(p);
        let f = footprint / self.params.scale;
        let w = self.params.weathering;
        // Amplitudes in m of the unscaled surface.
        let height = match self.kind {
            SurfaceKind::PoleConcrete => {
                0.0015 * detail(q, 70.0, 3, f) - 0.0007 * pits(q, 300.0, 0.66, f)
            }
            SurfaceKind::Limestone => {
                0.010 * detail(q, 11.0, 4, f)
                    + 0.004 * detail(strata(q), 1.0, 3, f * 14.0)
                    + 0.0012 * detail(q, 180.0, 2, f)
                    - 0.0022 * pits(q, 130.0, 0.63, f)
            }
            SurfaceKind::Basalt => {
                0.012 * detail(q, 8.0, 4, f) - 0.0014 * pits(q, 170.0, 0.64, f)
                    + 0.0012 * detail(q, 220.0, 2, f)
            }
            SurfaceKind::Snow => 0.020 * detail(q, 3.0, 3, f) + 0.0012 * detail(q, 180.0, 2, f),
            SurfaceKind::Plaster => {
                (0.0025 + 0.004 * w) * strokes(q, f) + 0.0004 * detail(q, 400.0, 2, f)
            }
            SurfaceKind::PlainWeave | SurfaceKind::TwillWeave => 0.0,
        };
        height * self.params.scale * self.params.relief
    }

    /// Colour and finish of the surfaces that are not woven. `f` is the footprint in the
    /// coordinates of the recipe.
    fn dry(&self, q: Vec3, f: f32) -> Dry {
        let w = self.params.weathering;
        match self.kind {
            SurfaceKind::PoleConcrete => {
                let grain = detail(q, 70.0, 3, f);
                let aggregate = detail(q, 420.0, 2, f);
                let mottle = detail(q, 4.0, 3, f);
                let mut color = Vec3::new(0.42, 0.41, 0.385)
                    * (1.0 + 0.45 * grain + 0.75 * aggregate + 0.55 * mottle)
                    * (1.0 - 0.45 * pits(q, 300.0, 0.66, f));
                // Narrow across, long down the pole.
                let streak = 0.5 + 1.6 * detail(Vec3::new(q.x, q.y * 0.06, q.z), 30.0, 3, f);
                let stain = smoothstep(0.50, 0.76, streak) * min(1.5 * w, 1.0);
                color = color.lerp(Vec3::new(0.13, 0.12, 0.10), stain * 0.65);
                let colony = 0.5 + 1.2 * detail(q, 9.0, 4, f) + 0.8 * detail(q, 60.0, 2, f);
                let lichen =
                    smoothstep(0.66 - 0.06 * w, 0.73 - 0.06 * w, colony) * min(2.0 * w, 1.0);
                let ochre = smoothstep(0.52, 0.66, 0.5 + detail(q, 5.0, 2, f));
                let crust = Vec3::new(0.36, 0.42, 0.29).lerp(Vec3::new(0.52, 0.38, 0.07), ochre);
                color = color.lerp(crust * (1.0 + 0.9 * grain), lichen);
                Dry {
                    color,
                    roughness: lerp(0.86, 0.96, lichen),
                    ior: 1.5,
                    diffuse_roughness: 0.5,
                    sheen: 0.0,
                    soak: 0.45,
                    film: 0.6,
                }
            }
            SurfaceKind::Limestone => {
                let bed = detail(strata(q), 1.0, 3, f * 14.0);
                let grain = detail(q, 130.0, 3, f);
                let shell = detail(q, 420.0, 2, f);
                let mut color = Vec3::new(0.70, 0.64, 0.52)
                    * (1.0 + 0.45 * bed + 0.35 * grain + 0.45 * shell)
                    * (1.0 - 0.35 * pits(q, 130.0, 0.63, f));
                let iron = smoothstep(0.54, 0.74, 0.5 + detail(q, 3.5, 4, f)) * w;
                color = color.lerp(Vec3::new(0.52, 0.30, 0.13), iron * 0.8);
                let chalk = smoothstep(0.55, 0.75, 0.5 + detail(q, 7.0, 3, f));
                color = color.lerp(Vec3::new(0.80, 0.77, 0.70), chalk * 0.45);
                Dry {
                    color,
                    roughness: 0.82,
                    ior: 1.52,
                    diffuse_roughness: 0.4,
                    sheen: 0.0,
                    soak: 0.50,
                    film: 0.75,
                }
            }
            SurfaceKind::Basalt => {
                let mottle = detail(q, 6.0, 3, f);
                let grain = detail(q, 240.0, 2, f);
                let mut color = Vec3::new(0.085, 0.087, 0.095)
                    * (1.0 + 0.8 * mottle + 1.6 * grain)
                    * (1.0 - 0.5 * pits(q, 170.0, 0.64, f));
                let algae = smoothstep(0.55, 0.70, 0.5 + detail(q, 4.5, 4, f)) * w;
                color = color.lerp(Vec3::new(0.045, 0.085, 0.020), algae);
                let salt = smoothstep(0.62, 0.72, 0.5 + detail(q, 28.0, 3, f)) * w;
                color = color.lerp(Vec3::new(0.42, 0.42, 0.40), salt * 0.5);
                Dry {
                    color,
                    roughness: lerp(0.62, 0.85, max(algae, salt)),
                    ior: 1.6,
                    diffuse_roughness: 0.2,
                    sheen: 0.0,
                    soak: 0.35,
                    film: 0.9,
                }
            }
            SurfaceKind::Snow => {
                let drift = detail(q, 3.0, 3, f);
                Dry {
                    color: Vec3::new(0.86, 0.89, 0.935) * (1.0 + 0.10 * drift),
                    roughness: 0.78,
                    ior: 1.31,
                    diffuse_roughness: 0.6,
                    sheen: 0.12,
                    soak: 0.18,
                    film: 0.35,
                }
            }
            SurfaceKind::Plaster => {
                let stroke = strokes(q, f);
                let patch = detail(q, 2.5, 3, f);
                Dry {
                    color: Vec3::new(0.76, 0.735, 0.69) * (1.0 + 0.22 * stroke + 0.14 * patch),
                    roughness: lerp(0.88, 0.80, 0.5 + stroke),
                    ior: 1.5,
                    diffuse_roughness: 0.5,
                    sheen: 0.0,
                    soak: 0.30,
                    film: 0.3,
                }
            }
            SurfaceKind::PlainWeave | SurfaceKind::TwillWeave => Dry {
                color: Vec3::new(0.58, 0.52, 0.42),
                roughness: 0.8,
                ior: 1.5,
                diffuse_roughness: 0.5,
                sheen: 0.22,
                soak: 0.55,
                film: 0.2,
            },
        }
    }

    /// Ice crystals that mirror the sun: one tilted grain in some of the cells.
    fn glint(&self, q: Vec3, f: f32, mut dry: Dry, n: Vec3, normal: Vec3) -> (Dry, Vec3) {
        const GRAIN: f32 = 0.0025;
        // A grain fades out before it is smaller than a sample, and water covers its facet.
        let seen = (1.0 - smoothstep(0.5 * GRAIN, 2.0 * GRAIN, f)) * (1.0 - self.params.wetness);
        let cell = q / GRAIN;
        // The casts saturate, so far points share a cell.
        let [x, y, z] = [cell.x, cell.y, cell.z].map(|v| v.floor() as i32);
        let share = 0.10 * self.params.weathering;
        if seen <= 0.0 || hash3(x, y, z) >= share {
            return (dry, normal);
        }
        // A round grain in the middle of its cell, not the square cell. The distance is taken
        // along the surface, so that a flat surface on a cell face has whole grains too.
        let from = cell - (Vec3::new(x as f32, y as f32, z as f32) + 0.5);
        let along = from - n * n.dot(from);
        let seen = seen * (1.0 - smoothstep(0.28, 0.45, along.length()));
        let tilt = |k: i32| hash3(x.wrapping_add(k), y, z.wrapping_sub(k)) - 0.5;
        let facet = Vec3::new(tilt(17), tilt(31), tilt(47)) * (0.7 * seen);
        dry.roughness = lerp(dry.roughness, 0.12, seen);
        dry.ior = lerp(dry.ior, 2.2, seen);
        dry.sheen *= 1.0 - seen;
        (dry, (normal + facet).normalize_or(normal))
    }

    /// The fabric at `uv`: which yarn is on top there and how it is bent.
    fn weave_at(&self, float: i64, uv: Vec2, footprint: f32) -> Yarn {
        const PITCH: f32 = 0.0012;
        const BULGE: f32 = 0.00030;
        let pitch = PITCH * self.params.scale;
        let cell = uv / pitch + Vec2::new(self.offset.x, self.offset.y);
        // Fades before the yarns are finer than two samples.
        let seen = 1.0 - smoothstep(0.25 * pitch, 0.75 * pitch, footprint);
        let (column, row) = (cell.x.floor(), cell.y.floor());
        let (i, j) = (column as i64, row as i64);
        let period = float + 1;
        let warp_on_top = (i.rem_euclid(period) - j.rem_euclid(period)).rem_euclid(period) < float;
        let across = if warp_on_top {
            2.0 * (cell.x - column) - 1.0
        } else {
            2.0 * (cell.y - row) - 1.0
        };
        let across = across.clamp(-1.0, 1.0);
        let thread = if warp_on_top { i } else { j };
        let slub = hash2(thread as i32, i32::from(warp_on_top)) - 0.5;
        let uneven = 1.0 + 0.5 * self.params.weathering * slub * seen;
        let amplitude = BULGE * self.params.scale * self.params.relief * uneven;
        // A parabola across the yarn. Its mean is two thirds.
        let bulge = 1.0 - across * across;
        let height = amplitude * lerp(2.0 / 3.0, bulge, seen);
        let slope = -4.0 * across * amplitude / pitch * seen;
        // The share of the warp on top, which is what a distant eye sees.
        let mean_warp = float as f32 / period as f32;
        Yarn {
            warp_share: lerp(mean_warp, f32::from(u8::from(warp_on_top)), seen),
            warp_on_top,
            slope,
            shade: lerp(1.0, 0.82 + 0.27 * bulge, seen) * uneven,
            height,
        }
    }

    /// The fabric at `uv`. The warp runs along v and the weft along u, and `du` and `dv` are
    /// the gradients of those coordinates in space.
    fn woven(
        &self,
        float: i64,
        uv: Vec2,
        n: Vec3,
        du: Vec3,
        dv: Vec3,
        footprint: f32,
    ) -> SurfaceSample {
        let yarn = self.weave_at(float, uv, footprint);
        // The yarn on top is bent across its own direction.
        let (across, along) = if yarn.warp_on_top { (du, dv) } else { (dv, du) };
        let gradient = across * yarn.slope;
        let normal = (n - (gradient - n * n.dot(gradient))).normalize_or(n);
        // The yarn follows the surface where the coordinate across it stays the same.
        let tangent = n.cross(across);
        let tangent = if tangent.dot(along) < 0.0 {
            -tangent
        } else {
            tangent
        };
        // Adding zero turns -0 into 0.
        let tangent = tangent.normalize_or_zero() + Vec3::ZERO;

        let (warp_color, weft_color) = if float == 1 {
            (Vec3::new(0.60, 0.54, 0.43), Vec3::new(0.52, 0.47, 0.38))
        } else {
            (Vec3::new(0.035, 0.070, 0.20), Vec3::new(0.55, 0.55, 0.52))
        };
        let mut dry = self.dry(Vec3::ZERO, 0.0);
        dry.color = weft_color.lerp(warp_color, yarn.warp_share) * yarn.shade;
        self.finish(dry, n, normal, yarn.height, tangent, -0.5)
    }

    /// Adds tint and water.
    fn finish(
        &self,
        dry: Dry,
        geometric: Vec3,
        normal: Vec3,
        height: f32,
        tangent: Vec3,
        anisotropy: f32,
    ) -> SurfaceSample {
        let wet = self.params.wetness;
        let color = dry.color * self.params.tint * (1.0 - dry.soak * wet);
        let unit = |x: f32| x.clamp(0.0, 1.0);
        let base_color = Vec3::new(unit(color.x), unit(color.y), unit(color.z));
        let film = dry.film * wet;
        // A water film levels the finest relief.
        let normal = normal.lerp(geometric, 0.5 * film).normalize_or(geometric);
        SurfaceSample {
            bsdf: Bsdf {
                base_color,
                roughness: (dry.roughness * (1.0 - 0.45 * wet)).clamp(0.05, 1.0),
                ior: dry.ior,
                diffuse_roughness: dry.diffuse_roughness * (1.0 - 0.5 * wet),
                anisotropy,
                tangent,
                sheen_color: Vec3::splat(dry.sheen * (1.0 - wet)),
                sheen_roughness: 0.5,
                clearcoat: film,
                clearcoat_roughness: 0.06,
                clearcoat_ior: 1.33,
                ..Bsdf::default()
            },
            normal,
            height,
        }
    }
}

/// Which yarn covers a point of a fabric.
struct Yarn {
    warp_share: f32,
    warp_on_top: bool,
    /// Slope of the height across the yarn.
    slope: f32,
    shade: f32,
    height: f32,
}

/// The largest coordinate in m. Far points stay finite at the smallest scale.
const FAR: f32 = 1e6;

fn finite_point(p: Vec3) -> Vec3 {
    if p.is_finite() {
        let [x, y, z] = p.to_array().map(|v| v.clamp(-FAR, FAR));
        Vec3::new(x, y, z)
    } else {
        Vec3::ZERO
    }
}

fn finite_footprint(f: f32) -> f32 {
    if f > 0.0 {
        min(f, FAR)
    } else {
        0.0
    }
}

fn unit_normal(n: Vec3) -> Vec3 {
    n.normalize_or(Vec3::Y)
}

/// The unit tangent along `warp` at the unit normal `n`. A warp that is zero, not finite or
/// along the normal is replaced by some tangent.
fn warp_tangent(n: Vec3, warp: Vec3) -> Vec3 {
    // Scaled by the largest component first, so that no length overflows or vanishes.
    let largest = warp.abs().max_element();
    let warp = if warp.is_finite() && largest > 0.0 {
        warp / largest
    } else {
        Vec3::ZERO
    };
    let flat = warp - n * n.dot(warp);
    if flat.length_squared() > 1e-12 {
        flat.normalize_or_zero()
    } else {
        let spare = if n.y.abs() < 0.9 { Vec3::Y } else { Vec3::X };
        (spare - n * n.dot(spare)).normalize_or_zero()
    }
}

/// Noise around 0 in `-0.5..=0.5` with `frequency` cells per metre. It fades to 0, its mean,
/// when a sample covers most of a cell. Finer octaves are not filtered one by one.
fn detail(q: Vec3, frequency: f32, octaves: u32, footprint: f32) -> f32 {
    let seen = 1.0 - smoothstep(0.25, 0.9, footprint * frequency);
    if seen <= 0.0 {
        return 0.0;
    }
    (fbm3(q * frequency, octaves) - 0.5) * seen
}

/// Coverage of small round hollows, from 0 to 1. `threshold` sets how rare they are.
fn pits(q: Vec3, frequency: f32, threshold: f32, footprint: f32) -> f32 {
    let value = detail(q, frequency, 2, footprint) + 0.5;
    smoothstep(threshold, threshold + 0.18, value)
}

/// Coordinates in which noise forms level beds.
fn strata(q: Vec3) -> Vec3 {
    Vec3::new(q.x * 1.5, q.y * 14.0, q.z * 1.5)
}

/// Brush strokes along x that wander a little, around 0.
fn strokes(q: Vec3, footprint: f32) -> f32 {
    let wander = 0.05 * detail(q, 6.0, 2, footprint);
    let bent = Vec3::new(q.x * 0.07, q.y + wander, q.z + wander);
    detail(bent, 110.0, 3, footprint)
}
