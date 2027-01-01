/**
 * Pure helpers of the character library (api/characters.ts): the unsaved edits laid over the last server answer, the
 * list order and filter, and the tag chips of the New character dialog.
 *
 * Unsaved edits are kept per field (`face`, `outfits.<id>.tags`, `images.<id>.role`), so an answer of the server never
 * replaces a field that is being edited, and a change made elsewhere to another field is taken over.
 */

import type { Character, CharacterDraftAnswer, CharacterFields, CharacterImage, CharacterOutfit, CharacterSummary } from '@/api/characters'
import type { StackEntry, StackEntryDetail } from '@/api/stacks'
import { t } from '@/i18n'
import { addTag, removeTag, tagKey } from './tagText'
import { splitWords, STACK_MAX_ENTRIES, storedEntry } from './stacks'

/** Limits of the manager (manager/core/characters.py). */
export const CHARACTER_MAX_NAME = 100
export const CHARACTER_MAX_TEXT = 8000
export const CHARACTER_MAX_NOTES = 4000
export const CHARACTER_MAX_OUTFITS = 50
export const CHARACTER_MAX_IMAGES = 50
export const CHARACTER_MAX_IMAGE_BYTES = 50 * 1024 * 1024
export const CHARACTER_IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp'

/** The group or slot of the tag catalog where the tag picker of a field starts, as `place_of` in manager/core/characterdraft.py divides them. */
export const TAG_START = { face: 'appearance:hair', body: 'appearance', outfit: 'clothing' } as const

/** localStorage: the order of the list and the character that was open last. */
export const CHARACTER_SORT_KEY = 'lm-ui.characters.sort'
export const CHARACTER_LAST_KEY = 'lm-ui.characters.last'

// --------------------------------------------------------------------------- unsaved edits

/** Unsaved values by field key. */
export type CharacterEdits = Record<string, unknown>

type PartList = 'outfits' | 'images'

export const outfitKey = (id: string, field: 'name' | 'tags' | 'description' | 'palette') => `outfits.${id}.${field}`
export const imageKey = (id: string, field: 'role' | 'outfit' | 'nsfw_level') => `images.${id}.${field}`

function part(key: string): { list: PartList; id: string; field: string } | null {
  const [list, id, field] = key.split('.')
  return field && (list === 'outfits' || list === 'images') ? { list, id, field } : null
}

/** Fields of free text: only there a change made elsewhere at the same time needs a choice of the user. */
const TEXT_FIELDS = new Set(['notes', 'face', 'body', 'description', 'negative'])
const isText = (key: string) => TEXT_FIELDS.has(key) || (part(key)?.list === 'outfits' && part(key)?.field !== 'palette')

function readField(character: Character, key: string): unknown {
  const at = part(key)
  if (!at) return character[key as keyof Character]
  const item = (character[at.list] as { id: string }[]).find((entry) => entry.id === at.id)
  return item ? (item as unknown as Record<string, unknown>)[at.field] : undefined
}

const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b)

/** The character as the editor shows it: the last server answer with the unsaved edits. */
export function applyEdits(base: Character, edits: CharacterEdits): Character {
  const next = { ...base } as Character
  const parts: Record<PartList, Map<string, Record<string, unknown>>> = { outfits: new Map(), images: new Map() }
  for (const [key, value] of Object.entries(edits)) {
    const at = part(key)
    if (at) parts[at.list].set(at.id, { ...parts[at.list].get(at.id), [at.field]: value })
    else (next as unknown as Record<string, unknown>)[key] = value
  }
  if (parts.outfits.size) next.outfits = base.outfits.map((outfit) => ({ ...outfit, ...(parts.outfits.get(outfit.id) as Partial<CharacterOutfit>) }))
  if (parts.images.size) next.images = base.images.map((image) => ({ ...image, ...(parts.images.get(image.id) as Partial<CharacterImage>) }))
  return next
}

/** The update body of the given edits; outfits and images always go as the whole list. */
export function editsBody(base: Character, edits: CharacterEdits): CharacterFields {
  const next = applyEdits(base, edits)
  const body: Record<string, unknown> = {}
  for (const key of Object.keys(edits)) {
    const at = part(key)
    if (at?.list === 'outfits') body.outfits = next.outfits
    else if (at) body.images = next.images.map(({ id, role, outfit, nsfw_level }) => ({ id, role, outfit, nsfw_level }))
    else if (key === 'loras') body.loras = next.loras.map(storedEntry)
    else body[key] = edits[key]
  }
  return body as CharacterFields
}

/** My list with what was added to or removed from the stored list meanwhile. */
function mergeList<T>(mine: readonly T[], before: readonly T[], after: readonly T[], idOf: (item: T) => string): T[] {
  const old = new Set(before.map(idOf))
  const now = new Set(after.map(idOf))
  const own = new Set(mine.map(idOf))
  return [...mine.filter((item) => now.has(idOf(item)) || !old.has(idOf(item))), ...after.filter((item) => !old.has(idOf(item)) && !own.has(idOf(item)))]
}

/**
 * Takes a newer server answer under the unsaved edits. An edit that was `sent` with this answer and did not change
 * since is done. Another edit stays; it is a conflict when it is text that was changed elsewhere too.
 */
export function rebaseEdits(before: Character, after: Character, edits: CharacterEdits, sent: CharacterEdits = {}): { base: Character; edits: CharacterEdits; conflicts: string[] } {
  let base = after
  const kept: CharacterEdits = {}
  const conflicts: string[] = []
  for (const [key, value] of Object.entries(edits)) {
    const at = part(key)
    if (at && !base[at.list].some((item) => item.id === at.id)) {
      // An image that is gone has no role or rating. An outfit removed elsewhere while it is edited here comes back.
      const outfit = at.list === 'outfits' ? before.outfits.find((item) => item.id === at.id) : undefined
      if (!outfit) continue
      base = { ...base, outfits: [...base.outfits, outfit] }
    }
    if (key in sent) {
      if (!same(sent[key], value)) kept[key] = value
      continue
    }
    const [was, now] = [readField(before, key), readField(base, key)]
    if (key === 'loras') kept[key] = mergeList(value as StackEntryDetail[], before.loras, base.loras, (entry) => entry.name)
    else if (key === 'tags') kept[key] = mergeList(value as string[], before.tags, base.tags, (tag) => tag)
    else if (!same(now, value)) {
      kept[key] = value
      if (isText(key) && !same(was, now)) conflicts.push(key)
    }
  }
  return { base, edits: kept, conflicts }
}

/** The name of a text field for the conflict notice. */
export function fieldLabel(character: Character, key: string): string {
  const at = part(key)
  if (at) return t('characters.field.outfitPart', { name: character.outfits.find((outfit) => outfit.id === at.id)?.name ?? '', part: t(`characters.outfit.${at.field as 'name' | 'tags' | 'description'}`) })
  return t(`characters.field.${key as 'notes' | 'face' | 'body' | 'description' | 'negative'}`)
}

// --------------------------------------------------------------------------- list

export function summaryOf(character: Character): CharacterSummary {
  const { id, name, revision, created, modified, pinned, tags } = character
  const cover = character.images.find((image) => image.id === character.cover)
  return {
    id, name, revision, created, modified, pinned, tags,
    outfits: character.outfits.length,
    loras: character.loras.length,
    missing: character.missing,
    images: character.images.length,
    cover: cover ? { id: cover.id, nsfw_level: cover.nsfw_level } : null,
  }
}

export const CHARACTER_SORTS = ['name', 'newest', 'modified'] as const
export type CharacterSort = (typeof CHARACTER_SORTS)[number]

/** The characters after the filter (every word in the name or a tag, every chosen tag) in the chosen order, pinned first. */
export function listCharacters(characters: readonly CharacterSummary[], sort: CharacterSort, query = '', tags: readonly string[] = []): CharacterSummary[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const byName = (a: CharacterSummary, b: CharacterSummary) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true }) || a.id.localeCompare(b.id)
  const order = {
    name: () => 0,
    newest: (a: CharacterSummary, b: CharacterSummary) => b.created - a.created,
    modified: (a: CharacterSummary, b: CharacterSummary) => b.modified - a.modified,
  }[sort]
  return characters
    .filter((character) => {
      const own = character.tags.map((tag) => tag.toLowerCase())
      const name = character.name.toLowerCase()
      return tags.every((tag) => own.includes(tag.toLowerCase())) && words.every((word) => name.includes(word) || own.some((tag) => tag.includes(word)))
    })
    .sort((a, b) => Number(b.pinned) - Number(a.pinned) || order(a, b) || byName(a, b))
}

/** The entries of a preset stack that are not in the list yet, as far as they fit. */
export function missingEntries(loras: readonly StackEntry[], entries: readonly StackEntryDetail[]): StackEntryDetail[] {
  const present = new Set(loras.map((entry) => entry.name.toLowerCase()))
  return entries.filter((entry) => !present.has(entry.name.toLowerCase())).slice(0, Math.max(0, STACK_MAX_ENTRIES - loras.length))
}

/** Splits files into those the manager takes (PNG, JPEG, WebP up to the size limit) and the reasons for the others. */
export function checkImages(files: readonly File[]): { files: File[]; errors: string[] } {
  const good: File[] = []
  const errors: string[] = []
  for (const file of files) {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type) && !/\.(png|jpe?g|webp)$/i.test(file.name)) errors.push(t('characters.images.badType', { name: file.name }))
    else if (file.size > CHARACTER_MAX_IMAGE_BYTES) errors.push(t('characters.images.tooLarge', { name: file.name }))
    else good.push(file)
  }
  return { files: good, errors }
}

// --------------------------------------------------------------------------- New character dialog

export const DRAFT_SECTIONS = ['face', 'body', 'outfit', 'left'] as const
export type DraftSection = (typeof DRAFT_SECTIONS)[number]

export interface DraftTag {
  id: number
  tag: string
  section: DraftSection
  /** Group of the tag catalog, for a tag that was left out. */
  group: string
}

/** Counts on over every draft, so a chip never gets the id of one that is gone. */
let nextDraftId = 0

export function draftTags(draft: CharacterDraftAnswer): DraftTag[] {
  const placed = (['face', 'body', 'outfit'] as const).flatMap((section) => splitWords(draft[section]).map((tag) => ({ tag, section: section as DraftSection, group: '' })))
  const left = draft.left_out.map((entry) => ({ tag: entry.tag, section: 'left' as DraftSection, group: entry.section_label }))
  return [...placed, ...left].map((entry) => ({ id: nextDraftId++, ...entry }))
}

export const sectionText = (tags: readonly DraftTag[], section: DraftSection) => tags.filter((entry) => entry.section === section).map((entry) => entry.tag).join(', ')

/** The draft without the tag in one section, or in all; a weight group keeps its other tags. */
export function removeDraftTag(tags: readonly DraftTag[], key: string, section?: DraftSection): DraftTag[] {
  return tags.flatMap((entry) => {
    const tag = section && entry.section !== section ? entry.tag : removeTag(entry.tag, key)
    return tag === entry.tag ? [entry] : tag ? [{ ...entry, tag }] : []
  })
}

/** The draft with the tag at the end of the section. A tag that stands elsewhere moves there, with its weight when that still fits. */
export function addDraftTag(tags: readonly DraftTag[], section: DraftSection, tag: string): DraftTag[] {
  const key = tagKey(tag)
  const rest = removeDraftTag(tags, key)
  const old = tags.find((entry) => tagKey(entry.tag) === key)
  if (!old) return [...rest, { id: nextDraftId++, tag, section, group: '' }]
  const fits = addTag(sectionText(rest, section), old.tag).length <= CHARACTER_MAX_TEXT
  return [...rest, { ...old, section, tag: fits ? old.tag : tag }]
}
