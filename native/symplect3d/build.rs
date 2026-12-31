//! Records the Git commit of the sources for render proofs. Without a checkout of this
//! package or without Git, both values are left out and the proof says `null`. This script
//! puts no path of this machine into the binary.

use std::env;
use std::path::{Path, PathBuf};
use std::process::Command;

/// The sources that go into the binary. Changes elsewhere do not make a build dirty.
const INPUTS: [&str; 4] = ["build.rs", "Cargo.toml", "Cargo.lock", "src"];

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    let Some(root) = env::var_os("CARGO_MANIFEST_DIR").map(PathBuf::from) else {
        return;
    };
    // A packaged crate can lie inside an unrelated repository, so only its own counts.
    if !root.join(".git").exists() {
        return;
    }
    let Some(commit) = git(&root, &["rev-parse", "--verify", "HEAD"]) else {
        return;
    };
    let commit = commit.trim();
    if commit.len() < 40 || !commit.bytes().all(|b| b.is_ascii_hexdigit()) {
        return;
    }
    println!("cargo:rustc-env=SYMPLECT3D_GIT_COMMIT={commit}");
    let mut status = vec!["status", "--porcelain", "--untracked-files=normal", "--"];
    status.extend(INPUTS);
    if let Some(changes) = git(&root, &status) {
        println!(
            "cargo:rustc-env=SYMPLECT3D_GIT_DIRTY={}",
            !changes.trim().is_empty()
        );
    }
    for input in INPUTS {
        println!("cargo:rerun-if-changed={input}");
    }
    // HEAD moves with a checkout, its log with a commit and the index with `git add`.
    for name in ["HEAD", "logs/HEAD", "index", "packed-refs"] {
        let path = git(&root, &["rev-parse", "--git-path", name]);
        // Cargo would run this script every time for a missing file.
        if let Some(path) = path.as_deref().map(str::trim) {
            if root.join(path).exists() {
                println!("cargo:rerun-if-changed={path}");
            }
        }
    }
}

fn git(root: &Path, args: &[&str]) -> Option<String> {
    let output = Command::new("git")
        // Without this, `status` may write the index, which would run this script again.
        .arg("--no-optional-locks")
        .args(args)
        .current_dir(root)
        // A build from inside a Git hook must not read the repository of the hook.
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_INDEX_FILE")
        .env_remove("GIT_COMMON_DIR")
        .output()
        .ok()?;
    output
        .status
        .success()
        .then(|| String::from_utf8(output.stdout).ok())
        .flatten()
}
