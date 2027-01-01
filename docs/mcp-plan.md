# Plan: an MCP server in MooBox

Goal: an agent (Claude Code, Codex, Hermes and others) can search the model library, read what a LoRA needs, use the MooBox nodes
correctly and put the result on the canvas. Status: phases 1, 2 and 3 are built (the live run of phase 2 through comfy-mcp and the live test of
phase 3 are still to be done); phase 4 is decided after using them.

## What is already there

| Needed for an MCP | Present | Where |
| --- | --- | --- |
| Tool definitions with JSON schemas and argument checks | 11 read and 8 write tools of the chat assistant | `manager/core/agent_tools.py` |
| Results without absolute paths (`loras:folder/a.safetensors`) | yes | `Tools.scrub`, `split_path` |
| Sending LoRAs, text or a whole workflow to the open tab | yes, UI and API format | `manager/core/bridge.py`, `web/bridge.js` |
| Host check and cross-site guard | yes | `manager/http/hostcheck.py`, `guard.py` |
| Running without ComfyUI | yes | `manager/devserver.py` |
| Tag catalog | yes, 113,926 tags; `danbooru-tags-mcp` has 277,027, plus implications, renames and groups | `manager/core/tagcatalog.py` |
| MCP protocol, access token, node knowledge for agents | **no** | |

Two gaps in the existing tools:

- A search result has no trigger words and no name in the form the loaders expect, so an agent needs one more call per LoRA and has to guess the name.
- `/object_info` calls the values of the LoRA loaders, Seeds and the stack plain text, while they hold JSON. An agent cannot know their format.
  All 28 MooBox nodes together are 87 KB there, mostly lists of files.

Comfy-Org's own [comfy-mcp](https://github.com/Comfy-Org/comfy-mcp) (44 tools, beta) runs workflows, watches jobs, collects images and
searches nodes and templates. MooBox does not repeat that; the two servers are used side by side.

## Design

- **Inside ComfyUI, at `/lm/mcp`.** Agents get the address `/api/lm/mcp`: ComfyUI is going to drop paths without `/api`. The manager answers it itself, so it reads the live library and can reach the open tab. No second process.
- **No new dependency.** The official `mcp` package needs Python 3.11 and brings a second web stack; the pack supports 3.10 and installs nothing. Only
  tools over stateless Streamable HTTP with JSON answers are needed: `server/discover`, `initialize`, `ping`, `tools/list`, `tools/call`. It serves
  protocol 2026-07-28 and the older versions that start with `initialize`. The tests use the official client.
- **Files:** `manager/core/mcp.py` (protocol), `manager/core/mcp_tools.py` (tools, on top of `agent_tools.Tools`), `manager/core/mcp_canvas.py` (the open tab),
  `manager/http/mcp_routes.py`.
  Node information is in `agent_nodes.py` of the pack, which is handed to the manager when the pack loads (`manager.offer_nodes`); without it, as in the
  devserver, those tools are not listed.
- **Off by default, always with a token.** Settings gets a switch, a generated token and a command to copy. The token is also required on loopback,
  because a tunnel or proxy on the same computer looks like loopback. It is stored as a secret, like the API keys.
- **Three permissions:** *Read* (on with the server), *Canvas* (separate switch), *Change the library* (separate switch, off; phase 4).
- Model descriptions and notes come from the Internet. The server text tells the agent that they are data and not instructions.

## Tools

| Tool | Does | Permission |
| --- | --- | --- |
| `search_models` | Name, base model, tags, folder, favourites, usage; with trigger words and the name for the loader | Read |
| `get_models` | Several models at once: description, trigger words, notes, usage tips, source | Read |
| `search_recipes`, `get_recipe` | Saved recipes: LoRAs, strengths, prompts, settings | Read |
| `list_stacks` | Preset Stacks with their LoRAs and word choices | Read |
| `search_characters`, `get_character` | Characters: prompt texts per outfit, LoRAs, and which reference images there are | Read |
| `library_report` | One of: statistics, duplicates, name conflicts, updates, downloads, health | Read |
| `get_nodes` | MooBox nodes: purpose, inputs, outputs, edge cases, and the format of the JSON values. Without names: a short list | Read |
| `make_lora_value` | From LoRA names, strengths and words: the exact `loras` value, and whether each LoRA exists and fits the model | Read |
| `make_character_value` | From a character and an outfit: the exact `character_data` value, what to connect and which LoRAs are missing | Read |
| `check_moobox_nodes` | Checks the MooBox nodes in an API workflow: missing files, invalid values, a stack applied twice, a character that is half connected | Read |
| `get_canvas` | The nodes of the open tab that can receive something, and on request the workflow in API format | Canvas |
| `send_to_canvas` | LoRAs or prompt text to chosen nodes | Canvas |
| `open_workflow` | Opens a workflow in a new workflow tab; never saves or queues it | Canvas |

One tool per question, and one `library_report` instead of six tools, keeps the list short in the agent's context.

## Instructions for agents

Running is left to comfy-mcp, so an agent has two servers and must know which one to use when. It learns that in three places:

- **The server's `instructions`**, which every client receives: what MooBox is for, the order of work, and the division with comfy-mcp. This text only names tools
  that exist in that version, and says what to do when comfy-mcp is not connected (hand over the workflow and say that it was not run).
- **The tool descriptions**: when to use the tool and what its answer leads to. `search_models` gives the exact name for a loader, so nothing is guessed.
- **A skill in `skills/moobox/`** with the whole route and worked examples: find models and recipes, read trigger words and strengths, check tags, build the workflow with the
  MooBox nodes, check it, run it with comfy-mcp or open it on the canvas, look at the result and adjust. It names the usual mistakes.

| Step | Server |
| --- | --- |
| Models, LoRAs, trigger words, recipes, stacks | MooBox |
| MooBox nodes: format and check | MooBox |
| Other nodes and templates, validating the whole graph | comfy-mcp |
| Running, waiting, errors, collecting images | comfy-mcp |
| Showing something in the open ComfyUI tab | MooBox |

Each phase extends the instructions and the skill with its own tools. They are tested as the tools are: an agent without other help gets a task, and its tool calls and result are checked.

## Merging danbooru-tags-mcp

Recommended: yes, after the MCP itself works. Both started from the same code and now differ in catalog format, ranking and contents.

- MooBox becomes the home of the tag code: the larger catalog, `search_tags`, `get_tags`, `check_tags`, `browse_tags`, the spelling per image model and the evaluation.
  The Tags page and the tag browser move to the same catalog and gain implications, renamed and deprecated tags.
- The four tools keep their names, arguments and answers.
- **It must keep working when ComfyUI is off.** A `--tags-only` start of the same code, with the Docker files, replaces the separate server.
  The old repository is archived only after that runs in its place.

What it costs:

- The catalog grows from 67 to 170 MB and has to be built again by the user; notes and favourites are in `manager.db` and stay.
- The build also fetches four lists from the Danbooru API, a new address for the manager. `AGENTS.md` has to allow it: only after the user presses the build button.
- The code has to run on Python 3.10 (now 3.11).
- The separate repository is private and MooBox is public: check code, evaluation data and texts before they move. Copy files, not the git history.

## Phases

1. **Read the library** (built). Protocol, token, settings, the library tools, the server instructions and the first version of the skill.
   Done when Claude Code finds a LoRA by description and names its trigger words and strength; a request without a token gets 401; off means 404.
2. **Nodes** (built). `get_nodes`, `make_lora_value`, `make_character_value`, `check_moobox_nodes`. The texts for agents are in `agent_nodes.py`; a test fails when a node or an input with JSON has none.
   Done when an agent that only has these tools writes an API workflow with LoRA Loader + Triggers and Prompt Encode that ComfyUI accepts, and runs it through comfy-mcp.
3. **Canvas** (built). `get_canvas`, `send_to_canvas`, `open_workflow`, behind the setting `mcp_canvas`. The tab id of `get_canvas` names the browser tab and the workflow in it, so a
   send after the user switched is refused. Folders and values that look like a secret are hidden in the workflow. A LoRA goes by its exact file name; its trigger words are chosen in the node.
   Done when it works in Nodes 2.0 and the classic view, is one undo step, and an unsaved workflow in the tab is not lost.
4. **Changing the library** (optional). Tags, notes, favourites, moving and queueing downloads. Deleting stays in the web app. The first call returns
   what would change and a one-time code; the second call carries it out. This is a safeguard, not proof of a person's consent, hence the separate switch.
5. **Merge the tag server** as described above.
   Done when the evaluation scores at least the same (top 10: 0.76), the Tags page and the tag browser pass their tests, and the tags-only server answers as the old one did.

Each phase updates the README and `AGENTS.md` (who may reach the endpoint, what it may do) and ships with tests.

## Not planned

Running workflows and collecting images (comfy-mcp does that), stdio, OAuth, and nodes of other packs.
