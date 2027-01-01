/**
 * Tags inside a text field: the token at the caret that the suggestions complete, and adding or removing a whole tag
 * (the tag picker). The first follows `currentToken`, `inGroup` and `completion` in web/tags.js, kept equal by
 * tests/fixtures/tag-token.json; what counts as the same tag follows `tag_key` in manager/core/charactertext.py,
 * kept equal by tests/fixtures/tag-keys.json.
 */

import type { TagFormatOptions } from '@/api/tags'
import { formatTag } from './tagFormat'

// --------------------------------------------------------------------------- the token at the caret

export interface TagToken {
  token: string
  start: number
}

/** The half-typed tag at the end of `before`, the text up to the caret; null inside `<lora:...>` and for a weight. */
export function currentToken(before: string): TagToken | null {
  if (/<[^>]*$/.test(before)) return null
  // An escaped bracket belongs to the tag: "hatsune miku \(voc" is one token.
  const token = /(?:\\[()]|[^,\n()[\]{}|:])*$/.exec(before)![0].trimStart()
  return !token || /^[\d.]+$/.test(token) ? null : { token, start: before.length - token.length }
}

/** True inside a weight group that is still open, as in "(long ha". */
export function inGroup(before: string): boolean {
  const open = before.replace(/\\[()]/g, '')
  return open.split('(').length > open.split(')').length
}

/** The prompt text of a chosen tag. No comma is added where one follows, nor before the weight or the closing bracket of a group. */
export function completion(after: string, tag: string, { comma, ...format }: TagFormatOptions & { comma: boolean }): string {
  const text = formatTag(tag, format)
  return comma && !/^[ \t]*[,:)]/.test(after) ? `${text}, ` : text
}

/** What is typed in the form of a catalog name, as the manager reads it. */
export const tagQuery = (text: string) => text.toLowerCase().replace(/ /g, '_').replace(/\\([()])/g, '$1')

// --------------------------------------------------------------------------- the tags of a field

const PAIRS: Record<string, string> = { ')': '(', ']': '[', '}': '{' }
const WEIGHT = /(?<=[^\s:])\s*:\s*[\d.]+\s*$/

interface Span {
  start: number
  end: number
}

/** Open bracket position to the position of its partner; escaped brackets and ones without a partner (the face `:(`) are left out. */
function brackets(text: string): Map<number, number> {
  const found = new Map<number, number>()
  const stack: number[] = []
  for (let index = 0; index < text.length; index++) {
    const char = text[index]
    if (char === '\\') index++
    else if ('([{'.includes(char)) stack.push(index)
    else if (char in PAIRS) {
      const place = stack.map((open) => text[open]).lastIndexOf(PAIRS[char])
      if (place < 0) continue
      found.set(stack[place], index)
      stack.length = place
    }
  }
  return found
}

/** The parts between the commas and line ends that stand outside brackets. */
function parts(text: string): Span[] {
  const partner = brackets(text)
  const found: Span[] = []
  let from = 0
  for (let index = 0; index <= text.length; index++) {
    if (partner.has(index)) index = partner.get(index)!
    else if (index === text.length || ',\n\r'.includes(text[index])) {
      const part = text.slice(from, index)
      const start = from + part.length - part.trimStart().length
      if (part.trim()) found.push({ start, end: start + part.trim().length })
      from = index + 1
    }
  }
  return found
}

/** What a pair of brackets around the whole part holds, without its weight; null without one. */
function inner(part: string): string | null {
  if (!'(['.includes(part[0]) || brackets(part).get(0) !== part.length - 1) return null
  const held = part.slice(1, -1)
  return part[0] === '(' ? held.replace(WEIGHT, '') : held
}

/** What every spelling of a tag has in common: no weight and escapes, lower case, underscores. */
export function tagKey(tag: string): string {
  let bare = tag.trim()
  for (let held = bare && inner(bare); held?.trim(); held = inner(bare)) bare = held.trim()
  return bare.replace(/\\([()])/g, '$1').toLowerCase().replace(/[\s_]+/g, '_')
}

/** The places of the tags that pass `wanted`. The members of a group such as `(a, b:1.2)` count one by one; the whole group when all of them pass. */
function places(text: string, wanted: (key: string) => boolean): Span[] {
  return parts(text).flatMap((part) => {
    const written = text.slice(part.start, part.end)
    const held = inner(written)
    const members = held ? parts(held).length : 0
    if (!held || members < 2) return wanted(tagKey(written)) ? [part] : []
    const found = places(held, wanted)
    return found.length === members ? [part] : found.map(({ start, end }) => ({ start: start + part.start + 1, end: end + part.start + 1 }))
  })
}

export interface FieldTag {
  key: string
  /** The tag as it is written in the field. */
  text: string
}

/** The different tags of a field in their order, each in its first spelling. */
export function fieldTags(text: string): FieldTag[] {
  const found = new Map<string, string>()
  const read = (source: string): void => {
    for (const { start, end } of parts(source)) {
      const written = source.slice(start, end)
      const held = inner(written)
      if (held && parts(held).length > 1) read(held)
      else if (!found.has(tagKey(written))) found.set(tagKey(written), written)
    }
  }
  read(text)
  return [...found].map(([key, tag]) => ({ key, text: tag }))
}

/** The text with the tag at its end. */
export function addTag(text: string, tag: string): string {
  const kept = text.replace(/[\s,]+$/, '')
  return kept ? `${kept}, ${tag}` : tag
}

/** The text without the tag in any spelling, each with one of its commas; the rest stays as it is written. */
export function removeTag(text: string, key: string): string {
  let result = text
  for (const { start, end } of places(text, (found) => found === key).reverse()) {
    let before = result.slice(0, start)
    let after = result.slice(end)
    if (/^[ \t]*,/.test(after)) after = after.replace(/^[ \t]*,[ \t]*/, '')
    else before = before.replace(/[ \t]*,[ \t]*$/, '')
    // A line that held only this tag goes with it.
    if (!before || before.endsWith('\n')) after = after.replace(/^\r?\n/, '')
    result = before + after
  }
  return result
}
