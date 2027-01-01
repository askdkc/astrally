// Private, counted whitespace protocol from astrally.garment.
use glam::{Vec2, Vec3};
use std::{
    io::{self, Read},
    time::Instant,
};
use symplect3d::{backend, backend::CpuRayonBackend, cloth::*, sdf::SdfSample};

#[allow(dead_code)]
#[path = "../../symplect3d/src/cloth/contact.rs"]
mod contact;
mod inspect;

type Result<T> = std::result::Result<T, &'static str>;
struct Input<'a>(std::str::SplitWhitespace<'a>);
impl Input<'_> {
    fn num<T: std::str::FromStr>(&mut self) -> Result<T> {
        self.0
            .next()
            .and_then(|s| s.parse().ok())
            .ok_or("invalid garment packet")
    }
    fn points(&mut self, n: usize) -> Result<Vec<Vec3>> {
        (0..n)
            .map(|_| {
                let p = Vec3::new(self.num()?, self.num()?, self.num()?);
                if p.abs().max_element() > 64. || !p.is_finite() {
                    return Err("invalid position");
                }
                Ok(p)
            })
            .collect()
    }
    fn mesh(&mut self, body: bool) -> Result<Mesh> {
        let n: usize = self.num()?;
        let count: usize = self.num()?;
        if !(3..=4194304).contains(&n) || count == 0 || count > 4 * n {
            return Err("invalid mesh size");
        }
        let rest = self.points(n)?;
        let mut faces = Vec::new();
        for _ in 0..count {
            let t: [u32; 3] = [self.num()?, self.num()?, self.num()?];
            if t.iter().any(|&i| i as usize >= n) {
                return Err("bad triangle index");
            }
            faces.push(t);
        }
        let edges = contact::edges_of(&faces);
        let mut pins = Vec::new();
        let mut f = Fabric::COTTON;
        let mut thickness_m = 0.0_f64;
        if !body {
            let k: usize = self.num()?;
            for _ in 0..k {
                let v: usize = self.num()?;
                if v >= n {
                    return Err("bad pin index");
                }
                pins.push(v);
            }
            f = Fabric {
                area_density: self.num()?,
                weft_stiffness: self.num()?,
                warp_stiffness: self.num()?,
                shear_stiffness: self.num()?,
                bending_rigidity: self.num()?,
                damping: self.num()?,
                friction: self.num()?,
                drag: self.num()?,
                thickness: {
                    thickness_m = self.num()?;
                    thickness_m as f32
                },
            };
            if !f.thickness.is_finite() || f.thickness <= 0. {
                return Err("invalid cloth thickness");
            }
        }
        Ok(Mesh {
            rest,
            faces,
            edges,
            pins,
            thickness_m,
            f,
        })
    }
}

struct Mesh {
    rest: Vec<Vec3>,
    faces: Vec<[u32; 3]>,
    edges: Vec<[u32; 2]>,
    pins: Vec<usize>,
    thickness_m: f64,
    f: Fabric,
}

enum Solver {
    Grid(Cloth),
    World(LayeredClothWorld),
    Audit,
}

fn run(input: &mut Input) -> Result<()> {
    let audit: u32 = input.num()?;
    let steps: usize = input.num()?;
    let dt = 1.0 / input.num::<f32>()?;
    let substeps: u32 = input.num()?;
    let iterations: u32 = input.num()?;
    let layers: usize = input.num()?;
    let body: usize = input.num()?;
    let cols: usize = input.num()?;
    let pin_limit: f64 = input.num()?;
    let strain_limit: f64 = input.num()?;
    let clearance: f64 = input.num()?;
    let body_clearance: f64 = input.num()?;
    let config = LayeredClothConfig {
        gravity: Vec3::NEG_Z * 9.81,
        substeps,
        iterations,
        clearance: clearance as f32,
        body_clearance: body_clearance as f32,
        ..Default::default()
    };
    if [config.clearance, config.body_clearance]
        .iter()
        .any(|&x| !x.is_finite() || x < 0.)
    {
        return Err("invalid contact clearance");
    }
    if !(1..=64).contains(&layers) || body > 1 || steps == 0 || substeps == 0 {
        return Err("invalid header");
    }
    let meshes = (0..layers + body)
        .map(|i| input.mesh(i == layers))
        .collect::<Result<Vec<_>>>()?;
    let initial = meshes
        .iter()
        .map(|m| input.points(m.rest.len()))
        .collect::<Result<Vec<_>>>()?;
    let init = Instant::now();
    let mut cloth = Vec::new();
    for (m, p) in meshes.iter().zip(&initial).take(layers) {
        let mut sheet = ClothLayer::from_mesh(&m.rest, p, m.faces.clone(), m.f)?;
        for &v in &m.pins {
            sheet.pin(v);
        }
        cloth.push(sheet);
    }
    let collider = if body == 1 {
        let b = BodyCollider::new(&initial[layers], meshes[layers].faces.clone())?;
        if !b.is_closed() {
            return Err("body must be closed and consistently wound");
        }
        Some(b)
    } else {
        None
    };
    let cpu = CpuRayonBackend::new();
    let mut solver = if audit == 1 {
        Solver::Audit
    } else if cols != 0 {
        let m = &meshes[0];
        if layers != 1
            || body != 0
            || cols < 2
            || cols > m.rest.len() / 2
            || m.rest.len() % cols != 0
        {
            return Err("bad grid");
        }
        let rows = m.rest.len() / cols;
        let size = Vec2::new(
            m.rest[0].distance(m.rest[1]) * (cols - 1) as f32,
            m.rest[0].distance(m.rest[cols]) * (rows - 1) as f32,
        );
        let mut c = Cloth::new(cols, rows, size, m.f, |p| p.extend(0.))?;
        for (i, &p) in initial[0].iter().enumerate() {
            c.positions.set(i, p);
        }
        for &v in &m.pins {
            c.pin(v % cols, v / cols);
        }
        Solver::Grid(c)
    } else {
        // new() solves contact at rest before frame zero, with no gravity
        // step or time advance. Infeasible placements fail before output.
        Solver::World(LayeredClothWorld::new(config, cloth, collider)?)
    };
    let init_us = init.elapsed().as_micros();
    let mut inspector = inspect::Inspector::new(&meshes, layers, clearance, body_clearance);
    let mut prev: Option<Vec<Vec<Vec3>>> = None;
    let mut failed = false;
    for frame in 0..steps {
        let mut pins = Vec::new();
        for (layer, m) in meshes.iter().take(layers).enumerate() {
            let targets = input.points(m.pins.len())?;
            for (&vertex, position) in m.pins.iter().zip(targets) {
                pins.push(PinTarget {
                    layer,
                    vertex,
                    position,
                });
            }
        }
        let target = if body == 1 {
            Some(input.points(meshes[layers].rest.len())?)
        } else {
            None
        };
        if frame == 0
            && audit == 0
            && (pins
                .iter()
                .any(|p| p.position != initial[p.layer][p.vertex])
                || target.as_ref().is_some_and(|v| v != &initial[layers]))
        {
            return Err("first pin or body target differs from the fixed initial placement");
        }
        let start = Instant::now();
        let mut pairs = 0;
        let mut searches = 0;
        let mut pos = match &mut solver {
            Solver::Audit => meshes[..layers]
                .iter()
                .map(|m| input.points(m.rest.len()))
                .collect::<Result<Vec<_>>>()?,
            Solver::Grid(c) => {
                if let Some(old) = &prev {
                    for s in 1..=substeps {
                        for p in &pins {
                            let x = if s == substeps {
                                p.position
                            } else {
                                old[0][p.vertex].lerp(p.position, s as f32 / substeps as f32)
                            };
                            c.positions.set(p.vertex, x);
                        }
                        c.step_with(
                            &cpu,
                            ClothStep {
                                dt: dt / substeps as f32,
                                substeps: 1,
                                gravity: config.gravity,
                                ..Default::default()
                            },
                            |_| Vec3::ZERO,
                            |_| SdfSample::new(f32::INFINITY, 0),
                        )?;
                    }
                }
                vec![(0..meshes[0].rest.len())
                    .map(|i| c.positions.get(i))
                    .collect()]
            }
            Solver::World(w) => {
                if frame != 0 {
                    let report = w.step(
                        &cpu,
                        LayeredClothStep {
                            dt,
                            body: target.as_deref(),
                            pins: &pins,
                        },
                    )?;
                    pairs = report.pairs;
                    searches = report.searches;
                }
                (0..layers)
                    .map(|i| w.positions(i).iter().map(|p| p.as_vec3()).collect())
                    .collect()
            }
        };
        let solve_us = start.elapsed().as_micros() + if frame == 0 { init_us } else { 0 };
        if let Some(p) = target {
            pos.push(p);
        }
        let start = Instant::now();
        let pin = pins
            .iter()
            .map(|p| {
                pos[p.layer][p.vertex]
                    .as_dvec3()
                    .distance(p.position.as_dvec3())
            })
            .fold(0., f64::max);
        let inspect::Report {
            hits,
            swept,
            strain,
            thickness,
            thickness_swept,
            below_target,
            below_target_swept,
            minimum,
            gap,
        } = inspector.inspect(&pos, frame != 0)?;
        let distances = |values: [Option<f64>; 3]| {
            values
                .map(|d| d.map_or_else(|| "null".to_owned(), |x| x.to_string()))
                .join(",")
        };
        let minimum_m = distances(minimum);
        let gap_m = distances(gap);
        let inspect_us = start.elapsed().as_micros();
        let xyz: Vec<_> = pos[..layers]
            .iter()
            .map(|p| p.iter().map(|v| v.to_array()).collect::<Vec<_>>())
            .collect();
        println!(
            r#"{{"index":{frame},"hits":{hits:?},"swept":{swept:?},"thickness":{thickness:?},"thickness_swept":{thickness_swept:?},"below_target":{below_target:?},"below_target_swept":{below_target_swept:?},"minimum_m":[{minimum_m}],"gap_m":[{gap_m}],"pin":{pin},"strain":{strain},"pairs":{pairs},"searches":{searches},"solve_us":{solve_us},"inspect_us":{inspect_us},"xyz":{xyz:?}}}"#
        );
        if hits != [0; 3]
            || swept != [0; 3]
            || thickness != [0; 3]
            || thickness_swept != [0; 3]
            || gap.iter().flatten().any(|&g| g < 0.)
            || pin > pin_limit
            || strain > strain_limit
        {
            // Inspection of an existing cache must cover later frames too.
            // A live solve stops immediately before it can advance a rejected state.
            if audit == 0 {
                return Err("garment QA failed");
            }
            failed = true;
        }
        prev = Some(pos);
    }
    if failed {
        return Err("garment QA failed");
    }
    if input.0.next().is_some() {
        return Err("unexpected trailing data");
    }
    Ok(())
}
fn main() {
    let mut s = String::new();
    if io::stdin().read_to_string(&mut s).is_err() {
        std::process::exit(2)
    }
    if let Err(msg) = run(&mut Input(s.split_whitespace())) {
        eprintln!("{msg}");
        std::process::exit(2)
    }
}
