// SPDX-License-Identifier: MIT
//! Snapshots of rigid bodies for drawing. They lack the f64 state of the solver, so a
//! simulation cannot go on from one. The case version stands for the mesh, the recipe and
//! the code of the solver. Increase it when one of them changes.
//!
//! All words are little-endian u32, with the raw bits of each f32. A file holds 12 header
//! words (magic, format version, case version, dt, gravity, seed, tick, next ID, random
//! state, contacts so far, number of poses, number of contacts), then the poses in ID order,
//! the contacts in solver order and the CRC32 of all that. The ID u32::MAX is the ground.
//! The CRC finds accidents, not forgeries.

#[cfg(unix)]
use std::fs::Permissions;
use std::fs::{self, File, Metadata};
use std::io::{self, ErrorKind, Read, Write};
#[cfg(unix)]
use std::os::unix::fs::{fchown, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

use symplect3d::glam::{Quat, Vec3};
use symplect3d::rigid::ContactEvent;

const MAGIC: u32 = u32::from_le_bytes(*b"TAKE");
const VERSION: u32 = 1;
const HEADER: usize = 12 * 4;
const POSE: usize = 8 * 4;
const CONTACT: usize = 15 * 4;
const CRC: usize = 4;
const MAX_POSES: usize = 4096;
const MAX_CONTACTS: usize = 16384;
const MAX_BYTES: usize = 1024 * 1024;

/// What a snapshot must agree with before it is used.
#[derive(Clone, Copy, Debug)]
pub struct Case {
    pub version: u32,
    pub dt: f32,
    pub gravity_y: f32,
    pub seed: u32,
}

#[derive(Clone, Debug)]
pub struct Pose {
    pub id: u32,
    pub position: Vec3,
    pub orientation: Quat,
}

#[derive(Clone, Debug)]
pub struct Snapshot {
    pub case: Case,
    pub tick: u32,
    pub next_id: u32,
    pub rng: u32,
    /// Contacts since tick 0, those of this tick included.
    pub history: u32,
    pub poses: Vec<Pose>,
    pub events: Vec<ContactEvent>,
}

fn invalid(reason: &'static str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, reason)
}

/// Length of a file with these counts. Nothing is allocated for counts that it refuses.
fn size(poses: usize, events: usize) -> io::Result<usize> {
    if poses > MAX_POSES || events > MAX_CONTACTS {
        return Err(invalid("too many poses or contacts"));
    }
    poses
        .checked_mul(POSE)
        .and_then(|n| n.checked_add(events.checked_mul(CONTACT)?))
        .and_then(|n| n.checked_add(HEADER + CRC))
        .filter(|&n| n <= MAX_BYTES)
        .ok_or_else(|| invalid("the snapshot is too large"))
}

// Only called on fixed-size header and record slices.
fn words<const N: usize>(bytes: &[u8]) -> [u32; N] {
    std::array::from_fn(|i| u32::from_le_bytes(bytes[4 * i..4 * i + 4].try_into().unwrap()))
}

impl Case {
    fn prefix(self, tick: u32) -> [u32; 7] {
        [
            MAGIC,
            VERSION,
            self.version,
            self.dt.to_bits(),
            self.gravity_y.to_bits(),
            self.seed,
            tick,
        ]
    }
}

impl Snapshot {
    fn validate(&self) -> io::Result<()> {
        if !self.case.dt.is_finite() || self.case.dt <= 0.0 || !self.case.gravity_y.is_finite() {
            return Err(invalid("invalid time step or gravity"));
        }
        if (self.history as usize) < self.events.len() {
            return Err(invalid("fewer contacts so far than in this tick"));
        }
        let mut previous = None;
        for pose in &self.poses {
            if previous.is_some_and(|id| id >= pose.id) || pose.id >= self.next_id {
                return Err(invalid("pose IDs must rise and stay below the next ID"));
            }
            previous = Some(pose.id);
            let [x, y, z, w] = pose.orientation.to_array();
            let norm = x * x + y * y + z * z + w * w;
            // A norm that is not a number fails too.
            let unit = (norm - 1.0).abs() <= 1e-5;
            if !pose.position.is_finite() || !unit {
                return Err(invalid(
                    "a pose needs a finite position and a unit rotation",
                ));
            }
        }
        let missing = |id| self.poses.binary_search_by_key(&id, |p| p.id).is_err();
        for e in &self.events {
            let (a, b) = e.bodies;
            if missing(a) || b == Some(a) || b.is_some_and(missing) {
                return Err(invalid("a contact names the wrong bodies"));
            }
            let vectors = [e.position, e.normal, e.slip, e.friction_impulse];
            if !e.impulse.is_finite() || !vectors.iter().all(|v| v.is_finite()) {
                return Err(invalid("a contact is not finite"));
            }
        }
        Ok(())
    }

    pub fn encode(&self) -> io::Result<Vec<u8>> {
        let len = size(self.poses.len(), self.events.len())?;
        self.validate()?;
        let mut bytes = Vec::with_capacity(len);
        let mut put = |word: u32| bytes.extend_from_slice(&word.to_le_bytes());
        self.case.prefix(self.tick).into_iter().for_each(&mut put);
        put(self.next_id);
        put(self.rng);
        put(self.history);
        put(self.poses.len() as u32);
        put(self.events.len() as u32);
        for pose in &self.poses {
            put(pose.id);
            for x in pose
                .position
                .to_array()
                .into_iter()
                .chain(pose.orientation.to_array())
            {
                put(x.to_bits());
            }
        }
        for e in &self.events {
            put(e.bodies.0);
            put(e.bodies.1.unwrap_or(u32::MAX));
            for v in [e.position, e.normal, e.slip, e.friction_impulse] {
                for x in v.to_array() {
                    put(x.to_bits());
                }
            }
            put(e.impulse.to_bits());
        }
        bytes.extend_from_slice(&crc32fast::hash(&bytes).to_le_bytes());
        debug_assert_eq!(bytes.len(), len);
        Ok(bytes)
    }

    /// Replaces the file only with a complete and valid snapshot. See [publish] for the rest.
    pub fn save(&self, path: &Path) -> io::Result<()> {
        publish(path, &self.encode()?)
    }

    /// Refuses links and pipes as well as every file that [Self::decode] refuses.
    pub fn load(path: &Path, case: Case, tick: u32) -> io::Result<Self> {
        if !fs::symlink_metadata(path)?.is_file() {
            return Err(invalid("it is not a regular file"));
        }
        Self::decode(File::open(path)?, case, tick)
    }

    /// Reads the snapshot of `tick` and nothing else. The header is checked before memory is
    /// set aside for the rest, and one byte more than expected is enough to refuse the file.
    pub fn decode(mut from: impl Read, case: Case, tick: u32) -> io::Result<Self> {
        let mut header = [0; HEADER];
        from.read_exact(&mut header)?;
        let h = words::<12>(&header);
        if h[..2] != [MAGIC, VERSION] {
            return Err(invalid("not a snapshot of this format version"));
        }
        if h[..7] != case.prefix(tick) {
            return Err(invalid("it belongs to another case or tick"));
        }
        let (np, ne) = (h[10] as usize, h[11] as usize);
        let mut payload = vec![0; size(np, ne)? - HEADER - CRC];
        from.read_exact(&mut payload)?;
        let mut crc = [0; CRC];
        from.read_exact(&mut crc)?;
        let mut hash = crc32fast::Hasher::new();
        hash.update(&header);
        hash.update(&payload);
        if hash.finalize() != u32::from_le_bytes(crc) {
            return Err(invalid("its numbers do not match their CRC"));
        }
        if from.take(1).read_to_end(&mut Vec::new())? != 0 {
            return Err(invalid("bytes follow the snapshot"));
        }

        let (poses, events) = payload.split_at(np * POSE);
        let poses = poses
            .chunks_exact(POSE)
            .map(|record| {
                let [id, x, y, z, i, j, k, w] = words(record);
                Pose {
                    id,
                    position: Vec3::from_array([x, y, z].map(f32::from_bits)),
                    orientation: Quat::from_array([i, j, k, w].map(f32::from_bits)),
                }
            })
            .collect();
        let events = events
            .chunks_exact(CONTACT)
            .map(|record| {
                let w = words::<15>(record);
                let vector =
                    |i: usize| Vec3::from_array([w[i], w[i + 1], w[i + 2]].map(f32::from_bits));
                ContactEvent {
                    bodies: (w[0], (w[1] != u32::MAX).then_some(w[1])),
                    position: vector(2),
                    normal: vector(5),
                    slip: vector(8),
                    friction_impulse: vector(11),
                    impulse: f32::from_bits(w[14]),
                }
            })
            .collect();
        let snapshot = Self {
            case,
            tick,
            next_id: h[7],
            rng: h[8],
            history: h[9],
            poses,
            events,
        };
        snapshot.validate()?;
        Ok(snapshot)
    }
}

/// Writes a new file beside `path` and renames it when it is complete. A failed or interrupted
/// write therefore leaves what `path` had before. A link at `path` is replaced and not
/// followed, so the file that it names, or shares its contents with, never changes. This is no
/// protection from a power failure: the folder is not synced, so the rename can be lost.
///
/// A regular file at `path` must be writable. On Unix the new file takes over its permission
/// bits, owner and group or is not published. Access control lists and extended attributes are
/// lost.
pub fn publish(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let old = match fs::symlink_metadata(path) {
        Ok(old) if old.is_file() => Some(old),
        Err(e) if e.kind() != ErrorKind::NotFound => return Err(e),
        // A rename replaces a link, and fails for a folder.
        _ => None,
    };
    if let Some(old) = &old {
        check_writable(path, old)?;
    }
    let (part, mut file) = create_part(path, old.is_some())?;
    let written = old
        .map_or(Ok(()), |old| copy_access(&old, &file))
        .and_then(|()| file.write_all(bytes))
        .and_then(|()| file.sync_all());
    drop(file);
    written
        .and_then(|()| fs::rename(&part, path))
        .inspect_err(|_| drop(fs::remove_file(&part)))
}

/// A rename needs no permission of the file that it replaces, so this asks for it.
fn check_writable(path: &Path, old: &Metadata) -> io::Result<()> {
    let locked = old.permissions().readonly();
    // Write access of others does not count, and the superuser could open the file anyway.
    #[cfg(unix)]
    let locked = locked || old.mode() & 0o200 == 0;
    if locked {
        let reason = format!("{} is write-protected", path.display());
        return Err(io::Error::new(ErrorKind::PermissionDenied, reason));
    }
    File::options().write(true).open(path).map(drop)
}

/// The file must still be empty and private, so that nobody can open it too early.
#[cfg(unix)]
fn copy_access(old: &Metadata, file: &File) -> io::Result<()> {
    let new = file.metadata()?;
    if (new.uid(), new.gid()) != (old.uid(), old.gid()) {
        fchown(file, Some(old.uid()), Some(old.gid()))?;
    }
    file.set_permissions(Permissions::from_mode(old.mode() & 0o777))
}

/// Both files are writable, and there are no other permissions here.
#[cfg(not(unix))]
fn copy_access(_: &Metadata, _: &File) -> io::Result<()> {
    Ok(())
}

/// Creates a file next to `path` under a name that nothing has yet. On Unix only its owner can
/// open a private one.
fn create_part(path: &Path, private: bool) -> io::Result<(PathBuf, File)> {
    let mut options = File::options();
    options.write(true).create_new(true);
    #[cfg(unix)]
    if private {
        options.mode(0o600);
    }
    #[cfg(not(unix))]
    let _ = private;
    let mut number = 0;
    loop {
        let part = path.with_extension(format!("{}-{number}.part", std::process::id()));
        match options.open(&part) {
            Err(e) if e.kind() == ErrorKind::AlreadyExists => number += 1,
            file => return Ok((part, file?)),
        }
    }
}
