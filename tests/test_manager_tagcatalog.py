"""The tag catalog: the DText cleaner, the build from the two datasets, the search ranking, the routes, the scripted download and the user's tag notes.
The transport is the strict fake and every download answer is scripted; no test can reach the network."""
import dataclasses
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from collections import deque
from pathlib import Path

from archive_support import answer
from sync_support import SyncCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import tagcatalog  # noqa: E402
from manager.core.sidecar import DetailError  # noqa: E402

FOREIGN = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}


def page(title, body, category="general", posts=1000, other=()):
    return {"id": 1, "title": title, "body": body, "other_names": list(other), "category_name": category, "post_count": posts, "is_deleted": False}


PAGES = [
    page("ahoge", "A single strand of [[hair]] that sticks up from the top of the head.\r\n\r\nh4. See also\r\n* [[antenna hair]]", posts=600000, other=["アホ毛"]),
    page("hair_over_one_eye", "Hair that covers one eye of the character.", posts=300000),
    page("long_hair", "Hair that reaches below the shoulders.", posts=6000000),
    page("jitome", "Eyes half closed in a bored or unimpressed look.", posts=90000, other=["ジト目"]),
    page("rare_pose", "A pose that only a few posts show.", posts=3),
    page("fennec_girl", "A character with massive fennec ears and a big fluffy tail.", "character", 20),
    page("big_hat_(artist)", "", "artist", 80),
    page("help:tags", "How tags work.", "wiki-only", 0),
]
TAXONOMY_ROWS = [
    "tag,danbooru_category,category,subcategory,slot,confidence,status,post_count,aliases",
    'ahoge,general,appearance,hair,appearance:hair,1,approved,650000,"cowlick,ahoge"',
    "long_hair,general,appearance,hair,appearance:hair,1,approved,5000000,longhair",
    "twintails,general,appearance,hair,appearance:hair,1,approved,900000,twin_tails",
    "forgotten_tag,general,other,misc,other:misc,1,approved,10,",
]
WIKI = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in PAGES).encode()
TAXONOMY = ("\n".join(TAXONOMY_ROWS) + "\n").encode()


def sources(wiki=WIKI, taxonomy=TAXONOMY):
    return (tagcatalog.Source("wiki", "example/wiki", "1" * 40, "wiki.jsonl", hashlib.sha256(wiki).hexdigest(), "WTFPL"),
            tagcatalog.Source("taxonomy", "example/taxonomy", "2" * 40, "tags.csv", hashlib.sha256(taxonomy).hexdigest(), "CC BY 4.0"))


def built(folder: Path, wiki=WIKI, taxonomy=TAXONOMY) -> Path:
    (folder / "wiki.jsonl").write_bytes(wiki)
    (folder / "tags.csv").write_bytes(taxonomy)
    tagcatalog.build(str(folder / "wiki.jsonl"), str(folder / "tags.csv"), str(folder / "catalog.sqlite"), sources(wiki, taxonomy))
    return folder / "catalog.sqlite"


class Cleaner(unittest.TestCase):
    def test_dtext_becomes_plain_text(self):
        cases = {
            "A [[hair ornament]] or [[hat_(clothing)|]] worn [b]on[/b] the head.": "A hair ornament or hat worn on the head.",
            "See [[long hair|very long hair]] and {{blue_eyes solo}}.": "See very long hair and blue eyes solo.",
            'Named after "the wiki":[https://example.org/page] and https://example.org/other here.': "Named after the wiki and here.",
            "Shown in post #123 clearly.\n* A bullet": "Shown in clearly.\nA bullet",
            "[code]hidden[/code]Visible": "Visible",
        }
        for body, expected in cases.items():
            self.assertEqual(tagcatalog.plain(body), expected, body)

    def test_the_lead_stops_at_the_first_heading(self):
        self.assertEqual(tagcatalog.lead("What it shows.\r\n\r\nh4. Related tags\r\n* [[neighbour]]"), "What it shows.")
        self.assertEqual(tagcatalog.lead("h4. Only a list\n* [[neighbour]]"), "")

    def test_the_summary_is_the_first_sentences(self):
        self.assertEqual(tagcatalog.summary("Short one. Not to be confused with another tag."), "Short one.")
        text = "A first sentence that is short. " + "A second sentence that carries the summary past eighty characters in total. " + "A third one."
        self.assertEqual(tagcatalog.summary(text), text.rsplit(" A third", 1)[0])
        self.assertLessEqual(len(tagcatalog.summary("word " * 200)), tagcatalog.SUMMARY_CAP)


class Build(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)

    def rows(self, path):
        connection = sqlite3.connect(path)
        self.addCleanup(connection.close)
        return connection, {row[0]: row[1:] for row in connection.execute("SELECT name, category, post_count, slot, aliases, other_names, summary, description FROM tags")}

    def test_the_sources_are_merged(self):
        connection, tags = self.rows(built(self.tmp))
        self.assertEqual(tags["ahoge"], ("general", 650000, "appearance:hair", "cowlick", "アホ毛", "A single strand of hair that sticks up from the top of the head.",
                                         "A single strand of hair that sticks up from the top of the head."))
        self.assertEqual(tags["twintails"][:4], ("general", 900000, "appearance:hair", "twin_tails"))
        # A described general tag stays whatever its post count; other tags need 50 posts; tag groups and help pages are no tags.
        self.assertEqual(set(tags), {"ahoge", "hair_over_one_eye", "long_hair", "jitome", "rare_pose", "big_hat_(artist)", "twintails"})
        meta = {key: json.loads(value) for key, value in connection.execute("SELECT key, value FROM meta")}
        self.assertEqual((meta["tag_count"], meta["general_count"], meta["general_described"], meta["described_count"]), (7, 6, 5, 5))
        self.assertEqual((meta["wiki_revision"], meta["taxonomy_revision"]), ("1" * 40, "2" * 40))
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], tagcatalog.FORMAT)

    def test_a_file_that_is_not_the_dataset_is_refused(self):
        broken = {
            "a wiki row without a title": (WIKI + b'{"body": "x"}\n', TAXONOMY),
            "a wiki row that is no JSON": (WIKI + b"not json\n", TAXONOMY),
            "a negative post count": (json.dumps(page("x", "y", posts=-1)).encode() + b"\n", TAXONOMY),
            "a taxonomy without its columns": (WIKI, b"tag,post_count\nahoge,1\n"),
            "a taxonomy post count that is no number": (WIKI, (TAXONOMY_ROWS[0] + "\nahoge,general,a,b,a:b,1,approved,many,\n").encode()),
        }
        for name, (wiki, taxonomy) in broken.items():
            with self.assertRaises(DetailError, msg=name) as raised:
                built(self.tmp, wiki, taxonomy)
            self.assertEqual(raised.exception.code, "invalid_source", name)

    def names(self, connection, query, category="general", own=None):
        return [connection.execute("SELECT name FROM tags WHERE id = ?", (rowid,)).fetchone()[0] for rowid in tagcatalog.ranked(connection, query, category, own or {})]

    def test_ranking(self):
        connection, _ = self.rows(built(self.tmp))
        # The tag whose description holds the whole query comes before the far more used tag that holds one word of it.
        self.assertEqual(self.names(connection, "hair covering one eye")[0], "hair_over_one_eye")
        self.assertEqual(self.names(connection, "strand of hair sticking up")[0], "ahoge")
        self.assertEqual(self.names(connection, "looking bored")[0], "jitome")
        # Aliases, the wiki's other names and an exact name.
        self.assertEqual(self.names(connection, "cowlick"), ["ahoge"])
        self.assertEqual(self.names(connection, "ジト目"), ["jitome"])
        self.assertEqual(self.names(connection, "long hair")[0], "long_hair")
        self.assertEqual(self.names(connection, "long_hair")[0], "long_hair")
        # A last word that is still being typed.
        self.assertEqual(self.names(connection, "twint"), ["twintails"])
        self.assertEqual(self.names(connection, "nothing matches zzz"), [])
        self.assertEqual(self.names(connection, '" ( *'), [])
        # The category filter, and an exact name of another category.
        self.assertEqual(self.names(connection, "hat"), [])
        self.assertEqual(self.names(connection, "hat", "all"), ["big_hat_(artist)"])
        self.assertEqual(self.names(connection, "big_hat_(artist)")[0], "big_hat_(artist)")
        # A least post count hides rarely used general tags, but not the tag the query names and not another category.
        self.assertEqual(self.names(connection, "pose"), ["rare_pose"])
        self.assertEqual(tagcatalog.ranked(connection, "pose shown", "general", {}, 100), [])
        self.assertEqual([connection.execute("SELECT name FROM tags WHERE id = ?", (rowid,)).fetchone()[0] for rowid in tagcatalog.ranked(connection, "rare_pose", "general", {}, 100)], ["rare_pose"])
        self.assertEqual([connection.execute("SELECT name FROM tags WHERE id = ?", (rowid,)).fetchone()[0] for rowid in tagcatalog.ranked(connection, "hat", "all", {}, 100)], ["big_hat_(artist)"])
        # The user's own search words.
        self.assertEqual(self.names(connection, "deadpan stare", own={"jitome": {"deadpan", "stare"}}), ["jitome"])
        self.assertEqual(self.names(connection, "deadpan stare", "artist", own={"jitome": {"deadpan"}}), [])


class Routes(SyncCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tags = self.context.tags
        self.tags.sources = sources()
        self.folder = Path(self.tags.folder)
        self.dl = self.context.downloads
        self.dl.sleep = self.clock.sleep
        self.dl.free_space = lambda path: 100 << 30
        self.streams = deque()

        async def stream(method, url, headers, proxy, header_timeout=30):
            self.fake.requests.append({"method": method, "url": url, "headers": dict(headers), "json": None, "timeout": header_timeout, "proxy": proxy})
            assert self.streams, f"unexpected download request: {url}"
            return self.streams.popleft()
        self.fake.stream = stream

    async def get(self, path, status=200, **params):
        response, body = await self.call("GET", f"/api/lm/{path}", params=params)
        self.assertEqual(response.status, status, body)
        return body

    async def post(self, path, body=None, status=200, headers=None):
        response = await self.client.request("POST", f"/api/lm/{path}", json=body or {}, headers=headers or {"X-LM-Client": "lm-ui"})
        answered = await response.json()
        self.assertEqual(response.status, status, answered)
        return answered

    async def build(self, wiki=WIKI, taxonomy=TAXONOMY, status=200, download_id="tags_1"):
        self.streams.extend([answer(200, wiki, {"Content-Length": str(len(wiki))}), answer(200, taxonomy, {"Content-Length": str(len(taxonomy))})])
        return await self.post(f"tag-catalog/build?download_id={download_id}", status=status)

    def files(self):
        return sorted(str(path.relative_to(self.folder)).replace("\\", "/") for path in self.folder.rglob("*") if path.is_file())

    async def test_without_a_catalog(self):
        status = await self.get("tag-catalog/status")
        self.assertEqual((status["state"], status["tagCount"], status["sizeBytes"], status["stage"]), ("missing", 0, 0, None))
        self.assertEqual([source["repo"] for source in status["sources"]], ["example/wiki", "example/taxonomy"])
        self.assertEqual((await self.get("tags/search", 409, q="hair"))["code"], "no_catalog")
        self.assertEqual((await self.get("tags/detail", 409, name="ahoge"))["code"], "no_catalog")
        self.assertEqual((await self.get("tags/slots", 409))["code"], "no_catalog")
        self.assertEqual((await self.get("tags/suggest", 409, q="ha"))["code"], "no_catalog")
        self.assertEqual((await self.post("tag-catalog/remove"))["success"], True)

    async def test_download_build_search_and_remove(self):
        body = await self.build()
        self.assertEqual(body["message"], "Tag catalog built")
        self.assertEqual(self.files(), ["catalog.sqlite", "sources/tags.csv", "sources/wiki.jsonl"])
        urls = [request["url"] for request in self.fake.requests if request["method"] == "GET" and "huggingface.co/datasets" in request["url"]]
        self.assertEqual(urls, [f"https://huggingface.co/datasets/example/wiki/resolve/{'1' * 40}/wiki.jsonl", f"https://huggingface.co/datasets/example/taxonomy/resolve/{'2' * 40}/tags.csv"])
        self.assertTrue(all("Authorization" not in request["headers"] and "Cookie" not in request["headers"] for request in self.fake.requests))
        status = await self.get("tag-catalog/status")
        self.assertEqual((status["state"], status["tagCount"], status["generalCount"], status["generalDescribed"]), ("ready", 7, 6, 5))
        self.assertGreater(status["sizeBytes"], 0)

        found = await self.get("tags/search", q="hair covering one eye")
        self.assertEqual(found["items"][0], {"name": "hair_over_one_eye", "category": "general", "postCount": 300000, "slot": None, "slotLabel": None, "summary": "Hair that covers one eye of the character.",
                                              "favorite": False, "note": "", "aliases": ""})
        popular = await self.get("tags/search", limit=2)
        self.assertEqual(([item["name"] for item in popular["items"]], popular["hasMore"]), (["long_hair", "twintails"], True))
        self.assertEqual([item["name"] for item in (await self.get("tags/search", limit=2, offset=4))["items"]], ["jitome", "rare_pose"])
        self.assertEqual([item["name"] for item in (await self.get("tags/search", q="hair", sort="popular"))["items"]][:2], ["long_hair", "ahoge"])
        rare = [item["postCount"] for item in (await self.get("tags/search", q="hair", sort="rare"))["items"]]
        self.assertEqual(rare, sorted(rare))
        self.assertGreater(len(rare), 1)
        listed = [item["postCount"] for item in (await self.get("tags/search", sort="rare", limit=3))["items"]]
        self.assertEqual(listed, sorted(listed))
        self.assertEqual([item["name"] for item in (await self.get("tags/search", q="hat", category="all"))["items"]], ["big_hat_(artist)"])
        self.assertEqual([item["name"] for item in (await self.get("tags/search", limit=10, min_posts=100000))["items"]], ["long_hair", "twintails", "ahoge", "hair_over_one_eye"])
        self.assertEqual([item["name"] for item in (await self.get("tags/search", q="hair", min_posts=1000000))["items"]], ["long_hair"])
        # A slot filters by its group or by the whole slot, never by a part of a name.
        hair = ["long_hair", "twintails", "ahoge"]
        for slot in ("appearance", "appearance:hair"):
            self.assertEqual([item["name"] for item in (await self.get("tags/search", slot=slot))["items"]], hair)
        self.assertEqual([item["name"] for item in (await self.get("tags/search", q="strand", slot="appearance"))["items"]], ["ahoge"])
        self.assertEqual((await self.get("tags/search", slot="appear"))["items"], [])
        self.assertEqual((await self.get("tags/search", slot="appearance:eyes"))["items"], [])
        self.assertEqual((await self.get("tags/search", slot="appearance"))["items"][0]["slotLabel"], "Appearance · Hair")
        # The slots carry their labels and most used tags; the counts follow the search they are asked with.
        hair_slot = {"slot": "appearance:hair", "groupLabel": "Appearance", "label": "Hair", "count": 3, "examples": hair}
        slots = await self.get("tags/slots")
        self.assertEqual((slots["slots"], slots["total"], slots["limit"]), ([hair_slot], 7, None))
        slots = await self.get("tags/slots", category="general", q="strand")
        self.assertEqual((slots["slots"], slots["total"], slots["limit"]), ([{**hair_slot, "count": 1}], 1, tagcatalog.CANDIDATES))
        slots = await self.get("tags/slots", category="general", q="eye")
        self.assertEqual((slots["slots"][0]["count"], slots["total"]), (0, 2))
        self.assertEqual((await self.get("tags/slots", min_posts=1000000))["slots"], [{**hair_slot, "count": 1, "examples": ["long_hair"]}])
        self.assertEqual(await self.get("tags/slots", category="character"), {"success": True, "slots": [], "total": 0, "limit": None})
        self.assertEqual((await self.get("tags/slots", 400, min_posts="-1"))["code"], "invalid_parameter")
        for params in ({"category": "nope"}, {"sort": "nope"}, {"slot": "a%"}, {"slot": "pose:"}, {"slot": "Pose"}, {"limit": "0"}, {"limit": "x"}, {"offset": "-1"}, {"min_posts": "-1"}):
            self.assertEqual((await self.get("tags/search", 400, **params))["code"], "invalid_parameter", params)

        detail = (await self.get("tags/detail", name="ahoge"))["tag"]
        self.assertEqual((detail["aliases"], detail["otherNames"], detail["slot"], detail["description"]), (["cowlick"], ["アホ毛"], "appearance:hair", "A single strand of hair that sticks up from the top of the head."))
        self.assertEqual((await self.get("tags/detail", 404, name="nope"))["code"], "not_found")

        # A second build downloads nothing: both sources are here with the pinned checksum.
        self.assertEqual((await self.post("tag-catalog/build?download_id=tags_2"))["success"], True)
        # A release that pins a newer dataset: the catalog still answers until it is built again.
        self.tags.sources = (dataclasses.replace(self.tags.sources[0], revision="3" * 40), self.tags.sources[1])
        self.assertEqual((await self.get("tag-catalog/status"))["state"], "outdated")
        self.assertEqual((await self.get("tags/search", q="ahoge"))["items"][0]["name"], "ahoge")
        await self.post("tag-catalog/remove")
        self.assertEqual(self.files(), [])
        self.assertEqual((await self.get("tag-catalog/status"))["state"], "missing")

    async def test_suggestions_complete_a_half_typed_tag(self):
        rows = ["100%_orange,general,a,b,,1,approved,70,", "1000_orange,general,a,b,,1,approved,900,", "hat,general,a,b,,1,approved,500,headwear", "top_hat,general,a,b,,1,approved,90,"]
        taxonomy = (TAXONOMY.decode() + "\n".join(rows) + "\n").encode()
        self.tags.sources = sources(taxonomy=taxonomy)
        await self.build(taxonomy=taxonomy)
        await self.post("tags/notes", {"name": "jitome", "aliases": "deadpan, Sleepy lids"})

        async def names(**params):
            return [item["name"] for item in (await self.get("tags/suggest", **params))["items"]]
        # Names that start with the text, then names that hold it, each by post count.
        self.assertEqual((await self.get("tags/suggest", q="ha"))["items"][0], {"name": "hair_over_one_eye", "category": "general", "postCount": 300000, "alias": None})
        self.assertEqual(await names(q="ha"), ["hair_over_one_eye", "hat", "long_hair", "top_hat", "big_hat_(artist)"])
        self.assertEqual(await names(q=" Long HA"), ["long_hair"])
        self.assertEqual(await names(q="ha", limit=2), ["hair_over_one_eye", "hat"])
        # An alias of the catalog and a search word of the user, each only from its start.
        self.assertEqual((await self.get("tags/suggest", q="twin_"))["items"], [{"name": "twintails", "category": "general", "postCount": 900000, "alias": "twin_tails"}])
        self.assertEqual((await self.get("tags/suggest", q="sleepy l"))["items"], [{"name": "jitome", "category": "general", "postCount": 90000, "alias": "sleepy_lids"}])
        self.assertEqual((await self.get("tags/suggest", q="jito"))["items"][0]["alias"], None)
        self.assertEqual((await names(q="lids"), await names(q="wear")), ([], []))
        # _ and % are plain characters, and escaped brackets count as brackets.
        self.assertEqual(await names(q="100%"), ["100%_orange"])
        self.assertEqual(await names(q="g_h"), ["long_hair", "big_hat_(artist)"])
        self.assertEqual(await names(q="big hat \\(ar"), ["big_hat_(artist)"])
        self.assertEqual(await names(q="ha", category="artist"), ["big_hat_(artist)"])
        self.assertEqual(await names(q="sleepy", category="artist"), [])
        self.assertEqual((await names(q=" "), await names()), ([], []))
        for params in ({"category": "nope"}, {"limit": "0"}, {"limit": "51"}):
            self.assertEqual((await self.get("tags/suggest", 400, q="ha", **params))["code"], "invalid_parameter", params)

    async def test_a_wrong_download_keeps_the_catalog(self):
        await self.build()
        before = (self.folder / "catalog.sqlite").read_bytes()
        changed = WIKI + json.dumps(page("new_tag", "A new tag.")).encode() + b"\n"
        self.tags.sources = sources(changed)
        self.streams.append(answer(200, WIKI, {"Content-Length": str(len(WIKI))}))
        body = await self.post("tag-catalog/build?download_id=tags_2", status=502)
        self.assertEqual(body["code"], "invalid_source")
        self.assertEqual(self.files(), ["catalog.sqlite", "sources/tags.csv", "sources/wiki.jsonl"])
        self.assertEqual((self.folder / "catalog.sqlite").read_bytes(), before)
        # The pinned file that is not the dataset: the build fails and the catalog stays.
        broken = b"not json\n"
        self.tags.sources = sources(broken)
        self.streams.append(answer(200, broken, {"Content-Length": str(len(broken))}))
        self.assertEqual((await self.post("tag-catalog/build?download_id=tags_3", status=502))["code"], "invalid_source")
        self.assertEqual(self.files(), ["catalog.sqlite", "sources/tags.csv", "sources/wiki.jsonl"])
        self.assertEqual((self.folder / "catalog.sqlite").read_bytes(), before)

    async def test_the_build_is_guarded(self):
        self.assertEqual((await self.post("tag-catalog/build", status=400))["code"], "invalid_parameter")
        self.assertEqual((await self.post("tag-catalog/build?download_id=a/b", status=400))["code"], "invalid_parameter")
        for path in ("tag-catalog/build?download_id=x", "tag-catalog/remove", "tags/notes"):
            response = await self.client.request("POST", f"/api/lm/{path}", json={"name": "ahoge", "favorite": True}, headers=FOREIGN)
            self.assertEqual(response.status, 403, path)
        self.assertEqual(self.fake.requests, [request for request in self.fake.requests if "huggingface.co/datasets" not in request["url"]])
        self.assertEqual(self.files(), [])

    async def test_notes_survive_a_rebuild(self):
        await self.build()
        saved = await self.post("tags/notes", {"name": "jitome", "favorite": True, "note": " for tired faces ", "aliases": "deadpan, sleepy lids"})
        self.assertEqual(saved["notes"], {"name": "jitome", "favorite": True, "note": "for tired faces", "aliases": "deadpan, sleepy lids"})
        self.assertEqual((await self.post("tags/notes", {"name": "ahoge", "favorite": True}))["notes"]["favorite"], True)
        found = await self.get("tags/search", q="deadpan stare")
        self.assertEqual([(item["name"], item["favorite"], item["aliases"]) for item in found["items"]], [("jitome", True, "deadpan, sleepy lids")])
        self.assertEqual([item["name"] for item in (await self.get("tags/search", favorites="1"))["items"]], ["ahoge", "jitome"])
        self.assertEqual([item["name"] for item in (await self.get("tags/search", favorites="1", q="lids"))["items"]], ["jitome"])
        favourites = await self.get("tags/slots", favorites="1")
        self.assertEqual(([(slot["slot"], slot["count"]) for slot in favourites["slots"]], favourites["total"]), ([("appearance:hair", 1)], 2))
        self.assertEqual((await self.get("tags/detail", name="jitome"))["tag"]["userAliases"], "deadpan, sleepy lids")

        await self.post("tag-catalog/remove")
        await self.build(download_id="tags_2")
        self.assertEqual([item["name"] for item in (await self.get("tags/search", q="deadpan"))["items"]], ["jitome"])
        # A tag with nothing left keeps no row.
        await self.post("tags/notes", {"name": "jitome", "favorite": False, "note": "", "aliases": ""})
        self.assertEqual([item["name"] for item in (await self.get("tags/search", favorites="1"))["items"]], ["ahoge"])
        self.assertEqual((await self.get("tags/search", q="deadpan"))["items"], [])
        for body in ({}, {"name": "Not A Name"}, {"name": "x", "favorite": "yes"}, {"name": "x", "note": "n" * 2001}, {"name": "x", "aliases": 5}):
            self.assertEqual((await self.post("tags/notes", body, status=400))["code"], "invalid_parameter", body)

    async def test_the_copy_format_follows_the_comfyui_settings(self):
        self.assertEqual(await self.get("tags/format"), {"success": True, "spaces": True, "escape": True})
        path = Path(self.tags.comfy_settings)
        path.parent.mkdir(parents=True)
        for text, expected in (('{"MooBox.TagAutocomplete.ReplaceUnderscores": false}', (False, True)), ('{"MooBox.TagAutocomplete.EscapeBrackets": false, "Other": 1}', (True, False)),
                               ("not json", (True, True)), ("[1]", (True, True))):
            path.write_text(text, encoding="utf-8")
            answered = await self.get("tags/format")
            self.assertEqual((answered["spaces"], answered["escape"]), expected, text)
        self.assertEqual(path.read_text(encoding="utf-8"), "[1]")


if __name__ == "__main__":
    unittest.main()
