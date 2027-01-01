# Vendored symplect3d

- Upstream: https://github.com/tuzuminami/symplect3d
- Release: `v0.5.0`
- Commit: `54b0ff7c6c9176f73989d08f26eaeb99913a91fb`
- Upstream license: MIT (`LICENSE`)
- Third-party dependency notices: `LICENSES/dependencies.txt` and each crate's
  license files under `vendor/`
- Cargo dependency lock: `Cargo.lock`; crates.io is redirected to `vendor/`
  by `.cargo/config.toml`, so builds do not need network access.

Local garment changes to the pinned base are in `src/cloth/contact.rs` and
`src/cloth/layered.rs`. They add distance-offset CCD, reusable inspection
trees and hard thickness constraints including initial separation and pin
validation. Keep these changes when updating the vendor tree. The cache
adapter lives in `../symplect-garment`.
