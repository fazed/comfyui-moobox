"""The list request: parameters, SQL and answer. No ComfyUI imports."""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass, field
from urllib.parse import quote

from . import packstore
from .natural import LETTERS

SORT_COLUMNS = {"date": "m.mtime_ns", "size": "m.size", "usage": "COALESCE(u.count, 0)", "published": "m.published", "last_used": "u.last_used", "last_sent": "u.last_sent"}
LAST_WHEN_MISSING = ("published", "last_used", "last_sent")
HEALTH = ("no_preview", "no_hash", "no_metadata", "no_trigger_words", "never_used")
INTEGER = re.compile(r"^[+-]?\d+$")
SFW_LIMIT = 4
MAX_PAGE_SIZE = 500


class ParamError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def valid_folder(value: str) -> str:
    """The normalised relative folder, or ParamError `invalid_folder`."""
    folder = value.replace("\\", "/")
    parts = folder.split("/")
    if not folder or folder.startswith("/") or ":" in folder or any(ord(char) < 32 for char in folder) or any(part in ("", ".", "..") for part in parts):
        raise ParamError("invalid_folder", "folder must be a relative folder without .. or empty segments.")
    return folder


class Query:
    """Typed access to a request query; an empty value counts as absent."""

    def __init__(self, query):
        self.query = query

    def values(self, name: str) -> list[str]:
        return [value.strip() for value in self.query.getall(name, []) if value.strip()]

    def text(self, name: str, default: str | None = None) -> str | None:
        found = self.values(name)
        return found[-1] if found else default

    def integer(self, name: str, default: int | None = None, minimum: int | None = None) -> int | None:
        value = self.text(name)
        if value is None:
            return default
        if not INTEGER.match(value):
            raise ParamError("invalid_parameter", f"{name} must be a whole number.")
        number = int(value)
        if minimum is not None and number < minimum:
            raise ParamError("invalid_parameter", f"{name} must be at least {minimum}.")
        return number

    def boolean(self, name: str, default: bool | None = None) -> bool | None:
        value = self.text(name)
        if value is None:
            return default
        if value.lower() not in ("true", "false"):
            raise ParamError("invalid_parameter", f"{name} must be true or false.")
        return value.lower() == "true"


@dataclass
class ListParams:
    page: int = 1
    page_size: int = 20
    sort_key: str = "name"
    sort_dir: str = "asc"
    sorted_explicitly: bool = False
    seed: str = "random"
    section_by: str | None = None
    search: str = ""
    fields: dict[str, bool] = field(default_factory=dict)
    folder: str | None = None
    recursive: bool = True
    base_model: list[str] = field(default_factory=list)
    tag_include: list[str] = field(default_factory=list)
    tag_logic: str = "any"
    tag_exclude: list[str] = field(default_factory=list)
    model_type: list[str] = field(default_factory=list)
    credit_required: bool | None = None
    allow_selling: bool | None = None
    favorites_only: bool = False
    update_available_only: bool = False
    first_letter: str | None = None
    civitai_model_id: int | None = None
    health: list[str] = field(default_factory=list)
    size_min: int | None = None
    size_max: int | None = None
    used_min: int | None = None
    used_max: int | None = None


def parse_list(raw, paged: bool = True) -> ListParams:
    """Parse the list parameters; with paged=False (facets) page, page_size, section_by and seed are neither used nor validated."""
    query = Query(raw)
    params = ListParams()
    if paged:
        params.page = query.integer("page", 1, 1)
        params.page_size = min(max(query.integer("page_size", 20), 1), MAX_PAGE_SIZE)
    sort = query.text("sort_by")
    if sort is not None:
        key, _, direction = sort.partition(":")
        if key not in (*SORT_COLUMNS, "name", "random") or direction not in ("", "asc", "desc"):
            raise ParamError("invalid_parameter", "sort_by is not a known key and direction.")
        params.sort_key, params.sort_dir, params.sorted_explicitly = key, direction or "asc", True
    if paged:
        params.seed = query.text("seed", "random")
        params.section_by = query.text("section_by")
        if params.section_by not in (None, "base_model", "folder"):
            raise ParamError("invalid_parameter", "section_by must be base_model or folder.")
    params.search = (query.text("search") or "").strip()
    params.fields = {name: query.boolean(f"search_{name}", default) for name, default in (("filename", True), ("modelname", True), ("tags", False), ("creator", False), ("trigger_words", False))}
    folder = query.text("folder")
    params.folder = valid_folder(folder) if folder is not None else None
    params.recursive = query.boolean("recursive", True)
    params.base_model = [value.casefold() for value in query.values("base_model")]
    params.tag_include = [value.casefold() for value in query.values("tag_include")]
    params.tag_logic = query.text("tag_logic", "any")
    if params.tag_logic not in ("any", "all"):
        raise ParamError("invalid_parameter", "tag_logic must be any or all.")
    params.tag_exclude = [value.casefold() for value in query.values("tag_exclude")]
    params.model_type = [value.casefold() for value in query.values("model_type")]
    params.credit_required = query.boolean("credit_required")
    params.allow_selling = query.boolean("allow_selling_generated_content")
    params.favorites_only = query.boolean("favorites_only", False)
    params.update_available_only = query.boolean("update_available_only", False)
    letter = query.text("first_letter")
    if letter is not None and letter not in LETTERS:
        raise ParamError("invalid_parameter", "first_letter must be one of the 29 buckets.")
    params.first_letter = letter
    params.civitai_model_id = query.integer("civitai_model_id")
    params.health = query.values("health")
    if any(value not in HEALTH for value in params.health):
        raise ParamError("invalid_parameter", "health has an unknown value.")
    for name in ("size_min", "size_max", "used_min", "used_max"):
        setattr(params, name, query.integer(name, None, 0))
    return params


def health_checks(library: str) -> dict[str, str]:
    checks = {"no_preview": "m.preview_path = ''", "no_hash": "(m.sha256 = '' OR m.hash_status != 'completed')", "no_metadata": "(m.has_source = 0)"}
    if library == "loras":
        checks["no_trigger_words"] = "m.has_trigger = 0"
    checks["never_used"] = "COALESCE(u.count, 0) = 0"
    return checks


def _where(library: str, params: ListParams, settings: dict, skip: frozenset = frozenset(), excluded: bool = False) -> tuple[str, list]:
    """The one filter builder of list, facets and excluded. `skip` names dimensions left out: folder, letter, health."""
    display_file = settings.get("model_name_display") == "file_name"
    clauses = ["m.library = ?", f"m.exclude = {int(excluded)}"]
    args: list = [library]
    if settings.get("show_only_sfw") and not excluded:
        clauses.append("m.nsfw < ?")
        args.append(SFW_LIMIT)
    if params.civitai_model_id is not None:
        clauses.append("m.civ_model_id = ?")
        args.append(params.civitai_model_id)
    if params.folder is not None and "folder" not in skip:
        if params.recursive:
            clauses.append("(m.folder = ? OR (m.folder >= ? AND m.folder < ?))")
            args += [params.folder, params.folder + "/", params.folder + "0"]
        else:
            clauses.append("m.folder = ?")
            args.append(params.folder)
    if params.search:
        columns = [column for name, column in (("filename", "m.s_file"), ("modelname", "m.s_model"), ("tags", "m.s_tags"), ("creator", "m.s_creator"), ("trigger_words", "m.s_trigger")) if params.fields[name]]
        for term in params.search.casefold().split():
            if not columns:
                clauses.append("0")
                break
            clauses.append("(" + " OR ".join(f"instr({column}, ?) > 0" for column in columns) + ")")
            args += [term] * len(columns)
    if params.base_model:
        clauses.append(f"m.base_lower IN ({','.join('?' * len(params.base_model))})")
        args += params.base_model
    if params.tag_include:
        marks = ",".join("?" * len(params.tag_include))
        if params.tag_logic == "all":
            clauses.append(f"(SELECT COUNT(DISTINCT t.tag) FROM tags t WHERE t.model_id = m.id AND t.tag IN ({marks})) = ?")
            args += [*params.tag_include, len(set(params.tag_include))]
        else:
            clauses.append(f"EXISTS (SELECT 1 FROM tags t WHERE t.model_id = m.id AND t.tag IN ({marks}))")
            args += params.tag_include
    if params.tag_exclude:
        clauses.append(f"NOT EXISTS (SELECT 1 FROM tags t WHERE t.model_id = m.id AND t.tag IN ({','.join('?' * len(params.tag_exclude))}))")
        args += params.tag_exclude
    if params.model_type:
        clauses.append(f"m.sub_lower IN ({','.join('?' * len(params.model_type))})")
        args += params.model_type
    if params.credit_required is not None:
        clauses.append("m.allow_no_credit = 0" if params.credit_required else "(m.allow_no_credit IS NULL OR m.allow_no_credit = 1)")
    if params.allow_selling is not None:
        clauses.append(f"m.sells = {int(params.allow_selling)}")
    if params.favorites_only:
        clauses.append("m.favorite = 1")
    if params.update_available_only:
        clauses.append("EXISTS (SELECT 1 FROM update_flags f WHERE f.library = m.library AND f.file_path = m.file_path)")
    if params.first_letter is not None and "letter" not in skip:
        clauses.append(f"m.{'letter_file' if display_file else 'letter_model'} = ?")
        args.append(params.first_letter)
    if "health" not in skip:
        checks = health_checks(library)
        clauses += [checks[name] for name in params.health if name in checks]
    for name, column, op in (("size_min", "m.size", ">="), ("size_max", "m.size", "<="), ("used_min", "COALESCE(u.count, 0)", ">="), ("used_max", "COALESCE(u.count, 0)", "<=")):
        if getattr(params, name) is not None:
            clauses.append(f"{column} {op} ?")
            args.append(getattr(params, name))
    return " AND ".join(clauses), args


JOIN = "FROM models m LEFT JOIN usage u ON u.library = m.library AND u.sha256 = m.sha256 AND m.sha256 != ''"


def counting(params: ListParams, skip: frozenset = frozenset()) -> str:
    """The FROM clause of a counting query: the usage join only when a filter reads it, because it costs a table access per row."""
    uses = params.used_min is not None or params.used_max is not None or ("health" not in skip and "never_used" in params.health)
    return JOIN if uses else "FROM models m"


def _order(params: ListParams, settings: dict) -> tuple[str, list]:
    name_key = "m.key_file" if settings.get("model_name_display") == "file_name" else "m.key_model"
    ties = f"{name_key} ASC, m.path_lower ASC"
    args: list = []
    if params.civitai_model_id is not None:
        return "(m.published IS NULL), m.published DESC, (m.civ_id IS NULL), m.civ_id DESC, " + ties, args
    direction = "DESC" if params.sort_dir == "desc" else "ASC"
    if params.sort_key == "random":
        order = "lm_random(?, m.file_path) ASC"
        args = [params.seed]
    elif params.sort_key == "name":
        order = f"{name_key} {direction}, m.path_lower ASC"
    elif params.sort_key in LAST_WHEN_MISSING:
        column = SORT_COLUMNS[params.sort_key]
        order = f"({column} IS NULL), {column} {direction}, {ties}"
    else:
        order = f"{SORT_COLUMNS[params.sort_key]} {direction}, {ties}"
    if params.search and not params.sorted_explicitly:
        order = f"(m.s_file = ?) DESC, {ties}"
        args = [params.search.casefold()]
    if params.section_by:
        key = "m.key_folder" if params.section_by == "folder" else "m.key_base"
        order = f"({key} = ''), {key} ASC, {order}"
    return order, args


def build_item(row: sqlite3.Row, unreachable: set[str], version_count) -> dict:
    item = json.loads(row["item"])
    preview = row["preview_path"]
    item["file_path"] = row["file_path"]
    item["preview_url"] = f"/api/lm/previews?path={quote(preview, safe='')}&v={row['preview_mtime_ns'] // 1_000_000_000}" if preview else ""
    item["usage_count"] = row["usage_count"] or 0
    item["last_used_at"] = row["last_used"]
    item["last_sent_at"] = row["last_sent"]
    item["update_available"] = bool(row["flagged"])
    item["version_count"] = version_count
    if row["root"] in unreachable:
        item["available"] = False
    return item


def list_models(connection: sqlite3.Connection, library: str, params: ListParams, settings: dict, unreachable: set[str]) -> dict:
    where, args = _where(library, params, settings)
    total = connection.execute(f"SELECT COUNT(*) {counting(params)} WHERE {where}", args).fetchone()[0]
    order, order_args = _order(params, settings)
    offset = (params.page - 1) * params.page_size
    rows = connection.execute(
        f"SELECT m.*, u.count AS usage_count, u.last_used AS last_used, u.last_sent AS last_sent, EXISTS (SELECT 1 FROM update_flags f WHERE f.library = m.library AND f.file_path = m.file_path) AS flagged, "
        f"CASE WHEN m.civ_model_id IS NULL THEN NULL ELSE (SELECT COUNT(*) FROM models v WHERE v.library = m.library AND v.civ_model_id = m.civ_model_id AND v.exclude = 0) END AS versions "
        f"{JOIN} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", [*args, *order_args, params.page_size, offset]).fetchall()
    items = [build_item(row, unreachable, row["versions"]) for row in rows]
    if library == "wildcards":
        packstore.decorate(connection, items)
    answer = {"items": items, "total": total, "page": params.page,
              "page_size": params.page_size, "total_pages": math.ceil(total / params.page_size)}
    if params.section_by and params.civitai_model_id is None:
        column, key = ("m.folder", "m.key_folder") if params.section_by == "folder" else ("m.base_model", "m.key_base")
        sections = connection.execute(f"SELECT {column} AS name, MIN({key}) AS sort_key, COUNT(*) AS n {counting(params)} WHERE {where} GROUP BY {column}", args).fetchall()
        sections.sort(key=lambda row: (row["name"] == "", row["sort_key"], row["name"]))
        answer["sections"] = [{"key": row["name"], "count": row["n"]} for row in sections]
    return answer


def relative_path(row) -> str:
    return row["file_path"][len(row["root"]) + 1:].replace("/", os.sep)


# The NSFW levels the ComfyUI nodes hide (nsfw) and blur (preview_nsfw_level) by; they filter themselves, so a value
# a workflow already holds still resolves.
LEVELS = "nsfw, json_extract(item, '$.preview_nsfw_level') AS preview_nsfw_level"


def path_item(row) -> dict:
    return {"relative_path": relative_path(row), "model_name": row["model_name"], "nsfw": row["nsfw"], "preview_nsfw_level": row["preview_nsfw_level"] or 0}


def folder_tree(folders: list[str]) -> dict:
    tree: dict = {}
    for folder in folders:
        node = tree
        for part in filter(None, folder.split("/")):
            node = node.setdefault(part, {})
    return tree


def relative_paths(connection: sqlite3.Connection, library: str, search: str, limit: int, match_model_name: bool) -> list[sqlite3.Row]:
    text = search.strip().casefold().replace("\\", "/")
    clauses, args = ["library = ?", "exclude = 0"], [library]
    for term in text.split():
        clauses.append("(instr(rel_lower, ?) > 0" + (" OR instr(s_model, ?) > 0)" if match_model_name else ")"))
        args += [term, term] if match_model_name else [term]
    return connection.execute(
        f"SELECT file_path, root, model_name, {LEVELS} FROM models WHERE {' AND '.join(clauses)} "
        "ORDER BY (s_file = ?) DESC, (s_file LIKE ? ESCAPE '\\') DESC, key_rel ASC, path_lower ASC LIMIT ?",
        [*args, text, text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit]).fetchall()


def folder_index(connection: sqlite3.Connection, library: str) -> dict:
    root = {"count": 0, "items": [], "folders": {}}
    rows = connection.execute(f"SELECT file_path, root, folder, model_name, {LEVELS} FROM models WHERE library = ? AND exclude = 0 ORDER BY key_rel, path_lower", (library,)).fetchall()
    for row in rows:
        node = root
        node["count"] += 1
        for part in filter(None, row["folder"].split("/")):
            node = node["folders"].setdefault(part, {"count": 0, "items": [], "folders": {}})
            node["count"] += 1
        node["items"].append(path_item(row))
    return root
