/** Test helper: the character routes of the manager with one stored character, its revision rules and a hook per request. */
import type { Character, CharacterDraftResult, CharacterImage, CharacterSummary } from '@/api/characters'
import { setFetch } from '@/api/http'
import type { StackEntryDetail } from '@/api/stacks'
import { summaryOf } from '@/utils/characters'

export const ID = 'a'.repeat(32)
export const OUTFIT = 'aaaaaaaa'

export const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

export function lora(name: string, overrides: Partial<StackEntryDetail> = {}): StackEntryDetail {
  return {
    sha256: '', name, strength: 1, clip_strength: 1, active: true, missing: false, file_path: `D:/loras/${name}`, current_name: name,
    model_name: name.replace(/\.safetensors$/, ''), base_model: 'SDXL 1.0', preview_url: '', trigger_words: [], text_encoder: null, ...overrides,
  }
}

export const image = (id: string, overrides: Partial<CharacterImage> = {}): CharacterImage => ({ id, role: 'other', outfit: '', nsfw_level: 0, width: 800, height: 1200, size: 2048, ...overrides })

const join = (...parts: string[]) => parts.filter(Boolean).join(', ')

/** The text per outfit as the manager builds it (without its duplicate check). */
function withText(character: Character): Character {
  const text = (outfit?: Character['outfits'][number]) => ({
    tags: join(character.face, character.body, outfit?.tags ?? ''),
    face_tags: character.face,
    description: [character.description, outfit?.description].filter(Boolean).join(' '),
    negative: character.negative,
  })
  return { ...character, text: { '': text(), ...Object.fromEntries(character.outfits.map((outfit) => [outfit.id, text(outfit)])) } }
}

export function character(overrides: Partial<Character> = {}): Character {
  return withText({
    id: ID, name: 'Mira', revision: 3, created: 1, modified: 1, pinned: false, tags: ['oc'], notes: '', face: 'red hair', body: 'tall', description: '', negative: '', figure_words: '',
    proportions: { figure: '', measures: {} }, palette: {}, base: '', design: '', outfits: [{ id: OUTFIT, name: 'Armor', tags: 'silver armor', description: '', palette: {} }], default_outfit: OUTFIT,
    loras: [lora('a.safetensors')], images: [], cover: '', missing: 0, text: {}, words: { build_tags: '', build_text: '', base_tags: '', base_text: '' }, ...overrides,
  })
}

interface Call {
  path: string
  query: URLSearchParams
  method: string
  body: Record<string, unknown> | null
  form: FormData | null
}

export interface CharacterBackend {
  stored: Character
  others: CharacterSummary[]
  unreadable: string[]
  calls: Call[]
  posts: (action: string) => Record<string, unknown>[]
  draft: CharacterDraftResult
  /** What is left out of an import, and how many images an export skips. */
  importErrors: string[]
  skipped: number
  /** Runs before a request is answered; a Response it gives is the answer. */
  intercept: ((call: Call) => Response | void | Promise<Response | void>) | null
  /** What another browser does: changes the stored character and its revision. */
  changeElsewhere: (change: Partial<Character>) => void
}

const fail = (code: string, status: number) => json({ success: false, error: code, code }, status)

export function installCharacters(overrides: Partial<Character> = {}): CharacterBackend {
  const backend: CharacterBackend = {
    stored: character(overrides),
    others: [],
    unreadable: [],
    calls: [],
    posts: (action) => backend.calls.filter((call) => call.method === 'POST' && call.path.endsWith(action)).map((call) => call.body!),
    importErrors: [],
    skipped: 0,
    draft: {
      catalog: true,
      found: true,
      draft: { name: '', face: 'blue eyes', body: 'petite', outfit: 'red dress', description: 'A calm girl.', negative: '', loras: [], left_out: [{ tag: 'forest', section_label: 'Places' }] },
    },
    intercept: null,
    changeElsewhere: (change) => (backend.stored = withText({ ...backend.stored, ...change, revision: backend.stored.revision + 1 })),
  }
  let ids = 0
  const save = (change: Partial<Character>, marks = false) => {
    backend.stored = withText({ ...backend.stored, ...change, modified: backend.stored.modified + 1, revision: backend.stored.revision + Number(!marks) })
    return json({ success: true, character: backend.stored })
  }
  setFetch(async (input, init) => {
    const path = String(input).split('?')[0].replace(/^.*\/api\/lm\//, '')
    const form = init?.body instanceof FormData ? init.body : null
    const body = init?.body && !form ? JSON.parse(String(init.body)) : null
    const call: Call = { path, query: new URL(String(input), 'http://x').searchParams, method: init?.method ?? 'GET', body, form }
    backend.calls.push(call)
    const answer = await backend.intercept?.(call)
    if (answer) return answer
    if (path === 'settings') return json({ success: true, settings: {} })
    if (path === 'characters' && call.method === 'GET') return json({ success: true, characters: [...(backend.stored.id ? [summaryOf(backend.stored)] : []), ...backend.others], unreadable: backend.unreadable, folder: 'D:/characters' })
    if (path === 'characters') {
      const outfits = (body.outfits ?? []).map((outfit: object) => ({ id: `0000000${++ids}`, ...outfit }))
      backend.stored = character({ loras: [], tags: [], face: '', body: '', default_outfit: '', ...body, outfits, id: 'b'.repeat(32), revision: 1 })
      return json({ success: true, character: backend.stored })
    }
    if (path === 'previews') return new Response('picture', { headers: { 'Content-Type': 'image/png' } })
    if (path === 'characters/by-lora') return json({ success: true, characters: backend.stored.loras.some((entry) => entry.file_path === call.query.get('file_path')) ? [summaryOf(backend.stored)] : [] })
    if (path === 'characters/import') {
      backend.stored = character({ id: 'c'.repeat(32), name: 'Imported', revision: 1 })
      return json({ success: true, character: backend.stored, errors: backend.importErrors })
    }
    if (path === 'characters/draft' || path === 'characters/draft-image') return json({ success: true, ...backend.draft })
    if (path === 'undo-delete') return json({ success: true, restored: 1 })
    const [, id, action, image_, last] = path.split('/')
    if (!path.startsWith('characters/')) return json({ success: true, items: [], groups: [], totals: {}, queue: [], stacks: [] })
    if (id !== backend.stored.id) return fail('not_found', 404)
    if (!action) return json({ success: true, character: backend.stored })
    const revision = form ? Number(form.get('revision')) : body?.revision
    if (['update', 'images'].includes(action) && revision !== backend.stored.revision) return fail('revision_conflict', 409)
    if (action === 'update') {
      const change = { ...body }
      delete change.revision
      if (change.outfits) change.outfits = change.outfits.map((outfit: { id?: string }) => ({ ...outfit, id: outfit.id || `0000000${++ids}` }))
      if (change.loras) change.loras = change.loras.map((entry: StackEntryDetail) => lora(entry.name, entry))
      if (change.images) change.images = change.images.map((entry: CharacterImage) => ({ ...backend.stored.images.find((own) => own.id === entry.id), ...entry }))
      return save(change, Object.keys(change).every((key) => ['pinned', 'tags', 'notes', 'cover'].includes(key)))
    }
    if (action === 'add') {
      const added = body.file_paths.map((file: string) => file.split('/').pop())
      save({ loras: [...backend.stored.loras, ...added.map((name: string) => lora(name))] })
      return json({ success: true, character: backend.stored, added, skipped: [] })
    }
    if (action === 'export') {
      const headers = { 'Content-Type': 'application/zip', 'X-MooBox-Skipped': String(backend.skipped), 'Content-Disposition': `attachment; filename="Mir_ 100%.character.zip"; filename*=UTF-8''${encodeURIComponent('Mirá 100%.character.zip')}` }
      return new Response('PK', { headers })
    }
    if (action === 'syntax') return json({ success: true, code: '<lora:a:1:1>', skipped: [] })
    if (action === 'duplicate') {
      backend.stored = { ...backend.stored, id: 'c'.repeat(32), name: `${backend.stored.name} copy`, revision: 1 }
      return json({ success: true, character: backend.stored })
    }
    if (action === 'delete') return json({ success: true, batch_id: 'f'.repeat(32) })
    if (last === 'delete') return save({ images: backend.stored.images.filter((entry) => entry.id !== image_) })
    const file = form!.get('files') as File
    const added = image(`hash-${file.name}`, { role: (form!.get('role') ?? 'other') as CharacterImage['role'], outfit: String(form!.get('outfit')) })
    save({ images: [...backend.stored.images, added], cover: backend.stored.cover || added.id })
    return json({ success: true, character: backend.stored, errors: [], added: [added.id] })
  })
  return backend
}
