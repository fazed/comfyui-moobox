/** Pure helpers of the preset stacks (api/stacks.ts): stored entries, reordering, labels and skip messages. */

import type { ModelItem } from '@/api/types'
import type { AddSkipReason, StackEntry, StackEntryDetail, StackSyntax } from '@/api/stacks'
import { t } from '@/i18n'

/** The manager refuses more LoRAs per stack (manager/core/stacks.py MAX_ENTRIES). */
export const STACK_MAX_ENTRIES = 64
export const STACK_MAX_NAME = 100

/** The fields the manager stores; the library details of a read entry are not sent back. */
export function storedEntry(entry: StackEntry): StackEntry {
  return { sha256: entry.sha256, name: entry.name, strength: entry.strength, clip_strength: entry.clip_strength, active: entry.active }
}

/** The list with the entry at `from` moved to `to` (both clamped); the same list when nothing moves. */
export function moveEntry<T>(list: readonly T[], from: number, to: number): T[] {
  const target = Math.max(0, Math.min(list.length - 1, to))
  if (from < 0 || from >= list.length || from === target) return [...list]
  const next = [...list]
  const [moved] = next.splice(from, 1)
  next.splice(target, 0, moved)
  return next
}

/** The model name, else the file name without folder and extension. */
export function entryLabel(entry: Pick<StackEntryDetail, 'name' | 'model_name'>): string {
  return entry.model_name || (entry.name.split('/').pop() ?? entry.name).replace(/\.[^.]+$/, '')
}

/** The stored name of a library LoRA: library-relative with `/` and the extension, like the manager's `relative_name`. */
export function stackEntryName(item: Pick<ModelItem, 'folder' | 'file_path'>): string {
  const base = item.file_path.replace(/\\/g, '/').split('/').pop() ?? item.file_path
  const folder = item.folder.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
  return folder ? `${folder}/${base}` : base
}

export function stackEntryOf(item: Pick<ModelItem, 'folder' | 'file_path' | 'sha256'>, strength = 1, clipStrength = strength): StackEntry {
  return { sha256: item.sha256 ?? '', name: stackEntryName(item), strength, clip_strength: clipStrength, active: true }
}

export function nameError(name: string): string | null {
  const clean = name.trim()
  if (!clean) return t('stacks.err.nameRequired')
  if (clean.length > STACK_MAX_NAME) return t('stacks.err.nameTooLong', { max: STACK_MAX_NAME })
  return null
}

/** One line about the LoRAs the syntax left out (switched off or not in the library), or ''. */
export function syntaxSkippedText(skipped: StackSyntax['skipped']): string {
  const off = skipped.filter((entry) => entry.reason === 'inactive').length
  const missing = skipped.length - off
  const parts = [off ? t('stacks.skipped.inactive', { count: off }) : '', missing ? t('stacks.skipped.missing', { count: missing }) : ''].filter(Boolean)
  return parts.length ? t('stacks.skipped.left', { parts: parts.join(', ') }) : ''
}

/** The result of adding LoRAs: how many were added and why the others were not. */
export function addResultText(name: string, added: number, skipped: { reason: AddSkipReason }[]): string {
  const count = (reason: AddSkipReason) => skipped.filter((entry) => entry.reason === reason).length
  const parts = (['duplicate', 'limit', 'not_found'] as const).filter((reason) => count(reason)).map((reason) => t(`stacks.addSkipped.${reason}`, { count: count(reason) }))
  const head = t('stacks.added', { count: added, name })
  return parts.length ? `${head} ${t('stacks.skipped.left', { parts: parts.join(', ') })}` : head
}
