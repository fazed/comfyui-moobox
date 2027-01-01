from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from urllib.parse import urljoin, urlsplit

import aiohttp
import psutil
import torch
from aiohttp import web
import comfy.model_management
import comfy.utils
import folder_paths
from server import PromptServer

from .image_metadata import export_previews
from .jobs import install as install_jobs
from .loaders import anima_sizes, combined_name, component_files, component_labels, header_info, model_name, model_path, unet_path
from .logic import ANIMA_SIZES, COMPONENTS, header_words, order_anima, order_illustrious, preview_file, resolve_lora_name
from .manager import preview_of
from .manager.comfy import install_in_comfy
from .manager.core.netfetch import MAX_REDIRECTS, check_addresses
from .manager.core.sidecar import DetailError
from .manager.http.guard import guard_write
from .nodes import TAGS_FILE, file_fit, in_family, resolve_lora, set_free_encoders, tag_categories

install_jobs(PromptServer.instance)
install_in_comfy()

MAX_TAGS_BYTES = 64 * 1024 * 1024


def preview_for(path: str) -> str | None:
    return preview_of(path) or preview_file(path, os.path.isfile)


def preview_path(name: str) -> str | None:
    return preview_for(resolve_lora(name))


def embedded_words(name: str) -> list[str]:
    path = resolve_lora(name)
    if not path.lower().endswith(".safetensors"):
        return []
    return header_words(comfy.utils.safetensors_header(path))


FIT_ORDER = {"same": 0, "remap": 1, "partial": 2}


def search_names(query: list[str], family: str, model_blocks: int | None) -> list[str]:
    names = [name for name in folder_paths.get_filename_list("loras") if all(word in name.casefold() for word in query)]
    if family != "Any":
        names = [name for name in names if in_family(name, family)]
    if model_blocks is not None:
        names.sort(key=lambda name: FIT_ORDER.get(file_fit(name, model_blocks)["fit"], 3))
    return names


@PromptServer.instance.routes.get("/moobox-lora/search")
async def search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").casefold().split()
    offset = request.query.get("offset", "")
    offset = int(offset) if offset.isdecimal() else 0
    blocks = request.query.get("model_blocks", "")
    matching = await asyncio.to_thread(search_names, query, request.query.get("family", "Any"), int(blocks) if blocks.isdecimal() else None)
    return web.json_response({"names": matching[offset:offset + 50], "total": len(matching)})


def lora_fits(names: list, model_blocks: int | None, auto_remap: bool) -> dict[str, dict]:
    files = folder_paths.get_filename_list("loras")
    fits = {}
    for name in names:
        try:
            file = resolve_lora_name(name, files)
            fits[name] = {"file": file, **file_fit(file, model_blocks, auto_remap)}
        except ValueError:
            continue
    return fits


# The file of each LoRA, whether it has a text encoder part and how it goes on an Anima model of model_blocks blocks. Names are matched as the loaders match them; those they would not find are left out.
@PromptServer.instance.routes.post("/moobox-lora/fit")
async def fit(request: web.Request) -> web.Response:
    body = await request.json()
    names = body.get("names") if isinstance(body, dict) else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names) or not isinstance(body.get("model_blocks"), int | None):
        return web.json_response({"error": "Send names and model_blocks."}, status=400)
    return web.json_response({"loras": await asyncio.to_thread(lora_fits, names, body.get("model_blocks"), body.get("auto_remap", True) is True)})


@PromptServer.instance.routes.get("/moobox-lora/words")
async def words(request: web.Request) -> web.Response:
    try:
        result = await asyncio.to_thread(embedded_words, request.query.get("name", ""))
    except (ValueError, FileNotFoundError) as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    return web.json_response({"words": result})


@PromptServer.instance.routes.get("/moobox-lora/preview")
async def preview(request: web.Request) -> web.Response:
    try:
        path = await asyncio.to_thread(preview_path, request.query.get("name", ""))
    except (ValueError, FileNotFoundError) as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "max-age=300"})


@PromptServer.instance.routes.get("/moobox-model/preview")
async def model_preview(request: web.Request) -> web.Response:
    try:
        path = await asyncio.to_thread(lambda: preview_for(model_path(request.query.get("folder", ""), request.query.get("name", ""))))
    except (ValueError, FileNotFoundError) as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "max-age=300"})


# `file` is the listed name of a saved one. Without a folder the name is a value of Load Combined, which lists both folders.
def family_info(folder: str | None, name: str) -> dict:
    file = combined_name(name) if folder is None else model_name(folder, name)
    info = header_info(unet_path(file) if folder is None else model_path(folder, file)) or {}
    blocks = info.get("blocks")
    return {"file": file, "anima": blocks is not None, "blocks": blocks, "family": None if blocks is None else "Anima", "size": ANIMA_SIZES.get(blocks),
            "connector": info.get("connector"), "kind": info.get("kind")}


@PromptServer.instance.routes.get("/moobox-model/family")
async def model_family(request: web.Request) -> web.Response:
    try:
        info = await asyncio.to_thread(family_info, request.query.get("folder"), request.query.get("name", ""))
    except (ValueError, FileNotFoundError) as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    return web.json_response(info)


# The sizes of the Anima models among the names a loader lists, for the labels in its model list; null for an unknown size, and no entry for any other file.
@PromptServer.instance.routes.get("/moobox-model/sizes")
async def model_sizes(request: web.Request) -> web.Response:
    try:
        sizes = await asyncio.to_thread(anima_sizes, request.query.get("folder"))
    except ValueError as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    return web.json_response({"sizes": sizes})


# What kind of file each text encoder or VAE of a folder is and its precision, for the labels in Load Combined; null for what the header does not say.
@PromptServer.instance.routes.get("/moobox-model/kinds")
async def model_kinds(request: web.Request) -> web.Response:
    try:
        kinds = await asyncio.to_thread(component_labels, request.query.get("folder"))
    except ValueError as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    return web.json_response({"kinds": kinds})


# The text encoders and VAEs Load Combined lists, by kind, with the kind the family needs; null for a file whose header says nothing.
@PromptServer.instance.routes.get("/moobox-model/components")
async def model_components(request: web.Request) -> web.Response:
    family = request.query.get("family")
    if family not in COMPONENTS:
        return web.json_response({"error": "Unknown model family."}, status=400)
    return web.json_response(await asyncio.to_thread(component_files, family))


# Text encoder and VAE of one checkpoint, asked for a saved value that Load Checkpoint no longer lists; null when the header says nothing.
@PromptServer.instance.routes.get("/moobox-model/parts")
async def model_parts(request: web.Request) -> web.Response:
    try:
        info = await asyncio.to_thread(lambda: header_info(model_path("checkpoints", request.query.get("name", ""))))
    except (ValueError, FileNotFoundError) as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    return web.json_response(info and {"text_encoder": info["text_encoder"], "vae": info["vae"]})


@PromptServer.instance.routes.post("/moobox-save/export")
async def export_saved(request: web.Request) -> web.Response:
    try:
        body = await request.json()
        images = body.get("images") if isinstance(body, dict) else None
        saved = await asyncio.to_thread(export_previews, folder_paths.get_temp_directory(), folder_paths.get_output_directory(), images)
    # Returned, not raised: ComfyUI's middleware replaces the text of a raised HTTP error with a generic one.
    except FileNotFoundError as error:
        return web.json_response({"error": str(error)}, status=404)
    except FileExistsError as error:
        return web.json_response({"error": str(error)}, status=409)
    except ValueError as error:
        return web.json_response({"error": str(error)}, status=400)
    return web.json_response({"saved": saved})


# cpu_percent(interval=None) measures since the previous call; this first call sets the baseline.
psutil.cpu_percent(interval=None)


def memory_usage(device) -> dict[str, int]:
    total = comfy.model_management.get_total_memory(device)
    return {"used": total - comfy.model_management.get_free_memory(device), "total": total}


@PromptServer.instance.routes.get("/moobox-system")
async def system(request: web.Request) -> web.Response:
    device = comfy.model_management.get_torch_device()
    return web.json_response({
        "cpu": psutil.cpu_percent(interval=None),
        "ram": memory_usage(torch.device("cpu")),
        "vram": None if device.type == "cpu" else memory_usage(device),
    })


def save_tags(data: bytes) -> None:
    os.makedirs(os.path.dirname(TAGS_FILE), exist_ok=True)
    with open(TAGS_FILE + ".tmp", "wb") as file:
        file.write(data)
    os.replace(TAGS_FILE + ".tmp", TAGS_FILE)


@PromptServer.instance.routes.get("/moobox-tags")
async def get_tags(request: web.Request) -> web.Response:
    if not os.path.isfile(TAGS_FILE):
        raise web.HTTPNotFound()
    return web.FileResponse(TAGS_FILE, headers={"Cache-Control": "no-cache"})


@PromptServer.instance.routes.put("/moobox-tags")
async def put_tags(request: web.Request) -> web.Response:
    if (request.content_length or 0) > MAX_TAGS_BYTES:
        raise web.HTTPRequestEntityTooLarge(MAX_TAGS_BYTES, request.content_length)
    data = await request.read()
    if len(data) > MAX_TAGS_BYTES:
        raise web.HTTPRequestEntityTooLarge(MAX_TAGS_BYTES, len(data))
    await asyncio.to_thread(save_tags, data)
    return web.json_response({"bytes": len(data)})


def ordered_tags(body: dict) -> str:
    unknown_early = body.get("unknown_tags") == "after series"
    if body["node"] == "MooBoxAnimaPrompt":
        return order_anima(body["tags"], tag_categories(), unknown_early)
    return order_illustrious(body["tags"], tag_categories(), body.get("quality_tags") != "end", unknown_early, body.get("artist_tags") == "after general")


# The Sort button of Illustrious Tags and Anima Prompt: the field in the order the node would send it.
@PromptServer.instance.routes.post("/moobox-tags/order")
async def order_tags(request: web.Request) -> web.Response:
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("tags"), str) or body.get("node") not in ("MooBoxIllustriousTags", "MooBoxAnimaPrompt"):
        return web.json_response({"error": "Send node and tags."}, status=400)
    return web.json_response({"tags": await asyncio.to_thread(ordered_tags, body)})


@PromptServer.instance.routes.post("/moobox-encode/free-encoders")
async def free_encoders(request: web.Request) -> web.Response:
    blocked = guard_write(request)
    if blocked is not None:
        return blocked
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        return web.json_response({"error": "Send enabled."}, status=400)
    set_free_encoders(body["enabled"])
    return web.json_response({"enabled": body["enabled"]})


class PublicResolver(aiohttp.ThreadedResolver):
    """Connects only to public addresses: every host name, also after a redirect, is checked when aiohttp resolves it."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        hosts = await super().resolve(host, port, family)
        check_addresses([entry["host"] for entry in hosts])
        return hosts


def check_tags_url(url: str) -> None:
    if not url.startswith(("http://", "https://")):
        raise web.HTTPBadRequest(text="URL must start with http:// or https://")
    # aiohttp connects to an address literal without asking the resolver.
    host = urlsplit(url).hostname or ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return
    check_addresses([host])


@PromptServer.instance.routes.post("/moobox-tags/download")
async def download_tags(request: web.Request) -> web.Response:
    blocked = guard_write(request)
    if blocked is not None:
        return blocked
    url = (await request.json()).get("url", "")
    try:
        connector = aiohttp.TCPConnector(resolver=PublicResolver())
        async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=120)) as session:
            for _ in range(MAX_REDIRECTS + 1):
                check_tags_url(url)
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("Location", ""))
                        continue
                    response.raise_for_status()
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(1 << 20):
                        data += chunk
                        if len(data) > MAX_TAGS_BYTES:
                            raise web.HTTPRequestEntityTooLarge(MAX_TAGS_BYTES, len(data))
                    break
            else:
                raise web.HTTPBadGateway(text="Too many redirects")
    except DetailError as error:
        raise web.HTTPBadRequest(text=str(error)) from error
    except aiohttp.ClientError as error:
        raise web.HTTPBadGateway(text=str(error)) from error
    await asyncio.to_thread(save_tags, data)
    return web.json_response({"bytes": len(data)})
