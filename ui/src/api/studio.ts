/**
 * Typed client for the Studio (`/api/lm/studio...`, manager/http/studio_routes.py): the designs with their pictures, the
 * styles, and the built-in workflows filled in. The manager keeps the files; what a design means is in its `state`,
 * which this app owns (utils/studio.ts). A change of name, picked picture or state sends the design's `revision`;
 * adding and removing pictures keeps it.
 */

import { apiUrl, request } from './http'
import type { CharacterBase, CharacterProportions } from './characters'

export const STUDIO_PICTURE_KINDS = ['source', 'draft', 'view', 'sheet', 'try', 'other'] as const
export type StudioPictureKind = (typeof STUDIO_PICTURE_KINDS)[number]

export interface StudioPicture {
  /** SHA256 of the file. */
  id: string
  kind: StudioPictureKind
  width: number
  height: number
  size: number
  created: number
  /** What the page wrote down when it added the picture: the text and the seed it was drawn with. */
  note: Record<string, unknown>
}

export interface StudioDesign<State = Record<string, unknown>> {
  id: string
  name: string
  revision: number
  created: number
  modified: number
  /** The character it was made from or saved as, '' for none. */
  character: string
  /** The picture the sheet is made from, '' for none. */
  picked: string
  state: State
  pictures: StudioPicture[]
  /** Bytes of all pictures. */
  size: number
}

export interface StudioSummary {
  id: string
  name: string
  revision: number
  created: number
  modified: number
  character: string
  picked: string
  pictures: number
  size: number
  /** Bytes of the drafts that were not picked. */
  unused: number
  /** The picture to show for it, '' for none. */
  cover: string
}

export type StudioTask = 'draft' | 'edit'

/** One built-in workflow: what it does, the folder of each model file it loads, and its numbers and words. */
export interface StudioFamily {
  id: string
  label: string
  task: StudioTask
  models: Record<string, string>
  settings: Record<string, number | string>
  positive: string
  negative: string
  /** What to know about its numbers, as for a model that comes in two kinds. */
  note?: string
  /** Where the model files it was tested with come from, per part: the file name and the page to download it from. */
  downloads?: Record<string, { file: string; url: string }>
}

export interface StudioEngines {
  families: StudioFamily[]
  views: { id: string; label: string; size: string }[]
  sizes: Record<string, [number, number]>
  limits: { loras: number; references: number }
  /** What the sampler of the ComfyUI the manager runs in takes, with the schedulers other packs added. */
  samplers: string[]
  schedulers: string[]
}

/** The settings pictures are drawn with; the numbers a family does not know are absent. */
export interface StyleFields {
  name: string
  family: string
  models: Record<string, string>
  loras: { name: string; strength: number }[]
  positive: string
  negative: string
  steps: number
  cfg: number
  shift?: number
  sampler: string
  scheduler: string
  width: number
  height: number
}

export interface StudioStyle extends StyleFields {
  id: string
  created: number
  modified: number
}

/** The character as a picture shows it; `outfit` null = without an outfit, in its base. */
export interface StudioLookText {
  name: string
  face: string
  body: string
  description: string
  negative: string
  figure_words: string
  proportions: CharacterProportions
  base: CharacterBase
  outfit: { tags: string; description: string } | null
}

export type StudioTaskBody =
  /** `sheet`: the whole sheet in one picture, for a system without an edit model. */
  | { kind: 'draft'; sheet?: boolean }
  | { kind: 'view'; view: string; dressed?: boolean; fix?: string }
  | { kind: 'base'; fix?: string }
  | { kind: 'dress'; wear: string; fix?: string }
  | { kind: 'recolour'; part: string; colour: string; size?: string; dressed?: boolean }
  | { kind: 'change'; sentence: string; size?: string; dressed?: boolean }
  | { kind: 'try'; scene: string; dressed?: boolean }

export interface StudioPromptBody {
  style: Omit<StyleFields, 'name'>
  look: StudioLookText
  task: StudioTaskBody
  seed: number
  batch?: number
  references?: { design: string; picture: string }[]
}

/** A workflow in ComfyUI's API format with the text it was filled with. */
export interface StudioPrompt {
  prompt: Record<string, { class_type: string; inputs: Record<string, unknown> }>
  text: string
  negative: string
  width: number
  height: number
}

const design = (id: string, action = '') => `studio/designs/${encodeURIComponent(id)}${action ? `/${action}` : ''}`
const style = (id: string, action: string) => `studio/styles/${encodeURIComponent(id)}/${action}`

export const studioApi = {
  engines: () => request<StudioEngines>('studio/engines'),
  prompt: (body: StudioPromptBody) => request<StudioPrompt>('studio/prompt', { method: 'POST', body }),
  /** Open the filled-in workflow of a picture as a new workflow in the ComfyUI tab, to look at it or change it there. */
  openWorkflow: (body: StudioPromptBody & { name: string }) => request<{ sent: boolean }>('studio/open', { method: 'POST', body }),
  list: () => request<{ designs?: StudioSummary[]; unreadable?: string[] }>('studio/designs').then((r) => ({ designs: r.designs ?? [], unreadable: r.unreadable ?? [] })),
  get: <State>(id: string) => request<{ design: StudioDesign<State> }>(design(id)).then((r) => r.design),
  /** With `image` of `character` the design starts with a copy of that picture as the picked one. */
  create: <State>(body: { name: string; state: State; character?: string; image?: string }) => request<{ design: StudioDesign<State> }>('studio/designs', { method: 'POST', body }).then((r) => r.design),
  update: <State>(id: string, body: { revision: number; name?: string; character?: string; picked?: string; state?: State }) =>
    request<{ design: StudioDesign<State> }>(design(id, 'update'), { method: 'POST', body }).then((r) => r.design),
  /** Removes the design with its pictures for good. */
  remove: (id: string) => request<{ deleted: string }>(design(id, 'delete'), { method: 'POST' }),
  addPicture: <State>(id: string, file: Blob, kind: StudioPictureKind, note: Record<string, unknown>) => {
    const form = new FormData()
    form.append('kind', kind)
    form.append('note', JSON.stringify(note))
    form.append('files', file, 'picture')
    return request<{ design: StudioDesign<State>; picture: string }>(design(id, 'pictures'), { method: 'POST', body: form })
  },
  /** Removes pictures for good: the ones named, or every draft that was not picked. */
  removePictures: <State>(id: string, body: { ids: string[] } | { unused: true }) =>
    request<{ design: StudioDesign<State>; removed?: string[] }>(design(id, 'pictures/delete'), { method: 'POST', body }).then((r) => ({ design: r.design, removed: r.removed ?? [] })),
  styles: () => request<{ styles?: StudioStyle[] }>('studio/styles').then((r) => r.styles ?? []),
  saveStyle: (fields: StyleFields, id?: string) => request<{ style: StudioStyle }>(id ? style(id, 'update') : 'studio/styles', { method: 'POST', body: fields }).then((r) => r.style),
  removeStyle: (id: string) => request<{ deleted: string }>(style(id, 'delete'), { method: 'POST' }),
}

/** Address of a picture of a design; `thumb` = a small WebP. */
export function studioPictureUrl(id: string, picture: string, thumb = false): string {
  return apiUrl(design(id, `pictures/${encodeURIComponent(picture)}`), thumb ? { thumb: 1 } : undefined)
}
