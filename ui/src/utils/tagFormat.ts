/**
 * Prompt text of a tag, by the same rules as `completion()` in web/tags.js. The shared fixture
 * tests/fixtures/tag-format.json keeps the two copies equal.
 */

import type { TagFormatOptions } from '@/api/tags'

/** Tags that keep their underscores: score tags and short faces such as `^_^`. */
const KEEP_UNDERSCORES = /^score_|^\S{1,2}_\S{1,2}$/

export function formatTag(tag: string, { spaces, escape }: TagFormatOptions): string {
  const text = spaces && !KEEP_UNDERSCORES.test(tag) ? tag.replace(/_/g, ' ') : tag
  return escape ? text.replace(/[()]/g, '\\$&') : text
}

export function formatTags(tags: string[], options: TagFormatOptions): string {
  return tags.map((tag) => formatTag(tag, options)).join(', ')
}
