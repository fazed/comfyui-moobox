"""Where the designs of the Studio are and how their pictures are named. The Studio Image node reads the pictures with the manager off too."""
from __future__ import annotations

import os

from .characterfiles import ID, TYPES
from .entries import SHA256
from .library import normalise_path

RECORD = "design.json"


def designs_folder(home: str) -> str:
    """The folder of the designs in MooBox's own folder `home`, one folder per design in it."""
    return normalise_path(os.path.join(home, "studio", "designs"))


def styles_folder(home: str) -> str:
    """The folder of the styles, one JSON file each, beside the designs."""
    return normalise_path(os.path.join(home, "studio", "styles"))


def picture_file(home: str, design_id: str, picture_id: str) -> str | None:
    """The file of a picture of a design, None when it is not there. The ids come from a workflow, so they are checked before they go into a path. Blocking."""
    if not ID.fullmatch(design_id) or not SHA256.fullmatch(picture_id):
        return None
    paths = (f"{designs_folder(home)}/{design_id}/{picture_id[:16]}.{extension}" for extension in TYPES.values())
    return next((path for path in paths if os.path.isfile(path) and not os.path.islink(path)), None)
