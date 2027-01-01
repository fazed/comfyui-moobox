/**
 * "Recently deleted" (Phase 9 item 3, part B): the Trash dialog (list states,
 * restore with per-item results, delete forever, empty), the retention-aware
 * delete confirms and toasts, the folder `trash_not_empty` flow and the entry
 * points (palette, rail). Mocked fetch only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { watch } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { queuePlan } from './planFetch'
import { setFetch } from '@/api/http'
import { createModelApi } from '@/api/endpoints'
import type { ModelItem, RecipeItem, TrashItem } from '@/api/types'
import AppRail from '@/components/AppRail.vue'
import TrashDialog from '@/components/TrashDialog.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useModelActions } from '@/composables/useModelActions'
import { useModelTools } from '@/composables/useModelTools'
import { useRecipeActions } from '@/composables/useRecipeActions'
import { useTrashDialog } from '@/composables/useTrashDialog'
import { routes } from '@/router'
import { setBasePathsForTesting } from '@/utils/basePath'
import { classifyFolderProbe } from '@/utils/modelTools'
import { daysText, deletedAgoText, expiresInText, keptDays, restoreReason, summarizeRestore } from '@/utils/trash'
// Lazily loaded dialogs, preloaded so a flushPromises() after opening finds them rendered.
import '@/components/GlobalSearchDialog.vue'

const A = 'a'.repeat(32)
const B = 'b'.repeat(32)
const NOW = 1_800_000_000
const DAY = 86_400

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function row(name: string, batch: string, extra: Partial<TrashItem> = {}): TrashItem {
  return {
    batch_id: batch,
    kind: 'model',
    model_type: 'loras',
    original_path: `D:/loras/chars/${name}.safetensors`,
    name: name.toUpperCase(),
    file_name: `${name}.safetensors`,
    base_model: 'SDXL 1.0',
    folder: 'chars',
    size: 1024 * 1024,
    deleted_at: NOW - 2 * DAY,
    expires_at: NOW + 12 * DAY + 60,
    restorable: true,
    ...extra,
  }
}

function listBody(items: TrashItem[], retention = 14) {
  return { success: true, retention_days: retention, total_bytes: items.reduce((sum, item) => sum + item.size, 0), items }
}

function calls(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.map(([url, init]) => ({
    url: String(url),
    method: (init as RequestInit | undefined)?.method ?? 'GET',
    body: (init as RequestInit | undefined)?.body ? JSON.parse(String((init as RequestInit).body)) : undefined,
  }))
}

function autoConfirm(answer: boolean) {
  const { confirmState } = useConfirm()
  const seen: { title: string; message: string; confirmLabel: string; danger: boolean }[] = []
  const stop = watch(confirmState, (state) => {
    if (!state) return
    seen.push({ title: state.title, message: state.message, confirmLabel: state.confirmLabel, danger: state.danger })
    state.resolve(answer)
  })
  return { seen, stop }
}

const body = () => new DOMWrapper(document.body)
const toasts = useToasts()
let stopConfirm: (() => void) | null = null

beforeEach(() => {
  setBasePathsForTesting({ appBase: 'http://host/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
  toasts.toasts.value = []
})
afterEach(() => {
  stopConfirm?.()
  stopConfirm = null
  setFetch(null)
  setBasePathsForTesting(null)
  useConfirm().confirmState.value = null
  useAppSettings().settings.value = null
  useTrashDialog().open.value = false
  document.body.innerHTML = ''
})

describe('trash helpers', () => {
  it('reads the retention from the cached settings (0 when off or unknown)', () => {
    expect(keptDays(null)).toBe(0)
    expect(keptDays({ trash_retention_days: 0 })).toBe(0)
    expect(keptDays({ trash_retention_days: 30 })).toBe(30)
    expect(daysText(1)).toBe('1 day')
    expect(daysText(30)).toBe('30 days')
  })

  it('words the age and the time left of a row', () => {
    expect(deletedAgoText(NOW - 10, NOW)).toBe('Deleted just now')
    expect(deletedAgoText(NOW - 5 * 60, NOW)).toBe('Deleted 5 min ago')
    expect(deletedAgoText(NOW - 3 * 3600, NOW)).toBe('Deleted 3 h ago')
    expect(deletedAgoText(NOW - DAY, NOW)).toBe('Deleted 1 day ago')
    expect(deletedAgoText(NOW - 9 * DAY, NOW)).toBe('Deleted 9 days ago')
    expect(expiresInText(NOW + 12 * DAY + 60, NOW)).toBe('12 days left')
    expect(expiresInText(NOW + DAY, NOW)).toBe('1 day left')
    expect(expiresInText(NOW + 3600, NOW)).toBe('Less than a day left')
  })

  it('maps every restore error code to plain words', () => {
    expect(restoreReason('not_found')).toMatch(/no longer in Recently deleted/)
    expect(restoreReason('not_restorable')).toMatch(/can no longer be restored/)
    expect(restoreReason('not_in_batch')).toMatch(/no longer part of this delete/)
    expect(restoreReason('target_occupied')).toMatch(/already exists at its original location/)
    expect(restoreReason('staged_missing')).toMatch(/missing from the trash folder/)
    expect(restoreReason('unsafe_target')).toMatch(/outside your library folders/)
    expect(restoreReason('restore_failed')).toMatch(/could not be moved back/)
    expect(restoreReason('weird')).toBe('it could not be restored (weird)')
  })

  it('matches restore results to rows; a batch-level failure fails all its rows', () => {
    const rows = [row('one', A), row('two', A), row('three', B)]
    const summary = summarizeRestore(rows, [
      { batch_id: A, path: 'D:\\loras\\chars\\one.safetensors', restored: true, error: null },
      { batch_id: A, path: 'D:/loras/chars/two.safetensors', restored: false, error: 'staged_missing' },
      { batch_id: B, path: null, restored: false, error: 'not_found' },
    ])
    expect(summary.restored.map((r) => r.name)).toEqual(['ONE'])
    expect(summary.failures).toEqual([
      { name: 'TWO', reason: restoreReason('staged_missing') },
      { name: 'THREE', reason: restoreReason('not_found') },
    ])
  })
})

describe('TrashDialog', () => {
  let wrapper: VueWrapper | null = null
  const fetchMock = vi.fn()

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(NOW * 1000)
    fetchMock.mockReset()
    setFetch(fetchMock)
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.useRealTimers()
  })

  async function open() {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:any(.*)*', component: { template: '<div />' } }] })
    await router.push('/loras')
    wrapper = mount(TrashDialog, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return router
  }
  const rows = () => body().findAll('[data-testid="trash-row"]')
  const button = (label: string) => body().findAll('button').find((b) => b.text().trim() === label)!

  it('lists rows with name, file, base model, folder, size, age, time left and kind; the header shows count, size and retention', async () => {
    fetchMock.mockResolvedValueOnce(json(listBody([row('one', A), row('two', B, { kind: 'recipe', model_type: null, folder: '' })])))
    await open()
    expect(calls(fetchMock)[0]).toEqual({ url: '/api/lm/trash', method: 'GET', body: undefined })
    expect(body().get('[data-testid="trash-summary"]').text()).toBe('2 items, 2.0 MB')
    expect(body().text()).toContain('Deleted models, recipes and characters are kept here for 14 days, then removed for good.')
    expect(rows()).toHaveLength(2)
    const first = rows()[0].text()
    for (const part of ['ONE', 'one.safetensors', 'Model', 'SDXL 1.0', 'chars', '1.0 MB', 'Deleted 2 days ago', '12 days left']) expect(first).toContain(part)
    expect(rows()[1].text()).toContain('Recipe')
    expect(rows()[1].text()).toContain('Library root')
  })

  it('a row whose original path is occupied has Restore disabled with the reason', async () => {
    fetchMock.mockResolvedValueOnce(json(listBody([row('one', A, { restorable: false })])))
    await open()
    const restore = rows()[0].findAll('button').find((b) => b.text().includes('Restore'))!
    expect(restore.attributes('disabled')).toBeDefined()
    const reason = document.getElementById(restore.attributes('aria-describedby')!)!
    expect(reason.textContent).toBe('Cannot be restored: a file now exists at its original location.')
  })

  it('with retention off it explains the 20 second Undo and links to the setting', async () => {
    fetchMock.mockResolvedValueOnce(json(listBody([], 0)))
    const router = await open()
    const off = body().get('[data-testid="trash-off"]')
    expect(off.text()).toContain('only be brought back with Undo during the 20 seconds after the delete')
    expect(off.text()).toContain('"Keep deleted items (days)" in Settings')
    expect(body().text()).toContain('Nothing in Recently deleted.')
    await off.get('a').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/settings/maintenance#card-trash')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('shows an error with Retry', async () => {
    fetchMock.mockResolvedValueOnce(json({ success: false, error: 'boom' }, 500))
    await open()
    expect(body().get('[role="alert"]').text()).toContain('boom')
    fetchMock.mockResolvedValueOnce(json(listBody([row('one', A)])))
    await button('Retry').trigger('click')
    await flushPromises()
    expect(rows()).toHaveLength(1)
  })

  it('restores the selected rows grouped per batch, reloads the list and reports success', async () => {
    fetchMock
      .mockResolvedValueOnce(json(listBody([row('one', A), row('two', A), row('three', B)])))
      .mockResolvedValueOnce(
        json({
          success: true,
          results: [
            { batch_id: A, path: 'D:/loras/chars/one.safetensors', restored: true, error: null },
            { batch_id: A, path: 'D:/loras/chars/two.safetensors', restored: true, error: null },
          ],
        }),
      )
      .mockResolvedValueOnce(json(listBody([row('three', B)])))
    await open()
    for (const index of [0, 1]) await rows()[index].get('input[type="checkbox"]').setValue(true)
    await button('Restore 2').trigger('click')
    await flushPromises()
    expect(calls(fetchMock)[1]).toEqual({
      url: '/api/lm/trash/restore',
      method: 'POST',
      body: { items: [{ batch_id: A, paths: ['D:/loras/chars/one.safetensors', 'D:/loras/chars/two.safetensors'] }] },
    })
    expect(calls(fetchMock)[2].url).toBe('/api/lm/trash')
    expect(rows()).toHaveLength(1)
    expect(toasts.toasts.value.at(-1)?.message).toBe('Restored 2 items.')
    expect(body().find('[data-testid="trash-failures"]').exists()).toBe(false)
  })

  it('a partial restore names each failed item with its reason', async () => {
    const items = [row('one', A), row('two', A), row('three', B)]
    fetchMock
      .mockResolvedValueOnce(json(listBody(items)))
      .mockResolvedValueOnce(
        json({
          success: true,
          results: [
            { batch_id: A, path: 'D:/loras/chars/one.safetensors', restored: true, error: null },
            { batch_id: A, path: 'D:/loras/chars/two.safetensors', restored: false, error: 'target_occupied' },
            { batch_id: B, path: null, restored: false, error: 'not_restorable' },
          ],
        }),
      )
      .mockResolvedValueOnce(json(listBody(items.slice(1))))
    await open()
    await body().get('[role="toolbar"] input[type="checkbox"]').setValue(true)
    await button('Restore 3').trigger('click')
    await flushPromises()
    const failures = body().get('[data-testid="trash-failures"]').text()
    expect(failures).toContain('Restored 1 of 3 items. Not restored:')
    expect(failures).toContain(`TWO: ${restoreReason('target_occupied')}`)
    expect(failures).toContain(`THREE: ${restoreReason('not_restorable')}`)
    expect(toasts.toasts.value.at(-1)?.message).toBe('Restored "ONE".')
  })

  it('a restore of batches that no longer exist (404) reports them as not found', async () => {
    fetchMock
      .mockResolvedValueOnce(json(listBody([row('one', A)])))
      .mockResolvedValueOnce(json({ success: false, results: [{ batch_id: A, path: null, restored: false, error: 'not_found' }] }, 404))
      .mockResolvedValueOnce(json(listBody([])))
    await open()
    await rows()[0].findAll('button').find((b) => b.text().includes('Restore'))!.trigger('click')
    await flushPromises()
    const failures = body().get('[data-testid="trash-failures"]').text()
    expect(failures).toContain('Nothing was restored:')
    expect(failures).toContain(`ONE: ${restoreReason('not_found')}`)
  })

  it('Delete forever confirms, names rows stored in the same batch, and purges by batch id', async () => {
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    fetchMock
      .mockResolvedValueOnce(json(listBody([row('one', A), row('two', A), row('three', B)])))
      .mockResolvedValueOnce(json({ success: true, purged: 2, results: [{ batch_id: A, purged: 2, error: null }] }))
      .mockResolvedValueOnce(json(listBody([row('three', B)])))
    await open()
    await rows()[0].get('button[aria-label="Delete \\"ONE\\" forever"]').trigger('click')
    await flushPromises()
    expect(confirm.seen[0]).toMatchObject({ title: 'Delete "ONE" forever?', confirmLabel: 'Delete forever', danger: true })
    expect(confirm.seen[0].message).toContain('cannot be restored')
    expect(confirm.seen[0].message).toContain('This also removes 1 other item deleted in the same operation, because they are stored together: TWO.')
    expect(calls(fetchMock)[1]).toEqual({ url: '/api/lm/trash/purge', method: 'POST', body: { batch_ids: [A] } })
    expect(toasts.toasts.value.at(-1)?.message).toBe('Deleted 2 items forever.')
  })

  it('a cancelled Delete forever sends nothing', async () => {
    stopConfirm = autoConfirm(false).stop
    fetchMock.mockResolvedValueOnce(json(listBody([row('one', A)])))
    await open()
    await rows()[0].get('button[aria-label="Delete \\"ONE\\" forever"]').trigger('click')
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('Empty trash names the count and size in the confirm and purges all', async () => {
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    fetchMock
      .mockResolvedValueOnce(json(listBody([row('one', A), row('two', B)])))
      .mockResolvedValueOnce(json({ success: true, purged: 2, results: [] }))
      .mockResolvedValueOnce(json(listBody([])))
    await open()
    await button('Empty trash').trigger('click')
    await flushPromises()
    expect(confirm.seen[0]).toMatchObject({ title: 'Empty Recently deleted?', danger: true })
    expect(confirm.seen[0].message).toBe('2 items (2.0 MB) will be removed from disk and cannot be restored.')
    expect(calls(fetchMock)[1]).toEqual({ url: '/api/lm/trash/purge', method: 'POST', body: { all: true } })
    expect(toasts.toasts.value.at(-1)?.message).toBe('Emptied Recently deleted (2 items).')
    expect(body().text()).toContain('Nothing in Recently deleted.')
  })
})

describe('delete confirms and toasts with retention', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    setFetch(fetchMock)
  })

  function item(name: string): ModelItem {
    return { model_name: name.toUpperCase(), file_name: name, file_path: `D:/loras/${name}.safetensors`, folder: '', preview_url: '', base_model: 'SDXL' }
  }
  const actions = () => useModelActions(createModelApi('loras'), { removed: vi.fn(), changed: vi.fn() })

  it('retention 0 keeps the seconds wording byte for byte', async () => {
    useAppSettings().settings.value = { trash_retention_days: 0 }
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    queuePlan(fetchMock)
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: A }))
    await actions().deleteItems([item('a')])
    expect(confirm.seen[0].message).toBe(
      'The model file, its metadata and its previews are moved to a hidden pending-delete folder and permanently removed after 20 seconds unless you undo. A third-party .civitai.info file stays where it is.',
    )
    expect(toasts.toasts.value.at(-1)).toMatchObject({ message: 'Deleted "A".', action: { label: 'Undo' } })
  })

  it('with retention the confirm says how long it is kept; the Undo toast stays', async () => {
    useAppSettings().settings.value = { trash_retention_days: 30 }
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    queuePlan(fetchMock)
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: A }))
    await actions().deleteItems([item('a')])
    expect(confirm.seen[0].message).toContain('are kept in Recently deleted for 30 days')
    expect(toasts.toasts.value.at(-1)).toMatchObject({ message: 'Deleted "A". Kept in Recently deleted for 30 days.', action: { label: 'Undo' } })

    queuePlan(fetchMock)
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: B, results: [{ file_path: 'D:/loras/b.safetensors', success: true }, { file_path: 'D:/loras/c.safetensors', success: true }] }))
    await actions().deleteItems([item('b'), item('c')])
    expect(confirm.seen[1].message).toContain('these 2 models are kept in Recently deleted for 30 days')
    expect(toasts.toasts.value.at(-1)).toMatchObject({ message: 'Deleted 2 models. Kept in Recently deleted for 30 days.', action: { label: 'Undo' } })
  })

  it('a hard delete (batch_id null) says permanently and offers no Undo', async () => {
    useAppSettings().settings.value = { trash_retention_days: 1 }
    stopConfirm = autoConfirm(true).stop
    queuePlan(fetchMock)
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: null }))
    await actions().deleteItems([item('a')])
    expect(toasts.toasts.value.at(-1)?.message).toBe('Deleted "A" permanently (no undo was possible).')
    expect(toasts.toasts.value.at(-1)?.action).toBeUndefined()

    queuePlan(fetchMock)
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: null, results: [{ file_path: 'D:/loras/b.safetensors', success: true }, { file_path: 'D:/loras/c.safetensors', success: true }] }))
    await actions().deleteItems([item('b'), item('c')])
    expect(toasts.toasts.value.at(-1)?.message).toBe('Deleted 2 models permanently (no undo was possible).')
    expect(toasts.toasts.value.at(-1)?.action).toBeUndefined()
  })

  it('recipe deletes follow the same retention wording', async () => {
    useAppSettings().settings.value = { trash_retention_days: 7 }
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    fetchMock.mockResolvedValueOnce(json({ success: true, batch_id: A }))
    const recipe = { id: 'r1', title: 'Neon', file_path: 'D:/recipes/r1.webp' } as RecipeItem
    await useRecipeActions({ removed: vi.fn(), updated: vi.fn(), changed: vi.fn() }).deleteRecipes([recipe])
    expect(confirm.seen[0].message).toContain('kept in Recently deleted for 7 days')
    expect(toasts.toasts.value.at(-1)).toMatchObject({ message: 'Deleted "Neon". Kept in Recently deleted for 7 days.', action: { label: 'Undo' } })
  })
})

describe('folder rename and delete with kept trash (trash_not_empty)', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    setFetch(fetchMock)
  })
  const tools = () => useModelTools(createModelApi('loras'), { changed: vi.fn(), updated: vi.fn() })
  const refusal = { success: false, code: 'trash_not_empty', trash_count: 3, error: '3 deleted item(s) inside this folder are kept in Recently deleted; empty them first' }
  // The rename dry run answers the refusal as a plan item with HTTP 200.
  const refusalPlan = {
    success: true,
    dry_run: true,
    summary: {},
    plan: [{ op: 'rename_folder', source: 'D:/loras/chars', target: null, status: 'conflict', reason: 'trash_not_empty', message: refusal.error }],
  }

  it('classifies the refusal', () => {
    expect(classifyFolderProbe({ success: false, code: 'trash_not_empty', trash_count: 1 })).toBe('trash')
  })

  it('rename: explains, purges the folder trash after the confirm and retries', async () => {
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    fetchMock
      .mockResolvedValueOnce(json(refusalPlan))
      .mockResolvedValueOnce(json(refusal, 409))
      .mockResolvedValueOnce(json({ success: true, purged: 3, results: [] }))
      .mockResolvedValueOnce(json({ success: true, renamed: true, folder: 'people' }))
    await expect(tools().renameFolder('D:/loras/chars', 'people')).resolves.toBeNull()
    expect(confirm.seen[0]).toMatchObject({ title: '"chars" holds deleted items', confirmLabel: 'Empty the trash of this folder and continue', danger: true })
    expect(confirm.seen[0].message).toContain('Recently deleted still keeps 3 items from inside this folder. To rename the folder')
    expect(calls(fetchMock).map((call) => [call.url, call.body])).toEqual([
      ['/api/lm/loras/rename-folder', { folder_path: 'D:/loras/chars', new_name: 'people', dry_run: true }],
      ['/api/lm/loras/rename-folder', { folder_path: 'D:/loras/chars', new_name: 'people' }],
      ['/api/lm/trash/purge', { folder: 'D:/loras/chars' }],
      ['/api/lm/loras/rename-folder', { folder_path: 'D:/loras/chars', new_name: 'people' }],
    ])
  })

  it('rename: Cancel keeps the trash and shows the refusal in the dialog', async () => {
    stopConfirm = autoConfirm(false).stop
    fetchMock.mockResolvedValueOnce(json(refusalPlan)).mockResolvedValueOnce(json(refusal, 409))
    await expect(tools().renameFolder('D:/loras/chars', 'people')).resolves.toBe(refusal.error)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('delete: the dry run refusal shows count and size, then purge, a new dry run and the normal confirm', async () => {
    const confirm = autoConfirm(true)
    stopConfirm = confirm.stop
    fetchMock
      .mockResolvedValueOnce(json({ ...refusal, trash_count: 2, manifest: { model_count: 0, trash_count: 2, trash_bytes: 2048 } }, 409))
      .mockResolvedValueOnce(json({ success: true, purged: 2, results: [] }))
      .mockResolvedValueOnce(json({ success: true, dry_run: true, model_count: 0, file_count: 0, dir_count: 0, restorable: true }))
      .mockResolvedValueOnce(json({ success: true, folder: 'chars' }))
    await expect(tools().deleteFolder('D:/loras/chars', 'chars')).resolves.toBe(true)
    expect(confirm.seen[0].message).toContain('Recently deleted still keeps 2 items (2.0 KB) from inside this folder. To delete the folder')
    expect(confirm.seen[1].title).toBe('Delete folder "chars"?')
    expect(calls(fetchMock).map((call) => [call.url, call.body])).toEqual([
      ['/api/lm/loras/delete-folder', { folder_path: 'D:/loras/chars', dry_run: true }],
      ['/api/lm/trash/purge', { folder: 'D:/loras/chars' }],
      ['/api/lm/loras/delete-folder', { folder_path: 'D:/loras/chars', dry_run: true }],
      ['/api/lm/loras/delete-folder', { folder_path: 'D:/loras/chars' }],
    ])
  })

  it('delete: Cancel purges nothing and deletes nothing', async () => {
    stopConfirm = autoConfirm(false).stop
    fetchMock.mockResolvedValueOnce(json({ ...refusal, manifest: { trash_count: 3, trash_bytes: 10 } }, 409))
    await expect(tools().deleteFolder('D:/loras/chars', 'chars')).resolves.toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('entry points', () => {
  let wrapper: VueWrapper | null = null
  beforeEach(() => {
    setFetch(async (request) => {
      const url = String(request)
      if (url.includes('/api/lm/trash')) return json(listBody([row('one', A)]))
      if (url.includes('unified-folder-tree')) return json({ tree: {} })
      if (url.includes('/list') || url.includes('/recipes')) return json({ items: [], total: 0 })
      if (url.includes('search-tags')) return json({ tags: [] })
      return json({ success: true, queue: [], groups: [], totals: {} })
    })
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  async function mountRail() {
    const router = createRouter({ history: createMemoryHistory(), routes })
    await router.push('/recipes')
    wrapper = mount(AppRail, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }

  it('the command palette opens Recently deleted on any page', async () => {
    await mountRail()
    wrapper!.get('button[aria-label="Search all libraries"]').element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    await new DOMWrapper(document.getElementById('global-search') as HTMLInputElement).setValue('recently')
    await flushPromises()
    const option = body().findAll('[data-group="actions"] [role="option"]').find((o) => o.text().includes('Recently deleted…'))!
    option.element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await vi.waitFor(() => expect(document.querySelector('[data-testid="trash-dialog"]')).not.toBeNull())
    await flushPromises()
    expect(body().get('#trash-dialog-title').text()).toBe('Recently deleted')
    expect(body().findAll('[data-testid="trash-row"]')).toHaveLength(1)
  })

  it('the shared open state (library Tools menu, Settings) mounts the dialog in the rail', async () => {
    await mountRail()
    expect(document.querySelector('[data-testid="trash-dialog"]')).toBeNull()
    useTrashDialog().open.value = true
    await vi.waitFor(() => expect(document.querySelector('[data-testid="trash-dialog"]')).not.toBeNull())
  })
})
