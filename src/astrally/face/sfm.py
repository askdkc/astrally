"""Estimate an undistorted shared pinhole camera from training photos only."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageOps


def localize(db, scene, image, k):
    """Localize one independent test camera without changing the reconstruction."""
    import cv2

    keypoints = db.read_keypoints(image.image_id)[:, :2]
    pairs = {}
    for idx in scene.reg_image_ids():
        geom = db.read_two_view_geometry(image.image_id, idx)
        points = scene.images[idx].points2D
        for q, t in geom.inlier_matches:
            pt = points[t]
            if pt.has_point3D():
                pairs[int(q)] = pt.point3D_id
    if len(pairs) < 12:
        raise ValueError(f"Insufficient 2D/3D matches for {image.name}")
    xyz = np.array([scene.points3D[i].xyz for i in pairs.values()])
    uv = np.ascontiguousarray(keypoints[list(pairs)], dtype=float)
    ok, r, t, inliers = cv2.solvePnPRansac(
        xyz, uv, k, None, iterationsCount=500, reprojectionError=3.0
    )
    if not ok or len(inliers) < 12:
        raise ValueError(f"Could not localize {image.name}")
    return np.column_stack((cv2.Rodrigues(r)[0], t)), len(inliers)


def recover(root, out, holdout):
    import pycolmap as col

    source = root / "color_image"
    photos = sorted(source.glob("*.png"))
    training = [p.name for p in photos if p.stem not in holdout]
    if len(training) < 3 or not holdout or not set(holdout) <= {p.stem for p in photos}:
        raise ValueError("Need training and held-out PNGs")
    sizes = set()
    for photo in photos:
        with Image.open(photo) as im:
            sizes.add(im.size)
    if len(sizes) != 1:
        raise ValueError("Shared pinhole capture requires one image resolution")
    work = out / "calibration"
    work.mkdir()
    (work / "sparse").mkdir()
    (work / "cameras_json").mkdir()
    (work / "color_image").mkdir()
    (work / "foreground_mask").mkdir()
    (work / "occlusion_mask").mkdir()
    feature_masks = work / "feature_masks"
    feature_masks.mkdir()
    for p in photos:
        mask = root / "foreground_mask" / p.name
        with Image.open(p) as im:
            alpha = im.convert("RGBA").getchannel("A")
        if mask.exists():
            with Image.open(mask) as im:
                if im.size != alpha.size:
                    raise ValueError("Mismatched feature mask")
                alpha = ImageChops.multiply(alpha, im.convert("L"))
            shutil.copyfile(mask, work / "foreground_mask" / p.name)
        obstruction = root / "occlusion_mask" / p.name
        if obstruction.exists():
            with Image.open(obstruction) as im:
                if im.size != alpha.size:
                    raise ValueError("Mismatched occlusion mask")
                alpha = ImageChops.multiply(alpha, ImageOps.invert(im.convert("L")))
            shutil.copyfile(obstruction, work / "occlusion_mask" / p.name)
        alpha.point(lambda x: 255 if x >= 128 else 0).save(feature_masks / (p.name + ".png"))
        shutil.copyfile(p, work / "color_image" / p.name)
    dbpath = work / "features.db"
    reader = col.ImageReaderOptions(camera_model="SIMPLE_PINHOLE", mask_path=feature_masks)
    extraction = col.FeatureExtractionOptions(num_threads=4)
    extraction.sift.peak_threshold = 0.002
    col.extract_features(
        dbpath,
        work / "color_image",
        image_names=[p.name for p in photos],
        camera_mode=col.CameraMode.SINGLE,
        reader_options=reader,
        extraction_options=extraction,
        device=col.Device.cpu,
    )
    col.match_exhaustive(dbpath, device=col.Device.cpu)
    options = col.IncrementalPipelineOptions()
    options.image_names = set(training)
    options.num_threads = 4
    options.min_model_size = 3
    options.mapper.init_min_num_inliers = 40
    options.mapper.init_min_tri_angle = 6
    options.random_seed = 42
    models = col.incremental_mapping(dbpath, work / "color_image", work / "sparse", options=options)
    if not models:
        raise ValueError("COLMAP found no reconstruction")
    scene = max(models.values(), key=lambda s: s.num_reg_images())
    registered = {scene.images[i].name for i in scene.reg_image_ids()}
    if registered != set(training):
        raise ValueError(
            f"Incomplete training camera registration: {sorted(registered ^ set(training))}"
        )
    k = next(iter(scene.cameras.values())).calibration_matrix()
    stats = dict(
        training=sorted(registered),
        tracks=scene.num_points3D(),
        reprojection_error=scene.compute_mean_reprojection_error(),
        test_inliers={},
    )
    db = col.Database.open(dbpath)
    try:
        for image in db.read_all_images():
            name = Path(image.name).stem
            if name in holdout:
                pose, count = localize(db, scene, image, k)
                stats["test_inliers"][name] = count
            else:
                pose = scene.images[image.image_id].cam_from_world().matrix()
            # COLMAP locates the first pixel centre at (.5,.5).
            adjusted = k.copy()
            adjusted[:2, 2] -= 0.5
            (work / "cameras_json" / f"{name}.json").write_text(
                json.dumps(dict(K=adjusted.tolist(), world2cam=pose.tolist()))
            )
    finally:
        db.close()
    (work / "sfm.json").write_text(json.dumps(stats, indent=2))
    return work
