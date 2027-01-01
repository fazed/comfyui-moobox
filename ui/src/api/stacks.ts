/**
 * Typed client for the preset stacks (`/api/lm/stacks...`, manager/http/stack_routes.py): named lists of LoRAs with
 * model and CLIP strength, an on/off flag and optional trigger word choices, plus a pin, tags and the time of the last use per stack. Every change sends
 * the stack's `revision`; a stale one answers HTTP 409 `revision_conflict`, a taken name 409 `name_taken`. A pin or tags alone keep the revision (they are no edit of the stack), and so does `used`.
 */

import { ApiError, request } from './http'

/** A word of a trigger word group, as the LoRA loaders store it. */
export interface StackWord {
  text: string
  active: boolean
  strength?: number
}

/** One trigger word of the file (a `trainedWords` entry), split into its comma-separated words. */
export interface StackWordGroup {
  text: string
  active: boolean
  strength: number
  items: StackWord[]
}

/** Trigger word choices in the shape of the LoRA loaders' `selection`; groups the file no longer has are kept. */
export interface StackSelection {
  groups: StackWordGroup[]
}

/** One LoRA as stored: `name` is the library-relative path with extension. Without `selection` every trigger word is on. */
export interface StackEntry {
  sha256: string
  name: string
  strength: number
  clip_strength: number
  active: boolean
  selection?: StackSelection
}

/** A stored entry with what the library knows about it now (`missing` when no cached LoRA matches). */
export interface StackEntryDetail extends StackEntry {
  missing: boolean
  file_path: string | null
  current_name: string | null
  model_name: string
  base_model: string
  preview_url: string
  /** The trigger words of the library LoRA (`civitai.trainedWords`); empty for a missing one. */
  trigger_words: string[]
  /** Whether the file has a part for the text encoder, which the CLIP strength works on; null when its header does not tell. */
  text_encoder: boolean | null
}

/** The preview of one of the first switched-on LoRAs of a stack: the link ('' without a preview) and the levels the lists hide (`nsfw`) and blur by. */
export interface StackPreview {
  url: string
  nsfw: number
  nsfw_level: number
}

/** What the user adds to a stack to organise the list; `last_used` is null until the stack was sent or taken into a node. */
export interface StackMarks {
  pinned: boolean
  tags: string[]
  last_used: number | null
}

export interface StackSummary extends StackMarks {
  id: string
  name: string
  count: number
  missing: number
  revision: number
  modified: number
  previews: StackPreview[]
}

export interface Stack extends StackMarks {
  id: string
  name: string
  created: number
  modified: number
  revision: number
  previews: StackPreview[]
  entries: StackEntryDetail[]
}

/** The answer of delete; posting it back to `create` restores the stack with its id, pin, tags and last use. */
export interface DeletedStack extends StackMarks {
  id: string
  name: string
  created: number
  entries: StackEntry[]
}

export type AddSkipReason = 'not_found' | 'duplicate' | 'limit'

export interface StackAddResult {
  stack: Stack
  added: string[]
  skipped: { file_path: string; reason: AddSkipReason }[]
}

export interface StackSyntax {
  code: string
  skipped: { name: string; reason: 'inactive' | 'missing' }[]
}

const path = (id: string, action = '') => `stacks/${encodeURIComponent(id)}${action ? `/${action}` : ''}`

export const stacksApi = {
  list: () => request<{ stacks?: StackSummary[] }>('stacks').then((r) => r.stacks ?? []),
  get: (id: string) => request<{ stack: Stack }>(path(id)).then((r) => r.stack),
  create: (body: { name: string; entries?: StackEntry[]; id?: string; created?: number } & Partial<StackMarks>) =>
    request<{ stack: Stack }>('stacks', { method: 'POST', body }).then((r) => r.stack),
  update: (id: string, body: { revision: number; name?: string; entries?: StackEntry[]; pinned?: boolean; tags?: string[] }) =>
    request<{ stack: Stack }>(path(id, 'update'), { method: 'POST', body }).then((r) => r.stack),
  add: (id: string, filePaths: string[]) =>
    request<StackAddResult>(path(id, 'add'), { method: 'POST', body: { file_paths: filePaths } }).then((r) => ({ stack: r.stack, added: r.added ?? [], skipped: r.skipped ?? [] })),
  duplicate: (id: string) => request<{ stack: Stack }>(path(id, 'duplicate'), { method: 'POST' }).then((r) => r.stack),
  remove: (id: string) => request<{ stack: DeletedStack }>(path(id, 'delete'), { method: 'POST' }).then((r) => r.stack),
  /** Notes that the stack was used now; answers the stored time. */
  used: (id: string) => request<{ last_used: number }>(path(id, 'used'), { method: 'POST' }).then((r) => r.last_used),
  syntax: (id: string) => request<StackSyntax>(path(id, 'syntax')).then((r) => ({ code: r.code ?? '', skipped: r.skipped ?? [] })),
}

/** The `code` of a failed request (`revision_conflict`, `name_taken`, `tab_changed`, ...), or null. */
export function errorCode(error: unknown): string | null {
  const payload = error instanceof ApiError ? error.payload : null
  const code = payload && typeof payload === 'object' ? (payload as { code?: unknown }).code : null
  return typeof code === 'string' ? code : null
}
