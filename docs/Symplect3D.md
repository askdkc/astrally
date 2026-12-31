# symplect3d bridge

Astrally exposes the upstream [symplect3d](https://github.com/tuzuminami/symplect3d)
Rust CLI through `astrally symplect3d`. Install the upstream v0.5.0 CLI separately;
the Python package does not download, build, or vendor its source.

Before forwarding a request, Astrally requires Lispect and Z3 and verifies a
closed dispatch theorem for the supported operation set. This proves that the
bridge only dispatches the listed operations. It does not prove render quality,
scene correctness, or the engine's output. Use symplect3d's own `verify` and
`render --proof` features for its render evidence, then inspect the saved
artifacts under the applicable Astrally review gates.

```sh
astrally symplect3d info --json
astrally symplect3d list-scenes
astrally symplect3d render --scene pole --pass both --out work/symplect3d-r01
astrally symplect3d verify work/symplect3d-r01/proof.json
```

Astrally passes the operation and remaining arguments as separate process
arguments. The supported operations are `info`, `list-scenes`, `render`,
`verify`, `benchmark`, `autotune`, `parity`, and `audio`.
