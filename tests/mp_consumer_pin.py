"""Single reviewed pin for the exact MP consumer wheel (public SHA-256)."""

import hashlib
from pathlib import Path

# This value is an immutable artifact digest, not a credential. Both independent
# MP consumer drivers must verify exactly this same versioned wheel.
_MP_WHEEL_SHA256 = "66bab4529d026130bbff87c5f8711733d266fe1d84994ec2e11e78d617275dad"


def reviewed_wheel(root: Path) -> Path:
    wheel = root / "vendor/alxprgs_sso-0.3.0-py3-none-any.whl"
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != _MP_WHEEL_SHA256:
        raise ValueError("Unexpected MP consumer SDK; review its pinned artifact first")
    return wheel
