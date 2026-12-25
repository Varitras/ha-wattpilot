"""Read the firmware names a charger reports as versions."""

from __future__ import annotations

import re

from packaging.version import InvalidVersion, Version

# A release candidate is installed as "44.0-rc1-4-g065980e095" and offered as
# "44.0-rc1-4". The end names the build, and no version may carry it.
_BUILD_HASH = re.compile(r"-g[0-9a-f]{4,}$")


def parse_firmware(name: str | None) -> Version | None:
    """Return the version a firmware name stands for, None if it is none."""
    if name is None:
        return None
    try:
        return Version(_BUILD_HASH.sub("", name))
    except InvalidVersion:
        return None
