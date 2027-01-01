# Lispect compiler

The compiler source and C and Metal runtime headers come from Lispect v0.15.2,
commit `537ab12c3b5c97bafe9b2c5a59a47cf3c65c1f38`. The MIT license is included
in this directory. Astrally builds only the compiler and supplies its own
Lispect programs from the surrounding package.

The Apple silicon bundle contains the native compiler rebuilt from the
matching upstream runtime and bootstrap sources in this directory. The
bootstrap ran twice and checked that both compiler images and runtime shells
were byte-identical. Rebuild it from this directory using the upstream
v0.15.2 native seed (the gzip archive has SHA-256
`313ed4a6a3632ee9da9c7afbc489f4737295b9e7d0c99f26c4bdab08df6ac995`).

```sh
set -e
work=$(mktemp -d)
seed=/absolute/path/to/unpacked/lispect-arm64-seed
"$seed" build --arm64 bootstrap/build.lisp -o "$work/bootstrap"
"$work/bootstrap" "$seed" "$work"
gzip -nc "$work/b/first" > native/macos-arm64/lispect.gz
```

The runtime bootstrap uses Apple's assembler and linker. The resulting
compiler emits native executables directly. To regenerate a bundled
application, use that compiler to run `--json verify PROGRAM`, then
`build --safe --arm64 PROGRAM -o APP`. Compress APP with `gzip -nc` and
record the source and decompressed executable SHA-256 values and proof
counts in `native/macos-arm64/manifest.json`. The applications use
`production/{anime_director,h3_preflight,sculta_box}.lisp`.

To reproduce the portable C bootstrap using the matching upstream release,
run this from this directory. The resulting compiler must reproduce the same
uncompressed C from the same Lisp source.

```sh
set -e
work=$(mktemp -d)
lispect emit-c compiler/lispect.lisp > "$work/lispect.c"
clang -std=c11 -O1 -Icompiler "$work/lispect.c" -pthread -lm -o "$work/lispect"
"$work/lispect" emit-c compiler/lispect.lisp > "$work/rebuilt.c"
cmp "$work/lispect.c" "$work/rebuilt.c"
gzip -nc "$work/lispect.c" > compiler/lispect.c.gz
```
