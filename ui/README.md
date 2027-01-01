# MooBox LM web app (`ui/`)

The single-page app of MooBox LM: Vue 3, Vite, TypeScript and Tailwind CSS v4. The manager serves the committed `ui/dist` at
`/lm-ui/` (`manager/http/routes.py`); the build uses a relative base and the manager injects a relative `<base href>`, so the same files
work behind a reverse-proxy prefix and when the pack folder has another name. The app only talks to the manager's `/api/lm/...` routes; the one exception is the Studio page, which draws through a few public routes of ComfyUI itself (`src/api/comfy.ts`, and the rule in the pack's `AGENTS.md`).

Open it at `http://<comfyui-host>:<port>/lm-ui/`, from the MooBox LM button in the ComfyUI top bar, or from the node links.
The button and the MooBox LM sidebar tab show the app inside ComfyUI, in a frame (see "Embed mode" below).
An unbuilt `ui/dist` answers with a page that says how to build it.

## Layout

| Folder | Contents |
| --- | --- |
| `src/api/` | Request functions per area (`endpoints.ts`, `recipes.ts`, `directories.ts`, `maintenance.ts`) and the shared types and HTTP error handling. |
| `src/pages/`, `src/router.ts` | The pages (libraries, recipes, preset stacks, characters, downloads, updates, statistics, assistant, diagnostics, settings, search) and their routes. |
| `src/components/` | Cards, rows, the model drawer, dialogs, menus and settings panels. |
| `src/composables/`, `src/utils/` | State and pure helpers (filters, selection, sends, downloads, settings form, paths). |
| `src/config/` | Library configuration (what each library offers), navigation, settings schema and tabs, credits. |
| `src/i18n/` | The texts. |
| `src/themes/`, `src/styles/`, `src/assets/fonts/` | Design tokens, themes and the bundled Geist fonts (SIL OFL, see `../THIRD_PARTY.md`). |
| `tests/` | Vitest tests (jsdom). |
| `scripts/` | `vue-tsc.cjs` (type check) and `source-hash.cjs` (fingerprint of the sources, kept in `dist/source-hash.txt`). |

## Embed mode

`web/embedpanel.js` loads the app as `lm-ui/?embed=1` in an iframe: the sidebar panel (narrow, so the phone layout) and the overlay.
`src/utils/embed.ts` switches embed mode on when that flag is set and the page really sits in a frame. Then:

- the router keeps its history in memory (`src/router.ts`). A frame that navigates would add its pages to the history of the ComfyUI
  tab, and the Back button there would walk through the manager;
- the frame's own address never changes, so the last route is kept in sessionStorage (`lm-ui.embed.route`, one per browser tab) and
  opened again when a new frame is loaded at the app root, unless its address has `fresh=1` (the ComfyUI setting "Start on the home
  page");
- ComfyUI keeps the frame of a closed panel parked off screen by default, so the app goes on as it was left. `watchEmbedOnScreen`
  (started in `src/main.ts`) follows with an `IntersectionObserver` whether the frame is on screen, and `usePolling` pauses while it
  is not, as it does while the browser tab is hidden. Refreshing that does not go through `usePolling` has to check `embedOnScreen`
  itself;
- the status bar, and the More sheet of the phone layout, end with **Open in a browser tab**: the current page without the flag.

The app exchanges nothing with the page around it. Links made by the router keep the real address, so opening one in a new tab gives
the normal app.

## Commands

```bash
bun install
bun run dev        # Vite on :5174; proxies /api to LM_BACKEND (default http://127.0.0.1:8188)
bun run typecheck
bun run test
bun run build      # type check, build, write dist/source-hash.txt
bun scripts/source-hash.cjs check   # fails when the sources changed since the committed dist was built
```

Commit the rebuilt `ui/dist` with every change in `src/`. When several branches change `src/` at the same time, leave `ui/dist` out of them and rebuild it once after merging. Without a ComfyUI, start the manager alone:
`python -m manager.devserver --port 8189 --user-dir <scratch folder> --models-dir <models folder>` from the pack folder, and point
`LM_BACKEND` at it.

## Rules

- The app offers only what the manager serves.
- Library behaviour lives in `src/config/libraries.ts`; the generic library page reads it.
- AI: "Enrich metadata (AI)" (card, drawer and selection menus, `AgentDialog.vue`, `composables/useAgent.ts`) starts
  `POST agent/execute/enrich_hf_metadata` and polls `GET agent/status` every 1.5 s into an activity job whose Cancel posts
  `agent/cancel`. The Assistant page (`pages/AssistantPage.vue`, `composables/useAssistant.ts`) reads the event stream of
  `POST agent/chat` and `agent/chat/confirm` with `fetch` (`utils/sse.ts`); a change the assistant proposes runs only after
  Approve on its confirm card, which shows the server's text only. Model text is always rendered as plain text.
- Messages: `useToasts()` (`composables/useFeedback.ts`) has three levels and a caller passes no duration: `brief()` for a
  confirmation such as Copied (short, not listed in Activity), `push`/`success` for a result, with an `action` where there is
  one, and `warning`/`error` for a problem, which stays until it is closed. Long work goes through `startActivity`
  (`composables/useActivity.ts`), which owns the progress toast and turns the summary of `finish` into the result toast: send
  no "running" or result toast next to it. Give an error the action that failed ("Could not save: ..."), not only the server text.
- Every request goes through `src/api/http.ts`, which sends the `X-LM-Client` header the manager's cross-site check expects.
