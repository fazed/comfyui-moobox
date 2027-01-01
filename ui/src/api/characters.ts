/**
 * Typed client for the character library (`/api/lm/characters...`, manager/http/character_routes.py): one record per
 * character with face, body, outfits, LoRAs and images. Every change sends the character's `revision`; a stale one
 * answers HTTP 409 `revision_conflict`, a taken name 409 `name_taken`. Pin, tags, notes, the rating of an image and the
 * cover keep the revision. LoRA entries have the shape of a preset stack entry (api/stacks.ts).
 */

import { apiUrl, request, requestBlob } from './http'
import type { AddSkipReason, StackEntry, StackEntryDetail, StackSyntax } from './stacks'

export const CHARACTER_IMAGE_ROLES = ['sheet', 'face', 'full_body', 'other'] as const
export type CharacterImageRole = (typeof CHARACTER_IMAGE_ROLES)[number]

export interface CharacterOutfit {
  id: string
  name: string
  tags: string
  description: string
}

export interface CharacterImage {
  /** SHA256 of the file. */
  id: string
  role: CharacterImageRole
  /** Outfit id, or '' for none. */
  outfit: string
  nsfw_level: number
  width: number
  height: number
  size: number
}

/** What the character gives: `tags` = face, body and outfit tags without repeats. */
export interface CharacterText {
  tags: string
  face_tags: string
  description: string
  negative: string
}

export interface CharacterSummary {
  id: string
  name: string
  revision: number
  /** Epoch seconds. */
  created: number
  modified: number
  pinned: boolean
  tags: string[]
  outfits: number
  loras: number
  missing: number
  images: number
  cover: { id: string; nsfw_level: number } | null
}

export interface Character {
  id: string
  name: string
  revision: number
  created: number
  modified: number
  pinned: boolean
  tags: string[]
  notes: string
  face: string
  body: string
  description: string
  negative: string
  outfits: CharacterOutfit[]
  default_outfit: string
  loras: StackEntryDetail[]
  images: CharacterImage[]
  cover: string
  missing: number
  /** Per outfit id; '' = without an outfit. */
  text: Record<string, CharacterText>
}

/** An outfit without an id gets one from the manager. */
export type NewOutfit = Omit<CharacterOutfit, 'id'> & { id?: string }

/** The fields an update may carry; `images` names exactly the present images. */
export interface CharacterFields {
  name?: string
  pinned?: boolean
  tags?: string[]
  notes?: string
  face?: string
  body?: string
  description?: string
  negative?: string
  outfits?: NewOutfit[]
  default_outfit?: string
  loras?: StackEntry[]
  images?: Pick<CharacterImage, 'id' | 'role' | 'outfit' | 'nsfw_level'>[]
  cover?: string
}

export interface CharacterList {
  characters: CharacterSummary[]
  /** File names the manager could not read; they are left as they are. */
  unreadable: string[]
  folder: string
}

/** A prompt, image, recipe or LoRA divided over the sections of a character; nothing is saved yet. */
export interface CharacterDraftAnswer {
  name: string
  face: string
  body: string
  outfit: string
  description: string
  negative: string
  loras: StackEntryDetail[]
  left_out: { tag: string; section_label: string }[]
}

export interface CharacterDraftResult {
  draft: CharacterDraftAnswer
  /** False = there is no tag catalog, so most tags are left out. */
  catalog: boolean
  /** False = the image holds no prompt; the draft is empty. */
  found: boolean
}

const path = (id: string, action = '') => `characters/${encodeURIComponent(id)}${action ? `/${action}` : ''}`

export const charactersApi = {
  list: () => request<Partial<CharacterList>>('characters').then((r): CharacterList => ({ characters: r.characters ?? [], unreadable: r.unreadable ?? [], folder: r.folder ?? '' })),
  get: (id: string) => request<{ character: Character }>(path(id)).then((r) => r.character),
  create: (body: CharacterFields & { name: string }) => request<{ character: Character }>('characters', { method: 'POST', body }).then((r) => r.character),
  update: (id: string, body: CharacterFields & { revision: number }) => request<{ character: Character }>(path(id, 'update'), { method: 'POST', body }).then((r) => r.character),
  add: (id: string, filePaths: string[]) =>
    request<{ character: Character; added?: string[]; skipped?: { file_path: string; reason: AddSkipReason }[] }>(path(id, 'add'), { method: 'POST', body: { file_paths: filePaths } }).then((r) => ({
      character: r.character,
      added: r.added ?? [],
      skipped: r.skipped ?? [],
    })),
  syntax: (id: string) => request<StackSyntax>(path(id, 'syntax')).then((r): StackSyntax => ({ code: r.code ?? '', skipped: r.skipped ?? [] })),
  duplicate: (id: string) => request<{ character: Character }>(path(id, 'duplicate'), { method: 'POST' }).then((r) => r.character),
  /** Staged delete: the batch id undoes it (POST undo-delete). */
  remove: (id: string) => request<{ batch_id: string | null }>(path(id, 'delete'), { method: 'POST' }),
  addImage: (id: string, revision: number, file: File, outfit = '') => {
    const form = new FormData()
    form.append('revision', String(revision))
    form.append('outfit', outfit)
    form.append('files', file, file.name)
    return request<{ character: Character; errors?: string[]; added?: string[] }>(path(id, 'images'), { method: 'POST', body: form }).then((r) => ({ character: r.character, errors: r.errors ?? [], added: r.added ?? [] }))
  },
  /** Removes the image file for good. */
  removeImage: (id: string, image: string, revision: number) =>
    request<{ character: Character }>(path(id, `images/${encodeURIComponent(image)}/delete`), { method: 'POST', body: { revision } }).then((r) => r.character),
  draft: (source: { text: string } | { recipe_id: string } | { file_path: string }) => request<CharacterDraftResult>('characters/draft', { method: 'POST', body: source }),
  draftImage: (file: File) => {
    const form = new FormData()
    form.append('image', file, file.name)
    return request<CharacterDraftResult>('characters/draft-image', { method: 'POST', body: form })
  },
  /** The characters that use a LoRA of the library. */
  byLora: (filePath: string, signal?: AbortSignal) =>
    request<{ characters?: CharacterSummary[] }>('characters/by-lora', { query: { file_path: filePath }, signal }).then((r) => r.characters ?? []),
  /** A zip; the header `X-MooBox-Skipped` counts the images that are not in it. */
  export: (id: string, metadata: boolean) => requestBlob(path(id, 'export'), { method: 'GET', query: { metadata: metadata ? 1 : 0 } }),
  /** Makes a new character of an exported file; `errors` names the images that were left out. */
  import: (file: File) => {
    const form = new FormData()
    form.append('file', file, file.name)
    return request<{ character: Character; errors?: string[] }>('characters/import', { method: 'POST', body: form }).then((r) => ({ character: r.character, errors: r.errors ?? [] }))
  },
}

/** Address of an image of a character; `thumb` = a small WebP. */
export function characterImageUrl(id: string, image: string, thumb = false): string {
  return apiUrl(path(id, `images/${encodeURIComponent(image)}`), thumb ? { thumb: 1 } : undefined)
}
