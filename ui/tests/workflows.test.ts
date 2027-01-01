/**
 * Workflows library (Phase 10 item 6): library config and gate, rail entry, the workflow menu per state,
 * the failure texts, copy / restore flows and the card actions. Every backend call goes to a mocked fetch.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, type PropType } from 'vue'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { setFetch } from '@/api/http'
import { workflowLibraryApi } from '@/api/endpoints'
import type { ModelItem } from '@/api/types'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useWorkflowLibrary, workflowFailureKind } from '@/composables/useWorkflowLibrary'
import { LIBRARIES } from '@/config/libraries'
import { enabledFeatureTabs } from '@/config/navigation'
import { routes } from '@/router'
import { clearBrowseView } from '@/utils/browse'
import { itemMenu, runItemMenuAction, type ItemMenuDeps } from '@/utils/menuItems'
import { t } from '@/i18n'

const FLOW: ModelItem = {
  model_name: 'Portrait flow',
  file_name: 'portrait',
  file_path: 'D:/wf/portrait.json',
  folder: '',
  preview_url: '',
  base_model: '',
  sub_type: 'workflow',
  workflow_format: 'ui',
  node_count: 42,
  node_classes: ['KSampler'],
  model_refs: ['a.safetensors'],
  tags: [],
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

interface Backend {
  calls: { url: string; method: string; body: unknown }[]
  /** Answers by URL part (first match wins); anything else gets the library defaults. */
  answers: Record<string, Response>
}

function installBackend(answers: Backend['answers'] = {}): Backend {
  const backend: Backend = { calls: [], answers }
  setFetch(async (input, init) => {
    const url = String(input)
    backend.calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined })
    for (const [part, answer] of Object.entries(backend.answers)) {
      if (url.includes(part)) return answer.clone()
    }
    if (url.includes('/settings')) return json({ success: true, settings: { enable_workflows: true } })
    if (url.includes('/workflows/roots')) return json({ success: true, roots: ['D:/wf'] })
    if (url.includes('/workflows/list')) return json({ items: [FLOW], total: 1, page: 1, total_pages: 1 })
    if (url.includes('/environment')) return json({ success: true, environment: { standalone: false } })
    if (url.includes('/init-status')) return json({ status: 'complete' })
    if (url.includes('unified-folder-tree')) return json({ tree: {} })
    if (url.includes('base-models')) return json({ base_models: [] })
    if (url.includes('top-tags')) return json({ tags: [] })
    if (url.includes('model-types')) return json({ model_types: [] })
    return json({ success: true, queue: [], groups: [], totals: {} })
  })
  return backend
}

beforeEach(() => {
  useAppSettings().settings.value = null
  useToasts().toasts.value.length = 0
  localStorage.clear()
})

afterEach(() => {
  setFetch(null)
  clearBrowseView()
  document.body.innerHTML = ''
})

describe('library config', () => {
  it('has no download, templates or LoRA send and sits behind enable_workflows', () => {
    expect(LIBRARIES.workflows).toMatchObject({ feature: 'enable_workflows', templates: null, download: false, workflow: true, sendToComfy: false, supportsUpdates: false })
    expect(LIBRARIES.workflows.defaultRoot({ workflow_path: 'D:/wf' })).toBe('D:/wf')
    expect(LIBRARIES.loras.workflow).toBeUndefined()
  })

  it('shows in the rail only while enabled, after Other models, and has a route', () => {
    expect(enabledFeatureTabs({ enable_workflows: false }).map((tab) => tab.to)).toEqual([])
    expect(enabledFeatureTabs({ enable_other_models: true, enable_workflows: true }).map((tab) => tab.to)).toEqual(['/other', '/workflows'])
    const route = routes.find((entry) => entry.name === 'workflows')!
    expect(route.path).toBe('/workflows')
    expect(route.props).toEqual({ prefix: 'workflows' })
  })
})

describe('workflow item menu', () => {
  const entries = (comfy: 'notOpen' | 'clean' | 'dirty', standalone = false) =>
    itemMenu(FLOW, { canSend: false, isLora: false, civitaiHost: 'civitai.com', workflow: { standalone, comfy } })
  const ids = (menu: ReturnType<typeof entries>) => menu.map((entry) => entry.action)

  it('lists the ComfyUI entries, then the shared ones without rename and template', () => {
    expect(ids(entries('notOpen'))).toEqual([
      'open', 'openComfy', 'updateComfy', 'copyWorkflow', 'restoreWorkflow', 'favorite',
      'move', 'preview', 'rating', 'refresh', 'relink', 'exclude', 'delete',
    ])
  })

  it('disables Update from ComfyUI with a reason until the workflow is open and edited', () => {
    const update = (comfy: 'notOpen' | 'clean' | 'dirty') => entries(comfy).find((entry) => entry.action === 'updateComfy')!
    expect(update('notOpen')).toMatchObject({ disabled: true, title: t('workflows.update.notOpen') })
    expect(update('clean')).toMatchObject({ disabled: true, title: t('workflows.update.clean') })
    expect(update('dirty').disabled).toBe(false)
    expect(update('dirty').title).toBeUndefined()
  })

  it('drops Open in ComfyUI and Update in standalone mode, keeps Copy and Restore', () => {
    expect(ids(entries('notOpen', true))).toEqual(expect.arrayContaining(['copyWorkflow', 'restoreWorkflow']))
    expect(ids(entries('dirty', true))).not.toContain('openComfy')
    expect(ids(entries('dirty', true))).not.toContain('updateComfy')
  })

  it('leaves the LoRA menu alone', () => {
    const lora = itemMenu(FLOW, { canSend: true, isLora: true, civitaiHost: 'civitai.com' }).map((entry) => entry.action)
    expect(lora).toContain('rename')
    expect(lora).not.toContain('openComfy')
  })

  it('dispatches the workflow entries to the workflow handlers', () => {
    const workflow = { open: vi.fn(), update: vi.fn(), copy: vi.fn(), restore: vi.fn() }
    const deps = { workflow } as unknown as ItemMenuDeps
    runItemMenuAction('openComfy', FLOW, deps)
    runItemMenuAction('updateComfy', FLOW, deps)
    runItemMenuAction('copyWorkflow', FLOW, deps)
    runItemMenuAction('restoreWorkflow', FLOW, deps)
    for (const handler of Object.values(workflow)) expect(handler).toHaveBeenCalledWith(FLOW)
  })
})

describe('useWorkflowLibrary', () => {
  const lastToast = () => useToasts().toasts.value.at(-1)

  it('reads standalone mode and the open tabs into the menu state', async () => {
    installBackend({
      '/environment': json({ environment: { standalone: true } }),
      'workflows/comfyui-state': json({ success: true, states: [{ client_id: 'c', file_path: FLOW.file_path, dirty: true }, { client_id: 'd', file_path: 'D:/wf/other.json', dirty: false }] }),
    })
    const lib = useWorkflowLibrary(() => undefined)
    expect(lib.menuState(FLOW)).toEqual({ standalone: false, comfy: 'notOpen' })
    await lib.loadEnvironment()
    await lib.refreshStates()
    expect(lib.menuState(FLOW)).toEqual({ standalone: true, comfy: 'dirty' })
    expect(lib.menuState({ ...FLOW, file_path: 'D:/wf/other.json' }).comfy).toBe('clean')
    expect(lib.menuState({ ...FLOW, file_path: 'D:/wf/none.json' }).comfy).toBe('notOpen')
  })

  it('maps each update failure kind to its own text', async () => {
    const cases: [string, string, string][] = [
      ['not_open', t('workflows.update.notOpen'), 'error'],
      ['timeout', t('workflows.update.timeout'), 'error'],
      ['no_changes', t('workflows.update.noChanges'), 'info'],
      ['cancelled', t('workflows.update.cancelled'), 'info'],
    ]
    for (const [kind, text, level] of cases) {
      installBackend({ 'update-from-comfy': json({ success: false, error: kind }, 400) })
      const changed = vi.fn()
      await useWorkflowLibrary(changed).update(FLOW)
      expect(lastToast()).toMatchObject({ message: text, kind: level })
      expect(changed).not.toHaveBeenCalled()
    }
  })

  it('reloads after a successful update', async () => {
    const backend = installBackend({ 'update-from-comfy': json({ success: true, sha256: 'abc' }) })
    const changed = vi.fn()
    await useWorkflowLibrary(changed).update(FLOW)
    expect(backend.calls[0]).toMatchObject({ method: 'POST', body: { file_path: FLOW.file_path } })
    expect(lastToast()).toMatchObject({ message: t('workflows.update.done'), kind: 'success' })
    expect(changed).toHaveBeenCalledOnce()
  })

  it('maps the open failures', async () => {
    installBackend({ 'send-to-comfy': json({ success: false, error: 'Standalone Mode Active' }, 400) })
    await useWorkflowLibrary(() => undefined).open(FLOW)
    expect(lastToast()?.message).toBe(t('workflows.open.standalone'))
    installBackend({ 'send-to-comfy': json({ success: false, error: 'not_a_workflow', message: 'x' }, 404) })
    await useWorkflowLibrary(() => undefined).open(FLOW)
    expect(lastToast()?.message).toBe(t('workflows.open.notAWorkflow'))
  })

  it('asks before unsaved changes in ComfyUI are discarded; declining leaves it at that', async () => {
    const backend = installBackend({ 'send-to-comfy': json({ success: false, error: 'unsaved_changes', message: 'x' }, 409) })
    const { confirmState } = useConfirm()
    const shown = useToasts().toasts.value.length
    const run = useWorkflowLibrary(() => undefined).open(FLOW)
    await flushPromises()
    expect(confirmState.value).toMatchObject({ danger: true, confirmLabel: 'Discard changes and open', message: 'Portrait flow is open in ComfyUI with changes that are not saved. Opening it again discards them.' })
    confirmState.value!.resolve(false)
    await run
    expect(backend.calls.map((call) => call.body)).toEqual([{ file_path: FLOW.file_path, discard: false }])
    expect(useToasts().toasts.value).toHaveLength(shown)
  })

  it('opens after the user agreed, and reports a failure without asking again', async () => {
    const { confirmState } = useConfirm()
    for (const [answer, message] of [
      [json({ success: true, sent: true }), t('workflows.open.done')],
      [json({ success: false, error: 'Broken link.', code: 'send_failed' }, 400), t('workflows.open.failed', { message: 'Broken link.' })],
      [json({ success: false, error: 'unsaved_changes' }, 409), t('workflows.open.failed', { message: 'unsaved_changes' })],
    ] as const) {
      const backend = installBackend({ 'send-to-comfy': json({ success: false, error: 'unsaved_changes' }, 409) })
      const run = useWorkflowLibrary(() => undefined).open(FLOW)
      await flushPromises()
      backend.answers['send-to-comfy'] = answer
      confirmState.value!.resolve(true)
      await run
      expect(backend.calls.map((call) => call.body)).toEqual([{ file_path: FLOW.file_path, discard: false }, { file_path: FLOW.file_path, discard: true }])
      expect(lastToast()?.message).toBe(message)
      expect(confirmState.value).toBeNull()
    }
  })

  it('copies the workflow JSON to the clipboard', async () => {
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    installBackend({ 'workflows/content': json({ success: true, workflow: { nodes: [1] } }) })
    await useWorkflowLibrary(() => undefined).copy(FLOW)
    expect(writeText).toHaveBeenCalledWith(JSON.stringify({ nodes: [1] }))
    expect(lastToast()?.message).toBe(t('workflows.copy.done'))
  })

  it('restore asks first, then restores and reloads; declining sends nothing', async () => {
    const backend = installBackend({ 'workflows/restore': json({ success: true }) })
    const changed = vi.fn()
    const lib = useWorkflowLibrary(changed)
    const { confirmState } = useConfirm()

    const declined = lib.restore(FLOW)
    await flushPromises()
    expect(confirmState.value).toMatchObject({ danger: true, title: t('workflows.restore.title') })
    confirmState.value!.resolve(false)
    await declined
    expect(backend.calls).toEqual([])

    const accepted = lib.restore(FLOW)
    await flushPromises()
    confirmState.value!.resolve(true)
    await accepted
    expect(backend.calls[0]).toMatchObject({ method: 'POST', body: { file_path: FLOW.file_path } })
    expect(changed).toHaveBeenCalledOnce()
  })

  it('maps the restore failures', async () => {
    const { confirmState } = useConfirm()
    for (const [kind, key] of [['no_source', 'workflows.restore.noSource'], ['download_failed', 'workflows.restore.downloadFailed']] as const) {
      installBackend({ 'workflows/restore': json({ success: false, error: kind }, 400) })
      const run = useWorkflowLibrary(() => undefined).restore(FLOW)
      await flushPromises()
      confirmState.value!.resolve(true)
      await run
      expect(lastToast()?.message).toBe(t(key))
    }
  })

  it('reads the kind from the error payload', async () => {
    installBackend({ 'update-from-comfy': json({ success: false, error: 'not_open' }, 400) })
    const error = await workflowLibraryApi.updateFromComfy('x').catch((err: unknown) => err)
    expect(workflowFailureKind(error)).toBe('not_open')
  })
})

describe('Workflows page', () => {
  const GridStub = defineComponent({
    props: {
      items: { type: Array as PropType<ModelItem[]>, required: true },
      itemKey: { type: Function as PropType<(item: ModelItem) => string>, required: true },
    },
    setup(props, { expose, slots }) {
      expose({ scrollToTop: () => undefined, scrollToIndex: () => undefined, scrollTo: () => undefined, scrollOffset: () => 0, anchor: () => ({ index: 0, offset: 0 }), scrollToAnchor: () => undefined })
      return () => h('div', props.items.map((entry, index) => h('div', { key: props.itemKey(entry) }, slots.default?.({ item: entry, index, tabbable: index === 0 }))))
    },
  })

  const originalMatchMedia = window.matchMedia
  afterEach(() => {
    window.matchMedia = originalMatchMedia
  })

  async function mountPage() {
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    })) as typeof window.matchMedia
    const router = createRouter({ history: createMemoryHistory(), routes })
    await router.push('/workflows')
    const wrapper = mount(RouterView, { global: { plugins: [router], stubs: { VirtualGrid: GridStub, ModelDrawer: { template: '<div />' } } }, attachTo: document.body })
    await flushPromises()
    return wrapper
  }

  it('shows nodes and format, no download, and Open in ComfyUI sends the file path', async () => {
    const backend = installBackend({ 'send-to-comfy': json({ success: true, sent: true }) })
    const wrapper = await mountPage()
    const body = new DOMWrapper(document.body)
    expect(body.get('[data-testid="card-meta"]').text()).toContain(`${t('workflows.nodes', { count: 42 })} · ui`)
    expect(body.text()).not.toContain(t('download.open'))
    await body.get('[data-testid="open-comfy"]').trigger('click')
    await flushPromises()
    expect(backend.calls.find((call) => call.url.includes('send-to-comfy'))).toMatchObject({ method: 'POST', body: { file_path: FLOW.file_path, discard: false } })
    wrapper.unmount()
  })

  it('hides Open in ComfyUI in standalone mode and keeps Copy workflow', async () => {
    installBackend({ '/environment': json({ environment: { standalone: true } }) })
    const wrapper = await mountPage()
    const body = new DOMWrapper(document.body)
    expect(body.find('[data-testid="open-comfy"]').exists()).toBe(false)
    expect(body.find('[data-testid="copy-workflow"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('shows the gate while the feature is off', async () => {
    installBackend({ '/settings': json({ success: true, settings: {} }) })
    const wrapper = await mountPage()
    expect(new DOMWrapper(document.body).find('[data-testid="library-gate-disabled"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
