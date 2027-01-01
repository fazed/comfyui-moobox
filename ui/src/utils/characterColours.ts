/**
 * The colours of a character (`palette` in api/characters.ts). The tags decide which swatches there are: `silver hair`
 * gives hair, `red scarf` a scarf. A swatch shows the colour the user set for its part, else the standard shade of its
 * colour word. Pure helpers, no DOM.
 */

import type { CharacterPalette } from '@/api/characters'

export interface Swatch {
  /** The key in the palette: what the colour belongs to, such as `hair` or `scarf`. */
  part: string
  /** The colour word in the tags, '' when they name none. */
  word: string
  /** The shown colour as `#rrggbb`, '' when there is neither a set colour nor a colour word. */
  colour: string
  /** The user set this colour; it does not follow the colour word. */
  set: boolean
}

/** Standard shade per colour word of the tags. */
const SHADES: Record<string, string> = {
  black: '#1f1f23', white: '#f4f4f1', grey: '#8e9299', gray: '#8e9299', silver: '#c3c8d0', red: '#c62f2f', blue: '#2f62c6', green: '#3c9a4b', yellow: '#e8cf3a',
  orange: '#e6812c', purple: '#7d46b8', pink: '#ef8fb5', brown: '#7a4f33', blonde: '#e6cf84', aqua: '#58c9d6', cyan: '#34c3dc', teal: '#2a8f8c', gold: '#d3a532',
  golden: '#d3a532', beige: '#d9c6a5', tan: '#c6916a', cream: '#f1e6c9', lavender: '#b6a2e0', violet: '#8a4fd0', magenta: '#cf3fa6', crimson: '#a81f35', maroon: '#6d1f2c',
  navy: '#1f2f5e', turquoise: '#33bdb0', lime: '#9fd63c', olive: '#74783a', platinum: '#e3e0d2', ginger: '#c4632b', auburn: '#8a3d26', burgundy: '#6e1f33',
  mustard: '#c99a2b', indigo: '#3f3a9c', peach: '#f2b896', ivory: '#f3eedd', khaki: '#b7a878', copper: '#b36a3d', bronze: '#9a6a3a', scarlet: '#d3301f', amber: '#e0a030',
  emerald: '#2c9f6b', mint: '#9fdcbc', rose: '#e0718f', salmon: '#ee8f7c', coral: '#ee7a62', charcoal: '#3b3d42',
}
/** Words before a colour that make it lighter or darker. */
const TINTS: Record<string, number> = { light: 0.35, pale: 0.5, bright: 0.15, dark: -0.35, deep: -0.3 }
/** Skin has words of its own: a tag such as `dark skin` names no colour of the list above. */
const SKIN: Record<string, string> = { dark: '#7b4d33', pale: '#f6e4d8', fair: '#f2d5c0', light: '#f2d5c0', tan: '#c6916a', tanned: '#c6916a', brown: '#8d5a3c', black: '#4a3022' }
const HEX = /^#[0-9a-f]{6}$/

/** Every colour word with a shade, one spelling each, and the words for a skin tone: what the dice of the Studio roll from. */
export const COLOUR_WORDS: readonly string[] = Object.keys(SHADES).filter((word) => word !== 'gray' && word !== 'golden')
export const SKIN_WORDS: readonly string[] = ['pale', 'fair', 'tan', 'brown', 'dark']
/** The parts every character has, in this order, before the ones its tags name. */
export const BODY_PARTS = ['hair', 'eyes', 'skin'] as const

const channels = (hex: string) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16))
const toHex = (values: number[]) => `#${values.map((value) => Math.round(Math.min(255, Math.max(0, value))).toString(16).padStart(2, '0')).join('')}`

/** The colour moved towards white (amount above 0) or black (below 0). */
export function tinted(hex: string, amount: number): string {
  const target = amount > 0 ? 255 : 0
  return toHex(channels(hex).map((value) => value + (target - value) * Math.abs(amount)))
}

/** The standard shade of a colour word such as `red`, `light brown` or `dark blue`; '' when it is none. */
export function shadeOf(word: string): string {
  const parts = word.trim().toLowerCase().split(/\s+/)
  const tint = parts.length > 1 ? TINTS[parts[0]] : undefined
  const base = SHADES[(tint === undefined ? parts : parts.slice(1)).join(' ')]
  return base ? (tint === undefined ? base : tinted(base, tint)) : ''
}

/** A tag without its brackets, weight and underscores, in lower case. */
function plain(tag: string): string {
  return tag
    .replace(/\\[()]/g, '')
    .replace(/[()[\]{}]/g, '')
    .replace(/:\s*[\d.]+\s*$/, '')
    .replace(/_/g, ' ')
    .trim()
    .toLowerCase()
}

/** The tags of a prompt text, split at the commas and line ends. */
const tagsOf = (text: string) => text.split(/[,\n\r]/).map(plain).filter(Boolean)

/** `red scarf` and `long red scarf` → { word: 'red', part: 'scarf' }; null for a tag that names no colour of something. */
export function colourOf(tag: string): { word: string; part: string } | null {
  const words = plain(tag).split(/\s+/)
  if (words.length < 2) return words[0] === 'tan' || words[0] === 'tanned' ? { word: words[0], part: 'skin' } : null
  // `dark skin` and `dark-skinned female`: the word is no colour of the list, but it is one of the skin.
  if ((words.length === 2 && words[1] === 'skin') || words[0].endsWith('-skinned')) {
    const word = words[0].replace(/-skinned$/, '')
    return SKIN[word] || shadeOf(word) ? { word, part: 'skin' } : null
  }
  // The colour may follow other words: `short red hair` names the hair as `red hair` does.
  for (let at = 0; at < words.length - 1; at += 1) {
    const length = words[at] in TINTS && at + 2 < words.length && SHADES[words[at + 1]] ? 2 : SHADES[words[at]] ? 1 : 0
    if (length) return { word: words.slice(at, at + length).join(' '), part: words.slice(at + length).join(' ') }
  }
  return null
}

const shadeFor = (part: string, word: string) => (part === 'skin' && SKIN[word]) || shadeOf(word)

function swatch(part: string, word: string, palette: CharacterPalette): Swatch {
  const own = HEX.test(palette[part] ?? '') ? palette[part] : ''
  return { part, word, colour: own || shadeFor(part, word), set: !!own }
}

/** The first colour word the tags give each part, in the order the parts appear. */
function named(...texts: string[]): Map<string, string> {
  const found = new Map<string, string>()
  for (const tag of texts.flatMap(tagsOf)) {
    const colour = colourOf(tag)
    if (colour && !found.has(colour.part)) found.set(colour.part, colour.word)
  }
  return found
}

/** The swatches of the body: hair, eyes and skin always, then what the face and body tags name (fur, horns, a tail). */
export function bodySwatches(face: string, body: string, palette: CharacterPalette): Swatch[] {
  const found = named(face, body)
  return [...new Set([...BODY_PARTS, ...found.keys()])].map((part) => swatch(part, found.get(part) ?? '', palette))
}

/** The swatches of an outfit: one per part its tags name with a colour. */
export function outfitSwatches(tags: string, palette: CharacterPalette): Swatch[] {
  return [...named(tags)].map(([part, word]) => swatch(part, word, palette))
}

/** The palette with the colour of a part set, or forgotten (null) so that it follows its colour word again. */
export function withColour(palette: CharacterPalette, part: string, colour: string | null): CharacterPalette {
  const next = { ...palette }
  if (colour && HEX.test(colour.toLowerCase())) next[part] = colour.toLowerCase()
  else delete next[part]
  return next
}

/** Black or white, whichever reads better on the colour. */
export function inkOn(hex: string): string {
  const [red, green, blue] = channels(hex).map((value) => value / 255).map((value) => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.4 ? '#000000' : '#ffffff'
}

/** The colour word whose standard shade is nearest to a colour, such as `burgundy`: what an instruction to recolour a part says. */
export function wordFor(hex: string): string {
  if (!HEX.test(hex)) return ''
  const wanted = channels(hex)
  let best = ''
  let least = Infinity
  for (const [word, shade] of Object.entries(SHADES)) {
    const distance = channels(shade).reduce((sum, value, index) => sum + (value - wanted[index]) ** 2, 0)
    // `gray` and `golden` are second spellings of a word that stands earlier.
    if (distance < least) [best, least] = [word, distance]
  }
  return best
}

/**
 * The tags with the colour word of a part replaced, as written otherwise: `red scarf` becomes `mustard scarf` and
 * `(red scarf:1.2)` becomes `(mustard scarf:1.2)`. A part the tags do not name with a colour stays as it is.
 */
export function withColourWord(tags: string, part: string, word: string): string {
  return tags
    .split(/([,\n\r])/)
    .map((piece) => {
      const colour = /[,\n\r]/.test(piece) ? null : colourOf(piece)
      if (!colour || colour.part !== part || colour.word === word) return piece
      const spaced = piece.includes('_') ? colour.word.replace(/ /g, '_') : colour.word
      // The word itself, not the same letters inside another one: `tired red hair`.
      const at = piece.toLowerCase().search(new RegExp(`(?<![a-z])${spaced}(?![a-z])`))
      return at < 0 ? piece : piece.slice(0, at) + (piece.includes('_') ? word.replace(/ /g, '_') : word) + piece.slice(at + spaced.length)
    })
    .join('')
}
