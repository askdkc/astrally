"""Render independently replaceable shots, then the common edit and grade."""

from concurrent.futures import ThreadPoolExecutor
from shutil import copyfile, disk_usage
from time import perf_counter

from astrally.movie.project import fingerprint, read_json, sha256

from . import metal
from .cel_guard import check_policy, enforce
from .composite import blend, graph, processor, read, save_exr
from .counts import black_frame, count_pixels, same_frame
from .storage import Assets, ShotCache, new_take, write
from .timeline import Edit, captions, compose, exchange, mix, title_layer


def _straight_cut(edit, active, frame):
    if len(active) != 1 or edit.grade:
        return False
    clip = active[0]
    return (
        not clip.track
        and clip.start + clip.fade_in <= frame < clip.end - clip.fade_out
        and not any(t.burn and t.start <= frame < t.end for t in edit.titles)
    )


def estimate(recipe, out, proxy=False, checkpoint=None):
    """Uncompressed half RGBA and PCM budgets, grouped by destination volume."""
    edit = Edit.model_validate(read_json(recipe))
    edit.check()
    guarded = check_policy(edit, proxy=proxy, checkpoint=checkpoint)
    size = edit.proxy_size if proxy else edit.size
    if not size or size[0] * edit.size[1] != size[1] * edit.size[0]:
        raise ValueError("Expected matching proxy and master aspect ratios")
    pixels = size[0] * size[1] * 8
    frames = edit.frames
    shots = sum(c.end - c.start for c in edit.clips)
    audio = edit.tick(frames) * 6 * (1 + len({s.stem for s in edit.audio}))
    volumes = {}

    def add(dest, **costs):
        root = dest.resolve()
        while not root.exists():
            root = root.parent
        volume = volumes.setdefault(
            root.stat().st_dev, dict(free=disk_usage(root).free, bytes=0, paths=[])
        )
        volume["paths"].append(dict(path=str(dest), **costs))
        volume["bytes"] += sum(costs.values())
        volume["fits"] = volume["free"] >= volume["bytes"]

    add(
        out,
        master=pixels * frames,
        shots=pixels * shots,
        pcm=audio,
        **({"guarded_frames_upper_bound": pixels * shots} if guarded else {}),
    )
    if checkpoint:
        add(checkpoint, cache=pixels * shots)
    return dict(frames=frames, size=size, uncompressed_bytes=list(volumes.values()))


def run(
    recipe,
    out,
    reuse=None,
    proxy=False,
    backend="cpu",
    checkpoint=None,
    *,
    assets_type=Assets,
    color_device=None,
):
    from astrally.production.gates import guard_work

    approval = (
        None
        if proxy
        else guard_work(recipe, out, stage=11, bindings={(10, "recipe"): sha256(recipe)})
    )
    start = perf_counter()
    with new_take(out) as work, ThreadPoolExecutor(max_workers=1) as reader:
        assets = assets_type(recipe, work, reuse)
        edit = Edit.model_validate(assets.sources)
        edit.check()
        if not proxy and any(s.preview_only for s in edit.audio):
            raise ValueError("Scratch dialogue can only be used with finish render --proxy")
        guard_results = enforce(
            assets, edit, backend=backend, reuse=reuse, proxy=proxy, checkpoint=checkpoint
        )
        size = edit.proxy_size if proxy else edit.size
        if not size or size[0] * edit.size[1] != size[1] * edit.size[0]:
            raise ValueError("Expected matching proxy and master aspect ratios")
        if backend == "metal":
            from astrally.core.mlx_backend import runtime

            device = runtime().device_info()["device_name"]
        else:
            device = "cpu"
        cache = ShotCache(checkpoint, out) if checkpoint else None
        audio = mix(edit, assets)
        captions(edit, work)
        exchange(edit, work)
        (work / "master").mkdir()
        pending = {}
        audit = None
        if color_device:
            from .color_audit import SourceAudit

            audit = SourceAudit(color_device)

        def use_metal(image):
            return backend == "metal" and metal.eligible(image) and metal.available()

        def fetch(c, f, *, straight=False):
            nodes = c.proxy_nodes if proxy and c.proxy_nodes else c.nodes
            name = f"shots/{c.id}/frame-{f:06}.exr"
            if name in assets.outputs:
                return read(work / name)
            hashes = []
            pins = {}
            for n in nodes:
                if n.op in ("ocio", "lut"):
                    _, digests, files = processor(n, assets.path(n.field, f), assets)
                    hashes.extend(digests)
                    pins.update(zip(files, digests, strict=True))
                for path in (
                    (n.proxy if proxy and n.proxy else n.source),
                    n.mask,
                    n.field,
                    n.protect,
                ):
                    if path:
                        resolved = assets.path(path, f)
                        pins[resolved] = assets.digest(resolved)
                        hashes.append(pins[resolved])
                if audit and n.op == "source":
                    path = assets.path(n.proxy if proxy and n.proxy else n.source, f)
                    audit.register(path, c.id, f, n.id)
            deps = ["comp/2", device, size, proxy, f, [n.model_dump() for n in nodes], hashes]

            verified = None

            def produce(dest):
                nonlocal verified
                # Overlap one PNG decode with the preceding EXR write. Resolve
                # and pin on the main thread, then use the ordinary graph checks.
                if (
                    not (cache or reuse or proxy or guard_results)
                    and len(nodes) == 1
                    and nodes[0].op == "source"
                    and nodes[0].source
                    and nodes[0].source.lower().endswith(".png")
                    and c.speed == "1"
                    and not c.ramp
                    and 65536 <= size[0] * size[1] <= 4096**2
                ):
                    ready = pending.pop((c.id, f), None)
                    if not pending and f + 1 < c.first + c.end - c.start:
                        path = assets.path(nodes[0].source, f + 1)
                        pending[c.id, f + 1] = (
                            path,
                            reader.submit(audit.load if audit else read, path),
                        )
                    image = graph(
                        nodes,
                        assets,
                        f,
                        size,
                        proxy,
                        backend,
                        pending=ready,
                        loader=audit.load if audit else None,
                    )
                elif audit:
                    image = graph(nodes, assets, f, size, proxy, backend, loader=audit.load)
                else:
                    image = graph(nodes, assets, f, size, proxy, backend)
                if use_metal(image):
                    metal.save(dest, image)
                else:
                    verified = save_exr(dest, image)

            if not cache:
                path = assets.build(name, deps, produce)
                if verified is not None:
                    return verified if straight else verified.astype("f")
                return read(path)
            key = fingerprint(deps)
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            row = cache.restore(key, dest)
            if row:
                assets.outputs[name] = dict(key=key, sha256=row["sha256"])
                return read(dest)
            image = read(assets.build(name, deps, produce))
            if any(sha256(path) != digest for path, digest in pins.items()):
                raise ValueError("An input changed before checkpoint")
            cache.publish(dest, assets.outputs[name])
            return image

        log = []
        unexpected = []
        previous = None
        metal_frames = 0
        copied = 0
        for frame, active in edit.picture_frames():
            # An unchanged, just-verified CPU shot already has the exact master
            # representation. Never share writable inodes, or trust reused EXRs.
            straight = (
                backend == "cpu"
                and not guard_results
                and not cache
                and not reuse
                and _straight_cut(edit, active, frame)
            )
            if straight:
                clip = active[0]
                source_frame = clip.source_frame(frame)
                p = fetch(clip, source_frame, straight=True)
            else:
                p = compose(active, frame, fetch)
            if edit.grade:
                p = graph(edit.grade, assets, frame, size, proxy, backend, p)
            for t in edit.titles:
                if t.burn and t.start <= frame < t.end:
                    layer = title_layer(
                        t, assets.path(edit.font), size, size[0] / edit.size[0], frame
                    )
                    p = blend(p, layer, 1, over=True)
            dest = work / f"master/frame-{frame:06}.exr"
            if straight and p.dtype == "e":
                name = f"shots/{clip.id}/frame-{source_frame:06}.exr"
                copyfile(work / name, dest)
                digest = sha256(dest)
                if digest != assets.outputs[name]["sha256"]:
                    raise ValueError("Changed shot during master copy")
                assets.outputs[str(dest.relative_to(work))] = dict(sha256=digest)
                half = p
                # The edit consumes the decoded, already rounded shot.
                outside_sdr, transparent = count_pixels(half.astype("f"), half)
                black = black_frame(half)
                repeat = same_frame(half, previous)
                copied += 1
            elif use_metal(p) and (previous is None or previous.flags.c_contiguous):
                half, outside_sdr, transparent, black, repeat = metal.save(dest, p, previous)
                metal_frames += 1
            else:
                half = save_exr(dest, p)
                outside_sdr, transparent = count_pixels(p, half)
                black = black_frame(half)
                repeat = same_frame(half, previous)
            for flag, allowed, label in [
                (black, edit.black, "black"),
                (repeat, edit.holds, "duplicate"),
            ]:
                if flag and not any(a.start <= frame < a.end for a in allowed):
                    unexpected.append(dict(frame=frame, issue=label))
            previous = half
            log.append(
                dict(
                    frame=frame,
                    sources={c.id: c.source_frame(frame) for c in active},
                    sample=edit.tick(frame),
                    black=black,
                    duplicate=repeat,
                    outside_sdr=outside_sdr,
                    transparent=transparent,
                )
            )
        write(work / "frames.json", log)
        if approval:
            from .delivery import approved_inputs

            approved_inputs(assets.inputs, approval["files"][10])
        summary = assets.report(
            version="astrally.finish/1",
            certified=False,
            device=device,
            **({"straight_copies": copied} if copied else {}),
            **({"lispect_metal_frames": metal_frames} if backend == "metal" else {}),
            proxy=proxy,
            size=size,
            frames=edit.frames,
            fps=edit.fps,
            audio=audio,
            unexpected=unexpected,
            **({"cel_guard": guard_results, "cel_guard_backend": backend} if guard_results else {}),
            **({"checkpoint_hits": cache.hits} if cache else {}),
            **({"color_quality": audit.report()} if audit else {}),
            seconds=perf_counter() - start,
        )
    return summary
