/**
 * Phase 9 P0 (UI only, existing endpoints): scan one folder or root, check
 * updates of one model or folder, "View local versions" and "Show empty
 * folders". The parameters sent to the backend, the scan / check flows with
 * their busy, rate-limit and failure answers, the filter state and the
 * library page end to end. Every request goes to a mocked fetch: nothing
 * here reaches a backend or Civitai.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { setFetch } from '@/api/http'
import { createModelApi, modelListParams, updatesApi } from '@/api/endpoints'
import { useActivity } from '@/composables/useActivity'
import { useToasts } from '@/composables/useFeedback'
import { emptyFoldersKey, useFolderPanel } from '@/composables/useFolderPanel'
import { scanScope } from '@/composables/useLibraryScan'
import { useLibraryFilters } from '@/composables/useLibraryFilters'
import { resetScopedCheckForTesting, useModelTools } from '@/composables/useModelTools'
import { runRefresh, registerRefresh } from '@/composables/useRefresh'
import { LIBRARIES } from '@/config/libraries'
import FolderPanel from '@/components/FolderPanel.vue'
import { clearBrowseView } from '@/utils/browse'
import type { FolderTree } from '@/api/types'

interface Call {
  url: string
  method: string
  body: unknown
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

/** Records every request; `answer` decides the response (default `{ success: true }`). */
function installFetch(answer: (url: string, init?: RequestInit) => Response | Promise<Response> = () => json({ success: true })) {
  const calls: Call[] = []
  setFetch(async (input, init) => {
    const url = String(input)
    calls.push({ url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined })
    return answer(url, init)
  })
  return calls
}

const messages = () => useToasts().toasts.value.map((toast) => toast.message)

beforeEach(() => {
  localStorage.clear()
  useToasts().toasts.value = []
})

afterEach(() => {
  setFetch(null)
  useToasts().toasts.value = []
})

describe('endpoints', () => {
  it('scans the whole library, one folder or one root', async () => {
    const calls = installFetch()
    const api = createModelApi('loras')
    await api.scan()
    await api.scan({ folder: 'styles/anime' })
    await api.scan({ root: 'D:/loras' })
    expect(calls.map((call) => call.url)).toEqual([
      '/api/lm/loras/scan',
      '/api/lm/loras/scan?folder=styles%2Fanime',
      '/api/lm/loras/scan?roots=D%3A%2Floras',
    ])
    expect(calls.every((call) => call.method === 'GET')).toBe(true)
  })

  it('reads the folder tree with or without empty folders', async () => {
    const calls = installFetch(() => json({ success: true, tree: {} }))
    const api = createModelApi('checkpoints')
    await api.folderTree()
    await api.folderTree(false)
    expect(calls.map((call) => call.url)).toEqual([
      '/api/lm/checkpoints/unified-folder-tree?include_empty=true',
      '/api/lm/checkpoints/unified-folder-tree',
    ])
  })

  it('limits the update refresh to model ids or a folder, never forced', async () => {
    const calls = installFetch(() => json({ success: true, records: [] }))
    await updatesApi.refresh('loras')
    await updatesApi.refresh('loras', { modelIds: [5] })
    await updatesApi.refresh('embeddings', { folderPath: 'styles/anime' })
    expect(calls.map((call) => [call.url, call.method])).toEqual([
      ['/api/lm/loras/updates/refresh', 'POST'],
      ['/api/lm/loras/updates/refresh', 'POST'],
      ['/api/lm/embeddings/updates/refresh', 'POST'],
    ])
    expect(calls.map((call) => call.body)).toEqual([
      { force: false },
      { force: false, modelIds: [5] },
      { force: false, folder_path: 'styles/anime' },
    ])
  })

  it('sends civitai_model_id only for the local-versions view', () => {
    expect(modelListParams({ page: 1, pageSize: 60, civitaiModelId: 77 }).civitai_model_id).toBe(77)
    expect(modelListParams({ page: 1, pageSize: 60 }).civitai_model_id).toBeUndefined()
    expect(modelListParams({ page: 1, pageSize: 60, civitaiModelId: null }).civitai_model_id).toBeUndefined()
  })
})

describe('scanScope', () => {
  const job = (label: string) => useActivity().entries.value.find((entry) => entry.label === label)

  it('checks the scanner first, scans, and reports the changes in a toast and the activity centre', async () => {
    const order: string[] = []
    const outcome = await scanScope('styles', {
      initStatus: async () => (order.push('status'), { status: 'complete' }),
      scan: async () => (order.push('scan'), { status: 'success', added: 2, removed: 0 }),
    })
    expect(order).toEqual(['status', 'scan'])
    expect(outcome).toEqual({ kind: 'scanned', added: 2, removed: 0 })
    expect(messages()).toEqual(['Scanned styles: 2 new'])
    expect(job('Scanning styles')).toMatchObject({ status: 'done', detail: 'Scanned styles: 2 new' })
  })

  it('says when nothing changed', async () => {
    await scanScope('misc', { initStatus: async () => ({ status: 'complete' }), scan: async () => ({ status: 'success', added: 0, removed: 0 }) })
    expect(messages()).toEqual(['Scanned misc: no changes'])
  })

  it('leaves a running scan alone (initializing or 409) and never scans twice', async () => {
    const scan = vi.fn(async () => ({ status: 'success' }))
    expect(await scanScope('a', { initStatus: async () => ({ status: 'initializing' }), scan })).toEqual({ kind: 'busy' })
    expect(scan).not.toHaveBeenCalled()
    const { ApiError } = await import('@/api/http')
    const outcome = await scanScope('b', {
      initStatus: async () => ({ status: 'complete' }),
      scan: async () => {
        throw new ApiError('busy', 409)
      },
    })
    expect(outcome).toEqual({ kind: 'busy' })
    expect(messages()).toEqual(['A library scan is already running; showing the current data.'])
    expect(useToasts().toasts.value[0].count).toBe(2)
  })

  it('does not start while another scoped scan or a refresh runs', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    const scan = vi.fn(async () => {
      await gate
      return { status: 'success' }
    })
    const first = scanScope('a', { initStatus: async () => ({ status: 'complete' }), scan })
    await flushPromises()
    expect(await scanScope('b', { initStatus: async () => ({ status: 'complete' }), scan })).toEqual({ kind: 'busy' })
    release()
    await first
    expect(scan).toHaveBeenCalledTimes(1)

    let finishRefresh!: () => void
    const unregister = registerRefresh({ run: () => new Promise<void>((resolve) => (finishRefresh = resolve)) })
    const refresh = runRefresh()
    expect(await scanScope('c', { initStatus: async () => ({ status: 'complete' }), scan })).toEqual({ kind: 'busy' })
    finishRefresh()
    await refresh
    unregister()
    expect(scan).toHaveBeenCalledTimes(1)
  })

  it('reports a failed scan as an error and marks the job failed', async () => {
    await scanScope('gone', {
      initStatus: async () => ({ status: 'complete' }),
      scan: async () => {
        throw new Error('Unknown model root(s)')
      },
    })
    expect(useToasts().toasts.value.at(-1)).toMatchObject({ message: 'Library scan failed: Unknown model root(s)', kind: 'error' })
    expect(job('Scanning gone')).toMatchObject({ status: 'failed' })
  })
})

describe('checkUpdates (useModelTools)', () => {
  const tools = () => useModelTools(createModelApi('loras'), { changed: vi.fn(), updated: vi.fn() })

  beforeEach(() => resetScopedCheckForTesting())

  it('checks one model and reports how many have a new version', async () => {
    const calls = installFetch((url) => (url.includes('/updates/refresh') ? json({ success: true, records: [{ modelId: 5 }] }) : json({ success: true, totals: { likely: 1 } })))
    const checked = vi.fn()
    expect(await tools().checkUpdates({ modelIds: [5] }, 'Model A', checked)).toBe('done')
    const refresh = calls.find((call) => call.url.endsWith('/loras/updates/refresh'))!
    expect(refresh.body).toEqual({ force: false, modelIds: [5] })
    expect(messages()).toEqual(['Checked Model A: 1 with a new version.'])
    expect(checked).toHaveBeenCalledTimes(1)
    expect(useActivity().entries.value.find((entry) => entry.label === 'Checking updates: Model A')).toMatchObject({ status: 'done' })
  })

  it('checks a folder and says when nothing is new', async () => {
    const calls = installFetch(() => json({ success: true, records: [] }))
    await tools().checkUpdates({ folderPath: 'styles' }, 'styles')
    expect(calls[0].body).toEqual({ force: false, folder_path: 'styles' })
    expect(messages()).toEqual(['Checked styles: no new versions.'])
  })

  it('rests after a 429 like Check now: the next check sends nothing', async () => {
    const calls = installFetch(() => json({ success: false, error: 'Rate limited' }, 429))
    expect(await tools().checkUpdates({ modelIds: [5] }, 'Model A')).toBe('rate_limited')
    expect(await tools().checkUpdates({ modelIds: [6] }, 'Model B')).toBe('cooldown')
    expect(calls).toHaveLength(1)
    expect(messages()).toEqual(['Civitai is limiting requests right now. Try again in a few minutes.'])
    expect(useToasts().toasts.value[0].count).toBe(2)
  })

  it('maps offline, a stopped check and other failures', async () => {
    installFetch(() => json({ success: false, error: 'offline' }, 503))
    expect(await tools().checkUpdates({ modelIds: [5] }, 'A')).toBe('offline')
    installFetch(() => json({ success: false, status: 'cancelled', message: 'Update refresh cancelled' }))
    expect(await tools().checkUpdates({ modelIds: [5] }, 'A')).toBe('stopped')
    installFetch(() => json({ success: false, error: 'boom' }, 500))
    expect(await tools().checkUpdates({ modelIds: [5] }, 'A')).toBe('error')
    expect(messages()).toEqual([
      'Civitai could not be reached. Check your connection and try again.',
      'Check stopped. Models checked so far keep their results.',
      'Check failed: boom',
    ])
  })

  it('runs one check at a time', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    const calls = installFetch(async () => {
      await gate
      return json({ success: true, records: [] })
    })
    const first = tools().checkUpdates({ modelIds: [5] }, 'A')
    await flushPromises()
    expect(await tools().checkUpdates({ modelIds: [6] }, 'B')).toBe('cooldown')
    release()
    await first
    expect(calls.filter((call) => call.url.includes('/updates/refresh'))).toHaveLength(1)
    expect(messages()[0]).toBe('An update check is already running.')
  })
})

describe('local versions filter', () => {
  it('clears the other scopes and filters, shows a removable chip and sends the model id', () => {
    const filters = useLibraryFilters(LIBRARIES.loras)
    filters.state.folder = 'styles'
    filters.state.search = 'anime'
    filters.state.favoritesOnly = true
    const before = filters.signature.value
    filters.showLocalVersions(77, 'Model A')
    expect(filters.signature.value).not.toBe(before)
    expect(filters.state).toMatchObject({ folder: '', search: '', favoritesOnly: false })
    expect(filters.chips.value.map((chip) => [chip.key, chip.label])).toEqual([['versions', 'Versions of Model A']])
    expect(filters.modelQuery().civitaiModelId).toBe(77)
    filters.chips.value[0].remove()
    expect(filters.state.localVersions).toBeNull()
    expect(filters.modelQuery().civitaiModelId).toBeNull()
  })

  it('is cleared by Clear all, kept by the Filters flyout clear and survives a tab switch', () => {
    const filters = useLibraryFilters(LIBRARIES.loras)
    filters.showLocalVersions(77, 'Model A')
    filters.clearPanel()
    expect(filters.state.localVersions).toEqual({ modelId: 77, name: 'Model A' })
    expect(filters.panelCount.value).toBe(0)
    const saved = filters.browseFilters()
    const next = useLibraryFilters(LIBRARIES.loras)
    next.restore({ ...saved, missingOnly: false, scrollTop: 0, loadedCount: 0, knownTotal: null })
    expect(next.state.localVersions).toEqual({ modelId: 77, name: 'Model A' })
    filters.clear()
    expect(filters.state.localVersions).toBeNull()
    // A malformed stored value is ignored.
    next.restore({ ...saved, localVersions: { modelId: -1, name: 'x' }, missingOnly: false, scrollTop: 0, loadedCount: 0, knownTotal: null })
    expect(next.state.localVersions).toBeNull()
  })
})

describe('show empty folders', () => {
  const tree: FolderTree = { styles: {}, misc: {} }
  let wrapper: VueWrapper | null = null
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    document.body.innerHTML = ''
  })

  async function openViewOptions(panel: VueWrapper) {
    await panel.get('button[aria-label="Folder view options"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    return new DOMWrapper(document.body).findAll('[role="menuitemcheckbox"]')
  }

  it('is offered only when the page binds it, and toggles it', async () => {
    wrapper = mount(FolderPanel, { props: { id: 'f', tree, selected: '', recursive: true }, attachTo: document.body })
    expect((await openViewOptions(wrapper)).map((item) => item.text())).toEqual(['Tree view', 'List view', 'Include subfolders'])
    wrapper.unmount()
    wrapper = mount(FolderPanel, { props: { id: 'f', tree, selected: '', recursive: true, showEmpty: true }, attachTo: document.body })
    const items = await openViewOptions(wrapper)
    const option = items.find((item) => item.text() === 'Show empty folders')!
    expect(option.attributes('aria-checked')).toBe('true')
    await option.trigger('click')
    expect(wrapper.emitted('update:showEmpty')?.[0]).toEqual([false])
  })

  it('is on by default and remembered per library', () => {
    expect(useFolderPanel('loras', () => 1400).showEmpty.value).toBe(true)
    useFolderPanel('loras', () => 1400).setShowEmpty(false)
    expect(localStorage.getItem(emptyFoldersKey('loras'))).toBe('false')
    expect(useFolderPanel('loras', () => 1400).showEmpty.value).toBe(false)
    expect(useFolderPanel('checkpoints', () => 1400).showEmpty.value).toBe(true)
  })

  it('falls back to the default when storage is unavailable', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    try {
      const panel = useFolderPanel('loras', () => 1400)
      expect(panel.showEmpty.value).toBe(true)
      expect(() => panel.setShowEmpty(false)).not.toThrow()
      expect(panel.showEmpty.value).toBe(false)
    } finally {
      getItem.mockRestore()
      setItem.mockRestore()
    }
  })
})

// --- The library page against a mocked backend -------------------------------------

const GridStub = defineComponent({
  setup(_, { expose }) {
    expose({
      scrollToTop: () => undefined,
      scrollToIndex: () => undefined,
      scrollTo: () => undefined,
      scrollOffset: () => 0,
      anchor: () => ({ index: 0, offset: 0 }),
      scrollToAnchor: () => undefined,
    })
    return () => h('div', { class: 'grid-stub' })
  },
})

function installBackend(scanResult: Record<string, unknown> = { status: 'success', added: 1, removed: 0 }) {
  return installFetch((url) => {
    if (url.includes('/init-status')) return json({ status: 'complete' })
    if (url.includes('/loras/scan')) return json(scanResult)
    if (url.includes('/loras/list')) return json({ items: [], total: 0, page: 1, total_pages: 1 })
    if (url.includes('unified-folder-tree')) return json({ tree: { styles: { anime: {} } } })
    if (url.includes('/loras/roots')) return json({ success: true, roots: ['D:/loras'] })
    if (url.includes('/updates/refresh')) return json({ success: true, records: [] })
    if (url.includes('base-models')) return json({ base_models: [] })
    if (url.includes('top-tags')) return json({ tags: [] })
    if (url.includes('/settings')) return json({ success: true, settings: {} })
    return json({ success: true })
  })
}

async function mountLibrary(path = '/loras') {
  const component = (await import('@/pages/LibraryPage.vue')).default
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/loras', name: 'loras', component, props: { prefix: 'loras' } }] })
  await router.push(path)
  const wrapper = mount(RouterView, { global: { plugins: [router], stubs: { VirtualGrid: GridStub } }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router }
}

const pathOf = (url: string) => new URL(url, 'http://x').pathname
const body = () => new DOMWrapper(document.body)

async function chooseFolderEntry(wrapper: VueWrapper, folder: string, label: string) {
  await wrapper.get(`[data-folder-path="${folder}"]`).trigger('contextmenu', { clientX: 5, clientY: 5 })
  await flushPromises()
  await body().findAll('[role="menuitem"]').find((entry) => entry.text() === label)!.trigger('click')
  await flushPromises()
}

describe('library page', () => {
  beforeEach(() => resetScopedCheckForTesting())
  afterEach(() => {
    clearBrowseView()
    document.body.innerHTML = ''
  })

  it('scans one folder from its menu: scanner state, the scoped scan, then the re-read', async () => {
    const calls = installBackend()
    const { wrapper } = await mountLibrary()
    calls.length = 0
    await chooseFolderEntry(wrapper, 'styles', 'Scan this folder')
    expect(calls.every((call) => call.method === 'GET')).toBe(true)
    const status = calls.findIndex((call) => call.url === '/api/lm/init-status?page=loras')
    const scan = calls.findIndex((call) => pathOf(call.url) === '/api/lm/loras/scan')
    const list = calls.findIndex((call) => pathOf(call.url) === '/api/lm/loras/list')
    expect(calls[scan].url).toBe('/api/lm/loras/scan?folder=styles')
    expect(status).toBeGreaterThanOrEqual(0)
    expect(status).toBeLessThan(scan)
    expect(scan).toBeLessThan(list)
    expect(messages()).toContain('Scanned styles: 1 new')
    wrapper.unmount()
  })

  it('checks updates of one folder from its menu with its library-relative path', async () => {
    const calls = installBackend()
    const { wrapper } = await mountLibrary()
    calls.length = 0
    await chooseFolderEntry(wrapper, 'styles', 'Check updates in this folder')
    const refresh = calls.filter((call) => pathOf(call.url) === '/api/lm/loras/updates/refresh')
    expect(refresh).toHaveLength(1)
    expect(refresh[0]).toMatchObject({ method: 'POST', body: { force: false, folder_path: 'styles' } })
    expect(messages()).toContain('Checked styles: no new versions.')
    wrapper.unmount()
  })

  it('scans a root from the folder panel options once the roots are known', async () => {
    localStorage.setItem('lm-ui.library.loras.folders', 'true')
    const width = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1400 })
    try {
      const calls = installBackend()
      const { wrapper } = await mountLibrary()
      expect(calls.some((call) => pathOf(call.url) === '/api/lm/loras/roots')).toBe(true)
      calls.length = 0
      await wrapper.get('button[aria-label="Folder view options"]').trigger('keydown', { key: 'Enter' })
      await flushPromises()
      await body().findAll('[role="menuitem"]').find((entry) => entry.text() === 'Scan the library folder')!.trigger('click')
      await flushPromises()
      expect(calls.find((call) => pathOf(call.url) === '/api/lm/loras/scan')!.url).toBe('/api/lm/loras/scan?roots=D%3A%2Floras')
      wrapper.unmount()
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
    }
  })

  it('reads the tree without empty folders when the option is off', async () => {
    localStorage.setItem(emptyFoldersKey('loras'), 'false')
    const calls = installBackend()
    const { wrapper } = await mountLibrary()
    expect(calls.filter((call) => call.url.includes('unified-folder-tree')).map((call) => call.url)).toEqual(['/api/lm/loras/unified-folder-tree'])
    wrapper.unmount()
  })

  it('opens the local versions of a model from ?versions= with a removable chip', async () => {
    const calls = installBackend()
    const { wrapper, router } = await mountLibrary('/loras?versions=77')
    const lists = () => calls.filter((call) => pathOf(call.url) === '/api/lm/loras/list').map((call) => new URL(call.url, 'http://x').searchParams)
    expect(lists().at(-1)!.get('civitai_model_id')).toBe('77')
    expect(router.currentRoute.value.query.versions).toBeUndefined()
    expect(wrapper.text()).toContain('Versions of #77')
    await wrapper.get('button[aria-label="Remove filter Versions of #77"]').trigger('click')
    await flushPromises()
    expect(lists().at(-1)!.get('civitai_model_id')).toBeNull()
    expect(wrapper.text()).not.toContain('Versions of #77')
    wrapper.unmount()
  })
})
