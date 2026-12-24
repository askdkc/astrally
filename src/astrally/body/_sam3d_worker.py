"""Run the upstream estimator with its own Python. No model or image downloads."""

import resource
import sys
import time
from pathlib import Path


def predict(image, weights, device):
    import numpy as np
    import torch
    from sam_3d_body import SAM3DBodyEstimator, load_sam_3d_body

    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA requested but unavailable")
    load_start = time.perf_counter()
    model, cfg = load_sam_3d_body(
        checkpoint_path=str(weights / "model.ckpt"),
        mhr_path=str(weights / "assets/mhr_model.pt"),
        device=device,
    )
    if device == "cpu":
        model.float()
        model.backbone_dtype = torch.float32
    estimator = SAM3DBodyEstimator(model, cfg)
    load_seconds = time.perf_counter() - load_start
    start = time.perf_counter()
    # The frame contains one person. Do not supply the scoring mask or annotations.
    results = estimator.process_one_image(image, inference_type="body")
    seconds = time.perf_counter() - start
    if len(results) != 1:
        raise ValueError("Expected one body")
    values = results[0]
    # ru_maxrss includes loading and inference, in bytes on Darwin and KiB on Linux.
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        faces=estimator.faces,
        seconds=seconds,
        load_seconds=load_seconds,
        peak_rss_bytes=peak_rss if sys.platform == "darwin" else peak_rss * 1024,
        torch_version=str(torch.__version__),
        **{
            name: np.asarray(values[name])
            for name in (
                "pred_vertices",
                "pred_cam_t",
                "focal_length",
                "pred_keypoints_2d",
                "pred_keypoints_3d",
                "mhr_model_params",
                "shape_params",
            )
        },
    )


if __name__ == "__main__":
    import numpy as np

    source, weights, device, image, output = sys.argv[1:]
    sys.path.insert(0, source)
    np.savez(output, **predict(np.load(image, allow_pickle=False), Path(weights), device))
