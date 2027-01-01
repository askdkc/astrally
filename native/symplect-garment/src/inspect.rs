// Audit the actual f32 cache, independently of the solver's iteration paths.
use crate::contact::{
    breaches, contact_distances, gap, inside_hits, meet, mesh_hits, self_hits, Bounds, Tree,
};
use crate::Mesh;
use glam::{DVec3, Vec3};

// One partition per mesh for the entire sequence. A swept box also contains
// the current pose, so intersection, containment and distance share the trees.
struct Motion<'a> {
    mesh: &'a Mesh,
    old: Vec<DVec3>,
    new: Vec<DVec3>,
    faces: Tree,
    edges: Tree,
}

impl<'a> Motion<'a> {
    fn new(mesh: &'a Mesh) -> Self {
        let rest: Vec<_> = mesh.rest.iter().map(|v| v.as_dvec3()).collect();
        Self {
            faces: Tree::over(&rest, &mesh.faces),
            edges: Tree::over(&rest, &mesh.edges),
            mesh,
            old: rest.clone(),
            new: rest,
        }
    }

    fn update(&mut self, pos: &[Vec3], swept: bool) -> Result<(), &'static str> {
        std::mem::swap(&mut self.old, &mut self.new);
        for (p, v) in self.new.iter_mut().zip(pos) {
            *p = v.as_dvec3();
        }
        if !swept {
            self.old.copy_from_slice(&self.new);
        }
        for face in &self.mesh.faces {
            let [a, b, c] = face.map(|v| self.new[v as usize]);
            if (b - a).cross(c - a).length_squared() <= 1e-28 {
                return Err("collapsed triangle");
            }
        }
        let bounds = |ids: &[u32]| {
            Bounds::of(
                ids.iter()
                    .flat_map(|&k| [self.old[k as usize], self.new[k as usize]]),
            )
        };
        self.faces.refit(|i| bounds(&self.mesh.faces[i]));
        self.edges.refit(|i| bounds(&self.mesh.edges[i]));
        Ok(())
    }

    fn features(&self, other: &Self, same: bool, edges: bool, test: &mut Test) {
        let (tree, count) = if edges {
            (&other.edges, self.mesh.edges.len())
        } else {
            (&other.faces, self.new.len())
        };
        let mut hits = Vec::new();
        for i in 0..count {
            let vertex = [i as u32];
            let a: &[u32] = if edges { &self.mesh.edges[i] } else { &vertex };
            let bounds = Bounds::of(
                a.iter()
                    .flat_map(|&k| [self.old[k as usize], self.new[k as usize]]),
            );
            // The current best is an upper bound for the nearest distance.
            // Keep the larger target radius even after finding a violation.
            tree.within(&bounds, test.minimum.max(test.target), &mut hits);
            for &j in &hits {
                let b: &[u32] = if edges {
                    if same && j as usize <= i {
                        continue;
                    }
                    &other.mesh.edges[j as usize]
                } else {
                    &other.mesh.faces[j as usize]
                };
                if same && a.iter().any(|v| b.contains(v)) {
                    continue;
                }
                let corners = |left: &[DVec3], right: &[DVec3]| {
                    std::array::from_fn(|k| {
                        if k < a.len() {
                            left[a[k] as usize]
                        } else {
                            right[b[k - a.len()] as usize]
                        }
                    })
                };
                let end = corners(&self.new, &other.new);
                let split = a.len() as u8;
                let distance = gap(end, split).distance;
                test.minimum = test.minimum.min(distance);
                test.penetrations += usize::from(distance < test.floor);
                test.below_target += usize::from(distance < test.target);
                if test.swept {
                    let start = corners(&self.old, &other.old);
                    let rhs = Bounds::of(
                        b.iter()
                            .flat_map(|&k| [other.old[k as usize], other.new[k as usize]]),
                    );
                    if bounds.meets(&rhs) && meet(&start, &end, split) {
                        test.crossings += 1;
                    }
                    // One partition serves both offsets. A physical breach
                    // also misses the target. A target miss alone is advisory.
                    if bounds.grown(test.target).meets(&rhs) {
                        let penetrates = distance < test.floor
                            || (bounds.grown(test.floor).meets(&rhs)
                                && breaches(start, end, split, test.floor));
                        test.breaches += usize::from(penetrates);
                        test.below_target_swept += usize::from(
                            penetrates
                                || distance < test.target
                                || (test.target > test.floor
                                    && breaches(start, end, split, test.target)),
                        );
                    }
                }
            }
        }
    }
}

struct Test {
    floor: f64,
    target: f64,
    below_target: usize,
    below_target_swept: usize,
    swept: bool,
    minimum: f64,
    penetrations: usize,
    crossings: usize,
    breaches: usize,
}

// Body, inter-layer, self. Thickness events count nonincident VF and EE pairs.
#[derive(Default)]
pub struct Report {
    pub hits: [usize; 3],
    pub swept: [usize; 3],
    pub thickness: [usize; 3],
    pub thickness_swept: [usize; 3],
    pub below_target: [usize; 3],
    pub below_target_swept: [usize; 3],
    pub minimum: [Option<f64>; 3],
    pub gap: [Option<f64>; 3],
    pub strain: f64,
}

pub struct Inspector<'a> {
    paths: Vec<Motion<'a>>,
    layers: usize,
    clearance: f64,
    body_clearance: f64,
}

impl<'a> Inspector<'a> {
    pub fn new(meshes: &'a [Mesh], layers: usize, clearance: f64, body_clearance: f64) -> Self {
        Self {
            paths: meshes.iter().map(Motion::new).collect(),
            layers,
            clearance,
            body_clearance,
        }
    }

    pub fn inspect(&mut self, pos: &[Vec<Vec3>], swept: bool) -> Result<Report, &'static str> {
        let mut report = Report::default();
        for (m, p) in self.paths.iter_mut().zip(pos) {
            m.update(p, swept)?;
        }
        for (i, a) in self.paths.iter().take(self.layers).enumerate() {
            for &[x, y] in &a.mesh.edges {
                let (x, y) = (x as usize, y as usize);
                let rest = a.mesh.rest[x]
                    .as_dvec3()
                    .distance(a.mesh.rest[y].as_dvec3());
                // The norm of an affine edge attains its maximum at an endpoint.
                report.strain = report.strain.max(a.new[x].distance(a.new[y]) / rest - 1.);
            }
            for (j, b) in self.paths.iter().enumerate().skip(i) {
                let body = j == self.layers;
                let kind = if body {
                    0
                } else if i == j {
                    2
                } else {
                    1
                };
                let crossed = if i == j {
                    self_hits(&a.new, &a.mesh.faces, &a.faces)
                } else {
                    mesh_hits(&a.new, &a.mesh.faces, &b.new, &b.mesh.faces, &b.faces)
                };
                report.hits[kind] += crossed;
                if body {
                    report.hits[0] += inside_hits(&a.new, &b.new, &b.mesh.faces, &b.faces);
                }
                let (floor, target) = contact_distances(
                    a.mesh.thickness_m,
                    (!body).then_some(b.mesh.thickness_m),
                    self.clearance,
                    self.body_clearance,
                );
                // Round the authored target once to cache precision. Adding
                // 0.5 and 0.2 mm after separate f32 conversions overstates it.
                let target = floor.max(f64::from(target as f32));
                // For disjoint triangles the minimum is attained by a VF or EE
                // pair. An edge piercing a face interior instead gives zero.
                let mut test = Test {
                    floor,
                    target,
                    below_target: 0,
                    below_target_swept: 0,
                    swept,
                    minimum: if crossed > 0 { 0. } else { f64::INFINITY },
                    penetrations: 0,
                    crossings: 0,
                    breaches: 0,
                };
                a.features(b, i == j, false, &mut test);
                if i != j {
                    b.features(a, false, false, &mut test);
                }
                a.features(b, i == j, true, &mut test);
                report.swept[kind] += test.crossings;
                report.thickness[kind] += test.penetrations;
                report.thickness_swept[kind] += test.breaches;
                report.below_target[kind] += test.below_target;
                report.below_target_swept[kind] += test.below_target_swept;
                if test.minimum.is_finite() {
                    for (slot, value) in [
                        (&mut report.minimum[kind], test.minimum),
                        (&mut report.gap[kind], test.minimum - floor),
                    ] {
                        *slot = Some(slot.map_or(value, |old| old.min(value)));
                    }
                }
            }
        }
        Ok(report)
    }
}
