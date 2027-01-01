"""Downloads from other model sources through the queue: the request that adds a row and waits for it, and the worker's path for such a row.

A mixin of DownloadService: it uses the service's transfer, destination folders, sidecar lock and history. No aiohttp or ComfyUI imports.
"""
from __future__ import annotations

import asyncio
import json
import os
import re

from . import merge, sources, templates
from .fileops import FileOps
from .library import GGUF, MODEL_EXTENSIONS, enabled_libraries, normalise_path, path_key
from .sidecar import DetailError, atomic_write, dumps, mirror_of, prepare, sidecar_path

ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
STATUS_OF = {"source_not_found": 404, "source_unauthorized": 401, "rate_limited": 429, "source_unavailable": 503, "source_error": 502, "hash_mismatch": 502, "no_file": 404, "unsupported_file": 400,
             "no_root": 400, "disk_full": 507, "name_conflict": 409, "permission_denied": 500, "storage_error": 500, "interrupted": 500}
POLL = 0.02


class SourceDownloads:
    # ------------------------------------------------------------------ the request

    async def add_source(self, body) -> dict:
        from .download import row_error
        if not isinstance(body, dict):
            raise row_error("The request body must be a JSON object.")
        download_id = body.get("download_id")
        if not isinstance(download_id, str) or not ID_PATTERN.match(download_id):
            raise row_error("download_id must be 1 to 64 letters, digits, dots, underscores or hyphens.")
        platform, repo = body.get("platform"), body.get("repo")
        site, repo, revision = sources.check(platform, repo, body.get("revision") or None)
        filename = sources.valid_filename(body.get("filename"))
        settings = await self.settings()
        root, folder, default = body.get("model_root"), body.get("relative_path"), body.get("use_default_paths", False)
        if not isinstance(root, str) or not root.strip():
            raise row_error("model_root is required.")
        if not isinstance(default, bool) or (folder is not None and not isinstance(folder, str)):
            raise row_error("use_default_paths must be true or false and relative_path text.")
        destination = self.parse_destination({"model_root": root, "relative_path": folder or "", "use_default_paths": "true" if default else "false"}, settings)
        library = self.library_of_root(settings, json.loads(destination)["model_root"])
        extension = os.path.splitext(os.path.basename(filename))[1].lower()
        group = next(item for item in self.library.roots(settings)[library] if path_key(item.path) == path_key(json.loads(destination)["model_root"]))
        if extension not in MODEL_EXTENSIONS and not (extension == GGUF and group.gguf):
            raise row_error(f"{os.path.basename(filename)} is not a model file MooBox LM can store here.", "unsupported_file")
        params = json.dumps({"platform": platform, "repo": repo, "revision": revision, "filename": filename})
        new = {"download_id": download_id, "model_id": None, "version_id": None, "model_name": repo, "version_name": revision, "thumbnail_url": "", "source": platform, "file_params": None,
               "destination": destination, "status": "queued", "priority": 0, "added_at": self.now(), "source_params": params}
        async with self.lock:
            queue = await asyncio.to_thread(self.store.queue)
            if any(item["source_params"] == params for item in queue):
                raise row_error("This file is already in the download queue.", "already_queued", 409)
            if any(item["download_id"] == download_id for item in queue) or await asyncio.to_thread(self.store.history_ids, download_id):
                raise row_error("download_id is already in use.")
            await asyncio.to_thread(self.store.insert, new)
        self.ensure_loop()
        self.poke()
        return await self.wait_for_row(download_id)

    def library_of_root(self, settings: dict, root: str) -> str:
        for name, group in self.library.roots(settings).items():
            if any(path_key(item.path) == path_key(root) for item in group):
                return name
        raise DetailError("unknown_root", "model_root is not a configured model root.", 400)

    async def wait_for_row(self, download_id: str) -> dict:
        """Answer when the row has ended; a client that disconnects does not stop the row."""
        while True:
            if await asyncio.to_thread(self.store.get, download_id) is None:
                row = await asyncio.to_thread(self.store.history_get, download_id, None)
                if row is None:
                    raise DetailError("canceled", "The download was cancelled.", 409)
                break
            await asyncio.sleep(POLL)
        if row["status"] == "completed":
            name = os.path.basename(row["file_path"] or "")
            existing = bool(row["is_already_exists"])
            return {"success": True, "message": f"Already in the library: {name}" if existing else f"Downloaded {name}", "path": row["file_path"], "download_id": download_id, "already_exists": existing}
        if row["status"] == "canceled":
            raise DetailError("canceled", "The download was cancelled.", 409)
        code = row["error_code"] or "source_error"
        error = DetailError(code, row["error"] or "The download failed.", STATUS_OF.get(code, 502))
        error.extra = {"download_id": download_id}
        raise error

    # ------------------------------------------------------------------ the worker

    def source_status(self, row: dict, status: int, headers: dict, from_api: bool) -> None:
        """The response table for a source host."""
        from .download import Ending
        if (status in (401, 403) and from_api) or (status == 200 and from_api and not row.get("_plain") and headers.get("content-type", "").lower().startswith("text/html")):
            raise Ending("failed", "source_unauthorized", row["_denied"])
        if status in (404, 410) and from_api:
            raise Ending("failed", "source_not_found", f"Not found on {row['_label']}: removed, private or a wrong name.")

    async def execute_source(self, row: dict, live) -> None:
        from .download import Ending
        settings = await self.settings()
        self.sources_live.add(row["download_id"])
        params = json.loads(row["source_params"])
        platform, repo, revision, filename = params["platform"], params["repo"], params["revision"], params["filename"]
        live.stage = "resolving"
        try:
            target = await self.sync.providers.target(platform, repo, revision, filename)
        except DetailError as problem:
            raise Ending("failed", problem.code, str(problem)) from None
        site = target["site"]
        token = (settings.get("huggingface_api_key") or "") if platform == "huggingface" else ""
        row.update(_url=target["url"], _label=site["label"], _source_host=target["host"], _auth_host=target["auth_host"] or "-", _denied=self.denied_text(platform, site, token))
        destination = json.loads(row["destination"])
        library, root, directory, final, stem, plain = self.source_destination(settings, platform, repo, filename, destination, row)
        sha = target["sha256"]
        existing = await self.existing_model(settings, sha, None, plain) if sha else None
        if existing:
            raise Ending("completed", None, None, existing=True, file_path=existing["file_path"], bytes_downloaded=0, total_bytes=existing["size"])
        part = f"{final}.part"
        await self.prepare_folder(directory)
        self.check_space(directory, row["total_bytes"] or target["size"], part)
        await self.save(row, file_path=final, part_path=part)
        resumed = await self.transfer(row, live, {}, {}, part, token, sha, settings)
        live.stage = "metadata"
        await self.finish_source(row, live, platform, repo, revision, filename, target, library, root, directory, final, part, stem, resumed, settings)

    @staticmethod
    def denied_text(platform: str, site: dict, token: str) -> str:
        if platform == "huggingface":
            return "The Hugging Face access token has no access to this repository; accept its terms on the repository page." if token else \
                "This Hugging Face repository is gated or private; set a Hugging Face access token in Settings."
        if platform.startswith("modelscope"):
            return "This ModelScope repository is private or gated; MooBox LM cannot sign in to ModelScope."
        return f"{site['label']} refused the download."

    def source_destination(self, settings: dict, platform: str, repo: str, filename: str, destination: dict, row: dict):
        """Root and folder from the row: the site layout for use_default_paths, else the chosen folder; no template is filled."""
        roots = self.library.roots(settings)
        chosen, library = None, None
        for name, group in roots.items():
            for item in group:
                if path_key(item.path) == path_key(destination["model_root"]):
                    chosen, library = item, name
        from .download import Ending, stem_of
        if chosen is None:
            raise Ending("failed", "no_root", "No library folder is configured for the chosen folder.")
        name = os.path.basename(filename)
        extension = os.path.splitext(name)[1].lower()
        if extension == GGUF and not chosen.gguf:
            raise Ending("failed", "unsupported_file", f"{name} is not a model file MooBox LM can store here.")
        if destination["use_default_paths"]:
            parts = ["openmodeldb"] if platform == "openmodeldb" else [platform, *repo.split("/")]
            relative = "/".join(templates.clean(part) for part in parts)
        else:
            relative = destination["relative_path"]
        directory = f"{chosen.path}/{relative}" if relative else chosen.path
        stem = stem_of(os.path.splitext(name)[0])
        if row["part_path"] and row["file_path"] and os.path.exists(row["part_path"]):
            return library, chosen, directory, row["file_path"], os.path.splitext(os.path.basename(row["file_path"]))[0], f"{stem}{extension}"
        from . import fsops
        names = fsops.listing(directory)
        taken = {entry.casefold() for entry in names}

        mirror = mirror_of(directory, self.library.layout(settings))
        mirror_names = fsops.listing(mirror) if mirror else []

        def busy(candidate: str) -> bool:
            wanted = {f"{candidate}{ext}.part".casefold() for ext in (*MODEL_EXTENSIONS, GGUF)}
            return FileOps.stem_taken(directory, candidate, names, set()) or bool(wanted & taken) or FileOps.stem_taken(mirror, candidate, mirror_names, set())
        number, candidate = 1, stem
        while busy(candidate):
            number += 1
            if number > 99:
                raise Ending("failed", "name_conflict", f"No free file name for {stem} in {directory}.")
            candidate = f"{stem}_{number}"
        return library, chosen, directory, f"{directory}/{candidate}{extension}", candidate, f"{stem}{extension}"

    async def finish_source(self, row, live, platform, repo, revision, filename, target, library, root, directory, final, part, stem, resumed, settings) -> None:
        """Step 7: rename into place, write the sidecar, make the model listed; no downloaded-versions record."""
        from .download import Ending
        digest = row.pop("digest")
        warning = None
        while True:
            try:
                async with self.fileops.lane(library):
                    final, stem = await asyncio.to_thread(self.rename_part, part, final, stem)
                    stat = await asyncio.to_thread(os.stat, final)
                    await asyncio.to_thread(self.detail._remember, final, stat, digest)
                    break
            except DetailError as error:
                if error.code != "busy":
                    raise Ending("failed", "storage_error", f"The downloaded file could not be stored: {error}") from None
                await self.sleep(1)
            except OSError as error:
                raise Ending("failed", "storage_error", f"The downloaded file could not be stored: {error}") from None
        relative = directory[len(root.path) + 1:] if len(directory) > len(root.path) else ""
        try:
            record = await self.sync.providers.openmodeldb_record(repo) if platform == "openmodeldb" else None
            data = sources.source_sidecar(platform, repo, revision, filename, target.get("listed_url") or target["url"], digest, self.now(), record)
            data["civitai"]["files"][0]["sizeKB"] = stat.st_size / 1024
            preview = None
            if data["civitai"]["images"] and data["civitai"]["images"][0]["url"].startswith("https://openmodeldb.info/"):
                preview = await self.sync.fetch_preview({"preview_path": "", "file_path": final, "stem": stem}, {"images": data["civitai"]["images"]}, 1)
            defaults = merge.new_sidecar_defaults(final, stat.st_size, stat.st_mtime, None if library == "loras" else root.sub_type, preview[0] if preview else "")
            data = {**defaults, **data}
            if preview:
                data["preview_url"], data["preview_nsfw_level"] = os.path.basename(preview[0]), preview[1]
            layout = self.library.layout(settings)
            await asyncio.to_thread(prepare, final, layout)
            await asyncio.to_thread(atomic_write, sidecar_path(final, layout), dumps(data))
            like = {"file_path": final, "root": root.path, "folder": relative, "library": library, "sub_type": root.sub_type}
            await asyncio.to_thread(self.detail._refresh, like, layout)
        except Exception as error:
            warning = f"Downloaded, but the metadata could not be saved: {error}"
        final, warning = await self.sort_by_kind(library, root, final, settings, warning, {}, digest)
        raise Ending("completed", None, warning, file_path=final, bytes_downloaded=stat.st_size, total_bytes=stat.st_size, sha256=digest)
