/**
 * Activity centre (#12) and the bulk edits (favourite, base model, content
 * rating) through bulk-save-metadata: chunking, progress in the activity
 * list, partial-failure summary, in-place card updates, scan and
 * download-queue entries.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, type PropType } from 'vue'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { setFetch } from '@/api/http'
import type { BulkSaveMetadataResponse, ModelItem } from '@/api/types'
import ActivityPanel from '@/components/ActivityPanel.vue'
import { startActivity, useActivity } from '@/composables/useActivity'
import { useDownloadQueue } from '@/composables/useDownloadQueue'
import { useToasts } from '@/composables/useFeedback'
import { registerRefresh, runRefresh } from '@/composables/useRefresh'
import { clearBrowseView } from '@/utils/browse'
import { BULK_MAX_PATHS, failedNames, saveInChunks } from '@/utils/bulk'
// Lazily loaded dialogs, preloaded so a flushPromises() after opening finds them rendered.
import '@/components/BulkRatingDialog.vue'

const json = (value: unknown) => new Response(JSON.stringify(value), { status: 200, headers: { 'Content-Type': 'application/json' } })
const body = () => new DOMWrapper(document.body)

afterEach(() => {
  setFetch(null)
  clearBrowseView()
  document.body.innerHTML = ''
})

const bulkResponse = (chunk: string[], failed: string[] = [], cancelledAfter?: number): BulkSaveMetadataResponse => {
  const reached = cancelledAfter ?? chunk.length
  const failures = failed.filter((path) => chunk.slice(0, reached).includes(path))
  return {
    success: true,
    updated: reached - failures.length,
    failed: failures.length,
    cancelled: cancelledAfter !== undefined,
    results: failures.map((path) => ({ file_path: path, success: false, error: 'Model file no longer exists' })),
  }
}

describe('saveInChunks', () => {
  it('splits the paths into chunks under the cap and reports each chunk', async () => {
    expect(BULK_MAX_PATHS).toBe(2000)
    const paths = Array.from({ length: 5 }, (_, index) => `p${index}`)
    const chunks: string[][] = []
    const reports: [string[], number][] = []
    const failed = await saveInChunks(
      paths,
      async (chunk) => {
        chunks.push(chunk)
        return bulkResponse(chunk, ['p3'])
      },
      (saved, done) => reports.push([saved, done]),
      2,
    )
    expect(chunks).toEqual([['p0', 'p1'], ['p2', 'p3'], ['p4']])
    expect(reports).toEqual([[['p0', 'p1'], 2], [['p2'], 4], [['p4'], 5]])
    expect([...failed]).toEqual(['p3'])
    expect(await saveInChunks([], async () => bulkResponse([]))).toEqual(new Set())
  })

  it('fails every path of a failed request and keeps going', async () => {
    let calls = 0
    const failed = await saveInChunks(['a', 'b', 'c'], async (chunk) => {
      calls += 1
      if (calls === 1) throw new Error('boom')
      return bulkResponse(chunk)
    }, undefined, 2)
    expect(calls).toBe(2)
    expect([...failed]).toEqual(['a', 'b'])
  })

  it('stops after a cancelled request and fails the paths it did not reach', async () => {
    const chunks: string[][] = []
    const failed = await saveInChunks(['a', 'b', 'c', 'd', 'e'], async (chunk) => {
      chunks.push(chunk)
      return bulkResponse(chunk, [], 1)
    }, undefined, 2)
    expect(chunks).toEqual([['a', 'b']])
    expect([...failed]).toEqual(['b', 'c', 'd', 'e'])
  })

  it('names up to five failures and counts the rest', () => {
    expect(failedNames(['a', 'b'], (n) => `and ${n} more`)).toBe('a, b')
    expect(failedNames(['a', 'b', 'c', 'd', 'e', 'f', 'g'], (n) => `and ${n} more`)).toBe('a, b, c, d, e and 2 more')
  })
})

describe('useActivity', () => {
  it('lists jobs with their progress, then their summary', () => {
    const activity = useActivity()
    const job = startActivity('Set base model to Flux', 4)
    const entry = () => activity.entries.value.find((item) => item.label === 'Set base model to Flux')!
    expect(entry()).toMatchObject({ status: 'running', percent: 0, detail: '0 of 4' })
    job.progress(3)
    expect(entry()).toMatchObject({ percent: 75, detail: '3 of 4' })
    const running = activity.running.value
    job.finish('3 of 4 models updated; 1 failed: Ink')
    expect(entry()).toMatchObject({ status: 'done', detail: '3 of 4 models updated; 1 failed: Ink' })
    expect(activity.running.value).toBe(running - 1)
    const fetchAll = startActivity('Fetching metadata')
    expect(activity.entries.value.find((item) => item.label === 'Fetching metadata')).toMatchObject({ percent: null })
    fetchAll.finish('boom', true)
    expect(activity.entries.value.find((item) => item.label === 'Fetching metadata')).toMatchObject({ status: 'failed', icon: 'alert' })
  })

  it('shows the library scan while a manual refresh scans, and the download queue', async () => {
    const activity = useActivity()
    let finish = () => undefined as void
    const unregister = registerRefresh({
      run: ({ setPhase }) =>
        new Promise<void>((resolve) => {
          setPhase('scanning')
          finish = resolve
        }),
    })
    const run = runRefresh()
    expect(activity.entries.value[0]).toMatchObject({ id: 'scan', label: 'Scanning the library', percent: null })
    finish()
    await run
    expect(activity.entries.value.some((entry) => entry.id === 'scan')).toBe(false)
    unregister()

    setFetch(async () => json({ success: true, queue: [{ download_id: 'a', status: 'downloading', progress: 40 }, { download_id: 'b', status: 'queued' }], worker: { paused: false } }))
    await useDownloadQueue().refresh()
    expect(activity.entries.value.find((entry) => entry.id === 'downloads')).toMatchObject({ status: 'running', percent: 40, to: '/downloads' })
    setFetch(async () => json({ success: true, queue: [] }))
    await useDownloadQueue().refresh()
  })

  it('renders progress bars and the session messages in the panel', async () => {
    setFetch(async () => json({ success: true, is_downloading: false }))
    const job = startActivity('Mark as favorite', 2)
    job.progress(1)
    const wrapper = mount(ActivityPanel, { global: { stubs: { RouterLink: true } } })
    await flushPromises()
    const row = wrapper.findAll('[data-testid="activity-list"] li').find((li) => li.text().includes('Mark as favorite'))!
    expect(row.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('50')
    job.finish('2 models updated.')
    await flushPromises()
    expect(row.find('[role="progressbar"]').exists()).toBe(false)
    expect(row.text()).toContain('2 models updated.')
  })

  it('lists the messages before the history, with an action that still works', async () => {
    setFetch(async () => json({ success: true, is_downloading: false }))
    const toasts = useToasts()
    const undo = vi.fn()
    const open = vi.fn()
    toasts.success('Deleted a.safetensors', { action: { label: 'Undo', run: undo, until: Date.now() + 60000 } })
    toasts.success('Deleted b.safetensors', { action: { label: 'Undo', run: () => undefined, until: Date.now() - 1 } })
    toasts.success('Saved the stack', { action: { label: 'Open', run: open } })
    const wrapper = mount(ActivityPanel, { global: { stubs: { RouterLink: true } } })
    await flushPromises()
    expect(wrapper.findAll('section').map((section) => section.attributes('aria-labelledby'))).toEqual([
      'activity-running-title',
      'activity-messages-title',
      'activity-history-title',
    ])
    const row = (text: string) => wrapper.findAll('section[aria-labelledby="activity-messages-title"] ul li').find((li) => li.text().includes(text))!
    expect(row('b.safetensors').find('button').exists()).toBe(false)
    await row('a.safetensors').get('button').trigger('click')
    expect(undo).toHaveBeenCalledTimes(1)
    expect(row('a.safetensors').find('button').exists()).toBe(false)
    expect(toasts.toasts.value.some((toast) => toast.message === 'Deleted a.safetensors')).toBe(false)
    await row('Saved the stack').get('button').trigger('click')
    expect(open).toHaveBeenCalledTimes(1)
    expect(row('Saved the stack').find('button').exists()).toBe(false)
  })
})

describe('clearing the Activity dialog', () => {
  it('removes finished jobs but not running ones, and clears the messages and the unread count', async () => {
    setFetch(async () => json({ success: true, is_downloading: false }))
    const toasts = useToasts()
    toasts.error('Could not move the file.')
    const running = startActivity('Running job')
    const done = startActivity('Finished job')
    done.finish('Done.')
    const wrapper = mount(ActivityPanel, { global: { stubs: { RouterLink: true } } })
    await flushPromises()
    const rows = () => wrapper.findAll('[data-testid="activity-list"] li').map((li) => li.text())
    expect(rows().some((text) => text.includes('Finished job'))).toBe(true)
    await wrapper.get('[data-testid="activity-clear-finished"]').trigger('click')
    expect(rows().some((text) => text.includes('Finished job'))).toBe(false)
    expect(rows().some((text) => text.includes('Running job'))).toBe(true)
    expect(wrapper.find('[data-testid="activity-clear-finished"]').exists()).toBe(false)
    await wrapper.get('[data-testid="activity-clear-messages"]').trigger('click')
    expect(toasts.history.value).toEqual([])
    expect(toasts.unread.value).toBe(0)
    expect(wrapper.find('[data-testid="activity-clear-messages"]').exists()).toBe(false)
    running.finish('')
  })
})

const GridStub = defineComponent({
  props: { items: { type: Array as PropType<unknown[]>, required: true } },
  setup(props, { expose, slots }) {
    expose({ scrollToTop: () => undefined, scrollToIndex: () => undefined, scrollTo: () => undefined, scrollOffset: () => 0 })
    return () => h('div', props.items.map((entry, index) => slots.default?.({ item: entry, index })))
  },
})

interface BulkBackend {
  /** Bodies of the bulk-save-metadata requests. */
  saves: { file_paths: string[]; updates: Record<string, unknown>; add_tags?: string[] }[]
  /** Number of list requests (a list reset would add one). */
  listLoads: number
}

/** LibraryPage over a fake backend whose bulk-save-metadata fails the paths in `failing`. */
async function mountLibrary(items: ModelItem[], failing: string[] = []) {
  const backend: BulkBackend = { saves: [], listLoads: 0 }
  setFetch(async (input, init) => {
    const url = String(input)
    if (url.includes('bulk-save-metadata')) {
      const payload = JSON.parse(String(init?.body))
      backend.saves.push(payload)
      return json(bulkResponse(payload.file_paths, failing.filter((name) => payload.file_paths.includes(`D:/loras/${name}.safetensors`)).map((name) => `D:/loras/${name}.safetensors`)))
    }
    if (url.includes('save-metadata')) throw new Error(`unexpected single save: ${url}`)
    if (/\/loras\/list/.test(url)) {
      backend.listLoads += 1
      return json({ items, total: items.length, page: 1, total_pages: 1 })
    }
    if (url.includes('unified-folder-tree')) return json({ tree: {} })
    if (url.includes('/settings')) return json({ success: true, settings: {} })
    return json({ success: true, base_models: [], tags: [], queue: [] })
  })
  const LibraryPage = (await import('@/pages/LibraryPage.vue')).default
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/loras', component: LibraryPage, props: { prefix: 'loras' } }] })
  await router.push('/loras')
  const wrapper = mount(RouterView, { global: { plugins: [router], stubs: { VirtualGrid: GridStub, ModelDrawer: true } }, attachTo: document.body })
  await flushPromises()
  return { wrapper, backend }
}

/** Ctrl/Cmd+A selects every loaded model, then More > `label`. */
async function selectAllAndPick(label: string) {
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', ctrlKey: true, bubbles: true, cancelable: true }))
  await flushPromises()
  await body().get('button[aria-label="More selection actions"]').trigger('keydown', { key: 'Enter' })
  await flushPromises()
  ;[...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((entry) => entry.textContent?.trim() === label)!.click()
  await flushPromises()
}

async function settle() {
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await flushPromises()
}

const model = (name: string, extra: Partial<ModelItem> = {}): ModelItem => ({
  model_name: name,
  file_name: name.toLowerCase(),
  file_path: `D:/loras/${name}.safetensors`,
  folder: '',
  preview_url: '',
  base_model: 'SDXL 1.0',
  ...extra,
})

describe('LibraryPage bulk edits', () => {
  it('content rating: one bulk request, progress in the activity centre, the failures named', async () => {
    const { wrapper, backend } = await mountLibrary(['Ink', 'Neon', 'Pastel'].map((name) => model(name)), ['Neon'])

    await selectAllAndPick('Set content rating…')
    const dialog = body().get('[role="dialog"]')
    expect(dialog.text()).toContain('Set the content rating of 3 models')
    await dialog.findAll('input[type="radio"]').find((radio) => radio.element.parentElement?.textContent?.trim() === 'R')!.setValue(true)
    await dialog.get('form').trigger('submit')
    await settle()

    expect(backend.saves).toEqual([
      { file_paths: ['D:/loras/Ink.safetensors', 'D:/loras/Neon.safetensors', 'D:/loras/Pastel.safetensors'], updates: { preview_nsfw_level: 4 } },
    ])
    const job = useActivity().entries.value.find((entry) => entry.label === 'Set content rating to R')!
    expect(job).toMatchObject({ status: 'done', detail: '2 of 3 models updated; 1 failed: Neon' })
    expect(useToasts().history.value[0]).toMatchObject({ kind: 'warning', message: '2 of 3 models updated; 1 failed: Neon' })
    wrapper.unmount()
  })

  it('favorite: skips models that already are, patches the cards in place without reloading the list', async () => {
    const { wrapper, backend } = await mountLibrary([model('Ink'), model('Neon', { favorite: true }), model('Pastel')])
    const favorites = () => body().findAll('[role="img"][aria-label="Favorite"]').length
    expect(favorites()).toBe(1)
    const loads = backend.listLoads

    await selectAllAndPick('Mark as favorite')
    await settle()

    expect(backend.saves).toEqual([{ file_paths: ['D:/loras/Ink.safetensors', 'D:/loras/Pastel.safetensors'], updates: { favorite: true } }])
    expect(favorites()).toBe(3)
    expect(backend.listLoads).toBe(loads)
    expect(useActivity().entries.value.find((entry) => entry.label === 'Mark as favorite' && entry.status === 'done')).toMatchObject({ detail: '3 models updated.' })
    expect(useToasts().history.value[0]).toMatchObject({ kind: 'success', message: '3 models updated.' })
    wrapper.unmount()
  })

  it('base model: one bulk request with the trimmed value; a failed model keeps its old card', async () => {
    const { wrapper, backend } = await mountLibrary([model('Ink'), model('Neon')], ['Ink'])

    await selectAllAndPick('Set base model…')
    const dialog = body().get('[role="dialog"]')
    await dialog.get('input').setValue('  Flux.1 D ')
    await dialog.get('form').trigger('submit')
    await settle()

    expect(backend.saves).toEqual([{ file_paths: ['D:/loras/Ink.safetensors', 'D:/loras/Neon.safetensors'], updates: { base_model: 'Flux.1 D' } }])
    const cards = body().findAll('article')
    expect(cards.find((card) => card.text().includes('Neon'))!.text()).toContain('Flux.1 D')
    expect(cards.find((card) => card.text().includes('Ink'))!.text()).not.toContain('Flux.1 D')
    expect(useToasts().history.value[0]).toMatchObject({ kind: 'warning', message: '1 of 2 models updated; 1 failed: Ink' })
    wrapper.unmount()
  })
})
