# What to verify in a real ComfyUI

The tests use fakes: a dev server instead of ComfyUI, a fake websocket transport, a fake editor (`app`, `api`, graph objects). Nothing below has been
run against a real ComfyUI frontend. Go through it once in **Nodes 2.0 (Vue)** and once in the **classic view**, and note what differs.

## 0. Start

- [ ] Restart ComfyUI with the pack updated. The log has no traceback from `comfyui-moobox`, and no line about the manager failing to start.
- [ ] `MOOBOX_MANAGER` is not set: the manager runs. With `MOOBOX_MANAGER=0` the nodes still work and the manager parts stay hidden (try it once).
- [ ] First start after the update: the settings and usage of a previous installation (its settings folder in `%LOCALAPPDATA%`) were
      copied once. Check `<user>/moobox/settings.json` (Civitai key, folders) and `<user>/moobox/legacy_import.json`. The old folders are unchanged.

## 1. The web app (`/lm-ui/`)

- [ ] `http://127.0.0.1:8188/lm-ui/` loads, also via the MooBox LM button in the top bar and behind your usual URL/proxy. Browser console: no errors.
- [ ] The MooBox LM button (box logo, tooltip "MooBox LM") sits in the top action bar with the new menu and in the floating menu with `Comfy.UseNewMenu` = Disabled; the logo follows the light and dark theme, a click opens the overlay (section 1a), an arrow button sits next to it, and with `MOOBOX_MANAGER=0` there is no button, no arrow, no MooBox LM sidebar tab, no MooBox LM setting and no MooBox LM command.
- [ ] Libraries: LoRAs, Checkpoints, Embeddings list with previews; open a detail drawer; edit a note; change a preview.
- [ ] A scan of the real library finishes; the numbers match your folders. Folders from ComfyUI's `extra_model_paths.yaml` are listed.
- [ ] About shows the credit line and MIT.
- [ ] Download from Hugging Face (`user/repo` URL), ModelScope and OpenModelDB: pick a small file, watch the queue, the file lands in the chosen folder with a sidecar.
      A ModelScope International URL is shown as a link only. (These providers were checked against live answers once on 2026-12-01.)
- [ ] Workflows and Wildcards libraries: set the folders in Settings > Library, switch them on, scan.
- [ ] Settings > Library: each **Default ... root** list ends with **Add folder…**. Pick a folder ComfyUI does not know, also for an other model type
      such as ControlNet: it is selected, appears under **Extra folder paths** for that type, and after Save the line under the list says it is an
      extra folder that ComfyUI's own loader nodes do not list. Picking a folder that is a root already only selects it.

## 1a. MooBox LM inside ComfyUI (overlay and sidebar panel)

Checked on 2026-12-07 in a real ComfyUI (Comfy Desktop, frontend with Nodes 2.0, `Comfy.UseNewMenu` Top and Disabled, dark and light theme) with the manager running. Still open: `MOOBOX_MANAGER=0`, a second ComfyUI tab, a reverse proxy, and a pass of the classic view in the light theme.

- [x] The top bar button opens the overlay with the full layout. The close button, a click on the dark edge and the button again close it. Escape closes it
      while the focus is on the overlay's own header, and does nothing to the overlay while the focus is inside MooBox LM.
- [x] After closing, the Network panel shows no more `/api/lm/` requests. With the setting below on **Continue where I left off** (the default) the one
      `iframe` waits in `div.mb-embed-park` on the body (Elements panel); with **Start on the home page** the page has no `iframe` left.
- [x] Browse a few pages in the overlay, close it, and press the browser's Back button: ComfyUI does not step through MooBox LM pages.
- [x] Open a library in the overlay, search, set a filter, scroll down and open a dialog. Close the overlay and open it again: everything is as you left
      it. Open the sidebar panel instead: the same search, filter and dialog in the compact layout. Close the panel, open the overlay: still the same.
- [x] With the sidebar panel open, open the overlay: the app moves to the overlay (the panel behind it is empty) and goes back to the panel when the
      overlay closes, without reloading.
- [x] Settings > MooBox > MooBox LM > **When the overlay or sidebar panel opens again** = **Start on the home page**: the overlay and the panel open on the
      LoRAs page every time, whatever was open before. Back on **Continue where I left off** the next opening shows the page that was open last.
- [x] Reload the ComfyUI tab and open the overlay: it is on the page where you closed it. (A second ComfyUI tab keeping its own last page: not checked.)
- [x] The **MooBox LM** sidebar tab is listed (does the `mb-logo` icon show there, in both themes?). It opens the compact layout; resizing the sidebar keeps
      the same frame (the app does not reload: type something in the search box first). Switching to another sidebar tab and back, and closing the
      sidebar, park the frame and bring the same one back. Note how often ComfyUI calls `render` and whether it calls `destroy` or the function `render` returns.
- [x] **Send to ComfyUI** from the panel and from the overlay reaches this tab's loader, with a second ComfyUI tab open too.
- [x] Workflows library, **Open in ComfyUI** from the overlay: the workflow opens and the overlay closes.
- [x] **Open in a browser tab** (status bar; **More** in the compact layout) opens the current page in a new tab without `embed=1`.
- [x] The arrow next to the button (does the `mb-chevron` icon show, in both themes?) opens a menu right below it with **Overlay on the canvas**,
      **Sidebar panel** and **New browser tab**; each one works, and the one the button uses says "default". The menu closes on a choice, Escape, a click
      elsewhere and the arrow again. If it opens at the right edge instead of below the arrow, ComfyUI does not pass the click to `onClick`: note it.
- [x] Settings > MooBox > MooBox LM > **The MooBox LM button opens**: with **Sidebar** the button toggles the MooBox LM sidebar tab, with **New tab** it opens
      `/lm-ui/` in a new tab again, and the "default" mark in the menu follows. Does the setting show up at all? (It is registered after the manager probe,
      like the button.)
- [x] The classic menu has the same arrow next to its MooBox LM button, with the same menu.
- [x] The commands **Toggle MooBox LM overlay** and **Open MooBox LM in a new browser tab** are in the keybinding settings and work with a key.
- [x] Nodes 2.0 and the classic view, the light theme (icons follow it), the classic menu (`Comfy.UseNewMenu` = Disabled) and Comfy Desktop. Not checked: a reverse proxy.
- [x] Keyboard: with the focus inside the panel, ComfyUI's shortcuts (queue, undo) do nothing; a click on the canvas gives them back.

Findings (2026-12-07): the setting, both commands and the sidebar tab are registered; the click reaches `onClick` (the menu opens below the arrow). ComfyUI calls the
sidebar tab's `render` once and `destroy` on closing or switching tabs; the function `render` returns is never called. Widening the sidebar keeps the same frame
and its typed text. A **Send to ComfyUI** only finds a loader after the bridge has registered the nodes (graphChanged, focus); a node added with `app.graph.add`
in a script is not seen until then. Not checked: Send from the sidebar panel itself (same code path as the overlay).

Findings (2026-12-13, an isolated ComfyUI on the CPU with 80 dummy LoRAs, Chromium 156, classic view and Nodes 2.0, new menu): the overlay and the sidebar panel show
one frame; search text, scroll position and the open page survive closing and reopening either of them and switching between them. A parked frame sent no request
in 8 seconds, a shown one polled `/api/lm/downloads/queue`. ComfyUI calls `render` before the container is in the page (a frame cannot move there yet, so the
panel takes it a moment later) and `destroy` while it still is. Both values of the setting work, also when it changes while a frame is parked. Not checked:
Firefox and Safari, a browser without `moveBefore` (covered by the tests only), the classic menu, the light theme, a reverse proxy, a second ComfyUI tab,
`MOOBOX_MANAGER=0` and a dialog left open while closed.

## 1b. Messages (toasts) and the Activity dialog

Checked on 2026-12-08 on the dev server only (dark and light theme, 800 px wide, phone width, and the app in a 420 px frame with `?embed=1`), with
messages made up in the console. Not yet checked: a real delete, scan or metadata refresh, a screen reader, and the panel and overlay inside ComfyUI.

- [ ] A message shows at the bottom centre of the page area, not over the back-to-top button of a long list. On a phone and in the sidebar panel it
      sits above the bottom navigation and above the back-to-top button.
- [ ] Select a few models: the messages move up and stay above the selection bar, also when the bar wraps to several rows on a narrow page.
- [ ] Copy something (a trigger word): "Copied to clipboard" goes after about 3 seconds and is not listed in Activity.
- [ ] Delete a model: the message with **Undo** stays for the undo window. The same message is in Activity > Messages with an Undo button while
      the window lasts; Undo works once, from either place.
- [ ] Make something fail (move a model to a folder that holds a file of that name): the error stays until you close it, the Activity button
      in the rail gets a red dot and its name says "Activity (1 unread)". Opening Activity removes the dot; the error is still listed there.
- [ ] In Activity, **Clear finished** (next to Running and recent) removes the finished jobs and leaves running ones; **Clear messages** empties the Messages list. Both buttons are hidden when there is nothing to clear.
- [ ] The same error several times in a row is one message with a count (x2, x3), not a stack of copies.
- [ ] Start a long task (Refresh metadata from Civitai on a selection, or scan one folder): one message shows its progress, with **Cancel** where
      the task can be cancelled, and is replaced by the result when the task ends. No separate "running" message, no second copy of the result.
      Closing the progress message does not stop the task; its result still shows, and the task stays listed in Activity.
- [ ] With a dialog or the details flyout open, a message is still in front of it and its buttons work; clicking Undo does not close the flyout.
- [ ] Alt+T moves the focus to the newest message; closing it returns the focus to where it was.
- [ ] Screen reader: an error or warning is announced at once, other messages politely, and the progress updates of a running task are not read out.

## 2. LoRA loader with the manager

- [ ] A new LoRA Loader has no loader setting, also not under the advanced inputs; **family** is the only extra setting and has no socket; **auto_remap** (on) is under the advanced inputs.
- [ ] Convert a workflow saved before the loader setting was removed (`python migrate_workflow.py <file>`) and open the `-moobox` copy: the card list is intact,
      **family** shows the saved family (not a former loader value such as `ComfyUI` or `MooBox`) and the workflow queues. Open the unconverted original once and note what
      ComfyUI does with the old value in **family**.
- [ ] Adding a LoRA by search or Quick Pick fills its trigger words from the manager; with the manager off they come from the sidecar or header.
- [ ] The info button, Quick Pick and the Manager links show on the loader once the manager answers `/lm/health-check` (a loader created before the answer
      should show them a moment later without a reload).
- [ ] Add a LoRA with Quick Pick, run the workflow: it runs, and the LoRA's usage count goes up in the web app (Statistics, the model's "Times used").
- [ ] With the manager off (`MOOBOX_MANAGER=0`) the loader works and those parts are hidden.
- [ ] Anima sizes: with a 3.8B model connected the heading shows **Anima 3.8B** and a 2B LoRA **2B → 3.8B**; **auto_remap** off makes it **2B ≠ 3.8B**. Pick a 2B model
      and move the pointer over the node: the labels follow. Also with the model loader and the LoRA node in separate subgraphs, and in Load LoRA Stack.
- [ ] The search lists the LoRAs of the size of the model first, with the same labels, also with the manager on and family **Any**.
- [ ] Run once with `auto_remap` on and once off with a 2B LoRA on a 3.8B model: the pictures differ and the file on disk is unchanged.
- [ ] Nodes 2.0: click a switch, change a strength or reorder by the dotted handle, then scroll over the list without moving off the node: the list scrolls and the
      canvas does not zoom.
- [ ] LoRA Loader, also in a narrow node: each card has a small preview, hovering it shows a larger one, and a LoRA without a preview leaves no gap. With **Blur mature
      previews** a mature preview is blurred.
- [ ] Open a workflow whose LoRA has a folder that does not exist here (in a copy of the JSON, change the folder in `loras`), in both loaders and Load LoRA Stack: no
      **missing** badge, the preview shows and it runs; the card and the saved workflow keep the saved folder. Adding the same LoRA by search says "Already in the list"
      and **Manager** in its details opens it. With two files of that name in other folders the card says **missing** and the run names both.
- [ ] LoRA Loader + Triggers has no **+ word** button. A workflow with own words from before still shows and outputs them; × removes one and Ctrl+Z brings it back.

## 3. Send to ComfyUI (bridge)

- [ ] From `/lm-ui/` on a LoRA: **Send to ComfyUI** with one MooBox LoRA Loader open: the LoRA appears in the loader (append), strengths as sent.
      Shift or the replace option replaces the list.
- [ ] Two ComfyUI tabs: the send goes to the tab you used last (focus it first). A subgraph loader is reached too.
- [ ] A checkpoint, VAE or upscaler **Send to ComfyUI** sets the matching combo widget (`ckpt_name`, `vae_name`, ...), also with the other path separator.
- [ ] From the browser extension: Send to ComfyUI reaches the same tab. (Owner's extension; not part of this pack.)
- [ ] A recipe whose LoRA or checkpoint has no hash, with one library file of the same name: its details show **Same name** instead of *Missing*, with a link to that file;
      **Re-match** with **Relaxed matching** turns it into *In library*. The recipe preview in the LoRA quick add shows *same name only*.
- [ ] Settings, **Recipes folder**: after a change and the confirmation every recipe is in the new folder with its image and subfolder, and the Recipes page shows the same list. A folder
      inside the current one is refused and nothing moves.
- [ ] A recipe: **Send workflow** opens the embedded workflow as a **new tab** and does not replace the one you were working in.
- [ ] Workflows library: **Open in ComfyUI** opens a saved workflow in a new tab; edit it in ComfyUI, then **Update from ComfyUI** in the library: the file on
      disk changes, the card shows the new node count. Reload the workflow in ComfyUI: it is still linked (no stray data in the saved file).
- [ ] Workflows library, a file that is already open in ComfyUI, from the overlay, the sidebar panel and a browser tab: without edits its tab is used again. With an edit,
      also in a tab that is not active, MooBox LM asks; Cancel changes nothing, **Discard changes and open** loads the file in that tab. The overlay stays open for the question.
- [ ] Workflows library, a file with the name of your own open or saved ComfyUI workflow: it opens as "name (2)", and **Update from ComfyUI** writes to the library file.
- [ ] Undo (Ctrl+Z) after a send undoes the send.

## 4. Mark as menu

- [ ] Right-click a node: **Mark as** with **Send Prompt Target** and **Not a Send Target**, the active one ends in "(on)". Works in both views, also in the Nodes 2.0 menu.
- [ ] Mark a custom prompt node as **Send Prompt Target**: Send of a prompt text from the web app writes into it. Mark a loader **Not a Send Target**: it no longer appears
      in the send list. Save and reload the workflow: the marks survive; undo reverts a mark.
- [ ] Open question to settle: does the editor tell the extension about a property change (`graphChanged`)? The mark schedules its own report, so it should work either way.

## 5. Wildcards node

- [ ] Add **Wildcards (MooBox)** (MooBox/Prompt). Switch a pack on in the web app (Wildcards page, set an alias if you like), then use `__key__` in the node's text.
- [ ] Queue twice with the same seed: the same text; with "randomize" seed: different picks. `{a|b}` groups work; `2::value` weighs. Unknown keys stay as written.
- [ ] Switch the pack off: the node runs again on the next queue and leaves the key as written.
- [ ] With `MOOBOX_MANAGER=0` the text passes through unchanged.

## 5b. Groups Toggle height

- [ ] Add **Groups Toggle (MooBox)** in a graph with groups inside a subgraph. Switch **root graph** off and pick a subgraph: the node grows so the whole groups box, with its section titles, sits inside it. Add or remove groups, press Refresh, save and reload: never a box that sticks out below the node.
- [ ] Make the node taller by hand: it keeps that height after Refresh, a filter change and a reload. Check in Nodes 2.0 and in the classic view.

## 6. Usage counting

- [ ] After a run, the models used (LoRAs of the MooBox loader, checkpoint, VAE, embeddings in prompts) get a count; a repeat of the same prompt id is counted once.
- [ ] A run queued through the API without the editor is **not** counted (known limit).

## 7. Diagnostics, backups, storage, extras

- [ ] Diagnostics page (rail More menu, with Statistics, Assistant and Help): the report loads; Rebuild cache finishes; the support bundle downloads and holds no key, proxy or user folder name.
- [ ] Diagnostics, **Models in the wrong folder**: a text encoder in the checkpoints folder is listed with its type and target; **Move to the right folder** moves it with its metadata and preview, and it shows under Other models > Text encoders.
- [ ] Settings > Backups: Download now gives a zip; restore it again: settings stay, a pre-restore snapshot appears in the list.
- [ ] The backup holds the recipes and characters with their pictures. Delete a recipe and a character, restore: both are back with every picture. One made
      after the backup stays. A backup of an earlier version restores as before. With a large library, look at the size under Settings > Backups first.
- [ ] Settings > Metadata storage: switch to central on a small test library, run the move, check the mirror folder, move back.
- [ ] One models folder used by two systems (for example Windows and Linux on one disk), sidecars next to the models: metadata fetched on one
      system shows on the other after a scan, without a new hash run. A fetched sidecar holds file names in `file_path` and `preview_url`, no folder.
      A model deleted to the trash on one system can be restored on the other; a recipe saved on one opens on the other.
- [ ] The same with central metadata storage, the central folder on the shared disk too: each model root gets `.moobox-root.json`, both systems
      use one folder per root in the central folder, and the root file is not listed as a model, workflow or wildcard. A second folder that the other
      system made for the same root before this version is merged into the first at the next start (the newer of two files with one name stays).
- [ ] With central metadata storage on: the picker thumbnails of Load Checkpoint, Load Combined, LoRA Loader + Triggers and Load LoRA Stack show the same previews as the manager (hover too), in Nodes 2.0 and the classic view.
- [ ] With aria2c installed and `download_backend: aria2`: a small download runs through aria2c (label on the row); with a wrong `aria2c_path` the fallback notice shows and the built-in engine is used.
- [ ] With a local OpenAI-compatible server (for example Ollama): Test and load models, Enrich metadata on one model, and one assistant chat with a confirmed change.

## 8. Preset Stacks

- [ ] `/lm-ui/stacks`: make a stack with three LoRAs (one switched off) and one whose file you renamed away; the list shows it as missing.
- [ ] A stack with a LoRA without a hash whose folder does not exist here: not missing on the page nor in Quick Pick, and applying it adds the LoRA. With two files
      of that name in other folders it is missing.
- [ ] Send a stack to a LoRA Loader and to a LoRA Loader + Triggers with **Append**, **Prepend** and **Overwrite**: the order matches the mode, a LoRA already in
      the list keeps its place and words and takes the stack's strengths, new LoRAs get their trigger words, and one Ctrl+Z undoes each send.
- [ ] Quick Pick on both loaders has a **Preset Stacks** tab: the list loads only when the tab opens (Network tab: one `/lm/stacks`, no repeats while it stays open),
      search filters it, a click shows the modes and **Apply**; **Overwrite** shows **Replaces the list**. After Apply the dialog closes and the loader's status line
      names the skipped LoRAs (off, missing). Same in light and dark theme.
- [ ] Remove a loader while its Quick Pick is open on the Preset Stacks tab: the dialog disappears and nothing stays behind on the page.
- [ ] Load LoRA Stack: **Choose** a stack, run; edit the stack in `/lm-ui/`, reload the workflow: **changed in library**; **Refresh** takes the new version, Ctrl+Z restores the old.
- [ ] Load LoRA Stack without `model` and `clip`, its `LORA_STACK` into the `lora_stack` input of a loader: the run applies the stack's LoRAs before the loader's own
      (`loaded_loras` shows that order), their words are in `trigger_words`, and Save Image Advanced lists each LoRA once. With `model` and `clip` also connected the
      LoRAs are applied twice (as documented).
- [ ] After a ComfyUI restart: a stack with some words switched off, Load LoRA Stack without `model` and `clip`, its `LORA_STACK` into LoRA Loader + Triggers and
      into the plain LoRA Loader: both `trigger_words` hold only the switched-on words of the stack's LoRAs (the same as the stack node's own `trigger_words`), while
      the loader's own LoRAs keep their own choices. Two chained stack nodes: each keeps its own choices.
- [ ] `/lm-ui/stacks`, a stack with a LoRA that has trigger words: the row shows **x/y words** and, under it, the words that are on, collapsed. Open it (also with
      Tab and Enter): a group of several words is a line with its own switch and count, single words share a line, a word that is on has a check mark and an off
      word a dashed outline. Switch a word and a group off: **Saving…/Saved**, the count and the line under it follow, a reload keeps it, and the words of a group
      that is off cannot be clicked. **All on**, **All off** and **Invert** change every word; with text in **Filter words…** (shown for a LoRA with more than 8
      words) only the words shown. Escape empties the filter, a second Escape closes the words and the focus is back on the row. A second tab editing the same
      stack at the same time gets the "changed elsewhere" notice.
- [ ] The bar **Trigger words output** stays at the bottom of the editor while you scroll a long stack, follows every switch (a LoRA off, a group, a word),
      **Copy** copies the whole text and **Show all** opens it. Run a Load LoRA Stack node with that stack (after **Refresh**): its `trigger_words` is the same text.
- [ ] With many stacks (30 or more): the list scrolls on its own next to the editor, **Filter stacks…** narrows it while typing (every typed word must be in the
      name; the line under it says "x of y stacks"), Down moves into the list, Up/Down/Home/End move through it, Enter opens, Escape clears the filter. The order
      (**Name**, **Last used**, **Last edited**, **Most LoRAs**) is still set after a reload, and the warning button shows only the stacks with missing LoRAs. Open `/lm-ui/stacks`
      without `?open=`: the stack that was open last opens.
- [ ] After a ComfyUI restart, with stacks made before this version: the page opens them unchanged (not pinned, no tags, **Not used yet**).
- [ ] Pin a stack with the star in its list row and another with **Pin** in the editor header: both go to the top of the list in every order, the star button
      shows only the pinned ones, and the pins are still there after a reload. Pin a stack in one tab that was edited in another: "changed elsewhere", no pin.
      A Load LoRA Stack node that holds a stack you only pinned or tagged does not show **changed in library**.
- [ ] Tags: add a few in the editor header (Enter or a comma; the field suggests tags of other stacks; a repeated tag in other capitals is not added; 20 at most),
      remove one with its cross. The tag button in the list opens the tag chips with their counts; two chosen tags show only stacks that carry both, and the text
      filter also finds a stack by a tag. With 20 or more different tags the chips scroll in their own block and the list keeps its place.
- [ ] Last used: **Send to ComfyUI** into a node sets **Used** in the header to now; a cancelled node picker or a failed send does not. In ComfyUI, **Choose** or
      **Refresh** in a Load LoRA Stack node does the same (Network tab: one `POST /lm/stacks/<id>/used`; opening the workflow sends none). The stack stays at its
      revision: an editor that was open on it saves without "changed elsewhere", and the node does not show **changed in library**. Order **Last used** puts the
      stacks never used at the end. Stop the manager's answer for that route (or use `MOOBOX_MANAGER=0`): the node still takes the stack and shows no error.
- [ ] The list rows show up to three small previews of the stack's first switched-on LoRAs, an empty frame for a LoRA without a preview and none for an empty
      stack. With **Blur mature content** a mature preview is blurred, with **Show only SFW** the preview of a hidden LoRA is left out. Between 900 and 1100 px
      wide the previews are hidden; nothing overlaps at 768 and 375 px.
- [ ] **Duplicate** copies the tags but not the pin or the last use; **Delete** then **Undo** brings back all three. Make a backup, change pins and tags,
      restore it: they are back; restoring a backup made before this version leaves the stacks plain.
- [ ] The LoRA rows at a wide window are one line each (handle, switch, preview, name, words, Model, CLIP, Up/Down/Remove); make the window narrower: strengths and
      buttons move to a second line together, nothing overlaps or is cut off. At tablet width (768 px) the list shows alone, a click opens the stack and
      **All stacks** goes back; at phone width (375 px) every button is easy to hit and nothing scrolls sideways. All of this in light and dark theme, and drag a
      row by its handle to another place.
- [ ] After a ComfyUI restart: Load LoRA Stack, **Refresh** (or **Choose**) that stack: the row shows **N words off**; run it and check that `trigger_words` lacks the
      switched-off words and holds all words of a LoRA you never opened. Same with `MOOBOX_MANAGER=0` (the saved copy still filters). An older workflow with a Load
      LoRA Stack node opens and runs unchanged (all words).
- [ ] LoRA Loader and LoRA Loader + Triggers, Nodes 2.0 and classic, dark and light: add a LoRA with the usage tips strength 0.8 and CLIP 0.4: it starts at 0.8 with
      **CLIP 0.4** beside it. **Link** makes CLIP equal and the value goes away; one Ctrl+Z brings it back. The strength fields of all cards stay in one column. A LoRA without
      a text encoder part says **No CLIP**, also in Load LoRA Stack, Character and the LoRA rows of MooBox LM. With `MOOBOX_MANAGER=0` the label stays and a new LoRA starts at 1.
- [ ] After a ComfyUI restart, with central metadata storage on: a LoRA Loader + Triggers or Load LoRA Stack with a LoRA whose sidecar sits only in the central
      folder outputs its trigger words.
- [ ] An older workflow with LoRA Loaders opens unchanged; the new `lora_stack` socket is empty and the saved lists and **family** are intact.
- [ ] With `MOOBOX_MANAGER=0`: no Quick Pick (so no Preset Stacks tab), Load LoRA Stack shows its saved copy and still runs, a loader with `lora_stack` still applies it,
      and the browser makes no `/lm/` request.

## 9. Small checks after the stacks release

- [ ] `/lm-ui/updates`: after a check of one model type the line under the title says when the most recent check ran (not the oldest one).
- [ ] Open the details flyout of a model, then open a dialog from it (for example rename or delete), a dropdown menu and a popover: each one appears above the flyout and closes without closing the flyout first.
- [ ] The MooBox LM buttons in ComfyUI's top bar (and in the classic menu) form one button group that matches the other action bar buttons, and the sidebar panel fills the height of the sidebar.
- [ ] The icon rail ends with Activity and a **More** button: its menu opens to the right and lists Statistics, Assistant, Diagnostics and Help; the button is filled while Statistics, Assistant or Diagnostics is open. Check it in the overlay and the sidebar panel too.
- [ ] After a restart: pick a diffusion model whose only preview is a video (`.mp4` or `.webm` next to the model or in the central folder). In MooBox LM run Tools > Fetch missing previews on that library; it counts the model. Afterwards a `<model name>.poster.jpeg` (a still, about 450 px wide) sits next to the video; MooBox LM still shows the video; the Load Diffusion Model / Load Combined picker shows the poster (also on hover), in Nodes 2.0 and classic. A second run counts 0 for it. Renaming the model renames the poster too.
- [ ] Load Checkpoint lists only checkpoints with a text encoder and a VAE (plus `.ckpt` files); a workflow saved with a model-only Anima checkpoint shows "Incomplete checkpoint", with "No text encoder or VAE: use the native Load Checkpoint" in the tooltip, and fails validation. In Nodes 2.0 and classic.
- [ ] Load Combined: only checkpoints without a text encoder follow the diffusion models in the list as `checkpoints:<name>`, with their own preview; a model-only Anima checkpoint shows `shift` and `sampling` and renders with a text encoder and VAE chosen in the node. A workflow saved with a diffusion model loads unchanged.
- [ ] Open a workflow whose models have a folder that does not exist here (in a copy of the JSON, change the folder in `ckpt_name`, `unet_name` (also a `checkpoints:` entry), `clip_name`, `vae_name` and `qwen35_name`), Nodes 2.0 and classic: the model field has no "Not found", its preview, size label, notes and details button work, the tooltip names the file found, and it runs. Saved again, the file still holds the saved folders. With two files of that name in other folders the field says "Not found" and the run names both.
- [ ] The text encoder, VAE and Qwen3.5 encoder fields of Load Combined in that same workflow, Nodes 2.0 and classic, dark and light: no "Not found", no ComfyUI "Missing models" notice and no red outline on the node; the tooltip names the file found and the list marks it "Current". With two files of that name in other folders the field says "Not found" and its tooltip "Not found in vae" (or `text_encoders`). Picking from the list is one Ctrl+Z, Refresh (R) updates the list, and at a node width of 320 a long name is cut off with an ellipsis while the label, "Not found" and the chevron stay visible.
- [ ] The same three fields between ComfyUI's own fields of Load Combined (show the advanced inputs), Nodes 2.0 and classic, dark and light, also after switching the view without a reload: the same height, shape, label column and value column as the fields above and below. In the classic view a link can be dragged from and to the input dot beside the field. A saved node keeps its size.
- [ ] The kind of each text encoder and VAE in Load Combined, Nodes 2.0 and classic, dark and light: a small label after the file name in the field, just before the chevron and ending at the same place in every field, never cut off, while a long name ends in an ellipsis and the row keeps its height; the tooltip ends with kind and precision (`Qwen3 0.6B, bf16`). In the list the second line reads "Current" (chosen file only), the kind and the folder, with the precision at the right. No label for "Not found", `none` and a file that is not recognised. At a node width of 320 with the longest label (`Qwen Image / Wan 2.1`) the field still shows part of the name. Refresh (R) shows the kind of a file that was replaced. Works with `MOOBOX_MANAGER=0`.
- [ ] The details button of Load Checkpoint, Load Diffusion Model and Load Combined (also for a `checkpoints:` entry) opens the chosen model in MooBox LM; a model outside the library shows "Not in the MooBox library yet"; with `MOOBOX_MANAGER=0` the button is gone. Row height and saved node size stay the same.
- [ ] Anima size in Load Checkpoint, Load Diffusion Model and Load Combined, Nodes 2.0 and classic, dark and light: `2B`, `2.9B` or `3.8B` in the model field with a tooltip (blocks, text encoder, VAE, connector); no label for another model.
- [ ] The model list and the grid picker of Load Checkpoint, Load Diffusion Model and Load Combined, dark and light: the second line reads "Current" (chosen model only), `2B`, `2.9B` or `3.8B` (Anima only) and the folder, like a LoRA card and the model field; at the right stands the base model MooBox LM has, also for Anima, or nothing. All names end at the same place and all rows are equally high; a long folder or base model ends in an ellipsis with the full name on hover. Arrow keys pressed while the labels appear keep the highlighted row. With `MOOBOX_MANAGER=0` the Anima sizes are there and the column at the right is not.
- [ ] Load Combined with a 3.8B model that has a connector: a note about the connector is always there. A Qwen3.5 encoder in `clip_name` or an SDXL VAE adds a note with **Use** or **Choose…**; click it, the note goes; Ctrl+Z brings the old file and the note back. The same model in Load Diffusion Model shows only "Load this model with Load Combined (MooBox) to use its Qwen3.5 4B connector."
- [ ] `qwen35_name` in Load Combined, Nodes 2.0 and classic, dark and light: it shows only for a model with a usable connector and keeps its value when you pick another model and come back; the node may grow for it and never gets smaller. With `none` the note offers **Use** (one Qwen3.5 4B file) or **Choose…** (more); click it: the note says "Qwen3.5 4B connector on"; one Ctrl+Z brings `none` and the button back. Another encoder in the field: "This is not the Qwen3.5 4B encoder the connector needs."; another file in `clip_name`: "The Qwen3.5 4B connector is off".
- [ ] On a ComfyUI version without the Qwen3.5 text encoder: the pack loads with one "the Qwen3.5 connector is off" line in the log, `qwen35_name` stays hidden and the note says "This ComfyUI version cannot run the Qwen3.5 4B connector of this model."
- [ ] A workflow with a Load Combined saved before `qwen35_name` existed (8 values in `widgets_values`) opens with every value in place and `none`; saved again it has 9 values, the last one `qwen35_name`.
- [ ] Run a 3.8B model with a connector, Prompt Encode (MooBox) and a fixed seed: with `none` the picture is the same as before this field existed; with a Qwen3.5 4B encoder it is clearly different and the log has no "missing" or "not used" line. Repeat with *zero out*, with a LoRA and with a Qwen3.5 0.8B file in the field (a short error that names the file).
- [ ] Settings > MooBox > Anima > **Free the text encoders after Prompt Encode**, with a 3.8B model on its Qwen3.5 connector: off, both encoders stay in VRAM while sampling; on, about 9 GB less is in use while sampling and a changed prompt takes a few seconds longer, with the same picture for the same seed. Restart ComfyUI with the page open: after the reconnect it still works as set.
- [ ] A text encoder file chosen as the model in Load Diffusion Model: "This file is a text encoder (...), not a diffusion model."
- [ ] A workflow saved before the notes existed opens with every value in place, and small, medium and large loaders keep their size when there is no note. The notes add nothing to `widgets_values`.
- [ ] Add a fitting text encoder to an install without one and press R: the note changes to **Use**. Run Load Combined with a VAE that does not fit: one "does not fit Anima" line in the log.
- [ ] Links follow **The MooBox LM button opens**, in Nodes 2.0 and classic, each in **Overlay**, **Sidebar** and **New tab**: the loaders' details button, **Full details** in the loaders' Browse picker, **Edit** of Load LoRA Stack, and the LoRA loader's **Manager** and **Full details** (info popover and Quick Pick). Overlay: the overlay opens on that page (an open overlay stays open and changes page); Sidebar: the MooBox LM sidebar tab opens on that page and an open overlay closes; New tab: a browser tab, the canvas tab stays. A picker, popover or Quick Pick that the link sat in closes first.
- [ ] With "Continue where I left off": open a library page with a search in the overlay, close it, follow a link: the overlay shows the link's page (the kept search is gone, as intended); close and reopen with the top bar button: that page again. Same for the sidebar panel. With "Start on the home page" the next button opening starts on the home page.
- [ ] Middle click, Ctrl/Cmd click and "Open link in new tab" on **Full details**, **Manager** and **Edit** give a browser tab in every mode. The LoRA **Manager** link in the overlay lands on the LoRA in embed mode; Back in the ComfyUI tab does not step through it; with a name of several files the choice and **Open the MooBox library** stay inside the frame.
- [ ] In a library toolbar at full width, **Quick view** is the last button (after Download); at narrow widths it is in the overflow menu.
- [ ] In a long library or recipe list, scroll down more than one screen: a round **Back to top** button appears at the bottom right and scrolls the list back to the top; it is gone at the top.
- [ ] The send tray icon in the side rail is hidden while the tray is empty and appears with a count after you stage a LoRA (Alt+click on Send); it is still reachable from the More sheet on a phone.

## 10. Small checks after the 0.3.0 release

- [ ] LoRA Loader + Triggers, Nodes 2.0 and the classic view, light theme too: with the setting **Hide trigger words by default** on, a new card shows no trigger words; its eye button shows them, and a card whose eye button you used keeps its choice when you switch the setting. Switching the setting updates open loaders at once, and hidden words are still in `trigger_words`.
- [ ] LoRA Loader + Triggers with LoRAs without words, with a few and with ten or more, Nodes 2.0 and the classic view: the strength field, the settings button, the word count and the buttons after it each form a straight column down the list.
- [ ] The arrow next to **Output** folds the panel to its heading line (count and copy button stay); save, reload the workflow and the panel is still folded.
- [ ] Upscale Refine: `upscale` sits under `image`. Off with `refine` on: only the refine pass runs on the unscaled image. Off with `refine` off: the image passes through unchanged. A workflow saved before 0.3.0 loads with its values in the right place; one saved with `enabled` off now has `upscale` off and still refines.
- [ ] Image Compare in Blink mode alternates the two images with ComfyUI's **disable animations** setting on, and stops when the node is removed.

## 11. Tags page and tag catalog

- [ ] `/lm-ui/tags` without a catalog explains the download and names both sources with their license. **Download and build tag catalog** asks first, shows the progress of both
      downloads and the build in Activity, and ends with the tag count and the description coverage. The folder `user/moobox/tags/` then holds `catalog.sqlite` and `sources/`.
- [ ] Search "hair covering one eye": `hair_over_one_eye` is first, with its description. "jito" finds `jitome` while typing. The category chips, **Popular** and **Favourites** change the list.
- [ ] **Min. posts** starts at 100 and is remembered after a reload. With 1,000, general tags with fewer posts leave the list; a tag typed by its exact name and the favourites still show. Hover a post count: the tooltip explains it.
- [ ] Select three tags and press **Copy**: the clipboard holds them comma-separated, written like the autocomplete writes them. Switch off **Insert spaces instead of underscores**
      in ComfyUI's settings, reload the page and copy again: the underscores stay.
- [ ] Open a tag, mark it as favourite, add a note and your own search words (a word you would use for it) and save. The word finds the tag. **Rebuild** keeps all three; a backup and restore keeps them too.
- [ ] **Remove** deletes the catalog and the downloads; the page shows the download text again and the favourites are still there after a new build.
- [ ] The page works in the overlay and in the sidebar panel, in the dark and the light theme, and on a phone-width window (Tags is in the More sheet).
- [ ] **Browse tags**: the sort next to the filter orders the Popular tab by *Most posts* or *Fewest posts*, with and without a filter (by posts the filter matches tag names only, also with a catalog); it is greyed out on **Most used**.
- [ ] Tag Prompt node, Nodes 2.0 and the classic view: **Browse tags**, type "light coming from behind" on the Popular tab. With a catalog the hits show a description line and the hint
      says "Searching names and descriptions"; adding a tag writes it as before. **Most used** and an empty filter look as before.
- [ ] Tags page with a catalog: the **Group** chips show under the category chips. A group such as *Clothing* opens a second row with *All clothing* and its parts; a part limits the list to it, **All groups** shows everything again, and changing the category clears the group.
- [ ] **Browse tags** with a catalog, both views: the **Group** list next to the filter limits the Popular tab to a group or one of its parts, with and without filter text, and is greyed out on **Most used**. Without a catalog the list is not shown.
- [ ] Without a catalog, and with `MOOBOX_MANAGER=0`: the same filter searches names only, shows no error, and with the manager off the browser makes no `/lm/` request.

## 12. Tag nodes and autocomplete

- [ ] **Illustrious Tags**, Nodes 2.0 and the classic view: a workflow saved before this release loads with `unknown_tags` *end*, `artist_tags` *before general* and `sort` on. `bad quality, very awa, modern` stay with the quality tags and `sensitive` follows the series.
- [ ] With `unknown_tags` *after series* a LoRA trigger word moves before the artist; with `artist_tags` *after general* the artist follows the general tags; with `sort` off the tags keep their order and only doubles go.
- [ ] **Anima Prompt**, both views: `wlop, score_7, 1girl, (kantoku:1.5)` gives `score_7, 1girl, @wlop, (@kantoku:1.5)`; with `natural_text` *She waits in the rain, smiling.* that sentence follows the tags unchanged in `prompt` and is absent from the `tags` output, as are connected `trigger_words`. `@_@, wlop, 1girl` gives `1girl, @wlop, @_@`. A workflow saved with only the `prompt` output keeps its link. A saved image made through either node holds the same ordered prompt in its metadata.
- [ ] **Anima Prompt** layout, both views: `natural_text` on top, the tag field below it, then the tag input with Browse and Sort; `unknown_tags` and `sort` are advanced inputs. A workflow saved before this order (values as tags, unknown_tags, sort, natural_text) loads with every value in its own field, its `trigger_words` link and its size.
- [ ] Tag field of Tag Prompt, Tag + Text Prompt, Illustrious Tags and Anima Prompt, the text inputs `natural_text`, `text` (Wildcards, Prompt Encode), `negative_text`, `tags` and `extra_tags` (Anima to Illustrious Tags), and **Edit source words** of Trigger Words, both views and both themes: a workflow saved with ComfyUI's own text field in those inputs keeps its values and node sizes, also for a text input shown on a subgraph node; `natural_text` gets no tag autocomplete, the others do; no border, the label above the text, the text size of ComfyUI's own text fields. **Expand** opens the text in a large editor with tag autocomplete; **Fill the window** enlarges it; Escape, Close and a click on the backdrop write the text back. Removing the node closes an open editor. A saved node keeps its size.
- [ ] **Anima to Illustrious Tags**, both views, linked to the `tags` output of Anima Prompt and with typed tags: `score_7, safe, long hair, (@wlop:1.5), @someone new, 1girl` gives `1girl, general, (wlop:1.5), someone new, long hair`. A typed `@_@` keeps its `@`. `extra_tags` *masterpiece, detailed eyes* puts `masterpiece` in front and `detailed eyes` with the general tags; connected `trigger_words` follow the `unknown_tags` choice.
- [ ] One Load LoRA Stack with an Anima and an Illustrious LoRA, its `LORA_STACK` linked to two LoRA loaders with **family** *Anima* and *SDXL*: `loaded_loras` of each names only the LoRA of its family; with **family** *Any* both are named.
- [ ] **Sort** button (Illustrious Tags and Anima Prompt only, not on Tag Prompt), both views: the field is rewritten in the order the node sends, following `quality_tags`, `unknown_tags` and `artist_tags`; Anima Prompt adds the `@`. Ctrl+Z brings the old text back. A second press changes nothing.
- [ ] Tags page of MooBox LM, with a workflow open that has a tag node: **Send to ComfyUI** on a row, on the selection bar and in the tag's details adds the tags to the node; sending the same tags again adds nothing. With several prompt and tag nodes the picker asks which one; without any, the message offers Copy.
- [ ] Autocomplete: type `(@wlo` and accept: the field holds `(@wlop` without a comma. Type `hatsune miku \(voc` and accept: the whole tag is replaced, not doubled.

## 13. Characters

- [ ] `/lm-ui/characters`, **New character** from nothing, from a pasted prompt and from a recipe. With a tag catalog the tags land under face, body, outfit or
      left out; a tag can be moved before you create. A recipe brings its negative and LoRAs along.
- [ ] Add images with the button, by dropping them and by pasting. A wide character sheet shows whole. Set a kind, an outfit, a rating and the cover; an image rated
      above the blur setting is blurred in the list and on the page.
- [ ] Edit in two tabs: changes of different fields are both kept; for the same field the page asks what to keep.
- [ ] **Send tags** with the chosen outfit and **Send LoRAs** to an open workflow, in Nodes 2.0 and the classic view.
- [ ] **Copy from Preset Stack** adds only the LoRAs that are not in the list yet. **Duplicate** copies the images too.
- [ ] **Delete** then **Undo**; with trash days set, delete, restart and restore from Recently deleted.
- [ ] Inside ComfyUI (overlay and sidebar panel): the page fits, and dropping an image adds it to the character and does not load a workflow on the canvas.
- [ ] **Character** node, in Nodes 2.0 and the classic view: Choose lists the covers, pick one, change the outfit, run with `character` connected to
      Anima Prompt or Illustrious Tags and to Prompt Encode. The tags stand once in the prompt, the negative tags are in the negative.
- [ ] Ctrl+Z after an outfit change brings back the outfit and keeps an earlier move of the node. A copy of the node changes on its own.
- [ ] Edit the character in MooBox LM and reload the workflow: **changed in library** shows and the run is the same until **Refresh**.
- [ ] `LORA_STACK` into a LoRA loader applies the LoRAs of the character and gives their trigger words.
- [ ] With `MOOBOX_MANAGER=0` the node says that the saved copy is used, the outfit can be changed and the workflow runs.
- [ ] **Character Image** with each role, in two outfits, also with `MOOBOX_MANAGER=0`; a role without a picture stops the run with a message that says what to do.
- [ ] `%character%/%date%` as file name in Save Image puts the picture in a folder with the name of the character, and without a character in the output folder itself.
- [ ] Right-click a node with pictures of the last run, **Add to character…**: also with several pictures, for ComfyUI's own Save Image, and inside a subgraph. The picture
      is in the character with its role and outfit; adding it again says that it is already there.
- [ ] **New character** from an image with a prompt, from one without, and from the details of a LoRA. The picture is added to the new character.
- [ ] The details of a LoRA list the characters that use it.
- [ ] With a tag catalog, type `long ha` in the face, body, clothing tags and negative fields and in the pasted prompt of **New character**: the list stands at the caret,
      also near the bottom of the window and in the dialog, and is not cut off. Up, Down, Tab and Enter choose, a click or tap too; Escape closes the list and not the dialog.
      `@` suggests artists only. The description, outfit description and notes suggest nothing. A chosen tag is still there after a reload.
- [ ] **Browse tags** beside those fields (not the pasted prompt) opens at hair, *Appearance*, *Clothing* and all groups. A tag goes into the field and out of it at once, also one
      written as `(Long Hair:1.2)`; the dialog stays open. Over **New character**, Escape and a click outside close only the picker.
- [ ] **New character** from a prompt: **Browse tags** at Face and hair, Body and Outfit adds a tag as a chip; one from another section or from Left out moves there. A draft without
      tags (an image without a prompt) offers the same buttons. The created character has the tags as shown.
- [ ] Without a tag catalog the field says once that suggestions need it, and **Browse tags** explains it, both with a link to the Tags page. After a build both work without a reload.
- [ ] Studio, step **Look**, with a tag catalog: type `long ha` in the chip fields. Enter, Tab and a click make the suggestion one chip, without the typed text beside it, and the next
      tag can be typed at once; Escape closes only the list. In `(long ha` it completes inside the bracket. Enter, a comma and leaving the field still add what is typed.
- [ ] **Browse tags** at those fields adds and removes chips; the weights and groups of the other chips stay. It opens at hair, *Appearance*, *Clothing*, and all groups for **Other tags**.
- [ ] Studio: the negative of the look, the pasted prompt of **Start from…**, the quality and negative words of a style, and **What it wears** (**Dress** and the first picture of a
      dress sheet) suggest tags too, and all but the pasted prompt have **Browse tags**. The descriptions and the scene of **Try it** suggest nothing.
- [ ] Studio without a tag catalog: step **Look** says it once, also after typing in several fields. After a build in another tab the fields suggest and the line goes away.
- [ ] The list and the picker in the dark and the light theme, on a phone-width window, and in the overlay and the sidebar panel.
- [ ] **Export** a character and **Import** the file: everything is back under a new name, and the pictures hold no prompt or workflow unless you kept them.

## Known limits to expect

- ModelScope International downloads are off (link only); CivArchive is a hash-lookup fallback only and its answers were never checked against the real site.
- A stored centralized storage mode from before is used only after it is saved again in Settings (the central folder gets its marker file then).
- Two systems that share a central metadata folder and run at the same time: the second one sees a new `.moobox-root.json` only after its next start.
- The metadata archive is never used for lookups until its record format is checked against a real file; the Hugging Face and ModelScope README addresses for AI enrichment are not recorded yet, so those models are skipped.
- The app's own update check was cut.
