/**
 * Display helpers of the live template preview (Settings > Downloads > Where
 * files go). The real values come from the manager (POST template-preview),
 * which uses the same functions as a download; these helpers only split a
 * filled template into highlighted parts and, for an empty library, fill one
 * fixed example that is clearly marked as an example.
 */

import type { TemplatePreviewEntry } from '@/api/endpoints'
import { FILENAME_TEMPLATE_PLACEHOLDERS, PATH_TEMPLATE_PLACEHOLDERS } from '@/utils/settingsModel'

export const EXAMPLE_VALUES: Record<string, string> = {
  base_model: 'Illustrious',
  author: 'example_author',
  first_tag: 'character',
  model_name: 'Example LoRA',
  version_name: 'v1.0',
  hash_short: 'a1b2c3d4e5',
  original_name: 'example_lora_v1',
}

export interface TemplatePart {
  text: string
  /** The placeholder that produced this part; absent for literal text. */
  placeholder?: string
}

const PLACEHOLDER = /\{([^{}]*)\}/g

/** The template as literal text and filled placeholders, or null when it does not rebuild `filled` exactly. */
export function templateParts(template: string, values: Record<string, string>, filled: string): TemplatePart[] | null {
  const parts: TemplatePart[] = []
  let cursor = 0
  for (const match of template.matchAll(PLACEHOLDER)) {
    if (match.index > cursor) parts.push({ text: template.slice(cursor, match.index) })
    parts.push({ text: values[match[1]] ?? '', placeholder: match[1] })
    cursor = match.index + match[0].length
  }
  if (cursor < template.length) parts.push({ text: template.slice(cursor) })
  return parts.map((part) => part.text).join('') === filled ? parts.filter((part) => part.text) : null
}

/** Placeholders the template uses that do not exist at all (as opposed to being empty for one model). */
export function unknownPlaceholders(template: string, filename: boolean): string[] {
  const known = filename ? FILENAME_TEMPLATE_PLACEHOLDERS : PATH_TEMPLATE_PLACEHOLDERS
  return [...template.matchAll(PLACEHOLDER)].map((match) => match[1]).filter((name) => !known.includes(name))
}

function fill(template: string, filename: boolean): { text: string | null; unfilled: string[] } {
  const unfilled = unknownPlaceholders(template, filename)
  return { text: unfilled.length ? null : template.replace(PLACEHOLDER, (_all, name: string) => EXAMPLE_VALUES[name]), unfilled }
}

/** One preview line with the fixed example values (no models of this type in the library yet). */
export function exampleEntry(pathTemplate: string, filenameTemplate: string): TemplatePreviewEntry {
  const folder = fill(pathTemplate.trim(), false)
  const name = fill(filenameTemplate.trim(), true)
  return {
    model_name: EXAMPLE_VALUES.model_name,
    file_path: '',
    extension: '.safetensors',
    values: { ...EXAMPLE_VALUES },
    folder: pathTemplate.trim() ? folder.text : '',
    folder_unfilled: folder.unfilled,
    filename: filenameTemplate.trim() ? name.text : null,
    filename_unfilled: name.unfilled,
    cleaned: [],
  }
}
