/**
 * What a design of the Studio means: the `state` the manager keeps for this app as it is (api/studio.ts). A design has
 * a look, the drafts made of it, one picked picture and the sheets made from that picture. A sheet is one set of
 * views: the look in its outfit, the base (the body without an outfit), or the base dressed in something else. Pure
 * helpers, no DOM.
 */

import type { Character, CharacterBase, CharacterFields, CharacterImageRole, CharacterPalette, CharacterProportions } from '@/api/characters'
import type { StackEntry } from '@/api/stacks'
import type { StudioLookText, StudioPicture, StudioPictureKind, StudioTaskBody } from '@/api/studio'
import { LAYOUTS, type SheetLayout } from './sheet'

export const STUDIO_STEPS = ['look', 'drafts', 'sheet'] as const
export type StudioStep = (typeof STUDIO_STEPS)[number]
export const STUDIO_STATE_VERSION = 1
/** The place of a sheet for the picture its views are made from. */
export const SOURCE = '@source'
/** The place of a sheet for a quick sheet: the whole sheet in one picture, drawn without an edit model. */
export const QUICK = '@quick'
/** Limit for what a dress sheet wears. */
export const MAX_WEAR = 2000
export const STUDIO_LAST_STYLE_KEY = 'lm-ui.studio.style'
export const STUDIO_LAST_ENGINE_KEY = 'lm-ui.studio.engine'
export const STUDIO_CLIENT_KEY = 'lm-ui.studio.client'
export const BASE_LAYERS: Exclude<CharacterBase, '' | 'nude'>[] = ['tshirt_leggings', 'tshirt_shorts', 'bodysuit']

export interface StudioOutfit {
  name: string
  tags: string
  description: string
  palette: CharacterPalette
}

/** A LoRA with its strength, as a style names them: `name` as a loader node takes it, '' while none is chosen. */
export interface StudioLora {
  name: string
  strength: number
}

/** The look of the character. Its name is the name of the design. */
export interface StudioLook {
  face: string
  body: string
  /** Tags that are neither face, hair nor body: accessories, trigger words. */
  extra: string
  /** The LoRAs of this character, used for the drafts on top of those of the style. */
  loras: StudioLora[]
  description: string
  negative: string
  /** The words that name the figure in a prompt; '' takes the words of the figure. */
  figure_words: string
  proportions: CharacterProportions
  palette: CharacterPalette
  base: CharacterBase
  /** null = none, dress later: the character is drawn in its base. */
  outfit: StudioOutfit | null
}

export type SheetKind = 'outfit' | 'base' | 'dress'

export interface StudioView {
  /** Picture id, '' while there is none. */
  picture: string
  /** What is wrong with it, for the next time it is drawn. */
  fix: string
}

export interface StudioSheet {
  id: string
  kind: SheetKind
  /** The name of the outfit of a dress sheet. */
  name: string
  /** What a dress sheet puts on: tags or a sentence. */
  wear: string
  layout: SheetLayout
  /** The id of the outfit of the character this sheet belongs to, '' while it has none. */
  saved: string
  /** Per view id, and under SOURCE the picture the views are made from. */
  views: Record<string, StudioView>
}

export type StudioJobKind = 'draft' | 'view' | 'source' | 'try'

/** A job of this design in the queue of ComfyUI. It goes when its picture is in the design. */
export interface StudioJob {
  /** The prompt id of ComfyUI. */
  id: string
  kind: StudioJobKind
  sheet: string
  /** The place the picture goes to: a view id or SOURCE. */
  slot: string
  seed: number
  /** The prompt or instruction, kept with the picture. */
  text: string
  created: number
  /** Why it failed, '' while it waits or runs. */
  failed: string
  /** What the picture shows beyond its text: the scene of a try, the look of a draft. */
  extra: Record<string, unknown>
}

export interface StudioState {
  version: number
  step: StudioStep
  look: StudioLook
  /** The id of the style of the drafts, and of the edit model. */
  style: string
  engine: string
  blocks: { proportions: boolean; colours: boolean }
  sheets: StudioSheet[]
  /** The id of the sheet that is open. */
  open: string
  jobs: StudioJob[]
}

export const blankLook = (): StudioLook => ({ face: '', body: '', extra: '', loras: [], description: '', negative: '', figure_words: '', proportions: { figure: '', measures: {} }, palette: {}, base: 'tshirt_leggings', outfit: { name: '', tags: '', description: '', palette: {} } })

const sheet = (id: string, kind: SheetKind, layout: SheetLayout = 'turnaround', name = '', wear = '', saved = ''): StudioSheet => ({ id, kind, name, wear, layout, saved, views: {} })

/** The sheets a look starts with: its outfit and its base, or the base alone for a look without an outfit. */
export const sheetsFor = (look: StudioLook, outfitId = ''): StudioSheet[] => (look.outfit ? [sheet('outfit', 'outfit', 'turnaround', '', '', outfitId), sheet('base', 'base')] : [sheet('base', 'base')])

/** `outfitId` names the outfit of the character the look was taken from, so a saved sheet goes back to it. */
export function blankState(look: StudioLook = blankLook(), step: StudioStep = 'look', outfitId = ''): StudioState {
  const sheets = sheetsFor(look, outfitId)
  return { version: STUDIO_STATE_VERSION, step, look, style: '', engine: '', blocks: { proportions: true, colours: true }, sheets, open: sheets[0].id, jobs: [] }
}

const record = (value: unknown): Record<string, unknown> => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {})
const text = (value: unknown, fallback = '') => (typeof value === 'string' ? value : fallback)
const lorasOf = (value: unknown): StudioLora[] =>
  (Array.isArray(value) ? value : []).map(record).flatMap(({ name, strength }) => (typeof name === 'string' ? [{ name, strength: typeof strength === 'number' && Number.isFinite(strength) ? strength : 1 }] : []))

/** The state of a stored design. What another version wrote differently counts as not there, so an old design still opens. */
export function studioState(stored: unknown): StudioState {
  const raw = record(stored)
  const blank = blankState()
  // An older design has a name in its look too; the name of the design is the only one that counts.
  const { name: _name, ...rawLook } = record(raw.look)
  const outfit = rawLook.outfit === null ? null : { ...blank.look.outfit!, ...record(rawLook.outfit) }
  const look: StudioLook = { ...blank.look, ...rawLook, extra: text(rawLook.extra), loras: lorasOf(rawLook.loras), figure_words: text(rawLook.figure_words), proportions: { ...blank.look.proportions, ...record(rawLook.proportions) } as CharacterProportions, palette: record(rawLook.palette) as CharacterPalette, outfit: outfit as StudioOutfit | null }
  const sheets = (Array.isArray(raw.sheets) ? raw.sheets : [])
    .map(record)
    .filter((entry) => typeof entry.id === 'string' && ['outfit', 'base', 'dress'].includes(text(entry.kind)))
    .map((entry): StudioSheet => ({ ...sheet(text(entry.id), entry.kind as SheetKind, text(entry.layout) in LAYOUTS ? (entry.layout as SheetLayout) : 'turnaround', text(entry.name), text(entry.wear), text(entry.saved)), views: viewsOf(entry.views) }))
  const known = sheets.length ? sheets : sheetsFor(look)
  return {
    version: STUDIO_STATE_VERSION,
    step: STUDIO_STEPS.includes(raw.step as StudioStep) ? (raw.step as StudioStep) : blank.step,
    look,
    style: text(raw.style),
    engine: text(raw.engine),
    blocks: { ...blank.blocks, ...record(raw.blocks) },
    sheets: known,
    open: known.some((entry) => entry.id === raw.open) ? text(raw.open) : known[0].id,
    jobs: (Array.isArray(raw.jobs) ? raw.jobs : []).map(record).filter((job) => typeof job.id === 'string').map((job) => ({ kind: 'view', sheet: '', slot: '', seed: 0, text: '', created: 0, failed: '', ...job, extra: record(job.extra) }) as StudioJob),
  }
}

function viewsOf(value: unknown): Record<string, StudioView> {
  return Object.fromEntries(Object.entries(record(value)).map(([view, entry]) => [view, { picture: text(record(entry).picture), fix: text(record(entry).fix) }]))
}

// ------------------------------------------------------------------ the look

const slashed = (name: string) => name.replace(/\\/g, '/').toLowerCase()
const stem = (name: string) => slashed(name).split('/').pop()!.replace(/\.(safetensors|ckpt|pt|pth|sft|gguf|bin)$/, '')
/** The file ComfyUI lists for a name of the library: the same path, else the same file name in another folder, else the name as it is. */
export const fileIn = (files: readonly string[], name: string): string => files.find((file) => slashed(file) === slashed(name)) ?? files.find((file) => stem(file) === stem(name)) ?? name

/** Tags without the comma a chosen suggestion leaves at the end. */
const tidyTags = (tags: string) => tags.trim().replace(/[\s,]+$/, '')

/** The tags of the body with the other tags behind them: neither the manager's look nor a character has a field for those. */
const bodyTags = (look: StudioLook) => [look.body, look.extra].map(tidyTags).filter(Boolean).join(', ')

/** The LoRAs a draft is drawn with: those of the style, then those of the character. One the style names is not loaded twice. */
export function drawnLoras(ofStyle: readonly StudioLora[], own: readonly StudioLora[]): StudioLora[] {
  const seen = new Set(ofStyle.map((lora) => slashed(lora.name)))
  return [...ofStyle, ...own.filter(({ name }) => name && !seen.has(slashed(name)) && seen.add(slashed(name)))]
}

/** The LoRAs of a look as entries for a character that does not have them yet. The library finds them by their path. */
export function newEntries(own: readonly StudioLora[], present: readonly (StackEntry & { current_name?: string | null })[]): StackEntry[] {
  const known = present.flatMap((entry) => [entry.name, entry.current_name ?? '']).filter(Boolean).map((name) => ({ name, strength: 1 }))
  return drawnLoras(known, own)
    .slice(known.length)
    .map(({ name, strength }) => ({ sha256: '', name: name.replace(/\\/g, '/'), strength, clip_strength: strength, active: true }))
}

/** The look of a character in one of its outfits ('' = without one), to make a sheet of it; `files` are the LoRAs ComfyUI lists. */
export function lookOfCharacter(character: Character, outfitId: string, files: readonly string[] = []): StudioLook {
  const outfit = character.outfits.find((entry) => entry.id === outfitId)
  return {
    ...{ face: character.face, body: character.body, extra: '', description: character.description, negative: character.negative, figure_words: character.figure_words },
    loras: character.loras.filter((entry) => entry.active).map((entry) => ({ name: fileIn(files, entry.current_name || entry.name), strength: entry.strength })),
    proportions: character.proportions,
    palette: character.palette,
    base: character.base || 'tshirt_leggings',
    outfit: outfit ? { name: outfit.name, tags: outfit.tags, description: outfit.description, palette: outfit.palette } : null,
  }
}

/** The fields of a new character with this look. Its LoRAs are added apart (newEntries), so a refused one does not stop the character. */
export function characterFields(look: StudioLook, name: string): CharacterFields & { name: string } {
  return {
    name,
    ...{ face: look.face, body: bodyTags(look), description: look.description, negative: look.negative, figure_words: look.figure_words, proportions: look.proportions, palette: look.palette, base: look.base },
    outfits: look.outfit ? [{ name: look.outfit.name.trim() || 'Outfit', tags: look.outfit.tags, description: look.outfit.description, palette: look.outfit.palette }] : [],
  }
}

/** The look as the workflow of a picture takes it, without the name, which the design has. */
export type StudioLookWords = Omit<StudioLookText, 'name'>

/** The words of a look; `wear` replaces the outfit, as a dress sheet does. */
export function lookText(look: StudioLook, wear?: string): StudioLookWords {
  const outfit = wear !== undefined ? { tags: wear, description: '' } : look.outfit && { tags: look.outfit.tags, description: look.outfit.description }
  return { face: look.face, body: bodyTags(look), description: look.description, negative: look.negative, figure_words: look.figure_words, proportions: look.proportions, base: look.base, outfit }
}

// ------------------------------------------------------------------ sheets

export const sheetOf = (state: StudioState, id: string): StudioSheet | undefined => state.sheets.find((entry) => entry.id === id)
export const viewIds = (entry: StudioSheet): string[] => LAYOUTS[entry.layout].map((slot) => slot.view)
export const pictureOf = (entry: StudioSheet | undefined, slot: string): string => entry?.views[slot]?.picture ?? ''

/**
 * The picture the views of a sheet are made from. The outfit sheet uses the picked picture, and so does the base of a
 * look without an outfit, whose picked picture shows the base already; another base and a dress sheet use the picture
 * that was drawn for them.
 */
export function sourceOf(state: StudioState, entry: StudioSheet, picked: string): string {
  const own = pictureOf(entry, SOURCE)
  if (entry.kind === 'outfit') return picked
  return own || (entry.kind === 'base' && !state.look.outfit ? picked : '')
}

/** Whether a sheet needs a picture of its own before its views can be drawn. */
export const needsSource = (state: StudioState, entry: StudioSheet, picked: string): boolean => !sourceOf(state, entry, picked)

export interface StudioDrawing {
  task: StudioTaskBody
  look: StudioLookWords
  /** The picture the edit model looks at. */
  reference: string
}

/** What to draw for a place of a sheet, or why it cannot be drawn yet. */
export function drawingFor(state: StudioState, entry: StudioSheet, slot: string, picked: string): StudioDrawing | { blocked: 'picked' | 'base' | 'wear' } {
  const fix = entry.views[slot]?.fix.trim() || undefined
  if (slot === SOURCE) {
    if (entry.kind === 'base') return picked ? { task: { kind: 'base', fix }, look: lookText(state.look), reference: picked } : { blocked: 'picked' }
    const base = sheetOf(state, 'base')
    const body = base ? sourceOf(state, base, picked) : ''
    const wear = tidyTags(entry.wear)
    if (!wear) return { blocked: 'wear' }
    return body ? { task: { kind: 'dress', wear, fix }, look: lookText(state.look), reference: body } : { blocked: 'base' }
  }
  const reference = sourceOf(state, entry, picked)
  if (!reference) return { blocked: entry.kind === 'outfit' ? 'picked' : 'base' }
  return { task: { kind: 'view', view: slot, dressed: entry.kind !== 'base', fix }, look: lookText(state.look, entry.kind === 'dress' ? entry.wear.trim() : undefined), reference }
}

/** The views of a sheet that have no picture and no job yet. */
export function missingViews(state: StudioState, entry: StudioSheet): string[] {
  return viewIds(entry).filter((view) => !pictureOf(entry, view) && !state.jobs.some((job) => job.sheet === entry.id && job.slot === view && !job.failed))
}

export function withSheet(state: StudioState, id: string, change: (entry: StudioSheet) => StudioSheet): StudioState {
  return { ...state, sheets: state.sheets.map((entry) => (entry.id === id ? change(entry) : entry)) }
}

export function withView(state: StudioState, id: string, slot: string, patch: Partial<StudioView>): StudioState {
  return withSheet(state, id, (entry) => ({ ...entry, views: { ...entry.views, [slot]: { ...(entry.views[slot] ?? { picture: '', fix: '' }), ...patch } } }))
}

/** A new sheet of the base dressed in something else. */
export function withDress(state: StudioState, id: string, name: string, wear: string): StudioState {
  return { ...state, sheets: [...state.sheets, sheet(id, 'dress', 'outfit', name, wear)], open: id }
}

export function withoutSheet(state: StudioState, id: string): StudioState {
  const sheets = state.sheets.filter((entry) => entry.id !== id || entry.kind !== 'dress')
  return { ...state, sheets, open: sheets.some((entry) => entry.id === state.open) ? state.open : sheets[0].id, jobs: state.jobs.filter((job) => sheets.some((entry) => entry.id === job.sheet) || !job.sheet) }
}

/**
 * The look changed between having an outfit and having none: the outfit sheet comes or goes. The pictures stay in the
 * design either way.
 */
export function withLook(state: StudioState, look: StudioLook): StudioState {
  const has = state.sheets.some((entry) => entry.kind === 'outfit')
  if (has === !!look.outfit) return { ...state, look }
  const sheets = look.outfit ? [sheet('outfit', 'outfit'), ...state.sheets] : state.sheets.filter((entry) => entry.kind !== 'outfit')
  return { ...state, look, sheets, open: sheets.some((entry) => entry.id === state.open) ? state.open : sheets[0].id }
}

/** Every picture a design still shows somewhere: the picked one and the ones in its sheets. */
export function usedPictures(state: StudioState, picked: string): Set<string> {
  return new Set([picked, ...state.sheets.flatMap((entry) => Object.values(entry.views).map((view) => view.picture))].filter(Boolean))
}

// ------------------------------------------------------------------ jobs

export const jobAt = (state: StudioState, sheetId: string, slot: string): StudioJob | undefined => state.jobs.find((job) => job.sheet === sheetId && job.slot === slot)
export const withJob = (state: StudioState, job: StudioJob): StudioState => ({ ...state, jobs: [...state.jobs.filter((other) => other.id !== job.id && (!job.sheet || other.sheet !== job.sheet || other.slot !== job.slot)), job] })
export const withoutJob = (state: StudioState, id: string): StudioState => ({ ...state, jobs: state.jobs.filter((job) => job.id !== id) })
export const failedJob = (state: StudioState, id: string, reason: string): StudioState => ({ ...state, jobs: state.jobs.map((job) => (job.id === id ? { ...job, failed: reason } : job)) })

/** The kind a picture of a job is stored as. */
export const pictureKind = (job: StudioJob): StudioPictureKind => (job.slot === QUICK ? 'sheet' : job.kind === 'source' ? 'view' : job.kind)

/** The state after the picture of a job came in: it takes its place, what was wrong with the old one is forgotten, and the job is done. */
export function withResult(state: StudioState, job: StudioJob, picture: string): StudioState {
  const placed = job.kind === 'view' || job.kind === 'source' ? withView(state, job.sheet, job.slot, { picture, fix: '' }) : state
  return withoutJob(placed, job.id)
}

export const randomSeed = (): number => Math.floor(Math.random() * 2 ** 32)

// ------------------------------------------------------------------ saving

export interface SavedPicture {
  /** A picture of the design, or one of the two sheets that are put together when the character is saved. */
  source: { picture: string } | { sheet: 'reference' | 'design' }
  role: CharacterImageRole
}

/** The role a view gets in the character: the front view is the full body, the neutral face the face. */
const ROLES: Record<string, CharacterImageRole> = { front: 'full_body', face: 'face' }

/** What a sheet gives to a character, the reference sheet first: Character Image takes the first picture of a role. */
export function savedPictures(entry: StudioSheet, blocks: boolean): SavedPicture[] {
  const views = viewIds(entry).filter((view) => pictureOf(entry, view))
  // A quick sheet is a sheet already; it counts only while there are no views to put one together from.
  if (!views.length) return pictureOf(entry, QUICK) ? [{ source: { picture: pictureOf(entry, QUICK) }, role: 'sheet' }] : []
  return [
    { source: { sheet: 'reference' }, role: 'sheet' },
    ...views.map((view): SavedPicture => ({ source: { picture: pictureOf(entry, view) }, role: ROLES[view] ?? 'other' })),
    ...(blocks ? [{ source: { sheet: 'design' }, role: 'other' } as SavedPicture] : []),
  ]
}

/** The drafts of a design, newest first, and its tries. */
export const draftsOf = (pictures: readonly StudioPicture[]): StudioPicture[] => pictures.filter((picture) => picture.kind === 'draft').reverse()
export const triesOf = (pictures: readonly StudioPicture[], sheetId: string): StudioPicture[] => pictures.filter((picture) => picture.kind === 'try' && picture.note.sheet === sheetId).reverse()

/**
 * The pictures nothing shows any more: drafts that were not picked, views that were drawn again and sheets that were
 * put together before. Tries and the picture a design started from stay until they are removed by hand.
 */
export function unusedPictures(state: StudioState, picked: string, pictures: readonly StudioPicture[]): StudioPicture[] {
  const used = usedPictures(state, picked)
  return pictures.filter((picture) => !used.has(picture.id) && (picture.kind === 'draft' || picture.kind === 'view' || picture.kind === 'sheet'))
}

/** What the blocks of a design sheet are made of, for one sheet: a base sheet shows no outfit colours. */
export function sheetSubject(look: StudioLook, entry: StudioSheet): { face: string; body: string; proportions: CharacterProportions; palette: CharacterPalette; outfit: { name: string; tags: string; palette: CharacterPalette } | null } {
  const outfit = entry.kind === 'dress' ? { name: entry.name, tags: entry.wear, palette: {} } : entry.kind === 'outfit' && look.outfit ? { name: look.outfit.name, tags: look.outfit.tags, palette: look.outfit.palette } : null
  return { face: look.face, body: look.body, proportions: look.proportions, palette: look.palette, outfit }
}
