/**
 * Typed client for the preset stacks (`/api/lm/stacks...`, manager/http/stack_routes.py): named lists of LoRAs with
 * model and CLIP strength and an on/off flag. Every change sends the stack's `revision`; a stale one answers HTTP 409
 * `revision_conflict`, a taken name 409 `name_taken`.
 */

import { ApiError, request } from './http'

/** One LoRA as stored: `name` is the library-relative path with extension. */
export interface StackEntry {
  sha256: string
  name: string
  strength: number
  clip_strength: number
  active: boolean
}

/** A stored entry with what the library knows about it now (`missing` when no cached LoRA matches). */
export interface StackEntryDetail extends StackEntry {
  missing: boolean
  file_path: string | null
  current_name: string | null
  model_name: string
  base_model: string
  preview_url: string
}

export interface StackSummary {
  id: string
  name: string
  count: number
  missing: number
  revision: number
  modified: number
}

export interface Stack {
  id: string
  name: string
  created: number
  modified: number
  revision: number
  entries: StackEntryDetail[]
}

/** The answer of delete; posting it back to `create` restores the stack with its id. */
export interface DeletedStack {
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
  create: (body: { name: string; entries?: StackEntry[]; id?: string; created?: number }) =>
    request<{ stack: Stack }>('stacks', { method: 'POST', body }).then((r) => r.stack),
  update: (id: string, body: { revision: number; name?: string; entries?: StackEntry[] }) =>
    request<{ stack: Stack }>(path(id, 'update'), { method: 'POST', body }).then((r) => r.stack),
  add: (id: string, filePaths: string[]) =>
    request<StackAddResult>(path(id, 'add'), { method: 'POST', body: { file_paths: filePaths } }).then((r) => ({ stack: r.stack, added: r.added ?? [], skipped: r.skipped ?? [] })),
  duplicate: (id: string) => request<{ stack: Stack }>(path(id, 'duplicate'), { method: 'POST' }).then((r) => r.stack),
  remove: (id: string) => request<{ stack: DeletedStack }>(path(id, 'delete'), { method: 'POST' }).then((r) => r.stack),
  syntax: (id: string) => request<StackSyntax>(path(id, 'syntax')).then((r) => ({ code: r.code ?? '', skipped: r.skipped ?? [] })),
}

/** The `code` of a failed request (`revision_conflict`, `name_taken`, `tab_changed`, ...), or null. */
export function errorCode(error: unknown): string | null {
  const payload = error instanceof ApiError ? error.payload : null
  const code = payload && typeof payload === 'object' ? (payload as { code?: unknown }).code : null
  return typeof code === 'string' ? code : null
}
