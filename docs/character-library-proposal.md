# Character library: proposal

Save a character once (appearance, outfits, LoRAs and reference images) and use it in every workflow. MooBox LM holds the library and the editor;
a node on the canvas puts a saved character into a workflow.

Status: approved on 2027-01-01 with the recommendations of section 9; the owner added that characters and recipes are part of the backups. Slices 1 and 2 are built; slice 3 is not.

## 1. In short

- MooBox LM gets a **Characters** page beside Preset Stacks.
- A character has always-on appearance tags, a choice of outfits, a description in sentences, negative tags, its own LoRAs and reference images.
- The **Character** node works like Load LoRA Stack: it runs from a copy saved in the workflow, so it also works with `MOOBOX_MANAGER=0` and an old
  workflow gives the same result after the character was edited. **Refresh** takes over the changes.
- The prompt nodes get one optional `character` socket, so one wire carries tags and sentences and each node takes what its model understands.
- It ships in three slices. The first needs no new node and is useful on its own.

What keeps a character consistent, strongest first: a LoRA, a reference image on a model that can use one, a fixed set of tags. The library stores all
three. It makes the input the same every time; how closely the picture follows it still depends on the model.

## 2. What a character holds

| Part | Contents | Used for |
| --- | --- | --- |
| Name, tags, pin, notes | For finding it back | The library only, never in a prompt |
| Face and hair | Tags, weights allowed: `silver hair, (heterochromia:1.2)` | Every prompt, and alone for a face detailer |
| Body | Tags: build, tail, tattoo | Every prompt |
| Outfits | Any number of named sets, each with tags and an optional sentence; one is the default | The one chosen in the node, or none |
| Description | Sentences | Models that read sentences, such as Anima and Krea 2 |
| Negative | Tags that keep coming back wrong | The negative prompt |
| LoRAs | The entries of a Preset Stack: strengths, on/off, word choices | `LORA_STACK` |
| Images | Files with a role: sheet, face, full body, other; optionally tied to an outfit | The cover in the library, reference input in a workflow |

Choices behind this:

- **Face and body apart.** A face detailer should get the eyes and hair, not the boots. Splitting later would mean sorting every saved character again.
- **Pose, expression and scene are not part of a character.** They change per picture and stay in the prompt or a wildcard.
- **An own list of LoRAs, not a link to a Preset Stack.** A linked stack can be edited for another purpose or deleted. **Copy from Preset Stack** fills the
  list. A LoRA for Anima and one for Illustrious can stand in the same list: the loader's `family` setting already picks the right ones.

## 3. Storage

One JSON file per character with its images beside it, as recipes do:

```text
<user folder>/moobox/characters/
  <id>.character.json
  <id>_<first 16 characters of the image's sha256>.png
```

- The files are the truth. A setting `characters_path` can move the folder, for example to a place two systems share.
- No table in `manager.db`, so no new schema version. The service keeps the parsed files in memory and reads one again
  when its size or time changed. Measure this with 500 characters before adding a cache table.
- An image is never overwritten: a new picture gets a new name, so a saved workflow keeps pointing to the picture it was made with.
- Each file has a `revision`. It rises with a change that affects a prompt, a LoRA, an image or the name, not with a pin, a tag or a note. A save with an old
  revision is refused with 409, as for stacks.
- Delete goes through the staged deletes of recipes (`manager/core/batches.py`), with Undo and the trash. Its manifests accept only `model` and `recipe`
  now and need the kind `character`.
- Characters and recipes are part of every backup, with their images. Such a backup has manifest version 2, which an older MooBox LM refuses as too new; older
  backups still restore. Images go in while the backup stays under a limit, the JSON files always. A restore adds and replaces, and never deletes a recipe or
  character the backup does not hold. Every automatic backup holds all images, so the space they take counts once per backup kept.

Alternative considered: a table next to `lora_stacks`. It is less code for the text, but the images need files anyway, and the record and its images could then
get out of step.

## 4. MooBox LM

**Characters page** (`/characters`, in the rail after Preset Stacks): cards with the cover image, name and tags on the left, the editor on the right, with
search, tag filter, pin and sort. On a phone the list and the editor take turns, as on the Preset Stacks page.

**Editor**, top to bottom: images with their roles, face and hair, body, outfits as tabs, description, negative, LoRAs (the rows of the stack editor), and a
bar at the bottom with the text the character gives for the chosen outfit. Every change is saved at once. Images are dropped, pasted or picked; the NSFW
level of each follows the blur settings.

**Starting a character:**

1. Empty.
2. **Paste a prompt** or **From recipe**. The tags are divided over face, body, outfit and "left out" with the groups of the tag catalog; the user moves what is
   wrong before saving.
3. Slice 3: from an image with metadata, or from a LoRA (name, preview, LoRA entry).

Division of 84 common tags, picked by hand for this check, with the built catalog and one extra rule (`*_hair` and `*_eyes` go to face, because
`silver_hair` has no group):

| Check | Right |
| --- | ---: |
| Appearance, outfit or left out | 77 of 84 |
| The same, with face and body apart | 68 of 84 |

The catalog has one group for freckles, horns, tails and build (`appearance:anatomy`), so it cannot tell face from body there. That needs a short list of
face words of our own, and the step must stay a proposal the user confirms. `1girl` and `solo` are left out on purpose: they describe the picture. Without a
catalog every tag lands in one unsorted list.

**Using it without a node:** **Send to ComfyUI** sends the tags to a prompt node and the LoRAs to a loader through the sends that exist today; **Copy** copies the text.

**Elsewhere:** characters appear in the global search. Slice 3 lists in the details of a LoRA the characters that use it.

## 5. Nodes

### Character (MooBox), `MooBoxCharacter`

Shows the cover, the name, an outfit choice (with **No outfit**) and **Choose**, **Refresh** and **Edit**, with the same **changed in library**, **not in library**
and **missing** marks as Load LoRA Stack. The saved value holds the whole character without image data, so the outfit can change without the manager. It is the widget `character_data`.

| Output | Contents |
| --- | --- |
| `character` | Everything below in one wire, for the MooBox prompt nodes |
| `LORA_STACK` | The LoRAs, after those of an optional `lora_stack` input |
| `tags` | Face, body and outfit |
| `face_tags` | Face and hair only, for a detailer |
| `description` | The sentences, with that of the outfit |
| `negative` | The negative tags |

The plain text outputs are for nodes of other packs. There is no `trigger_words` output: the loader that applies the `LORA_STACK` gives the words, and only
those of the LoRAs its `family` lets through.

### The `character` socket

Optional, added last. It is a socket and not a widget, so saved `widgets_values` keep their meaning and `migrate_workflow.py` needs no conversion.

| Node | What it takes |
| --- | --- |
| Illustrious Tags | `tags`, ordered with the rest |
| Anima Prompt | `tags`, and `description` in front of `natural_text` |
| Tag + Text Prompt | `tags` and `description` |
| Prompt Encode | `negative` only, added to `negative_text` in the mode `text` |

- One rule: the nodes that build a prompt add the positive part, the encoder adds the negative part. Nothing is added twice when both are connected.
- The `tags` output of Anima Prompt includes the character, so Anima to Illustrious carries it into the refine stage without a second wire.
- The character comes before the node's own tags. A tag that is already in it is dropped further on, also when it is written with another weight or with
  underscores, so a trigger word such as `long_hair` does not repeat `(long hair:1.2)`. `format_tags` compares the exact text today, so `core/charactertext.py` compares with `tag_key`.

### Character Image (MooBox), `MooBoxCharacterImage`

Takes `character` and a role (sheet, face, full body, other) and outputs `IMAGE`, for the reference, IP-Adapter, ControlNet or edit node of the user's choice. It is a
node of its own, so a character without images never stops a workflow that does not ask for one. It picks the image of the chosen outfit first, then one
without an outfit. When there is none, the run stops with a message that names the character and the role.

The node builds the file name from the id and hash in the workflow, after checking that both are plain hex, and reads only from the characters folder. A
workflow from someone else can therefore not point it at another file. Without the manager it finds the folder through the saved settings file.

### Typical wiring

```text
Character ─ LORA_STACK ─→ LoRA Loader (family Anima) ─ trigger_words ─→ Anima Prompt ─ prompt ─→ Prompt Encode
    ├────── character ─────────────────────────────────────────────────→ Anima Prompt
    ├────── character ──────────────────────────────────────────────────────────────────────→ Prompt Encode
    ├────── LORA_STACK ─→ LoRA Loader (family SDXL) ─→ refine stage
    └────── face_tags ──→ face detailer
```

### Reading it back

- Save Image must work out the prompt and LoRAs behind the new node: `VALUE_NODES`, `LORA_NODES` and `stack_contents` in `image_metadata.py`, and the
  four prompt nodes there.
- The usage count needs `usageBody` in `web/bridgestate.js`.
- A file name token `%character%` lets Save Image Advanced sort pictures per character.

## 6. Slices

| Slice | Contents | Done when |
| --- | --- | --- |
| 1. Library | Storage, routes, Characters page, images, paste a prompt, from recipe, sends with the existing routes, global search, characters and recipes in the backups | A character made from a recipe can be sent to a prompt node and a loader, and survives a restart, a delete and an Undo |
| 2. Node | Character, the `character` sockets, metadata, usage count | The same character runs through an Anima and Illustrious workflow with one Character node, also with the manager off |
| 3. Images and shortcuts | Character Image, **Add to character** on the image nodes, from image or LoRA, `%character%`, export and import of one character, the characters of a LoRA | A generated sheet goes from the canvas into the library and back into a workflow |

**Add to character** lets the browser fetch the picture from ComfyUI and upload it, so the manager needs no access to the output folder. An export leaves out
the workflow and prompt inside the images unless the user keeps them.

## 7. Work per slice

**Slice 1**

- `manager/core/characters.py`, `manager/http/character_routes.py`: list, detail, create, update with revision, duplicate, delete, images, draft from a prompt.
  The entry, name, tag and revision checks of `stacks.py` move to a place both can use.
- `manager/core/backups.py` (recipes and characters), `manager/core/batches.py` (kind), `manager/core/settings.py` (`characters_path`), `manager/core/doctor.py` (folder check).
- `ui/src/`: `CharactersPage.vue`, `useCharacters.ts`, `api/characters.ts`, navigation, search, texts. `StackEntryRow.vue` is reused.
- Image uploads follow the example images: the type is read from the content, with a size limit. Images only, no video.
- Tests: storage, edits from two tabs, unreadable files, uploads, delete and Undo, the split, the route coverage list and the page.

**Slice 2**

- `nodes.py`, `manager/core/charactertext.py`, `image_metadata.py`, `__init__.py`; `web/character.js`, `web/characterstate.js`, `web/css/character.css`. The copy,
  Refresh and status logic of `web/stack.js` is shared through `web/librarywidget.js`, not copied.
- Tests in Nodes 2.0 and the classic view: undo, copy and paste, a removed node, subgraphs, API prompts, the manager off.

**Slice 3**

- `MooBoxCharacterImage`, a menu entry on the image nodes, the import check, the token.

Every slice updates the README, `docs/nodes.md` and `CONTRIBUTING.md`.

**Rules to change in `AGENTS.md`:**

- The list of files the manager writes gets "character files and their images".
- The `LORA_STACK` rows stay as they are. `MOOBOX_CHARACTER` is a MooBox-only type, like `LORA_STACK`.
- Characters make no Internet request. The assistant gets no character tools in these slices.

## 8. Not included

- **Several characters in one picture.** Two sets of tags in one prompt mix, whatever the library does. That needs regional prompting and a plan of its own. LoRA stacks
  of two Character nodes can already be chained.
- **Making tags from a picture without metadata.** This needs a tagging model.
- **A node that draws a character sheet.** That is a workflow, and it can be made after slice 3.
- **LoRAs per outfit.** Can be added later without changing saved characters.

## 9. Decisions of the owner

| Question | Decision |
| --- | --- |
| Files per character, or rows in `manager.db`? | Files |
| Face and body as separate fields? | Yes, for the detailers |
| Own LoRA list, or a link to a Preset Stack? | Own list, with copy from a stack |
| A `character` socket on the prompt nodes, or text outputs only? | Both |
| Is the page always on? | Yes, as Preset Stacks |
