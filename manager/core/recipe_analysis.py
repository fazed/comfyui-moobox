"""Image analysis and save of recipes. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import os
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

from PIL import Image, ImageOps

from . import genmeta, netfetch
from .detail import DetailService
from .library import normalise_path, path_key
from .previews import PREVIEW_WIDTH, WEBP_QUALITY, sniff
from .provider import INTERACTIVE, ProviderError
from .recipes import ID, LEVELS, SUFFIX, RecipeService, entry_fingerprint, fingerprint, invalid, preview_link, strength_of
from .sidecar import DetailError, atomic_write, dumps
from .sync import SyncService

MAX_BYTES = 20_000_000
MAX_PIXELS = 50_000_000
MAX_LOOKUPS = 20
SLOTS = 4
NO_METADATA = "No metadata found in this image"
UNSUPPORTED = "Use a JPEG, PNG or WebP image."
SOURCE_ORDER = ("recipe", "a1111", "civitai", "comfyui")
DIAGNOSTIC_NAMES = {"a1111": "parameters", "comfyui": "prompt"}
BASE64_LIMIT = 28_000_000
CIVITAI_PAGE = re.compile(r"^/images/(\d+)(?:[/?#].*)?$")


def alnum(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


class Models:
    """The cached models of one library in memory, for the matching of one analysis."""

    def __init__(self, rows: list):
        self.rows = rows

    def hash(self, sha: str):
        sha = (sha or "").lower()
        if re.fullmatch(r"[0-9a-f]{64}", sha):
            return next((row for row in self.rows if row["sha256"] == sha), None)
        if re.fullmatch(r"[0-9a-f]{10}", sha):
            found = [row for row in self.rows if row["sha256"].startswith(sha)]
        elif re.fullmatch(r"[0-9a-f]{12}", sha):
            found = [row for row in self.rows if row["autov3"] == sha]
        else:
            return None
        return found[0] if len(found) == 1 else None

    def resolve(self, ref: dict):
        found = self.hash(ref["hash"])
        if found:
            return found
        if ref["version_id"]:
            found = [row for row in self.rows if row["civ_id"] == ref["version_id"]]
            if len(found) == 1:
                return found[0]
        name = ref["name"].replace("\\", "/").strip()
        if not name:
            return None
        if "/" in name:
            wanted = os.path.splitext(name)[0].casefold()
            exact = [row for row in self.rows if (f"{row['folder']}/{row['stem']}" if row["folder"] else row["stem"]).casefold() == wanted]
            if len(exact) == 1:
                return exact[0]
        stem = genmeta.stem(name).casefold()
        exact = [row for row in self.rows if row["stem"].casefold() == stem]
        if len(exact) == 1:
            return exact[0]
        fuzzy = [row for row in self.rows if alnum(row["stem"]) == alnum(genmeta.stem(name)) and alnum(genmeta.stem(name))]
        return fuzzy[0] if len(fuzzy) == 1 and not exact else None


class RecipeAnalysis:
    def __init__(self, recipes: RecipeService, detail: DetailService, sync: SyncService):
        self.recipes, self.detail, self.sync = recipes, detail, sync
        self.slots = asyncio.Semaphore(SLOTS)

    # ------------------------------------------------------------------ input

    async def temp_from_upload(self, part) -> str:
        """Stream a multipart part into the manager's temp folder; 413 above the limit."""
        temp = self.detail.temp_path("recipe")
        total = 0
        try:
            with open(temp, "wb") as file:
                while block := await part.read_chunk(1 << 16):
                    total += len(block)
                    if total > MAX_BYTES:
                        raise DetailError("too_large", "The image is larger than 20 MB.", 413)
                    await asyncio.to_thread(file.write, block)
        except BaseException:
            self.remove(temp)
            raise
        return temp

    @staticmethod
    def remove(path: str | None) -> None:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass

    @staticmethod
    def check_image(path: str) -> None:
        with open(path, "rb") as file:
            kind = sniff(file.read(16))
        if kind not in ("jpeg", "png", "webp"):
            raise invalid(UNSUPPORTED, "unsupported_media")
        try:
            with Image.open(path) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise invalid(UNSUPPORTED, "unsupported_media")
                image.load()
        except DetailError:
            raise
        except Exception:
            raise invalid(UNSUPPORTED, "unsupported_media") from None

    async def local_path(self, value) -> str:
        if not isinstance(value, str) or not value.strip():
            raise invalid("path is required.")
        settings = await self.recipes.library.settings.get()
        roots = [root.path for group in self.recipes.library.roots(settings).values() for root in group] + ([self.recipes.root_of(settings)] if self.recipes.root_of(settings) else [])
        text = value.strip().replace("\\", "/")
        if text.startswith("//") and not text.startswith("//?/"):
            if not any(path_key(text).startswith(path_key(root).rstrip("/") + "/") for root in roots):
                raise invalid("A network path is accepted only below a library folder.", "invalid_path")
        path = self.plain_path(text)
        if os.path.splitext(path)[1].lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise invalid(UNSUPPORTED, "unsupported_media")
        if not await asyncio.to_thread(os.path.isfile, path):
            if await asyncio.to_thread(os.path.isdir, path):
                raise invalid(UNSUPPORTED, "unsupported_media")
            raise DetailError("not_found", "The file was not found.", 404)
        if await asyncio.to_thread(os.path.getsize, path) > MAX_BYTES:
            raise DetailError("too_large", "The image is larger than 20 MB.", 413)
        return path

    @staticmethod
    def plain_path(text: str) -> str:
        """Steps 1 to 3 for a server path: absolute, no device path, no dot segments."""
        from .fsops import CONTROL
        if CONTROL.search(text) or text.startswith(("//?/", "//./")):
            raise invalid("The path is not valid.", "invalid_path")
        drive = re.match(r"^[A-Za-z]:(?=/)", text)
        unc = text.startswith("//")
        if ":" in (text.replace(drive.group(0), "", 1) if drive else text):
            raise invalid("The path is not valid.", "invalid_path")
        if not (drive or unc or text.startswith("/")):
            raise invalid("The path must be absolute.", "invalid_path")
        if any(part in (".", "..") for part in text.split("/")):
            raise invalid("Dot segments are not accepted.", "invalid_path")
        return text

    async def fetch_url(self, url) -> tuple[str, dict | None, int | None]:
        """(temp file, Civitai meta or None, preview level or None) of a typed image URL."""
        if not isinstance(url, str):
            raise invalid("url must be text.")
        scheme, host, path = await asyncio.to_thread(netfetch.check_url, url)
        temp = self.detail.temp_path("recipe-url")
        meta = level = None
        try:
            page = CIVITAI_PAGE.match(path.split("?")[0].split("#")[0]) if host in ("civitai.com", "www.civitai.com", "civitai.red", "www.civitai.red") and scheme == "https" else None
            target = url
            if page:
                item = await self.civitai_image(int(page.group(1)))
                target, meta, level = item["url"], item.get("meta") if isinstance(item.get("meta"), dict) else None, self.level_of(item)
            await asyncio.to_thread(netfetch.download, target, temp, self.detail.resolver, self.detail.connector, self.detail.clock)
        except BaseException:
            self.remove(temp)
            raise
        return temp, meta, level

    async def civitai_image(self, image_id: int) -> dict:
        key = (await self.recipes.library.settings.get()).get("civitai_api_key") or ""
        try:
            status, body = await self.sync.requester.send("civitai.com", "GET", f"{self.sync.civitai.base}/images?imageId={image_id}&withMeta=true&nsfw=X", key=key, priority=INTERACTIVE)
        except ProviderError as error:
            raise await self.sync.convert(error) from None
        items = body.get("items") if isinstance(body, dict) else None
        if status == 404 or not isinstance(items, list) or not items or not isinstance(items[0], dict):
            raise DetailError("source_not_found", "Civitai has no image with this id.", 404)
        item = items[0]
        if item.get("type") != "image" or not isinstance(item.get("url"), str):
            raise invalid(UNSUPPORTED, "unsupported_media")
        return item

    @staticmethod
    def level_of(item: dict) -> int:
        browsing = item.get("browsingLevel")
        if isinstance(browsing, int) and not isinstance(browsing, bool):
            bits = [bit for bit in (1, 2, 4, 8, 16, 32) if browsing & bit]
            if bits:
                return max(bits)
        return {"None": 1, "Soft": 2, "Mature": 4, "X": 8}.get(item.get("nsfwLevel"), 0)

    # ------------------------------------------------------------------ analysis

    async def analyze(self, path: str, channel: str, civitai: dict | None = None, level: int | None = None) -> dict:
        async with self.slots:
            await self.recipes.library.ensure()
            await self.recipes.ensure_scanned()
            await asyncio.to_thread(self.check_image, path)
            found = await asyncio.to_thread(genmeta.read_image, path)
            collected = genmeta.collect(found, civitai)
            sources = {name: collected["sources"][name] for name in SOURCE_ORDER if name in collected["sources"]}
            usable = [name for name, source in sources.items() if source["loras"] or source["checkpoint"] or source["gen"]]
            if not usable:
                return {"error": NO_METADATA, "loras": []}
            async def models(library: str) -> Models:
                return Models(await self.recipes.library.read(lambda c: c.execute(
                    "SELECT file_path, stem, folder, sha256, autov3, civ_id, civ_model_id, model_name, base_model, preview_path, preview_mtime_ns, json_extract(item, '$.civitai.name') AS version_name FROM models WHERE library = ?", (library,)).fetchall()))
            loras_index, checkpoints_index = await models("loras"), await models("checkpoints")
            lora_source = next((name for name in SOURCE_ORDER if name in sources and sources[name]["loras"]), None)
            checkpoint_source = next((name for name in SOURCE_ORDER if name in sources and sources[name]["checkpoint"]), None)
            references = sources[lora_source]["loras"] if lora_source else []
            gen = {}
            for name in SOURCE_ORDER:
                for key, value in (sources.get(name) or {"gen": {}})["gen"].items():
                    gen.setdefault(key, value)
            if "size" not in gen:
                gen["size"] = f"{found['width']}x{found['height']}"
            parser = lora_source or checkpoint_source or next((name for name in SOURCE_ORDER if name in sources and sources[name]["gen"]), None)
            counters = {"lookups": 0, "failed": False}
            entries = await self.entries(references, loras_index, counters)
            checkpoint = await self.checkpoint(sources[checkpoint_source]["checkpoint"] if checkpoint_source else None, checkpoints_index, counters)
            recipe_base = (sources.get("recipe") or {}).get("base_model") or ""
            base = recipe_base or self.base_of(entries) or (checkpoint["baseModel"] if checkpoint else "") or ""
            raw = {key: value for key, value in collected["raw"].items()}
            answer = {"loras": entries, "checkpoint": checkpoint, "base_model": base, "gen_params": gen, "raw_metadata": raw,
                      "fingerprint": fingerprint([(self.key_of(entry), float(entry["weight"])) for entry in entries]), "parser": parser,
                      "is_video": False, "diagnostics": {"channel": channel, "sources": [DIAGNOSTIC_NAMES.get(name, name) for name in sources] + (["workflow"] if collected["workflow"] else []),
                                                         "lookups": counters["lookups"], "lookup_failed": counters["failed"]}}
            if collected["workflow"]:
                answer["workflow"] = collected["workflow"]
            if level is not None:
                answer["preview_nsfw_level"] = level
            answer["matching_recipes"] = await self.matching(answer["fingerprint"])
            if channel != "upload":
                answer.update(await asyncio.to_thread(self.preview_answer, path, found))
            return answer

    @staticmethod
    def key_of(entry: dict) -> str:
        if entry["hash"]:
            return entry["hash"]
        return f"v{entry['id']}" if entry.get("id") else "n:" + entry["file_name"].casefold()

    @staticmethod
    def base_of(entries: list[dict]) -> str:
        counts = Counter(entry["baseModel"] for entry in entries if entry["baseModel"])
        if not counts:
            return ""
        top = max(counts.values())
        return next(entry["baseModel"] for entry in entries if counts.get(entry["baseModel"]) == top)

    async def matching(self, print_: str, exclude: str | None = None) -> list[dict]:
        if not print_:
            return []
        rows = await self.recipes.library.read(lambda c: c.execute("SELECT id, title, media_path, media_mtime_ns, modified, created, lora_count FROM recipes WHERE fingerprint = ? AND id != ? ORDER BY created DESC, id ASC",
                                                                    (print_, exclude or "")).fetchall())
        return [{"id": row["id"], "title": row["title"], "file_url": preview_link(row["media_path"], row["media_mtime_ns"]), "modified": row["modified"], "created_date": row["created"], "lora_count": row["lora_count"]} for row in rows]

    # ------------------------------------------------------------------ references to entries

    async def civitai_answer(self, ref: dict, counters: dict):
        """The Civitai version record of an unresolved reference, "missing" for a 404, None for no answer or a failure."""
        if counters["lookups"] >= MAX_LOOKUPS or not (ref["hash"] or ref["version_id"]):
            return None
        counters["lookups"] += 1
        try:
            if ref["hash"]:
                found = await self.sync.civitai.by_hash(ref["hash"], INTERACTIVE)
            else:
                found = await self.sync.civitai.version(ref["version_id"], INTERACTIVE)
        except ProviderError:
            counters["failed"] = True
            return None
        return found if found is not None else "missing"

    @staticmethod
    def preview_of(row) -> str:
        return preview_link(row["preview_path"], row["preview_mtime_ns"])

    def entry_for(self, ref: dict, row, version) -> dict:
        civ = version if isinstance(version, dict) else {}
        model = civ.get("model") if isinstance(civ.get("model"), dict) else {}
        files = [file for file in civ.get("files") or [] if isinstance(file, dict)]
        primary = next((file for file in files if file.get("primary")), files[0] if files else None)
        wanted = ref["hash"]
        by_hash = next((file for file in files if wanted and wanted in [str(value).lower() for value in (file.get("hashes") or {}).values()]), primary)
        civ_sha = str((by_hash or {}).get("hashes", {}).get("SHA256") or "").lower() if by_hash else ""
        image = next((item.get("url") for item in civ.get("images") or [] if isinstance(item, dict) and item.get("type") == "image" and isinstance(item.get("url"), str)), "")
        early = False
        ends = civ.get("earlyAccessEndsAt")
        if isinstance(ends, str):
            try:
                early = datetime.fromisoformat(ends.replace("Z", "+00:00")) > datetime.now(timezone.utc)
            except ValueError:
                early = False
        name = ref["name"]
        entry = {"name": (row["model_name"] if row else None) or model.get("name") or genmeta.stem(name) if (row or model or name) else "", "version": (row["version_name"] if row and row["version_name"] else None) or civ.get("name") or ref["version_name"] or "",
                 "file_name": row["stem"] if row else genmeta.stem(name) if name else (genmeta.stem((files[0].get("name") or "")) if files else ""),
                 "hash": (row["sha256"] if row else civ_sha or ref["hash"]) or "", "weight": ref["strength"] if ref["strength"] is not None else 1.0,
                 "id": (row["civ_id"] if row and row["civ_id"] else None) or civ.get("id") or ref["version_id"] or None, "modelId": (row["civ_model_id"] if row and row["civ_model_id"] else None) or civ.get("modelId"),
                 "existsLocally": row is not None, "inLibrary": row is not None, "localPath": row["file_path"] if row else None,
                 "thumbnailUrl": self.preview_of(row) if row else image, "baseModel": (row["base_model"] if row and row["base_model"] else civ.get("baseModel")) or "",
                 "isDeleted": version == "missing", "hashInvalid": False, "isEarlyAccess": early, "type": "lora"}
        if civ and not row and primary and isinstance(primary.get("sizeKB"), (int, float)):
            entry["size"] = int(primary["sizeKB"] * 1024)
        if not entry["name"]:
            entry["name"] = entry["file_name"]
        return entry

    async def entries(self, references: list[dict], index: Models, counters: dict) -> list[dict]:
        resolved = [(ref, index.resolve(ref)) for ref in references]
        merged: list[tuple[dict, object]] = []
        for ref, row in resolved:
            same = next((item for item in merged if (row is not None and item[1] is not None and item[1]["file_path"] == row["file_path"]) or (ref["version_id"] and item[0]["version_id"] == ref["version_id"])), None)
            if same is None:
                merged.append((dict(ref), row))
            else:
                for key, value in ref.items():
                    if value not in (None, "", 0) and same[0].get(key) in (None, "", 0):
                        same[0][key] = value
        result = []
        for ref, row in merged:
            version = None if row else await self.civitai_answer(ref, counters)
            entry = self.entry_for(ref, row, version)
            if not row and not entry["name"].strip():
                continue
            result.append(entry)
        return result

    async def checkpoint(self, ref: dict | None, index: Models, counters: dict) -> dict | None:
        if ref is None:
            return None
        row = index.resolve(ref)
        version = None if row else await self.civitai_answer(ref, counters)
        entry = self.entry_for(ref, row, version)
        entry = {"type": "checkpoint", "name": entry["name"], "modelName": entry["name"], "version": entry["version"], "modelVersionName": entry["version"], "file_name": entry["file_name"],
                 "hash": entry["hash"], "id": entry["id"], "modelVersionId": entry["id"], "modelId": entry["modelId"], "baseModel": entry["baseModel"], "existsLocally": entry["existsLocally"],
                 "inLibrary": entry["inLibrary"], "localPath": entry["localPath"], "thumbnailUrl": entry["thumbnailUrl"], "isDeleted": entry["isDeleted"]}
        return entry

    # ------------------------------------------------------------------ the recipe preview and save

    @staticmethod
    def encode_preview(path: str, parameters: str | None, graph, workflow) -> tuple[bytes, int, int]:
        with Image.open(path) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.mode or image.info.get("transparency") is not None else "RGB")
            if image.width > PREVIEW_WIDTH:
                image = image.resize((PREVIEW_WIDTH, max(1, round(image.height * PREVIEW_WIDTH / image.width))), Image.LANCZOS)
            exif = Image.Exif()
            if isinstance(graph, dict):
                exif[0x0110] = "prompt:" + json.dumps(graph, ensure_ascii=False)
            if isinstance(workflow, dict):
                exif[0x010F] = "workflow:" + json.dumps(workflow, ensure_ascii=False)
            if parameters:
                exif.get_ifd(0x8769)[0x9286] = b"UNICODE\x00" + parameters.encode("utf-16-be")
            buffer = io.BytesIO()
            image.save(buffer, "WEBP", quality=WEBP_QUALITY, exif=exif)
            return buffer.getvalue(), image.width, image.height

    def preview_answer(self, path: str, found: dict) -> dict:
        data, _, _ = self.encode_preview(path, found.get("parameters"), found.get("prompt"), found.get("workflow"))
        return {"image_base64": base64.b64encode(data).decode("ascii"), "extension": ".webp"}

    @staticmethod
    def reduce_lora(entry: dict) -> dict:
        version = entry.get("modelVersionId", entry.get("id"))
        version = version if isinstance(version, int) and not isinstance(version, bool) and version > 0 else 0
        weight = entry["weight"] if "weight" in entry else entry.get("strength")
        return {"file_name": entry["file_name"] if isinstance(entry.get("file_name"), str) else "", "hash": entry["hash"].lower() if isinstance(entry.get("hash"), str) else "",
                "strength": strength_of(weight), "modelVersionId": version, "modelName": entry.get("modelName", entry.get("name")) if isinstance(entry.get("modelName", entry.get("name")), str) else "",
                "modelVersionName": entry.get("modelVersionName", entry.get("version")) if isinstance(entry.get("modelVersionName", entry.get("version")), str) else "",
                "isDeleted": entry.get("isDeleted") is True, "hashInvalid": entry.get("hashInvalid") is True, "exclude": entry.get("exclude") is True}

    @staticmethod
    def reduce_checkpoint(entry) -> dict | None:
        if not isinstance(entry, dict):
            return None
        return {key: entry[key] for key in ("type", "name", "version", "modelName", "modelVersionName", "hash", "file_name", "modelId", "modelVersionId", "baseModel") if key in entry}

    async def save(self, fields: dict, temp: str, from_base64: bool) -> dict:
        """`fields`: name, tags, metadata (checked); `temp`: the image. Nothing is written before the checks passed."""
        recipes = self.recipes
        root = await recipes.need_root()
        meta = fields["metadata"]
        await asyncio.to_thread(self.check_image, temp)
        if from_base64:
            raw = meta.get("raw_metadata") if isinstance(meta.get("raw_metadata"), dict) else {}
            workflow = meta.get("workflow")
            if isinstance(workflow, str):
                workflow = genmeta.json_object(workflow)
            found = {"parameters": raw.get("parameters") if isinstance(raw.get("parameters"), str) else None, "prompt": raw.get("prompt") if isinstance(raw.get("prompt"), dict) else None,
                     "workflow": workflow if isinstance(workflow, dict) else None}
        else:
            found = await asyncio.to_thread(genmeta.read_image, temp)
        data, _, _ = await asyncio.to_thread(self.encode_preview, temp, found.get("parameters"), found.get("prompt"), found.get("workflow"))
        recipe_id, now = str(uuid.uuid4()), recipes.clock()
        loras = [self.reduce_lora(entry) for entry in meta.get("loras", []) if isinstance(entry, dict)] if isinstance(meta.get("loras"), list) else []
        level = meta.get("preview_nsfw_level")
        media = f"{root}/{recipe_id}.webp"
        source = recipes.source_reference(await recipes.library.settings.get(), meta["source_path"]) if isinstance(meta.get("source_path"), str) else ""
        record = {"id": recipe_id, "file_path": os.path.basename(media), "title": fields["name"], "modified": now, "created_date": now, "base_model": meta["base_model"] if isinstance(meta.get("base_model"), str) else "",
                  "loras": loras, "checkpoint": self.reduce_checkpoint(meta.get("checkpoint")), "gen_params": meta["gen_params"] if isinstance(meta.get("gen_params"), dict) else {}, "tags": fields["tags"],
                  "favorite": False, "fingerprint": entry_fingerprint(loras), "source_path": source,
                  "preview_nsfw_level": level if isinstance(level, int) and not isinstance(level, bool) and level in LEVELS else 0, "has_workflow": found.get("workflow") is not None}
        await recipes.acquire()
        try:
            def write():
                os.makedirs(root, exist_ok=True)
                try:
                    atomic_write(media, data)
                    atomic_write(f"{root}/{recipe_id}{SUFFIX}", dumps(record))
                except OSError as error:
                    for path in (media, f"{root}/{recipe_id}{SUFFIX}"):
                        self.remove(path)
                    raise invalid(f"The recipe could not be saved: {error}", "io_error", 500) from None
                recipes.index_paths([f"{root}/{recipe_id}{SUFFIX}"], root)
            await asyncio.to_thread(write)
        finally:
            recipes.lane.release()
        return {"recipe_id": recipe_id, "image_path": media, "json_path": f"{root}/{recipe_id}{SUFFIX}", "matching_recipes": await self.matching(record["fingerprint"], recipe_id)}


def decode_base64(text: str) -> bytes:
    if len(text) > BASE64_LIMIT:
        raise DetailError("too_large", "The image is too large.", 413)
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise invalid("image_base64 is not valid base64.") from None
