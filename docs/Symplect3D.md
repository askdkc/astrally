# Local symplect3d integration

Astrally vendors [symplect3d](https://github.com/tuzuminami/symplect3d) v0.5.0
and its locked Cargo dependency graph under `native/symplect3d`. Source,
examples, guides, dependency licenses, and the optional `wgpu` and
`adult-motion` feature code stay local. `Cargo.lock` and the crate's Cargo
configuration make builds offline and reproducible. `UPSTREAM.md` records the
release and source commit.

Build the CPU engine from the vendored source. The optional GPU feature also
builds from vendored crates and needs a supported GPU runtime.

```sh
astrally symplect3d status
astrally symplect3d build
astrally symplect3d build --wgpu
```

For one upstream `qa.json`, Astrally translates the measured dimensions,
geometry-parity count, Clay chroma counts, checksums, and pass bit into bounded
integer facts and proves them with Lispect:

```sh
astrally symplect3d check work/symplect3d-r01/qa.json --proof work/symplect3d-r01/proof.json
```

Astrally first runs the vendored engine's `verify` against the proof, checks
that the report is a listed artifact and agrees with the verified frame, then
passes the measured integer QA fields to Lispect. This proves the report facts
only; it does not certify artistic quality or replace Astrally's production
review.
