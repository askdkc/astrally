//! Triangle meshes with smooth shading normals, thin shells of open sheets and surfaces of
//! choppy waves.
//!
//! A [TriangleMesh] is a [TriangleBvh] with the attributes of its vertices. Its hits keep
//! the normal of the triangle apart from the interpolated one, and [TriangleMesh::shadow_origin]
//! lifts the start of a shadow ray off the flat triangle towards the smooth surface, so that
//! a coarse mesh does not cast a saw-toothed terminator on itself.
//!
//! ```
//! use symplect3d::glam::Vec3;
//! use symplect3d::math::Ray;
//! use symplect3d::mesh::TriangleMesh;
//!
//! let positions = vec![Vec3::ZERO, Vec3::X, Vec3::Y];
//! let mesh = TriangleMesh::new(positions, vec![[0, 1, 2]], 3)?;
//! let ray = Ray::new(Vec3::new(0.25, 0.25, 2.0), Vec3::NEG_Z);
//! let hit = mesh.intersect(&ray, 10.0).ok_or_else(|| std::io::Error::other("a miss"))?;
//! assert_eq!((hit.hit.t, hit.geometric_normal, hit.hit.surface_id), (2.0, Vec3::Z, 3));
//! assert!(mesh.shadow_origin(&hit, Vec3::Z).z > 0.0);
//! # Ok::<(), std::io::Error>(())
//! ```

use std::io::{self, ErrorKind};

use glam::{DVec3, Vec2, Vec3};

use crate::backend::{ComputeBackend, CpuRayonBackend};
use crate::bvh::TriangleBvh;
use crate::cloth::{ClothMesh, ClothWeave};
use crate::math::{max, min, Ray};
use crate::sdf::Hit;
use crate::sea::{ChoppyFrame, ChoppySample};

/// Largest number of grid cells of a [wave_mesh].
pub const MAX_WAVE_CELLS: usize = 1 << 22;
/// Largest number of [SprayPoint]s that a [wave_mesh] returns.
pub const MAX_SPRAY: usize = 1 << 16;
/// Largest coordinate of a vertex in m, see [crate::bvh::ray_triangle].
const MAX_COORDINATE: f32 = 1e18;
/// The start of a shadow ray leaves its triangle by this fraction of the size of the
/// numbers involved, far more than their rounding.
const LIFT: f32 = 32.0 * f32::EPSILON;

/// The nearest hit of a ray on a [TriangleMesh].
#[derive(Debug, Clone, Copy)]
pub struct MeshHit {
    /// The record that the renderer takes. Its normal is [MeshHit::shading_normal].
    pub hit: Hit,
    /// Unit normal of the flat triangle, on the side from which its corners run
    /// counterclockwise. It does not turn towards the ray.
    pub geometric_normal: Vec3,
    /// Unit normal interpolated from the vertices, for shading only. It is the geometric
    /// one if the mesh has no normals or they cancel.
    pub shading_normal: Vec3,
    /// Interpolated texture coordinates, if the mesh has them.
    pub uv: Option<Vec2>,
    /// Unit direction at right angles to the shading normal, interpolated from the tangents
    /// of the vertices. `None` if the mesh has none or they give no direction.
    pub tangent: Option<Vec3>,
    /// Index of the triangle. Of hits at the same distance the lowest index wins.
    pub triangle_id: u32,
    /// Weights of the second and third corner.
    pub bary: Vec2,
}

/// How the edges of a mesh join, see [TriangleMesh::edges]. Vertices at the same position
/// count as one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EdgeReport {
    /// Edges of one triangle only.
    pub boundary: usize,
    /// Edges of more than two triangles.
    pub non_manifold: usize,
    /// Edges of two triangles that run along them the same way, so their sides disagree.
    pub misoriented: usize,
}

/// A triangle mesh that rays can hit, from both sides of every triangle.
///
/// Triangles that share a vertex, or vertices with the same position, have no gap between
/// them. Builds and hits have the same bits on any number of threads and every platform.
#[derive(Debug, Clone)]
pub struct TriangleMesh {
    positions: Vec<Vec3>,
    triangles: Vec<[u32; 3]>,
    /// Empty or one per vertex, like the next two.
    normals: Vec<Vec3>,
    uvs: Vec<Vec2>,
    tangents: Vec<Vec3>,
    surface_id: u16,
    offset_limit: f32,
    tree: TriangleBvh,
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

/// The unit normal of a triangle, or `None` if its corners lie on one line or nearly so.
/// A needle with two long sides and one very short side is a triangle.
fn face_normal([a, b, c]: [Vec3; 3]) -> Option<Vec3> {
    let (ab, ac) = (b.as_dvec3() - a.as_dvec3(), c.as_dvec3() - a.as_dvec3());
    let cross = ab.cross(ac);
    let area2 = cross.length_squared();
    // The squared sine of the largest angle, between the two shortest sides. The same for
    // every order of the corners, and small only if they are close to one line.
    let mut sides = [
        ab.length_squared(),
        ac.length_squared(),
        (c.as_dvec3() - b.as_dvec3()).length_squared(),
    ];
    sides.sort_unstable_by(f64::total_cmp);
    (area2 > 1e-14 * sides[0] * sides[1]).then(|| (cross / area2.sqrt()).as_vec3())
}

fn usable(p: Vec3) -> bool {
    p.is_finite() && p.abs().max_element() <= MAX_COORDINATE
}

impl TriangleMesh {
    /// A mesh without normals, built on the calling thread. A triangle holds three indices
    /// into `positions`.
    ///
    /// The error is [ErrorKind::InvalidInput] for an index out of range, a coordinate that
    /// is not finite or larger than 1e18, and a triangle without area.
    pub fn new(
        positions: Vec<Vec3>,
        triangles: Vec<[u32; 3]>,
        surface_id: u16,
    ) -> io::Result<Self> {
        Self::check(&positions, &triangles)?;
        let tree = TriangleBvh::new(&positions, &triangles)?;
        Ok(Self::assemble(positions, triangles, surface_id, tree))
    }

    /// [Self::new] with the tree built on the threads of a backend. It has the same bits.
    pub fn new_with<B: ComputeBackend + ?Sized>(
        backend: &B,
        positions: Vec<Vec3>,
        triangles: Vec<[u32; 3]>,
        surface_id: u16,
    ) -> io::Result<Self> {
        Self::check(&positions, &triangles)?;
        let tree = TriangleBvh::new_with(backend, &positions, &triangles)?;
        Ok(Self::assemble(positions, triangles, surface_id, tree))
    }

    fn check(positions: &[Vec3], triangles: &[[u32; 3]]) -> io::Result<()> {
        if !positions.iter().all(|&p| usable(p)) {
            return Err(invalid(
                "mesh positions must be finite and no larger than 1e18",
            ));
        }
        for triangle in triangles {
            let [Some(&a), Some(&b), Some(&c)] = triangle.map(|i| positions.get(i as usize)) else {
                return Err(invalid("a mesh triangle has an index out of range"));
            };
            if face_normal([a, b, c]).is_none() {
                return Err(invalid("a mesh triangle has no area"));
            }
        }
        Ok(())
    }

    fn assemble(
        positions: Vec<Vec3>,
        triangles: Vec<[u32; 3]>,
        surface_id: u16,
        tree: TriangleBvh,
    ) -> Self {
        Self {
            positions,
            triangles,
            normals: Vec::new(),
            uvs: Vec::new(),
            tangents: Vec::new(),
            surface_id,
            offset_limit: f32::INFINITY,
            tree,
        }
    }

    /// The mesh of a cloth with its normals, fabric coordinates and warp directions, from
    /// [crate::cloth::Cloth::refined_mesh_with_weave]. It is an open sheet, see
    /// [Self::thin_shell].
    pub fn from_cloth(mesh: &ClothMesh, weave: &ClothWeave, surface_id: u16) -> io::Result<Self> {
        Self::new(mesh.positions.clone(), mesh.triangles.clone(), surface_id)?
            .with_normals(mesh.normals.clone())?
            .with_uvs(weave.uvs.clone())?
            .with_tangents(weave.tangents.clone())
    }

    fn directions(&self, mut list: Vec<Vec3>) -> io::Result<Vec<Vec3>> {
        if list.len() != self.positions.len() || !list.iter().all(|v| v.is_finite()) {
            return Err(invalid("a mesh needs one finite direction per vertex"));
        }
        for v in &mut list {
            *v = v.normalize_or_zero();
        }
        Ok(list)
    }

    /// Shade with these normals, one per vertex, of any length. A zero normal gives no
    /// direction of its own.
    pub fn with_normals(mut self, normals: Vec<Vec3>) -> io::Result<Self> {
        self.normals = self.directions(normals)?;
        Ok(self)
    }

    /// Normals from the triangles around each vertex index, weighted by their areas. Sharp
    /// edges stay sharp only where their triangles use different indices.
    pub fn with_smooth_normals(mut self) -> Self {
        let mut sums = vec![DVec3::ZERO; self.positions.len()];
        for triangle in &self.triangles {
            let [a, b, c] = self.corners_of(triangle).map(|p| p.as_dvec3());
            let area = (b - a).cross(c - a);
            for &i in triangle {
                sums[i as usize] += area;
            }
        }
        self.normals = sums
            .into_iter()
            .map(|n| n.normalize_or_zero().as_vec3())
            .collect();
        self
    }

    /// One pair of texture coordinates per vertex.
    pub fn with_uvs(mut self, uvs: Vec<Vec2>) -> io::Result<Self> {
        if uvs.len() != self.positions.len() || !uvs.iter().all(|v| v.is_finite()) {
            return Err(invalid("a mesh needs one finite uv per vertex"));
        }
        self.uvs = uvs;
        Ok(self)
    }

    /// One tangent per vertex, of any length.
    pub fn with_tangents(mut self, tangents: Vec<Vec3>) -> io::Result<Self> {
        self.tangents = self.directions(tangents)?;
        Ok(self)
    }

    /// The most that [Self::shadow_origin] may move towards the smooth surface, in m. Set
    /// it to the thickness of a thin object. There is no limit by default.
    pub fn with_shadow_offset_limit(mut self, limit: f32) -> io::Result<Self> {
        if limit.is_nan() || limit < 0.0 {
            return Err(invalid("a shadow offset limit must not be negative"));
        }
        self.offset_limit = limit;
        Ok(self)
    }

    /// Vertex positions.
    pub fn positions(&self) -> &[Vec3] {
        &self.positions
    }

    /// Indices of the corners of every triangle.
    pub fn triangles(&self) -> &[[u32; 3]] {
        &self.triangles
    }

    /// Unit or zero normals of the vertices, or nothing.
    pub fn normals(&self) -> &[Vec3] {
        &self.normals
    }

    /// Texture coordinates of the vertices, or nothing.
    pub fn uvs(&self) -> &[Vec2] {
        &self.uvs
    }

    /// Unit or zero tangents of the vertices, or nothing.
    pub fn tangents(&self) -> &[Vec3] {
        &self.tangents
    }

    #[inline]
    fn corners_of(&self, triangle: &[u32; 3]) -> [Vec3; 3] {
        triangle.map(|i| self.positions[i as usize])
    }

    /// The nearest hit with `0 < t < t_max`. See [TriangleBvh::closest].
    pub fn intersect(&self, ray: &Ray, t_max: f32) -> Option<MeshHit> {
        let (t, triangle_id, (u, v)) = self.tree.closest(ray, t_max)?;
        let triangle = &self.triangles[triangle_id as usize];
        let geometric_normal = face_normal(self.corners_of(triangle))?;
        let w = 1.0 - u - v;
        let mix = |list: &[Vec3]| {
            let [a, b, c] = triangle.map(|i| list[i as usize]);
            a * w + b * u + c * v
        };
        let shading_normal = if self.normals.is_empty() {
            geometric_normal
        } else {
            mix(&self.normals).normalize_or(geometric_normal)
        };
        let tangent = (!self.tangents.is_empty())
            .then(|| mix(&self.tangents))
            .map(|d| (d - shading_normal * d.dot(shading_normal)).normalize_or_zero())
            .filter(|&d| d != Vec3::ZERO);
        let uv = (!self.uvs.is_empty()).then(|| {
            let [a, b, c] = triangle.map(|i| self.uvs[i as usize]);
            a * w + b * u + c * v
        });
        Some(MeshHit {
            hit: Hit {
                t,
                position: ray.at(t),
                normal: shading_normal,
                surface_id: self.surface_id,
            },
            geometric_normal,
            shading_normal,
            uv,
            tangent,
            triangle_id,
            bary: Vec2::new(u, v),
        })
    }

    /// True if the ray hits any triangle with `0 < t < t_max`.
    pub fn occluded(&self, ray: &Ray, t_max: f32) -> bool {
        self.tree.any(ray, t_max)
    }

    /// Where to start a ray from a hit towards a light in the direction `light_dir`.
    ///
    /// The point leaves the flat triangle on the side of the shading normal where the light
    /// is. Towards that side it also moves to the mean of its projections onto the tangent
    /// planes of the three vertices (Hanika, "Hacking the Shadow Terminator", Ray Tracing
    /// Gems II, 2021), which lies on or above a convex smooth surface. So the mesh does not
    /// shadow itself in facets where its shading normal still faces the light. A concave
    /// region and a mesh without normals move only off their triangle.
    ///
    /// The move is at most the limit of [Self::with_shadow_offset_limit]. Both the step off
    /// the triangle and the move stop half way to any other triangle that lies on them, so
    /// they cannot jump through a second layer and let light through. A layer closer than
    /// the rounding of the coordinates, about 5e-7 of their size, is not told apart from
    /// the triangle of the hit.
    ///
    /// `hit` must come from this mesh. Use it for this light only.
    pub fn shadow_origin(&self, hit: &MeshHit, light_dir: Vec3) -> Vec3 {
        let triangle = &self.triangles[hit.triangle_id as usize];
        let corners = self.corners_of(triangle);
        let [a, b, c] = corners;
        let (u, v) = (hit.bary.x, hit.bary.y);
        let weights = [1.0 - u - v, u, v];
        // From the corners, which has less rounding error than `t` along the camera ray.
        let point = a * weights[0] + b * weights[1] + c * weights[2];
        let side = if light_dir.dot(hit.shading_normal) < 0.0 {
            -1.0
        } else {
            1.0
        };
        let face = hit.geometric_normal * side;
        let size = corners
            .iter()
            .map(|p| p.abs().max_element())
            .chain([(b - a).abs().max_element(), (c - a).abs().max_element()])
            .fold(0.0, max);
        // Another layer may lie closer than the step off the triangle. Look for one from just
        // above the rounding error of the point. Triangles in the plane of this one, such as
        // its neighbours in a flat part or a second side, are not another layer.
        let mut lift = size * LIFT;
        let floor = size * (LIFT / 8.0);
        let probe = Ray::new(point + face * floor, face);
        let origin = a.as_dvec3();
        let plane = (b.as_dvec3() - origin)
            .cross(c.as_dvec3() - origin)
            .normalize();
        let off_plane = |triangle: u32| {
            self.corners_of(&self.triangles[triangle as usize])
                .iter()
                .any(|p| (p.as_dvec3() - origin).dot(plane).abs() > f64::from(floor))
        };
        if let Some((t, ..)) = self.tree.closest_where(&probe, 2.0 * lift, off_plane) {
            lift = min(lift, 0.5 * (floor + t));
        }
        let lifted = point + face * lift;

        let mut offset = Vec3::ZERO;
        if !self.normals.is_empty() {
            for ((&i, corner), weight) in triangle.iter().zip(corners).zip(weights) {
                let normal = self.normals[i as usize] * side;
                // A normal on the far side of the triangle would pull the point into it.
                let below = (point - corner).dot(normal);
                if normal.dot(face) > 0.0 && below < 0.0 {
                    offset -= normal * (below * weight);
                }
            }
        }
        let mut length = offset.length();
        if length > self.offset_limit {
            offset *= self.offset_limit / length;
            length = self.offset_limit;
        }
        if length > 0.0 {
            let way = Ray::new(lifted, offset);
            if let Some((t, ..)) = self.tree.closest(&way, length) {
                offset = way.dir * (0.5 * t);
            }
        }
        lifted + offset
    }

    /// True if the mesh itself hides a light in the direction `light_dir` and at `distance`
    /// from the hit, which may be infinite. See [Self::shadow_origin].
    pub fn shadowed(&self, hit: &MeshHit, light_dir: Vec3, distance: f32) -> bool {
        let ray = Ray::new(self.shadow_origin(hit, light_dir), light_dir);
        self.occluded(&ray, distance)
    }

    /// The same number for all vertices at the same position, and how many there are.
    fn weld(&self) -> (Vec<u32>, usize) {
        // Adding zero turns -0.0 into 0.0.
        let key = |i: u32| {
            (self.positions[i as usize] + 0.0)
                .to_array()
                .map(f32::to_bits)
        };
        let mut order: Vec<u32> = (0..self.positions.len() as u32).collect();
        order.sort_unstable_by_key(|&i| (key(i), i));
        let mut ids = vec![0; order.len()];
        let mut count = 0;
        for (at, &i) in order.iter().enumerate() {
            if at == 0 || key(order[at - 1]) != key(i) {
                count += 1;
            }
            ids[i as usize] = count as u32 - 1;
        }
        (ids, count)
    }

    /// Every side of every triangle as its welded ends in ascending order, whether it runs
    /// that way, and its number: `3 * triangle + side`. Sorted by the ends.
    fn sides(&self, ids: &[u32]) -> Vec<(u32, u32, bool, usize)> {
        let mut sides = Vec::with_capacity(3 * self.triangles.len());
        for (t, triangle) in self.triangles.iter().enumerate() {
            for side in 0..3 {
                let a = ids[triangle[side] as usize];
                let b = ids[triangle[(side + 1) % 3] as usize];
                sides.push((a.min(b), a.max(b), a < b, 3 * t + side));
            }
        }
        sides.sort_unstable();
        sides
    }

    /// Counts the edges that keep the mesh from being a closed, consistently oriented
    /// surface. It does not look for triangles that cross or vertices where two surfaces
    /// touch.
    pub fn edges(&self) -> EdgeReport {
        let mut report = EdgeReport {
            boundary: 0,
            non_manifold: 0,
            misoriented: 0,
        };
        let sides = self.sides(&self.weld().0);
        let mut at = 0;
        while at < sides.len() {
            let (a, b, ..) = sides[at];
            let end = at
                + sides[at..]
                    .iter()
                    .take_while(|s| (s.0, s.1) == (a, b))
                    .count();
            match &sides[at..end] {
                [_] => report.boundary += 1,
                [first, second] => report.misoriented += usize::from(first.2 == second.2),
                _ => report.non_manifold += 1,
            }
            at = end;
        }
        report
    }

    /// An error unless every edge joins two triangles that agree on which side is which.
    /// See [Self::edges].
    pub fn check_closed(&self) -> io::Result<()> {
        let report = self.edges();
        if report.boundary > 0 {
            Err(invalid("the mesh has an open boundary"))
        } else if report.non_manifold > 0 {
            Err(invalid("an edge of the mesh joins more than two triangles"))
        } else if report.misoriented > 0 {
            Err(invalid(
                "neighbouring triangles of the mesh face opposite ways",
            ))
        } else {
            Ok(())
        }
    }

    /// The volume inside a closed mesh in m³, negative if the triangles face inward. It
    /// means nothing for an open mesh.
    pub fn signed_volume(&self) -> f64 {
        // Around a vertex of the mesh, not the far origin, to keep digits.
        let origin = self.positions.first().map_or(DVec3::ZERO, |p| p.as_dvec3());
        let six: f64 = self
            .triangles
            .iter()
            .map(|triangle| {
                let [a, b, c] = self.corners_of(triangle).map(|p| p.as_dvec3() - origin);
                a.dot(b.cross(c))
            })
            .sum();
        six / 6.0
    }

    /// A closed double-sided shell of an open sheet, `thickness` m thick around it.
    ///
    /// Vertices move half the thickness along the mean face normal of the triangles at
    /// their position, to both sides. A flat rim joins the two faces along every boundary
    /// edge, so there is no gap to see through. The triangles are those of the outer face in
    /// their old order, then those of the inner face in the same order, then the rim. Normals,
    /// texture coordinates and tangents carry over, with the normals of the inner face
    /// turned around and none of their own on the rim. The shadow offset limit is the
    /// thickness.
    ///
    /// Where the sheet bends more sharply than about half the thickness, the faces can cross
    /// each other. The error is [ErrorKind::InvalidInput] for a thickness that is not
    /// positive or too small to move the vertices, a sheet with an edge of more than two
    /// triangles or of two that disagree, a vertex whose triangles cancel, and a shell that
    /// would not pass [Self::check_closed], for example because two parts of the sheet
    /// touch at a vertex of their boundaries.
    pub fn thin_shell(&self, thickness: f32) -> io::Result<Self> {
        if !(thickness.is_finite() && thickness > 0.0) {
            return Err(invalid("the thickness of a shell must be positive"));
        }
        let (ids, welded) = self.weld();
        let report = self.edges();
        if report.non_manifold > 0 || report.misoriented > 0 {
            return Err(invalid("a shell needs a consistently oriented sheet"));
        }
        let n = self.positions.len();
        let mut used = vec![false; n];
        let mut sums = vec![DVec3::ZERO; welded];
        for triangle in &self.triangles {
            let [a, b, c] = self.corners_of(triangle).map(|p| p.as_dvec3());
            let area = (b - a).cross(c - a);
            for &i in triangle {
                sums[ids[i as usize] as usize] += area;
                used[i as usize] = true;
            }
        }
        let mut positions = Vec::with_capacity(2 * n);
        for side in [0.5, -0.5] {
            for (i, &p) in self.positions.iter().enumerate() {
                let way = sums[ids[i] as usize].normalize_or_zero();
                if way == DVec3::ZERO && used[i] {
                    return Err(invalid("the triangles at a vertex of the sheet cancel"));
                }
                // The same bits for every vertex at this position.
                positions.push((p + 0.0) + way.as_vec3() * (side * thickness));
            }
        }

        let mut triangles = self.triangles.clone();
        let inner = n as u32;
        triangles.extend(
            self.triangles
                .iter()
                .map(|&[a, b, c]| [a + inner, c + inner, b + inner]),
        );

        let sides = self.sides(&ids);
        let mut rim: Vec<usize> = (0..sides.len())
            .filter(|&at| {
                let same =
                    |other: usize| (sides[other].0, sides[other].1) == (sides[at].0, sides[at].1);
                !((at > 0 && same(at - 1)) || (at + 1 < sides.len() && same(at + 1)))
            })
            .map(|at| sides[at].3)
            .collect();
        rim.sort_unstable();

        // The rim has vertices of its own, so that it can shade flat.
        let mut sources: Vec<usize> = (0..2 * n).collect();
        for side in rim {
            let triangle = self.triangles[side / 3];
            let (a, b) = (triangle[side % 3], triangle[(side + 1) % 3]);
            let first = sources.len() as u32;
            for source in [a, b, a + inner, b + inner] {
                sources.push(source as usize);
                positions.push(positions[source as usize]);
            }
            let [a, b, inner_a, inner_b] = [0, 1, 2, 3].map(|i| first + i);
            triangles.push([b, a, inner_a]);
            triangles.push([b, inner_a, inner_b]);
        }

        let mut shell = Self::new(positions, triangles, self.surface_id)?;
        shell.check_closed().map_err(|_| {
            invalid("the shell would not be closed: parts of the sheet touch each other")
        })?;
        if !self.normals.is_empty() {
            shell.normals = sources
                .iter()
                .enumerate()
                .map(|(at, &source)| match at {
                    _ if at >= 2 * n => Vec3::ZERO,
                    _ if at >= n => -self.normals[source % n],
                    _ => self.normals[source % n],
                })
                .collect();
        }
        if !self.uvs.is_empty() {
            shell.uvs = sources.iter().map(|&s| self.uvs[s % n]).collect();
        }
        if !self.tangents.is_empty() {
            shell.tangents = sources.iter().map(|&s| self.tangents[s % n]).collect();
        }
        shell.offset_limit = thickness;
        Ok(shell)
    }
}

/// What [wave_mesh] samples.
#[derive(Debug, Clone, Copy)]
pub struct WaveGrid {
    /// Lowest x and z of the water at rest, in m.
    pub origin: Vec2,
    /// Extent along x and z in m. Crests move water across these borders.
    pub size: Vec2,
    /// Cells along x and z, at most [MAX_WAVE_CELLS] together.
    pub cells: [usize; 2],
    /// Scale of the horizontal shift from 0 to 4. 0 is the height of the
    /// [crate::sea::SeaFrame]; near 1 the steepest crests of a rough sea fold over.
    pub choppiness: f32,
    /// Vertices with a Jacobian below this seed [SprayPoint]s. 0 marks only folds.
    pub fold_jacobian: f32,
    /// Most spray points to return, at most [MAX_SPRAY].
    pub max_spray: usize,
    pub surface_id: u16,
}

/// A vertex of a [wave_mesh] where the water piles up or folds over, as a seed for spray or
/// foam. It does not move on its own.
#[derive(Debug, Clone, Copy)]
pub struct SprayPoint {
    pub position: Vec3,
    /// Unit normal of the surface there.
    pub normal: Vec3,
    pub jacobian: f32,
}

/// The surface of choppy waves, from [wave_mesh].
#[derive(Debug, Clone)]
pub struct WaveMesh {
    /// Upward triangles with smooth normals, texture coordinates from 0 to 1 and tangents
    /// towards larger `u`. Where crests fold, parts of it overhang and face downward.
    pub mesh: TriangleMesh,
    /// The Jacobian of the horizontal map at every vertex of the grid, row by row along x.
    /// It is 1 on flat water, small in crests and negative where the surface has folded.
    pub jacobians: Vec<f32>,
    /// The points with the smallest Jacobian below the fold limit, smallest first.
    pub spray: Vec<SprayPoint>,
    /// Number of vertices below the fold limit, which may exceed the spray points.
    pub folding: usize,
}

/// Position, upward normal, tangent along x and Jacobian of one sample with choppiness `c`.
fn displaced(rest: Vec2, s: ChoppySample, c: f32) -> (Vec3, Vec3, Vec3, f32) {
    let position = Vec3::new(rest.x + c * s.shift.x, s.height, rest.y + c * s.shift.y);
    let along_x = Vec3::new(1.0 + c * s.shift_dx.x, s.slope.x, c * s.shift_dx.y);
    let along_z = Vec3::new(c * s.shift_dz.x, s.slope.y, 1.0 + c * s.shift_dz.y);
    // Its height is the Jacobian, which may be zero with flat slopes: then face up.
    let normal = along_z.cross(along_x);
    let jacobian = normal.y;
    (
        position,
        normal.normalize_or(Vec3::Y),
        along_x.normalize_or(Vec3::X),
        jacobian,
    )
}

/// The surface of `frame` as a mesh on all CPU cores. See [wave_mesh_with].
pub fn wave_mesh(frame: &ChoppyFrame, grid: WaveGrid) -> io::Result<WaveMesh> {
    wave_mesh_with(&CpuRayonBackend, frame, grid)
}

/// Moves a regular grid of water at rest to where `frame` puts it and builds its mesh, with
/// the same bits on any backend. Unlike a height map it can hold crests that lean over.
/// Triangles that fold to no area at all are left out.
///
/// The error is [ErrorKind::InvalidInput] for a grid out of the limits of [WaveGrid], an
/// origin or size over 1e6 m and a surface that is not finite.
///
/// ```
/// use symplect3d::glam::Vec2;
/// use symplect3d::mesh::{wave_mesh, WaveGrid};
/// use symplect3d::sea::{Sea, SeaTile, WaveBand};
///
/// let band = WaveBand {
///     wavelength: 4.0,
///     rms: 0.1,
///     width: 0.2,
///     direction: Vec2::X,
///     spread: 20.0,
/// };
/// let sea = Sea::new(&[SeaTile { texels: 64, edge: 31.0 }], &[band], f32::INFINITY, 1)?;
/// let waves = wave_mesh(
///     &sea.choppy_at_time(2.0)?,
///     WaveGrid {
///         origin: Vec2::ZERO,
///         size: Vec2::splat(10.0),
///         cells: [100, 100],
///         choppiness: 0.8,
///         fold_jacobian: 0.3,
///         max_spray: 500,
///         surface_id: 1,
///     },
/// )?;
/// assert_eq!(waves.jacobians.len(), 101 * 101);
/// assert!(waves.spray.len() <= 500);
/// # Ok::<(), std::io::Error>(())
/// ```
pub fn wave_mesh_with<B: ComputeBackend + ?Sized>(
    backend: &B,
    frame: &ChoppyFrame,
    grid: WaveGrid,
) -> io::Result<WaveMesh> {
    let [nx, nz] = grid.cells;
    if nx == 0 || nz == 0 || nx.checked_mul(nz).is_none_or(|n| n > MAX_WAVE_CELLS) {
        return Err(invalid("a wave mesh takes from 1 to 2^22 cells"));
    }
    let in_range = |v: f32| v.is_finite() && v.abs() <= 1e6;
    let (origin, size) = (grid.origin, grid.size);
    if !(in_range(origin.x) && in_range(origin.y) && in_range(size.x) && in_range(size.y))
        || size.x <= 0.0
        || size.y <= 0.0
    {
        return Err(invalid("the region of a wave mesh is out of range"));
    }
    if !(0.0..=4.0).contains(&grid.choppiness) || !grid.fold_jacobian.is_finite() {
        return Err(invalid("the choppiness or fold limit is out of range"));
    }
    if grid.max_spray > MAX_SPRAY {
        return Err(invalid("a wave mesh gives at most 65536 spray points"));
    }

    let rows = backend.par_rows(nz as u32 + 1, |row| {
        let v = row as f32 / nz as f32;
        (0..=nx)
            .map(|column| {
                let u = column as f32 / nx as f32;
                let rest = origin + size * Vec2::new(u, v);
                let sample = frame.sample(rest);
                (displaced(rest, sample, grid.choppiness), Vec2::new(u, v))
            })
            .collect::<Vec<_>>()
    });
    let count = (nx + 1) * (nz + 1);
    let mut positions = Vec::with_capacity(count);
    let mut normals = Vec::with_capacity(count);
    let mut tangents = Vec::with_capacity(count);
    let mut uvs = Vec::with_capacity(count);
    let mut jacobians = Vec::with_capacity(count);
    for ((position, normal, tangent, jacobian), uv) in rows.into_iter().flatten() {
        if !usable(position) || !normal.is_finite() || !jacobian.is_finite() {
            return Err(invalid("the surface of the waves is not finite"));
        }
        positions.push(position);
        normals.push(normal);
        tangents.push(tangent);
        uvs.push(uv);
        jacobians.push(jacobian);
    }

    let mut triangles = Vec::with_capacity(2 * nx * nz);
    let columns = nx as u32 + 1;
    for row in 1..=nz as u32 {
        for column in 1..columns {
            let d = row * columns + column;
            let [a, b, c] = [d - columns - 1, d - columns, d - 1];
            for triangle in [[a, c, b], [b, c, d]] {
                if face_normal(triangle.map(|i| positions[i as usize])).is_some() {
                    triangles.push(triangle);
                }
            }
        }
    }

    let mut folds: Vec<u32> = (0..count as u32)
        .filter(|&i| jacobians[i as usize] < grid.fold_jacobian)
        .collect();
    let folding = folds.len();
    folds.sort_unstable_by(|&a, &b| {
        jacobians[a as usize]
            .total_cmp(&jacobians[b as usize])
            .then(a.cmp(&b))
    });
    let spray = folds
        .iter()
        .take(grid.max_spray)
        .map(|&i| SprayPoint {
            position: positions[i as usize],
            normal: normals[i as usize],
            jacobian: jacobians[i as usize],
        })
        .collect();

    let mesh = TriangleMesh::new_with(backend, positions, triangles, grid.surface_id)?
        .with_normals(normals)?
        .with_uvs(uvs)?
        .with_tangents(tangents)?;
    Ok(WaveMesh {
        mesh,
        jacobians,
        spray,
        folding,
    })
}
