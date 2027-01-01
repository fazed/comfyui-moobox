/**
 * The few public routes of ComfyUI that the Studio uses itself, as the canvas does: the model lists, the queue, the
 * state and the pictures of a job, and the socket that reports progress. Every other page talks to the manager's
 * routes only. A job is put in the queue only when the user pressed a button that says so, and only jobs the Studio
 * queued are cancelled.
 */

import { ApiError, plainFetch } from './http'
import { withMountPrefix } from '@/utils/basePath'
import { buildQuery } from '@/utils/query'
import type { StudioPrompt } from './studio'

const url = (path: string) => withMountPrefix(`/api/${path}`)

/** A picture of a job as ComfyUI names it. */
export interface ComfyImage {
  filename: string
  subfolder: string
  type: string
}

export type ComfyJobStatus = 'pending' | 'in_progress' | 'completed' | 'failed' | 'cancelled'

export interface ComfyJob {
  status: ComfyJobStatus
  images: ComfyImage[]
  /** Why it failed, '' otherwise. */
  error: string
}

/** What the socket reports about the jobs of this page. */
export type ComfyEvent =
  | { type: 'start'; job: string }
  | { type: 'progress'; job: string; value: number; max: number }
  | { type: 'images'; job: string; images: ComfyImage[] }
  | { type: 'done'; job: string }
  | { type: 'failed'; job: string; error: string }
  | { type: 'cancelled'; job: string }
  /** The queue changed: a job started, ended or was added, by this page or by another one. */
  | { type: 'queue' }
  | { type: 'closed' }

async function answer(path: string, init?: RequestInit): Promise<{ response: Response; payload: unknown }> {
  let response: Response
  try {
    response = await plainFetch(url(path), init)
  } catch (error) {
    throw new ApiError('ComfyUI is not reachable.', 0, error)
  }
  const text = await response.text()
  try {
    return { response, payload: text ? JSON.parse(text) : null }
  } catch {
    return { response, payload: text }
  }
}

const record = (value: unknown): Record<string, unknown> => (value && typeof value === 'object' ? (value as Record<string, unknown>) : {})
const post = (body: unknown): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** The pictures in the outputs of a job, node by node. */
export function outputImages(outputs: unknown): ComfyImage[] {
  return Object.values(record(outputs)).flatMap((output) => {
    const images = record(output).images
    return Array.isArray(images) ? images.filter((image): image is ComfyImage => typeof record(image).filename === 'string').map((image) => ({ filename: image.filename, subfolder: image.subfolder ?? '', type: image.type ?? 'temp' })) : []
  })
}

/** Why ComfyUI refused or stopped a workflow, in one sentence: the node it names first says most. */
export function comfyError(payload: unknown): string {
  const body = record(payload)
  const error = record(body.error)
  const nodes = Object.values(record(body.node_errors)).map(record)
  const first = record((nodes[0]?.errors as unknown[] | undefined)?.[0])
  const node = nodes[0]?.class_type
  const parts = [first.message, first.details].filter((part): part is string => typeof part === 'string' && !!part)
  if (parts.length) return `${typeof node === 'string' ? `${node}: ` : ''}${parts.join(': ')}`
  const message = [error.message ?? body.exception_message, error.details].filter((part): part is string => typeof part === 'string' && !!part)
  const failed = body.node_type
  return message.length ? `${typeof failed === 'string' ? `${failed}: ` : ''}${message.join(': ')}`.trim() : typeof body.error === 'string' ? body.error : ''
}

export const comfyApi = {
  /** Whether ComfyUI answers here: the manager's own test server has no queue. */
  async available(): Promise<boolean> {
    try {
      const { response, payload } = await answer('system_stats')
      return response.ok && !!record(payload).system
    } catch {
      return false
    }
  },
  /** The model files of a folder, by the names a loader node takes. */
  async models(folder: string): Promise<string[]> {
    const { response, payload } = await answer(`models/${encodeURIComponent(folder)}`)
    if (!response.ok || !Array.isArray(payload)) throw new ApiError(`ComfyUI did not list the folder ${folder}.`, response.status, payload)
    return payload.filter((name): name is string => typeof name === 'string')
  },
  /** Put a workflow in the queue; answers the id of the job. A refused workflow throws with ComfyUI's reason. */
  async queue(prompt: StudioPrompt['prompt'], clientId: string): Promise<string> {
    const { response, payload } = await answer('prompt', post({ prompt, client_id: clientId }))
    const id = record(payload).prompt_id
    if (!response.ok || typeof id !== 'string') throw new ApiError(comfyError(payload) || `ComfyUI refused the workflow (${response.status}).`, response.status, payload)
    return id
  },
  /** The state of a job; null when ComfyUI does not know it any more, as after a restart. */
  async job(id: string): Promise<ComfyJob | null> {
    const { response, payload } = await answer(`jobs/${encodeURIComponent(id)}`)
    if (response.status === 404) return null
    const body = record(payload)
    if (!response.ok || typeof body.status !== 'string') throw new ApiError(`ComfyUI did not answer for the job (${response.status}).`, response.status, payload)
    return { status: body.status as ComfyJobStatus, images: outputImages(body.outputs), error: comfyError(body.execution_error) }
  },
  /** Cancel a job of this page, waiting or running. */
  async cancel(id: string): Promise<void> {
    await answer(`jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' })
  },
  async image(image: ComfyImage): Promise<Blob> {
    let response: Response
    try {
      response = await plainFetch(url('view') + buildQuery({ filename: image.filename, subfolder: image.subfolder, type: image.type }))
    } catch (error) {
      throw new ApiError('ComfyUI is not reachable.', 0, error)
    }
    if (!response.ok) throw new ApiError(`ComfyUI no longer has the picture ${image.filename}.`, response.status)
    return response.blob()
  },
}

/** What a message of ComfyUI's socket says about a job or about the queue, null for the rest. */
export function comfyEvent(message: unknown): ComfyEvent | null {
  const { type, data } = record(message) as { type?: unknown; data?: unknown }
  const body = record(data)
  const job = body.prompt_id
  if (type === 'status') return { type: 'queue' }
  if (typeof type !== 'string' || typeof job !== 'string') return null
  if (type === 'execution_start') return { type: 'start', job }
  if (type === 'progress' && typeof body.value === 'number' && typeof body.max === 'number') return { type: 'progress', job, value: body.value, max: body.max }
  if (type === 'executed') {
    const images = outputImages({ node: body.output })
    return images.length ? { type: 'images', job, images } : null
  }
  if (type === 'execution_success') return { type: 'done', job }
  if (type === 'execution_interrupted') return { type: 'cancelled', job }
  if (type === 'execution_error') return { type: 'failed', job, error: comfyError(body) }
  return null
}

/**
 * Listen to ComfyUI for the jobs queued with `clientId`. Answers the function that stops listening. `closed` is
 * reported when the connection ends by itself; the caller asks for the state of its jobs then.
 */
export function comfySocket(clientId: string, report: (event: ComfyEvent) => void): () => void {
  const address = new URL(withMountPrefix('/ws') + buildQuery({ clientId }), window.location.href)
  address.protocol = address.protocol === 'https:' ? 'wss:' : 'ws:'
  const socket = new WebSocket(address)
  let stopped = false
  socket.addEventListener('message', (message) => {
    if (typeof message.data !== 'string') return
    try {
      const event = comfyEvent(JSON.parse(message.data))
      if (event) report(event)
    } catch {
      // Not JSON: a preview picture or a message of another extension.
    }
  })
  socket.addEventListener('close', () => stopped || report({ type: 'closed' }))
  return () => {
    stopped = true
    socket.close()
  }
}
