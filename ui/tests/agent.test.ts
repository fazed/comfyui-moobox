/**
 * Agent skills (Phase 10 item 11): which models can be enriched, the menu entries, the run (start, status
 * polling into an activity job, cancel, completion, error, 409 attach, no LLM) and the dialog states. Every backend call
 * goes to a mocked fetch: no LLM provider is ever contacted.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import type { ModelItem } from '@/api/types'
import AgentDialog from '@/components/AgentDialog.vue'
import { useActivity } from '@/composables/useActivity'
import { AGENT_POLL_MS, agentRunning, agentVersion, ENRICH_SKILL, llmConfigured, loadAgentStatus, useAgent } from '@/composables/useAgent'
import { useToasts } from '@/composables/useFeedback'
import { enrichmentState } from '@/utils/modelSources'
import { itemMenu, runItemMenuAction, runSelectionMenuAction, selectionMenu, type ItemMenuDeps, type SelectionMenuDeps } from '@/utils/menuItems'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const item = (extra: Partial<ModelItem> = {}): ModelItem => ({ model_name: 'A', file_name: 'a', file_path: 'D:/loras/a.safetensors', folder: '', preview_url: '', base_model: 'SDXL', ...extra })
const linked = (extra: Partial<ModelItem> = {}) => item({ source_url: 'https://huggingface.co/u/r', source_platform: 'huggingface', ...extra })
const jobs = () => useActivity().entries.value.filter((entry) => entry.id.startsWith('job-'))
const status = (extra: Record<string, unknown> = {}) => ({
  running: false, skill: ENRICH_SKILL, status: 'idle', processed: 0, total: 0, success: 0, skipped: 0, current_path: '', summary: '', error: '', errors: [], updated_paths: [], llm_configured: true, ...extra,
})

describe('enrichmentState', () => {
  it('needs a linked source whose page the agent reads', () => {
    expect(enrichmentState(item())).toEqual({ state: 'noSource' })
    expect(enrichmentState(linked())).toEqual({ state: 'ok' })
    expect(enrichmentState(item({ hf_url: 'https://huggingface.co/u/r' }))).toEqual({ state: 'ok' })
    expect(enrichmentState(item({ source_url: 'https://modelscope.cn/models/u/r', source_platform: 'modelscope' }))).toEqual({ state: 'ok' })
    expect(enrichmentState(item({ source_url: 'https://tensor.art/models/1', source_platform: 'tensorart' }))).toEqual({ state: 'unsupported', label: 'TensorArt' })
    expect(enrichmentState(item({ source_url: 'https://example.org/x', source_platform: 'other' }))).toEqual({ state: 'noSource' })
  })
})

describe('agent menu entries', () => {
  const ctx = { canSend: false, isLora: false, civitaiHost: 'civitai.com' }
  const entry = (model: ModelItem, enrich = true) => itemMenu(model, { ...ctx, enrich }).find((candidate) => candidate.action === 'enrich')

  it('is only in the menu of libraries that ask for it', () => {
    expect(entry(linked(), false)).toBeUndefined()
    expect(entry(linked())).toMatchObject({ label: 'Enrich metadata (AI)…', disabled: false })
  })

  it('is disabled with the reason for an unlinked model or a site the agent cannot read', () => {
    expect(entry(item())).toMatchObject({ disabled: true, title: expect.stringContaining('Link this model to a model source first') })
    expect(entry(item({ source_url: 'https://tensor.art/models/1', source_platform: 'tensorart' }))).toMatchObject({ disabled: true, title: expect.stringContaining('TensorArt') })
  })

  it('the selection menu has it on request and the dispatchers call the handler', () => {
    expect(selectionMenu(2, { canSend: false }).some((candidate) => candidate.action === 'enrich')).toBe(false)
    expect(selectionMenu(2, { canSend: false, enrich: true }).find((candidate) => candidate.action === 'enrich')).toMatchObject({ disabled: false })
    const one = vi.fn()
    runItemMenuAction('enrich', linked(), { enrich: one } as unknown as ItemMenuDeps)
    expect(one).toHaveBeenCalledOnce()
    const many = vi.fn()
    runSelectionMenuAction('enrich', [linked()], { enrich: many } as unknown as SelectionMenuDeps)
    expect(many).toHaveBeenCalledOnce()
  })
})

describe('agent run', () => {
  const fetchMock = vi.fn()
  const toasts = useToasts()
  const answers = (...queue: Response[]) => {
    let index = 0
    fetchMock.mockImplementation(() => Promise.resolve(queue[Math.min(index++, queue.length - 1)].clone()))
  }
  const calls = () => (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => `${init?.method ?? 'GET'} ${url}`)
  const tick = (ms = AGENT_POLL_MS) => vi.advanceTimersByTimeAsync(ms)

  beforeEach(() => {
    vi.useFakeTimers()
    fetchMock.mockReset()
    toasts.toasts.value = []
    llmConfigured.value = null
    setFetch(fetchMock)
  })
  afterEach(() => {
    vi.useRealTimers()
    setFetch(null)
  })

  it('starts the skill with the paths, follows the status into one job and ends done with a reload signal', async () => {
    answers(
      json({ status: 'started', skill: ENRICH_SKILL, model_count: 2 }),
      json(status({ running: true, status: 'processing', processed: 1, total: 2, current_path: 'D:/loras/a.safetensors' })),
      json(status({ status: 'completed', processed: 2, total: 2, success: 1, skipped: 1, updated_paths: ['D:/loras/a.safetensors'], summary: 'x' })),
    )
    const before = agentVersion.value
    await expect(useAgent().enrich([linked(), linked({ file_path: 'D:/loras/b.safetensors' })])).resolves.toBe(true)
    expect(calls()[0]).toBe(`POST /api/lm/agent/execute/${ENRICH_SKILL}`)
    expect(JSON.parse(String((fetchMock.mock.calls[0] as [string, RequestInit])[1].body))).toEqual({ model_paths: ['D:/loras/a.safetensors', 'D:/loras/b.safetensors'] })
    expect(agentRunning.value).toBe(true)
    await tick(0)
    expect(jobs()[0].detail).toContain('1 / 2')
    expect(jobs()[0].detail).toContain('a.safetensors')
    expect(jobs()[0].percent).toBe(50)
    expect(jobs()[0].cancel).toBeTypeOf('function')
    await tick()
    expect(agentRunning.value).toBe(false)
    expect(jobs()[0]).toMatchObject({ status: 'done', detail: 'Enrichment finished: 1 updated, 1 skipped, 0 failed.' })
    expect(agentVersion.value).toBe(before + 1)
    expect(toasts.toasts.value.at(-1)!.message).toContain('1 updated')
  })

  it('the job Cancel asks the backend to stop the run', async () => {
    answers(
      json({ status: 'started' }),
      json(status({ running: true, status: 'processing', processed: 0, total: 3 })),
      json({}),
      json(status({ status: 'completed', processed: 1, total: 3, success: 1, updated_paths: ['D:/loras/a.safetensors'] })),
    )
    await useAgent().enrich([linked()])
    await tick(0)
    jobs()[0].cancel!()
    await flushPromises()
    expect(calls()).toContain('POST /api/lm/agent/cancel')
    const post = (fetchMock.mock.calls as [string, RequestInit][]).find(([url]) => url.endsWith('agent/cancel'))!
    expect(JSON.parse(String(post[1].body))).toEqual({})
    expect((post[1].headers as Record<string, string>)['X-LM-Client']).toBe('lm-ui')
    await tick()
    expect(agentRunning.value).toBe(false)
    expect(jobs()[0].status).toBe('done')
  })

  it('a finished run that changed nothing does not ask for a reload', async () => {
    answers(json({ status: 'started' }), json(status({ status: 'completed', processed: 1, total: 1, skipped: 1 })))
    const before = agentVersion.value
    await useAgent().enrich([linked()])
    await tick(0)
    expect(agentRunning.value).toBe(false)
    expect(agentVersion.value).toBe(before)
  })

  it('failures in the completed run are a warning with the first one', async () => {
    answers(json({ status: 'started' }), json(status({ status: 'completed', processed: 1, total: 1, success: 0, errors: ['D:/a: boom'] })))
    await useAgent().enrich([linked()])
    await tick(0)
    expect(jobs()[0].status).toBe('failed')
    expect(toasts.toasts.value.at(-1)!.message).toContain('D:/a: boom')
  })

  it('an error status ends the job as failed with the message', async () => {
    answers(json({ status: 'started' }), json(status({ status: 'error', error: 'LLM provider is not configured' })))
    await useAgent().enrich([linked()])
    await tick(0)
    expect(agentRunning.value).toBe(false)
    expect(jobs()[0].status).toBe('failed')
    expect(toasts.toasts.value.at(-1)!.message).toContain('LLM provider is not configured')
  })

  it('409 attaches to the run that is going on', async () => {
    answers(json({ error: 'A skill run is already in progress' }, 409), json(status({ running: true, status: 'processing', processed: 3, total: 9 })), json(status({ status: 'completed', total: 9, processed: 9 })))
    await expect(useAgent().enrich([linked()])).resolves.toBe(true)
    expect(toasts.toasts.value.at(-2)!.message).toContain('already in progress')
    expect(toasts.toasts.value.at(-1)!.progress).toBeDefined()
    await tick(0)
    expect(jobs()[0].detail).toContain('3 / 9')
    await tick()
    expect(agentRunning.value).toBe(false)
  })

  it('400 (no LLM) starts nothing and remembers that no LLM is configured', async () => {
    answers(json({ error: 'LLM provider is not configured.' }, 400))
    await expect(useAgent().enrich([linked()])).resolves.toBe(false)
    expect(agentRunning.value).toBe(false)
    expect(llmConfigured.value).toBe(false)
    expect(toasts.toasts.value.at(-1)!.message).toContain('could not start')
  })

  it('five failed status reads in a row end the job as failed', async () => {
    fetchMock.mockImplementationOnce(() => Promise.resolve(json({ status: 'started' })))
    fetchMock.mockImplementation(() => Promise.resolve(json({ error: 'down' }, 500)))
    await useAgent().enrich([linked()])
    await tick(0)
    for (let i = 0; i < 5; i += 1) await tick()
    expect(agentRunning.value).toBe(false)
    expect(jobs()[0].status).toBe('failed')
  })

  it('loadAgentStatus remembers the LLM state and attaches to a running run', async () => {
    answers(json(status({ running: true, status: 'processing', processed: 1, total: 4, llm_configured: false })), json(status({ status: 'completed', total: 4, processed: 4 })))
    await loadAgentStatus()
    expect(llmConfigured.value).toBe(false)
    expect(agentRunning.value).toBe(true)
    await tick(0)
    await tick()
    expect(agentRunning.value).toBe(false)
  })

  it('loadAgentStatus on an idle backend only reads', async () => {
    answers(json(status()))
    await loadAgentStatus()
    expect(llmConfigured.value).toBe(true)
    expect(agentRunning.value).toBe(false)
    expect(calls()).toEqual(['GET /api/lm/agent/status'])
  })
})

describe('AgentDialog', () => {
  const fetchMock = vi.fn()
  const stubs = { RouterLink: { props: ['to'], template: '<a :href="to" data-testid="settings-link"><slot /></a>' } }
  beforeEach(() => {
    fetchMock.mockReset()
    llmConfigured.value = null
    agentRunning.value = false
    setFetch(fetchMock)
  })
  afterEach(() => setFetch(null))
  const open = async (items: ModelItem[], llm: boolean) => {
    fetchMock.mockImplementation(() => Promise.resolve(json(status({ llm_configured: llm }))))
    const wrapper = mount(AgentDialog, { props: { items }, attachTo: document.body, global: { stubs } })
    await flushPromises()
    return wrapper
  }

  it('without an LLM it points to the AI settings and offers no run', async () => {
    const wrapper = await open([linked()], false)
    expect(document.body.querySelector('[data-testid="agent-no-llm"]')!.textContent).toContain('No AI provider is set up')
    expect(document.body.querySelector('[data-testid="settings-link"]')!.getAttribute('href')).toBe('/settings/integrations')
    expect(wrapper.emitted('confirm')).toBeUndefined()
    expect([...document.body.querySelectorAll('button')].some((button) => button.textContent?.includes('Enrich'))).toBe(false)
    wrapper.unmount()
  })

  it('with an LLM it names the scope, the skipped models and the privacy note, and confirms only the linked ones', async () => {
    const wrapper = await open([linked(), linked({ file_path: 'D:/loras/b.safetensors' }), item({ file_path: 'D:/loras/c.safetensors' })], true)
    expect(document.body.querySelector('[data-testid="agent-scope"]')!.textContent).toContain('2 models')
    expect(document.body.querySelector('[data-testid="agent-skipped"]')!.textContent).toContain('1 selected models')
    expect(document.body.textContent).toContain('sent to the configured AI provider')
    const run = [...document.body.querySelectorAll('button')].find((button) => button.textContent?.includes('Enrich 2 models')) as HTMLButtonElement
    run.click()
    expect((wrapper.emitted('confirm')![0][0] as ModelItem[]).map((entry) => entry.file_path)).toEqual(['D:/loras/a.safetensors', 'D:/loras/b.safetensors'])
    wrapper.unmount()
  })

  it('nothing linked: the reason, no run button', async () => {
    const wrapper = await open([item()], true)
    expect(document.body.querySelector('[data-testid="agent-none"]')!.textContent).toContain('Link this model to a model source first')
    expect([...document.body.querySelectorAll('button')].some((button) => button.textContent?.includes('Enrich'))).toBe(false)
    wrapper.unmount()
  })

  it('a run in progress disables the button and says so', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json(status({ running: true, status: 'processing', total: 3, llm_configured: true }))))
    const wrapper = mount(AgentDialog, { props: { items: [linked()] }, attachTo: document.body, global: { stubs } })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="agent-busy"]')).not.toBeNull()
    wrapper.unmount()
  })
})
