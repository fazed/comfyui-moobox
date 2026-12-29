# MooBox

MooBox adds two things to ComfyUI. First, a set of nodes: a LoRA loader where you pick trigger words with a click, prompt
helpers with tag suggestions, wildcards, seeds, image compare and image saving. Second, **MooBox LM**: a library for all your
models that opens in its own browser tab. There you can see your LoRAs, checkpoints and embeddings with their pictures, find
new ones, download them, and send one into your ComfyUI workflow with one click.

MooBox LM is on by default. You can switch it off, and the nodes keep working without it.

![MooBox LM showing a library of LoRAs with the base model quick filter and the quick view panel, dark mode in the upper left and light mode in the lower right](docs/screenshots/lm-ui.png)

<sub>Demonstration library. The models and pictures are credited in [docs/screenshot-credits.md](docs/screenshot-credits.md).</sub>

Browsing Civitai? The **MooBox LM Companion** browser extension ([fazed/moobox-lm-companion](https://github.com/fazed/moobox-lm-companion))
shows which models you already have and starts downloads in MooBox LM for you.

**Documentation is in the [wiki](https://github.com/fazed/comfyui-moobox/wiki):** [Getting Started](https://github.com/fazed/comfyui-moobox/wiki/Getting-Started), a page for every node, [Example workflows](https://github.com/fazed/comfyui-moobox/wiki/Example-Workflows),
the [MooBox LM web UI](https://github.com/fazed/comfyui-moobox/wiki/MooBox-LM-Web-UI) and [Troubleshooting and FAQ](https://github.com/fazed/comfyui-moobox/wiki/Troubleshooting).

## Get started

1. Open a terminal in ComfyUI's `custom_nodes` folder and download MooBox.

   On Windows (PowerShell):

   ```powershell
   cd ComfyUI\custom_nodes
   git clone https://github.com/fazed/comfyui-moobox
   ```

   On Linux or macOS:

   ```bash
   cd ComfyUI/custom_nodes
   git clone https://github.com/fazed/comfyui-moobox
   ```

2. Restart ComfyUI. You do not need to install anything else.
3. Click the **MooBox LM** button (the box logo) in ComfyUI's top bar. MooBox LM opens on top of the canvas.
4. The first time, MooBox LM shows the folders it found and asks where to keep model information. Press **Start scan**, then
   open **Settings** to add your Civitai API key and any extra folders.

Then follow [Getting Started](https://github.com/fazed/comfyui-moobox/wiki/Getting-Started) for your first workflow. Upgrading from a previous installation? MooBox LM
copies the old settings and usage counts once on its first start and leaves the old files as they are.

## What you need

- A recent ComfyUI. MooBox follows ComfyUI 0.46.4 and its frontend 1.59.6; older versions are not tested.
- Windows, Linux or macOS.
- Both node looks in ComfyUI work: the new one (Nodes 2.0) and the classic one.
- Nothing else to install. aria2c and an AI service are optional.
- Your privacy: the nodes do not go online. The only exception is the tag list for the tag suggestions, and only when you click
  its **Download from URL** button. MooBox LM only goes online when you ask for something, such as a look-up or a download, or when you
  switch on a setting that does so. It sends no usage data anywhere.

## The pages of MooBox LM

Open MooBox LM with its button in ComfyUI's top bar, or go to your ComfyUI address followed by `/lm-ui/`, for example
`http://127.0.0.1:8188/lm-ui/`. The [wiki](https://github.com/fazed/comfyui-moobox/wiki/MooBox-LM-Web-UI) lists every page and its address.

The **Tags** page finds a Danbooru tag when you only know what it looks like: type "hair covering one eye" and it shows `hair_over_one_eye` with its
description. Select tags and copy them as a prompt, or press **Send to ComfyUI** (on a row, on the selection or in a tag's details) to add
them to a tag or prompt node of the open workflow; tags the node already holds are not added twice. The **Group** chips narrow the list
to one kind of tag, such as clothing or poses, and then to a part of it such as headwear. It needs a tag catalog, which the page downloads (about 145 MB from Hugging Face) and builds
on your computer when you press **Download and build tag catalog**; searching happens locally and in English. With a catalog, the **Browse tags**
window of the tag prompt nodes searches descriptions too and gets the same groups as a **Group** list next to its filter.

You do not need a second browser tab. MooBox LM shows inside ComfyUI in two ways, and the arrow next to the top bar button lets you
pick one of them or a browser tab each time:

- **Overlay**: the top bar button opens the whole of MooBox LM on top of the canvas. Close it with its close button, a click next to
  it, or the button again. Escape closes it too while the overlay itself has the focus; inside MooBox LM, Escape belongs to its own
  dialogs. Opening a workflow from MooBox LM closes the overlay so you see the workflow.
- **Sidebar panel**: the **MooBox LM** tab in ComfyUI's sidebar shows the compact layout next to the canvas, so you see a
  **Send to ComfyUI** arrive. Drag the edge of the sidebar to make it wider.

Both show the same MooBox LM, and closing one keeps it as you left it: the page, the search text, the filters, the place you
scrolled to and an open dialog are there again when you open the overlay or the panel the next time, also when you switch from one to
the other. While it is closed it stays in memory and asks the server nothing. If you would rather start on the first page every time,
set **Settings > MooBox > MooBox LM > When the overlay or sidebar panel opens again** to **Start on the home page**; MooBox LM is then
closed together with its panel. After a reload of the ComfyUI tab, and in a browser that cannot move a frame without reloading it
(no `moveBefore`), it opens on the page you last had open. **Open in a browser tab** (in the status bar, or under **More** in the
compact layout) opens the current page in a tab of its own.

The top bar button itself opens the overlay. Choose what it does under
**Settings > MooBox > MooBox LM > The MooBox LM button opens**: **Overlay**, **Sidebar** or **New tab** (a browser tab, as before). The
arrow next to the button always offers all three and marks the one the button uses. Links to MooBox LM on nodes (a model's details,
a LoRA's **Manager** and **Full details**, a stack's **Edit**) open the same way, on their page; a middle or Ctrl/Cmd click still gives a
browser tab. The commands **Toggle MooBox LM overlay** and
**Open MooBox LM in a new browser tab** can be given a key in ComfyUI's keybinding settings.

If the panel stays empty behind a reverse proxy, the proxy forbids pages in a frame (`X-Frame-Options: DENY` or a
`frame-ancestors 'none'` policy). Allow the same origin there, or use the **New tab** setting.

## The nodes

You find all nodes under **MooBox** when you add a node in ComfyUI. Every node has its own page in the [wiki](https://github.com/fazed/comfyui-moobox/wiki) with its inputs, outputs and settings.

MooBox also adds eight schedulers to the scheduler list of ComfyUI's samplers (when they are not there yet): `bong_tangent`, `beta57`,
`beta_1_1`, `ays`, `ays+`, `ays_30`, `ays_30+` and `gits`. They show up in every sampler node, MooBox's own included.

The LoRA nodes show for which size of Anima (2B, 2.9B or 3.8B) a LoRA was made and how it fits the connected model. With the advanced
option `auto_remap` (on by default) a LoRA of another size is renumbered for that model while it loads; the file is never changed.
See [Anima sizes](docs/nodes.md#anima-sizes).

<!-- generated:nodes -->
**MooBox/LoRA**

| Node | Node ID | What it does |
| --- | --- | --- |
| [**LoRA Loader (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/LoRA-Loader) | `MooBoxLoraLoader` | Loads any number of LoRAs and passes on their trigger words. |
| [**Trigger Words (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Trigger-Words) | `MooBoxTriggerWords` | Click trigger words on or off and give them a weight. |
| [**LoRA Loader + Triggers (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/LoRA-Loader-Triggers) | `MooBoxLoraTriggers` | The loader and the trigger words in one node. |
| [**Load LoRA Stack (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Load-LoRA-Stack) | `MooBoxLoraStackLoader` | Loads a Preset Stack from MooBox LM. The node keeps its own copy in the workflow, so it also runs without the manager. |
| [**Image Compare (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Image-Compare) | `MooBoxImageCompare` | Compares two pictures side by side, with a slider, blended, as a difference or blinking. |

**MooBox/Prompt**

| Node | Node ID | What it does |
| --- | --- | --- |
| [**Tag Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Tag-Prompt) | `MooBoxTagPrompt` | Tags with suggestions; the output is tidy and has no duplicates. |
| [**Tag + Text Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Tag-Text-Prompt) | `MooBoxTagTextPrompt` | Tags plus a normal sentence, in the order you choose. |
| [**Illustrious Tags (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Illustrious-Tags) | `MooBoxIllustriousTags` | Puts tags in the order Illustrious models expect. |
| [**Anima Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Anima-Prompt) | `MooBoxAnimaPrompt` | A prompt for Anima: tags in the order it expects, artists as `@name`, then your sentences. |
| **Anima to Illustrious Tags (MooBox)** | `MooBoxAnimaToIllustrious` | Rewrites Anima tags for Illustrious: artists without the `@`, no score tags, and the order Illustrious models expect. |
| [**Prompt Encode (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Prompt-Encode) | `MooBoxPromptEncode` | Turns prompt and trigger words into positive and negative conditioning. |
| [**Wildcards (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Wildcards-Node) | `MooBoxWildcards` | Fills in `__name__` from your wildcard lists and picks from `{this\|that}`. |

**MooBox/Utility**

| Node | Node ID | What it does |
| --- | --- | --- |
| [**Seeds (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Seeds) | `MooBoxSeeds` | Up to 16 seeds: fixed, counting up, counting down or random. |
| [**Groups Toggle (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Groups-Toggle) | `MooBoxGroupsToggle` | One switch per group to bypass or mute all its nodes. |
| [**Image Switch (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Image-Switch) | `MooBoxImageSwitch` | Passes on one of two pictures; only the chosen side runs. |
| [**Img2Img Pass (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Img2Img-Pass) | `MooBoxImg2ImgPass` | VAE Encode, KSampler and VAE Decode in one node. |
| [**Union ControlNet Stack (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Union-ControlNet-Stack) | `MooBoxUnionControlNetStack` | Uses one union ControlNet up to four times. |
| [**Upscale Refine (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Upscale-Refine) | `MooBoxUpscaleRefine` | Upscales with a model and can add detail with a sampler. |
| [**Krea 2 Model Sampling (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Krea-2-Model-Sampling) | `MooBoxKrea2ModelSampling` | Sets the sampling shift of a Krea 2 model. |
| [**Two-Stage Sampler (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Two-Stage-Sampler) | `MooBoxTwoStageSampler` | Starts a picture with one model and finishes it with another. |
| [**Preview Images (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Preview-Images) | `MooBoxPreviewImages` | Shows the pictures of several inputs in one node. |
| [**Preview Image (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Preview-Image) | `MooBoxPreviewImage` | Shows a picture or a batch with its resolution. |
| [**Illustrious Resolution (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Illustrious-Resolution) | `MooBoxIllustriousResolution` | Seven picture sizes that suit Illustrious models. |
| [**Save Image Advanced (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Save-Image-Advanced) | `MooBoxSaveImage` | Saves PNG, JPEG or WebP with prompt, LoRAs, settings and workflow inside. |
| [**Save Image (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Save-Image) | `MooBoxSaveImageSimple` | The simple save: metadata, but no workflow. |

**MooBox/Loaders**

| Node | Node ID | What it does |
| --- | --- | --- |
| [**Load Checkpoint (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Load-Checkpoint) | `MooBoxCheckpointLoader` | Load Checkpoint with a searchable preview list. |
| [**Load Diffusion Model (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Load-Diffusion-Model) | `MooBoxDiffusionModelLoader` | Load Diffusion Model with a searchable preview list. |
| [**Load Combined (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Load-Combined) | `MooBoxCombinedLoader` | Diffusion model, text encoder and VAE in one node. For an Anima 3.8B model with a Qwen3.5 connector you can also choose its Qwen3.5 encoder. |
<!-- /generated:nodes -->

## For advanced users

### Environment variables

You set these before you start ComfyUI.

<!-- generated:environment -->
| Variable | What it does | Read in |
| --- | --- | --- |
| `MOOBOX_ALLOWED_HOSTS` | Extra web address names MooBox LM accepts, separated by commas. Needed when you open ComfyUI through a name instead of `localhost` or an IP address. Same as `allowed_hosts` in the settings file. | `manager/http/hostcheck.py` |
| `MOOBOX_MANAGER` | Set to `0` to switch MooBox LM off. The nodes keep working; the buttons and links that need MooBox LM are hidden, and the Wildcards node passes its text through unchanged. | `manager/__init__.py` |
<!-- /generated:environment -->

More for advanced users is in the wiki: [Settings and environment variables](https://github.com/fazed/comfyui-moobox/wiki/Settings-and-Environment),
[Download faster with aria2c](https://github.com/fazed/comfyui-moobox/wiki/Download-with-aria2c), [Keep model information in one folder](https://github.com/fazed/comfyui-moobox/wiki/Metadata-Storage),
[The LoRA loader in API prompts](https://github.com/fazed/comfyui-moobox/wiki/LoRA-Loader-in-API-Prompts), [Convert old workflows](https://github.com/fazed/comfyui-moobox/wiki/Convert-Old-Workflows) and
[Technical notes](https://github.com/fazed/comfyui-moobox/wiki/Technical-Notes).

### Development and tests

The web app is served from the committed `ui/dist`; if it is missing, MooBox LM shows how to build it (see [ui/README.md](ui/README.md)).

```bash
python -m unittest discover -s tests -p "test_*.py"
node --experimental-vm-modules --test tests/*.test.mjs
```

For a quick run, `python tests/run_parallel.py` starts one process per test module, several at a
time (`-j N`, optional module names; default half the CPUs, up to 8 when `CI` is set), each with its own temporary folder; the modules whose names
end in `_load` time themselves against a limit, run alone at the end and get one second try.

- `--smoke` runs a short set of fast modules (nodes and logic, HTTP guards, route wiring, settings,
  library listing, metadata sync, the README check, the repository text check) in well under a minute.
- `--changed [BASE]` (default `master`) runs only what covers the files changed since BASE, plus
  uncommitted and untracked files: the matching Python modules, `bun test ./tests/` for `web/`, and
  for `ui/` changes `vitest related`, the type check and the `ui/dist` source-hash check. A shared
  file (database, settings, guards, `nodes.py`, fixtures, lock files, the runner itself) or a file
  it cannot place runs everything. The repository text check runs for every change. It prints the reason
  for each group of files.
- `--dry-run` prints the plan without running it.

The tests that load the real ComfyUI API look for ComfyUI above the pack, also from a git worktree;
set `COMFYUI_ROOT` to point elsewhere.

Without Node.js, `bun test ./tests/` runs the same JavaScript tests. The Python tests need an
interpreter with `aiohttp`, such as ComfyUI's own (for example `.venv\Scripts\python.exe`).

The tables of pages, nodes and environment variables in this README come from the code. After adding, removing or renaming a
node, page or environment variable, run `python scripts/update_readme.py` and write the description cell of a new row by hand, in
plain words. `--check` fails when the README is out of date, and `tests/test_readme_sync.py` runs that check.

Without ComfyUI, `python -m manager.devserver --port 8189 --user-dir <scratch folder> --models-dir <models folder>` serves the same
routes and web app; add `--fake-source <file.json>` to answer model-source requests from a recorded file.

## More documentation

- [Wiki](https://github.com/fazed/comfyui-moobox/wiki): getting started, every node, example workflows, the MooBox LM web UI, troubleshooting.
- [docs/nodes.md](docs/nodes.md): every node in detail, the Jobs panel, the tag list and how the LoRA loader works with MooBox LM.
- [docs/verify-in-comfyui.md](docs/verify-in-comfyui.md): a checklist to try everything in ComfyUI.
- [ui/README.md](ui/README.md): the code of the MooBox LM pages.
- [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md): how MooBox is organised, how to add a node and how to run the tests.

## Credits and licence

MooBox is free to use under the MIT licence ([LICENSE](LICENSE)). [THIRD_PARTY.md](THIRD_PARTY.md) lists the parts by others that
come with MooBox, such as the fonts and icons, and their licences.

MooBox LM was inspired by ComfyUI-Lora-Manager by willmiao.

The Two-Stage Sampler is based on Auryg's Krea 2 Two-Stage Sampler.

The Qwen3.5 connector for Anima 3.8B is based on GumGum10's comfyui-anima-3-8B.
