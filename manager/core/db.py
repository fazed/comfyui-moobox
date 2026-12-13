"""SQLite cache of the library. No ComfyUI imports; every call is blocking, so callers use worker threads."""
from __future__ import annotations

import hashlib
import os
import sqlite3

from .packstore import save_pack

SCHEMA_VERSION = 5

COLUMNS = (
    "library", "file_path", "root", "folder", "stem", "ext", "size", "mtime_ns", "sub_type", "sub_lower", "model_name", "base_model", "base_lower",
    "key_model", "key_file", "key_folder", "key_base", "letter_model", "letter_file", "sha256", "hash_status", "preview_path", "preview_mtime_ns",
    "nsfw", "favorite", "exclude", "skip_refresh", "civ_id", "civ_model_id", "published", "creator", "allow_no_credit", "sells", "meta_source",
    "has_source", "has_trigger", "sc_size", "sc_mtime_ns", "path_lower", "rel_lower", "key_rel", "s_file", "s_model", "s_tags", "s_creator",
    "s_trigger", "item", "last_checked", "from_civ", "civ_deleted", "autov3",
)

MODEL_TABLES = """
CREATE TABLE models (
    id INTEGER PRIMARY KEY,
    library TEXT NOT NULL, file_path TEXT NOT NULL, root TEXT NOT NULL, folder TEXT NOT NULL, stem TEXT NOT NULL, ext TEXT NOT NULL,
    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, sub_type TEXT NOT NULL, sub_lower TEXT NOT NULL,
    model_name TEXT NOT NULL, base_model TEXT NOT NULL, base_lower TEXT NOT NULL,
    key_model TEXT NOT NULL, key_file TEXT NOT NULL, key_folder TEXT NOT NULL, key_base TEXT NOT NULL,
    letter_model TEXT NOT NULL, letter_file TEXT NOT NULL, sha256 TEXT NOT NULL, hash_status TEXT NOT NULL,
    preview_path TEXT NOT NULL, preview_mtime_ns INTEGER NOT NULL, nsfw INTEGER NOT NULL,
    favorite INTEGER NOT NULL, exclude INTEGER NOT NULL, skip_refresh INTEGER NOT NULL,
    civ_id INTEGER, civ_model_id INTEGER, published TEXT, creator TEXT NOT NULL, allow_no_credit INTEGER, sells INTEGER NOT NULL,
    meta_source TEXT NOT NULL, has_source INTEGER NOT NULL, has_trigger INTEGER NOT NULL,
    sc_size INTEGER NOT NULL, sc_mtime_ns INTEGER NOT NULL, path_lower TEXT NOT NULL, rel_lower TEXT NOT NULL, key_rel TEXT NOT NULL,
    s_file TEXT NOT NULL, s_model TEXT NOT NULL, s_tags TEXT NOT NULL, s_creator TEXT NOT NULL, s_trigger TEXT NOT NULL,
    item TEXT NOT NULL, last_checked REAL, from_civ INTEGER NOT NULL DEFAULT 0, civ_deleted INTEGER NOT NULL DEFAULT 0, autov3 TEXT NOT NULL DEFAULT '',
    UNIQUE (library, file_path)
);
CREATE INDEX models_dir ON models (library, root, folder);
CREATE INDEX models_folder ON models (library, folder);
CREATE INDEX models_key_model ON models (library, key_model);
CREATE INDEX models_key_file ON models (library, key_file);
CREATE INDEX models_mtime ON models (library, mtime_ns);
CREATE INDEX models_size ON models (library, size);
CREATE INDEX models_civ_model ON models (library, civ_model_id);
CREATE INDEX models_preview ON models (preview_path);
CREATE INDEX models_sha ON models (library, exclude, sha256);
CREATE INDEX models_stem ON models (library, exclude, s_file);
CREATE INDEX models_civ_any ON models (civ_model_id);
CREATE INDEX models_autov3 ON models (library, autov3);
CREATE INDEX models_listed ON models (library, exclude, folder);
CREATE TABLE tags (model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE, tag TEXT NOT NULL);
CREATE INDEX tags_tag ON tags (tag, model_id);
CREATE INDEX tags_model ON tags (model_id);
"""

UPGRADE_1_TO_2 = """
CREATE INDEX IF NOT EXISTS models_sha ON models (library, exclude, sha256);
CREATE INDEX IF NOT EXISTS models_stem ON models (library, exclude, s_file);
CREATE INDEX IF NOT EXISTS models_civ_any ON models (civ_model_id);
CREATE INDEX IF NOT EXISTS models_listed ON models (library, exclude, folder);
"""

NEW_COLUMNS = (("last_checked", "REAL"), ("from_civ", "INTEGER NOT NULL DEFAULT 0"), ("civ_deleted", "INTEGER NOT NULL DEFAULT 0"), ("autov3", "TEXT NOT NULL DEFAULT ''"))


def add_sync_columns(connection) -> None:
    """Schema 3: the columns bulk fetch queries; safe to run on a database that has them."""
    present = {row[1] for row in connection.execute("PRAGMA table_info(models)")}
    for name, kind in NEW_COLUMNS:
        if name not in present:
            connection.execute(f"ALTER TABLE models ADD COLUMN {name} {kind}")
    connection.execute("CREATE INDEX IF NOT EXISTS models_autov3 ON models (library, autov3)")

DOWNLOAD_COLUMNS = (("source_params", "TEXT"), ("replace_targets", "TEXT"), ("replace_status", "TEXT"), ("engine", "TEXT"), ("control_path", "TEXT"))
QUEUE_COLUMNS = (("aria2_completed", "INTEGER NOT NULL DEFAULT 0"),)


def add_download_columns(connection) -> None:
    """The columns of an existing download table; safe to run on a table that has them."""
    for table, columns in (("dl_queue", DOWNLOAD_COLUMNS + QUEUE_COLUMNS), ("dl_history", DOWNLOAD_COLUMNS)):
        present = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns:
            if name not in present:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


STACK_COLUMNS = (("pinned", "INTEGER NOT NULL DEFAULT 0"), ("tags", "TEXT NOT NULL DEFAULT '[]'"), ("last_used", "REAL"))


def add_stack_columns(connection) -> None:
    """Pin, tags and last use of the preset stacks; safe to run on a table that has them. Older rows read as not pinned, no tags, never used."""
    present = {row[1] for row in connection.execute("PRAGMA table_info(lora_stacks)")}
    for name, kind in STACK_COLUMNS:
        if name not in present:
            connection.execute(f"ALTER TABLE lora_stacks ADD COLUMN {name} {kind}")


STATIC_TABLES = """
CREATE TABLE IF NOT EXISTS hashes (path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage (library TEXT NOT NULL, sha256 TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0, last_used TEXT, last_sent REAL, PRIMARY KEY (library, sha256));
CREATE TABLE IF NOT EXISTS usage_days (library TEXT NOT NULL, sha256 TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (library, sha256, day));
CREATE INDEX IF NOT EXISTS usage_days_day ON usage_days (day);
CREATE TABLE IF NOT EXISTS usage_runs (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL UNIQUE, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usage_pending (library TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (library, path, day));
CREATE TABLE IF NOT EXISTS example_failures (sha256 TEXT NOT NULL, idx INTEGER NOT NULL, url TEXT NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (sha256, idx));
CREATE TABLE IF NOT EXISTS library_state (library TEXT PRIMARY KEY, scanned_at REAL, roots TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS oplog (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, op TEXT NOT NULL, model_type TEXT, summary TEXT NOT NULL, items TEXT NOT NULL, truncated INTEGER NOT NULL DEFAULT 0, undo TEXT);
CREATE TABLE IF NOT EXISTS misses (sha256 TEXT PRIMARY KEY, checked_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tag_notes (name TEXT PRIMARY KEY, favorite INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', aliases TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY, json_path TEXT NOT NULL, folder TEXT NOT NULL, title TEXT NOT NULL, key_title TEXT NOT NULL, created REAL NOT NULL, modified REAL NOT NULL,
    base_model TEXT NOT NULL, base_lower TEXT NOT NULL, favorite INTEGER NOT NULL, nsfw INTEGER NOT NULL, lora_count INTEGER NOT NULL, fingerprint TEXT NOT NULL,
    has_workflow INTEGER NOT NULL, media_path TEXT NOT NULL, media_size INTEGER NOT NULL, media_mtime_ns INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
    json_size INTEGER NOT NULL, json_mtime_ns INTEGER NOT NULL, s_title TEXT NOT NULL, s_tags TEXT NOT NULL, s_lora TEXT NOT NULL, s_model TEXT NOT NULL, s_prompt TEXT NOT NULL,
    record TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recipes_folder ON recipes (folder);
CREATE INDEX IF NOT EXISTS recipes_created ON recipes (created, id);
CREATE TABLE IF NOT EXISTS recipe_tags (id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE, tag TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recipe_tags_tag ON recipe_tags (tag, id);
CREATE TABLE IF NOT EXISTS recipe_opened (id TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS remote_models (model_id INTEGER PRIMARY KEY, name TEXT, type TEXT, status TEXT NOT NULL, checked_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS remote_versions (
    model_id INTEGER NOT NULL, version_id INTEGER NOT NULL, position INTEGER NOT NULL, name TEXT, base_model TEXT, released_at REAL, file_count INTEGER, size_bytes INTEGER,
    usage_control TEXT, availability TEXT, early_access_ends_at REAL, paid_access TEXT, preview_url TEXT, thumbnail_url TEXT, description TEXT, files TEXT, PRIMARY KEY (model_id, version_id));
CREATE INDEX IF NOT EXISTS remote_versions_model ON remote_versions (model_id);
CREATE TABLE IF NOT EXISTS ignored_models (model_id INTEGER PRIMARY KEY, checked_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ignored_versions (model_id INTEGER NOT NULL, version_id INTEGER NOT NULL, checked_at REAL NOT NULL, PRIMARY KEY (model_id, version_id));
CREATE TABLE IF NOT EXISTS update_flags (library TEXT NOT NULL, file_path TEXT NOT NULL, PRIMARY KEY (library, file_path));
CREATE TABLE IF NOT EXISTS dl_queue (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, download_id TEXT NOT NULL UNIQUE, model_id INTEGER, version_id INTEGER,
    model_name TEXT NOT NULL DEFAULT '', version_name TEXT NOT NULL DEFAULT '', thumbnail_url TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'civitai',
    file_params TEXT, destination TEXT, status TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0, bytes_downloaded INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER,
    error TEXT, file_path TEXT, part_path TEXT, etag TEXT, cooldowns INTEGER NOT NULL DEFAULT 0, retried INTEGER NOT NULL DEFAULT 0, added_at REAL NOT NULL, started_at REAL,
    source_params TEXT, replace_targets TEXT, replace_status TEXT, engine TEXT, control_path TEXT, aria2_completed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS dl_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, download_id TEXT NOT NULL UNIQUE, model_id INTEGER, version_id INTEGER,
    model_name TEXT NOT NULL DEFAULT '', version_name TEXT NOT NULL DEFAULT '', thumbnail_url TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'civitai',
    file_params TEXT, destination TEXT, status TEXT NOT NULL, error TEXT, error_code TEXT, file_path TEXT, bytes_downloaded INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER,
    progress REAL NOT NULL DEFAULT 0, added_at REAL NOT NULL, started_at REAL, completed_at REAL NOT NULL, is_already_exists INTEGER NOT NULL DEFAULT 0, part_path TEXT, etag TEXT,
    source_params TEXT, replace_targets TEXT, replace_status TEXT, engine TEXT, control_path TEXT);
CREATE INDEX IF NOT EXISTS dl_history_completed ON dl_history (completed_at, id);
CREATE INDEX IF NOT EXISTS dl_history_status ON dl_history (status);
CREATE TABLE IF NOT EXISTS dl_versions (model_id INTEGER NOT NULL, version_id INTEGER NOT NULL, first_at REAL NOT NULL, last_at REAL NOT NULL, PRIMARY KEY (model_id, version_id));
CREATE INDEX IF NOT EXISTS dl_versions_version ON dl_versions (version_id);
CREATE TABLE IF NOT EXISTS wc_keys (
    model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE, source_key TEXT NOT NULL, source_path TEXT NOT NULL, value_count INTEGER NOT NULL,
    problem TEXT, effective_key TEXT NOT NULL, PRIMARY KEY (model_id, source_key));
CREATE INDEX IF NOT EXISTS wc_keys_effective ON wc_keys (effective_key);
CREATE TABLE IF NOT EXISTS wc_values (
    model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE, source_key TEXT NOT NULL, position INTEGER NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (model_id, source_key, position));
CREATE TABLE IF NOT EXISTS wc_activation (path_key TEXT PRIMARY KEY, active INTEGER NOT NULL, namespace TEXT NOT NULL, aliases TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS wc_activation_active ON wc_activation (active);
CREATE TABLE IF NOT EXISTS lora_stacks (id TEXT PRIMARY KEY, name TEXT NOT NULL, key_name TEXT NOT NULL UNIQUE, created REAL NOT NULL, modified REAL NOT NULL, revision INTEGER NOT NULL, entries TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0, tags TEXT NOT NULL DEFAULT '[]', last_used REAL);
INSERT OR IGNORE INTO kv (key, value) VALUES ('wildcards_revision', '0');
"""

# Every written or removed wildcard row raises the active revision; created after the model tables exist.
PACK_TRIGGERS = "".join(
    f"CREATE TRIGGER IF NOT EXISTS wc_revision_{event.lower()} AFTER {event} ON models WHEN {row}.library = 'wildcards' "
    "BEGIN UPDATE kv SET value = CAST(value AS INTEGER) + 1 WHERE key = 'wildcards_revision'; END;\n"
    for event, row in (("INSERT", "new"), ("UPDATE", "new"), ("DELETE", "old")))


def _random_order(seed: str, path: str) -> str:
    return hashlib.sha256(f"{seed}\0{path}".encode()).hexdigest()


class Database:
    def __init__(self, path: str):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA mmap_size = 268435456")
        connection.create_function("lm_random", 2, _random_order, deterministic=True)
        return connection

    def init(self) -> bool:
        """Create the file and the tables. Answers True when an older database was upgraded in place, which asks for one full rescan
        so that every row is derived again with the current rules; a database of an unknown version is recreated and must be scanned again."""
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        connection = self.connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.executescript(STATIC_TABLES)
            add_download_columns(connection)
            add_stack_columns(connection)
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            upgraded = False
            if version == 1:
                connection.executescript(UPGRADE_1_TO_2)
                add_sync_columns(connection)
                upgraded = True
            elif version in (2, 3, 4):
                add_sync_columns(connection)
                upgraded = True
            elif version != SCHEMA_VERSION:
                connection.executescript("DROP TABLE IF EXISTS tags; DROP TABLE IF EXISTS models;")
                connection.executescript(MODEL_TABLES)
                connection.execute("UPDATE library_state SET scanned_at = NULL")
            connection.executescript(PACK_TRIGGERS)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            connection.commit()
            return upgraded
        finally:
            connection.close()

    def load_state(self) -> tuple[str, dict[str, float | None]]:
        connection = self.connect()
        try:
            row = connection.execute("SELECT value FROM kv WHERE key = 'first_run'").fetchone()
            scanned = {row["library"]: row["scanned_at"] for row in connection.execute("SELECT library, scanned_at FROM library_state")}
            return (row["value"] if row else "pending"), scanned
        finally:
            connection.close()

    def set_first_run(self, value: str) -> None:
        connection = self.connect()
        try:
            connection.execute("INSERT INTO kv (key, value) VALUES ('first_run', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (value,))
            connection.commit()
        finally:
            connection.close()

    def set_scanned(self, library: str, scanned_at: float, roots: str) -> None:
        connection = self.connect()
        try:
            connection.execute("INSERT INTO library_state (library, scanned_at, roots) VALUES (?, ?, ?) ON CONFLICT(library) DO UPDATE SET scanned_at = excluded.scanned_at, roots = excluded.roots", (library, scanned_at, roots))
            connection.commit()
        finally:
            connection.close()


UPSERT = (
    f"INSERT INTO models ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))}) "
    f"ON CONFLICT(library, file_path) DO UPDATE SET {', '.join(f'{name} = excluded.{name}' for name in COLUMNS if name not in ('library', 'file_path'))} "
    "RETURNING id"
)


def save_model(connection: sqlite3.Connection, row: dict) -> None:
    model_id = connection.execute(UPSERT, [row[name] for name in COLUMNS]).fetchone()[0]
    connection.execute("DELETE FROM tags WHERE model_id = ?", (model_id,))
    connection.executemany("INSERT INTO tags (model_id, tag) VALUES (?, ?)", [(model_id, tag) for tag in set(row["tag_list"])])
    if "pack" in row:
        save_pack(connection, model_id, row["file_path"], row["pack"])
