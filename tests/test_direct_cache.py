import sys
from pathlib import Path
from types import SimpleNamespace

from astrally.direct import host_cache


def test_compile_cache_hits_invalidations_and_private_fallback(tmp_path, monkeypatch):
    builds = []
    cache = tmp_path / "metal"
    monkeypatch.setenv("ASTRALLY_METAL_HOME", str(cache))
    monkeypatch.setattr(host_cache, "__file__", str(tmp_path / "host_cache.py"))
    source = tmp_path / "character.mm"
    source.write_text("first")
    original_stat = Path.stat

    def stat(path, **kwargs):
        if str(path) == "/usr/bin/clang++":
            return SimpleNamespace(st_mtime_ns=1)
        return original_stat(path, **kwargs)

    def compile_host(args, **kwargs):
        builds.append(args)
        Path(args[-1]).write_bytes(source.read_bytes())
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(host_cache.subprocess, "run", compile_host)
    with host_cache.compiled_host("character") as first:
        assert first.read_bytes() == b"first"
    with host_cache.compiled_host("character", tmp_path / "log") as hit:
        assert first == hit and len(builds) == 1
    first.write_bytes(b"corrupt")
    with host_cache.compiled_host("character") as rebuilt:
        assert rebuilt.read_bytes() == b"first" and len(builds) == 2
    source.write_text("second")
    with host_cache.compiled_host("character") as updated:
        assert updated != first and updated.read_bytes() == b"second"
    cache.chmod(0o777)
    with host_cache.compiled_host("character") as private:
        assert not private.is_relative_to(cache)
    assert not private.exists() and len(builds) == 4


def test_macos_readonly_home_uses_only_private_temp(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.write_text("not writable as a directory")
    temp = tmp_path / "temp"
    temp.mkdir(mode=0o700)
    monkeypatch.delenv("ASTRALLY_METAL_HOME", raising=False)
    monkeypatch.setattr(host_cache.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(host_cache, "gettempdir", lambda: str(temp))
    assert host_cache._private_cache() == temp.resolve() / "astrally-native" / "direct"
    temp.chmod(0o777)
    assert host_cache._private_cache() is None


def test_lispect_cache_tracks_the_compiler_behind_the_release_wrapper(tmp_path, monkeypatch):
    wrapper = tmp_path / "tools" / "lispect"
    wrapper.parent.mkdir()
    wrapper.touch(mode=0o700)
    binary = tmp_path / "lispect"
    binary.write_bytes(b"first")
    compiler_dir = tmp_path / "compiler"
    compiler_dir.mkdir()
    (compiler_dir / "lispect.h").touch()
    (tmp_path / "review_pixels.lisp").touch()
    (tmp_path / "review_pixels_buffers.lisp").touch()
    (tmp_path / "buffer_emit.lisp").touch()

    monkeypatch.setenv("LISPECT", str(wrapper))
    monkeypatch.setenv("ASTRALLY_METAL_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("LISPECT_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(host_cache, "__file__", str(tmp_path / "host_cache.py"))
    original_which = host_cache.shutil.which
    monkeypatch.setattr(
        host_cache.shutil, "which",
        lambda name, **kw: sys.executable if name == "clang" else original_which(name, **kw),
    )
    translated = []

    def run(args, **kwargs):
        if args[0] == str(wrapper):
            assert kwargs["env"]["LISPECT_RUNTIME_DIR"] == str(compiler_dir)
            translated.append(args[1])
            return SimpleNamespace(returncode=0, stdout=b"generated C")
        Path(args[-1]).write_bytes(binary.read_bytes())
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(host_cache.subprocess, "run", run)
    with host_cache.compiled_host("review_pixels") as first:
        assert first.read_bytes() == b"first"
    with host_cache.compiled_host("review_pixels") as cached:
        assert cached == first and translated == ["emit-c", "run"]
    binary.write_bytes(b"upgraded")
    with host_cache.compiled_host("review_pixels") as upgraded:
        assert upgraded != first and upgraded.read_bytes() == b"upgraded"
    assert translated == ["emit-c", "run", "emit-c", "run"]
