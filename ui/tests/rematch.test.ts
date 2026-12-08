/**
 * Recipe re-match (Phase 10 item 9, second slice): the options dialog, the global run (start, progress polling,
 * 404 end, cancel, 409 attach), the bulk run, the single run, the summary (states, Undo per entry kind, the report).
 * Every backend call goes to a mocked fetch.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import type { RematchMatch } from '@/api/recipes'
import type { RecipeItem } from '@/api/types'
import RematchDialog from '@/components/RematchDialog.vue'
import RematchSummaryDialog from '@/components/RematchSummaryDialog.vue'
import { useActivity } from '@/composables/useActivity'
import { globalRunning, rematchSummary, rematchVersion, REMATCH_POLL_MS, useRematch } from '@/composables/useRematch'
import { useToasts } from '@/composables/useFeedback'
import { isNoop, reportText, summaryState, toSummary } from '@/utils/rematch'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const recipe = (id: string): RecipeItem => ({ id, title: `Recipe ${id}`, file_path: `D:/r/${id}.webp`, file_url: '', folder: '', base_model: '', tags: [], favorite: false, loras: [] })
const jobsForTest = () => useActivity().entries.value.filter((entry) => entry.id.startsWith('job-'))
const L4: RematchMatch[] = [
  { recipe_id: 'a', type: 'lora', entry: 'old_lora', file_name: 'new_lora', lora_index: 2 },
  { recipe_id: 'b', type: 'checkpoint', entry: 'old_ckpt', file_name: 'new_ckpt' },
]

describe('re-match summary helpers', () => {
  it('maps the counters of a run', () => {
    const summary = toSummary('bulk', { matched_entries: 2, matched_recipes: 1, unresolved_entries: 3, errors: 0, l4_matches: L4, total: 5 }, { recipes: [recipe('a')] })
    expect(summary).toMatchObject({ scope: 'bulk', total: 5, matchedEntries: 2, unresolvedEntries: 3, titles: { a: 'Recipe a' } })
    expect(summary.l4Matches).toHaveLength(2)
  })

  it('a no-op is nothing matched, nothing unresolved, no error', () => {
    expect(isNoop(toSummary('global', { total: 4 }))).toBe(true)
    expect(isNoop(toSummary('global', { unresolved_entries: 1 }))).toBe(false)
    expect(isNoop(toSummary('global', {}, { cancelled: true }))).toBe(false)
  })

  it('state: error without matches but errors, warning on review / unresolved / cancelled, success otherwise', () => {
    expect(summaryState(toSummary('global', { errors: 2 }))).toBe('error')
    expect(summaryState(toSummary('global', { matched_entries: 1, errors: 2 }))).toBe('warning')
    expect(summaryState(toSummary('global', { matched_entries: 1, l4_matches: L4 }))).toBe('warning')
    expect(summaryState(toSummary('global', { matched_entries: 1 }, { cancelled: true }))).toBe('warning')
    expect(summaryState(toSummary('global', { matched_entries: 1 }))).toBe('success')
  })

  it('the report lists the counts and the review rows with their undo state', () => {
    const text = reportText(toSummary('bulk', { matched_entries: 2, l4_matches: L4, total: 5 }, { recipes: [recipe('a')] }), new Set([1]))
    expect(text).toContain('Matched entries: 2')
    expect(text).toContain('1. Recipe a | old_lora -> new_lora')
    expect(text).toContain('2. b | old_ckpt -> new_ckpt (Undone)')
  })
})

describe('RematchDialog', () => {
  it('names the scope and sends relaxed only when ticked', async () => {
    const wrapper = mount(RematchDialog, { props: { scope: 'bulk', count: 3 }, attachTo: document.body })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="rematch-scope"]')!.textContent).toContain('3 selected recipes')
    ;(document.body.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit', { cancelable: true }))
    expect(wrapper.emitted('confirm')![0]).toEqual([false])
    const box = document.body.querySelector('input[type="checkbox"]') as HTMLInputElement
    box.click()
    ;(document.body.querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit', { cancelable: true }))
    expect(wrapper.emitted('confirm')![1]).toEqual([true])
    wrapper.unmount()
  })

  it('single and global scope texts', async () => {
    const single = mount(RematchDialog, { props: { scope: 'single', name: 'Alpha' }, attachTo: document.body })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="rematch-scope"]')!.textContent).toContain('"Alpha"')
    single.unmount()
    const all = mount(RematchDialog, { props: { scope: 'global' }, attachTo: document.body })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="rematch-scope"]')!.textContent).toContain('All recipes')
    all.unmount()
  })
})

describe('re-match runs', () => {
  const fetchMock = vi.fn()
  const toasts = useToasts()
  const calls = () => (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => `${init?.method ?? 'GET'} ${url}`)
  const bodies = () => (fetchMock.mock.calls as [string, RequestInit][]).map(([, init]) => (init?.body ? JSON.parse(String(init.body)) : undefined))

  beforeEach(() => {
    vi.useFakeTimers()
    fetchMock.mockReset()
    toasts.toasts.value = []
    rematchSummary.value = null
    setFetch(fetchMock)
  })
  afterEach(() => {
    vi.useRealTimers()
    setFetch(null)
  })

  const tick = async (ms = REMATCH_POLL_MS) => {
    await vi.advanceTimersByTimeAsync(ms)
  }

  it('global: starts with relaxed, polls into a job, ends on completed with the summary and a reload signal', async () => {
    const version = rematchVersion.value
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'processing', current: 2, total: 10, recipe_name: 'Alpha' } }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'completed', total: 10, matched_entries: 4, matched_recipes: 3, unresolved_entries: 1, l4_matches: L4 } }))
    await useRematch().runGlobal(true)
    expect(calls()[0]).toBe('POST /api/lm/recipes/rematch')
    expect(bodies()[0]).toEqual({ relaxed: true })
    expect(globalRunning.value).toBe(true)
    await tick(0)
    const job = jobsForTest()[0]
    expect(job.detail).toContain('2 / 10')
    expect(job.detail).toContain('Alpha')
    expect(job.percent).toBe(20)
    expect(job.cancel).toBeTypeOf('function')
    await tick()
    expect(globalRunning.value).toBe(false)
    expect(rematchSummary.value).toMatchObject({ scope: 'global', matchedEntries: 4, cancelled: false })
    expect(rematchSummary.value!.l4Matches).toHaveLength(2)
    expect(rematchVersion.value).toBe(version + 1)
    expect(jobsForTest()[0].status).toBe('done')
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('global: a completed run that did nothing only toasts', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'completed', total: 7 } }))
    await useRematch().runGlobal(false)
    await tick(0)
    expect(rematchSummary.value).toBeNull()
    expect(toasts.toasts.value.at(-1)!.message).toContain('nothing to match')
  })

  it('global: a cancelled run reports its partial counts as cancelled', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'cancelled', current: 3, total: 10, matched_entries: 1, matched_recipes: 1 } }))
    await useRematch().runGlobal(false)
    await tick(0)
    expect(rematchSummary.value).toMatchObject({ cancelled: true, matchedEntries: 1 })
  })

  it('global: the job cancel button posts cancel-rematch', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'processing', current: 1, total: 5, recipe_name: 'A' } }))
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'cancelled', total: 5, current: 1 } }))
    await useRematch().runGlobal(false)
    await tick(0)
    jobsForTest()[0].cancel!()
    await tick(0)
    expect(calls()).toContain('POST /api/lm/recipes/cancel-rematch')
    await tick()
    expect(globalRunning.value).toBe(false)
  })

  it('global: a 404 after the run was seen ends the job without a summary', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'processing', current: 1, total: 2, recipe_name: 'A' } }))
      .mockResolvedValueOnce(json({ success: false, message: 'No rematch in progress' }, 404))
    await useRematch().runGlobal(false)
    await tick(0)
    await tick()
    expect(globalRunning.value).toBe(false)
    expect(rematchSummary.value).toBeNull()
    expect(jobsForTest()[0].status).toBe('done')
  })

  it('global: 404s before the first progress are tolerated for a moment', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: false }, 404))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'processing', current: 1, total: 2, recipe_name: 'A' } }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'completed', total: 2, matched_entries: 1, matched_recipes: 1 } }))
    await useRematch().runGlobal(false)
    await tick(0)
    expect(globalRunning.value).toBe(true)
    await tick()
    await tick()
    expect(rematchSummary.value).toMatchObject({ matchedEntries: 1 })
  })

  it('global: a 409 on start says so and attaches to the running run', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: false, error: 'Recipe rematch already in progress' }, 409))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'processing', current: 4, total: 8, recipe_name: 'B' } }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'completed', total: 8, matched_entries: 0, unresolved_entries: 2 } }))
    await useRematch().runGlobal(false)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['A re-match is already running.', 'Re-matching recipes'])
    expect(globalRunning.value).toBe(true)
    await tick(0)
    expect(jobsForTest()[0].detail).toContain('4 / 8')
    expect(toasts.toasts.value.at(-1)!.progress).toMatchObject({ percent: 50 })
    await tick()
    expect(rematchSummary.value).toMatchObject({ unresolvedEntries: 2 })
  })

  it('global: an error status ends the job as failed with a toast', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ success: true }))
      .mockResolvedValueOnce(json({ success: true, progress: { status: 'error', error: 'boom' } }))
    await useRematch().runGlobal(false)
    await tick(0)
    expect(jobsForTest()[0].status).toBe('failed')
    expect(toasts.toasts.value.at(-1)!.message).toContain('boom')
  })

  it('bulk: one POST with the ids and relaxed, the returned recipes patch their rows, the summary opens', async () => {
    const patched = vi.fn()
    fetchMock.mockResolvedValueOnce(json({ success: true, total: 2, matched_entries: 1, matched_recipes: 1, unresolved_entries: 0, recipes: [recipe('a')], l4_matches: [L4[0]] }))
    const rematch = useRematch()
    await expect(rematch.runBulk([recipe('a'), recipe('b')], true, patched)).resolves.toBe(true)
    expect(calls()).toEqual(['POST /api/lm/recipes/rematch-bulk'])
    expect(bodies()[0]).toEqual({ recipe_ids: ['a', 'b'], relaxed: true })
    expect(patched).toHaveBeenCalledWith([expect.objectContaining({ id: 'a' })])
    expect(rematchSummary.value).toMatchObject({ scope: 'bulk', total: 2, titles: { a: 'Recipe a' } })
    expect(rematch.busy.value).toBe(false)
  })

  it('bulk: 409 and errors report and keep the dialog (false)', async () => {
    fetchMock.mockResolvedValueOnce(json({ success: false, error: 'busy' }, 409))
    const rematch = useRematch()
    await expect(rematch.runBulk([recipe('a')], false, vi.fn())).resolves.toBe(false)
    expect(toasts.toasts.value.at(-1)!.message).toBe('A re-match is already running.')
    fetchMock.mockResolvedValueOnce(json({ success: false, error: 'kaput' }, 500))
    await expect(rematch.runBulk([recipe('a')], false, vi.fn())).resolves.toBe(false)
    expect(toasts.toasts.value.at(-1)!.message).toContain('kaput')
  })

  it('single: sends relaxed, a plain result is the short toast, a filename match opens the summary', async () => {
    const rematch = useRematch()
    fetchMock.mockResolvedValueOnce(json({ success: true, matched_entries: 1, unresolved_entries: 0 }))
    await expect(rematch.runSingle(recipe('a'), false)).resolves.toBe(true)
    expect(calls()).toEqual(['POST /api/lm/recipe/a/rematch'])
    expect(bodies()[0]).toEqual({ relaxed: false })
    expect(rematchSummary.value).toBeNull()
    expect(toasts.toasts.value.at(-1)!.message).toContain('1 matched')
    fetchMock.mockResolvedValueOnce(json({ success: true, matched_entries: 1, l4_matches: [L4[0]], recipe: recipe('a') }))
    await rematch.runSingle(recipe('a'), true)
    expect(bodies()[1]).toEqual({ relaxed: true })
    expect(rematchSummary.value).toMatchObject({ scope: 'single' })
  })
})

describe('RematchSummaryDialog', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    setFetch(fetchMock)
  })
  afterEach(() => {
    setFetch(null)
    document.body.innerHTML = ''
  })

  it('shows the four counts, the review rows and the cancelled note', async () => {
    const summary = toSummary('global', { matched_entries: 3, matched_recipes: 2, unresolved_entries: 1, errors: 0, l4_matches: L4, total: 9 }, { cancelled: true })
    const wrapper = mount(RematchSummaryDialog, { props: { summary }, attachTo: document.body })
    await flushPromises()
    const body = document.body
    expect(body.querySelector('[data-testid="rematch-summary"]')!.getAttribute('data-state')).toBe('warning')
    expect([...body.querySelectorAll('[data-tile]')].map((tile) => tile.querySelector('dd')!.textContent)).toEqual(['3', '2', '1', '0'])
    expect(body.querySelector('[data-testid="rematch-cancelled"]')).not.toBeNull()
    expect(body.querySelectorAll('[data-row]')).toHaveLength(2)
    wrapper.unmount()
  })

  it('Undo calls the lora restore route with the index and the checkpoint route without one', async () => {
    fetchMock.mockImplementation(async () => json({ success: true }))
    const summary = toSummary('bulk', { matched_entries: 2, l4_matches: L4, total: 2 })
    const wrapper = mount(RematchSummaryDialog, { props: { summary }, attachTo: document.body })
    await flushPromises()
    const rows = () => [...document.body.querySelectorAll('[data-row]')]
    ;(rows()[0].querySelector('button') as HTMLButtonElement).click()
    await flushPromises()
    ;(rows()[1].querySelector('button') as HTMLButtonElement).click()
    await flushPromises()
    await flushPromises()
    const sent = (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => [url, JSON.parse(String(init.body))])
    expect(sent).toEqual([
      ['/api/lm/recipe/lora/restore', { recipe_id: 'a', lora_index: 2 }],
      ['/api/lm/recipe/checkpoint/restore', { recipe_id: 'b' }],
    ])
    expect(rows().map((row) => row.getAttribute('data-undone'))).toEqual(['true', 'true'])
    wrapper.unmount()
  })

  it('a failed Undo keeps the row undoable and toasts', async () => {
    fetchMock.mockResolvedValue(json({ success: false, error: 'gone' }, 404))
    const summary = toSummary('bulk', { matched_entries: 1, l4_matches: [L4[0]], total: 1 })
    const wrapper = mount(RematchSummaryDialog, { props: { summary }, attachTo: document.body })
    await flushPromises()
    ;(document.body.querySelector('[data-row] button') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('[data-row]')!.getAttribute('data-undone')).toBeNull()
    expect(useToasts().toasts.value.at(-1)!.message).toContain('gone')
    wrapper.unmount()
  })
})
