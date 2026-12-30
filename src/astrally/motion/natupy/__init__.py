"""NatuPy: Natural Breast Motion Physics in Python, for adult 3D characters and simulation."""

from .drive import arm_swing, drive_from_poses
from .model import (
    AT_REST,
    CONDITIONS,
    DAMPING_RANGE,
    GRAVITY,
    MAX_VOLUME_ML,
    POINTS,
    SOFTNESS_RANGE,
    VOLUMES_ML,
    NotAdultError,
    SwayModel,
)

__version__ = "0.1.0"
__all__ = [
    "AT_REST",
    "CONDITIONS",
    "DAMPING_RANGE",
    "GRAVITY",
    "MAX_VOLUME_ML",
    "POINTS",
    "SOFTNESS_RANGE",
    "VOLUMES_ML",
    "NotAdultError",
    "SwayModel",
    "arm_swing",
    "drive_from_poses",
]
