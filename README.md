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
`http://127.0.0.1:8188/lm-ui/`. The [wiki](https://github.com/fazed/comfyui-moobox/wiki/MooBox-LM-Web-UI) lists every page and its address,
and explains the [**Tags** page](https://github.com/fazed/comfyui-moobox/wiki/MooBox-LM-Web-UI#tags), which finds a Danbooru tag from a description of what it looks like.

The **Characters** page keeps the characters you use again and again: the tags for face, body and outfits, a description, the LoRAs with
their strengths, and pictures such as a character sheet. With the tag catalog of the **Tags** page, the tag fields suggest tags while you
type and **Browse tags** lets you pick them. Start empty, paste a prompt, or start from a picture, a recipe or a LoRA, and send
the tags and LoRAs to your workflow with one click. In ComfyUI, right-click a node with pictures and choose **Add to character…** to keep one
with a character. **Export** makes a file of one character to share; the prompt and workflow inside its pictures are left out unless you keep them.
A character can also hold its **proportions** (a neutral figure with a slider per measure), its **colours** and a **base**: what it wears without an
outfit, nude or a plain grey layer. Their words go into the prompt with the tags.

**Design a character** on that page opens the **Studio**. It has three steps. **Look**: describe the character with tags, proportions and colours, or
start from a character, a prompt, a picture or a recipe. The tag fields of the Studio suggest and browse tags as those of a character do. Click a tag to give it a weight, put accessories and trigger words in **Other tags**, and add
the LoRAs of the character itself: they load on top of those of the style. The name at the top is the name of the design and of the character it becomes. **Drafts**: ComfyUI draws four at a time in the style you chose; pick the one you like.
A style names the model, LoRAs, sampler and scheduler; type in those fields to search your files and the samplers of your ComfyUI. A chosen file shows its preview, with a link that opens it in the library in a new tab.
**Sheet**: an edit model draws the picked character from the front, the side and the back and with a few expressions, and the Studio puts the
views together as a character sheet. Draw a view again and say what is wrong, change a colour, dress the base in another outfit, and try the sheet
in a scene. **Save character** keeps the sheet with the character, where the Character Image node gives it to any workflow; **Draw a sheet** on a
character makes one for a character you already have. The Studio needs ComfyUI to be running, a model for the drafts (an Illustrious or other SDXL checkpoint, Anima or Krea 2) and an edit model for
the views (Qwen Image Edit 2511 is the one it was built with); without an edit model, **Quick sheet** draws a simpler sheet in one picture.
A design is kept with all its pictures, so you can go on later.

**Settings > Backups & maintenance** makes a backup of your settings, notes, recipes, characters and the designs of the Studio, pictures included (drafts you did not pick are left out). Your model files are
not in it. Keep a backup to yourself: it also holds your API keys.

You do not need a second browser tab: MooBox LM shows inside ComfyUI as an **overlay** on top of the canvas or as a **sidebar panel**
next to it, and is there as you left it when you open it again. The arrow next to the top bar button picks the overlay, the sidebar
panel or a browser tab each time; **Settings > MooBox > MooBox LM > The MooBox LM button opens** sets what the button itself does, and
links to MooBox LM on nodes follow that setting. [Open it](https://github.com/fazed/comfyui-moobox/wiki/MooBox-LM-Web-UI#open-it) in the wiki has the details, and
[Troubleshooting](https://github.com/fazed/comfyui-moobox/wiki/Troubleshooting) helps when the panel stays empty behind a reverse proxy.

### Let an agent use your library

Agents such as Claude Code and Codex can look up your models, trigger words, notes, recipes, Preset Stacks and characters through an MCP
server in MooBox LM. It also explains the MooBox nodes to the agent, writes the value of the LoRA loaders and the Character node, and
checks the MooBox nodes in a workflow. An agent cannot change, download or delete anything in your library with it. It is off until you switch it on.

1. Open **Settings > Integrations > MCP server** in MooBox LM, switch it on and save.
2. Press **Create token** and copy the command that appears. For Claude Code it looks like this:

   ```bash
   claude mcp add --transport http moobox http://127.0.0.1:8188/api/lm/mcp --header "Authorization: Bearer <token>"
   ```

3. To let the agent work in the ComfyUI tab you have open, also switch on **Let agents use the open ComfyUI tab**. It can then read
   that workflow, send LoRAs and prompt text to its nodes (one Ctrl+Z takes that back) and open a workflow in a new tab. It never
   saves or runs anything: you do that yourself. Reading the whole workflow uses ComfyUI's own conversion, which for a few of ComfyUI's
   nodes (webcam, audio recording, Load3D, Painter) uploads a temporary file or stops a running recording.
4. To let the agent also run workflows, add Comfy-Org's own `comfy-mcp` next to it.

[skills/moobox/SKILL.md](skills/moobox/SKILL.md) teaches an agent how to use both; for Claude Code, copy the folder `skills/moobox` to
`~/.claude/skills/`. Anyone with the token can read your library, and your open workflow when you allowed that, so treat it like a password: **Replace token** or **Revoke token**
stops the old one right away.

## The nodes

You find all nodes under **MooBox** when you add a node in ComfyUI. Every node has its own page in the [wiki](https://github.com/fazed/comfyui-moobox/wiki) with its inputs, outputs and settings.

MooBox also adds eight schedulers to the scheduler list of ComfyUI's samplers (when they are not there yet): `bong_tangent`, `beta57`,
`beta_1_1`, `ays`, `ays+`, `ays_30`, `ays_30+` and `gits`. They show up in every sampler node, MooBox's own included.

The LoRA nodes show for which size of Anima (2B, 2.9B or 3.8B) a LoRA was made and how it fits the connected model. With the advanced
option `auto_remap` (on by default) a LoRA of another size is renumbered for that model while it loads; the file is never changed.
They also show **No CLIP** on a LoRA without a text encoder part, whose CLIP strength does nothing. A LoRA you add starts with the strengths recommended in MooBox LM.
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
| **Character (MooBox)** | `MooBoxCharacter` | Puts a character from MooBox LM in your prompt, in the outfit you choose, and passes on its LoRAs. The node keeps its own copy in the workflow, so it also runs without the manager. |
| **Character Image (MooBox)** | `MooBoxCharacterImage` | Gives a picture of a character, such as the character sheet or the face, in the outfit chosen in the Character node. Use it with nodes that take a reference image. |
| **Studio Image (MooBox)** | `MooBoxStudioImage` | Loads a picture of a design of the Studio of MooBox LM. The Studio fills it in for the workflows it runs; a workflow opened from the Studio keeps working while the design is there. |
| [**Tag Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Tag-Prompt) | `MooBoxTagPrompt` | Tags with suggestions; the output is tidy and has no duplicates. |
| [**Tag + Text Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Tag-Text-Prompt) | `MooBoxTagTextPrompt` | Tags plus a normal sentence, in the order you choose. |
| [**Illustrious Tags (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Illustrious-Tags) | `MooBoxIllustriousTags` | Puts tags in the order Illustrious models expect. |
| [**Anima Prompt (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Anima-Prompt) | `MooBoxAnimaPrompt` | A prompt for Anima: tags in the order it expects, artists as `@name`, then your sentences. |
| [**Anima to Illustrious Tags (MooBox)**](https://github.com/fazed/comfyui-moobox/wiki/Anima-to-Illustrious-Tags) | `MooBoxAnimaToIllustrious` | Rewrites Anima tags for Illustrious: artists without the `@`, no score tags, and the order Illustrious models expect. |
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
bun test ./tests/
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

The JavaScript tests run with [bun](https://bun.sh). The Python tests need an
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
