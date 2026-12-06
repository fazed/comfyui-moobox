import type { ModelPrefix } from '@/api/types'
import type { ValidationError } from '@/utils/settingsModel'

/** Compact tag list: show the first few tags and collapse the rest behind "+N more". */

export const TAG_COLLAPSE_LIMIT = 12

export interface CollapsedTags {
  visible: string[]
  hiddenCount: number
  /** True when there is anything to expand or collapse. */
  collapsible: boolean
}

export function collapseTags(tags: readonly string[], expanded: boolean, limit = TAG_COLLAPSE_LIMIT): CollapsedTags {
  const max = Math.max(0, limit)
  // A single hidden tag is not worth a "+1 more" button: show it instead.
  const collapsible = tags.length > max + 1
  if (expanded || !collapsible) return { visible: [...tags], hiddenCount: 0, collapsible }
  return { visible: tags.slice(0, max), hiddenCount: tags.length - max, collapsible }
}

export type PriorityTagType = 'lora' | 'checkpoint' | 'embedding'

const PRIORITY_TAG_TYPES: Record<ModelPrefix, PriorityTagType> = { loras: 'lora', checkpoints: 'checkpoint', embeddings: 'embedding' }

/** The priority-tag setting that belongs to a library; the other libraries have none. */
export function priorityTagType(prefix: string): PriorityTagType | null {
  return PRIORITY_TAG_TYPES[prefix as ModelPrefix] ?? null
}

/**
 * Checks the priority-tag syntax of the Settings field: entries separated by
 * commas or new lines, aliases in parentheses (`tag(alias1|alias2)`). Reports
 * the first problem: unbalanced parentheses, an entry without a tag name, a
 * tag listed twice (case-insensitive). Empty aliases are ignored, as the
 * backend does.
 */
export function validatePriorityTags(value: unknown): ValidationError | null {
  const seen = new Set<string>()
  const entries = String(value ?? '').split(/[\n,]/).map((part) => part.trim()).filter(Boolean)
  for (const [i, entry] of entries.entries()) {
    const index = i + 1
    const open = entry.indexOf('(')
    const close = entry.indexOf(')')
    const balanced = open === -1 ? close === -1 : close === entry.length - 1 && entry.indexOf('(', open + 1) === -1
    if (!balanced) return { key: 'set.err.parens', params: { index } }
    const name = (open === -1 ? entry : entry.slice(0, open)).trim()
    if (!name) return { key: 'ptags.err.empty', params: { index } }
    if (seen.has(name.toLowerCase())) return { key: 'ptags.err.duplicate', params: { tag: name } }
    seen.add(name.toLowerCase())
  }
  return null
}

export interface PriorityTagEntry {
  tag: string
  aliases: string[]
}

/** The priority-tag text as entries (same split as the backend: commas or new lines, aliases in parentheses). */
export function parsePriorityTags(value: unknown): PriorityTagEntry[] {
  return String(value ?? '')
    .split(/[\n,]/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((entry) => {
      const open = entry.indexOf('(')
      if (open === -1) return { tag: entry, aliases: [] }
      const aliases = entry.slice(open + 1).replace(/\)\s*$/, '').split('|').map((alias) => alias.trim()).filter(Boolean)
      return { tag: entry.slice(0, open).trim(), aliases }
    })
}

/** Entries back to the stored text: `tag(alias1|alias2), tag2`. */
export function formatPriorityTag(entry: PriorityTagEntry): string {
  return entry.aliases.length ? `${entry.tag}(${entry.aliases.join('|')})` : entry.tag
}

export function formatPriorityTags(entries: PriorityTagEntry[]): string {
  return entries.map(formatPriorityTag).join(', ')
}
