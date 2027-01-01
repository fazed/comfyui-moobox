"""The tag catalog of the Tag Explorer: the two pinned Danbooru datasets, the build of `tags/catalog.sqlite` from them, the search by name
and description, and the user's own tag notes in manager.db. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .service import LibraryService
from .sidecar import DetailError

if TYPE_CHECKING:
    from .download import DownloadService

# The layout of catalog.sqlite; a file with another number is not read and the next build replaces it.
FORMAT = 1
NAME = "catalog.sqlite"
CATEGORIES = ("general", "character", "copyright", "artist", "meta")
MIN_POSTS = 50
SLOT = re.compile(r"[a-z]+(:[a-z]+)?")
# The taxonomy groups in the order the pages list them, with their labels; a slot word not named here is shown capitalized.
SLOT_GROUPS = {"appearance": "Appearance", "clothing": "Clothing", "pose": "Pose", "equipment": "Objects", "creature": "Creatures", "scenery": "Scenery", "other": "Other"}
SLOT_NAMES = {"accents": "Accessories", "anatomy": "Body", "demographics": "People", "physiological": "Body states", "kinetic": "Movement", "handheld": "Held items",
              "weapon": "Weapons", "animal": "Animals", "unclassified": "Unsorted"}
EXAMPLES = 3
DESCRIPTION_CAP = 600
SUMMARY_CAP = 240
BEST = 60
CANDIDATES = 300
MAX_LIMIT = 200
MAX_SUGGESTIONS = 50
MAX_NOTE = 2000
MAX_WORDS = 500
MAX_NAME = 200
MARGIN = 1 << 30
BLOCK = 1 << 20
ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
# The name of an FTS5 column weighs more than its aliases, the wiki's other names and the description.
WEIGHTS = "10.0, 6.0, 3.0, 1.0"
WORD = re.compile(r"[\w'^:-]+")
# Words of a description that say nothing about the tag; a query of only these words keeps them.
STOP = frozenset("""a an the of to in on at by for with from up down into over under and or but is are be been being it its this that these those as than then so
very too can will just one's oneself someone something their them they he she his her him while when like character characters picture image person showing shown""".split())


@dataclass(frozen=True)
class Source:
    key: str
    repo: str
    revision: str
    file: str
    sha256: str
    license: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/datasets/{self.repo}/resolve/{self.revision}/{self.file}"


# A new dataset version is a new revision and checksum here; nothing is looked up at run time.
SOURCES = (
    Source("wiki", "kierarkia/danbooru-wiki-2026", "b23a4a14e77b7c3bd6742e6973d2e3948b5b046d", "danbooru_wiki_dataset_2026-04-28.jsonl",
           "a68a0da07dd233dafd3fe449af40a8687b1b8eb9cecfa912d10da78d31b3fb10", "WTFPL"),
    Source("taxonomy", "Mexes/danbooru-tag-taxonomy", "60652e06f1b50af7ab3ab0f13c63e7082fdfd9e3", "tags.csv",
           "48400396ff964ae13f427d2ba290601f619986960ed2504966de37b8d5f128f1", "CC BY 4.0"),
)

SCHEMA = f"""
PRAGMA user_version = {FORMAT};
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, category TEXT NOT NULL, post_count INTEGER NOT NULL, pop REAL NOT NULL, slot TEXT,
    aliases TEXT NOT NULL, other_names TEXT NOT NULL, summary TEXT NOT NULL, description TEXT NOT NULL);
CREATE VIRTUAL TABLE tag_fts USING fts5(name, aliases, other_names, description, content='', tokenize='porter unicode61 remove_diacritics 2');
"""
INDEX = "CREATE INDEX tags_popular ON tags (category, post_count DESC)"
COLUMNS = "name, category, post_count, slot, summary"


def invalid(message: str, code: str = "invalid_parameter", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


# ---------------------------------------------------------------------- DText, the markup of the Danbooru wiki

HEADING = re.compile(r"^h[1-6]\.\s*", re.M)
REFERENCE = re.compile(r"!?\b(post|topic|pool|comment|forum|user|note|artist|wiki|asset|media|favgroup|commentary|set|issue|pixiv|seiga|nijie|yfrog|mod action|ban|feedback|appeal|flag)"
                       r"\s*#\d+(/p\d+)?(:[^\n]*)?", re.I)
LABELLED = re.compile(r"\[\[([^\]|]+)\|([^\]]*)\]\]")
LINK = re.compile(r"\[\[([^\]]+)\]\]")
SEARCH = re.compile(r"\{\{([^}]*)\}\}")
QUOTED_URL = re.compile(r'"([^"]+)":(\[[^\]]+\]|\S+)')
URL_TAG = re.compile(r"\[url(?:=[^\]]*)?\](.*?)\[/url\]", re.I | re.S)
BARE_URL = re.compile(r"<?https?://\S+>?")
BLOCKS = re.compile(r"\[(code|nodtext)\].*?\[/\1\]", re.I | re.S)
MARKUP = re.compile(r"\[/?(b|i|u|s|tn|spoiler|quote|expand|table|thead|tbody|tr|td|th|br|hr|col|colgroup|center|sup|sub)(=[^\]]*)?\]|</?(b|i|u|s|spoiler|code|tn|br)>", re.I)
BULLET = re.compile(r"^\s*\*+\s*", re.M)
DANGLING = re.compile(r",?\s*(such )?as (seen )?in\s*(?=\.)")
QUALIFIER = re.compile(r"\s*\([^)]*\)$")
# A sentence that starts like this is about tagging, not about what the tag shows; the summary stops before it.
ASIDE = re.compile(r"(see|use|not to be confused|for the|compare|contrast|do not|don't|this tag|this is)\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")


def linked(match: re.Match) -> str:
    """The text a wiki link shows: its label, or the page name without underscores; `[[poster (object)|]]` shows "poster"."""
    target = match[1].split("#")[0].replace("_", " ")
    if match.lastindex == 1:
        return target
    return match[2] or QUALIFIER.sub("", target)


def plain(body: str) -> str:
    text = BLOCKS.sub(" ", body.replace("\r\n", "\n"))
    text = QUOTED_URL.sub(r"\1", URL_TAG.sub(r"\1", text))
    text = LINK.sub(linked, LABELLED.sub(linked, text))
    text = SEARCH.sub(lambda match: match[1].replace("_", " "), text)
    text = BARE_URL.sub(" ", DANGLING.sub("", REFERENCE.sub("", text)))
    text = HEADING.sub("", BULLET.sub("", MARKUP.sub("", text)))
    text = re.sub(r" +([,.;:!?)])", r"\1", re.sub(r"\(\s*\)", "", re.sub(r"[ \t]+", " ", text)))
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def lead(body: str) -> str:
    """The text before the first heading: the part of a wiki page that describes the tag. The lists under the headings name its neighbours."""
    body = body.replace("\r\n", "\n")
    first = re.search(r"^h[1-6]\.", body, re.M)
    return plain(body[:first.start()] if first else body)


def summary(text: str) -> str:
    """The first sentence, and the next ones while the text is shorter than 80 characters."""
    out = ""
    for sentence in SENTENCE.split(" ".join(text.split())):
        if out and (ASIDE.match(sentence) or len(out) + len(sentence) + 1 > SUMMARY_CAP):
            break
        out = f"{out} {sentence}".strip()
        if len(out) >= 80:
            break
    return out if len(out) <= SUMMARY_CAP else out[:SUMMARY_CAP - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------------- the build

def tag_name(text: str) -> str:
    return "_".join(text.strip().lower().split())


def bad_source(source: str, line: int, reason: str) -> DetailError:
    return DetailError("invalid_source", f"The {source} file is not the expected dataset (row {line}: {reason}).", 502)


def read_taxonomy(path: str) -> dict[str, tuple[str, int, list[str], str]]:
    """Tag name to (category, post count, aliases, slot)."""
    found = {}
    with open(path, encoding="utf-8", newline="") as file:
        for line, row in enumerate(csv.DictReader(file), 2):
            try:
                name, category, posts = tag_name(row["tag"]), row["danbooru_category"], int(row["post_count"] or 0)
                aliases, slot = row["aliases"], row["slot"]
            except (KeyError, TypeError, ValueError, AttributeError):
                raise bad_source("taxonomy", line, "a column is missing or the post count is not a number") from None
            if not name or category not in CATEGORIES or posts < 0:
                raise bad_source("taxonomy", line, "the tag, its category or its post count is not valid")
            found[name] = (category, posts, [alias for alias in (tag_name(part) for part in aliases.split(",")) if alias and alias != name], slot or None)
    return found


def records(wiki_path: str, taxonomy: dict):
    """Every tag once: the wiki pages merged with their taxonomy row, then the taxonomy tags without a page."""
    seen = set()
    with open(wiki_path, encoding="utf-8") as file:
        for line, text in enumerate(file, 1):
            try:
                row = json.loads(text)
                name, category, body = tag_name(row["title"]), row["category_name"].lower(), row["body"] or ""
                posts, others = row["post_count"] or 0, [other for other in row["other_names"] or [] if other]
                valid = isinstance(body, str) and isinstance(posts, int) and posts >= 0 and all(isinstance(other, str) for other in others)
            except (ValueError, KeyError, TypeError, AttributeError):
                raise bad_source("wiki", line, "the row is not a wiki page") from None
            if not valid or not name:
                raise bad_source("wiki", line, "a field has the wrong type")
            # Tag groups and help pages are no tags.
            if category not in CATEGORIES or name in seen:
                continue
            seen.add(name)
            _, listed, aliases, slot = taxonomy.get(name, (category, 0, [], None))
            yield name, category, max(posts, listed), slot, aliases, others, lead(body)
    for name, (category, posts, aliases, slot) in taxonomy.items():
        if name not in seen:
            yield name, category, posts, slot, aliases, [], ""


def build(wiki_path: str, taxonomy_path: str, out_path: str, sources: tuple[Source, ...]) -> None:
    """Write a complete catalog to `out_path`. A tag is in it with its description or not at all: bm25 compares a description with the average one,
    so rows without one would make every real description look long. Blocking."""
    started = time.monotonic()
    taxonomy = read_taxonomy(taxonomy_path)
    discard(out_path)
    connection = sqlite3.connect(out_path)
    try:
        connection.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;" + SCHEMA)
        count = 0
        for name, category, posts, slot, aliases, others, text in records(wiki_path, taxonomy):
            if posts < MIN_POSTS and not (text and category in ("general", "meta")):
                continue
            count += 1
            description = text[:DESCRIPTION_CAP]
            connection.execute("INSERT INTO tags VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (count, name, category, posts, math.log1p(posts), slot, "\n".join(aliases), "\n".join(others), summary(text), description))
            connection.execute("INSERT INTO tag_fts (rowid, name, aliases, other_names, description) VALUES (?, ?, ?, ?, ?)",
                               (count, name.replace("_", " "), " ".join(aliases).replace("_", " "), " ".join(others), description))
        connection.execute("INSERT INTO tag_fts (tag_fts) VALUES ('optimize')")
        connection.execute(INDEX)
        general, described = connection.execute("SELECT count(*), sum(description != '') FROM tags WHERE category = 'general'").fetchone()
        meta = {"built_at": time.time(), "build_seconds": round(time.monotonic() - started, 1), "tag_count": count, "general_count": general, "general_described": described or 0,
                "described_count": connection.execute("SELECT count(*) FROM tags WHERE description != ''").fetchone()[0],
                **{f"{source.key}_revision": source.revision for source in sources}}
        connection.executemany("INSERT INTO meta VALUES (?, ?)", [(key, json.dumps(value)) for key, value in meta.items()])
        connection.commit()
    finally:
        connection.close()


def discard(*paths: str) -> None:
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def checksum(path: str) -> str | None:
    """The SHA-256 of a file, None without one. Blocking."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as file:
            while block := file.read(BLOCK):
                digest.update(block)
    except FileNotFoundError:
        return None
    return digest.hexdigest()


# ---------------------------------------------------------------------- search

def words_of(query: str) -> list[str]:
    found = list(dict.fromkeys(word.strip("'") for word in WORD.findall(query.lower())))
    found = [word for word in found if word]
    return [word for word in found if word not in STOP] or found


def quoted(word: str) -> str:
    return '"' + word.replace('"', '""') + '"'


def match_terms(connection: sqlite3.Connection, words: list[str]) -> list[str]:
    terms = [quoted(word) for word in words]
    # A last word that matches nothing is still being typed: it then matches as the start of a word.
    if not connection.execute("SELECT 1 FROM tag_fts WHERE tag_fts MATCH ? LIMIT 1", (terms[-1],)).fetchone():
        terms[-1] += "*"
    return terms


def ranked(connection: sqlite3.Connection, query: str, category: str, own: dict[str, set[str]], floor: int = 0, slot: str = "") -> list[int]:
    """The ids of the tags that match the query, best first. Any word may match; the 300 best by bm25 and post count are then ordered by the share of
    the query words they hold, which is what brings the tag that matches the whole description above a popular tag that matches one word.
    `own` maps a tag name to the user's own search words for it. General tags with fewer posts than `floor` are left out, except the tag whose name is the query."""
    words = words_of(query)
    if not words:
        return []
    scope, values = within(category, floor, "t.", slot)
    terms = match_terms(connection, words)
    rows = connection.execute(f"SELECT t.id, bm25(tag_fts, {WEIGHTS}) AS score, t.pop FROM tag_fts JOIN tags t ON t.id = tag_fts.rowid "
                              f"WHERE tag_fts MATCH ?{scope} ORDER BY score - t.pop LIMIT {CANDIDATES}", (" OR ".join(terms), *values)).fetchall()
    best = min((row[1] for row in rows), default=-1.0)
    found = {row[0]: [0.0, row[1] / best, row[2]] for row in rows}
    ids = ",".join(map(str, found))
    for term in terms:
        for (rowid,) in connection.execute(f"SELECT rowid FROM tag_fts WHERE tag_fts MATCH ? AND rowid IN ({ids})", (term,)):
            found[rowid][0] += 1
    for name, terms in own.items():
        share = sum(word in terms for word in words)
        row = connection.execute(f"SELECT id, pop FROM tags t WHERE name = ?{scope}", (name, *values)).fetchone() if share else None
        if row:
            entry = found.setdefault(row[0], [0.0, 1.0, row[1]])
            entry[0] = max(entry[0], share)
    order = sorted(found, key=lambda rowid: -(3 * found[rowid][0] / len(words) + found[rowid][1] + 0.2 * found[rowid][2]))
    exact = connection.execute("SELECT id FROM tags WHERE name = ?", (tag_name(query),)).fetchone()
    if exact:
        order = [exact[0], *(rowid for rowid in order if rowid != exact[0])]
    return order


def slot_labels(slot: str) -> tuple[str, str]:
    """The labels of a slot's group and of the slot itself: `clothing:accents` is ("Clothing", "Accessories")."""
    group, _, name = slot.partition(":")
    return SLOT_GROUPS.get(group, group.capitalize()), SLOT_NAMES.get(name, name.capitalize())


def slot_label(slot: str | None) -> str | None:
    return " · ".join(slot_labels(slot)) if slot else None


def slot_order(slot: str) -> tuple:
    group, _, name = slot.partition(":")
    return (list(SLOT_GROUPS).index(group) if group in SLOT_GROUPS else len(SLOT_GROUPS), name == "unclassified", slot)


def favourite_rows(connection: sqlite3.Connection, notes: dict[str, dict], text: str, category: str, slot: str = "") -> list:
    """The user's favourites of a category and slot whose name, summary or own search words hold every word of `text`, most posts first."""
    scope, values = within(category, 0, slot=slot)
    names = [name for name, note in notes.items() if note["favorite"]]
    rows = connection.execute(f"SELECT {COLUMNS} FROM tags WHERE name IN ({','.join('?' * len(names))}){scope} ORDER BY post_count DESC", (*names, *values)).fetchall()
    wanted = terms_of(text)
    return [row for row in rows if wanted <= terms_of(f"{row[0]} {row[4]} {notes[row[0]]['aliases']}")]


def completions(connection: sqlite3.Connection, query: str, category: str, own: dict[str, list[str]], limit: int) -> list[dict]:
    """The tags for a half-typed tag, by the rules of `searchTags` in web/tags.js: names and aliases that start with it, then names that hold it, each by post count.
    `own` maps a tag name to the user's own search words for it, which count as aliases. `instr` and `substr` take the text as it is, without wildcards."""
    text = re.sub(r"\\([()])", r"\1", query.lstrip().lower().replace(" ", "_"))
    if not text:
        return []
    mine = {name: word for name, words in own.items() for word in reversed(words) if word.startswith(text)}
    scope, values = within(category, 0)
    columns = "SELECT name, category, post_count, aliases FROM tags WHERE"
    # The names are found in their index and the aliases by reading every row; the tags that only hold the text are looked up when there is room left.
    rows = connection.execute(f"{columns} id IN (SELECT id FROM tags WHERE name >= ? AND name < ? UNION SELECT id FROM tags WHERE aliases != '' AND instr(char(10) || aliases, char(10) || ?) "
                              f"UNION SELECT id FROM tags WHERE name IN ({','.join('?' * len(mine))})){scope} ORDER BY post_count DESC LIMIT ?",
                              (text, text + chr(0x10FFFF), text, *mine, *values, limit)).fetchall()
    if len(rows) < limit:
        found = {row[0] for row in rows}
        held = connection.execute(f"{columns} id IN (SELECT id FROM tags WHERE instr(name, ?)){scope} ORDER BY post_count DESC LIMIT ?", (text, *values, limit)).fetchall()
        rows += [row for row in held if row[0] not in found][:limit - len(rows)]

    def alias(name: str, aliases: str) -> str | None:
        return None if name.startswith(text) else next((alias for alias in aliases.split("\n") if alias.startswith(text)), mine.get(name))
    return [{"name": name, "category": kind, "postCount": posts, "alias": alias(name, aliases)} for name, kind, posts, aliases in rows]


def own_words(notes: dict[str, dict]) -> dict[str, set[str]]:
    return {name: terms_of(note["aliases"]) for name, note in notes.items() if note["aliases"]}


def within(category: str, floor: int, prefix: str = "", slot: str = "") -> tuple[str, tuple]:
    """The SQL condition and its values for a category, a taxonomy slot (`pose` or `pose:expression`) and a least post count. The post count says little about a character or an artist, so it limits general tags only."""
    scope, values = ("", ()) if category == "all" else (f" AND {prefix}category = ?", (category,))
    if slot:
        scope += f" AND ({prefix}slot = ? OR substr({prefix}slot, 1, ?) = ?)"
        values += (slot, len(slot) + 1, f"{slot}:")
    return (f"{scope} AND ({prefix}category != 'general' OR {prefix}post_count >= ?)", (*values, floor)) if floor else (scope, values)


def number(query, key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(query.get(key, default))
    except ValueError:
        raise invalid(f"{key} must be a whole number.") from None
    if not low <= value <= high:
        raise invalid(f"{key} must be between {low} and {high}.")
    return value


def terms_of(text: str) -> set[str]:
    return set(WORD.findall(text.lower().replace("_", " ")))


class TagCatalog:
    """`<user dir>/moobox/tags/`: the catalog file and the two downloaded sources. The catalog can be deleted and built again at any time;
    what the user wrote about a tag lives in the table tag_notes of manager.db."""

    def __init__(self, home: str, library: LibraryService, downloads: DownloadService):
        self.folder = os.path.join(home, "tags")
        self.path = os.path.join(self.folder, NAME)
        self.sources_dir = os.path.join(self.folder, "sources")
        # ComfyUI's own settings file: the two tag autocomplete options decide how a copied tag is written. Read, never written.
        self.comfy_settings = os.path.join(os.path.dirname(home), "default", "comfy.settings.json")
        self.library, self.downloads = library, downloads
        self.sources = SOURCES
        self.task: asyncio.Task | None = None
        self.stage: str | None = None
        self.lock = asyncio.Lock()

    # ------------------------------------------------------------------ the file

    def open(self) -> sqlite3.Connection:
        """A read-only connection to a catalog of this format. Blocking."""
        try:
            connection = sqlite3.connect(f"{Path(self.path).as_uri()}?mode=ro", uri=True)
            if connection.execute("PRAGMA user_version").fetchone()[0] == FORMAT:
                return connection
            connection.close()
        except sqlite3.Error:
            pass
        raise DetailError("no_catalog", "The tag catalog is not built yet. Open Tags in MooBox LM to download and build it.", 409)

    def facts(self) -> dict | None:
        """The meta table and the file size, None without a usable catalog. Blocking."""
        try:
            connection = self.open()
        except DetailError:
            return None
        try:
            return {**{key: json.loads(value) for key, value in connection.execute("SELECT key, value FROM meta")}, "size": os.path.getsize(self.path)}
        finally:
            connection.close()

    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def shutdown(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def status(self) -> dict:
        facts = await asyncio.to_thread(self.facts) or {}
        current = all(facts.get(f"{source.key}_revision") == source.revision for source in self.sources)
        state = "building" if self.running() else "missing" if not facts else "ready" if current else "outdated"
        return {"state": state, "stage": self.stage, "builtAt": facts.get("built_at"), "buildSeconds": facts.get("build_seconds"), "tagCount": facts.get("tag_count", 0),
                "generalCount": facts.get("general_count", 0), "generalDescribed": facts.get("general_described", 0), "describedCount": facts.get("described_count", 0),
                "sizeBytes": facts.get("size", 0), "path": self.path.replace("\\", "/"),
                "sources": [{"repo": source.repo, "revision": source.revision, "file": source.file, "license": source.license, "url": f"https://huggingface.co/datasets/{source.repo}"}
                            for source in self.sources]}

    # ------------------------------------------------------------------ download and build

    async def build(self, download_id) -> dict:
        """Fetch the sources that are not here yet, build the catalog and swap it in; a client that goes away does not stop it."""
        if not isinstance(download_id, str) or not ID_PATTERN.match(download_id):
            raise invalid("download_id must be 1 to 80 letters, digits, dots, underscores or hyphens.")
        if self.running():
            raise DetailError("busy", "The tag catalog is being built.", 409)
        self.task = asyncio.ensure_future(self.run(download_id))
        return await asyncio.shield(self.task)

    async def run(self, download_id: str) -> dict:
        live = self.downloads.track(download_id)
        status = "failed"
        try:
            try:
                await asyncio.to_thread(os.makedirs, self.sources_dir, exist_ok=True)
            except OSError:
                raise DetailError("storage_error", f"MooBox LM cannot write to {self.folder}.", 500) from None
            paths = []
            for source in self.sources:
                path = os.path.join(self.sources_dir, source.file)
                paths.append(path)
                if await asyncio.to_thread(checksum, path) == source.sha256:
                    continue
                live.stage = self.stage = source.key
                part = f"{path}.part"
                await self.downloads.fetch_plain(download_id, live, source.url, part, MARGIN)
                if await asyncio.to_thread(checksum, part) != source.sha256:
                    await asyncio.to_thread(discard, part)
                    raise DetailError("invalid_source", f"The downloaded file {source.file} is not the expected version of the dataset.", 502)
                await asyncio.to_thread(os.replace, part, path)
            live.stage = self.stage = "building"
            await asyncio.to_thread(self.install, *paths)
            status = "completed"
            return {"message": "Tag catalog built"}
        finally:
            self.stage = None
            self.downloads.untrack(download_id, status)

    def install(self, wiki_path: str, taxonomy_path: str) -> None:
        """Build beside the catalog and rename over it; a failed build leaves the catalog in use as it was. Blocking."""
        target = f"{self.path}.build"
        try:
            build(wiki_path, taxonomy_path, target, self.sources)
            os.replace(target, self.path)
        except OSError as error:
            raise DetailError("storage_error", f"MooBox LM cannot write to {self.folder}: {error.strerror or error}", 500) from None
        finally:
            discard(target)

    async def remove(self) -> dict:
        if self.running():
            raise DetailError("busy", "The tag catalog is being built.", 409)

        def delete() -> None:
            try:
                discard(self.path, *(os.path.join(self.sources_dir, name) for source in self.sources for name in (source.file, f"{source.file}.part", f"{source.file}.part.etag")))
            except OSError as error:
                raise DetailError("storage_error", f"The tag catalog could not be deleted: {error.strerror or error}", 500) from None
        await asyncio.to_thread(delete)
        return {"message": "Tag catalog removed"}

    # ------------------------------------------------------------------ search

    async def notes(self) -> dict[str, dict]:
        def work(connection):
            return {row["name"]: {"favorite": bool(row["favorite"]), "note": row["note"], "aliases": row["aliases"]} for row in connection.execute("SELECT * FROM tag_notes")}
        return await self.library.read(work)

    async def search(self, query) -> dict:
        """The tags for `q` (an empty one lists the most used tags), of one category or `all` and optionally one taxonomy `slot` group, by relevance, most posts (`popular`) or fewest posts (`rare`); `favorites=1` lists the user's favourites instead.
        `min_posts` hides the general tags a model has seen too rarely to know; favourites and the tag named by `q` show anyway."""
        text = query.get("q", "").strip()
        category, sort, favorites = query.get("category", "general"), query.get("sort", "relevance"), query.get("favorites") == "1"
        if category != "all" and category not in CATEGORIES:
            raise invalid(f"category must be all or one of {', '.join(CATEGORIES)}.")
        if sort not in ("relevance", "popular", "rare"):
            raise invalid("sort must be relevance, popular or rare.")
        slot = query.get("slot", "")
        if slot and not SLOT.fullmatch(slot):
            raise invalid("slot must be a group such as pose or a slot such as pose:expression.")
        limit, offset, floor = number(query, "limit", 50, 1, MAX_LIMIT), number(query, "offset", 0, 0, 1 << 31), number(query, "min_posts", 0, 0, 1 << 31)
        notes = await self.notes()

        def work() -> dict:
            connection = self.open()
            try:
                if favorites:
                    rows = favourite_rows(connection, notes, text, category, slot)
                    page, more = rows[offset:offset + limit], len(rows) > offset + limit
                elif not text:
                    scope, values = within(category, floor, slot=slot)
                    rows = connection.execute(f"SELECT {COLUMNS} FROM tags WHERE 1{scope} ORDER BY post_count {'ASC' if sort == 'rare' else 'DESC'} LIMIT ? OFFSET ?", (*values, limit + 1, offset)).fetchall()
                    page, more = rows[:limit], len(rows) > limit
                else:
                    ids = ranked(connection, text, category, own_words(notes), floor, slot)
                    rows = {row[0]: row[1:] for row in connection.execute(f"SELECT id, {COLUMNS} FROM tags WHERE id IN ({','.join(map(str, ids))})")}
                    if sort != "relevance":
                        # Only the best matches are ordered by posts: further down the words match ever more loosely.
                        ids = sorted(ids[:BEST], key=lambda rowid: rows[rowid][2], reverse=sort == "popular")
                    page, more = [rows[rowid] for rowid in ids[offset:offset + limit]], len(ids) > offset + limit
                blank = {"favorite": False, "note": "", "aliases": ""}
                return {"items": [{"name": row[0], "category": row[1], "postCount": row[2], "slot": row[3], "slotLabel": slot_label(row[3]), "summary": row[4], **notes.get(row[0], blank)} for row in page], "hasMore": more}
            finally:
                connection.close()
        return await asyncio.to_thread(work)

    async def suggest(self, query) -> dict:
        """The tags that complete `q`, of one category or `all`; `alias` is the other name that matched, None when the tag's own name did."""
        text, category, limit = query.get("q", ""), query.get("category", "all"), number(query, "limit", 10, 1, MAX_SUGGESTIONS)
        if category != "all" and category not in CATEGORIES:
            raise invalid(f"category must be all or one of {', '.join(CATEGORIES)}.")
        own = {name: [tag_name(word) for word in note["aliases"].split(",")] for name, note in (await self.notes()).items() if note["aliases"]}

        def work() -> dict:
            connection = self.open()
            try:
                return {"items": completions(connection, text, category, own, limit)}
            finally:
                connection.close()
        return await asyncio.to_thread(work)

    async def slots(self, query) -> dict:
        """The taxonomy slots (`group:subgroup`) of one category or `all`, in the order of `SLOT_GROUPS`, each with its labels, its most used tags as examples and
        the number of its tags that match a search with the same `q`, `min_posts` and `favorites`. `total` counts those tags over all slots and the tags without one.
        A search lists at most `limit` tags for a `q`, so a count stops there."""
        text, category, favorites = query.get("q", "").strip(), query.get("category", "all"), query.get("favorites") == "1"
        if category != "all" and category not in CATEGORIES:
            raise invalid(f"category must be all or one of {', '.join(CATEGORIES)}.")
        floor = number(query, "min_posts", 0, 0, 1 << 31)
        words = words_of(text)
        notes = await self.notes() if favorites else {}

        def work() -> dict:
            connection = self.open()
            try:
                scope, values = within(category, 0 if favorites else floor)
                found: dict[str, list] = {}
                for slot, name, count in connection.execute("SELECT slot, name, total FROM (SELECT slot, name, count(*) OVER (PARTITION BY slot) AS total, "
                                                            f"row_number() OVER (PARTITION BY slot ORDER BY post_count DESC) AS place FROM tags WHERE slot IS NOT NULL{scope}) "
                                                            f"WHERE place <= {EXAMPLES} ORDER BY place", values):
                    found.setdefault(slot, [count, []])[1].append(name)
                if favorites:
                    counts = Counter(row[3] for row in favourite_rows(connection, notes, text, category))
                elif words:
                    scope, values = within(category, floor, "t.")
                    counts = Counter({slot: min(count, CANDIDATES) for slot, count in connection.execute(
                        f"SELECT t.slot, count(*) FROM tag_fts JOIN tags t ON t.id = tag_fts.rowid WHERE tag_fts MATCH ?{scope} GROUP BY t.slot", (" OR ".join(match_terms(connection, words)), *values))})
                else:
                    counts = Counter({slot: entry[0] for slot, entry in found.items()})
                    counts[None] = connection.execute(f"SELECT count(*) FROM tags WHERE slot IS NULL{scope}", values).fetchone()[0]
            finally:
                connection.close()
            slots = [{"slot": slot, "groupLabel": slot_labels(slot)[0], "label": slot_labels(slot)[1], "count": counts[slot], "examples": found[slot][1]} for slot in sorted(found, key=slot_order)]
            limit = CANDIDATES if words and not favorites else None
            return {"slots": slots, "total": min(sum(counts.values()), limit or 1 << 31), "limit": limit}
        return await asyncio.to_thread(work)

    async def places(self, names: list[str]) -> dict[str, tuple[str, str | None]] | None:
        """Category and slot of the tags that are in the catalog, by name; None without a catalog."""
        def work() -> dict | None:
            try:
                connection = self.open()
            except DetailError:
                return None
            try:
                found = {}
                for start in range(0, len(names), 500):
                    page = names[start:start + 500]
                    found.update((name, (category, slot)) for name, category, slot in connection.execute(f"SELECT name, category, slot FROM tags WHERE name IN ({','.join('?' * len(page))})", page))
                return found
            finally:
                connection.close()
        return await asyncio.to_thread(work)

    async def detail(self, name) -> dict:
        if not isinstance(name, str) or not name:
            raise invalid("name is required.")
        notes = (await self.notes()).get(name, {"favorite": False, "note": "", "aliases": ""})

        def work() -> dict:
            connection = self.open()
            try:
                row = connection.execute(f"SELECT {COLUMNS}, description, aliases, other_names FROM tags WHERE name = ?", (name,)).fetchone()
            finally:
                connection.close()
            if row is None:
                raise DetailError("not_found", "Tag not found", 404)
            return {"tag": {"name": row[0], "category": row[1], "postCount": row[2], "slot": row[3], "slotLabel": slot_label(row[3]), "summary": row[4], "description": row[5],
                            "aliases": row[6].split("\n") if row[6] else [], "otherNames": row[7].split("\n") if row[7] else [],
                            "favorite": notes["favorite"], "note": notes["note"], "userAliases": notes["aliases"]}}
        return await asyncio.to_thread(work)

    # ------------------------------------------------------------------ the user's notes

    async def set_notes(self, body: dict) -> dict:
        """Change the favourite mark, the note or the own search words of one tag; a tag with none of them keeps no row."""
        name = body.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= MAX_NAME or name != tag_name(name):
            raise invalid("name must be a tag name.")
        favorite, note, aliases = body.get("favorite"), body.get("note"), body.get("aliases")
        if favorite is not None and not isinstance(favorite, bool):
            raise invalid("favorite must be true or false.")
        if note is not None and not (isinstance(note, str) and len(note) <= MAX_NOTE):
            raise invalid(f"note must be a text of at most {MAX_NOTE} characters.")
        if aliases is not None and not (isinstance(aliases, str) and len(aliases) <= MAX_WORDS):
            raise invalid(f"aliases must be a text of at most {MAX_WORDS} characters.")

        def work(connection):
            row = connection.execute("SELECT favorite, note, aliases FROM tag_notes WHERE name = ?", (name,)).fetchone()
            kept = {"name": name, "favorite": bool(row["favorite"]) if row else False, "note": row["note"] if row else "", "aliases": row["aliases"] if row else ""}
            kept.update({key: value.strip() if isinstance(value, str) else value for key, value in (("favorite", favorite), ("note", note), ("aliases", aliases)) if value is not None})
            if kept["favorite"] or kept["note"] or kept["aliases"]:
                connection.execute("INSERT OR REPLACE INTO tag_notes (name, favorite, note, aliases, updated_at) VALUES (?, ?, ?, ?, ?)",
                                   (name, int(kept["favorite"]), kept["note"], kept["aliases"], time.time()))
            else:
                connection.execute("DELETE FROM tag_notes WHERE name = ?", (name,))
            connection.commit()
            return {"notes": kept}
        async with self.lock:
            return await self.library.read(work)

    # ------------------------------------------------------------------ how a copied tag is written

    async def format(self) -> dict:
        """The two tag autocomplete options of the ComfyUI frontend, which stores only values that differ from the default (both on)."""
        def read() -> dict:
            try:
                with open(self.comfy_settings, encoding="utf-8") as file:
                    stored = json.load(file)
            except (OSError, ValueError):
                stored = {}
            stored = stored if isinstance(stored, dict) else {}
            return {"spaces": stored.get("MooBox.TagAutocomplete.ReplaceUnderscores") is not False, "escape": stored.get("MooBox.TagAutocomplete.EscapeBrackets") is not False}
        return await asyncio.to_thread(read)
