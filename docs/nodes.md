# MooBox nodes in detail

What each node does, what it stores in the workflow and how it behaves at the edges. The [README](../README.md) has the short
overview and the table of inputs and outputs.

## MooBox / LoRA

- **LoRA Loader (MooBox)**: type a name, click a result or press Enter. The results close when you click elsewhere or press Esc,
  and open again when you return to a search field that still has text. A search without matches names the **family** filter
  when one is set, and picking a LoRA you already have says "Already in the list".
  Cards show a small preview (larger while you hover it; left out for a LoRA without one), the file name and folder, with clear on/off switches;
  × removes a LoRA. A LoRA whose saved folder does not exist here is found by its file name in any folder, so a workflow
  works on two systems with different LoRA folders; the card keeps showing the saved folder. A card says **missing** when
  there is no file with its name, or several and none in the saved folder; the LoRA stays in the list and in the saved workflow. The labelled Model and CLIP strengths can be tied together with **Linked**.
  A LoRA you add starts with the recommended strength and CLIP strength from its usage tips in MooBox LM. Without a recommended CLIP strength, CLIP
  is equal to the strength; without any recommendation, without the manager, or when it does not answer within two seconds, both are 1 and linked. A LoRA that is
  already in the list keeps its strengths, and a recipe brings its own.
  When CLIP differs from the strength, the card shows it as **CLIP** with the value beside the strength, also while the CLIP settings are folded.
  **No CLIP** on a card means that the file has no text encoder part, so its CLIP strength does nothing. This is read from the file itself, also with
  `MOOBOX_MANAGER=0`; a file that cannot be read or has names MooBox does not know gets no label. Load LoRA Stack and Character show the same label.
  Existing different strengths are left unchanged when a workflow loads.
  In a strength field Up and Down change the value by 0.05; text that is not a number puts the last value back.
  Every action is its own undo step, and holding an arrow key is one step.
  **↗ Manager** opens the selected LoRA in MooBox LM, the way the MooBox LM button setting says (overlay, sidebar panel or new tab).
  If several files share a name, you can pick the right folder.
- **Trigger Words (MooBox)**: connect the loader's `trigger_words`. Toggle whole groups
  or single words and adjust the group weight if you like.
  Groups that temporarily disappear keep their selection when they come back;
  **Forget N absent** removes those saved selections.
  When the connected loader is bypassed or muted, no trigger words are output.
  The source input is collapsible; active counts stay visible.
- **LoRA Loader + Triggers (MooBox)**: the loader and the trigger words in one node. It has the loader's
  search, Quick Pick, details, reordering, strengths and **family** filter, and takes **Send to ComfyUI**
  like the loader. The eye button on a card shows the trigger words of its LoRA as pills: click a word to switch it
  on or off and set its weight next to it. The count beside the button, such as 0/5, says how many of the words are on,
  also while they are hidden. A group of several words (one trained-words entry with commas)
  has its own switch and **Group** weight. The words come from the metadata of the
  LoRA. Own words that an older workflow added to a LoRA keep working, and × removes them. Words of a LoRA that is
  switched off are dimmed and left out. **Output** at the bottom shows the text the node sends, with a
  copy button and the number of LoRAs and words that are on.
  The eye button on a card hides or shows that LoRA's words in the node; hidden words keep their choices
  and are still output (`wordsHidden` in the `loras` value). A card you have not touched follows the
  setting **Hide trigger words by default** (MooBox, on by default). The arrow next to **Output** folds the panel
  away (saved on the node, not in the workflow's widget values).
  `default_active` sets whether word groups you have not touched start off (the default) or on; choices
  you made are kept. `trigger_words` is the chosen text, ready for a prompt node: the words of each LoRA
  in list order, joined with commas, weights written as `(word:1.2)`. The choices are stored per LoRA in
  the `loras` value (`selection`, next to `words`), so removing a LoRA forgets them. An entry saved
  without words gets the words read from its file after the first run. It never writes to a connected
  Trigger Words node. Save Image Advanced and the usage count of MooBox LM read this node like the loader.
- **`lora_stack` on both loaders**: LoRA Loader and LoRA Loader + Triggers take an optional `LORA_STACK`
  input (the last socket). Its LoRAs are applied first, with the strengths of the stack, then the node's own
  list; they count in `loaded_loras` and `trigger_words`. The stack's LoRAs bring their word choices from
  the Preset Stack, so both loaders output the same words for them as the Load LoRA Stack node (a LoRA
  without choices gives all its words, groups the choices do not know start on). **Known limit:** these
  choices cannot be changed in the loader, and there is no per-workflow override. Change them on the Preset
  Stacks page and press **Refresh** in the stack node, use a copy of the stack, or filter the words with
  Trigger Words. The node's own LoRAs keep their own choices (and `default_active`). A missing file is reported when the prompt runs, since a
  connected input is not known during validation. It is a socket, not a widget, so saved `widgets_values`
  keep their meaning and no conversion is needed. A Load LoRA Stack node with `model` and `clip` connected
  already applies its LoRAs; if its `LORA_STACK` also goes into a loader, those LoRAs are applied **twice**.
  Use a Load LoRA Stack node without `model` and `clip` for that, and chain several through `lora_stack`.
  **One stack for two models:** with **family** set on a loader, it applies only the LoRAs of the
  incoming stack that belong to that family, plus files whose family cannot be read; with *Any* it applies
  all of them, as before. A Preset Stack can so hold a character LoRA for Anima and one for Illustrious,
  each with its own strength and word choices: connect the same `LORA_STACK` to a loader with family
  *Anima* on the base model and to one with *SDXL* on the refiner. The node's own list is never filtered.
  The filter recognises Anima LoRAs of every size and format, so a loader set to another family leaves out
  Anima LoRAs that it applied before because their family could not be read. *SDXL* also covers LoRAs for
  Stable Diffusion 1.x and 2.x, although the MCP check of a workflow tells them apart and warns when they meet an SDXL model.
- **Load LoRA Stack (MooBox)**: loads a Preset Stack of MooBox LM. **Choose** lists the stacks of the
  library and copies the picked one into the node; the node runs from that copy (the `stack` value: id,
  name, revision and the LoRAs with strengths, on/off and their trigger word choices), never from the manager, so it also works with
  `MOOBOX_MANAGER=0`, in API prompts and gives the same result later. When the workflow loads, the node
  compares the copy with the library once: **changed in library** means the stack was edited there
  (its LoRAs, strengths, word choices or name; a pin or a tag is not an edit),
  **not in library** that it was deleted, **missing** that a LoRA file is not found. Nothing changes until
  you press **Refresh from MooBox LM** (undo restores the old copy). **Choose** and **Refresh** also tell the
  manager that the stack was used now, for the order **Last used** on the Preset Stacks page; that is not an
  edit and the node works the same when the manager does not answer. **Edit** opens the stack in MooBox LM
  the way the MooBox LM button setting says. MooBox LM finds a LoRA of a stack by its hash, then by its saved folder and name, then by its file
  name when only one LoRA in the library has it. LoRAs that are off are not applied and not passed on. `model` and `clip` are optional.
  There are two ways to wire it, and a stack should use only one of them. **A:** connect `model` and
  `clip` and use the node's `MODEL` and `CLIP` from there on; chain several stacks through them. `LORA_STACK`
  is not needed. **B:** leave `model` and `clip` empty and connect `LORA_STACK` to the `lora_stack` input of
  a loader, which applies the stack first and then its own list (use this when the workflow also has LoRAs of
  its own in a loader); chain several stack nodes by passing `LORA_STACK` on. Without `model` and `clip`
  nothing is loaded, the `MODEL` and `CLIP` outputs are empty and must not be connected, and the node only
  passes on `LORA_STACK` and the trigger words. With `model` and `clip` connected **and** `LORA_STACK` going
  into a loader, the LoRAs are applied twice.
  `LORA_STACK` is a list of `(name, model strength, clip strength, word choices)` for the MooBox nodes;
  nodes of other packs that take three values per row cannot use it. A connected
  `lora_stack` comes first and is passed on, not applied. `trigger_words` holds the words switched on for
  each LoRA on the Preset Stacks page of MooBox LM (open a row's **words** to switch groups and single
  words, or all of them at once; the bar **Trigger words output** at the bottom of the stack shows the resulting text); a LoRA without choices outputs all words of its file, and words added to the file later start on.
  The node shows **N words off** on a LoRA with words switched off; words are chosen in MooBox LM, not in the
  node, and **Refresh** brings changed choices into the copy. Choices for words the file no longer has are
  kept until you press **Forget them**. `loaded_loras` works like the loader's. Sending a stack to a LoRA Loader node (Quick Pick or **Send
  to ComfyUI**) adds LoRAs and strengths only; that node keeps its own word choices. Without the manager the node shows its copy only. Save Image Advanced counts a stack node
  without `model` and `clip` once, through the loader that applies its `LORA_STACK`; the usage count of
  MooBox LM names each LoRA once per run.
- **Image Compare (MooBox)**: connect two or more images (a new input appears
  automatically). Use the A and B dropdowns to choose which two to compare
  (⇄ swaps them; the first two connected are the default) and pick a mode:
  **A/B**, **Slider**, **Blend**, **Difference** or **Blink**
  (ⓘ explains the chosen mode). Run the workflow to compare. The results are not stored
  in the workflow: reloading it (also undo) shows them again only after the next run.

## MooBox / Utility

- **Seeds (MooBox)**: manage up to 16 seeds, each with its own `seed_N` output
  (always at least one). Every row has:
  - a seed field. The icon inside it opens a menu with what happens after a run:
    **Fixed**, **Increment**, **Decrement** or **Randomize**;
  - **🔁** random each time (`-1`);
  - **✨** pick a new random seed once and keep it;
  - **♻** use the last used seed (hover to see the value);
  - **×** remove the row.

  The **All seeds** box above the rows applies 🔁, ✨ or ♻ to every row at once.
  Every action is its own undo step; an **All seeds** button is one step for all rows.
  `-1` is replaced when the workflow is queued, so image metadata contains the real seed
  (also for Seeds nodes inside subgraphs). Only `-1` means random; other negative values are refused.
  Seeds advance only after ComfyUI accepted the prompt. A prompt sent through the API that
  still holds `-1` gets a new random seed from the server on every run. Save Image (MooBox), Save Image
  Advanced (MooBox) and ComfyUI's own Save Image record the seed that was drawn; the prompt in ComfyUI's
  `/history` and a workflow sent along in `extra_pnginfo` keep the `-1`.

- **Groups Toggle (MooBox)**: one switch per group in the workflow. Switching a group off
  bypasses (or mutes, via `action`) its active nodes; switching it on makes the nodes in that mode
  active again, so a node muted inside a bypass group stays muted. A node you bypassed by hand inside
  a bypass group cannot be told apart and is switched on as well.
  One switch is one undo step for all nodes in the group.
  `match_title` (a case-insensitive substring or regular expression) and `match_colors` (ComfyUI color names or hex,
  comma separated) limit the list, `sort` is by position or alphanumeric, → jumps to the group.
  `match_title`, `match_colors` and `sort` are advanced inputs. The node grows when the list needs more room and
  keeps a height you gave it by hand; it never shrinks by itself.
  `root graph` (default on) lists the groups of the graph the node is in. Switched off, it lists the groups
  inside subgraphs instead, with the subgraph name above them, so a detailer group can be switched from
  the root view; the `subgraph` list (filled in by the editor) limits that to one subgraph and the
  subgraphs inside it. A subgraph used by several nodes is one shared definition, so switching its
  groups affects every copy.
  A group counts as on while at least one of its nodes is active. The node itself never runs
  and is never toggled by its own group.

- **Image Switch (MooBox)**: outputs `on_true` or `on_false` depending on `switch`. Only the
  selected branch runs, and the other branch need not be connected; if the selected branch is not
  connected, the run stops with a clear error naming that input. Unlike the core If/Else Switch its types are fixed to IMAGE, so running
  the workflow does not change the saved workflow.

- **Img2Img Pass (MooBox)**: one img2img stage: VAE Encode, KSampler and VAE Decode with the
  native nodes and the same settings as KSampler. The seed has no control after generate; connect
  it from Seeds. Switch `enabled` off to pass the image through unchanged; model, conditioning and
  VAE are then not evaluated.

- **Union ControlNet Stack (MooBox)**: stacks up to four locks of one union ControlNet (from a
  normal Load ControlNet Model) on `positive` and `negative`. Each `lock_N` is off or a union type;
  choosing a type shows its `image` input and `strength`, `start_percent` and `end_percent`. Locks
  run in order with the native Set Union ControlNet Type and Apply ControlNet, each on the
  conditioning of the previous one, so the result matches that chain of nodes. A lock without an
  image does nothing, and strength 0 is skipped as in the native node. `vae` is optional, as in
  Apply ControlNet. The image stays connected when you switch types, but `off` removes it. A type
  remembers its own values while you switch types; after a reload only the chosen type's values remain.

- **Upscale Refine (MooBox)**: one upscale stage with the native nodes: Upscale Image (using
  Model) with the upscale model chosen in the `upscale_model` list, Upscale Image By (`scale_by` 0.5 turns a 4x model
  into 2x), then VAE Encode, Latent Multiply (`latent_multiplier`), KSampler and VAE Decode. Switch
  `refine` off to keep only the model upscale and scaling. With a union ControlNet on `control_net`
  and `tile_strength` above 0 (`tile_*` and `latent_multiplier` are advanced inputs), a tile lock (Set Union ControlNet Type `tile` and Apply ControlNet on
  the scaled image) is applied to the conditioning first. Switch `upscale` (the first setting, which replaced `enabled`) off to skip the upscale model and
  `scale_by` and only refine; with `refine` off as well the image passes through unchanged. A workflow saved with `enabled` off
  now has `upscale` off and still refines: switch `refine` off too, or bypass the node. The workflow converter (`migrate_workflow.py`) puts the old `enabled` value in `upscale`, so the same applies to a converted node. Inputs a setting does not use (model, conditioning, VAE,
  ControlNet) are not evaluated.

- **Two-Stage Sampler (MooBox)**: based on Auryg's Krea 2 Two-Stage Sampler. Two models share one
  noise schedule: stage 1 (for example a raw model with many steps) runs `handoff_percent` of its
  steps, stage 2 (for example a turbo model with few steps) finishes from the nearest sigma of its own
  schedule. Each stage has its own steps, CFG, sampler and scheduler; `stage2_positive` and
  `stage2_negative` default to the stage 1 conditioning. `handoff_percent` 0 runs only stage 2, 100
  only stage 1. With `upscale_by` other than 1, stage 1 ends fully denoised, the latent is resized
  and stage 2 adds fresh noise at the handoff sigma. At `stage2_cfg` 1 the stage 2 negative is
  zeroed, so give the raw stage a real negative prompt (a zeroed negative at CFG 4 makes its output grainy). Sigmas come from KSampler and sampling runs through Sampler Custom, so a model that needs
  a special sampling setup (such as the Krea 2 shift) needs a model sampling node in front of each
  model input, for example Krea 2 Model Sampling.

- **Krea 2 Model Sampling (MooBox)**: sets the sampling shift of a Krea 2 model. `raw_dynamic` follows
  `width` and `height` (a straight line from shift 0.5 at 256 image tokens to 1.15 at 6400 tokens; it is not capped, so a bigger or smaller picture goes beyond that range), `turbo_fixed` pins it to
  1.15 and `manual` uses `manual_shift`; only the fields of the chosen mode are shown. Put it in front of the model inputs of the Two-Stage Sampler,
  with the sampling size for the raw model and `turbo_fixed` for the turbo model.

- **Illustrious Resolution (MooBox)**: pick one of seven sizes (1024 x 1024 and three portrait and three
  landscape sizes, for example 832 x 1216) and get `width` and `height` as numbers, for an Empty Latent Image.

- **Preview Image (MooBox)**: one `images` input, like the ComfyUI Preview Image node. Every image of a batch
  (for example from a detailer) first shows as a grid of thumbnails; click one to enlarge it, then use the
  arrow buttons to step through the batch or the grid button to go back to all thumbnails. A single image
  is shown directly, without buttons. The resolution (width x height) sits in a badge on the image. Previews go to the temp folder and are not
  stored in the workflow. Switch on **add to assets** (off by default) to also list them in the assets panel.

- **Preview Images (MooBox)**: connect one or more images (a new input appears automatically);
  every image of every input, batches included, first shows as a grid of thumbnails in input order.
  Click one to enlarge it; the arrow buttons then step through them and wrap around at the ends, the counter
  shows the position and the grid button returns to the thumbnails. A single image is shown directly.
  A new run starts at the first image again. Like Image Compare, the previews are not stored in the
  workflow and only show again after the next run.
  Switch on **add to assets** to also add the images to the assets panel; in the classic view
  they then also show as ComfyUI's own preview.

- **Save Image Advanced (MooBox)**: saves PNG, JPEG or WebP with metadata that MooBox LM's recipe import
  and Civitai read. It walks the prompt graph upstream from `images` to the base sampler (KSampler,
  KSamplerAdvanced, SamplerCustom, SamplerCustomAdvanced, an enabled Img2Img Pass or Upscale Refine with `refine` on; the highest denoise wins, so hires and
  detailer passes do not replace it), the prompt texts, clip skip, the LoRA loaders (core, MooBox,
  other common loader and stacker nodes, rgthree Power Lora Loader, `<lora:name:weight>` tags in the prompt) and the
  checkpoint or diffusion model. LoRAs of a Load LoRA Stack or Character node count through the loader that gets their `LORA_STACK`, with
  the trigger words and the **family** choice of that run. Fields it cannot work out are left out; connect the optional
  `positive`, `negative`, `loras` or `checkpoint` inputs to set those yourself. Seed, steps, CFG,
  sampler and scheduler always come from the sampler in the graph. It writes:
  - A1111 `parameters` with `Hashes` and `Civitai resources` (`save_with_metadata`, `add_loras_to_prompt`, `additional_data`);
  - the ComfyUI prompt and workflow (`embed_workflow`); dragging a PNG or WebP into ComfyUI restores the graph (ComfyUI
    does not read it from a JPEG). A JPEG that cannot hold them all drops the prompt, then the workflow;
  - a `Recipe metadata` block with the LoRAs, checkpoint and settings (`recipe_metadata`).

  Hashes come from a `<model>.sha256` file, the `<model>.metadata.json` sidecar, or are computed
  once and kept in `user/moobox/model_hashes.json`; Civitai ids only from the local
  `.metadata.json` or `.civitai.info`. Nothing is downloaded and model folders are never written.
  `filename_prefix` takes subfolders and the tokens listed in its tooltip (`%character%` is the name of the Character node behind the image, so
  `%character%/%date%` sorts pictures by character; without a character that folder is left out); `counter` off with
  `overwrite` off adds `_0001` instead of replacing a file. Switch `save` off to preview in the
  temp folder with the same metadata; the **Save** button then saves the images of the last run,
  named and with the sidecars (`caption_txt`, `save_workflow_as_json`) as a normal save of that run.
  Previews are gone after ComfyUI restarts. Workflows saved before the rename keep working: the
  node id is still `MooBoxSaveImage`.

- **Save Image (MooBox)**: the simple variant, with only `images`, `filename_prefix` and
  `file_format`. Each format shows just its own options: `compress_level` for PNG, `quality` and
  `jpeg_subsampling` for JPEG, `lossless_webp`, `quality` (hidden while lossless is on) and
  `webp_method` for WebP. The defaults match the advanced node, and a format keeps its values while
  you switch back and forth (after a reload only the chosen format's values remain). It reads the
  graph like the advanced node and always saves to the output folder with a counter, the A1111
  parameters, `<lora:...>` tags after the prompt and the recipe block. It does not
  embed the ComfyUI workflow, so dragging its PNG or WebP into ComfyUI does not restore the graph;
  use the advanced node for that, for overrides, sidecars or the Save button. No outputs.

## MooBox / Prompt

Type in a text field of a node (Nodes 2.0 and classic) and suggestions from your
tag list appear, sorted by popularity; aliases are found too. ↑/↓ selects, Tab or Enter
inserts, Esc closes. Not active inside `<lora:...>`. Settings are under
**Settings → MooBox → Tag autocomplete**: on/off, minimum characters, number of
suggestions, spaces instead of underscores (default on; `score_` tags and `^_^` keep
their underscore), escaping `( )` and a trailing comma after the tag.
Start a tag with `@` (explicit artist activation, as in Anima models) and only artist
tags are suggested; the `@` is kept in the inserted text. This needs a list with the
a1111 type column (`tag,1,count,aliases`, type 1 = artist), such as the default danbooru list.
When you leave such a field, extra spaces are tidied (one space after a comma, none before
it or at line edges; tags, order and line breaks are untouched); switch this off with the
setting *Tidy extra spaces*. The Tag Prompt field already formats itself.
The tag list is loaded the first time you type in such a field, not on page load.

- **Character (MooBox)**: puts a character of MooBox LM in the workflow. **Choose** lists the characters with their cover and
  copies the picked one into the node: its tags, outfits, description, negative tags and LoRAs, never the images themselves. The node runs from that
  copy, so an old workflow gives the same result after you edited the character, and it also works with `MOOBOX_MANAGER=0`.
  **Outfit** changes the outfit at any time, also without the manager; *No outfit* leaves it out. **changed in library**,
  **not in library** and **missing** mean the same as on Load LoRA Stack. **Refresh from MooBox LM** takes over the changes and keeps your
  outfit; when that outfit is gone the default one is chosen and the node says so. **Edit** opens the character in MooBox LM.
  A cover rated above your blur setting is blurred.
  Outputs: `character` (all texts in one wire, for the nodes below), `LORA_STACK`, `tags` (face, body and outfit), `face_tags` (face and
  hair only, for a face detailer), `description` and `negative`. The text outputs are for other nodes. The node loads no LoRA itself: connect
  `LORA_STACK` to the `lora_stack` input of a LoRA loader, which also gives the trigger words. A connected `lora_stack` comes first and is passed on.
  Connect `character` to the prompt node **and** to Prompt Encode: the prompt node adds the tags and the description, Prompt Encode adds only the
  negative tags, so nothing is added twice.
  | Node with a `character` input | What it takes |
  | --- | --- |
  | Illustrious Tags | the tags, sorted with the rest |
  | Anima Prompt | the tags, and the description in front of `natural_text` |
  | Tag + Text Prompt | the tags, and the description in front of `natural_text` |
  | Prompt Encode | the negative tags that `negative_text` does not hold yet, after it, with `negative_mode` *text* |

  The tags of the character go before those of the node. A tag that is already there is left out further on, also when it is
  written with underscores or another weight: with `(long hair:1.2)` in the character, `long_hair` in the node is dropped. With `sort` on, the
  result is then sorted as usual. The `tags` output of Anima Prompt holds the character too.
- **Character Image (MooBox)**: gives a picture of the character as `IMAGE`, for a reference, IP-Adapter, ControlNet or edit node. Connect `character`
  and choose the **role**: sheet, face, full body or other. It takes the first picture of that role in the outfit chosen in the Character
  node, else the first one of that role without an outfit. Without such a picture the run stops and says which one is missing. The picture comes from the
  library on this computer, also with `MOOBOX_MANAGER=0`; it is not in the workflow, so someone else who opens the workflow needs the character too.
- **Studio Image (MooBox)**: loads one picture of a design of the Studio of MooBox LM as `IMAGE`. The Studio fills in `design` and `picture` for the
  workflows it runs, and **Open in ComfyUI** in the Studio shows such a workflow. The picture comes from the designs on this computer, also with
  `MOOBOX_MANAGER=0`; when the design or the picture was removed, the run stops and says so. You do not need to add this node yourself: to use a
  character in your own workflow, save the sheet to the character and use Character Image.
- **Add to character…** in the right-click menu of a node that shows pictures (Save Image, Preview Image and the like, of MooBox and of ComfyUI)
  puts a picture of the last run in the character you pick, with a role and an outfit. The original file is added, with the prompt and workflow in it.
- **Tag Prompt (MooBox)**: type in the input field at the top, pick a suggestion
  (or press Enter for your own text) and the tag is added. The text field below stays
  freely editable and formats itself when you leave it: comma + space, no double spaces,
  empty tags and duplicate tags removed. The output is the same formatted text;
  bracket groups such as `(a, b:1.2)` stay intact. The **Browse** button next to the
  input opens a window with the tags of your list: **Popular** (highest count first; the sort next to the filter switches between *Best
  match*, *Most posts* and *Fewest posts*; by posts the filter looks at tag names only) and
  **Most used** (the tags you added most often from the input or this window; the counts
  are kept in this browser only). Type to filter, ↑/↓/←/→ moves, Enter or a click adds
  or removes a tag, Tab switches between the two lists, Esc closes. Only the first
  tags are drawn; more load as you scroll.
- **Tag + Text Prompt (MooBox)**: same tag input plus a `natural_text` input (without
  autocomplete) and an `order` choice: *tags first* or *text first*. Outputs: `prompt`
  (combined), `tags` and `natural_language`. The parts are joined with `, `, or with a
  space if the first part ends in `.`, `!` or `?`.
- **Illustrious Tags (MooBox)**: puts tags in the order of the Illustrious and NoobAI
  training captions: quality/year, count (`1girl`, `solo`), character, series, rating
  (`sensitive`, `explicit`), artist, general, meta. Your order is kept within a group;
  `quality_tags` chooses *front* or *end* for the quality, aesthetic and period tags of
  both families (`bad quality`, `very awa`, `modern`, `year 2024`, ...). `unknown_tags`
  puts tags missing from the tag list *end* (after meta) or *after series*, where LoRA
  trigger words weigh more. `artist_tags` puts the artist *before general* (NoobAI) or
  *after general* (Illustrious). With `sort` off the tags keep your order and only
  doubles are removed. **Sort**, each tag added or switched with **Add a tag…** or **Browse**, and each finished edit
  of the text are their own undo steps. Character/series/artist/meta
  come from the `type` column of the loaded tag list (a1111 format); without that list,
  unknown tags (such as LoRA trigger words) go last, before the quality tags if those
  are at the end. The optional `trigger_words` input is sorted along.
- **Anima Prompt (MooBox)**: a whole prompt for Anima, tags and sentences. The tags go in the order of its model card: quality,
  score (`score_7`), meta, year and rating first, then count, character, series, artist,
  general. Anima barely follows an artist without `@`, so artists of
  the tag list are written as `@name` (also inside a weight, `(@name:1.5)`); a tag you
  wrote with `@` always counts as an artist. Sentences go in `natural_text`, the top field: they
  follow the tags exactly as you wrote them, never sorted or split. The tag field is below it, with
  **Browse** and **Sort** under the tags. `unknown_tags` and `sort` work as on Illustrious Tags and
  are advanced inputs; their defaults (*end*, on) are the order of the Anima model card. A sentence typed in `tags` is split at its commas and
  treated as unknown tags. Outputs: `prompt` (tags, trigger words and sentences) and `tags` (the
  tags of the node itself in the same order, without `trigger_words` and `natural_text`), for a second
  model that has LoRAs and trigger words of its own.
  Illustrious Tags and Anima Prompt have a **Sort** button next to Browse: it writes the tags
  into the field in the order the node sends them, with the node's current settings (also when
  `sort` is off), so you can see and adjust the result. The `trigger_words` input is not part of it.
  Every multiline text input of the MooBox nodes (the tag fields, `natural_text`, `text`, `negative_text`,
  `extra_tags`) and **Edit source words** of Trigger Words is one kind of field: it looks like ComfyUI's
  own text field and follows its text size setting. **Expand**, shown at the top right while the pointer is
  on the field, opens the text in a large editor that can fill the window; Escape, Close or a click
  beside it puts the text back in the field. In Nodes 2.0 the tag widget is made taller or
  shorter with the handle that shows under it on hover, down to 120 pixels.
- **Anima to Illustrious Tags (MooBox)**: rewrites Anima tags for Illustrious and NoobAI. Connect the
  `tags` output of Anima Prompt, or paste tags. `@name` becomes `name`, also inside a weight
  (`(@name:1.5)` becomes `(name:1.5)`), and is placed as an artist even when the tag list does not know
  it. `safe` becomes `general`, score tags (`score_7`) are left out and doubles are removed; weights and
  all other tags stay as written. A tag with an `@` of its own keeps it: `@_@`, and artists such as `@shun`
  that are in the tag list that way. The order and the choices `quality_tags`, `unknown_tags` and
  `artist_tags` are those of Illustrious Tags. Leave sentences out: they are split at their commas.
  `extra_tags` holds what Illustrious should get on top, such as `masterpiece, best quality, detailed eyes,
  clean lineart`, and `trigger_words` takes the trigger words of the LoRAs of the Illustrious model; both
  are ordered along and doubles are removed. So one Anima prompt also drives an Illustrious refiner:
  Anima Prompt `tags` → this node → the text encoder of the refiner.
- **Prompt Encode (MooBox)**: replaces text → concatenate trigger words → CLIP Text
  Encode → negative. `text` and the optional `trigger_words` input are joined like Tag +
  Text Prompt (empty trigger words add nothing) and encoded with ComfyUI's own CLIP Text
  Encode. `negative_mode` *text* encodes `negative_text` (Illustrious/SDXL); *zero out*
  runs Conditioning Zero Out on the positive (Krea 2) and ignores `negative_text`.
  When Load Combined loaded a Qwen3.5 encoder for the connector of an Anima 3.8B model, the positive is
  encoded with both text encoders. There is nothing to set for it. The negative text stays on Qwen3 0.6B,
  *zero out* gives a zeroed Qwen3 0.6B conditioning, and an empty positive uses Qwen3 0.6B only. Weights
  such as `(word:1.2)` work as with Qwen3 0.6B alone; Qwen3.5 reads the text without them.
  Outputs: `positive`, `negative` and the joined `prompt` text.
- **Wildcards (MooBox)**: replaces `__key__` in `text` with one value of that key from the
  wildcard packs switched on in MooBox LM (**Wildcards** page; keys match without regard to case,
  values may hold further references), and `{a|b|c}` with one of its options. `2::value` weighs a
  value or option twice. The `seed` decides every pick, so an equal seed gives an equal text. Unknown
  keys stay as written. Without MooBox LM (`MOOBOX_MANAGER=0`) the text passes through
  unchanged. Switching a pack on or off makes the node run again.

## MooBox / Loaders

- **Load Checkpoint (MooBox)**: runs ComfyUI's Load Checkpoint and has the same outputs. Click the
  model field for a list with a preview picture per checkpoint; type to filter (every word must
  match, folders count), Up/Down and Enter choose, Esc closes. The pointer moves the same highlight, so Enter picks the highlighted row. The preview is the picture next to
  the model file (`name.preview.png`, `name.jpg`, ...); a video preview is skipped and the still `name.poster.jpeg` is shown instead, which
  MooBox LM's Fetch previews and metadata refresh download from Civitai for such a model; hovering a row of this list, or the model field in the node, shows it larger, and a model without one shows an empty frame and no large preview. The saved value is ComfyUI's own file name,
  so workflows and API prompts are the same as with the native node (`ckpt_name`). A saved model whose folder does not exist here is
  found by its file name in any folder, so a workflow works on two systems with different model folders: the field keeps showing the saved
  folder, its tooltip names the file that is used, and the saved value stays. With no file of that name, or several and none in the saved
  folder, the field says "Not found" and the run stops with an error that names the candidates. This goes for the model,
  text encoder and VAE fields of all three loaders. With MooBox LM
  running, the grid button opens a picker with a folder and a flat view, search, a panel with a larger preview
  and the base model of the highlighted row, and **Recent** (kept in the browser). It opens at the folder of the
  current model with that model highlighted, or at the top folder when the library does not list it. Without MooBox LM (`MOOBOX_MANAGER=0`) the
  button is not shown; the list and its previews still work. Refresh (R) updates the list.
  The list holds only checkpoints whose `.safetensors` header has a text encoder and a VAE, plus
  files whose header cannot be read (such as `.ckpt`). A checkpoint without them (most Anima files
  hold only the diffusion model) is for Load Combined or the native Load Checkpoint; a workflow
  saved with one shows "Incomplete checkpoint"; the tooltip says "No text encoder or VAE: use the native Load Checkpoint" (or the one part it lacks).
  Next to the grid button, the details button opens the chosen model's page in MooBox LM the way the
  MooBox LM button setting says (overlay, sidebar panel or new tab), as does **Full details** in the
  picker; the field shows "Opening…" while the library is read, and "Not in the MooBox library yet" for a model the library does not hold. Choosing another model while "Opening…" is shown cancels it; no page opens. All three loaders have it.
- **Load Diffusion Model (MooBox)**: the same for ComfyUI's Load Diffusion Model (`unet_name`).
  `weight_dtype` is an advanced input.
- **Load Combined (MooBox)**: Load Diffusion Model, Load CLIP (`clip_name`, advanced `type`,
  advanced `device`) and Load VAE (`vae_name`) in one node, with the preview list for the diffusion model.
  The text encoder, VAE and Qwen3.5 encoder fields look and measure like ComfyUI's own fields in each view and show the file name;
  the folder is in the tooltip and in the list. A click opens the same searchable list, without pictures.
  After the file name a label says what kind of file it is, such as `Qwen3 0.6B`, `Qwen3-VL 4B` or `T5 XXL` for a text encoder and `Qwen Image / Wan 2.1`, `Wan 2.2`,
  `Flux.2`, `Flux / SD3` or `SD / SDXL` for a VAE. The tooltip adds the precision (`fp32`, `fp16`, `bf16`, `fp8`, `int8`), the one most of the file is stored in; in the list
  it stands at the right. Both are read from the header of a `.safetensors` file, without MooBox LM. A file without a label is one whose header does not say what it is; VAEs of the
  same layout, such as SD 1.5 and SDXL, cannot be told apart.
  The list also holds the checkpoints without a text encoder (model only, or model and VAE), saved as
  `checkpoints:<name>`; of those only the diffusion model is loaded, with the text encoder and VAE
  chosen in the node. The grid picker lists the diffusion models only.
  When the chosen model is Anima, `shift` (default 1.73) and the advanced `sampling` appear and
  Model Sampling AuraFlow is applied with them; for other models both stay hidden and are ignored.
  The server reads the model header itself when the node runs, so API prompts and hidden values
  never patch a model that is not Anima.
  When the chosen model has a Qwen3.5 4B connector, `qwen35_name` appears (default `none`). Choose a Qwen3.5 4B
  encoder there and keep Qwen3 0.6B in `clip_name`; then encode the prompt with Prompt Encode (MooBox). `none`
  switches the connector off. The headers decide when the node runs: for a model without a usable connector, or with
  another text encoder than Qwen3 0.6B, the model runs without the connector and the log says so; a file in
  `qwen35_name` that is not a Qwen3.5 4B encoder is an error. See [the limits](#limits-of-the-qwen35-connector).
- **Size of an Anima model**: the model field of all three loaders shows `2B`, `2.9B` or `3.8B` before the folder, or `Anima ?` for another number of blocks.
  Hover it for the block count, the text encoder and VAE the model needs and whether the file holds a Qwen3.5 4B connector. Other models have no label.
- **Labels in the model lists** of all three loaders, the list under the field and the grid picker: below the name, before the folder, stand "Current" for the
  chosen model and the size of an Anima model, read from the file itself. At the right is the base model MooBox LM knows (Anima, Illustrious, Pony, ...), empty when it
  knows none; without MooBox LM that column is not there. The labels appear a moment after the list opens the first time.
- **Notes under the fields** of Load Combined and Load Diffusion Model appear only when there is something to say: the model has a connector, or the
  chosen file is a text encoder or VAE instead of a diffusion model. Load Combined also says when the text encoder or VAE does not fit Anima, and
  whether the connector is on, off or waiting for a Qwen3.5 encoder. Load Diffusion Model points to Load Combined for a model with a connector.
  **Use** sets the only fitting file, **Choose…** lists them when there are more; undo takes it back. Afterwards the focus is on the model field. Nothing changes without a click and nothing is
  blocked: when the node runs, a file that does not fit gives one line in the log. A file whose header cannot be read shows "Cannot check".
  The notes are not saved with the workflow. Refresh (R) checks the files again.

### Anima sizes: what works

| Size | Blocks | Text encoder | VAE | Qwen3.5 4B connector |
| --- | --- | --- | --- | --- |
| 2B | 28 | Qwen3 0.6B | Qwen Image VAE | None known. |
| 2.9B | 40 | Qwen3 0.6B | Qwen Image VAE | None known. |
| 3.8B | 52 | Qwen3 0.6B | Qwen Image VAE | In some files. Load Combined with a Qwen3.5 4B encoder and Prompt Encode use it; otherwise the model runs on Qwen3 0.6B. |

The Wan 2.1 VAE has the same structure as the Qwen Image VAE and counts as fitting. "Fits" is about the structure of a file, not its quality. A Qwen3.5
encoder in the text encoder field (`clip_name`) does not work with any size; the one for the connector goes in `qwen35_name`.

### Limits of the Qwen3.5 connector

- Conditioning Concat and Conditioning Average work on the Qwen3 0.6B part only; do not use them on a positive encoded with both encoders.
- On a model without the connector, such a positive works as its Qwen3 0.6B part.
- Other text encode nodes, and detailers with a prompt of their own, get the normal Qwen3 0.6B result from the same CLIP.
- A connector stored as INT8 or FP8 is not supported; the model then runs on Qwen3 0.6B.
- Sampling on more than one GPU is not supported.
- Both text encoders are loaded to encode a prompt, which needs more memory; ComfyUI keeps them in VRAM while there is room. **Settings > MooBox > Anima > Free the text encoders after Prompt Encode** (off by default) unloads them after encoding, which leaves about 9 GB of VRAM free while sampling but makes each new prompt take a few seconds longer.
  The browser keeps this setting, and it applies to the whole ComfyUI server once a page with it has loaded; a run started through the API without a browser uses the default.
- The Qwen3.5 encoder reads the prompt as the other encoders do: weights such as `(tag:1.2)` do not reach it, and `\(` and `\)` become plain brackets.
- On a ComfyUI version without the code the connector needs, the model runs on Qwen3 0.6B and the node says so.

## Jobs

A **Jobs** tab in the sidebar and a thin progress line at the top of the window and/or under
the Jobs sidebar icon (**Settings → MooBox → Jobs → Progress bar position**, default both).
Jobs started from this browser tab are **Local builds**: you can stop a running build
or remove a queued one. Jobs from other clients (API agents, another tab) are
**External jobs** and stay read-only. Each group has a **History** dropdown with one
collapsible entry per run; open a run to see its steps. When the active node reports steps (such as
a sampler), the progress lines and the jobs widget show a second thin line for that node; hover it
for the node name and step count.

A small **jobs widget** sits in the top action bar: a progress meter with the current node and
counts of local and external jobs. Click it to open the Jobs tab, drag its grip to float it
anywhere (remembered), drop it on the action bar or double-click the grip to dock it again. It can be hidden under
**Settings → MooBox → Jobs → Widget**.

The progress line shows the running local build, otherwise a running external job
(teal). Click it to open the Jobs tab. It is an estimate based on finished nodes,
never remaining time. Only node ids, titles, class types, status and progress are shared
with other clients; inputs, outputs and errors are not, and client ids only as a hash.

MooBox also adds a **system stats meter** to the top bar (CPU, memory and, when ComfyUI runs on a GPU, VRAM). Turn it off under
**Settings → MooBox → System stats → Widget**; **Interval** sets how often it updates (`Off`, `1 s`, `2 s` by default, `5 s` or
`10 s`). It only fetches while the page is visible.

## Tag list

The list is stored locally in `user/moobox/tags.csv`. Fill it through the
**Tag list** setting: paste the whole list and click **Save list**, or click
**Download from URL** (only then is the configured URL fetched; the default URL is the
a1111-tagcomplete `danbooru.csv`; an address on your own network or computer is refused, also after a redirect). Formats: `tag`, `tag,count` or
`tag,type,count,"alias1,alias2"`. A list larger than 256 KB is not shown in the setting;
paste a complete new list to replace it.

The **Browse tags** window also searches tag descriptions once MooBox LM has a tag catalog (its **Tags** page builds one): type what the tag
looks like in the filter on the **Popular** tab and each hit shows a line of description. The line under the filter says which search answered,
"Searching names and descriptions" or "Searching names". Without a catalog, with MooBox LM switched off or when the search fails, the filter
searches the names of the local list as before. The suggestions while you type always use the local list.

With a catalog the **Popular** tab also has a **Group** list next to the filter. It limits the tags to one group of the catalog, such as
clothing or poses ("All clothing"), or to one part of it ("Headwear"); each choice shows its number of tags. A group works with and without
filter text, and is greyed out on **Most used**. Without a catalog or with MooBox LM switched off the list is not shown.

## Anima sizes

Anima models come in three sizes: 2B (28 blocks), 2.9B (40) and 3.8B (52). The larger ones have extra blocks between the original
ones, so a LoRA made for one size lands on the wrong blocks of another unless its blocks are renumbered.

- **`auto_remap`** is an advanced option of LoRA Loader, LoRA Loader + Triggers and Load LoRA Stack, on by default. It renumbers an Anima
  LoRA of another size for the connected model while it loads, including the LoRAs of an incoming `lora_stack`. Files are never changed.
  LoRAs of the same size, other families and other models load as before. **Existing workflows** with a 2B LoRA on a larger Anima model
  therefore give a different picture now; switch `auto_remap` off to get the old one.
- **The label on a LoRA**, in the list, in the search results and in Load LoRA Stack, tells how it goes on the connected model:

  | Label | Meaning |
  | --- | --- |
  | `2B` | Made for this size, or no Anima model is found and only the size of the LoRA is known. |
  | `2B → 3.8B` | Renumbered for the connected model. |
  | `2.9B → 2B · 28/40` | Renumbered, but only 28 of its 40 blocks have a place on this model; the others are left out. |
  | `2B ≠ 3.8B` | Applied to the wrong blocks, because `auto_remap` is off or the model has another size than these three. |
  | `2B?` | The size is a guess: the LoRA uses only a few blocks. |

  LoRAs of other families have no label.
- **The model** is shown next to **Added LoRAs**, for example `Anima 3.8B`. The node follows its `model` input back to the model loader,
  also through other nodes and in and out of subgraphs. It looks when the workflow loads, when the connection changes and when the pointer
  enters the node. If it finds no loader, or a subgraph is used with different models, it shows the model of the last run.
- **The search** lists the LoRAs that fit the connected model first: same size, renumbered, partly used, then the rest.
- **Known limit:** the renumbering follows how the 2.9B and 3.8B models were built from the smaller ones. A 2.9B LoRA on a 3.8B model whose
  extra blocks were not made from 2.9B (for example Delta Mix 2.5D 3.8B) is renumbered in the same way but may work less well.

## LoRA loader details

The loader always loads through ComfyUI's own LoRA loader and configured LoRA folders; it has no
loader setting. When the manager of this pack (MooBox LM) is reachable it is the source of trigger
words, search and details; without it the loader keeps working with ComfyUI's LoRA list and the
local metadata.
A details popover, like the other lists of the nodes, opens above its button when there is too little room below, and closes when you zoom or scroll outside it.
A LoRA name may be written with or without folder and extension (`alpha`, `sub/alpha`, `sub/alpha.safetensors`); MooBox resolves it against ComfyUI's LoRA list. A name whose folder does not exist falls back to the file name alone. If a name matches several files that way, the prompt is rejected with the candidates so you can use a folder-qualified name.
The trigger words come from the words stored on the entry, else from a `<model>.metadata.json` file next to the LoRA (`civitai.trainedWords`), else from the safetensors header; repeats are dropped. `loaded_loras` lists `<lora:name:strength>`, with the clip strength added only when it differs.
The manager is on unless `MOOBOX_MANAGER=0`. The editor asks its `/lm/health-check` route once
per page load; without a 2xx answer the parts below (browser links, Send to ComfyUI, details,
Quick Pick) stay hidden and trigger words and search use the local fallback, and a loader that
was created before the answer shows them when it arrives.
The **Manager** and **Full details** links open the LoRA in MooBox LM (`/lm-ui/loras?open=<file>`)
the way **Settings > MooBox > MooBox LM > The MooBox LM button opens** says: in the overlay or the sidebar
panel, which then get a new frame at that page (what was kept from the last opening is replaced), or in a
new tab; a middle or Ctrl/Cmd click always gives a tab. The ComfyUI tab is not changed. Several files with the name offer a choice.
The canvas talks to MooBox LM only through its local routes and `moobox_lm.*` events
(`web/bridge.js`): it reports which nodes can receive something (MooBox loaders take LoRA code,
model loaders a model name, multiline prompts and the tag field of the tag nodes a text) when the editor loads, the workflow changes,
the window gets the focus or ComfyUI reconnects, never on a timer. **Send to ComfyUI** can then
target the MooBox loader (append or replace; a LoRA already in the list is switched on with the
sent strength). One send is one undo step, also when it goes to several nodes. Right-click a node
and use **Mark as → Send Prompt Target** to let it receive prompt text, or **Not a Send Target** to
hide it; the mark is saved in the node's properties. A workflow opened from the Workflows library
remembers its file in the workflow's `extra.moobox_lm`, so **Update from ComfyUI** can write the
edited graph back. A workflow that is not from that library (of a recipe, or sent by an agent) always opens in a new tab, with a number behind its name when the name is in use. A file of the library gets such a number too when another workflow
has its name. When the file itself is already open, its tab is used again, and MooBox LM asks first if that tab has unsaved changes. After a run the editor reports the models it used (from ComfyUI's history) for
the usage statistics.
With MooBox LM running, each row has an info button that shows MooBox LM's local
details read-only in tabs (Overview with preview, base model, copyable trigger words and usage
tips; Description; Blocks; Notes), with a **Full details** link. **Add** in the top bar opens
Quick Pick: a LoRAs tab (folder or flat view, MooBox LM's active
filters, recently added LoRAs, a preview pane), a read-only Recipes tab that appends a recipe's
LoRAs that are in the library and a **Preset Stacks** tab. Enter or a click adds and closes, Shift+Enter keeps it open. The arrow keys walk the list; Tab skips its rows, goes on to the buttons of the preview and stays inside the dialog; the Browse picker of the loaders does the same. When the pointer selects another row while a button of the preview has the focus, the focus stays on the same button, or goes to the search field when the new preview does not have it. With a **family** chosen on the node, the LoRAs tab shows only LoRAs of that family, in the folders and their counts, the flat view, the search and the recent list; the line under the title names the family. The Recipes and Preset Stacks tabs are not filtered. The family is read when Quick Pick opens.
The Preset Stacks tab asks MooBox LM for the list each time it opens (name, number of LoRAs and a
**missing** mark) and searches it by name. A click selects a stack; its preview offers **Append**
(default), **Prepend** or **Overwrite** (marked **Replaces the list**) and **Apply**, which reads the
stack's `<lora:…>` code and merges it like **Send to ComfyUI** in one undo step: LoRAs already in the
list are switched on with the stack's strengths in place, new ones get ComfyUI's file name and their
trigger words. Enter applies the selected stack in the chosen mode. LoRAs of the stack that are off or
missing are skipped and named in the loader's status line; a stack with nothing to apply leaves the list
alone. Like the rest of Quick Pick the tab needs a reachable MooBox LM.
Picking a LoRA that is already in the list switches it on instead of adding it twice. The recent
list is kept in this browser's local storage.
MooBox LM's **Show only SFW content** and **Blur mature previews** settings also apply here and in
the model loaders. The editor reads them, with the levels from `/lm/loras/folder-index` (LoRAs) or
`/lm/checkpoints/relative-paths` (first 500 checkpoints and diffusion models), once per page and again
when a search, Quick Pick, model list or picker opens. Models from level R (4) up then leave the
search, Quick Pick, the model list and the picker; a value already in a node stays visible and runs.
Previews with a level from R up are blurred in the result list, cards, hover preview, details and
picker. Without MooBox LM, its settings or a level, nothing is hidden or blurred. The Tag Prompt node
and the tag autocomplete are not affected.

Trigger words are stored in the workflow when added. They come from MooBox LM when it is
reachable; without it, or when it cannot read the LoRA, from the sidecar and safetensors metadata.
The search uses MooBox LM too, except with a **family** filter, which searches ComfyUI's full LoRA list.
After changing **family**, click the search field to search again.
No internet requests are made and no model files or metadata are modified.
Manual trigger word input is possible as well.
