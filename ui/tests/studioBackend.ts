/**
 * Test helper: the Studio routes of the manager with one stored design, the few routes of ComfyUI the Studio uses (a
 * queue whose jobs the test ends by hand) and ComfyUI's socket, with the character routes a saved sheet needs.
 */
import { vi } from 'vitest'
import type { Character } from '@/api/characters'
import type { ComfyJob } from '@/api/comfy'
import { setFetch } from '@/api/http'
import type { StudioDesign, StudioEngines, StudioPicture, StudioStyle } from '@/api/studio'
import { character, json } from './characterBackend'

export const DESIGN = 'd'.repeat(32)
export const sha = (index: number) => index.toString(16).padStart(64, '0')

export const ENGINES: StudioEngines = {
  families: [
    { id: 'sdxl', label: 'SDXL', task: 'draft', models: { model: 'checkpoints' }, settings: { steps: 26, cfg: 5, sampler: 'euler_ancestral', scheduler: 'normal', width: 832, height: 1216 }, positive: 'best quality', negative: 'worst quality' },
    { id: 'qwen_edit', label: 'Edit', task: 'edit', models: { model: 'diffusion_models', text_encoder: 'text_encoders', vae: 'vae' }, settings: { steps: 10, cfg: 3, shift: 3.1, sampler: 'euler', scheduler: 'simple', width: 832, height: 1216 }, positive: '', negative: '' },
  ],
  views: ['front', 'threequarter', 'side', 'back'].map((id) => ({ id, label: id, size: 'body' })).concat(['face', 'smile', 'laugh', 'angry', 'sad', 'surprised'].map((id) => ({ id, label: id, size: 'face' }))),
  sizes: { body: [832, 1216], face: [1024, 1024], scene: [1216, 832] },
  limits: { loras: 8, references: 3 },
  samplers: ['euler', 'euler_ancestral', 'dpmpp_2m'],
  schedulers: ['normal', 'simple', 'karras', 'bong_tangent'],
}

export const style = (id: string, family: string, name = id): StudioStyle => ({
  id, name, family, models: family === 'sdxl' ? { model: 'style.safetensors' } : { model: 'edit.safetensors', text_encoder: 'encoder.safetensors', vae: 'vae.safetensors' }, loras: [], positive: '', negative: '',
  steps: 10, cfg: 3, sampler: 'euler', scheduler: 'simple', width: 832, height: 1216, created: 1, modified: 1,
})

export const picture = (index: number, kind: StudioPicture['kind'] = 'draft', note: Record<string, unknown> = {}): StudioPicture => ({ id: sha(index), kind, width: 832, height: 1216, size: 1000, created: index, note })

interface Call {
  path: string
  method: string
  body: Record<string, unknown> | null
  form: FormData | null
}

/** One connection to ComfyUI's socket as the page opened it. */
export class FakeSocket {
  static all: FakeSocket[] = []
  closed = false
  private listeners: Record<string, ((event: { data?: unknown }) => void)[]> = {}
  constructor(public url: string | URL) {
    FakeSocket.all.push(this)
  }
  addEventListener(type: string, listener: (event: { data?: unknown }) => void): void {
    ;(this.listeners[type] ??= []).push(listener)
  }
  close(): void {
    this.closed = true
  }
  /** A message of ComfyUI. */
  say(type: string, data: Record<string, unknown>): void {
    for (const listener of this.listeners.message ?? []) listener({ data: JSON.stringify({ type, data }) })
  }
  /** ComfyUI went away. */
  drop(): void {
    this.closed = true
    for (const listener of this.listeners.close ?? []) listener({})
  }
  static get open(): FakeSocket[] {
    return FakeSocket.all.filter((socket) => !socket.closed)
  }
}

export interface StudioBackend {
  stored: StudioDesign<unknown>
  styles: StudioStyle[]
  /** False: the manager's own test server, without ComfyUI. */
  comfy: boolean
  /** The queue of ComfyUI by job id; a job that is not in it is unknown (404). */
  jobs: Record<string, ComfyJob>
  /** Each queued job, with the sockets that were open when it came in: ComfyUI tells only those that it started. */
  queued: { prompt: Record<string, unknown>; client: string; listening: number }[]
  cancelled: string[]
  character: Character
  calls: Call[]
  posts: (action: string) => Record<string, unknown>[]
  forms: (action: string) => FormData[]
  intercept: ((call: Call) => Response | void | Promise<Response | void>) | null
  changeElsewhere: () => void
}

/** A picture file as an answer. Its blob is one of the page (jsdom), which a form takes; the blob of a real Response is not. */
const file = (text: string) => ({ ok: true, status: 200, headers: new Headers({ 'Content-Type': 'image/png' }), blob: async () => new Blob([text], { type: 'image/png' }) }) as unknown as Response

/** The text of a file of a form. */
export const textOf = (blob: Blob): Promise<string> =>
  new Promise((resolve) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.readAsText(blob)
  })

const fail = (code: string, status: number, error = code) => json({ success: false, error, code }, status)

export function installStudio(overrides: Partial<StudioDesign<unknown>> = {}): StudioBackend {
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
  const backend: StudioBackend = {
    stored: { id: DESIGN, name: 'Mira', revision: 1, created: 1, modified: 1, character: '', picked: '', state: {}, pictures: [], size: 0, ...overrides },
    styles: [style('s1', 'sdxl', 'Ink'), style('e1', 'qwen_edit', 'Edit')],
    comfy: true,
    jobs: {},
    queued: [],
    cancelled: [],
    character: character({ id: '', images: [] }),
    calls: [],
    posts: (action) => backend.calls.filter((call) => call.method === 'POST' && call.path.endsWith(action) && call.body).map((call) => call.body!),
    forms: (action) => backend.calls.filter((call) => call.path.endsWith(action) && call.form).map((call) => call.form!),
    intercept: null,
    changeElsewhere: () => (backend.stored = { ...backend.stored, revision: backend.stored.revision + 1 }),
  }
  let pictures = 100
  const contents = new Map<string, string>()
  let outfits = 0
  const design = () => json({ success: true, design: backend.stored })
  const saved = () => json({ success: true, character: backend.character })
  setFetch(async (input, init) => {
    const address = new URL(String(input), 'http://x')
    const manager = address.pathname.includes('/api/lm/')
    const path = address.pathname.replace(manager ? /^.*\/api\/lm\// : /^.*\/api\//, manager ? '' : 'comfy/')
    const form = init?.body instanceof FormData ? init.body : null
    const body = init?.body && !form ? JSON.parse(String(init.body)) : null
    const call: Call = { path, method: init?.method ?? 'GET', body, form }
    backend.calls.push(call)
    const answer = await backend.intercept?.(call)
    if (answer) return answer

    // ComfyUI
    if (path === 'comfy/system_stats') return backend.comfy ? json({ system: { os: 'test' } }) : json({}, 404)
    if (path === 'comfy/prompt') {
      const id = `job${backend.queued.length + 1}`
      backend.queued.push({ prompt: body.prompt, client: body.client_id, listening: FakeSocket.open.length })
      backend.jobs[id] = { status: 'pending', images: [], error: '' }
      return json({ prompt_id: id })
    }
    if (path.startsWith('comfy/jobs/') && path.endsWith('/cancel')) return (backend.cancelled.push(path.split('/')[2]), json({}))
    if (path.startsWith('comfy/jobs/')) {
      const job = backend.jobs[path.split('/')[2]]
      return job ? json({ status: job.status, outputs: { output: { images: job.images } }, execution_error: job.error ? { exception_message: job.error } : null }) : json({}, 404)
    }
    if (path === 'comfy/view') return file(`picture ${address.searchParams.get('filename')}`)
    if (path.startsWith('comfy/models/')) return json([`${path.split('/')[2]}.safetensors`])

    // The manager
    if (path === 'settings') return json({ success: true, settings: {} })
    if (path === 'studio/engines') return json({ success: true, ...ENGINES })
    if (path === 'studio/styles' && call.method === 'GET') return json({ success: true, styles: backend.styles })
    if (path === 'studio/prompt' || path === 'studio/open') {
      if (body.look.base === 'nude' && /child/.test(body.look.face)) return fail('nude_base_refused', 400, 'A character whose texts name someone who is no adult is not drawn nude.')
      return json({ success: true, sent: true, prompt: { task: { class_type: 'Task', inputs: body } }, text: `text of ${body.task.kind}${body.task.view ? ` ${body.task.view}` : ''}`, negative: '', width: 832, height: 1216 })
    }
    if (path === 'studio/designs' && call.method === 'POST') {
      backend.stored = { ...backend.stored, id: 'e'.repeat(32), revision: 1, pictures: [], picked: '', ...body }
      return design()
    }
    if (path === 'characters/build') return fail('not_found', 404)
    if (path === 'characters' && call.method === 'POST') {
      backend.character = character({ loras: [], tags: [], default_outfit: '', images: [], ...body, outfits: (body.outfits ?? []).map((outfit: object) => ({ id: `outfit${++outfits}`, palette: {}, ...outfit })), id: 'c'.repeat(32), revision: 1 })
      return saved()
    }
    if (path.startsWith('characters/')) {
      const [, id, action] = path.split('/')
      if (id !== backend.character.id) return fail('not_found', 404)
      if (!action) return saved()
      const revision = form ? Number(form.get('revision')) : body?.revision
      if (revision !== backend.character.revision) return fail('revision_conflict', 409)
      if (action === 'images') {
        const text = await textOf(form!.get('files') as File)
        // A picture of the design keeps its id; a sheet that was put together is one the design knows by now.
        const id = text.startsWith('picture of ') ? text.slice(11) : contents.get(text)!
        backend.character = { ...backend.character, revision: revision + 1, images: [...backend.character.images, { id, role: 'other', outfit: String(form!.get('outfit')), nsfw_level: 0, width: 1, height: 1, size: 1 }] }
        return json({ success: true, character: backend.character, added: [id], errors: [] })
      }
      const change = { ...body }
      delete change.revision
      if (change.outfits) change.outfits = change.outfits.map((outfit: { id?: string }) => ({ palette: {}, ...outfit, id: outfit.id || `outfit${++outfits}` }))
      backend.character = { ...backend.character, ...change, revision: revision + 1 }
      return saved()
    }
    const [, , id, action, last] = path.split('/')
    if (!path.startsWith('studio/designs/') || id !== backend.stored.id) return fail('not_found', 404)
    if (!action) return design()
    if (action === 'update') {
      if (body.revision !== backend.stored.revision) return fail('revision_conflict', 409)
      const change = { ...body }
      delete change.revision
      backend.stored = { ...backend.stored, ...change, revision: backend.stored.revision + 1 }
      return design()
    }
    if (action === 'pictures' && call.method === 'POST' && last === 'delete') {
      const gone: string[] = body.ids
      backend.stored = { ...backend.stored, pictures: backend.stored.pictures.filter((entry) => !gone.includes(entry.id)), picked: gone.includes(backend.stored.picked) ? '' : backend.stored.picked }
      return json({ success: true, design: backend.stored, removed: gone })
    }
    if (action === 'pictures' && call.method === 'POST') {
      // The id of a picture is the hash of its file: the same file is the same picture, and it is answered as it is.
      const content = await textOf(form!.get('files') as File)
      const known = contents.get(content)
      if (known && backend.stored.pictures.some((entry) => entry.id === known)) return json({ success: true, design: backend.stored, picture: known })
      const added = picture(++pictures, form!.get('kind') as StudioPicture['kind'], JSON.parse(String(form!.get('note'))))
      contents.set(content, added.id)
      backend.stored = { ...backend.stored, pictures: [...backend.stored.pictures, added], size: backend.stored.size + added.size }
      return json({ success: true, design: backend.stored, picture: added.id })
    }
    if (action === 'pictures') return file(`picture of ${last}`)
    return fail('not_found', 404)
  })
  return backend
}
