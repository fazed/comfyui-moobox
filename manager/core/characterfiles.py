"""Where the images of a character are and how their files are named. The Character Image node reads them with the manager off too."""
from __future__ import annotations

import os
import re

from .entries import SHA256
from .library import normalise_path
from .recipes import is_absolute
from .settings import SettingsStore

ID = re.compile(r"[0-9a-f]{32}")
ROLES = ("sheet", "face", "full_body", "other")
TYPES = {"png": "png", "jpeg": "jpg", "webp": "webp"}


def characters_folder(setting, home: str) -> str:
    """The folder of the setting `characters_path`, else the one in MooBox's own folder `home`."""
    path = setting.strip() if isinstance(setting, str) else ""
    return normalise_path(path if path and is_absolute(path) else os.path.join(home, "characters"))


def image_file(home: str, character_id: str, image_id: str) -> str | None:
    """The file of an image in the library of this system, None when it is not there. The ids come from a workflow, so they are checked before they go into a path. Blocking."""
    if not ID.fullmatch(character_id) or not SHA256.fullmatch(image_id):
        return None
    folder = characters_folder(SettingsStore(os.path.join(home, "settings.json")).current()["characters_path"], home)
    paths = (f"{folder}/{character_id}_{image_id[:16]}.{extension}" for extension in TYPES.values())
    return next((path for path in paths if os.path.isfile(path) and not os.path.islink(path)), None)
