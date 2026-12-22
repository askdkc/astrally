"""The director pins the tolerances. The production agent cannot choose the tests."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from astrally.movie.project import Record

VIEWS = {
    f"y{yaw}_p{pitch}": (yaw, pitch)
    for pitch in (-30, -15, 0, 15, 30)
    for yaw in (0, 30, 60, 90, 135, 180, -135, -90, -60, -30)
}
LIGHTS = [
    "soft_front",
    "hard_side",
    "overhead",
    "under",
    "back",
    "outdoor_hdri",
    "warm_indoor",
    "point",
]
ACTIONS = [
    f"AU{number:02}_{side}"
    for number in (1, 2, 4, 5, 6, 7, 9, 10, 12, 15, 17, 18, 25, 26, 45)
    for side in ("L", "R")
]
CORRECTIVES = [
    "smile_open",
    "smile_squint",
    "blink_up",
    "open_pucker",
    "anger_nose",
    "blink_side",
    "jaw_side_corner",
]
MAPS = [
    "base_color",
    "normal",
    "micro_normal",
    "displacement",
    "roughness",
    "specular",
    "sss_mask",
    "thickness",
    "cavity",
    "blood_mask",
    "wrinkle_maps",
    "fuzz_density",
    "makeup_mask",
]
PHASES = (
    "anatomy",
    "contact",
    "cycles",
    "metal",
    "microdetail",
    "facs",
    "strain",
    "performance",
    "layers",
    "optimization",
)
# Each production receipt covers a contiguous group of face receipts.
GROUPS = {6: (1,), 7: (2, 3, 4, 5), 8: (6,), 9: (7, 8, 9), 10: (10,)}
STAGE = {n: stage for stage, phases in GROUPS.items() for n in phases}
OBSERVATIONS = {
    1: "skull mandible orbit brow cartilage muscles fat skin asymmetry topology multires "
    "nose_profile chin_curvature cameras reference_conflicts shared_mesh",
    2: "sclera cornea iris pupil limbus tear_film tear_meniscus caruncle eyelids lid_shadow "
    "lip_contact wet_dry_lips teeth gums occlusion tongue_rig",
    3: "photorealism random_walk_skin closed_mesh delighting color_spaces uv_tangents "
    "scene_linear denoise_loss",
    4: "metal_pbr diffuse_only_sss horizontal_vertical depth_normal_id_edges transmission "
    "dual_lobe_ggx corneal_refraction moving_reflections hdr cycles_comparison",
    5: "regional_pores micro_displacement brows upper_lashes lower_lashes vellus_curves "
    "anisotropy backlight lod",
    6: "left_right relative_shapes seven_correctives volume lip_teeth_contact",
    7: "strain_tensor principal_stretch compression stretch wrinkle_direction pore_tracking",
    8: "blink jaw smile gaze teeth wrinkles pores highlights fuzz audio_visemes tongue",
    9: "bare_skin foundation concealer blush eye_shadow eyeliner mascara lipstick gloss "
    "glitter sweat blood identity",
    10: "apple_gpu bandwidth memory lod frame_time quality_regression",
}
# Upper bounds per observation. Penetrations, locked highlights and other
# categorical defects always have zero tolerance.
METRICS = {
    1: "nose_depth_um chin_curvature_ppm",
    2: "lid_gap_um lip_gap_um lid_penetrations lip_penetrations teeth_penetrations",
    3: "highlight_error_ppm diffusion_r_um diffusion_g_um diffusion_b_um delta_e2000_milli",
    4: "highlight_error_ppm diffusion_r_um diffusion_g_um diffusion_b_um delta_e2000_milli "
    "refraction_mpx reflection_mpx specular_blur_pixels",
    5: "pore_spectrum_ppm fuzz_contour_mpx",
    6: "intersections volume_error_ppm",
    7: "pore_slide_mpx wrinkle_error_ppm",
    8: "blink_penetrations chin_stretch_ppm smile_volume_ppm gaze_mdeg teeth_penetrations "
    "wrinkle_error_ppm pore_slide_mpx fixed_highlights fuzz_flicker_ppm audio_viseme_us",
    9: "identity_drift_vertices",
    10: "frame_us peak_mib bandwidth_mib_s quality_loss_ppm",
}
ZERO = {
    "lid_penetrations",
    "lip_penetrations",
    "teeth_penetrations",
    "specular_blur_pixels",
    "intersections",
    "blink_penetrations",
    "fixed_highlights",
    "identity_drift_vertices",
}
SIGNALS = {
    7: "wrinkle_energy",
    8: "lid_aperture jaw_open smile gaze wrinkle_energy highlight_travel viseme tongue",
}
LIMITS = {key for names in METRICS.values() for key in names.split()} - ZERO - {
    "frame_us",
    "bandwidth_mib_s",
} | {"cycles_rgb_mae_ppm"}


class FacePolicy(Record):
    version: Literal["astrally.face-creation/1"]
    humanoit: Literal["portrait", "female-bob"]
    max_errors: dict[str, Annotated[int, Field(ge=0, le=2**31 - 1)]]

    @model_validator(mode="after")
    def exact_limits(self):
        if self.max_errors.keys() != LIMITS:
            raise ValueError(f"Expected director limits for {sorted(LIMITS)}")
        if any(v > 1_000_000 for k, v in self.max_errors.items() if k.endswith("_ppm")):
            raise ValueError("Invalid normalized face error")
        return self


def roles(n):
    result = ["technical", "visual", "modeler" if n < 6 else "animator"]
    if n in (8, 10):
        result.append("playback")
    if n in (3, 10):
        result.append("director")
    return result


def samples(n, frames):
    return {
        1: list(VIEWS),
        2: list(VIEWS),
        3: LIGHTS,
        4: LIGHTS,
        5: ["macro", "side", "back"],
        6: ACTIONS + CORRECTIVES,
        7: ["compressed", "neutral", "stretched"],
        9: ["bare", "makeup", "sweat", "blood"],
    }.get(n) or [str(i) for i in range(frames)]


def images(n, labels):
    if n in (8, 10):
        return []
    if n in (1, 3):
        prefix = "reference" if n == 1 else "raw"
        return [*labels, *(f"{prefix}.{k}" for k in labels)]
    return labels


def artifacts(n, labels):
    names = ["source", *images(n, labels)]
    if n == 1:
        names.append("preflight")
    if n == 3:
        names.extend(f"map.{name}" for name in MAPS)
    if n == 8:
        names.append("clip")
    if n == 10:
        names.append("gpu_trace")
    return names


def head_plan():
    from astrally.production.supervision import head_stages

    from .head_check import PARTS

    return dict(
        command="astrally face-workflow fit-head LOCK NEW_DIR --pin SHA256",
        version="astrally.head-fit/1",
        template="studio",
        primary_refit=(
            "astrally face-workflow fit-head LOCK NEW_DIR --primary-from PRIOR_DIR --pin SHA256"
        ),
        stages=[
            "assembly",
            "whole",
            "primary",
            "supplemental",
            "conflicts",
            "regression",
            "review",
            "texture",
        ],
        primary_views=["front", "oblique"],
        isolation_layers=["head", "hair", "assembly"],
        blocks_on_missing_evidence=True,
        independent_visual_review=True,
        supervised_stages=head_stages(),
        source="Blender Studio Human Base Meshes v1.4.1 / Body Female - Realistic",
        multires_level=3,
        legacy="--base custom",
        required_regions=PARTS,
        minimum_iou=0.95,
        maximum_landmark_error_fraction=0.05,
        verifier="Lispect",
        status="pending",
    )


def plan():
    from .match import ANGLES
    from .regions import LABELS, ORBIT, VISIBLE

    return dict(
        version="astrally.face-creation/1",
        local=dict(
            command="astrally face-workflow match LOCK SCENE.blend NEW_DIR --pin SHA256",
            signatures_required=False,
            before_texture=head_plan(),
            verifier="Lispect",
            views=list(ANGLES),
            minimum_per_view=dict(silhouette_iou=0.95, foreground_rgb=0.95),
            lock_version="astrally.portrait/2",
            region_labels={k: i for i, k in enumerate(LABELS, 1)},
            required_regions=VISIBLE,
            minimum_per_region=dict(iou=0.95, rgb=0.95, ssim=0.95),
            diagnostic_orbit=ORBIT,
            visual_review="pending",
        ),
        studio_certification="optional",
        certified=False,
        director_limits=sorted(LIMITS),
        zero_tolerance=sorted(ZERO),
        views=VIEWS,
        maps=MAPS,
        phases=[
            dict(
                phase=n,
                name=name,
                production_stage=STAGE[n],
                signers=roles(n),
                files=artifacts(n, samples(n, 0)),
                extra_fields={1: ["geometry"], 3: ["skin_material"], 6: ["controls"]}.get(n, []),
                observations=OBSERVATIONS[n].split(),
                errors=METRICS[n].split(),
                signals=SIGNALS.get(n, "").split(),
                samples=samples(n, 0) if n not in (8, 10) else "every frame",
            )
            for n, name in enumerate(PHASES, 1)
        ],
    )
