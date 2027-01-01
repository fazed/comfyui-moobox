# Tag discovery and search: findings and proposal

Phase 0 of "Tag Discovery & Search": find a Danbooru tag by describing it ("hair covering one eye" finds `hair_over_one_eye`). Two surfaces: a
Tag Explorer page in MooBox LM and description search in the canvas tag browser (`web/tagmodal.js`). Manual discovery only; no prompt generation.

Scope fixed by the owner: Danbooru only (the wiki dataset and the Mexes taxonomy, no Gelbooru); one user-started action
"Download and build tag catalog"; the canvas autocomplete stays local and unchanged; catalog, search route and Explorer ship as one slice;
Explorer copies tags in the autocomplete's format. The measurements below decide whether anything beyond SQLite FTS5 is needed.

Measured on 2026-12-13 (Python 3 with SQLite 3.55, one Ryzen 7 9800X3D core). The evaluation set is [tag-discovery-eval.tsv](tag-discovery-eval.tsv).

## As built

The catalog, the routes, the Tags page and the tag browser search follow this proposal, with these differences:

- The user's own search words are not written into the FTS table. `ranked()` in `manager/core/tagcatalog.py` reads them from `tag_notes` and adds the
  tags whose words match to the candidates, so the catalog file never changes after a build and there is no `user_terms` column.
- The cleaned description is a column of `tags`, not a table of its own; the FTS table is plain contentless (nothing is ever deleted from it). The file is 67 MB.
- The last word of a query matches as a prefix only when it matches nothing as a whole word (a word that is still being typed). Always adding the prefix
  form cost rank 1 (0.52 to 0.49) and doubled the query time.
- The canvas tag browser searches all categories, as its local search does; the Tags page defaults to General.
- The real implementation was measured with the evaluation set again: rank 1 0.52, top 10 0.76, top 50 0.88, MRR 0.596 (held-out half 0.52, 0.80, 0.94, 0.608), 8.5 ms median.
- The taxonomy `slot` (`pose:expression`, `clothing:headwear`, …) is the main way to browse general tags, because a tag name alone does not say what kind of tag
  it is. Both pages are filled from `/lm/tags/slots` and send `slot` to the search:
  - The Tags page lists the groups beside the results (General and All only; the other categories each fall into one slot). A group opens its slots, each with
    its three most used tags as an explanation. The counts follow the search words, the least post count and Favourites, so typing `bow` shows in which groups
    its matches are; a search with words lists at most 300 tags, so such a count stops at `300+`. Every general row names its group (`Clothing · Accessories`)
    and that name limits the list to it. A line above the results says what is listed, with the chosen group as a removable chip and **Reset filters**; a group
    without a match offers **Search all groups**. Below 900 px the list folds into a **Group: …** button above the results.
  - The canvas tag browser has the same list beside its tag grid (a scrolling row above it under 640 px), with Alt+Up and Alt+Down from the filter field, and a
    catalog hit names its group in its summary line.
  - The labels come from `SLOT_GROUPS` and `SLOT_NAMES` in `manager/core/tagcatalog.py`, which rename the taxonomy words that mislead (`accents` is Accessories,
    `physiological` is Body states, `equipment` is Objects); other words are capitalized. The groups keep a fixed order with Other last.
  - `other:unclassified` (about 10,000 general tags) is the last slot of Other, labelled Unsorted, and its rows name no group. About a third of the general tags
    have no slot at all; nearly all of them are below the least post count and they show only under All groups.
- The Tags page has a least post count for general tags (`min_posts`, 100 by default, kept in the browser): a model has rarely seen a tag with fewer posts often enough to
  know it. It changes no evaluation result between 0 and 2,000, because the ranking already counts posts. The canvas tag browser does not send it.
- Tried for phase 4 and left out: weighting the matched query words by their rarity. It changed nothing on the dev half (MRR 0.582 to 0.577) and the gain on the
  held-out half (0.608 to 0.647) is two queries, so it was not chosen. The next step that would help is the semantic re-rank of section 7.

## 1. Result in short

- Descriptions exist for nearly every tag people use: 97 % of the 10,000 most-used general tags have a usable wiki description.
- SQLite FTS5 (porter stemming) with OR matching, a re-rank by matched query terms, and post count in the score finds the intended tag at rank 1 for
  52 % of 103 queries written from the concept, in the top 10 for 76 % and in the top 50 for 88 %. On the held-out half: 52 %, 80 %, 94 %.
- Query time is 7.5 ms median and 16 ms at p95. Index: 43 MB, built in about 9 s from the two downloads (144 MB).
- Plain FTS5 with its default AND matching finds only 17 % in the top 10. The re-rank is what makes it work.
- A synonym list written from the dev failures lifted the dev half (MRR 0.589 to 0.671) and did nothing for the held-out half (0.608 to 0.605). Hand-written
  synonyms do not carry over to new queries, so they are left out.
- The queries it still misses are vocabulary mismatches ("frightened" for `scared`, "lit by the moon" for `moonlight`, "camera" where the wiki says
  "viewer"). Only semantic search fixes those. The catalog is useful without it: v1 ships FTS5 only. Semantic search can come later as an optional step (section 7).
- Search is English only, like the rest of MooBox. User aliases (section 4.3) let a user add their own words to a tag.

## 2. Sources

| Source | Revision (pinned) | File | Size | License | Fields used |
| --- | --- | --- | --- | --- | --- |
| [kierarkia/danbooru-wiki-2026](https://huggingface.co/datasets/kierarkia/danbooru-wiki-2026) | `b23a4a14e77b7c3bd6742e6973d2e3948b5b046d` | `danbooru_wiki_dataset_2026-04-28.jsonl` | 134,547,240 B, sha256 `a68a0da0…d31b3fb10` | WTFPL | `title`, `body`, `other_names`, `category_name`, `post_count` |
| [Mexes/danbooru-tag-taxonomy](https://huggingface.co/datasets/Mexes/danbooru-tag-taxonomy) | `60652e06f1b50af7ab3ab0f13c63e7082fdfd9e3` | `tags.csv` | 9,135,840 B | CC BY 4.0 | `tag`, `danbooru_category`, `slot`, `post_count`, `aliases` |

The wiki has 202,653 pages and no deleted pages (`is_deleted` is always false). 980 pages are `wiki-only` (tag groups, help pages); the build skips them.
Titles are already lower case with underscores, and no two titles collide after normalising. The taxonomy has 112,570 tags and 22,328 aliases.
244 of those aliases point to more than one tag, and 199 equal another tag's name. The CSV is read with the standard library; the Parquet file
would need pyarrow, which is not installed.

## 3. Findings

### 3.1 Description coverage

"Usable" means the cleaned lead text (everything before the first heading) has at least 20 characters.

| Wiki category | Pages | Non-empty lead | Usable | Median lead (chars) |
| --- | ---: | ---: | ---: | ---: |
| character | 97,485 | 96,616 | 94,981 | 108 |
| general | 52,492 | 52,249 | 50,992 | 106 |
| artist | 29,851 | 29,325 | 25,406 | 60 |
| copyright | 21,051 | 20,708 | 20,335 | 123 |
| meta | 794 | 794 | 778 | 112 |

General tags by popularity (wiki and taxonomy merged):

| General tags | Usable description |
| --- | ---: |
| top 100 / 1,000 / 5,000 | 100 % / 99.4 % / 98.7 % |
| top 10,000 / 20,000 / 40,000 | 97.2 % / 90.6 % / 75.5 % |
| post count ≥ 1,000 (10,111 tags) | 9,820 (97 %) |
| post count ≥ 100 (25,275 tags) | 21,807 (86 %) |

2,117 general leads are stubs ("See …", "Use … instead", under 20 characters).

Overlap with the current autocomplete list (`<user dir>/moobox/tags.csv`, the a1111 Danbooru list, 140,782 lines):

| Type in tags.csv | Entries | With a wiki page | With a usable description |
| --- | ---: | ---: | ---: |
| general | 30,691 | 25,605 | 25,260 (82 %) |
| character | 40,927 | 29,121 | 28,780 (70 %) |
| artist | 59,194 | 11,206 | 9,805 (17 %) |
| copyright | 9,571 | 7,542 | 7,396 (77 %) |
| meta | 399 | 375 | 373 (93 %) |

The catalog does not need the local list. Wiki and taxonomy together give 234,375 tags. Adding tags.csv added 47,999 more, mostly artists
with few posts, and changed no evaluation result by more than 0.01.

### 3.2 DText cleaner

A prototype in about 60 lines turns DText into plain text. It resolves `[[tag]]`, `[[tag|label]]` and `[[tag (qualifier)|]]`, `{{search}}`, `"text":url` and
`[url]`, and removes `!post #n` and similar references, bare URLs, `[b] [i] [u] [s] [tn] [spoiler] [expand] [quote] [table]` markup, `[code]`/`[nodtext]` blocks,
bullets and `h1.`–`h6.` headings. The search text is the lead: everything before the first heading. That drops the Examples, Related tags and
See also lists, which would make every tag match the names of its neighbours. The display summary is the first sentence, or the first two when the first is
shorter than 80 characters, at most 240 characters. It stops before a sentence that starts with "See", "Use", "Not to be confused", "For the", "Do not" or "This tag".

What it gets wrong:

- Disambiguation pages ("Ambiguous, tag the specific type of hat instead." followed by a list of hats) keep the list in the search text. `pointy_hat` then
  matches every hat word.
- "Not to be confused with X" adds X's words to the tag. `ahoge` contains "ahegao", for example.
- The lead sometimes holds only rules about tagging ("Do not use this tag with …"). The summary is then unhelpful, but correct.
- Removing a post reference can leave odd phrases ("designed for sharing."). Inline `h4.` that does not start a line, nested `[expand]` contents
  and leftover double spaces stay.
- Japanese text inside English bodies stays as it is. Search is unaffected; the summary can look mixed.

None of these cost a query in the evaluation. The summaries read well for 23 of the 25 random general tags checked by hand.

### 3.3 Index size and build time

Every row stores name, category, post count, slot, aliases, other names and summary. FTS5 uses `porter unicode61 remove_diacritics 2`.

| Variant | Tags | File | Build |
| --- | ---: | ---: | ---: |
| All tags, external-content FTS5 with full descriptions (incl. tags.csv) | 282,374 | 127.1 MB | 2.7 s |
| Same plus trigram FTS5 over names and aliases | 282,374 | 146.5 MB | 3.4 s |
| Danbooru only, contentless FTS5, description capped at 600 chars, trigram | 234,375 | 98.4 MB | 2.8 s |
| **Danbooru only, post count ≥ 50 or a general/meta tag with a description, no trigram** | **113,926** | **43.3 MB** | **1.3 s** |

Reading and cleaning the sources takes 7.6 s more; peak memory of the prototype is 386 MB, because it holds all records before writing them.
The real build streams records into SQLite. The recommended row is in bold. Leaving out tags with fewer than 50 posts changed no evaluation result.

Dropping the descriptions of non-general tags but keeping their rows made results worse (MRR 0.587 to 0.527). FTS5's bm25 normalises by the average length of a column, and a column that
is empty for most rows makes every real description look long. So a tag is either in the catalog with its description or not in it at all.

### 3.4 Evaluation

103 queries in seven areas (hair 15, expression 22, pose 17, camera 16, lighting 10, clothing 15, hard 8). Each was written from the concept, not by paraphrasing the wiki text,
and includes the five examples from the brief. A query counts as found if any of its expected tags is in the top k. MRR is computed over the top 10. Before any tuning the set
was split by a hash of the query into dev (49) and test (54); parameters were chosen on dev only.

Search modes:

- `and`: the FTS5 default, all terms must match, ordered by bm25 with column weights name 10, aliases 6, other names 3, description 1.
- `or`: any term may match, after removing about 60 English stop words.
- `+pop w`: score = bm25 − w × ln(1 + post count).
- `+gen`: general tags only. `+dom`: also drop words like "character", "picture", "image".
- `cov`: take 300 candidates by bm25 − ln(1 + post count), then sort by 3 × (share of query words matched) + bm25 relative to the best candidate +
  2 × ln(1 + post count) / 10. The matched words are counted with one FTS5 query per word, limited to the candidate rowids.
- `syn`: `cov` plus a 17-line synonym list written from the dev failures.

Danbooru-only catalog (113,926 tags):

| Mode | R@1 | R@5 | R@10 | R@50 | MRR | p50 ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| and | 0.15 | 0.17 | 0.17 | 0.18 | 0.153 | 0.3 | 1.8 |
| or | 0.26 | 0.50 | 0.58 | 0.70 | 0.373 | 3.4 | 11.8 |
| or + pop 1.0 | 0.41 | 0.66 | 0.74 | 0.86 | 0.519 | 3.3 | 11.2 |
| or + pop 1.0 + gen + dom | 0.42 | 0.66 | 0.76 | 0.86 | 0.529 | 2.5 | 8.3 |
| cov + gen, candidates by bm25 only | 0.52 | 0.70 | 0.78 | 0.83 | 0.602 | 9.3 | 17.6 |
| **cov + gen** | **0.52** | **0.69** | **0.76** | **0.88** | **0.596** | **7.4** | **15.2** |
| cov, all categories | 0.53 | 0.68 | 0.77 | 0.83 | 0.604 | 9.9 | 21.7 |
| cov + gen + NEAR bonus for adjacent words | 0.53 | 0.69 | 0.77 | 0.82 | 0.604 | 18.5 | 38.7 |
| cov + gen + syn | 0.54 | 0.76 | 0.83 | 0.91 | 0.636 | 9.3 | 20.0 |

Dev against test for the deciding modes:

| Mode | Dev R@10 | Dev MRR | Test R@1 | Test R@10 | Test R@50 | Test MRR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| or + pop 1.0 | 0.67 | 0.485 | 0.43 | 0.80 | 0.93 | 0.550 |
| cov + gen | 0.71 | 0.582 | 0.52 | 0.80 | 0.94 | 0.608 |
| cov + gen + syn | 0.88 | 0.671 | 0.50 | 0.80 | 0.87 | 0.605 |

The synonyms help only the queries they were written for. Other tested changes that did not help: a column for the taxonomy slot ("pose camera"), lower name weights (4/4/2/1,
2/2/1/1), 1,000 candidates instead of 300, and a NEAR bonus (twice the time, no gain).

Recommended mode `cov + gen` by area:

| Area | Queries | Rank 1 | Top 10 |
| --- | ---: | ---: | ---: |
| hair | 15 | 9 | 12 |
| expression | 22 | 9 | 16 |
| pose | 17 | 9 | 15 |
| camera | 16 | 7 | 8 |
| lighting | 10 | 4 | 6 |
| clothing | 15 | 9 | 13 |
| hard (name mismatch, e.g. "pink ovals on the cheeks") | 8 | 7 | 8 |

Of the five examples, `ahoge`, `hair_over_one_eye` and `backlighting` are at rank 1, `jitome` is at 17, and `from_below` is not found.

Misses (not in the top 50) and why:

| Query | Expected | Why |
| --- | --- | --- |
| untidy uncombed hair | messy_hair | The wiki says "unkempt"; no shared word except "hair". |
| hair that reaches the floor | absurdly_long_hair | The wiki says "longer than the character's height". |
| self-satisfied grin | smug | The wiki says "satisfaction with oneself"; porter stems "satisfied" and "satisfaction" differently. |
| cat-like w shaped mouth | :3 | The wiki describes it differently; the name has no words. |
| frightened and shaking | scared, trembling | Synonyms: frightened/scared, shaking/trembling. "shake" matches `ass_shake` and `handshake`. |
| camera looking upwards at the subject | from_below | The wiki says "viewer looking up toward a character": camera/viewer, subject/character, upwards/up. |
| picture showing only the chest and head | upper_body | The wiki speaks of "waist up". |
| top of the head cut off by the picture edge | head_out_of_frame | The wiki says "cropped out of frame". |
| scene lit by the moon | moonlight | "lit" does not stem to "light". |
| face lit from underneath like telling a ghost story | underlighting | "underneath" vs "beneath"; "ghost story" matches tags named after it. |
| eyes emitting light | glowing_eyes | Matches only on "eyes", so the popular `blue_eyes` and similar tags win. |
| dark outline of a figure against a bright background | silhouette | The wiki says "outline and a featureless interior"; `outline` and `*_background` tags take the places. |

Found, but only at ranks 11–49: `braid` ("plait"), `jitome` (the name `looking_*` matches "looking"), `raised_eyebrow` (`cocked_eyebrow` and `furrowed_brow` first),
`tsurime`, `on_stomach`, `leaning_forward`, `from_above`, `from_behind`, `full_body`, `multiple_views`, `selfie`, `bloom`, `thighhighs`, `maid`.
Most of these have a popular tag in front of them that shares one word with the query.

Popularity cuts both ways. Without it (`or`) obscure tags with a matching word win. With it, very common tags that match a single word ("eyes",
"body", "looking") crowd the top. Explicit tags (`cum_on_body`) appear for innocent queries that contain "body", because the data has no rating.

### 3.5 Name and partial-name lookups

20 lookups by name fragment ("jito", "twin tail", "seraf", "over one eye", "ジト目", "bed head", "low angle"):

| Method | Found | p50 ms | max ms | Misses |
| --- | ---: | ---: | ---: | --- |
| Today's browser search (`searchTags` over tags.csv, simulated in Python) | 16/20 | 20 | 25 | back light, lighting back, ジト目, アホ毛 |
| Trigram FTS5 over names and aliases | 16/20 | 0.1 | 0.3 | same |
| Porter FTS5, prefix query `word*` on name, aliases and other names | 18/20 | 0.1 | 1.3 | back light, lighting back |

Prefix queries on the porter index cover what trigram adds, and Japanese and Chinese names come free through `other_names`. No method splits "backlighting"
into "back light". Trigram costs 16–19 MB and is left out.

### 3.6 Language

MooBox is English only and so is the search: the wiki is English and queries are expected in English. `other_names` holds mostly Japanese, Chinese and
Korean names, and about 2,700 English ones for general tags, so a tag is also found by its original name ("ジト目" finds `jitome`). Queries in other
languages find nothing and are out of scope.

### 3.7 Verdict

The cheap fixes that work: OR matching with a re-rank by matched query words, post count in the score, general tags by default, and the aliases from the
taxonomy and the wiki's other names in their own weighted columns. They take the top-10 rate from 17 % to 76 % (80 % on the held-out half), rank 1 from 15 % to 52 %, and the
top 50 to 88–94 %. Hand-written synonyms do not carry over. The remaining quarter of queries fail because the user's words are not the wiki's words. Only
semantic matching fixes that.

For an explorer that shows a scrollable list with summaries, FTS5 is good enough to ship. A user who misses can rephrase with the wiki's words, which they see in the summaries
of the near misses. Semantic search is the only step that would raise quality clearly, and it stays an optional later step.

## 4. Architecture

### 4.1 Files

| Path | Contents |
| --- | --- |
| `manager/core/tagcatalog.py` | Pure Python: sources, download glue, DText cleaner, build, search, format settings. No aiohttp or ComfyUI imports. |
| `manager/http/tag_routes.py` | `register_tags(routes, context)`. |
| `<user dir>/moobox/tags/catalog.sqlite` | The catalog. Rebuildable, not in `manager.db`, not in backups. |
| `<user dir>/moobox/tags/catalog.sqlite.build` | The catalog while it is built; renamed over `catalog.sqlite` when complete. |
| `<user dir>/moobox/tags/sources/` | The two downloads as `.part` files while downloading, kept after the build so a rebuild needs no download. |
| `manager.db` table `tag_notes` | User tag metadata, a state table (backed up, survives every rebuild). |
| `ui/src/pages/TagsPage.vue`, `ui/src/api/tags.ts`, `ui/src/utils/tagFormat.ts`, `ui/src/i18n/tagMessages.ts` | Explorer page, typed calls, copy formatting, strings. |
| `web/tagmodal.js`, `web/tags.js` | Canvas tag browser: catalog search with the local fallback. |
| `tests/test_manager_tagcatalog.py`, `tests/manager/fixtures/tags/` | Small hand-written wiki JSONL and taxonomy CSV fixtures; no real dataset in the repository. |

The `TagCatalogService` is created in `make_context` (`manager/__init__.py`) as `tags`, with the folder `<user dir>/moobox/tags` and the
`DownloadService`. It is added to `Context` in `manager/http/routes.py` and registered there with `register_tags`. `manager/core/archive.py` is the
model for this: a separate SQLite file, a user-started download through `DownloadService.fetch_plain` with `track`/`untrack` progress, and an
atomic `os.replace`.

### 4.2 Catalog schema

```sql
PRAGMA user_version = 1;  -- catalog format; a different version means "rebuild needed"

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- keys: built_at, build_seconds, wiki_revision, wiki_sha256, taxonomy_revision, taxonomy_sha256,
--       tag_count, general_count, general_described, described_count

CREATE TABLE tags (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,          -- Danbooru name, lower case, underscores
  category TEXT NOT NULL,             -- general | character | copyright | artist | meta
  post_count INTEGER NOT NULL,
  pop REAL NOT NULL,                  -- ln(1 + post_count), for ranking
  slot TEXT,                          -- taxonomy slot, e.g. 'pose:expression'; NULL when not in the taxonomy
  aliases TEXT NOT NULL,              -- space-separated, underscores replaced by spaces
  other_names TEXT NOT NULL,          -- space-separated, as in the wiki
  summary TEXT NOT NULL               -- one or two sentences; '' without a description
);
CREATE INDEX tags_popular ON tags (category, post_count DESC);

CREATE TABLE descriptions (id INTEGER PRIMARY KEY REFERENCES tags(id), text TEXT NOT NULL);  -- cleaned lead for the detail view

CREATE VIRTUAL TABLE tag_fts USING fts5(
  name, aliases, other_names, description, user_terms,
  content='', contentless_delete=1,
  tokenize='porter unicode61 remove_diacritics 2'
);
```

- Which tags are in it: wiki pages except `wiki-only`, plus taxonomy tags. Kept if post count ≥ 50, or if general or meta with a description.
  That is 113,926 tags at the pinned revisions.
- Merge: the name is `'_'.join(title.strip().lower().split())`, the normalisation of the earlier tag tool. The category comes from the wiki, else
  `danbooru_category`. The post count is the larger of the two. Aliases come from the taxonomy minus the tag's own name.
- `description` is the cleaned lead, capped at 600 characters. It lives only in the contentless FTS table; the page shows `summary`.
- `user_terms` holds the user aliases from `tag_notes` (4.3). Ranking weights: name 10, aliases 6, other names 3, description 1, user terms 10.
- The build refuses source rows that are missing a required field or have a negative post count, and fails the build instead of skipping them. It records each file's
  revision and sha256 in `meta`. The earlier tag tool did both.
- An alias is never resolved to a tag. Aliases are search text only, so the 244 ambiguous aliases simply match all their tags.

### 4.3 User tag metadata

```sql
CREATE TABLE IF NOT EXISTS tag_notes (
  name TEXT PRIMARY KEY,               -- Danbooru tag name
  favorite INTEGER NOT NULL DEFAULT 0,
  note TEXT NOT NULL DEFAULT '',
  aliases TEXT NOT NULL DEFAULT '',    -- the user's own search words, comma-separated
  updated_at REAL NOT NULL
);
```

The table is added to `STATIC_TABLES` in `manager/core/db.py` and to `STATE_TABLES` in `manager/core/backups.py`, so it is backed up and restored like usage.
The catalog never owns it. After a build, and after each change, the manager writes the tag's `user_terms` row into `tag_fts` (delete and insert, which
`contentless_delete=1` allows). A tag that the catalog no longer has keeps its row and appears again after a later build.

### 4.4 Build pipeline

All steps run in the manager process, started only by the user's click. Only one build runs at a time; another request gets `409 busy`.

1. Download the two files from fixed URLs with pinned revisions,
   `https://huggingface.co/datasets/<repo>/resolve/<40-char revision>/<file>`, through `DownloadService.fetch_plain` with its progress, resume
   and free-space margin. Size limits are 256 MB for the wiki and 32 MB for the taxonomy. Cookies, keys and tokens are never sent, including the user's
   Hugging Face key. Files that are already there with the expected sha256 are not downloaded again.
2. Check the sha256 of each file against the value pinned in `tagcatalog.py`. A mismatch fails with `invalid_source`.
3. Build `catalog.sqlite.build` in a worker thread (`asyncio.to_thread`): stream the JSONL line by line, clean the DText, insert in batches, read
   the taxonomy CSV, then `optimize` and `VACUUM`. About 9 s on a fast CPU; the prototype peaks at 386 MB because it holds all records, and streaming lowers that.
4. Write the `user_terms` rows from `tag_notes`, fill `meta`, close the reader connection, and `os.replace` the build file over `catalog.sqlite`.
   Searches keep using the old catalog until the swap.

Progress stages through the existing download tracking: `downloading wiki`, `downloading taxonomy`, `building`, `done`. A new dataset version
needs a code change (new revision and sha256). The Explorer shows the revisions that are in use.

### 4.5 Search

`TagCatalogService.search(q, category="general", sort="relevance", limit=50, offset=0)`, one read-only connection per worker thread:

1. Split the query into words (`[\w'^:-]+`) and drop the stop words. Quote each word for FTS5. The last word also gets a prefix form (`"word"*`) for
   type-ahead in the canvas browser. That prefix form is not in the evaluation; the name lookups in 3.5 used it.
2. Take 300 candidates with `MATCH 'w1 OR w2 …' ORDER BY bm25(tag_fts, 10, 6, 3, 1, 10) - pop LIMIT 300`, joined to `tags` and filtered by category.
3. Count the matched words per candidate: one `MATCH ? AND rowid IN (…)` per word.
4. Sort by `3 * matched / words + bm25 / best_bm25 + 0.2 * pop`. `sort=popular` orders the same candidates by post count instead.
5. Return name, category, post count, slot, its label (`slotLabel`), summary, the matched share, and the `tag_notes` fields of the page's tags.

An empty query lists tags by post count within the category, from the `tags_popular` index. A query that is an exact tag name or alias puts that tag first.

### 4.6 HTTP routes (`manager/http/tag_routes.py`)

| Method and path | Purpose |
| --- | --- |
| `GET /lm/tag-catalog/status` | `{state: "missing" \| "building" \| "ready" \| "outdated", builtAt, buildSeconds, tagCount, generalCount, generalDescribed, describedCount, sources: [{repo, revision, sha256, license}], progress}`. `outdated` means the catalog's `user_version` or pinned revisions differ from the code. |
| `POST /lm/tag-catalog/build?download_id=…` | Download (if needed) and build, as in 4.4. Uses `posts()` (cross-site guard). Answers when done; the client follows progress through the download events and the status route. |
| `POST /lm/tag-catalog/remove` | Delete the catalog and the downloaded sources; `tag_notes` stays. |
| `GET /lm/tags/search?q=&category=general&sort=relevance&limit=50&offset=0` | Results as in 4.5. `category=all` searches every category. `slot=pose` or `slot=pose:expression` limits the results to a taxonomy group or one slot. `409 no_catalog` when no catalog is ready. |
| `GET /lm/tags/suggest?q=&category=all&limit=10` | `{items: [{name, category, postCount, alias}]}`: the tags that complete a half-typed tag, by the rules of `searchTags` in `web/tags.js` (names and aliases that start with `q`, then names that hold it, each by post count). The tag fields of characters and of the Studio use it. |
| `GET /lm/tags/slots?category=all&q=&min_posts=&favorites=` | `{slots: [{slot, groupLabel, label, count, examples}], total, limit}`: the taxonomy slots of the category in display order, each with its labels, its three most used tags and the number of its tags that match a search with the same `q`, `min_posts` and `favorites`. `total` also counts the tags without a slot; `limit` is the most a search with words lists (counts stop there), otherwise null. |
| `GET /lm/tags/detail?name=` | Full record: summary, cleaned description (from `descriptions`, open question 3), aliases, other names, slot, notes. |
| `POST /lm/tags/notes` | `{name, favorite?, note?, aliases?}`; upsert into `tag_notes`, refresh `user_terms`. |
| `GET /lm/tags/format` | `{spaces, escape}` for copying (4.9). |

All are registered only when the manager runs. The node-side `/moobox-tags` routes in `routes.py` stay as they are.

### 4.7 Tag Explorer page

- Route `/tags` in `ui/src/router.ts`: `component: () => import('@/pages/TagsPage.vue')`, `meta: { title: 'nav.tags', layout: 'content' }`.
- Navigation: `{ to: '/tags', label: 'nav.tags', icon: 'tag' }` in `RAIL_PAGES` (`ui/src/config/navigation.ts`), after Preset Stacks.
- Strings in `ui/src/i18n/tagMessages.ts`, merged in `ui/src/i18n/index.ts`.
- Page: a search field (debounced with a single timer), category chips (General by default, Character, Copyright, Artist, Meta, All), and a sort
  switch (Relevance, Popular). The result list is virtualised with `@tanstack/vue-virtual`, which the app already uses. Each row shows the name, summary, category,
  post count, a favourite star and a checkbox.
- A selection bar (like `LibrarySelectionBar`) shows the selected count and **Copy** (formatted, comma-separated) and **Clear**. It publishes `--lm-toast-lift`.
- The detail flyout of a tag has the full description, aliases, other names, group (the slot's label), note and user aliases, plus Copy name.
- Empty state (`missing`): what the catalog is, its size (about 145 MB download, about 55 MB on disk with the `descriptions` table), the sources and licenses, and the button
  **Download and build tag catalog**. While building it shows the progress. When ready it shows the source revisions, build date and time, tag count and description coverage, with
  **Rebuild** and **Remove**. Settings needs no card of its own; the page holds the action.
- Embed mode (`?embed=1`) works unchanged: copying uses the clipboard API inside the frame, and nothing is sent to the canvas.

### 4.8 Canvas tag browser

`web/autocomplete.js` and its suggestions do not change.

`web/tagmodal.js` changes only in where the **Popular** tab gets its results from while the filter has text:

1. When the browser opens, it calls `managerProbe(api.fetchApi)` from `web/modernui.js` (cached for the page) and, if that is true, `GET /lm/tag-catalog/status` once.
   If the state is `ready`, the filter is sent debounced to `GET /lm/tags/search?q=…&limit=96`. It uses the browser's existing single timer, which is
   cleared on input and on close. Rows show the summary as a second line, and the tag is written with `tagText()` as today.
2. With the manager off, no catalog, or a failed or `409` answer, the filter uses today's `browseTags` over the local list. An empty filter and
   **Most used** always use the local list and usage counts, as today.
3. The status hint says which source answered ("Searching names and descriptions" or "Searching names").

A request still in flight is ignored when its answer comes after a newer query or after the browser closed. The browser's existing close path also clears the timer.
The tests cover the fallback and the cleanup in `tests/*.test.mjs`, with the fetch faked.

### 4.9 Copy formatting

Today the format lives only in ComfyUI's frontend settings `MooBox.TagAutocomplete.ReplaceUnderscores` and `MooBox.TagAutocomplete.EscapeBrackets`
(both on by default). ComfyUI writes them, when the user changes them, to `<user dir>/default/comfy.settings.json`. It stores only values
that differ from the default.

- Manager side: `tagcatalog.format_settings(user_dir)` reads that file without changing it and returns `{spaces, escape}`, with
  `true` for a missing file, a missing key or unreadable JSON. `GET /lm/tags/format` returns it, and the Explorer reads it each time the page opens. The dev server
  has no such file and uses the defaults. This keeps one source of truth, and the manager still imports nothing from ComfyUI.
- Rules, the same as `completion()` in `web/tags.js`: with `spaces`, `_` becomes a space, except in tags matching `^score_` or `^\S{1,2}_\S{1,2}$` (such as `^_^`);
  with `escape`, `(` and `)` get a backslash. Tags are joined with `", "`.
- `ui/src/utils/tagFormat.ts` implements these rules. A shared fixture `tests/fixtures/tag-format.json` (tag, options, expected) is checked by both
  `tests/tags.test.mjs` and a vitest test, so the two copies cannot drift.
- The Explorer shows the format in use under the Copy button ("spaces, escaped brackets: change in ComfyUI settings > MooBox > Tag autocomplete").

## 5. AGENTS.md wording

Append to the manager paragraph, after the sentence about the metadata archive:

> It may also download the two tag catalog files, the Danbooru wiki dataset `kierarkia/danbooru-wiki-2026` and the tag taxonomy
> `Mexes/danbooru-tag-taxonomy`, from Hugging Face at the revisions pinned in `manager/core/tagcatalog.py`, and only when the user presses
> "Download and build tag catalog" in the Tag Explorer; those requests carry no key, token or cookie. It builds from them the tag catalog
> `tags/catalog.sqlite` in its own folder, which it may delete and rebuild at any time; tag notes, favourites and the user's own tag aliases are
> kept in `manager.db`, not in the catalog.

The node-side sentence ("The tag list download is the only node-side exception …") stays: the catalog download is a manager action, and the canvas
only asks the manager over its local routes.

## 6. Licensing and THIRD_PARTY.md

Nothing from the datasets is committed or bundled. The user downloads them and the manager builds a local file. The datasets still go in THIRD_PARTY.md, because the
Explorer shows their content and CC BY 4.0 asks for attribution where it is used. The Explorer's ready state and empty state show the same credit line.

New section for THIRD_PARTY.md:

> ## Data downloaded on request (not bundled)
>
> The Tag Explorer of MooBox LM builds its catalog from two datasets that the user downloads from Hugging Face; nothing of them is committed here.
>
> | Dataset | Use | License |
> | --- | --- | --- |
> | [Danbooru wiki 2026-04-28](https://huggingface.co/datasets/kierarkia/danbooru-wiki-2026) by kierarkia | Tag descriptions, other names, post counts | WTFPL |
> | [Danbooru Tag Taxonomy](https://huggingface.co/datasets/Mexes/danbooru-tag-taxonomy) by Mexes | Aliases, slots, post counts | CC BY 4.0 |
>
> Tag names, aliases, wiki texts and post counts originate from [Danbooru](https://danbooru.donmai.us).

The taxonomy card asks to credit both Mexes and Danbooru, and the line above does that. The wiki dataset's WTFPL covers the collection. Danbooru's own wiki
texts have no stated license; since MooBox neither bundles nor redistributes them, showing them to the user who downloaded them is the same use as
reading them on Danbooru. Add `LICENSES/` texts only if anything from the datasets is ever committed (test fixtures are hand-written instead).

## 7. Optional later step: semantic search

This is not built and not measured here. The evidence and the cost:

- What it would fix: the 12 misses and most of the ranks 11–49 in 3.4. Those are synonym and paraphrase failures ("frightened"/scared,
  "lit by the moon"/moonlight, "camera"/viewer, "uncombed"/unkempt), which is what sentence embeddings handle.
- What to embed: the description, not just the name. The earlier Danbooru Tags MCP project embeds only tag names ("hair over one eye") with
  `intfloat/multilingual-e5-small`. For queries that paraphrase the name, that works. For the hard cases here it has little to work with:
  `jitome`, `ahoge`, `zettai_ryouiki`, `tsurime`, `underlighting` or `:3` say nothing in their names, and the FTS misses above are exactly the
  tags whose meaning is only in the description. A later step should embed "name: summary" (passage prefix) for the about 52,000 described general tags.
- Cost on the CPU: multilingual-e5-small has 118M parameters (about 470 MB fp32, about 120 MB as int8 ONNX). The MCP project measured 70–100 ms per
  uncached query on 100k names on the CPU (`PERFORMANCE.md` there). Embedding 52,000 short passages once is a few minutes on a desktop CPU (an estimate,
  not measured). The vectors take 52,000 × 384 × 4 bytes = 80 MB (20 MB as int8), and an exact search over them with numpy takes milliseconds. A smaller English-only
  model (all-MiniLM-L6-v2, 22M parameters, about 90 MB) is faster and fits an English-only search better.
- Dependencies: ComfyUI's environment has torch 2.14, transformers 5.27, tokenizers and numpy. The manager must not import ComfyUI, and its
  `core/` is pure Python, but importing torch and transformers is not importing ComfyUI. The dev server and the manager's CI would then need them,
  or the feature must switch itself off when they are missing. sentence-transformers and LanceDB are not installed and are not needed.
- Network: the model download would be one more AGENTS.md exception (a pinned Hugging Face revision, user-started, like the catalog).
- Combining: FTS5 stays the first stage for names and exact words; the embedding score is mixed into the re-rank of step 4 in 4.5 and adds
  candidates. To decide it, add a mode to the prototype evaluation and run the same 103 queries and the held-out half before writing product code.

## 8. Rejected alternatives

| Alternative | Why not |
| --- | --- |
| The catalog as tables in `manager.db` | That file is backed up and long-lived; a 45 MB rebuildable index does not belong there. |
| Searching in the browser (load the wiki into the page) | 135 MB of source and no stemming or bm25. The canvas browser would also need the data without the manager. |
| FTS5 with AND (the default) | Top 10 for 17 % of queries. |
| Plain OR with bm25 | Top 10 for 58 %. Obscure tags with one matching word win. |
| Hand-written synonym list | Helped dev, not test (MRR 0.608 to 0.605). |
| Taxonomy slot as a search column | No gain (MRR 0.597 vs 0.600). Shown in the UI and kept as a filter field instead. |
| NEAR / phrase bonus | Twice the query time, no gain. |
| Trigram FTS5 for names | 16–19 MB for no gain over porter prefix queries (16/20 vs 18/20). |
| Descriptions only for general tags, other tags kept | bm25 length normalisation made results worse (MRR 0.587 to 0.527). |
| Including the local tags.csv in the build | Fixed scope is Danbooru only; adds about 48,000 rarely used tags and changes no result. |
| Gelbooru 1.39M list | Out of scope; no descriptions. |
| Full wiki page as search text | The Related tags and See also lists would make each tag match its neighbours. |
| Embeddings in v1 | 120–470 MB model, torch in the manager, another download exception; FTS5 already reaches 76–80 % top 10. See section 7. |

## 9. Implementation plan

Small commits; each runs the tests documented in README.md. The ui changes leave `ui/dist` for one rebuild at the end of the slice.

**Slice 1: catalog, search route, Tag Explorer** (phases 1 and 2 merged)

1. `Add tag catalog builder`: `manager/core/tagcatalog.py` with the DText cleaner, the merge, `build(wiki_path, taxonomy_path, out_path)` and `meta`. Tests with small
   fixtures cover the cleaner cases in 3.2, the merge rules and refusals, the swap, and that a failed build leaves the old catalog in place.
2. `Add tag search`: `search()` and `detail()` as in 4.5. A test checks the ranking rules on a fixture catalog: an exact name comes first, the word share comes before post count,
   and the category filter applies.
3. `Add tag_notes state table`: `db.py`, `backups.py` (`STATE_TABLES`), notes upsert, `user_terms` refresh after build and edit; backup/restore test.
4. `Add tag catalog download and routes`: pinned sources, `fetch_plain` with tracking, sha256 check, `tag_routes.py`, `Context.tags`, registration;
   route tests with the dev server and a fake download (no network in tests).
5. `Add tag format reading`: `format_settings(user_dir)` and `GET /lm/tags/format`; tests for a missing file, missing keys, broken JSON and set values.
6. `Add Tag Explorer page`: route, rail entry, `api/tags.ts`, `TagsPage.vue`, `utils/tagFormat.ts` with the shared fixture, i18n strings, and vitest tests for formatting,
   selection, copy and the empty, building and ready states.
7. `Update AGENTS.md, THIRD_PARTY.md and README for the tag catalog`: the wording of sections 5 and 6, the README feature line, a `docs/verify-in-comfyui.md` checklist.
8. `Rebuild ui/dist`.

**Slice 2: canvas tag browser**

9. `Search tag descriptions in the tag browser`: `web/tagmodal.js` (probe, status, debounced remote search, fallback, stale-answer guard),
   tests for manager off, no catalog, `409`, removal while a request is in flight; check by hand in Nodes 2.0 and the classic view, and in the light theme.

**Later, optional**

10. A semantic re-rank, decided by adding it to the evaluation first (section 7).

## 10. Open questions, with the default used if there is no answer

1. **Explicit tags.** The data has no rating, and explicit tags show up for innocent queries ("body"). Default: no filter in v1. A later
   option is a hide list built from the taxonomy (`slot` values such as `pose:physiological` cover many of them), off by default.
2. **Multi-user ComfyUI.** The format is read from `<user dir>/default/comfy.settings.json`. With `--multi-user`, each user has their own settings file and
   the manager cannot tell which one belongs to the page. Default: always the `default` user.
3. **Full description in the detail flyout.** The contentless FTS table cannot return the text. Default: store the cleaned description (capped at 600
   characters) in a plain `descriptions(id, text)` table too. That adds about 10 MB; without it the flyout shows only the summary.
4. **Character and artist tags.** They are in the catalog (General is the default filter). Default: kept, because character searches by look ("white hair
   girl from …") are plausible. Leaving them out would save about 20 MB.
5. **Dataset updates.** Default: new revisions come only with a MooBox release (pinned revision and sha256); no update check.
6. **Downloaded sources after the build.** Default: kept (144 MB) so that a rebuild after a format change needs no download. The alternative is to delete them and download again on Rebuild.

## Reproducing

The prototype scripts are outside the repository (scratchpad of this session) and are not part of the pack: `merge.py` (sources to merged JSONL),
`dtext.py` (cleaner), `build_lean.py` (catalog variants), `evaluate.py` (modes, dev/test split, failures), `names_eval.py`, `coverage.py`. Run with
`python -I`, paths as arguments. The split column of `tag-discovery-eval.tsv` is `sha1(query) mod 2`.
