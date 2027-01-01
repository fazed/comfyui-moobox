"""Recipes: the recipes root, the scan, the cache, reading, editing, delete and move. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import PureWindowsPath
from urllib.parse import quote

from PIL import Image

from . import fsops, genmeta
from .library import enabled_libraries, normalise_path, path_key
from .listing import MAX_PAGE_SIZE, ParamError, Query, SFW_LIMIT, folder_tree, valid_folder
from .natural import natural_key
from .service import LibraryError, LibraryService
from .sidecar import DetailError, atomic_write, dumps

log = logging.getLogger(__name__)

ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SUFFIX = ".recipe.json"
MEDIA = (".webp", ".png", ".jpg", ".jpeg", ".gif", ".mp4", ".webm")
LEVELS = (0, 1, 2, 4, 8, 16, 32)
LANE_SECONDS = 15
SORTS = {"date": "desc", "name": "asc", "loras_count": "desc", "opened": "desc"}
CLASSES = ("ready", "missing", "deleted")
EDITABLE = ("title", "tags", "favorite", "source_path", "preview_nsfw_level", "gen_params", "base_model")
UNREADABLE = "This recipe file is not valid JSON; fix or delete it first."


def invalid(message: str, code: str = "invalid_parameter", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


def not_found() -> DetailError:
    return DetailError("not_found", "Recipe not found", 404)


def is_absolute(path: str) -> bool:
    return os.path.isabs(path) or PureWindowsPath(path).is_absolute()


def number(value, default):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def strength_of(value) -> float:
    if isinstance(value, bool):
        return 1.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return 1.0
    return 1.0


def tags_of(value) -> list[str]:
    return [tag.strip() for tag in value if isinstance(tag, str) and tag.strip()] if isinstance(value, list) else []


def clean_tags(value) -> list[str]:
    seen, result = set(), []
    for tag in tags_of(value):
        if tag.casefold() not in seen:
            seen.add(tag.casefold())
            result.append(tag)
    return result


def lora_key(entry: dict) -> str:
    sha = entry.get("hash") if isinstance(entry.get("hash"), str) else ""
    if sha.strip():
        return sha.strip().lower()
    version = entry.get("modelVersionId")
    if isinstance(version, int) and not isinstance(version, bool) and version > 0:
        return f"v{version}"
    return "n:" + str(entry.get("file_name") or "").casefold()


def fingerprint(entries: list[tuple[str, float]]) -> str:
    return "|".join(sorted(f"{key}:{strength:.2f}" for key, strength in entries))


def entry_fingerprint(loras: list[dict]) -> str:
    return fingerprint([(lora_key(entry), strength_of(entry.get("strength"))) for entry in loras if entry.get("exclude") is not True])


def preview_link(path: str, mtime_ns: int) -> str:
    return f"/api/lm/previews?path={quote(path, safe='')}&v={mtime_ns // 1_000_000_000}" if path else ""


def media_size(path: str) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            return image.size
    except Exception:
        return 0, 0


def media_has_workflow(path: str) -> bool:
    from .genmeta import read_image
    try:
        return read_image(path)["workflow"] is not None
    except Exception:
        return False


def read_object(path: str) -> dict | None:
    try:
        with open(path, "rb") as file:
            data = json.loads(file.read().decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def find_media(directory: str, recipe_id: str, names: list[str]) -> str | None:
    lowered = {name.casefold(): name for name in names}
    for extension in MEDIA:
        found = lowered.get(f"{recipe_id}{extension}".casefold())
        if found:
            return f"{directory}/{found}"
    return None


class Matcher:
    """Stored-entry match, against the cached models of one library; answers are remembered for the life of the object."""

    def __init__(self, connection: sqlite3.Connection, library: str):
        self.connection, self.library, self.memo, self.stems = connection, library, {}, None

    def one(self, where: str, args: list):
        rows = self.connection.execute(f"SELECT file_path, stem, folder, preview_path, preview_mtime_ns, sha256, civ_id, model_name, base_model, civ_model_id FROM models WHERE library = ? AND {where} ORDER BY path_lower LIMIT 2",
                                       [self.library, *args]).fetchall()
        return rows

    def find(self, sha: str, version) -> sqlite3.Row | None:
        sha = (sha or "").strip().lower()
        version = version if isinstance(version, int) and not isinstance(version, bool) and version > 0 else 0
        key = (sha, version)
        if key in self.memo:
            return self.memo[key]
        found = None
        if re.fullmatch(r"[0-9a-f]{64}", sha):
            rows = self.one("sha256 = ?", [sha])
            found = rows[0] if rows else None
        elif re.fullmatch(r"[0-9a-f]{10}", sha):
            rows = self.one("sha256 LIKE ?", [sha + "%"])
            found = rows[0] if len(rows) == 1 else None
        elif re.fullmatch(r"[0-9a-f]{12}", sha):
            rows = self.one("autov3 = ?", [sha])
            found = rows[0] if len(rows) == 1 else None
        if found is None and version:
            rows = self.one("civ_id = ?", [version])
            found = rows[0] if len(rows) == 1 else None
        self.memo[key] = found
        return found

    def same_name(self, name, sha: str, version) -> str | None:
        """The path of the one model with the file name of an entry that `find` did not match, unless its hash or version shows it is another file."""
        if self.stems is None:
            self.stems = {}
            for row in self.connection.execute("SELECT s_file, file_path, sha256, autov3, civ_id FROM models WHERE library = ?", (self.library,)):
                self.stems.setdefault(row["s_file"], []).append(row)
        rows = self.stems.get(genmeta.stem(name).casefold(), []) if isinstance(name, str) and name.strip() else []
        if len(rows) != 1:
            return None
        row, sha = rows[0], (sha or "").strip().lower()
        known = row["sha256"] if re.fullmatch(r"[0-9a-f]{64}|[0-9a-f]{10}", sha) else row["autov3"] if re.fullmatch(r"[0-9a-f]{12}", sha) else ""
        if known or (version and row["civ_id"] and row["civ_id"] != version):
            return None
        return row["file_path"]


class RecipeService:
    def __init__(self, library: LibraryService, fileops):
        self.library, self.fileops = library, fileops
        self.clock: Callable[[], float] = lambda: fileops.clock()
        self.lane = asyncio.Lock()
        self.locks: dict[str, asyncio.Lock] = {}
        self.scan_task: asyncio.Task | None = None
        self.scanned = False
        self.scan_count = 0
        self.background: asyncio.Task | None = None
        library.recipes = self
        fileops.recipes = self

    # ------------------------------------------------------------------ root and lanes

    def root_of(self, settings: dict) -> str | None:
        path = (settings.get("recipes_path") or "").strip()
        if path and is_absolute(path):
            return normalise_path(path)
        roots = self.library.roots(settings)["loras"]
        return normalise_path(roots[0].path + "/recipes") if roots else None

    async def root(self) -> str | None:
        return self.root_of(await self.library.settings.get())

    def library_roots(self, settings: dict) -> dict[str, list[str]]:
        return {name: [root.path for root in group] for name, group in self.library.roots(settings).items()}

    def source_reference(self, settings: dict, source: str) -> str:
        """A local source below a library root is stored as `<library>:<relative path>`, the same on every OS that shares the folder."""
        return fsops.reference(self.library_roots(settings), source) or source

    async def need_root(self) -> str:
        root = await self.root()
        if root is None:
            raise invalid("Set a recipes folder in Settings first.", "no_recipes_root", 409)
        return root

    async def acquire(self) -> None:
        try:
            await asyncio.wait_for(self.lane.acquire(), LANE_SECONDS)
        except asyncio.TimeoutError:
            raise invalid("Another operation is running; try again in a moment.", "busy", 409) from None

    def lock(self, recipe_id: str) -> asyncio.Lock:
        return self.locks.setdefault(recipe_id, asyncio.Lock())

    # ------------------------------------------------------------------ scan

    def init_status(self) -> dict:
        running = bool(self.scan_task and not self.scan_task.done())
        return {"status": "initializing" if running else "complete", "details": f"Scanning recipes: {self.scan_count} files" if running else ""}

    async def scan(self) -> dict:
        await self.library.ensure()
        if self.scan_task and not self.scan_task.done():
            return {**await asyncio.shield(self.scan_task), "joined": True}
        self.scan_task = asyncio.create_task(self.run_scan())
        return await asyncio.shield(self.scan_task)

    async def ensure_scanned(self) -> None:
        if not self.scanned:
            await self.scan()

    async def run_scan(self) -> dict:
        await self.acquire()
        try:
            root = await self.root()
            self.scan_count = 0
            try:
                await asyncio.to_thread(self.scan_sync, root)
            except sqlite3.Error as error:
                raise invalid(f"The recipe cache failed: {error}", "storage_error", 500) from None
            self.scanned = True
        finally:
            self.lane.release()
        return {"status": "success", "message": "Recipe scan finished."}

    def walk(self, root: str):
        """(directory, relative folder, names) of every directory below the root, natural order, hidden names and repeated real directories skipped."""
        seen: set[str] = set()
        stack = [(root, "")]
        while stack:
            directory, folder = stack.pop()
            real = os.path.realpath(directory)
            if real in seen:
                continue
            seen.add(real)
            try:
                with os.scandir(directory) as scan:
                    entries = sorted(scan, key=lambda entry: natural_key(entry.name))
            except OSError:
                continue
            names = [entry.name for entry in entries]
            yield directory, folder, names
            children = []
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_dir():
                        children.append((f"{directory}/{entry.name}", f"{folder}/{entry.name}" if folder else entry.name))
                except OSError:
                    continue
            stack.extend(reversed(children))

    def scan_sync(self, root: str | None) -> None:
        connection = self.library.database.connect()
        try:
            cached = {row["id"]: row for row in connection.execute("SELECT * FROM recipes")}
            found: set[str] = set()
            if root and os.path.isdir(root):
                for directory, folder, names in self.walk(root):
                    for name in names:
                        if not name.endswith(SUFFIX) or name.startswith("."):
                            continue
                        recipe_id = name[: -len(SUFFIX)]
                        path = f"{directory}/{name}"
                        if not ID.match(recipe_id) or recipe_id in found or not os.path.isfile(path):
                            continue
                        found.add(recipe_id)
                        self.scan_count += 1
                        self.index_file(connection, recipe_id, path, folder, names, cached.get(recipe_id))
            for recipe_id in cached.keys() - found:
                connection.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
            connection.commit()
        finally:
            connection.close()

    def index_file(self, connection, recipe_id: str, path: str, folder: str, names: list[str], old=None) -> bool:
        try:
            stat = os.stat(path)
        except OSError:
            return False
        media = find_media(os.path.dirname(path), recipe_id, names)
        media_stat = os.stat(media) if media else None
        if old is not None and old["json_path"] == path and (old["json_size"], old["json_mtime_ns"]) == (stat.st_size, stat.st_mtime_ns) and \
                (old["media_path"] or None) == media and (not media_stat or (old["media_size"], old["media_mtime_ns"]) == (media_stat.st_size, media_stat.st_mtime_ns)):
            return True
        record = read_object(path)
        if record is None:
            return False
        row = self.build_row(recipe_id, path, folder, record, stat, media, media_stat)
        connection.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
        try:
            connection.execute(f"INSERT INTO recipes ({','.join(row['columns'])}) VALUES ({','.join('?' * len(row['columns']))})", [row["columns"][key] for key in row["columns"]])
        except (UnicodeEncodeError, OverflowError):
            # Text or a number SQLite cannot hold: this file is not shown, the scan of the others goes on.
            return False
        connection.executemany("INSERT INTO recipe_tags (id, tag) VALUES (?, ?)", [(recipe_id, tag) for tag in row["tags"]])
        return True

    @staticmethod
    def build_row(recipe_id: str, path: str, folder: str, record: dict, stat, media: str | None, media_stat) -> dict:
        loras = [entry for entry in record.get("loras", []) if isinstance(entry, dict)] if isinstance(record.get("loras"), list) else []
        title = record["title"].strip() if isinstance(record.get("title"), str) and record["title"].strip() else recipe_id
        tags = tags_of(record.get("tags"))
        base = record["base_model"] if isinstance(record.get("base_model"), str) else ""
        gen = record["gen_params"] if isinstance(record.get("gen_params"), dict) else {}
        level = record.get("preview_nsfw_level")
        mtime = stat.st_mtime
        width, height = media_size(media) if media and media.lower().endswith((".webp", ".png", ".jpg", ".jpeg", ".gif")) else (0, 0)
        workflow = record["has_workflow"] if isinstance(record.get("has_workflow"), bool) else bool(media and media.lower().endswith((".webp", ".png", ".jpg", ".jpeg")) and media_has_workflow(media))
        stored = {"title": title, "base_model": base, "tags": tags, "favorite": record.get("favorite") is True, "loras": loras,
                  "checkpoint": record["checkpoint"] if isinstance(record.get("checkpoint"), dict) else None, "gen_params": gen,
                  "source_path": record["source_path"] if isinstance(record.get("source_path"), str) else "",
                  "preview_nsfw_level": level if isinstance(level, int) and not isinstance(level, bool) else 0}
        columns = {
            "id": recipe_id, "json_path": path, "folder": folder, "title": title, "key_title": natural_key(title), "created": number(record.get("created_date"), mtime),
            "modified": number(record.get("modified"), mtime), "base_model": base, "base_lower": base.strip().casefold(), "favorite": int(stored["favorite"]),
            "nsfw": stored["preview_nsfw_level"], "lora_count": len(loras), "fingerprint": entry_fingerprint(loras), "has_workflow": int(workflow),
            "media_path": media or "", "media_size": media_stat.st_size if media_stat else 0, "media_mtime_ns": media_stat.st_mtime_ns if media_stat else 0, "width": width, "height": height,
            "json_size": stat.st_size, "json_mtime_ns": stat.st_mtime_ns, "s_title": title.casefold(), "s_tags": "\x1f".join(tag.casefold() for tag in tags),
            "s_lora": "\x1f".join(str(entry.get("file_name") or "").casefold() for entry in loras), "s_model": "\x1f".join(str(entry.get("modelName") or "").casefold() for entry in loras),
            "s_prompt": gen["prompt"].casefold() if isinstance(gen.get("prompt"), str) else "", "record": json.dumps(stored, ensure_ascii=False)}
        return {"columns": columns, "tags": list(dict.fromkeys(tag.casefold() for tag in tags))}

    def index_paths(self, paths: list[str], root: str) -> None:
        """Rebuild the cache rows of recipe JSON files (after a write, a move or an undo); a path that is gone drops its row."""
        connection = self.library.database.connect()
        try:
            for path in paths:
                recipe_id = os.path.basename(path)[: -len(SUFFIX)]
                if not os.path.isfile(path):
                    connection.execute("DELETE FROM recipes WHERE id = ? AND json_path = ?", (recipe_id, path))
                    continue
                directory = os.path.dirname(path)
                folder = directory[len(root) + 1:] if len(directory) > len(root) else ""
                self.index_file(connection, recipe_id, path, folder, fsops.listing(directory))
            connection.commit()
        finally:
            connection.close()

    # ------------------------------------------------------------------ reading

    def item_of(self, row, matchers: dict[str, Matcher]) -> dict:
        stored = json.loads(row["record"])
        loras = []
        for entry in stored["loras"]:
            version = entry.get("modelVersionId")
            version = version if isinstance(version, int) and not isinstance(version, bool) and version > 0 else 0
            sha = entry["hash"].strip().lower() if isinstance(entry.get("hash"), str) else ""
            found = matchers["loras"].find(sha, version)
            loras.append({**entry, "file_name": entry["file_name"] if isinstance(entry.get("file_name"), str) else "", "hash": sha, "strength": strength_of(entry.get("strength")), "modelVersionId": version,
                          "modelName": entry["modelName"] if isinstance(entry.get("modelName"), str) else "", "modelVersionName": entry["modelVersionName"] if isinstance(entry.get("modelVersionName"), str) else "",
                          "isDeleted": entry.get("isDeleted") is True, "hashInvalid": entry.get("hashInvalid") is True, "exclude": entry.get("exclude") is True,
                          "inLibrary": found is not None, "localPath": found["file_path"] if found else None, "possiblePath": None if found else matchers["loras"].same_name(entry.get("file_name"), sha, version),
                          "preview_url": preview_link(found["preview_path"], found["preview_mtime_ns"]) if found else ""})
        checkpoint = None
        if stored["checkpoint"] is not None:
            entry = stored["checkpoint"]
            version = entry.get("modelVersionId") if isinstance(entry.get("modelVersionId"), int) and not isinstance(entry.get("modelVersionId"), bool) else 0
            sha = entry["hash"] if isinstance(entry.get("hash"), str) else ""
            found = matchers["checkpoints"].find(sha, version)
            checkpoint = {**entry, "inLibrary": found is not None, "localPath": found["file_path"] if found else None,
                          "possiblePath": None if found else matchers["checkpoints"].same_name(entry.get("file_name") or entry.get("name"), sha, version),
                          "preview_url": preview_link(found["preview_path"], found["preview_mtime_ns"]) if found else ""}
        return {"id": row["id"], "title": row["title"], "file_path": row["media_path"], "file_url": preview_link(row["media_path"], row["media_mtime_ns"]), "folder": row["folder"],
                "base_model": row["base_model"], "tags": stored["tags"], "favorite": bool(row["favorite"]), "loras": loras, "checkpoint": checkpoint, "gen_params": stored["gen_params"],
                "source_path": stored["source_path"], "fingerprint": row["fingerprint"], "has_workflow": bool(row["has_workflow"]), "preview_nsfw_level": row["nsfw"], "width": row["width"],
                "height": row["height"], "created_date": row["created"], "modified": row["modified"]}

    @staticmethod
    def classes_of(item: dict) -> set[str]:
        active = [entry for entry in item["loras"] if not entry["exclude"]]
        found = {"deleted" if entry["isDeleted"] or entry["hashInvalid"] else "missing" for entry in active if not entry["inLibrary"]}
        if all(entry["inLibrary"] for entry in active):
            found.add("ready")
        return found

    async def answer(self, work):
        """Run `work(connection, matchers)` in a worker thread."""
        await self.library.ensure()
        await self.ensure_scanned()

        def run():
            connection = self.library.database.connect()
            try:
                return work(connection, {"loras": Matcher(connection, "loras"), "checkpoints": Matcher(connection, "checkpoints")})
            finally:
                connection.close()
        try:
            return await asyncio.to_thread(run)
        except sqlite3.Error as error:
            raise invalid(f"The recipe cache failed: {error}", "storage_error", 500) from None

    async def require(self, recipe_id: str):
        if not isinstance(recipe_id, str) or not ID.match(recipe_id):
            raise not_found()
        await self.library.ensure()
        await self.ensure_scanned()
        row = await self.library.read(lambda c: c.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone())
        if row is None:
            raise not_found()
        return row

    async def detail(self, recipe_id: str) -> dict:
        row = await self.require(recipe_id)
        item = await self.answer(lambda c, m: self.item_of(row, m))
        return {**item, "recipe_json_path": row["json_path"]}

    def parse_list(self, query, settings: dict) -> dict:
        q = Query(query)
        page = q.integer("page", 1, 1)
        size = min(max(q.integer("page_size", 20, 1), 1), MAX_PAGE_SIZE)
        sort = q.text("sort_by") or "date:desc"
        key, _, direction = sort.partition(":")
        if key not in SORTS or (direction and direction not in ("asc", "desc")):
            raise ParamError("invalid_parameter", "sort_by is not valid.")
        folder = q.text("folder")
        if folder is not None:
            folder = valid_folder(folder)
        classes = [part.strip() for value in q.values("lora_availability") for part in value.split(",") if part.strip()]
        if any(part not in CLASSES for part in classes):
            raise ParamError("invalid_parameter", "lora_availability must be ready, missing or deleted.")
        bases = [part.strip() for value in q.values("base_models") for part in value.split(",") if part.strip()]
        return {"page": page, "size": size, "key": key, "direction": direction or SORTS[key], "search": (q.text("search") or "").strip(), "fields": {name: q.boolean(f"search_{name}", True) for name in ("title", "tags", "lora_name", "lora_model", "prompt")},
                "folder": folder, "recursive": q.boolean("recursive", True), "bases": bases, "tag_include": [tag.casefold() for tag in q.values("tag_include")], "tag_exclude": [tag.casefold() for tag in q.values("tag_exclude")],
                "favorite": q.boolean("favorite", False), "classes": classes, "workflow": q.boolean("has_workflow", False), "sfw": bool(settings.get("show_only_sfw"))}

    @staticmethod
    def where_of(params: dict) -> tuple[str, list]:
        clauses, args = [], []
        if params["sfw"]:
            clauses.append(f"r.nsfw < {SFW_LIMIT}")
        if params["folder"] is not None:
            if params["recursive"]:
                clauses.append("(r.folder = ? OR r.folder LIKE ? ESCAPE '\\')")
                args += [params["folder"], params["folder"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"]
            else:
                clauses.append("r.folder = ?")
                args.append(params["folder"])
        if params["bases"]:
            marks = [base.casefold() for base in params["bases"] if base != "__unknown__"]
            parts = []
            if marks:
                parts.append(f"r.base_lower IN ({','.join('?' * len(marks))})")
                args += marks
            if "__unknown__" in params["bases"]:
                parts.append("r.base_lower = ''")
            clauses.append("(" + " OR ".join(parts) + ")")
        if params["tag_include"]:
            clauses.append(f"EXISTS (SELECT 1 FROM recipe_tags t WHERE t.id = r.id AND t.tag IN ({','.join('?' * len(params['tag_include']))}))")
            args += params["tag_include"]
        if params["tag_exclude"]:
            clauses.append(f"NOT EXISTS (SELECT 1 FROM recipe_tags t WHERE t.id = r.id AND t.tag IN ({','.join('?' * len(params['tag_exclude']))}))")
            args += params["tag_exclude"]
        if params["favorite"]:
            clauses.append("r.favorite = 1")
        if params["workflow"]:
            clauses.append("r.has_workflow = 1")
        columns = {"title": "r.s_title", "tags": "r.s_tags", "lora_name": "r.s_lora", "lora_model": "r.s_model", "prompt": "r.s_prompt"}
        for term in params["search"].casefold().split():
            like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            fields = [column for name, column in columns.items() if params["fields"][name]]
            clauses.append("(" + " OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in fields) + ")" if fields else "0")
            args += [like] * len(fields)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", args

    async def list(self, query) -> dict:
        settings = await self.library.settings.get()
        params = self.parse_list(query, settings)
        root = self.root_of(settings)
        if root is None:
            return {"items": [], "total": 0, "page": params["page"], "page_size": params["size"], "total_pages": 0}
        where, args = self.where_of(params)
        direction = "ASC" if params["direction"] == "asc" else "DESC"
        column = {"date": "r.created", "name": "r.key_title", "loras_count": "r.lora_count", "opened": "o.at"}[params["key"]]
        join = " JOIN recipe_opened o ON o.id = r.id" if params["key"] == "opened" else ""
        order = f" ORDER BY {column} {direction}, r.created DESC, r.id ASC"

        def work(connection, matchers):
            base = f"FROM recipes r{join}{where}"
            if params["classes"]:
                rows = connection.execute(f"SELECT r.* {base}{order}", args).fetchall()
                wanted = set(params["classes"])
                items = [item for item in (self.item_of(row, matchers) for row in rows) if self.classes_of(item) & wanted]
                total = len(items)
                start = (params["page"] - 1) * params["size"]
                return items[start:start + params["size"]], total
            total = connection.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
            rows = connection.execute(f"SELECT r.* {base}{order} LIMIT ? OFFSET ?", [*args, params["size"], (params["page"] - 1) * params["size"]]).fetchall()
            return [self.item_of(row, matchers) for row in rows], total
        items, total = await self.answer(work)
        return {"items": items, "total": total, "page": params["page"], "page_size": params["size"], "total_pages": math.ceil(total / params["size"])}

    async def limit_of(self, query) -> int:
        return min(max(Query(query).integer("limit", 20), 1), 500)

    async def top_tags(self, query) -> list[dict]:
        limit = await self.limit_of(query)
        settings = await self.library.settings.get()
        where = f"WHERE r.nsfw < {SFW_LIMIT}" if settings.get("show_only_sfw") else ""
        return await self.answer(lambda c, m: [{"tag": row[0], "count": row[1]} for row in c.execute(
            f"SELECT t.tag, COUNT(*) AS n FROM recipe_tags t JOIN recipes r ON r.id = t.id {where} GROUP BY t.tag ORDER BY n DESC, t.tag ASC LIMIT ?", (limit,))])

    async def search_tags(self, query) -> list[dict]:
        limit = await self.limit_of(query)
        text = (Query(query).text("q", "") or "").strip().casefold()
        if not text:
            return []
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return await self.answer(lambda c, m: [{"tag": row[0], "count": row[1]} for row in c.execute(
            "SELECT tag, COUNT(*) AS n FROM recipe_tags WHERE tag LIKE ? ESCAPE '\\' GROUP BY tag ORDER BY n DESC, tag ASC LIMIT ?", (like, limit))])

    async def base_models(self, query) -> list[dict]:
        limit = await self.limit_of(query)

        def work(connection, matchers):
            rows = connection.execute("SELECT MIN(base_model) AS name, COUNT(*) AS n FROM recipes WHERE base_lower != '' GROUP BY base_lower ORDER BY n DESC, name ASC").fetchall()
            answer = [{"name": row["name"], "count": row["n"]} for row in rows]
            unknown = connection.execute("SELECT COUNT(*) FROM recipes WHERE base_lower = ''").fetchone()[0]
            if unknown:
                answer.append({"name": "Unknown", "count": unknown, "value": "__unknown__"})
            return answer[:limit]
        return await self.answer(work)

    async def roots(self) -> list[str]:
        root = await self.root()
        return [root] if root else []

    async def tree(self) -> dict:
        root = await self.root()
        if root is None:
            return {}

        def work():
            folders = [folder for _, folder, _ in self.walk(root) if folder] if os.path.isdir(root) else []
            return folder_tree(folders)
        return await asyncio.to_thread(work)

    async def for_lora(self, query) -> list[dict]:
        sha = Query(query).text("hash")
        if not sha or not re.fullmatch(r"[0-9A-Fa-f]{64}", sha):
            raise ParamError("invalid_parameter", "hash must be 64 hex characters.")
        sha = sha.lower()
        settings = await self.library.settings.get()

        def work(connection, matchers):
            where = f"WHERE r.nsfw < {SFW_LIMIT}" if settings.get("show_only_sfw") else ""
            rows = connection.execute(f"SELECT r.* FROM recipes r {where} ORDER BY r.created DESC, r.id ASC").fetchall()
            hits = []
            for row in rows:
                for entry in json.loads(row["record"])["loras"]:
                    own = entry["hash"].strip().lower() if isinstance(entry.get("hash"), str) else ""
                    found = matchers["loras"].find(own, entry.get("modelVersionId"))
                    if own == sha or (found is not None and found["sha256"] == sha):
                        hits.append(self.item_of(row, matchers))
                        break
            return hits
        return await self.answer(work)

    async def syntax(self, recipe_id: str) -> str:
        item = await self.detail(recipe_id)
        full = (await self.library.settings.get()).get("lora_syntax_format") == "full"
        tokens = []
        for entry in item["loras"]:
            if entry["isDeleted"] or entry["hashInvalid"] or entry["exclude"]:
                continue
            name = entry["file_name"]
            if entry["inLibrary"]:
                local = entry["localPath"].rsplit("/", 1)[-1]
                name = os.path.splitext(local)[0]
                if full:
                    row = await self.library.read(lambda c: c.execute("SELECT folder FROM models WHERE library = 'loras' AND file_path = ?", (entry["localPath"],)).fetchone())
                    name = f"{row['folder']}/{name}" if row and row["folder"] else name
            tokens.append(f"<lora:{name}:{entry['strength']:g}>")
        if not tokens:
            raise invalid("No LoRAs found in this recipe", "no_loras")
        return " ".join(tokens)

    async def opened(self, recipe_id: str) -> None:
        await self.require(recipe_id)
        stamp = self.clock()

        def work():
            connection = self.library.database.connect()
            try:
                connection.execute("INSERT INTO recipe_opened (id, at) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET at = excluded.at", (recipe_id, stamp))
                connection.commit()
            finally:
                connection.close()
        await asyncio.to_thread(work)

    # ------------------------------------------------------------------ update

    def validate_update(self, body) -> dict:
        if not isinstance(body, dict):
            raise invalid("The request body is not valid JSON.")
        changes = {}
        for key in EDITABLE:
            if key not in body:
                continue
            value = body[key]
            if key == "title":
                if not isinstance(value, str) or not 1 <= len(value.strip()) <= 500:
                    raise invalid("title must be 1 to 500 characters.")
                value = value.strip()
            elif key == "tags":
                if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
                    raise invalid("tags must be a list of text values.")
                value = clean_tags(value)
            elif key == "favorite":
                if not isinstance(value, bool):
                    raise invalid("favorite must be true or false.")
            elif key == "source_path":
                if not isinstance(value, str) or len(value) > 2000:
                    raise invalid("source_path must be text of at most 2000 characters.")
            elif key == "preview_nsfw_level":
                if isinstance(value, bool) or not isinstance(value, int) or value not in LEVELS:
                    raise invalid("preview_nsfw_level must be one of 0, 1, 2, 4, 8, 16, 32.")
            elif key == "gen_params":
                if not isinstance(value, dict):
                    raise invalid("gen_params must be an object.")
            elif key == "base_model":
                if not isinstance(value, str):
                    raise invalid("base_model must be text.")
                value = value.strip()
            changes[key] = value
        if not changes:
            raise invalid("Send at least one of: " + ", ".join(EDITABLE) + ".")
        return changes

    def read_strict(self, path: str) -> dict:
        try:
            with open(path, "rb") as file:
                data = json.loads(file.read().decode("utf-8"))
        except FileNotFoundError:
            raise not_found() from None
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            raise invalid(UNREADABLE, "recipe_unreadable", 409)
        return data

    def edit_sync(self, row, changes: dict, root: str) -> list[str]:
        data = self.read_strict(row["json_path"])
        updated = []
        for key, value in changes.items():
            if data.get(key) != value or key not in data:
                if key in data and data[key] == value:
                    continue
                data[key] = value
                updated.append(key)
        if updated:
            data["modified"] = self.clock()
            try:
                atomic_write(row["json_path"], dumps(data))
            except OSError as error:
                raise invalid(f"The recipe could not be written: {error}", "storage_error", 500) from None
            self.index_paths([row["json_path"]], root)
        return updated

    async def update(self, recipe_id: str, body) -> dict:
        row = await self.require(recipe_id)
        changes = self.validate_update(body)
        root = await self.need_root()
        if "source_path" in changes:
            changes["source_path"] = self.source_reference(await self.library.settings.get(), changes["source_path"])
        async with self.lock(recipe_id):
            updated = await asyncio.to_thread(self.edit_sync, row, changes, root)
        return {"recipe_id": recipe_id, "updated": updated}

    # ------------------------------------------------------------------ delete

    def stage_sync(self, rows: list, retention: int, roots: list[str], root: str) -> tuple[str | None, dict]:
        items = []
        for row in rows:
            directory = os.path.dirname(row["json_path"])
            names = fsops.listing(directory)
            media = [f"{directory}/{os.path.basename(row['media_path'])}"] if row["media_path"] and os.path.basename(row["media_path"]) in names else []
            items.append({"path": row["json_path"], "name": row["title"], "file_name": row["id"], "base_model": row["base_model"], "folder": row["folder"], "owned": media})
        batch_id, results = self.fileops.batches.stage(None, retention, items, roots, kind="recipe")
        staged = {row["id"]: result for row, result in zip(rows, results)}
        if any(result["ok"] for result in results):
            self.index_paths([row["json_path"] for row, result in zip(rows, results) if result["ok"]], root)
        return (batch_id if any(result["ok"] for result in results) else None), staged

    async def delete(self, ids: list[str], single: bool) -> dict:
        settings = await self.library.settings.get()
        root = await self.need_root()
        rows, failed = [], []
        for recipe_id in dict.fromkeys(ids):
            try:
                rows.append(await self.require(recipe_id))
            except DetailError:
                failed.append({"id": recipe_id, "reason": "Recipe not found"})
        if single and failed:
            raise not_found()
        batch_id, staged = None, {}
        if rows:
            await self.acquire()
            try:
                roots = [root, *self.fileops.all_root_paths(settings)]
                batch_id, staged = await asyncio.to_thread(self.stage_sync, rows, settings["trash_retention_days"], roots, root)
            finally:
                self.lane.release()
        deleted = [recipe_id for recipe_id, result in staged.items() if result["ok"]]
        failed += [{"id": recipe_id, "reason": result["error"]} for recipe_id, result in staged.items() if not result["ok"]]
        if single:
            if not deleted:
                raise invalid(failed[0]["reason"], "io_error", 500)
            return {"message": "Recipe deleted", "batch_id": batch_id}
        return {"deleted": deleted, "failed": failed, "batch_id": batch_id, "batch_ids": None}

    # ------------------------------------------------------------------ move

    def target_of(self, value, root: str) -> tuple[str, str]:
        """(absolute target directory, folder below the root) of a move target, or a refusal."""
        if not isinstance(value, str) or not value.strip():
            raise invalid("target_path is required.")
        text = value.strip().replace("\\", "/")
        if is_absolute(text):
            path, _ = fsops.validate_path(text, [root], strict=False)
        else:
            path, _ = fsops.validate_path(f"{root}/{text}", [root], strict=False)
        if fsops.fold(path) == fsops.fold(root):
            return root, ""
        folder = path[len(root) + 1:]
        if not all(fsops.valid_segment(part) for part in folder.split("/")):
            raise invalid("A folder name is not allowed.", "invalid_path")
        probe = path
        while probe and not os.path.exists(probe):
            probe = os.path.dirname(probe)
        real_root, real_probe = os.path.realpath(root), os.path.realpath(probe or root)
        if not (fsops.fold(real_probe) == fsops.fold(real_root) or fsops.fold(real_probe).startswith(fsops.fold(real_root).rstrip(os.sep) + os.sep)):
            raise invalid("The target leads outside the recipes folder.", "outside_roots")
        return path, folder

    def move_sync(self, row, target: str, folder: str, root: str) -> dict:
        source_dir = os.path.dirname(row["json_path"])
        media = row["media_path"] or None
        if fsops.fold(source_dir) == fsops.fold(target):
            return {"folder": folder, "new_file_path": media}
        pairs = [(row["json_path"], f"{target}/{os.path.basename(row['json_path'])}")] + ([(media, f"{target}/{os.path.basename(media)}")] if media and os.path.exists(media) else [])
        os.makedirs(target, exist_ok=True)
        for _, destination in pairs:
            if os.path.lexists(destination) or fsops.exists_fold(target, os.path.basename(destination)):
                raise invalid("A file with this name already exists in the target folder.", "target_exists", 409)
        done = []
        try:
            for source, destination in pairs:
                fsops.rename_noreplace(source, destination)
                done.append((source, destination))
        except (OSError, DetailError) as problem:
            for source, destination in reversed(done):
                try:
                    os.rename(destination, source)
                except OSError:
                    pass
            if isinstance(problem, DetailError) and problem.code == "target_exists":
                raise invalid("A file with this name already exists in the target folder.", "target_exists", 409) from None
            raise invalid(f"The recipe could not be moved: {problem}", "io_error", 500) from None
        new_json = pairs[0][1]
        new_media = pairs[1][1] if len(pairs) > 1 else None
        data = self.read_strict(new_json)
        data["folder"] = folder
        if new_media:
            data["file_path"] = os.path.basename(new_media)
        atomic_write(new_json, dumps(data))
        self.index_paths([new_json, row["json_path"]], root)
        return {"folder": folder, "new_file_path": new_media}

    async def move(self, recipe_id, target) -> dict:
        root = await self.need_root()
        directory, folder = self.target_of(target, root)
        row = await self.require(recipe_id)
        await self.acquire()
        try:
            result = await asyncio.to_thread(self.move_sync, row, directory, folder, root)
        finally:
            self.lane.release()
        return {"recipe_id": recipe_id, "message": "", **result}

    async def change_root(self, settings: dict, save: Callable[[], Awaitable[None]]) -> None:
        """Move every recipe to the recipes folder of `settings`, then `save` them; when either fails the recipes are back where they were."""
        wanted = settings["recipes_path"]
        if wanted and not is_absolute(wanted):
            raise invalid("The recipes folder must be an absolute path.")
        await self.acquire()
        try:
            old, new = await self.root(), self.root_of(settings)
            moved = await asyncio.to_thread(self.relocate_sync, old, new) if old and new else []
            try:
                await save()
            except BaseException:
                await asyncio.to_thread(self.put_back, moved)
                raise
            self.scanned = False  # the next reader scans the new folder
        finally:
            self.lane.release()

    def relocate_sync(self, old: str, new: str) -> list[tuple[str, str]]:
        """Move the recipe files (JSON and media) below `old` to the same subfolders of `new`, all or nothing. Returns the (source, target) pairs."""
        real_old, real_new = (fsops.fold(os.path.realpath(path)).rstrip(os.sep) + os.sep for path in (old, new))
        if real_old == real_new or not os.path.isdir(old):
            return []
        pairs, ids = [], set()
        for directory, folder, names in self.walk(old):
            for name in names:
                recipe_id = name[: -len(SUFFIX)]
                if not name.endswith(SUFFIX) or not ID.match(recipe_id) or not os.path.isfile(f"{directory}/{name}"):
                    continue
                ids.add(fsops.fold(recipe_id))
                target = f"{new}/{folder}" if folder else new
                media = find_media(directory, recipe_id, names)
                pairs += [(path, f"{target}/{os.path.basename(path)}") for path in (f"{directory}/{name}", media) if path]
        if not pairs:
            return []
        if real_new.startswith(real_old) or real_old.startswith(real_new):
            raise invalid("The new recipes folder may not lie inside the current one or contain it.")
        taken = {target for _, target in pairs if os.path.lexists(target)}
        if os.path.isdir(new):
            taken |= {name for _, _, names in self.walk(new) for name in names if name.endswith(SUFFIX) and fsops.fold(name[: -len(SUFFIX)]) in ids}
        if taken:
            raise invalid("The new folder already holds recipes with the same id as the current ones. Nothing was moved.", "target_exists", 409)
        done: list[tuple[str, str]] = []
        try:
            for source, target in pairs:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                fsops.move_file(source, target)
                done.append((source, target))
        except (OSError, DetailError) as problem:
            self.put_back(done)
            raise invalid(f"The recipes could not be moved, so the folder was not changed: {problem}", "io_error", 500) from None
        for directory in {os.path.dirname(source) for source, _ in done}:
            fsops.remove_empty(directory, old)
        return done

    @staticmethod
    def put_back(moved: list[tuple[str, str]]) -> None:
        for source, target in reversed(moved):
            try:
                os.makedirs(os.path.dirname(source), exist_ok=True)
                fsops.move_file(target, source)
            except (OSError, DetailError) as problem:
                log.warning("A recipe file could not be moved back from %s to %s: %s", target, source, problem)

    async def move_bulk(self, ids, target) -> dict:
        root = await self.need_root()
        directory, folder = self.target_of(target, root)
        results = []
        for recipe_id in ids:
            try:
                row = await self.require(recipe_id)
                await self.acquire()
                try:
                    result = await asyncio.to_thread(self.move_sync, row, directory, folder, root)
                finally:
                    self.lane.release()
                results.append({"recipe_id": recipe_id, "success": True, "message": "", **result})
            except DetailError as problem:
                results.append({"recipe_id": recipe_id, "success": False, "message": str(problem), "folder": None, "new_file_path": None})
        good = sum(1 for result in results if result["success"])
        return {"results": results, "success_count": good, "failure_count": len(results) - good}

    # ------------------------------------------------------------------ hooks of the file operations

    def reread(self, paths: list[str], root: str) -> None:
        self.index_paths([path for path in paths if path.endswith(SUFFIX)], root)

    async def close(self) -> None:
        for task in (self.scan_task, self.background):
            if task and not task.done():
                task.cancel()
