// Use the pinned engine's continuous separating-plane test and box tree.
// The solver itself checks the path of its iterates, not linear cache playback.
use crate::contact::{meet, Bounds, Tree};
use crate::Mesh;
use glam::{DVec3, Vec3};
use rayon::prelude::*;
use symplect3d::cloth::{count_mesh_intersections, count_points_inside, count_self_intersections};

pub struct Motion<'a> {
    mesh: &'a Mesh,
    old: Vec<DVec3>,
    new: Vec<DVec3>,
    faces: Tree,
    edges: Tree,
}

impl<'a> Motion<'a> {
    pub fn new(mesh: &'a Mesh, start: &[Vec3], end: &[Vec3]) -> Self {
        let convert = |p: &[Vec3]| p.iter().map(|v| v.as_dvec3()).collect::<Vec<_>>();
        let (old, new) = (convert(start), convert(end));
        let bounds = |ids: &[u32]| Some(box_for(&old, &new, ids));
        let faces = Tree::new(mesh.faces.iter().map(|t| bounds(t)));
        let edges = Tree::new(mesh.edges.iter().map(|e| bounds(e)));
        Self {
            mesh,
            old,
            new,
            faces,
            edges,
        }
    }

    fn vertex_hits(&self, other: &Self, same: bool) -> usize {
        (0..self.new.len())
            .into_par_iter()
            .with_min_len(512)
            .map_init(Vec::new, |hits, i| {
                let id = i as u32;
                other
                    .faces
                    .query(&box_for(&self.old, &self.new, &[id]), hits);
                hits.iter()
                    .filter(|&&j| {
                        let tri = other.mesh.faces[j as usize];
                        if same && tri.contains(&id) {
                            return false;
                        }
                        let corners = |a: &[DVec3], b: &[DVec3]| {
                            let [x, y, z] = tri.map(|k| b[k as usize]);
                            [a[i], x, y, z]
                        };
                        meet(
                            &corners(&self.old, &other.old),
                            &corners(&self.new, &other.new),
                            1,
                        )
                    })
                    .count()
            })
            .sum()
    }

    fn swept(&self, other: &Self, same: bool) -> usize {
        let vertices = self.vertex_hits(other, same)
            + if same {
                0
            } else {
                other.vertex_hits(self, false)
            };
        vertices
            + self
                .mesh
                .edges
                .par_iter()
                .enumerate()
                .with_min_len(512)
                .map_init(Vec::new, |hits, (i, e)| {
                    other.edges.query(&box_for(&self.old, &self.new, e), hits);
                    hits.iter()
                        .filter(|&&j| {
                            let f = other.mesh.edges[j as usize];
                            if same && (j as usize <= i || f.iter().any(|k| e.contains(k))) {
                                return false;
                            }
                            let corners = |a: &[DVec3], b: &[DVec3]| {
                                let [x, y] = e.map(|k| a[k as usize]);
                                let [z, w] = f.map(|k| b[k as usize]);
                                [x, y, z, w]
                            };
                            meet(
                                &corners(&self.old, &other.old),
                                &corners(&self.new, &other.new),
                                2,
                            )
                        })
                        .count()
                })
                .sum::<usize>()
    }
}

fn box_for(a: &[DVec3], b: &[DVec3], ids: &[u32]) -> Bounds {
    Bounds::of(ids.iter().flat_map(|&k| [a[k as usize], b[k as usize]]))
}

// body, inter-layer, self. Swept counts are feature events, not triangle counts.
pub fn inspect(
    meshes: &[Mesh],
    layers: usize,
    old: Option<&[Vec<Vec3>]>,
    new: &[Vec<Vec3>],
) -> Result<([usize; 3], [usize; 3], f64), &'static str> {
    let mut static_hits = [0; 3];
    let mut swept_hits = [0; 3];
    let mut strain = 0.0_f64;
    let motions = old.map(|prev| {
        meshes
            .iter()
            .enumerate()
            .map(|(i, m)| Motion::new(m, &prev[i], &new[i]))
            .collect::<Vec<_>>()
    });
    for (i, m) in meshes.iter().enumerate() {
        let pos = &new[i];
        for face in &m.faces {
            let [a, b, c] = face.map(|v| pos[v as usize].as_dvec3());
            if (b - a).cross(c - a).length_squared() <= 1e-28 {
                return Err("collapsed triangle");
            }
        }
        if i == layers {
            continue;
        }
        for &[a, b] in &m.edges {
            let length = |p: &[Vec3]| p[a as usize].as_dvec3().distance(p[b as usize].as_dvec3());
            // Norms of linearly interpolated edges (and pin errors) are convex.
            // Their maxima over the interval occur at the saved endpoints.
            strain = strain.max(length(pos) / length(&m.rest) - 1.);
        }
        for j in i..meshes.len() {
            let kind = if j == layers {
                0
            } else if i == j {
                2
            } else {
                1
            };
            if i == j {
                static_hits[kind] += count_self_intersections(pos, &m.faces)?;
            } else {
                let other = (&new[j][..], &meshes[j].faces[..]);
                static_hits[kind] += count_mesh_intersections((pos, &m.faces), other)?;
                if j == layers {
                    static_hits[0] += count_points_inside(pos, other)?;
                }
            }
            if let Some(ref paths) = motions {
                swept_hits[kind] += paths[i].swept(&paths[j], i == j);
            }
        }
    }
    Ok((static_hits, swept_hits, strain))
}
