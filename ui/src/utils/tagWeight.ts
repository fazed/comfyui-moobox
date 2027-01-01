/**
 * The weight of a tag as ComfyUI writes it: `(blue eyes:1.2)`; weight 1 is the plain tag. The brackets are read as
 * `brackets` and `bare` in manager/core/charactertext.py read them: escaped ones, `holo \(spice and wolf\)`, belong to
 * the name. Pure helpers, no DOM.
 */

import { splitWords } from './stacks'

export const TAG_WEIGHT = { min: 0.1, max: 2, step: 0.05 } as const
/** What a pair of brackets without a number does in ComfyUI. */
const PLAIN_BRACKETS = 1.1
const PAIRS: Record<string, string> = { ')': '(', ']': '[', '}': '{' }

export interface WeightedTag {
  /** The tag without the brackets and the weight around it; for a group its members, `a, b`. */
  text: string
  weight: number
  /** Written in a way of its own, `((tag))`, `[tag]` or a group `(a, b:1.2)`: it is shown as written. */
  raw: boolean
  group: boolean
}

/** Whether the first character opens a bracket that closes at the last one. */
function wrapped(text: string): boolean {
  if (text[0] !== '(' && text[0] !== '[') return false
  const open: { char: string; at: number }[] = []
  for (let at = 0; at < text.length; at++) {
    const char = text[at]
    if (char === '\\') at++
    else if ('([{'.includes(char)) open.push({ char, at })
    else if (char in PAIRS) {
      const partner = open.map((entry) => entry.char).lastIndexOf(PAIRS[char])
      if (partner < 0) continue
      if (open[partner].at === 0) return at === text.length - 1
      open.length = partner
    }
  }
  return false
}

export function readTag(tag: string): WeightedTag {
  let text = tag.trim()
  let weight = 1
  let levels = 0
  let own = true
  while (wrapped(text) && text.slice(1, -1).trim()) {
    const round = text[0] === '('
    const inner = text.slice(1, -1).trim()
    const [, name, number] = (round && /^(.*[^\s:])\s*:\s*([\d.]+)$/s.exec(inner)) || [inner, inner, '']
    if (round) weight *= number && Number.isFinite(Number(number)) ? Number(number) : PLAIN_BRACKETS
    own = own && !!number
    levels++
    text = name.trim()
    if (splitWords(text).length > 1) return { text, weight: tidy(weight), raw: true, group: true }
  }
  return { text, weight: tidy(weight), raw: levels > 1 || !own, group: false }
}

const tidy = (weight: number) => Math.round(weight * 100) / 100

/** A weight in the range, with at most two decimals. */
export const clampWeight = (weight: number): number => tidy(Math.min(TAG_WEIGHT.max, Math.max(TAG_WEIGHT.min, weight)))

/** The tag with another weight. A group stays one group, also at weight 1: without its brackets it would fall apart. */
export function withWeight(tag: string, weight: number): string {
  const { text, group } = readTag(tag)
  const next = clampWeight(weight)
  return next === 1 && !group ? text : `(${text}:${next})`
}

/** What every spelling of a tag has in common, whatever its weight; a group gives the key of each member. */
export function tagKeys(tag: string): string[] {
  const { text, group } = readTag(tag)
  if (group) return splitWords(text).flatMap(tagKeys)
  return [text.replace(/\\([()])/g, '$1').replace(/[\s_]+/g, '_').toLowerCase()]
}

/** Whether the tags hold this tag (every member of a group) in any weight. */
export function hasTag(tags: readonly string[], tag: string): boolean {
  const known = new Set(tags.flatMap(tagKeys))
  return tagKeys(tag).every((key) => known.has(key))
}
