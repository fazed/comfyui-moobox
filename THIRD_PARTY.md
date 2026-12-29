# Third-party notices

MooBox itself is MIT licensed ([LICENSE](LICENSE)). This file lists what is bundled into the files that are committed in this pack.
The Python side (`manager/`, the nodes) bundles one adapted file, see [Anima connector](#anima-connector); otherwise it uses packages that ComfyUI installs (aiohttp, PyYAML and others).

MooBox LM was inspired by ComfyUI-Lora-Manager by willmiao.

## `ui/dist` (the built web app)

The runtime packages of `ui/package.json` and their own runtime dependencies, as resolved in `ui/bun.lock`
(versions of the last build; the license field is the one in each package's `package.json`).
The list comes from the dependency tree, not from reading the bundle, so a package that is tree-shaken out may still be listed.
Their license texts and copyright lines, copied from `ui/node_modules/<name>/` after `bun install`, are in
[LICENSES/ui-dist.txt](LICENSES/ui-dist.txt). `@vue/devtools-api` ships no license file; its `package.json` declares MIT.

| Package | Version | License |
| --- | --- | --- |
| vue, @vue/runtime-dom, @vue/runtime-core, @vue/reactivity, @vue/shared | 3.5.26 | MIT |
| vue-router, @vue/devtools-api | 4.5.1, 6.6.4 | MIT |
| @vueuse/core, @vueuse/shared, @vueuse/metadata, @types/web-bluetooth | 13.9.0, 0.0.21 | MIT |
| reka-ui | 2.11.0 | MIT |
| @floating-ui/core, dom, utils, vue | 1.8.0, 1.8.0, 0.2.12, 2.0.1 | MIT |
| @tanstack/vue-virtual, @tanstack/virtual-core | 3.13.54, 3.19.13 | MIT |
| @internationalized/date, @internationalized/number | 3.12.4, 3.6.9 | Apache-2.0 |
| @swc/helpers | 0.5.24 | Apache-2.0 |
| class-variance-authority | 0.7.1 | Apache-2.0 |
| clsx | 2.1.1 | MIT |
| tailwind-merge | 3.7.0 | MIT |
| aria-hidden | 1.2.6 | MIT |
| defu, ohash | 6.1.7, 2.0.12 | MIT |
| tslib | 2.9.1 | 0BSD |

Tailwind CSS 4.3.5 (MIT, text in the same file) generated the style sheet at build time; the build tools (Vite, Vue's compiler, TypeScript, vitest) are not part of the output.

## Fonts

`ui/src/assets/fonts/` and `ui/dist/assets/*.woff2`: Geist and Geist Mono, variable, Latin subset, from `@fontsource-variable/geist` and
`@fontsource-variable/geist-mono` 5.3.0, SIL Open Font License 1.1 (text: [ui/src/assets/fonts/OFL.txt](ui/src/assets/fonts/OFL.txt)).

## Icons, images and other artwork

The MooBox logo (`ui/public/favicon.svg`, `ui/src/components/BrandMark.vue` and the mark in `web/css/launcher.css`) is the project's own
work and falls under [LICENSE](LICENSE).

Some icons (`ui/src/components/icons.ts`, `web/icons.js`) are based on or inspired by icons from these open icon sets; many of them
draw the same shapes as Lucide and Feather icons (search, external link, settings and others), a few the same as Tabler icons.
The license texts with their copyright lines are in [LICENSES/icons.txt](LICENSES/icons.txt).

| Icon set | Project | Copyright | License |
| --- | --- | --- | --- |
| Lucide | https://lucide.dev | Copyright (c) 2026 Lucide Icons and Contributors | ISC; the icons Lucide took from Feather are MIT, Copyright (c) 2013-present Cole Bemis |
| Feather | https://feathericons.com | Copyright (c) 2013-2023 Cole Bemis | MIT |
| Tabler Icons | https://tabler.io/icons | Copyright (c) 2020-2026 Paweł Kuna | MIT |

The images under `tests/manager/fixtures/recipes/images/` are generated test data.

## Anima connector

`anima_connector.py` is adapted from [comfyui-anima-3-8B](https://github.com/GumGum10/comfyui-anima-3-8B) by GumGum10, commit `381c13a`.
Copyright (c) 2026 GumGum10 contributors, MIT (text: [LICENSES/anima-connector.txt](LICENSES/anima-connector.txt)).

## Data downloaded on request (not bundled)

The Tags page of MooBox LM builds its catalog from two datasets that the user downloads from Hugging Face; nothing of them is committed here.

| Dataset | Use | License |
| --- | --- | --- |
| [Danbooru wiki 2026-04-28](https://huggingface.co/datasets/kierarkia/danbooru-wiki-2026) by kierarkia | Tag descriptions, other names, post counts | WTFPL |
| [Danbooru Tag Taxonomy](https://huggingface.co/datasets/Mexes/danbooru-tag-taxonomy) by Mexes | Aliases, slots, post counts | CC BY 4.0 |

Tag names, aliases, wiki texts and post counts originate from [Danbooru](https://danbooru.donmai.us).
