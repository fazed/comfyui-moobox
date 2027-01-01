"""The only module of the manager that imports ComfyUI."""
from __future__ import annotations

from importlib import metadata

import folder_paths
from server import PromptServer

from . import install


def versions() -> dict:
    """What ComfyUI reports about itself, for the environment panel."""
    found = {}
    try:
        from comfyui_version import __version__
        found["comfyui_version"] = __version__
    except ImportError:
        pass
    try:
        found["frontend_version"] = metadata.version("comfyui-frontend-package")
    except metadata.PackageNotFoundError:
        pass
    return found


def sampling() -> dict[str, list[str]]:
    """The samplers and schedulers ComfyUI knows now. Read at every request: a pack can add its own after the manager was installed."""
    from comfy import samplers
    return {"samplers": list(samplers.KSampler.SAMPLERS), "schedulers": list(samplers.SCHEDULER_NAMES)}


class BridgeTransport:
    """What the bridge needs of ComfyUI's websocket server: one event to one tab, and the tabs that are connected."""

    def __init__(self, server: PromptServer):
        self.server = server

    def send(self, event: str, data: dict, sid: str) -> None:
        self.server.send_sync(event, data, sid)

    def connected(self) -> set[str]:
        return set(self.server.sockets)


def install_in_comfy() -> bool:
    server = PromptServer.instance
    return install(server, lambda: folder_paths.get_user_directory(), lambda name: folder_paths.get_folder_paths(name), versions, BridgeTransport(server), sampling)
