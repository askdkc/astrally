"""Check the launcher context before starting a Blender script on macOS."""

import json
import os
from pathlib import Path
import subprocess
import sys


def capabilities():
    import ctypes

    root = "/System/Library/Frameworks"
    graphics = ctypes.CDLL(f"{root}/CoreGraphics.framework/CoreGraphics")
    graphics.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
    graphics.CGSessionCopyCurrentDictionary.argtypes = ()
    session = graphics.CGSessionCopyCurrentDictionary()
    if session:
        foundation = ctypes.CDLL(f"{root}/CoreFoundation.framework/CoreFoundation")
        foundation.CFRelease.argtypes = (ctypes.c_void_p,)
        foundation.CFRelease.restype = None
        foundation.CFRelease(session)
    metal = ctypes.CDLL(f"{root}/Metal.framework/Metal")
    metal.MTLCreateSystemDefaultDevice.restype = ctypes.c_void_p
    metal.MTLCreateSystemDefaultDevice.argtypes = ()
    return {
        "desktop_session": bool(session),
        "metal_device": bool(metal.MTLCreateSystemDefaultDevice()),
    }


def require_blender_access():
    """Fail closed if this process cannot reach Blender’s offscreen prerequisites."""
    if sys.platform != "darwin":
        return
    help_text = (
        "Use a macOS desktop session with Metal access. If starting from Codex, "
        "run the specific Blender command with approval (require_escalated). "
        "Even a background render using the CPU can need offscreen graphics."
    )
    if os.environ.get("CODEX_SANDBOX") == "seatbelt":
        raise PermissionError(f"Blender was not started: macOS Codex sandbox. {help_text}")
    try:
        # Probe real APIs without loading AppKit or launching Blender. Bound the
        # probe and isolate any driver failure from the production process.
        probe = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve())],
            capture_output=True, text=True, check=True, timeout=5,
        )
        status = json.loads(probe.stdout)
        if not isinstance(status, dict) or not all(
            type(status.get(key)) is bool for key in ("desktop_session", "metal_device")
        ):
            raise ValueError("invalid capabilities")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise PermissionError(f"Blender was not started: macOS graphics preflight failed. {help_text}") from exc
    missing = [label for key, label in (("desktop_session", "desktop session"),
                                        ("metal_device", "Metal device")) if not status[key]]
    if missing:
        raise PermissionError(f"Blender was not started: no {' or '.join(missing)}. {help_text}")


if __name__ == "__main__":
    print(json.dumps(capabilities()))
