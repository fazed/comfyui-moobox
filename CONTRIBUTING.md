# Contributing to MooBox

Thanks for helping out. Please also read [AGENTS.md](AGENTS.md), which holds the fixed design rules of this pack.

## Layout

| File | Contents |
| --- | --- |
| `__init__.py` | Registers all nodes with ComfyUI (`get_node_list`). |
| `nodes.py` | Node classes (V3 schemas): LoRA Loader, Load LoRA Stack, Trigger Words, tag prompts, Seeds, Wildcards (expands the active packs of MooBox LM through `manager.active_wildcards`). |
| `compare.py` | Image Compare, Preview Images and Preview Image nodes. |
| `loaders.py` | Load Checkpoint, Load Diffusion Model and Load Combined: the native loaders with a preview list, plus the cached header check (Anima size and connector, kind of text encoder and VAE). |
| `anima_connector.py` | The network of the Qwen3.5 connector inside Anima 3.8B models, adapted from another project (see `THIRD_PARTY.md`). |
| `anima_expanded.py` | Runs that connector on ComfyUI's own classes: the Qwen3.5 encoder, a CLIP with both text encoders, the conditioning and the connector on the model. Load Combined and Prompt Encode use it. |
| `logic.py` | Pure logic without ComfyUI imports (tags, trigger words, prompts), easy to test. |
| `agent_nodes.py` | What agents are told about the nodes: the handwritten texts (`TEXTS`) and `NodeGuide`, which describes the nodes, writes LoRA and character values and checks workflows from the live schemas. `__init__.py` hands it to the manager with `manager.offer_nodes`; without it the MCP server leaves the node tools out. |
| `save_image.py`, `image_metadata.py` | Save Image and Save Image Advanced nodes, which share `save_images`; `image_metadata.py` holds its pure graph reading, metadata formats, file naming and preview export. |
| `jobs.py` | Read-only job monitor (snapshot route and `moobox_jobs.snapshot` event). |
| `routes.py` | Local HTTP endpoints (`/moobox-lora/...`, `/moobox-model/...`, `/moobox-tags`). |
| `web/` | Frontend. `widgets.js` (loader and triggers), `stack.js` and `stackstate.js` (Load LoRA Stack), `character.js` and `characterstate.js` (Character), `addcharacter.js` and `addcharacterstate.js` (**Add to character…** in the node menu), `librarywidget.js` (what those two share: the copy in the workflow, Choose, Refresh, Edit and the library status), `loaders.js` and `loaderstate.js` (the model list, picker, size label and notes of the three model loaders), `seeds.js` and `seedstate.js` (Seeds), `groups.js` and `groupstate.js` (Groups Toggle), `jobs.js` and `jobspanel.js` (Jobs tab and top bar), `jobswidget.js` and `statswidget.js` (jobs and system stats widgets in the action bar), `compare.js` (Image Compare), `preview.js` and `previewstate.js` (Preview Images, Preview Image), `save.js` and `savestate.js` (Save Image Advanced export button), `autocomplete.js`, `tags.js`, `tagprompt.js`, `textfield.js` (the multiline field in the look of ComfyUI's own, with its Expand editor), `state.js`, `bridge.js` and `bridgestate.js` (the link to MooBox LM: send targets, the **Mark as** menu, opening and writing back library workflows, usage after a run), `modernui.js` (the cached manager probe and the `lm-ui/` deep link), `manager.js` with `open-manager.html` (the page behind the Manager links), `launcher.js` (the MooBox LM top bar button, its setting and commands) with `launchermenu.js` (the values of that setting and the options menu next to the button) and `embedpanel.js` (MooBox LM inside ComfyUI: the one `lm-ui/?embed=1` frame that the sidebar panel and the overlay share, and where it waits while both are closed), `moobox.css` (imports `css/tokens.css`, the only place with colours, `css/base.css` with the shared `mb-` components, and one sheet per node in `css/`, such as `css/jobs.css` and `css/compare.css`), linked once through `styles.js`. Modules named `*state.js` hold pure logic and are tested without ComfyUI. |
| `manager/` | MooBox LM backend (MIT). `core/` is pure Python, `http/` holds the aiohttp routes, `comfy.py` is the only file that imports ComfyUI. Routes are registered unless the environment variable `MOOBOX_MANAGER=0` is set. `python -m manager.devserver --port 8189 --user-dir <scratch dir>` serves the same routes without ComfyUI. Its tests are `tests/test_manager_*.py`. The tag catalog (`core/tagcatalog.py`, `http/tag_routes.py`) is a separate, rebuildable SQLite file under `<user dir>/moobox/tags/`; [docs/tag-discovery-proposal.md](docs/tag-discovery-proposal.md) holds its measurements and `docs/tag-discovery-eval.tsv` the queries to measure a ranking change with. Characters (`core/characters.py`, `http/character_routes.py`) are files, one `<id>.character.json` with its images beside it in `<user dir>/moobox/characters/` or the folder of the setting `characters_path`; there is no table for them. `core/charactertext.py` builds the prompt text of a character, for the page and for the Character node, and holds the rule for repeated tags; `core/characterdraft.py` divides a prompt over its fields; `core/characterfiles.py` says where the images of a character are, also for the Character Image node with the manager off; `core/characterarchive.py` is the export and import of one character and `core/imagemeta.py` takes the metadata out of an image without encoding it again; `core/entries.py` holds the LoRA list checks that characters and Preset Stacks share; `core/loraheader.py` tells from a LoRA's header whether it has a text encoder part, for the nodes too; [docs/character-library-proposal.md](docs/character-library-proposal.md) holds the design. `core/characterbuild.py` holds the measures of the neutral figure with the words each step adds, the presets, the bases and the check that refuses a nude base for texts that name someone who is no adult. The Studio (`core/studio.py`, `http/studio_routes.py`) keeps designs, one folder each with `design.json` and its pictures in `<user dir>/moobox/studio/designs/`, and styles in `studio/styles/`; the manager stores what names the files and the page owns what a design means (`state`, `ui/src/utils/studio.ts`). `core/studioflow.py` fills in the built-in workflows of `manager/studio/` (API format, one per task and model family, with named nodes) and makes every prompt and instruction; a test checks each of their nodes and inputs against the source of ComfyUI. `core/studiofiles.py` says where a picture of a design is, also for the Studio Image node with the manager off. [docs/character-studio-proposal.md](docs/character-studio-proposal.md) holds the design and what was measured. A backup (`core/backups.py`, its recipe, character and Studio files in `core/backupfiles.py`) has a `manifest_version`: raise it when an older MooBox could not restore the new content, and keep the older versions restorable. The MCP server for agents is `core/mcp.py` (the protocol), `core/mcp_tools.py` (the tools, on top of the lookups of the in-app assistant in `core/agent_tools.py`), `core/mcp_canvas.py` (the tools for the open ComfyUI tab, over `core/bridge.py`, offered only with the setting `mcp_canvas`) and `http/mcp_routes.py` (`/lm/mcp` and its token). |
| `skills/moobox/` | The skill that teaches an agent to use that MCP server together with `comfy-mcp`. Keep it, the server instructions and the tool descriptions in step: they may only name tools that exist. |
| `ui/` | MooBox LM web app (Vue, served at `/lm-ui/`). See `ui/README.md`; `ui/dist` is committed: after a change in `ui/src` run `bun run test`, `bun run typecheck` and `bun run build` in `ui/` and commit the rebuilt `ui/dist`. When several branches change `ui/src` at the same time, leave `ui/dist` out of them and rebuild it once after merging; `bun scripts/source-hash.cjs check` in `ui/` fails when the committed `ui/dist` is older than `ui/src`. |
| `THIRD_PARTY.md`, `LICENSES/` | What is bundled into committed files (the web app's packages, fonts and icons) with licenses, and the license texts; keep it in step with `ui/package.json`. |
| `migrate_workflow.py` | Converts an exported workflow into a copy that uses the MooBox nodes. |
| `tests/` | Python tests (`test_*.py`) and JavaScript tests (`*.test.mjs`). |
| `.github/workflows/`, `pyproject.toml` | `ci.yml` runs the Python, `web/` and `ui/` tests, the type check and the `ui/dist` source-hash check on every push and pull request. `publish.yml` publishes to the Comfy Registry. `pyproject.toml` holds the registry metadata. |

## Running the tests

From this folder, after every behavior change:

```bash
python -m unittest discover -s tests -p "test_*.py"
bun test ./tests/
```

`python tests/run_parallel.py` runs the Python tests one module per process, several at a time (`-j N`; default half the CPUs so the machine stays usable, all up to 8 when `CI` is set), in about a third of the time. While working, two shorter runs help:

- `python tests/run_parallel.py --smoke` runs a short set of fast modules.
- `python tests/run_parallel.py --changed` runs the tests for the files changed since `master` (or `--changed <branch>`), including uncommitted and untracked files, and prints why it picked them. Add `--dry-run` to see the plan only.

Run the full set before a merge. For the web app, run `bun run test` and `bun run typecheck` in `ui/`.

`tests/test_public_clean.py` scans the tracked text files for local user paths and for names that must not appear outside the credits; it is part of `--smoke` and runs for every `--changed` set.

The node and environment variable tables in the README are generated: after adding, removing or renaming one, run `python scripts/update_readme.py` and write the description of a new row by hand. `python scripts/update_readme.py --check` fails when the README is out of date.

Async tests wait for a condition with `wait_support.until` or an injected fake clock, never with a fixed sleep followed by an assertion; only the `*_load` modules measure wall-clock time.

Lessons from tests that failed only under load (they passed alone and failed on the Windows runner):

- `LibraryTestCase.first_scan` returns when the page you asked for is idle *and* no scan of the start-up is left (`library._scanning()`). A scan or a restore asked for earlier is joined to a running one or refused with 409.
- A settings change, a restore and a scan start a rescan of their own, a moment later. Let it end (`wait_idle`, `until(lambda: backups.active() is None)`) before you delete a file by hand or ask for the next restore. The `restore` helper of the backup tests asks again on a 409 `busy`; tests about that refusal pass `busy_ok=True`.
- Wait for a debounced result with `vi.waitFor` (vitest) or `until`, not with a fixed pause. Do not assert how many loop turns or how many seconds something took unless the module is a `*_load` module; assert where the work ran instead (the writer threads, not the main thread).
- ComfyUI lists a LoRA in a folder as `styles\name` on Windows, and the nodes and agent tools pass that name on. Symptom: `test_agent_nodes` passed on Linux and failed only on the Windows runner. Give a test `/` as input and expect `listed(name)` (`tests/agent_nodes_support.py`).
- A Windows read can fail for an instant while `os.replace` swaps a file; a thread that reads it in a test catches `PermissionError`.
- A refused loopback connection costs about 2 s on Windows. A test about refusals patches `loop.sock_connect` for the port of the closed server and refuses at once.
- The default `-j` is half the CPUs, so the machine stays usable; use `--changed` or `--smoke` while working and the full run before a merge. If a module still fails, run it alone before you blame the code; a failure that only shows under load is a race in the test or the code, not noise to retry. An example: a route that streams a temporary file removes it after the last byte is sent, so a test that has read the answer waits for the folder to be empty before it checks it.

All JavaScript and TypeScript runs with [bun](https://bun.sh), not Node.js. Run the Python tests with an
interpreter that has `aiohttp`, such as ComfyUI's own `.venv`.

## Adding a node

1. Add a class based on `io.ComfyNode` to `nodes.py` (or its own file) with a V3 schema (`define_schema` and `execute`).
2. Add it to `get_node_list` in `__init__.py`.
3. If the node has its own widget, give the input `extra_dict={"widgetType": "MOOBOX_..."}` and register that widget in a `getCustomWidgets()` in `web/`. Use `socketless=True` if the field should not get an input socket.
4. Put pure logic in `logic.py` and add a test for it.
5. Write the text for agents in `TEXTS` of `agent_nodes.py`: purpose, when to use it instead of a core node, what goes wrong over the API, and for an input that holds JSON its format with an example. Do not repeat types, defaults or options: those are read from the schema. `tests/test_agent_nodes.py` fails when a node or JSON input has no text, when a text names an input or output that does not exist, and when an example is not accepted. Update the text when you change what an input means.
6. Run `python scripts/update_readme.py` to add the node to the README's node table, and write its "What it does" cell in plain words.

## Things to keep in mind

- Node IDs and saved widget names stay stable, otherwise existing workflows break.
- No internet access. The only exception is the tag download the user starts themselves.
- Do not touch ComfyUI itself or other node packs. Use their public nodes and APIs.
- Test frontend changes in both Nodes 2.0 (Vue) and the classic view.
- Keep personal details out of docs, tests, comments, commit messages and release notes: no real model, LoRA or folder names, user names, host names or paths from your own setup. Say "a model whose only preview is a video", not its file name; use made-up names such as `a.safetensors` in tests.
- Keep changes small and focused: one behavior change per commit, with a short, direct commit title (`Fix ...`, `Add ...`).

## Lessons from the Studio

- Open the socket before you queue. ComfyUI sends `execution_start` and `progress` only to the client id that queued the job, and only to a socket that is open at that moment. Symptom: the first tile read "Waiting in the queue" while its picture was being drawn. `send` in `ui/src/composables/useStudio.ts` listens first and queues second, and `sync` marks a job that ComfyUI reports as running. The fake queue of `ui/tests/studioBackend.ts` records how many sockets were open when a job came in (`listening`).
- A list in a popover has no height yet in the tick after it opened. Symptom: Up in a closed file picker chose the last row, which stayed out of sight. Cause: the list scrolled to it before the popover was placed. Scroll when the list gets its size (`useResizeObserver` in `StudioCombobox.vue`) and set `scrollTop` of the list itself: `scrollIntoView` can move the dialog behind it. jsdom has no layout, so check it in the browser.
- A segment of `.lm-seg` shares the width of its strip equally, so a long label is cut ("urnaround") or wraps when the strip is sized by its content. Where the strip stands in a row of its own content, give each label `flex-none` and the text `whitespace-nowrap`. Unit tests do not see it: measure `scrollWidth > clientWidth` of every segment in the browser.
- jsdom has its own `Blob`. A `Response.blob()` of the runtime is not one, and a `FormData` of jsdom refuses it: a fake `fetch` answers a picture with a jsdom `Blob`. `File.text()` is missing there; read with a `FileReader`, which needs `setImmediate`, so fake timers name what they fake (`toFake: ['setTimeout', 'clearTimeout', 'Date']`).
- A colour word can stand after other words of a tag: `short red hair` names the hair as `red hair` does (`colourOf` in `ui/src/utils/characterColours.ts`). Test a helper that reads tags with tags as people write them, not only with the shortest form.
- The `key` of a chip must not hold a value the user changes on that chip. With the whole tag as key, a new weight makes a new element: the popover closes and the focus drops to the page. Key on the place and the text without its weight, and test it: change the weight twice from the keyboard and check `document.activeElement`.

## Lessons from the library

- The type Civitai gives is that of the model page, not of the file. Symptom: a text encoder stood among the checkpoints, and a diffusion model among the text encoders. Cause: a download went to the folder of the page type or the chosen folder, and uploaders publish a text encoder as a "Checkpoint" with the file type "Model". The library shows the type of the folder, so the mistake stayed. `manager/core/modelkind.py` reads the kind from the header of the file; add a new model family to its patterns with a case in `tests/test_manager_modelkind.py`, and let a header that does not say it clearly stay unknown: a wrong guess moves a file.

## Layers in the web app

The shared components of `ui/src/components/ui/` stack in this order: the details flyout (sheet, `z-80`), dialogs (`z-82`), alert dialogs (`z-83`), then dropdown menus, sub menus and popovers (`z-84`). A dialog, alert or menu opened from the flyout has to appear above it; new overlay components take their level from this list instead of a new number. The toasts (`ToastHost.vue`, `z-90`) lie above all of these, so an Undo stays in reach while a dialog is open; they sit at the bottom centre of the page area, and a bar that floats at that edge publishes the room it takes as `--lm-toast-lift`, as the selection bar does. A list at the caret of a field (`TagSuggestionList.vue`) is a `popover` inside its dialog: the browser's top layer does not clip it, and to the dialog a click in it is not one outside.

## Lessons for writing nodes

These come from bugs we already had. Check them before you start and again before you call a node done.

**Refreshing and cleanup**
- Do not poll with `setInterval` unless the interval is needed for upkeep that events cannot cover (such as the system stats meter, which samples CPU and memory and pauses while the document is hidden); justify such a timer in the code and test its cleanup. Do not listen to every click or key on the document to refresh a node. ComfyUI sends no event when a group, a node position or a node mode changes. Refresh on creation, on workflow load (`afterConfigureGraph`, `onConfigure`, `onAdded`), when a widget changes (`widget.callback`), after the node's own actions and on an explicit Refresh button.
- Everything a node starts has an owner that stops it: listeners on `document`, `window` or `api`, timers, observers, popups and menus appended to `document.body`. Clean up in `node.onRemoved` or `widget.onRemove`, and test it: add the node, remove it and check nothing is left. Also check what happens when a popup or menu is open while the node is removed.
- An element removed under the pointer gets no `pointerleave`. A hover preview that is hidden only on `pointerleave` stays on screen when its row goes away: a pick, Escape, or a search that rebuilds the list. Hide it wherever the hovered element is removed or replaced, and test it: hover a row, then pick it, close the list and type in the search, and count the preview elements in `document.body`.
- An `<img>` whose picture failed keeps the browser's broken-image icon after its `src` is removed; only an element that never had a `src` draws as an empty box. Give a failed thumbnail a blank picture as `src` and keep its empty mark (`thumbnail` in `web/loaders.js`). Test in a browser with a model that has no preview: unit tests do not draw the icon.
- A dialog on the body does not hold Tab: after its last control the focus lands on the canvas behind it. Call `keepTab` (`web/widgets.js`) in the dialog's keydown, and keep list rows that the arrow keys drive out of the Tab order (`tabIndex = -1`, and the scrolling list itself too).
- Debounce with a single timer that you clear on input and on removal. A debounce is not polling, but it still needs that cleanup.
- Move repeating animations to CSS (`@keyframes`) so the browser pauses them when the tab is hidden.

- Rebuilding a widget's content must keep the focus inside it. Symptom: after a click in the LoRA list the wheel zoomed the canvas instead of scrolling, until the pointer left the node and came back. Cause: Nodes 2.0 gives the wheel to an element with `data-capture-wheel` only while the focus is inside it, and `replaceChildren` removed the focused button, which drops the focus to the page. Use `captureWheel` and `keepFocus` from `web/widgets.js` and give controls a `data-focus` that stays the same. Test: click a switch for real, dispatch a `WheelEvent` on a card and check that `app.canvas.ds.scale` did not change.

**Graph and subgraphs**
- Node ids and a link's `origin_id` can be numbers or strings (`"-10"` for the inputs of a subgraph after *Convert to Subgraph*); compare them as one type.
- Do not trust `group.recomputeInsideNodes()` or `node.boundingRect` for a subgraph that was never opened: sizes are not computed yet and the first group claims every node. Compute membership from `pos` and `size` (`nodesInside` in `web/groupstate.js`).
- Nodes can sit in a subgraph (ids like `12:34`) and a subgraph definition can be shared by several instances. Handle both whenever you read or write the saved workflow, and say so in the README when switching something affects every copy.
- A bypassed or muted node removes its links from the prompt. A node that falls back to saved text when its input is missing will then send stale values. Decide what it should output in that case.

**Saved workflows**
- Append new widgets at the end and never reorder `widgets_values`; keep widget names stable. When a change makes old values mean something else, ship the conversion in `migrate_workflow.py` with the change. The one way to move a widget that already ships: give the node definition the old order as `nodeData.fallbackWidgetsValuesNames` in `beforeRegisterNodeDef` (Anima Prompt in `web/tagprompt.js`), so the frontend reads saved values by name, and test a workflow saved in the old order in both views.
- State that must survive a reload belongs in a widget value. Say in the README what does not survive (for example Image Compare results).
- Saved entries that can pile up (such as trigger groups that are no longer present) need a way to forget them.
- A Load LoRA Stack node reports **changed in library** when the `revision` of its stack differs from its copy. Raise the revision only for what the node
  runs from (LoRAs, strengths, word choices) and the name; a pin, tags or the time of the last use keep it, and the page sends only the fields that changed.
- A saved LoRA or model name can hold the folder of another system. Match it on the server with `resolve_lora_name` or `resolve_model_name` (`logic.py`), never rewrite it, and compare it in the editor through
  the file the server found (`file` in `web/animafit.js` and in the answer of `/moobox-model/family`); comparing the saved names lists the same LoRA twice.
  A combo field needs `validate_inputs` with that field by name, or ComfyUI refuses the value before the node runs; with `**kwargs` ComfyUI skips its checks of every other field too.
  MooBox must also draw that combo itself (`widgetType` in `extra_dict`): ComfyUI's frontend lists a plain combo whose value is not in its list under "Missing models".
  Such a field stands between ComfyUI's own: give it their row (height 24, `margin` 0) and set its look per view in CSS from the parent (`.dom-widget >` is the classic view), as `.mb-component` in `web/css/loaders.css`.
  `listedName` in `web/loaderstate.js` repeats the model rule for the notes of Load Combined; change both together.
- A recipe links to a model by hash or Civitai version only. An import can run before the library has computed its hashes, so an empty hash of a model found by name must
  never replace the one the image names (`entry_for` in `manager/core/recipe_analysis.py`). A file that matches by name alone is reported as `possiblePath`, never as `inLibrary`.
- A setting whose text promises an action on disk needs a test that checks the files, not only the saved value: the recipes folder said for a long time that it moved the recipes
  (`change_root` in `manager/core/recipes.py`).
- `LORA_STACK` is MooBox-internal: rows are `(name, model strength, clip strength, selection)` (`logic.stack_rows`), where `selection` is the entry's trigger
  word choices in the loader's shape or `None` for all words. It lives in memory only; other packs' nodes, which unpack three values, cannot read it.
- `image_metadata.py` works out again what the nodes did. When the two hold a rule each, they drift apart: the saved prompt missed the trigger words of every LoRA that came
  through a `LORA_STACK`, and counted LoRAs that the loader's family had left out. Put such a rule in `logic.py` and call it from both (`loader_words`, `chosen_words`,
  `family_entries`), and test it by running the node and comparing its output with `extract_generation` for the same graph.

- ComfyUI puts a workflow you load under the name of an open tab in that tab. Symptom: opening a recipe's workflow called "Lighthouse" while an unsaved "Lighthouse" was open replaced it without a question, and under the name of a
- The canvas report of `web/bridge.js` waits 300 ms for more changes. Symptom: `get_canvas` right after `open_workflow` gave the nodes of the tab before with the workflow of the new one. An event that answers a caller sends the report first, then the answer (`tests/bridge.test.mjs`).
  saved workflow it opened in the tab of that file, so that Save would overwrite it. Cause: `loadGraphData` and `loadApiJson` look for a workflow by its name. Choose a name that no open or saved workflow has (`freeName` in `web/bridgestate.js`) and pass `newWorkflow: true`, which frontends
  that know it follow. A file of the Workflows library goes back to its own tab, recognised by `file_path` in `extra.moobox_lm` and never by the name alone, and only after a question when that tab has unsaved changes (`libraryTarget`).
  ComfyUI's `isModified` does not answer that: it misses an edit that is not recorded yet and is also true for a workflow nobody edited. Use the marker's `dirty`, which the bridge also writes into the state ComfyUI keeps for a tab that is not active, and for the active tab the live graph.
  A name replaces a tab only while that tab is active, so bring it to the front first. Close the overlay only when the workflow really opens (`onWorkflowOpening`), or the question stays hidden behind it. Raise `VERSION` in `web/bridge.js` when the manager relies on something an older page cannot do. A load can also fail without an exception, with the answer `false`: check it before you touch `app.rootGraph`. Test: "opens under a free name" and "unsaved changes of a library file" in `tests/bridge.test.mjs`.

- Switching to another workflow tab does not always configure a graph: a frontend that keeps the graph of every open tab only shows it again and calls `afterLoadGraph`, not `afterConfigureGraph`. Symptom: what the bridge reported was still the previous workflow, so node
  ids pointed at the wrong nodes. Refresh in both hooks (`web/bridge.js`). Test: "switching to another workflow tab" in `tests/bridge.test.mjs`.

- A workflow in API format (an agent's, a dropped API JSON or a picture with only a `prompt`) puts what `serializeValue` sends into the widget, not what the widget saves, and may leave out every key the server has a default for.
  Symptom: Seeds opened with `[-1]` showed "undefined" and sent `[null]`; a LoRA with only a name and strength showed an empty CLIP strength, and Trigger Words without `groups` stopped the whole load. Cause: `setValue` took the JSON as its own state.
  Read every value through one function in the `*state.js` module that accepts both forms, fills in the server's defaults and never throws (`readSeeds`, `readEntries`, `readSelection`, `readStack`).
  `loadApiJson` sets the inputs node by node in the order of the JSON and calls `widget.callback` after each, without `onConfigure`; a link whose output does not exist yet is tried again at the end, so `setValue` must add the outputs itself.
  A widget that depends on another one (`default_active`) has to cope with either order. Tests: "in API format" in `tests/seeds.test.mjs`, `tests/widgets.test.mjs` and `tests/stack.test.mjs`.

**Behaviour at the edges**
- Do side effects such as advancing a seed only after ComfyUI accepted the prompt. A rejected prompt (HTTP 400) must change nothing.
- Think about every route into a node: the editor, the API without the frontend, bypassed or muted nodes, pasted and cloned nodes, undo and redo, workflows saved by an older version.
- The size of an Anima model or LoRA follows from its main blocks (28, 40 or 52); never count or renumber the blocks of `llm_adapter`, which also have `blocks.N` in their names. The server decides how a LoRA fits (`logic.py`, `/moobox-lora/fit`); the editor finds the model and shows the answer (`web/animastate.js`, `web/animafit.js`).
- A recommended CLIP strength belongs to the recommended strength. Symptom: a LoRA with the tip 0.8 and CLIP 0.4, sent at 0.6, arrived with CLIP 0.4. Cause: each place that sends a LoRA copied the
  tip as it was. Keep the proportion (0.6 and 0.3; base 1 without a recommended strength, CLIP equal to the strength when that is 0) through `clipStrengthFor` (`ui/src/utils/workflow.ts`) and
  `recommended_clip` (`manager/core/mcp_tools.py`). Both are tested on the same cases, `tests/clip_cases.json`; change them together.
- Say that a LoRA has no text encoder part only when every key of its header is a known diffusion name (`text_encoder_part` in `manager/core/loraheader.py`); anything else is unknown and shows nothing.
  `tests/test_lora_clip.py` compares the prefixes with ComfyUI's own key mapping, so a new text encoder name in ComfyUI fails there.
- Do not reject user input that the downstream node can use; only refuse what would break it.
- `validate_inputs` and `fingerprint_inputs` get `None` for an input that comes through a link, also for one the editor gives no socket. Symptom: a prompt of an agent with a linked `loras` was refused with a TypeError.
  Cause: the check read the value as JSON. Accept `None` there and check the value in `execute`, with an error that names the input (`check_entries` and `loader_entries` in `nodes.py`). Test it with ComfyUI's own validation and executor (`LinkTests` in `tests/test_api_prompts.py`).
- A value that a node draws itself while running is in no metadata: save nodes read the prompt. Symptom: a picture made over the API with seed -1 in Seeds had no seed in its parameters, recipe and file name, and -1 in its embedded prompt.
  Cause: only the editor replaces -1, before queueing. The node now writes the drawn seed into the prompt of its run (`Hidden.prompt` with `Hidden.unique_id`), which ComfyUI hands to every save node, its own included; the cache keys are made before that. Test: `SeedTests` in `tests/test_api_prompts.py`.
- Stable Diffusion 1.x/2.x and SDXL share their layer names. Symptom: an SD 1.5 LoRA counted as SDXL and the check of a workflow gave no warning. Cause: `lora_family` looked at the names only. Tell them apart by the width of the cross-attention input and the block layout (`sd_family` in `logic.py`),
  and keep SDXL when the header does not tell. The **family** filter *SDXL* keeps covering both (`in_family` in `nodes.py`), as saved workflows rely on it. Test: `tests/test_lora_family.py`.
- A file in `models/checkpoints` may hold only the diffusion model (most Anima files); Load Checkpoint then outputs CLIP and VAE as `None` and the next node
  fails with "clip input is invalid: None". The MooBox loaders therefore list checkpoints by what their header holds (`checkpoint_options`, `unet_options` in `loaders.py`, tested in `test_loaders.py`).
- ComfyUI loads a text encoder file it does not recognise as an empty CLIP-L, without an error; only "clip missing" in the log tells. MooBox therefore reads the header (`component_kind` in `logic.py`)
  and says so in Load Combined. An unreadable header means unknown, never wrong.
- A click in a DOM widget needs `app.canvas.emitBeforeChange()` and `emitAfterChange()` around the change to be its own undo step (`setField` in `web/loaders.js`). ComfyUI saves its undo state on mouseup, before the click, and does not listen to `graph.beforeChange()`;
  without the canvas events Ctrl+Z also takes back the change before it.
- The same holds for every change that is not a click on the canvas: Enter or Tab in a text field, a choice in a dialog and a `moobox_lm.*` event save no undo step either. Give each node one function that writes the value between the two canvas events (`write` in `web/tagprompt.js`, `commit` in `web/seeds.js`),
  and let a dialog report its change with a `change` event on the field instead of writing the widget itself (`toggle` in `web/tagmodal.js`). Test it with a moved node before the change: the move has to survive the first Ctrl+Z.
- A request that is still running when the value it was started for changes must be aborted, and its answer ignored (`openDetails` in `web/loaders.js`): otherwise the page of the previous model opens.
- A widget that shows something only needs `widget.serialize = false` to stay out of `widgets_values`; `serialize: false` in its options only keeps it out of the prompt.
- The minimum height of a DOM widget counts every line it draws, headings included (`listLines` in `web/groupstate.js`). When the content changes, only grow the node to `computeSize()`; setting it back to that size throws away the height the user chose.
- A control that only some rows of a list have, or whose text changes width (a count such as 4/8), moves every control beside it. Give it one slot of fixed width in every row, empty where there is nothing to show, so the controls form columns (`.mb-word-count`).
- A list that fills itself again when a late answer arrives must keep the row the user moved to, not go back to the current value (`refill` of `openNameList` in `web/loaders.js`). Better still, change only the part the answer is about, as the labels of the model list do.

**Performance**
- Measure before you optimise, keep the numbers in the commit message and fix only what the numbers justify. Load big data (such as the tag list) lazily, only when the feature is on, and let HTTP revalidate it instead of `no-store`.
- Load shared assets once (`web/styles.js`), remove CSS and code that nothing uses (grep to prove it) and avoid rebuilding DOM or re-syncing other widgets when nothing relevant changed.

**Tests**
- Put pure logic in `logic.py` or a `*state.js` module so it runs without ComfyUI, and test the behaviour you changed, including the failing case.
- Python tests need an interpreter with `aiohttp` (ComfyUI's `.venv`); JavaScript tests run with `bun test ./tests/`.
- In a git worktree outside ComfyUI's folder set `COMFYUI_ROOT`, or the tests that load ComfyUI are skipped without failing. Look at the number of skipped tests.
- Test both Nodes 2.0 and the classic view, and the light theme, or write down that you did not.
- A test below a module function is part of that function and never runs, without an error. Symptom: `test_the_family_of_a_model` was not in the count. Keep helpers above or below the class, and check that the number of tests rises with a new one.
- Run the Python tests in one process too (`unittest discover`), not only with `tests/run_parallel.py`: there the test modules share `sys.path` and `sys.modules`, so a module that passes alone can break another one. A new module that loads the real ComfyUI at import made `import nodes` find the pack's own `nodes.py` (`add_comfy_to_path` in `tests/comfy_support.py`).

## Releasing to the Comfy Registry

1. Raise the version in both `pyproject.toml` and `manager/core/version.py`; `tests/test_release.py` fails when they differ.
2. Rebuild `ui/dist` if `ui/src` changed (`bun run build` in `ui/`) and commit it. The registry zips the repository as it is.
3. Merge to `master`. A change to `pyproject.toml` starts `publish.yml`, which checks the `ui/dist` hash and the version and then publishes the version in `pyproject.toml` and creates the GitHub release `v<version>` with generated notes. Run it by hand from the Actions tab with *Run workflow* when needed.

A published registry version cannot be replaced or withdrawn from here, so merge a `pyproject.toml` version change only when the release is final. Ask the owner first when a push would start the publish.

The workflow needs the repository secret `REGISTRY_ACCESS_TOKEN`, a personal access token made for the publisher `fazed` on registry.comfy.org. Without it the publish step fails and nothing is published.

When the version changes, also update every place in the documentation that names it (README, `docs/`, this file).
