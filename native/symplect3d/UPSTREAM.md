# Vendored symplect3d

- Upstream: https://github.com/tuzuminami/symplect3d
- Release: `v0.5.0`
- Commit: `54b0ff7c6c9176f73989d08f26eaeb99913a91fb`
- Upstream license: MIT (`LICENSE`)
- Third-party dependency notices: `LICENSES/dependencies.txt` and each crate's
  license files under `vendor/`
- Cargo dependency lock: `Cargo.lock`; crates.io is redirected to `vendor/`
  by `.cargo/config.toml`, so builds do not need network access.

The upstream Rust crate, CLI, examples, and feature-gated GPU and adult-motion
code are kept intact. Astrally's integration code lives outside this directory.
