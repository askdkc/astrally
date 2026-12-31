//! Bounding volume hierarchies over boxes and triangles, a watertight ray and triangle
//! test and an exact ray and capsule test.
//!
//! [Bvh] knows only boxes. A closure tests the primitive inside, so one type serves the
//! instances of a mesh, threads and SDF objects: run [ray_capsule] or
//! [crate::sdf::sphere_trace] in the closure. [TriangleBvh] holds the triangles as well and
//! tests four of them at once.
//!
//! ```
//! use symplect3d::bvh::{ray_triangle, Aabb, Bvh};
//! use symplect3d::glam::Vec3;
//! use symplect3d::math::Ray;
//!
//! let triangles = [[Vec3::ZERO, Vec3::X, Vec3::Y], [Vec3::Z, Vec3::X, Vec3::Y]];
//! let boxes = triangles.map(|[a, b, c]| Aabb::new(a.min(b).min(c), a.max(b).max(c)));
//! let tree = Bvh::new(&boxes)?;
//! let ray = Ray::new(Vec3::new(0.2, 0.2, 5.0), Vec3::NEG_Z);
//! let test = |i: u32, t_max: f32| {
//!     let [a, b, c] = triangles[i as usize];
//!     ray_triangle(&ray, t_max, a, b, c).map(|hit| hit.0)
//! };
//! assert_eq!(tree.closest(&ray, 100.0, test).map(|hit| hit.1), Some(1));
//! # Ok::<(), std::io::Error>(())
//! ```

use std::io::{self, ErrorKind};

use glam::{DVec3, Vec3, Vec4};

use crate::backend::{try_for_each_in_order, BackendCapabilities, BackendKind, ComputeBackend};
pub use crate::math::Aabb;
use crate::math::Ray;

/// The low 31 bits of a link number the nodes or the leaves. Every node has at least two
/// children, unless it is the only one, so there are fewer nodes than boxes.
const MAX_BOXES: usize = 1 << 31;
/// Marks a link to a leaf.
const LEAF: u32 = 1 << 31;
/// The root is no child of any node, so its number marks an unused lane.
const UNUSED: u32 = 0;
const BINS: usize = 16;
/// Most nodes on a path from the root to a leaf. See [need] for how the build keeps to it.
const LEVELS: u32 = 21;
/// A walk goes on with one child and leaves at most three siblings per level behind. At the
/// last level it puts all four on the stack for a moment, so it holds at most
/// `3 * (LEVELS - 1) + 4` links.
const STACK: usize = 3 * (LEVELS as usize - 1) + 4;
/// Widening of a box per metre of its distance from the ray origin. It covers the rounding
/// of the box test and of [ray_triangle], so that a box is not missed by less than that.
const PAD: f32 = 16.0 * f32::EPSILON;
/// Parts of the build with more boxes than this are divided by all threads together, in
/// runs of this length. Smaller ones go to one thread each. The tree does not depend on the
/// number of threads, but it could change with this number.
const RUN: usize = 4096;

/// Four boxes in lanes, by axis. An unused lane has its minimum at infinity and its maximum
/// at minus infinity, which no ray enters.
#[derive(Debug, Clone, Copy)]
#[repr(C, align(64))]
struct Node {
    min: [Vec4; 3],
    max: [Vec4; 3],
    /// Another node, always a later one, or a leaf if it has the bit [LEAF].
    links: [u32; 4],
}

impl Node {
    const EMPTY: Self = Self {
        min: [Vec4::INFINITY; 3],
        max: [Vec4::NEG_INFINITY; 3],
        links: [UNUSED; 4],
    };

    #[inline]
    fn set_box(&mut self, lane: usize, b: &Bounds) {
        for axis in 0..3 {
            self.min[axis][lane] = b.min[axis];
            self.max[axis][lane] = b.max[axis];
        }
    }

    /// The union of the four boxes.
    #[inline]
    fn bounds(&self) -> Bounds {
        // Boxes have no NaN and no negative zero, so every processor agrees on these.
        Bounds {
            min: Vec3::from_array(self.min.map(Vec4::min_element)),
            max: Vec3::from_array(self.max.map(Vec4::max_element)),
        }
    }
}

/// A tree of boxes with four children per node. It holds box indices, not the primitives.
///
/// Queries run on the calling thread. Trees and hits have the same bits everywhere.
#[derive(Debug, Clone)]
pub struct Bvh {
    /// Every leaf is one box, and its link holds the index of the box.
    nodes: Vec<Node>,
    boxes: usize,
}

impl Bvh {
    /// Builds the tree on the calling thread. Boxes must be finite with `min <= max`, and
    /// there may be at most 2147483648 of them, otherwise the error is
    /// [ErrorKind::InvalidInput]. An empty list gives a tree without hits.
    pub fn new(boxes: &[Aabb]) -> io::Result<Self> {
        Self::new_with(&CallingThread, boxes)
    }

    /// Builds the same tree as [Bvh::new], bit for bit, on the threads of a backend.
    pub fn new_with<B: ComputeBackend + ?Sized>(backend: &B, boxes: &[Aabb]) -> io::Result<Self> {
        let items = items(backend, boxes.len(), |i| {
            let bounds = Bounds::of(&boxes[i]);
            bounds.ok_or_else(|| invalid("BVH boxes must be finite with min <= max"))
        })?;
        Ok(Self {
            nodes: build(backend, items, 1).0,
            boxes: boxes.len(),
        })
    }

    /// Moves the tree to new boxes of the same primitives, in the same order. This takes a
    /// small part of the time of a new tree and allocates nothing.
    ///
    /// The tree keeps its shape. Hits are those of a new tree, but queries slow down as the
    /// primitives move away from their old neighbours, so build a new tree now and then.
    /// Another number of boxes, or a box that [Bvh::new] would not take, is
    /// [ErrorKind::InvalidInput] and leaves the tree as it was.
    pub fn refit(&mut self, boxes: &[Aabb]) -> io::Result<()> {
        if boxes.len() != self.boxes {
            return Err(invalid("a BVH is refitted to as many boxes as it has"));
        }
        if !boxes.iter().all(|b| Bounds::of(b).is_some()) {
            return Err(invalid("BVH boxes must be finite with min <= max"));
        }
        refit(&mut self.nodes, |index| {
            Bounds::of(&boxes[index as usize]).unwrap_or(Bounds::EMPTY)
        });
        Ok(())
    }

    /// The nearest hit with `0 <= t < t_max`, as distance and box index. Equal distances
    /// resolve to the lower index.
    ///
    /// `test(index, limit)` returns the distance along the ray to the primitive of that
    /// box, or `None`. It may skip anything at `limit` or beyond, and `limit` still admits
    /// a tie with the best hit so far. Other returned values outside the range are
    /// ignored. It must not depend on `limit` otherwise, and it must not report a hit
    /// where the ray misses the box by more than rounding. A ray that is not finite or has
    /// no direction hits nothing. The direction does not need unit length.
    #[inline]
    pub fn closest(
        &self,
        ray: &Ray,
        t_max: f32,
        mut test: impl FnMut(u32, f32) -> Option<f32>,
    ) -> Option<(f32, u32)> {
        self.closest_with(ray, t_max, |index, limit| {
            test(index, limit).map(|t| (t, ()))
        })
        .map(|(t, index, ())| (t, index))
    }

    /// [Bvh::closest] for a test that returns more than the distance, such as the weights of
    /// [ray_triangle] or the normal of [ray_capsule]. That of the nearest hit comes back.
    pub fn closest_with<T>(
        &self,
        ray: &Ray,
        t_max: f32,
        mut test: impl FnMut(u32, f32) -> Option<(f32, T)>,
    ) -> Option<(f32, u32, T)> {
        let mut nearest = Nearest::new(t_max);
        walk::<true>(&self.nodes, ray, t_max, |index| {
            if let Some((t, payload)) = test(index, nearest.limit) {
                nearest.offer(t, index, payload);
            }
            Some(nearest.limit)
        });
        nearest.best
    }

    /// True as soon as `test(index, t_max)` returns true for a box that the ray enters
    /// before `t_max`. For shadows and visibility.
    pub fn any(&self, ray: &Ray, t_max: f32, mut test: impl FnMut(u32, f32) -> bool) -> bool {
        let mut found = false;
        walk::<false>(&self.nodes, ray, t_max, |index| {
            found = test(index, t_max);
            (!found).then_some(t_max)
        });
        found
    }
}

/// Four triangles in lanes: corner, axis, lane.
#[derive(Debug, Clone, Copy)]
struct Block {
    corners: [[Vec4; 3]; 3],
    indices: [u32; 4],
}

impl Block {
    fn new(indices: [u32; 4], positions: &[Vec3], triangles: &[[u32; 3]]) -> Self {
        let mut corners = [[Vec4::ZERO; 3]; 3];
        for (lane, &index) in indices.iter().enumerate() {
            let triangle = corners_of(positions, &triangles[index as usize]);
            for (corner, p) in corners.iter_mut().zip(triangle.unwrap_or_default()) {
                for (axis, lanes) in corner.iter_mut().enumerate() {
                    lanes[lane] = p[axis];
                }
            }
        }
        Self { corners, indices }
    }

    fn bounds(&self) -> Bounds {
        let [a, b, c] = &self.corners;
        // The corners are finite. Adding zero turns -0.0 into 0.0, see [Bounds::of].
        let each = |axis: usize| [a[axis] + 0.0, b[axis] + 0.0, c[axis] + 0.0];
        let low = |axis| {
            let [a, b, c] = each(axis);
            a.min(b).min(c).min_element()
        };
        let high = |axis| {
            let [a, b, c] = each(axis);
            a.max(b).max(c).max_element()
        };
        Bounds {
            min: Vec3::new(low(0), low(1), low(2)),
            max: Vec3::new(high(0), high(1), high(2)),
        }
    }
}

/// A [Bvh] over the triangles of a mesh, with their corners in its leaves. It gives the
/// hits of a [Bvh] with [ray_triangle], bit for bit, in less time and more memory.
///
/// ```
/// use symplect3d::bvh::TriangleBvh;
/// use symplect3d::glam::Vec3;
/// use symplect3d::math::Ray;
///
/// let positions = [Vec3::ZERO, Vec3::X, Vec3::Y, Vec3::Z];
/// let triangles = [[0, 1, 2], [3, 1, 2]];
/// let tree = TriangleBvh::new(&positions, &triangles)?;
/// let ray = Ray::new(Vec3::new(0.25, 0.25, 5.0), Vec3::NEG_Z);
/// let hit = tree.closest(&ray, 100.0);
/// assert_eq!(hit, Some((4.5, 1, (0.25, 0.25))));
/// # Ok::<(), std::io::Error>(())
/// ```
#[derive(Debug, Clone)]
pub struct TriangleBvh {
    nodes: Vec<Node>,
    blocks: Vec<Block>,
    triangles: usize,
}

impl TriangleBvh {
    /// Builds the tree on the calling thread. A triangle holds three indices into
    /// `positions`. An index out of range, a corner that is not finite or more than
    /// 2147483648 triangles give [ErrorKind::InvalidInput].
    pub fn new(positions: &[Vec3], triangles: &[[u32; 3]]) -> io::Result<Self> {
        Self::new_with(&CallingThread, positions, triangles)
    }

    /// Builds the same tree as [TriangleBvh::new], bit for bit, on the threads of a backend.
    pub fn new_with<B: ComputeBackend + ?Sized>(
        backend: &B,
        positions: &[Vec3],
        triangles: &[[u32; 3]],
    ) -> io::Result<Self> {
        let items = items(backend, triangles.len(), |i| {
            let [a, b, c] = corners_of(positions, &triangles[i]).ok_or_else(bad_triangle)?;
            let bounds = Bounds::of(&Aabb::new(a.min(b).min(c), a.max(b).max(c)));
            bounds.ok_or_else(bad_triangle)
        })?;
        let (nodes, leaves) = build(backend, items, 4);
        let blocks = backend.par_rows(leaves.len().div_ceil(RUN) as u32, |run| {
            let run = run as usize * RUN;
            leaves[run..leaves.len().min(run + RUN)]
                .iter()
                .map(|&indices| Block::new(indices, positions, triangles))
                .collect::<Vec<_>>()
        });
        Ok(Self {
            nodes,
            blocks: blocks.concat(),
            triangles: triangles.len(),
        })
    }

    /// Moves the tree to new positions of the same triangles, see [Bvh::refit]. On an error
    /// the tree is left as it was.
    pub fn refit(&mut self, positions: &[Vec3], triangles: &[[u32; 3]]) -> io::Result<()> {
        if triangles.len() != self.triangles {
            return Err(invalid("a BVH is refitted to as many triangles as it has"));
        }
        if !triangles.iter().all(|t| corners_of(positions, t).is_some()) {
            return Err(bad_triangle());
        }
        for block in &mut self.blocks {
            *block = Block::new(block.indices, positions, triangles);
        }
        let blocks = &self.blocks;
        refit(&mut self.nodes, |block| blocks[block as usize].bounds());
        Ok(())
    }

    /// The nearest hit with `0 < t < t_max`: distance, triangle, and the weights `(u, v)` of
    /// its second and third corner. Equal distances resolve to the lower index. See
    /// [ray_triangle] for what counts as a hit.
    pub fn closest(&self, ray: &Ray, t_max: f32) -> Option<(f32, u32, (f32, f32))> {
        self.closest_where(ray, t_max, |_| true)
    }

    /// [TriangleBvh::closest] among the triangles that `keep` accepts.
    pub(crate) fn closest_where(
        &self,
        ray: &Ray,
        t_max: f32,
        keep: impl Fn(u32) -> bool,
    ) -> Option<(f32, u32, (f32, f32))> {
        let shear = Shear::new(ray)?;
        let mut nearest = Nearest::new(t_max);
        walk::<true>(&self.nodes, ray, t_max, |block| {
            let block = &self.blocks[block as usize];
            shear.block(block, |lane, edges, along| {
                if let Some((t, u, v)) = shear.finish(nearest.limit, edges, along) {
                    if keep(block.indices[lane]) {
                        nearest.offer(t, block.indices[lane], (u, v));
                    }
                }
                false
            });
            Some(nearest.limit)
        });
        nearest.best
    }

    /// True if the ray hits any triangle with `0 < t < t_max`. For shadows and visibility.
    pub fn any(&self, ray: &Ray, t_max: f32) -> bool {
        let Some(shear) = Shear::new(ray) else {
            return false;
        };
        let mut found = false;
        walk::<false>(&self.nodes, ray, t_max, |block| {
            found = shear.block(&self.blocks[block as usize], |_, edges, along| {
                shear.finish(t_max, edges, along).is_some()
            });
            (!found).then_some(t_max)
        });
        found
    }
}

/// The corners of a triangle, if they exist and are finite.
#[inline]
fn corners_of(positions: &[Vec3], triangle: &[u32; 3]) -> Option<[Vec3; 3]> {
    let [a, b, c] = triangle.map(|i| positions.get(i as usize));
    let corners = [*a?, *b?, *c?];
    corners.iter().all(|p| p.is_finite()).then_some(corners)
}

/// The nearest hit so far.
struct Nearest<T> {
    best: Option<(f32, u32, T)>,
    t_max: f32,
    /// Hits at this distance or beyond no longer matter.
    limit: f32,
}

impl<T> Nearest<T> {
    fn new(t_max: f32) -> Self {
        Self {
            best: None,
            t_max,
            limit: t_max,
        }
    }

    #[inline]
    fn offer(&mut self, t: f32, index: u32, payload: T) {
        let better = match &self.best {
            Some((best, i, _)) => t < *best || (t == *best && index < *i),
            None => true,
        };
        if t >= 0.0 && t < self.t_max && better {
            self.best = Some((t, index, payload));
            // A tie must still pass a test for less than the limit.
            self.limit = above(t).min(self.t_max);
        }
    }
}

/// Visits the leaves that the ray enters. `visit` returns the distance up to which boxes
/// still matter, or `None` to stop. With `SORT` near leaves come first, which pays only if
/// that distance shrinks.
#[inline]
fn walk<const SORT: bool>(
    nodes: &[Node],
    ray: &Ray,
    t_max: f32,
    mut visit: impl FnMut(u32) -> Option<f32>,
) {
    if nodes.is_empty() || !ray.is_finite() || ray.dir == Vec3::ZERO || t_max.is_nan() {
        return;
    }
    let slab = Slab::new(ray);
    let mut limit = t_max * slab.scale;
    let mut stack = [(0_u32, 0.0_f32); STACK];
    let mut depth = 0;
    let mut link = 0_u32;
    loop {
        if link & LEAF == 0 {
            let node = &nodes[link as usize];
            let (near, mut lanes) = slab.enter(node, limit);
            let near = near.to_array();
            let bottom = depth;
            while lanes != 0 {
                let lane = lanes.trailing_zeros() as usize & 3;
                lanes &= lanes - 1;
                // Keep the nearest on top. A tie goes to the lower lane.
                let mut at = depth;
                while SORT && at > bottom && stack[at - 1].1 <= near[lane] {
                    stack[at] = stack[at - 1];
                    at -= 1;
                }
                stack[at] = (node.links[lane], near[lane]);
                depth += 1;
            }
        } else {
            match visit(link & !LEAF) {
                Some(next) => limit = next * slab.scale,
                None => return,
            }
        }
        loop {
            if depth == 0 {
                return;
            }
            depth -= 1;
            if stack[depth].1 <= limit {
                link = stack[depth].0;
                break;
            }
        }
    }
}

/// A ray for the test of four boxes.
struct Slab {
    origin: [Vec4; 3],
    inverse: [Vec4; 3],
    /// Whether the ray runs toward smaller coordinates.
    back: [bool; 3],
    /// Distances here are those along the ray times this power of two.
    scale: f32,
}

impl Slab {
    /// The direction must not be zero.
    #[inline]
    fn new(ray: &Ray) -> Self {
        let largest = ray.dir.abs().max_element();
        // The reciprocal of a component below about 2^-128 is infinite. That is harmless
        // next to a component more than 1 / PAD times as large: the ray then leaves the
        // other slab before it gets anywhere along this axis. So make the largest one
        // big enough for the others. A power of two changes no digits, and any distance
        // along so short a direction is zero or more than 2^-49.
        let scale = if largest < 1.0 / (1_u128 << 100) as f32 {
            1.0 / (1_u64 << 63) as f32
        } else {
            1.0
        };
        let inverse = (ray.dir / scale).recip();
        Self {
            origin: ray.origin.to_array().map(Vec4::splat),
            inverse: inverse.to_array().map(Vec4::splat),
            back: inverse.to_array().map(|v| v < 0.0),
            scale,
        }
    }

    /// Scaled distances at which the ray enters the widened boxes, and a bit for each lane
    /// where it does so before `limit`, which is scaled as well.
    #[inline]
    fn enter(&self, node: &Node, limit: f32) -> (Vec4, u32) {
        // None of these is NaN, so every processor agrees on their maximum. It is the largest
        // distance along an axis, because the minimum of a box is at most its maximum. It
        // starts where PAD still leaves a few of the smallest steps of f32.
        let mut reach = Vec4::splat(f32::MIN_POSITIVE);
        let (mut low, mut high) = ([Vec4::ZERO; 3], [Vec4::ZERO; 3]);
        for axis in 0..3 {
            low[axis] = node.min[axis] - self.origin[axis];
            high[axis] = node.max[axis] - self.origin[axis];
            reach = reach.max(-low[axis]).max(high[axis]);
        }
        let pad = reach * PAD;
        let (mut near, mut far) = (Vec4::ZERO, Vec4::INFINITY);
        for axis in 0..3 {
            let (low, high) = (low[axis] - pad, high[axis] + pad);
            let (first, last) = if self.back[axis] {
                (high, low)
            } else {
                (low, high)
            };
            // A ray in the plane of a face gives 0 * inf = NaN. Both comparisons then fail
            // and leave the range open. Vector minimums treat NaN differently on each CPU.
            let (first, last) = (first * self.inverse[axis], last * self.inverse[axis]);
            near = Vec4::select(first.cmpgt(near), first, near);
            far = Vec4::select(last.cmplt(far), last, far);
        }
        let near = near * (1.0 - PAD);
        let inside = near.cmple(far * (1.0 + PAD)) & near.cmple(Vec4::splat(limit));
        (near, inside.bitmask())
    }
}

/// The next larger `f32` of a number that is zero or positive. `f32::next_up` needs Rust 1.86.
fn above(t: f32) -> f32 {
    if t == 0.0 {
        f32::from_bits(1)
    } else {
        f32::from_bits(t.to_bits() + 1)
    }
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidInput, message)
}

fn bad_triangle() -> io::Error {
    invalid("BVH triangles must have finite corners")
}

fn check_count(boxes: usize) -> io::Result<()> {
    if boxes <= MAX_BOXES {
        Ok(())
    } else {
        Err(invalid("a BVH takes at most 2147483648 boxes"))
    }
}

/// Runs everything on the calling thread.
struct CallingThread;

impl ComputeBackend for CallingThread {
    fn capabilities(&self) -> BackendCapabilities {
        BackendCapabilities {
            kind: BackendKind::CpuRayon,
            name: "calling thread",
            worker_threads: 1,
            cuda_required: false,
            deterministic: true,
        }
    }

    fn par_rows<T: Send, F: Fn(u32) -> T + Sync + Send>(&self, height: u32, row_fn: F) -> Vec<T> {
        (0..height).map(row_fn).collect()
    }
}

/// Bounds of boxes or centres, without NaN.
#[derive(Debug, Clone, Copy)]
struct Bounds {
    min: Vec3,
    max: Vec3,
}

impl Bounds {
    const EMPTY: Self = Self {
        min: Vec3::INFINITY,
        max: Vec3::NEG_INFINITY,
    };

    /// `None` unless the box is finite with `min <= max`.
    #[inline]
    fn of(b: &Aabb) -> Option<Self> {
        let valid = b.min.is_finite() && b.max.is_finite() && b.min.cmple(b.max).all();
        // Adding zero turns -0.0 into 0.0. Then a minimum has the same bits in any order.
        valid.then_some(Self {
            min: b.min + 0.0,
            max: b.max + 0.0,
        })
    }

    #[inline]
    fn grow(&mut self, other: &Self) {
        for axis in 0..3 {
            if other.min[axis] < self.min[axis] {
                self.min[axis] = other.min[axis];
            }
            if other.max[axis] > self.max[axis] {
                self.max[axis] = other.max[axis];
            }
        }
    }

    /// Half the surface area, or 0 without content. That of any finite box is finite.
    #[inline]
    fn area(&self) -> f64 {
        if self.min.x > self.max.x {
            return 0.0;
        }
        let d = self.max.as_dvec3() - self.min.as_dvec3();
        d.x * d.y + d.y * d.z + d.z * d.x
    }
}

/// A box on its way through the build.
#[derive(Clone, Copy)]
struct Item {
    bounds: Bounds,
    index: u32,
}

impl Item {
    const NONE: Self = Self {
        bounds: Bounds::EMPTY,
        index: 0,
    };

    /// Twice the centre would overflow for the largest boxes.
    #[inline]
    fn centre(&self) -> Vec3 {
        self.bounds.min * 0.5 + self.bounds.max * 0.5
    }
}

/// A run of items with the bounds of their boxes and of their centres.
#[derive(Clone, Copy)]
struct Part {
    start: usize,
    end: usize,
    all: Bounds,
    centres: Bounds,
}

impl Part {
    const NONE: Self = Self {
        start: 0,
        end: 0,
        all: Bounds::EMPTY,
        centres: Bounds::EMPTY,
    };

    fn len(&self) -> usize {
        self.end - self.start
    }

    #[inline]
    fn push(&mut self, item: &Item) {
        let centre = item.centre();
        self.all.grow(&item.bounds);
        self.centres.grow(&Bounds {
            min: centre,
            max: centre,
        });
        self.end += 1;
    }

    /// Adds a part that follows this one.
    fn append(&mut self, next: &Self) {
        self.all.grow(&next.all);
        self.centres.grow(&next.centres);
        self.end += next.len();
    }
}

/// Reads all boxes. The error is that of the first bad one.
fn items<B: ComputeBackend + ?Sized>(
    backend: &B,
    count: usize,
    bounds: impl Fn(usize) -> io::Result<Bounds> + Sync + Send,
) -> io::Result<Vec<Item>> {
    check_count(count)?;
    let mut items = vec![Item::NONE; count];
    let mut runs: Vec<_> = items.chunks_mut(RUN).collect();
    backend.try_for_each_mut(&mut runs, |run, items| {
        for (i, item) in items.iter_mut().enumerate() {
            let index = run * RUN + i;
            *item = Item {
                bounds: bounds(index)?,
                index: index as u32,
            };
        }
        Ok::<_, io::Error>(())
    })?;
    Ok(items)
}

/// Nodes below one node of the tree, and their leaves of up to four boxes each. Links count
/// from the start of these lists.
#[derive(Default)]
struct Branch {
    nodes: Vec<Node>,
    leaves: Vec<[u32; 4]>,
}

impl Branch {
    /// A link to a new leaf. If a leaf takes one box only, it is the link itself.
    fn leaf(&mut self, items: &[Item], most: usize) -> u32 {
        if most == 1 {
            return items[0].index | LEAF;
        }
        // Repeat the last box. A second hit on it changes nothing.
        self.leaves
            .push([0, 1, 2, 3].map(|i| items[i.min(items.len() - 1)].index));
        (self.leaves.len() - 1) as u32 | LEAF
    }
}

/// Levels of nodes that halving twice per level needs for a number of boxes, with up to
/// `most` of them in a leaf.
///
/// A node with `n` boxes that may have `levels` levels, itself included, starts with
/// `need(n) <= levels`. If `need(n) < levels`, each child has fewer boxes than the node, so
/// it needs no more than the `levels - 1` it gets, however uneven the split. Otherwise the
/// build halves twice. No child then has more than `n / 4` boxes, rounded up, which need one
/// level less. The root has [LEVELS] and needs at most 16, so the bound always holds.
fn need(boxes: usize, most: usize) -> u32 {
    let (mut levels, mut room) = (0, most as u64);
    while room < boxes as u64 {
        levels += 1;
        room *= 4;
    }
    levels
}

/// The nodes of a tree with up to `most` boxes in a leaf, and the leaves unless `most` is 1.
/// All steps depend on the items only, not on the threads.
fn build<B: ComputeBackend + ?Sized>(
    backend: &B,
    mut items: Vec<Item>,
    most: usize,
) -> (Vec<Node>, Vec<[u32; 4]>) {
    if items.is_empty() {
        return Default::default();
    }
    let mut scratch = vec![Item::NONE; items.len()];
    let runs = backend.par_rows(items.len().div_ceil(RUN) as u32, |run| {
        let mut part = Part::NONE;
        let run = run as usize * RUN;
        for item in &items[run..items.len().min(run + RUN)] {
            part.push(item);
        }
        part
    });
    let mut whole = Part::NONE;
    runs.iter().for_each(|run| whole.append(run));

    // Divide large parts one after another, each with all threads.
    let mut top = Branch::default();
    let mut small = Vec::new();
    let mut large = Vec::new();
    if whole.len() > RUN {
        top.nodes.push(Node::EMPTY);
        large.push((0, whole, LEVELS));
    } else {
        small.push(((0, 0), whole, LEVELS));
    }
    while let Some((at, part, levels)) = large.pop() {
        let (parts, count) = divide(backend, &mut items, &mut scratch, &part, levels, most);
        for (lane, part) in parts[..count].iter().enumerate() {
            top.nodes[at].set_box(lane, &part.all);
            if part.len() > RUN {
                let child = top.nodes.len();
                top.nodes[at].links[lane] = child as u32;
                top.nodes.push(Node::EMPTY);
                large.push((child, *part, levels - 1));
            } else if part.len() > most {
                small.push(((at, lane), *part, levels - 1));
            } else {
                top.nodes[at].links[lane] = top.leaf(&items[part.start..part.end], most);
            }
        }
    }

    // Then every small part is the work of one thread.
    small.sort_unstable_by_key(|(_, part, _)| part.start);
    let (mut rest, mut rest_scratch, mut start) = (&mut items[..], &mut scratch[..], 0);
    let mut jobs = Vec::with_capacity(small.len());
    for (parent, part, levels) in small {
        let (items, scratch);
        (_, rest) = rest.split_at_mut(part.start - start);
        (_, rest_scratch) = rest_scratch.split_at_mut(part.start - start);
        (items, rest) = rest.split_at_mut(part.len());
        (scratch, rest_scratch) = rest_scratch.split_at_mut(part.len());
        start = part.end;
        let part = Part {
            start: 0,
            end: part.len(),
            ..part
        };
        jobs.push((parent, part, levels, items, scratch, Branch::default()));
    }
    let Ok(()) = try_for_each_in_order(backend, &mut jobs, |_, job| {
        let (_, part, levels, items, scratch, branch) = job;
        branch.nodes.reserve(part.len() / most / 2 + 1);
        grow(branch, items, scratch, part, *levels, most);
        Ok::<_, std::convert::Infallible>(())
    });

    let nodes = jobs.iter().map(|job| job.5.nodes.len()).sum::<usize>();
    let leaves = jobs.iter().map(|job| job.5.leaves.len()).sum::<usize>();
    top.nodes.reserve_exact(nodes);
    top.leaves.reserve_exact(leaves);
    for ((at, lane), .., branch) in jobs {
        let (first, first_leaf) = (top.nodes.len() as u32, top.leaves.len() as u32);
        if first > 0 {
            top.nodes[at].links[lane] = first;
        }
        top.nodes.extend(branch.nodes.iter().map(|node| Node {
            links: node.links.map(|link| match link {
                UNUSED => UNUSED,
                link if link & LEAF == 0 => link + first,
                link if most == 1 => link,
                link => link + first_leaf,
            }),
            ..*node
        }));
        top.leaves.extend_from_slice(&branch.leaves);
    }
    (top.nodes, top.leaves)
}

/// Adds the node of a part and everything below it, each node before its children.
fn grow(
    branch: &mut Branch,
    items: &mut [Item],
    scratch: &mut [Item],
    part: &Part,
    levels: u32,
    most: usize,
) -> u32 {
    let at = branch.nodes.len();
    branch.nodes.push(Node::EMPTY);
    let (parts, count) = divide(&CallingThread, items, scratch, part, levels, most);
    for (lane, part) in parts[..count].iter().enumerate() {
        branch.nodes[at].set_box(lane, &part.all);
        branch.nodes[at].links[lane] = if part.len() <= most {
            branch.leaf(&items[part.start..part.end], most)
        } else {
            grow(branch, items, scratch, part, levels - 1, most)
        };
    }
    at as u32
}

/// Sorts the items of a part into the parts of its up to four children.
fn divide<B: ComputeBackend + ?Sized>(
    backend: &B,
    items: &mut [Item],
    scratch: &mut [Item],
    part: &Part,
    levels: u32,
    most: usize,
) -> ([Part; 4], usize) {
    let mut parts = [Part::NONE; 4];
    if most == 1 && part.len() <= 4 {
        for (i, child) in parts[..part.len()].iter_mut().enumerate() {
            (child.start, child.end) = (part.start + i, part.start + i);
            child.push(&items[part.start + i]);
        }
        return (parts, part.len());
    }
    let halve = need(part.len(), most) >= levels;
    (parts[0], parts[1]) = (*part, Part::NONE);
    let mut count = 1;
    while count < 4 {
        // Divide the child with the largest area, or to keep the depth that with most boxes.
        let size = |p: &Part| if halve { p.len() as f64 } else { p.all.area() };
        let mut widest: Option<(f64, usize)> = None;
        for (i, part) in parts[..count].iter().enumerate() {
            if part.len() > most && widest.is_none_or(|(w, _)| size(part) > w) {
                widest = Some((size(part), i));
            }
        }
        let Some((_, i)) = widest else {
            break;
        };
        let (low, high) = split(backend, items, scratch, &parts[i], halve, most);
        parts.copy_within(i + 1..count, i + 2);
        (parts[i], parts[i + 1]) = (low, high);
        count += 1;
    }
    (parts, count)
}

/// Sorts the items of a part into two parts, neither of them empty.
fn split<B: ComputeBackend + ?Sized>(
    backend: &B,
    items: &mut [Item],
    scratch: &mut [Item],
    part: &Part,
    halve: bool,
    most: usize,
) -> (Part, Part) {
    let range = part.start..part.end;
    let (items, scratch) = (&mut items[range.clone()], &mut scratch[range]);
    let cut = (!halve)
        .then(|| cheapest(backend, items, &part.centres, most))
        .flatten();
    let (mut low, mut high) = match cut {
        Some((axis, scale, bin)) => {
            let first = part.centres.min[axis];
            partition(backend, items, scratch, |item| {
                bin_of(item.centre()[axis], first, scale) <= bin
            })
        }
        None => {
            let size = part.centres.max.as_dvec3() - part.centres.min.as_dvec3();
            let axis = if size.x >= size.y && size.x >= size.z {
                0
            } else if size.y >= size.z {
                1
            } else {
                2
            };
            let order = |a: &(f32, u32), b: &(f32, u32)| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1));
            let key = |item: &Item| (item.centre()[axis], item.index);
            let mut keys: Vec<_> = items.iter().map(key).collect();
            let middle = *keys.select_nth_unstable_by(items.len() / 2, order).1;
            partition(backend, items, scratch, |item| {
                order(&key(item), &middle).is_lt()
            })
        }
    };
    for part_of in [&mut low, &mut high] {
        part_of.start += part.start;
        part_of.end += part.start;
    }
    (low, high)
}

/// Moves the items that `first` selects before the others and keeps the order in both
/// groups. Positions of the two parts count from the start of `items`.
fn partition<B: ComputeBackend + ?Sized>(
    backend: &B,
    items: &mut [Item],
    scratch: &mut [Item],
    first: impl Fn(&Item) -> bool + Sync + Send,
) -> (Part, Part) {
    // The second group fills a run from its end, in reverse.
    let sort = |items: &[Item], out: &mut [Item]| {
        let (mut low, mut high) = (Part::NONE, Part::NONE);
        for item in items {
            if first(item) {
                out[low.end] = *item;
                low.push(item);
            } else {
                out[items.len() - 1 - high.end] = *item;
                high.push(item);
            }
        }
        (low, high)
    };
    let put_back = |low: &mut [Item], high: &mut [Item], sorted: &[Item]| {
        let (first, second) = sorted.split_at(low.len());
        low.copy_from_slice(first);
        for (to, from) in high.iter_mut().zip(second.iter().rev()) {
            *to = *from;
        }
    };
    if items.len() <= RUN {
        let (low, mut high) = sort(items, scratch);
        let (a, b) = items.split_at_mut(low.len());
        put_back(a, b, scratch);
        (high.start, high.end) = (low.end, low.end + high.len());
        return (low, high);
    }
    let mut runs: Vec<_> = items
        .chunks(RUN)
        .zip(scratch.chunks_mut(RUN))
        .map(|(items, out)| (items, out, Part::NONE, Part::NONE))
        .collect();
    let Ok(()) = backend.try_for_each_mut(&mut runs, |_, (items, out, low, high)| {
        (*low, *high) = sort(items, out);
        Ok::<_, std::convert::Infallible>(())
    });
    let (mut low, mut high) = (Part::NONE, Part::NONE);
    let sizes: Vec<_> = runs
        .iter()
        .map(|(_, _, a, b)| {
            low.append(a);
            high.append(b);
            (a.len(), b.len())
        })
        .collect();
    (high.start, high.end) = (low.end, low.end + high.len());
    let (mut to_low, mut to_high) = items.split_at_mut(low.len());
    let mut copies = Vec::with_capacity(sizes.len());
    for (sorted, (a, b)) in scratch.chunks(RUN).zip(sizes) {
        let (low, high);
        (low, to_low) = to_low.split_at_mut(a);
        (high, to_high) = to_high.split_at_mut(b);
        copies.push((low, high, sorted));
    }
    let Ok(()) = backend.try_for_each_mut(&mut copies, |_, (low, high, sorted)| {
        put_back(low, high, sorted);
        Ok::<_, std::convert::Infallible>(())
    });
    (low, high)
}

#[inline]
fn bin_of(c: f32, low: f32, scale: f64) -> usize {
    (((f64::from(c) - f64::from(low)) * scale) as usize).min(BINS - 1)
}

type Bins = [[(Bounds, u32); BINS]; 3];

/// Axis, bin scale and last bin of the left side with the smallest sum of area times leaves.
/// The lower axis and bin win a tie. `None` if all centres coincide.
fn cheapest<B: ComputeBackend + ?Sized>(
    backend: &B,
    items: &[Item],
    centres: &Bounds,
    most: usize,
) -> Option<(usize, f64, usize)> {
    let extent = centres.max.as_dvec3() - centres.min.as_dvec3();
    let scale = extent.to_array().map(|extent| BINS as f64 / extent);
    let used = extent.to_array().map(|extent| extent > 0.0);
    let fill = |items: &[Item]| {
        let mut bins: Bins = [[(Bounds::EMPTY, 0); BINS]; 3];
        for item in items {
            let centre = item.centre();
            for axis in 0..3 {
                if used[axis] {
                    let bin = bin_of(centre[axis], centres.min[axis], scale[axis]);
                    let bin = &mut bins[axis][bin];
                    bin.0.grow(&item.bounds);
                    bin.1 += 1;
                }
            }
        }
        bins
    };
    let bins = if items.len() <= RUN {
        fill(items)
    } else {
        let runs = backend.par_rows(items.len().div_ceil(RUN) as u32, |run| {
            let run = run as usize * RUN;
            fill(&items[run..items.len().min(run + RUN)])
        });
        let mut runs = runs.into_iter();
        let mut bins = runs.next()?;
        for run in runs {
            for (bin, other) in bins.iter_mut().flatten().zip(run.iter().flatten()) {
                bin.0.grow(&other.0);
                bin.1 += other.1;
            }
        }
        bins
    };
    let leaves = |count: u32| (count as usize).div_ceil(most) as f64;
    let mut best: Option<(f64, (usize, f64, usize))> = None;
    for axis in 0..3 {
        if !used[axis] {
            continue;
        }
        let bins = &bins[axis];
        let mut right = [0.0_f64; BINS];
        let (mut bounds, mut count) = (Bounds::EMPTY, 0);
        for i in (1..BINS).rev() {
            bounds.grow(&bins[i].0);
            count += bins[i].1;
            right[i] = bounds.area() * leaves(count);
        }
        let (mut bounds, mut count) = (Bounds::EMPTY, 0);
        for i in 0..BINS - 1 {
            bounds.grow(&bins[i].0);
            count += bins[i].1;
            if count == 0 || count as usize == items.len() {
                continue;
            }
            let cost = bounds.area() * leaves(count) + right[i + 1];
            if best.is_none_or(|(c, _)| cost < c) {
                best = Some((cost, (axis, scale[axis], i)));
            }
        }
    }
    best.map(|(_, cut)| cut)
}

/// Computes all boxes anew from those of the leaves.
fn refit(nodes: &mut [Node], leaf: impl Fn(u32) -> Bounds) {
    // Children come after their node, so theirs are done first.
    for at in (0..nodes.len()).rev() {
        let mut node = nodes[at];
        for lane in 0..4 {
            match node.links[lane] {
                UNUSED => {}
                link if link & LEAF == 0 => node.set_box(lane, &nodes[link as usize].bounds()),
                link => node.set_box(lane, &leaf(link & !LEAF)),
            }
        }
        nodes[at] = node;
    }
}

/// Ray and triangle test without gaps at shared edges and vertices (Woop, Benthin and Wald,
/// "Watertight Ray/Triangle Intersection", 2013). Returns the distance `t` and the weights
/// `u` of `b` and `v` of `c`, so the point is `a * (1 - u - v) + b * u + c * v`.
///
/// Both sides are hit, with `0 < t < t_max`. A ray from inside a closed mesh cannot leave
/// it between two triangles, as long as both are given the same bits for the shared
/// corners, in any order.
///
/// - A ray parallel to the plane or inside it misses.
/// - An origin exactly on the triangle misses. Rounding can still report a tiny `t` for an
///   origin near it, so move secondary rays off the surface.
/// - A triangle with two equal corners is never hit. Three different corners on one line
///   have no area either, but rounding can let a ray through that line hit them.
///
/// The direction does not need unit length and `t` is in multiples of it. Inputs that are
/// not finite miss. Keep coordinates relative to the origin below about 1e18 in size.
pub fn ray_triangle(ray: &Ray, t_max: f32, a: Vec3, b: Vec3, c: Vec3) -> Option<(f32, f32, f32)> {
    let shear = Shear::new(ray)?;
    let [a, b, c] = [a, b, c].map(|p| p - ray.origin);
    let [(ax, ay), (bx, by), (cx, cy)] = [a, b, c].map(|p| {
        let along = p[shear.kz];
        (
            p[shear.kx] - shear.sx * along,
            p[shear.ky] - shear.sy * along,
        )
    });
    // [Shear::block] repeats these operations in lanes. Change both.
    let (u, v, w) = (cx * by - cy * bx, ax * cy - ay * cx, bx * ay - by * ax);
    let edges = Edges {
        areas: [u, v, w],
        x: [ax, bx, cx],
        y: [ay, by, cy],
    };
    shear.finish(t_max, edges, [a, b, c].map(|p| p[shear.kz]))
}

/// Shears and scales a ray onto its longest axis. Both triangles at an edge compute the same
/// bits for its corners.
struct Shear {
    origin: Vec3,
    kx: usize,
    ky: usize,
    kz: usize,
    sx: f32,
    sy: f32,
    dz: f32,
}

/// Twice the signed areas opposite the corners a, b and c, and the sheared corners.
struct Edges {
    areas: [f32; 3],
    x: [f32; 3],
    y: [f32; 3],
}

impl Shear {
    #[inline]
    fn new(ray: &Ray) -> Option<Self> {
        let d = ray.dir;
        let size = d.abs();
        let kz = if size.x >= size.y && size.x >= size.z {
            0
        } else if size.y >= size.z {
            1
        } else {
            2
        };
        let (kx, ky) = ((kz + 1) % 3, (kz + 2) % 3);
        (d[kz] != 0.0).then(|| Self {
            origin: ray.origin,
            kx,
            ky,
            kz,
            sx: d[kx] / d[kz],
            sy: d[ky] / d[kz],
            dz: d[kz],
        })
    }

    /// Calls `accept` for the lanes whose edges do not rule out a hit, with the numbers that
    /// [ray_triangle] computes for them, until it returns true. Returns whether it did.
    #[inline]
    fn block(&self, block: &Block, mut accept: impl FnMut(usize, Edges, [f32; 3]) -> bool) -> bool {
        let Self { kx, ky, kz, .. } = *self;
        let [ox, oy, oz] = [kx, ky, kz].map(|axis| Vec4::splat(self.origin[axis]));
        let (sx, sy) = (Vec4::splat(self.sx), Vec4::splat(self.sy));
        let [(ax, ay, az), (bx, by, bz), (cx, cy, cz)] = [0, 1, 2].map(|corner| {
            let p = &block.corners[corner];
            let along = p[kz] - oz;
            ((p[kx] - ox) - sx * along, (p[ky] - oy) - sy * along, along)
        });
        let (u, v, w) = (cx * by - cy * bx, ax * cy - ay * cx, bx * ay - by * ax);
        let zero = Vec4::ZERO;
        let negative = u.cmplt(zero) | v.cmplt(zero) | w.cmplt(zero);
        let positive = u.cmpgt(zero) | v.cmpgt(zero) | w.cmpgt(zero);
        // An edge of zero can only turn into the sign of its exact value. It cannot bring a
        // lane back that already has both signs.
        let mut lanes = !(negative & positive).bitmask() & 15;
        while lanes != 0 {
            let lane = lanes.trailing_zeros() as usize & 3;
            lanes &= lanes - 1;
            let edges = Edges {
                areas: [u[lane], v[lane], w[lane]],
                x: [ax[lane], bx[lane], cx[lane]],
                y: [ay[lane], by[lane], cy[lane]],
            };
            if accept(lane, edges, [az[lane], bz[lane], cz[lane]]) {
                return true;
            }
        }
        false
    }

    /// The hit of [ray_triangle] from the edges and the corners along the longest axis.
    #[inline]
    fn finish(&self, t_max: f32, edges: Edges, along: [f32; 3]) -> Option<(f32, f32, f32)> {
        let [mut u, mut v, mut w] = edges.areas.map(f64::from);
        // Rounding keeps the sign of a difference of products but can round it to zero.
        // Products of `f32` are exact in `f64`.
        if u == 0.0 || v == 0.0 || w == 0.0 {
            let edge = |p: f32, q: f32, r: f32, s: f32| {
                f64::from(p) * f64::from(q) - f64::from(r) * f64::from(s)
            };
            let ([ax, bx, cx], [ay, by, cy]) = (edges.x, edges.y);
            u = edge(cx, by, cy, bx);
            v = edge(ax, cy, ay, cx);
            w = edge(bx, ay, by, ax);
        }
        if (u < 0.0 || v < 0.0 || w < 0.0) && (u > 0.0 || v > 0.0 || w > 0.0) {
            return None;
        }
        let det = u + v + w;
        if det == 0.0 {
            return None;
        }
        let [az, bz, cz] = along.map(f64::from);
        let along = u * az + v * bz + w * cz;
        let t = (along / (det * f64::from(self.dz))) as f32;
        (t > 0.0 && t < t_max).then_some((t, (v / det) as f32, (w / det) as f32))
    }
}

/// Where a ray first crosses the surface of a capsule, the points within `radius` of the
/// segment from `a` to `b`: the distance `t` and the unit normal, which points outward.
///
/// A ray that starts inside meets the surface on its way out, so both sides are hit, with
/// `0 < t < t_max`. Move secondary rays off the surface. If `a` equals `b`, this is a
/// sphere. The direction does not need unit length and `t` is in multiples of it. Inputs
/// that are not finite, a radius that is not positive and a ray without direction miss.
///
/// The test runs in `f64`, so threads much thinner than a thousandth of their distance keep
/// their shape. Use [capsule_box] for the box in a [Bvh]:
///
/// ```
/// use symplect3d::bvh::{capsule_box, ray_capsule, Bvh};
/// use symplect3d::glam::Vec3;
/// use symplect3d::math::Ray;
///
/// let bars: Vec<_> = (0..500).map(|i| Vec3::X * i as f32).map(|p| (p, p + Vec3::Y)).collect();
/// let boxes: Vec<_> = bars.iter().map(|&(a, b)| capsule_box(a, b, 0.1)).collect();
/// let fence = Bvh::new(&boxes)?;
/// let ray = Ray::new(Vec3::new(250.0, 0.5, 5.0), Vec3::NEG_Z);
/// let hit = fence.closest_with(&ray, 100.0, |i, limit| {
///     let (a, b) = bars[i as usize];
///     ray_capsule(&ray, limit, a, b, 0.1)
/// });
/// assert_eq!(hit, Some((4.9, 250, Vec3::Z)));
/// # Ok::<(), std::io::Error>(())
/// ```
pub fn ray_capsule(ray: &Ray, t_max: f32, a: Vec3, b: Vec3, radius: f32) -> Option<(f32, Vec3)> {
    let finite = ray.is_finite() && a.is_finite() && b.is_finite() && radius.is_finite();
    if !finite || radius <= 0.0 || ray.dir == Vec3::ZERO {
        return None;
    }
    // Squares of any f32 fit an f64, and so do the products of two squares below.
    let d = ray.dir.as_dvec3();
    let from_a = ray.origin.as_dvec3() - a.as_dvec3();
    let axis = b.as_dvec3() - a.as_dvec3();
    let length2 = axis.length_squared();
    let radius2 = f64::from(radius) * f64::from(radius);
    // Seen along the axis, the ray passes a circle. Without a length there is no axis.
    let (turn, start) = if length2 > 0.0 {
        (d.dot(axis), from_a.dot(axis))
    } else {
        (0.0, 0.0)
    };
    let flat = |v: DVec3, along: f64| {
        if length2 > 0.0 {
            v - axis * (along / length2)
        } else {
            v
        }
    };
    let (across, aside) = (flat(d, turn), flat(from_a, start));
    let speed2 = across.length_squared();
    // The cross product keeps more digits than the usual difference of two products.
    let under = radius2 * speed2 - across.cross(aside).length_squared();
    if under < 0.0 || (speed2 == 0.0 && aside.length_squared() > radius2) {
        return None;
    }
    let (middle, half) = (-across.dot(aside), under.sqrt());
    // The crossing on the way in (-1) or out (1).
    let crossing = |side: f64| {
        let t = if speed2 > 0.0 {
            (middle + side * half) / speed2
        } else {
            side * f64::INFINITY
        };
        // Between the ends this is the side of the cylinder, beyond them a sphere.
        let along = if length2 > 0.0 {
            start + turn * t
        } else {
            -1.0
        };
        if (0.0..=length2).contains(&along) {
            return Some((t, from_a + d * t - axis * (along / length2)));
        }
        let from_end = if along > length2 {
            from_a - axis
        } else {
            from_a
        };
        let d2 = d.length_squared();
        let nearest = from_end.dot(d) / d2;
        let under = radius2 - (from_end - d * nearest).length_squared();
        if under < 0.0 {
            return None;
        }
        let t = side * (under / d2).sqrt() - nearest;
        Some((t, from_end + d * t))
    };
    // The capsule is convex. A ray that misses it on the way in misses it altogether.
    let (mut t, mut normal) = crossing(-1.0)?;
    if t as f32 <= 0.0 {
        (t, normal) = crossing(1.0)?;
    }
    let t = t as f32;
    // A radius far below the rounding of the distance can leave the point on the axis,
    // which has no direction of its own. The normal then faces the origin of the ray.
    let length = normal.length();
    let normal = if length > 0.0 {
        normal / length
    } else {
        -d / d.length()
    };
    (t > 0.0 && t < t_max).then(|| (t, normal.as_vec3()))
}

/// The box of a capsule for [ray_capsule], rounded outward. `radius` must not be negative.
pub fn capsule_box(a: Vec3, b: Vec3, radius: f32) -> Aabb {
    // One step of f32 away from zero is more than the rounding of a sum or difference.
    let grow = |v: f32| v.abs() * f32::EPSILON + f32::from_bits(1);
    let (min, max) = (a.min(b) - radius, a.max(b) + radius);
    Aabb::new(
        min - Vec3::from_array(min.to_array().map(grow)),
        max + Vec3::from_array(max.to_array().map(grow)),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backend::CpuRayonBackend;

    /// Levels of nodes below a node, itself included. Counts how often each leaf appears.
    fn levels(nodes: &[Node], at: usize, seen: &mut [u32]) -> u32 {
        let below = nodes[at].links.map(|link| {
            if link == UNUSED {
                0
            } else if link & LEAF == 0 {
                assert!(link as usize > at, "children come after their node");
                levels(nodes, link as usize, seen)
            } else {
                seen[(link & !LEAF) as usize] += 1;
                0
            }
        });
        1 + below.into_iter().max().unwrap()
    }

    #[test]
    fn the_box_count_is_limited_to_what_links_hold() {
        assert!(check_count(MAX_BOXES).is_ok());
        let error = check_count(MAX_BOXES + 1).unwrap_err();
        assert_eq!(error.kind(), ErrorKind::InvalidInput);
        assert!(check_count(usize::MAX).is_err());
        assert_eq!((MAX_BOXES - 1) as u32 & LEAF, 0);
    }

    #[test]
    fn a_node_fills_two_cache_lines() {
        assert_eq!((size_of::<Node>(), align_of::<Node>()), (128, 64));
    }

    /// The two steps of the proof at [need], for the depth and with it for [STACK].
    #[test]
    fn halving_always_fits_the_levels() {
        for most in [1, 4] {
            assert!(need(MAX_BOXES, most) < LEVELS);
            let powers = (0..31).flat_map(|e| [(1 << e) - 1, 1 << e, (1 << e) + 1]);
            for n in (0..70_000_usize).chain(powers).filter(|&n| n > most) {
                assert_eq!(need(n.div_ceil(4), most), need(n, most) - 1, "{n}");
            }
        }
    }

    /// Points at powers of two on the three axes. The area heuristic peels off only a few
    /// boxes per level.
    fn powers() -> Vec<Aabb> {
        let point = |axis: usize, e: u32| {
            let mut p = Vec3::ZERO;
            p[axis] = f32::from_bits(e << 23);
            Aabb::new(p, p)
        };
        (0..3)
            .flat_map(|axis| (1..254).map(move |e| point(axis, e)))
            .collect()
    }

    #[test]
    fn hostile_distributions_stay_within_the_levels() {
        let cube = |x: f32| Aabb::new(Vec3::splat(x), Vec3::splat(x + 1.0));
        // Equal boxes leave nothing to separate.
        let equal = vec![cube(0.0); 10_000];
        let line: Vec<_> = (0..5000).map(|i| cube(i as f32)).collect();
        // Large enough for the threads to divide the first levels together.
        let many: Vec<_> = powers().iter().flat_map(|&b| vec![b; 20]).collect();
        for boxes in [equal, line, powers(), many] {
            let tree = Bvh::new(&boxes).unwrap();
            let mut seen = vec![0; boxes.len()];
            let depth = levels(&tree.nodes, 0, &mut seen);
            assert!(depth <= LEVELS, "{depth}");
            assert!(seen.iter().all(|&count| count == 1));

            let positions: Vec<_> = boxes.iter().map(|b| b.min).collect();
            let triangles: Vec<_> = (0..boxes.len() as u32).map(|i| [i; 3]).collect();
            let tree = TriangleBvh::new(&positions, &triangles).unwrap();
            let mut seen = vec![0; tree.blocks.len()];
            let depth = levels(&tree.nodes, 0, &mut seen);
            assert!(depth <= LEVELS, "{depth}");
            assert!(seen.iter().all(|&count| count == 1));
            let mut held: Vec<_> = tree.blocks.iter().flat_map(|b| b.indices).collect();
            held.sort_unstable();
            held.dedup();
            assert!(held.into_iter().eq(0..boxes.len() as u32));
        }
    }

    /// The deepest walk that the levels allow, with every box on the way entered.
    #[test]
    fn a_walk_through_every_box_of_the_deepest_tree_fits_the_stack() {
        let everywhere = Bounds {
            min: Vec3::splat(-1.0),
            max: Vec3::ONE,
        };
        let mut nodes = Vec::new();
        for level in 0..LEVELS {
            let mut node = Node::EMPTY;
            for lane in 0..4 {
                node.set_box(lane, &everywhere);
                node.links[lane] = LEAF | (level * 4 + lane as u32);
            }
            if level + 1 < LEVELS {
                node.links[0] = level + 1;
            }
            nodes.push(node);
        }
        let ray = Ray::new(Vec3::ZERO, Vec3::X);
        let mut visits = 0;
        walk::<true>(&nodes, &ray, 1.0, |_| {
            visits += 1;
            Some(1.0)
        });
        assert_eq!(visits, 3 * LEVELS + 1);
    }

    /// Boxes of nodes are the bounds of what is below them, from the build and from a refit.
    #[test]
    fn both_parts_keep_the_order_of_their_items() {
        // In one run, in exactly two and with a short last one.
        for count in [1, 7, RUN, 2 * RUN, 5 * RUN + 3] {
            let boxes = vec![Aabb::new(Vec3::ZERO, Vec3::ONE); count];
            let mut items: Vec<_> = boxes
                .iter()
                .enumerate()
                .map(|(i, b)| Item {
                    bounds: Bounds::of(b).unwrap(),
                    index: i as u32,
                })
                .collect();
            let mut scratch = vec![Item::NONE; count];
            let first = |i: u32| i.wrapping_mul(2_654_435_769) >> 30 != 0;
            let backend = crate::backend::CpuRayonBackend;
            let (low, high) = partition(&backend, &mut items, &mut scratch, |i| first(i.index));
            let (mut expected, rest): (Vec<_>, Vec<_>) = (0..count as u32).partition(|&i| first(i));
            assert_eq!((low.start, low.end), (0, expected.len()));
            assert_eq!((high.start, high.end), (expected.len(), count));
            expected.extend(rest);
            assert!(items.iter().map(|item| item.index).eq(expected), "{count}");
        }
    }

    #[test]
    fn a_refit_to_the_same_boxes_changes_no_bit() {
        let boxes: Vec<_> = (0..9000_u32)
            .map(|i| {
                let p = Vec3::new((i % 90) as f32, (i / 90) as f32, (i * 7 % 13) as f32);
                // Zeros of both signs meet in the minimum of a node.
                let zero = if i % 2 == 0 { 0.0 } else { -0.0 };
                Aabb::new(Vec3::new(zero, p.y, p.z), p + 1.0)
            })
            .collect();
        let tree = Bvh::new_with(&CpuRayonBackend, &boxes).unwrap();
        let mut again = tree.clone();
        again.refit(&boxes).unwrap();
        assert_eq!(format!("{again:?}"), format!("{tree:?}"));
    }
}
