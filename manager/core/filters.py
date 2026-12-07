"""Facets, option lists, excluded list, presence check and tool lists. No ComfyUI imports."""
from __future__ import annotations

import os
import re
import sqlite3
from collections import Counter, defaultdict

from .listing import JOIN, SFW_LIMIT, counting, SORT_COLUMNS, ListParams, ParamError, Query, _order, _where, build_item, health_checks
from .library import LIBRARIES
from .natural import LETTERS, natural_key

FACETS = ("folder", "letter", "health")
DEFAULT_LIMIT = 20
MAX_LIMIT = 500
MAX_EXCLUDED_PAGE = 100
MAX_IDS = 500
MODEL_TYPES = {"loras": "lora", "checkpoints": "checkpoint", "embeddings": "embedding", "other": "other"}

LISTED = "m.library = ? AND m.exclude = 0"


def _listed(settings: dict) -> tuple[str, list]:
    """The listed models of a library: not excluded and, with show_only_sfw, below the NSFW limit."""
    if settings.get("show_only_sfw"):
        return f"{LISTED} AND m.nsfw < ?", [SFW_LIMIT]
    return LISTED, []


def limit_of(query) -> int:
    value = Query(query).integer("limit", DEFAULT_LIMIT)
    return min(max(value, 1), MAX_LIMIT)


# ---------------------------------------------------------------------------- facets

def facets(connection: sqlite3.Connection, library: str, params: ListParams, names: list[str], settings: dict) -> dict:
    where, args = _where(library, params, settings)
    answer: dict = {"total": connection.execute(f"SELECT COUNT(*) {counting(params)} WHERE {where}", args).fetchone()[0], "facets": {}}
    if "folder" in names:
        where, args = _where(library, params, settings, frozenset({"folder"}))
        direct = {row["folder"]: row["n"] for row in connection.execute(f"SELECT m.folder AS folder, COUNT(*) AS n {counting(params)} WHERE {where} GROUP BY m.folder", args)}
        answer["facets"]["folder"] = folder_counts(direct)
    if "letter" in names:
        where, args = _where(library, params, settings, frozenset({"letter"}))
        column = "m.letter_file" if settings.get("model_name_display") == "file_name" else "m.letter_model"
        counted = counting(params, frozenset({"letter"}))
        counts = {row["letter"]: row["n"] for row in connection.execute(f"SELECT {column} AS letter, COUNT(*) AS n {counted} WHERE {where} GROUP BY {column}", args)}
        answer["facets"]["letter"] = {letter: counts.get(letter, 0) for letter in LETTERS}
    if "health" in names:
        where, args = _where(library, params, settings, frozenset({"health"}))
        checks = health_checks(library)
        row = connection.execute(f"SELECT COUNT(*) AS n, " + ", ".join(f"COALESCE(SUM({check}), 0) AS {name}" for name, check in checks.items()) + f" {JOIN} WHERE {where}", args).fetchone()
        answer["facets"]["health"] = {name: row[name] for name in checks}
    return answer


def folder_counts(direct: dict[str, int]) -> dict:
    """Per folder with a match: the models in it and the models in it and below; parents of matching folders are included."""
    counts: dict[str, dict] = {}
    for folder, number in direct.items():
        parts = folder.split("/") if folder else []
        for depth in range(len(parts) + 1):
            key = "/".join(parts[:depth])
            entry = counts.setdefault(key, {"direct": 0, "total": 0})
            entry["total"] += number
        counts[folder]["direct"] += number
    return counts


# ---------------------------------------------------------------------------- option lists

def base_models(connection: sqlite3.Connection, library: str, settings: dict, limit: int) -> list[dict]:
    where, args = _listed(settings)
    groups: dict[str, Counter] = defaultdict(Counter)
    for row in connection.execute(f"SELECT m.base_lower AS key, TRIM(m.base_model) AS name, COUNT(*) AS n FROM models m WHERE {where} AND m.base_lower != '' GROUP BY m.base_lower, TRIM(m.base_model)", [library, *args]):
        groups[row["key"]][row["name"]] += row["n"]
    entries = []
    for counter in groups.values():
        name = min(counter, key=lambda spelling: (-counter[spelling], spelling))
        entries.append({"name": name, "count": sum(counter.values())})
    entries.sort(key=lambda entry: (-entry["count"], natural_key(entry["name"]), entry["name"]))
    return entries[:limit]


def top_tags(connection: sqlite3.Connection, library: str, settings: dict, limit: int, text: str = "") -> list[dict]:
    where, args = _listed(settings)
    needle = text.strip().casefold()
    extra, extra_args = ("AND instr(t.tag, ?) > 0", [needle]) if needle else ("", [])
    rows = connection.execute(f"SELECT t.tag AS tag, COUNT(*) AS n FROM tags t JOIN models m ON m.id = t.model_id WHERE {where} {extra} GROUP BY t.tag ORDER BY n DESC, t.tag ASC LIMIT ?", [library, *args, *extra_args, limit])
    return [{"tag": row["tag"], "count": row["n"]} for row in rows]


def model_types(connection: sqlite3.Connection, library: str, settings: dict, limit: int) -> list[dict]:
    where, args = _listed(settings)
    rows = connection.execute(f"SELECT m.sub_type AS type, COUNT(*) AS n FROM models m WHERE {where} GROUP BY m.sub_type ORDER BY n DESC, m.sub_type ASC LIMIT ?", [library, *args, limit])
    return [{"type": row["type"], "count": row["n"]} for row in rows]


# ---------------------------------------------------------------------------- excluded

def excluded(connection: sqlite3.Connection, library: str, query, settings: dict, unreachable: set[str]) -> dict:
    """Excluded models, paged and ordered like the list; only page, page_size, sort_by, seed and search are read."""
    q = Query(query)
    params = ListParams(page=q.integer("page", 1, 1), page_size=min(max(q.integer("page_size", 20), 1), MAX_EXCLUDED_PAGE))
    sort = q.text("sort_by")
    if sort is not None:
        key, _, direction = sort.partition(":")
        if key not in (*SORT_COLUMNS, "name", "random") or direction not in ("", "asc", "desc"):
            raise ParamError("invalid_parameter", "sort_by is not a known key and direction.")
        params.sort_key, params.sort_dir, params.sorted_explicitly = key, direction or "asc", True
    params.seed = q.text("seed", "random")
    params.search = q.text("search", "") or ""
    params.fields = {"filename": True, "modelname": True, "tags": False, "creator": False, "trigger_words": False}
    where, args = _where(library, params, settings, excluded=True)
    total = connection.execute(f"SELECT COUNT(*) {counting(params)} WHERE {where}", args).fetchone()[0]
    order, order_args = _order(params, settings)
    rows = connection.execute(f"{ITEM_SELECT} {JOIN} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", [*args, *order_args, params.page_size, (params.page - 1) * params.page_size]).fetchall()
    return {"items": [build_item(row, unreachable, row["versions"]) for row in rows], "total": total, "page": params.page,
            "page_size": params.page_size, "total_pages": -(-total // params.page_size)}


ITEM_SELECT = ("SELECT m.*, u.count AS usage_count, u.last_used AS last_used, u.last_sent AS last_sent, EXISTS (SELECT 1 FROM update_flags f WHERE f.library = m.library AND f.file_path = m.file_path) AS flagged, "
               "CASE WHEN m.civ_model_id IS NULL THEN NULL ELSE (SELECT COUNT(*) FROM models v WHERE v.library = m.library AND v.civ_model_id = m.civ_model_id AND v.exclude = 0) END AS versions")


# ---------------------------------------------------------------------------- priority tags

def priority_tags(text: str) -> list[str]:
    """The tags of a priority tag text: split on commas and line breaks, aliases in parentheses dropped, repeats dropped."""
    seen, tags = set(), []
    for entry in re.split(r"[,\n\r]+", text or ""):
        tag = re.split(r"[()]", entry.strip(), maxsplit=1)[0].strip()
        if tag and tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    return tags


# ---------------------------------------------------------------------------- presence

def parse_model_ids(value: str | None) -> list[int]:
    ids: list[int] = []
    if not (value or "").strip():
        return ids
    for part in value.split(","):
        part = part.strip()
        if not re.fullmatch(r"[1-9]\d*", part):
            raise ParamError("invalid_parameter", "modelIds must be positive whole numbers separated by commas.")
        if int(part) not in ids:
            ids.append(int(part))
        if len(ids) > MAX_IDS:
            raise ParamError("invalid_parameter", f"modelIds holds at most {MAX_IDS} ids.")
    return ids


def check_models_exist(connection: sqlite3.Connection, ids: list[int], libraries: list[str]) -> list[dict]:
    """Per model id the local versions of the enabled libraries; excluded and hidden models count as present."""
    found: dict[int, list] = defaultdict(list)
    if ids and libraries:
        marks = ",".join("?" * len(ids))
        lib_marks = ",".join("?" * len(libraries))
        rows = connection.execute(
            f"SELECT library, civ_model_id, civ_id, stem, json_extract(item, '$.civitai.name') AS name FROM models WHERE civ_model_id IN ({marks}) AND library IN ({lib_marks}) "
            "ORDER BY civ_model_id, CASE library " + " ".join(f"WHEN '{name}' THEN {index}" for index, name in enumerate(LIBRARIES)) + " END, "
            "(published IS NULL), published DESC, (civ_id IS NULL), civ_id DESC, file_path", [*ids, *libraries]).fetchall()
        for row in rows:
            found[row["civ_model_id"]].append(row)
    results = []
    for model_id in ids:
        versions, seen, kind = [], set(), None
        for row in found.get(model_id, []):
            if row["civ_id"] is not None:
                if row["civ_id"] in seen:
                    continue
                seen.add(row["civ_id"])
            kind = kind or MODEL_TYPES[row["library"]]
            version = {"name": row["name"] or "", "fileName": row["stem"], "hasBeenDownloaded": True}
            if row["civ_id"] is not None:
                version = {"versionId": row["civ_id"], **version}
            versions.append(version)
        results.append({"modelId": model_id, "modelType": kind, "versions": versions, "downloadedVersionIds": []})
    return results


# ---------------------------------------------------------------------------- tool lists

def _groups(connection: sqlite3.Connection, library: str, settings: dict, key_sql: str) -> list[list[sqlite3.Row]]:
    where, args = _listed(settings)
    rows = connection.execute(
        f"{ITEM_SELECT} {JOIN} WHERE {where} AND {key_sql} IN (SELECT {key_sql.replace('m.', 'g.')} FROM models g WHERE {where.replace('m.', 'g.')} AND {key_sql.replace('m.', 'g.')} != '' "
        f"GROUP BY {key_sql.replace('m.', 'g.')} HAVING COUNT(*) > 1) ORDER BY m.path_lower", [library, *args, library, *args]).fetchall()
    grouped: dict[str, list] = {}
    for row in rows:
        grouped.setdefault(row[key_sql.replace("m.", "")], []).append(row)
    return list(grouped.values())


def find_duplicates(connection: sqlite3.Connection, library: str, settings: dict, unreachable: set[str]) -> list[dict]:
    groups = _groups(connection, library, settings, "m.sha256")
    for rows in groups:
        rows.sort(key=lambda row: (len(row["stem"]), natural_key(row["stem"]), row["path_lower"]))
    groups.sort(key=lambda rows: (natural_key(rows[0]["model_name"] or rows[0]["stem"]), rows[0]["path_lower"]))
    return [{"hash": rows[0]["sha256"], "models": [build_item(row, unreachable, row["versions"]) for row in rows]} for rows in groups]


def filename_conflict_groups(connection: sqlite3.Connection, library: str, settings: dict) -> list[list[sqlite3.Row]]:
    """Listed models whose stems are equal ignoring case in two or more directories; the Doctor check and its rename share this rule."""
    if settings.get("lora_syntax_format") == "full":
        return []
    groups = [rows for rows in _groups(connection, library, settings, "m.s_file") if len({os.path.dirname(row["file_path"]).casefold() for row in rows}) > 1]
    groups.sort(key=lambda rows: (natural_key(rows[0]["stem"]), rows[0]["path_lower"]))
    return groups


def find_filename_conflicts(connection: sqlite3.Connection, library: str, settings: dict, unreachable: set[str]) -> list[dict]:
    return [{"filename": rows[0]["stem"], "models": [build_item(row, unreachable, row["versions"]) for row in rows]}
            for rows in filename_conflict_groups(connection, library, settings)]
