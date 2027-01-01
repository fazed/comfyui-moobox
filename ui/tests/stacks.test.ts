/**
 * Preset stacks: the API client, the pure helpers, the Preset Stacks page (save with revision, 409 reload, reorder,
 * add, delete with a 30 s Undo, trigger words per row with their quick actions and filter, the output line, the stack list with
 * its filter, order and keyboard), the stack send (picker always, mode, client_id, tab_changed) and the shared
 * "Add to preset stack" picker with its tray entry point.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { setFetch } from '@/api/http'
import { errorCode, stacksApi, type Stack, type StackEntryDetail, type StackSummary } from '@/api/stacks'
import type { ModelItem } from '@/api/types'
import SearchCombobox from '@/components/SearchCombobox.vue'
import SendTraySheet from '@/components/SendTraySheet.vue'
import StackPickerDialog from '@/components/StackPickerDialog.vue'
import NodePickerDialog from '@/components/NodePickerDialog.vue'
import StacksPage from '@/pages/StacksPage.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useNodePicker, useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { useSendTray } from '@/composables/useSendTray'
import { STACK_UNDO_MS, useStackPicker } from '@/composables/useStacks'
import { routes } from '@/router'
import { activeWords, addResultText, addTag, stackTags, changedSelection, listStacks, moveEntry, nameError, setWords, splitWords, STACK_LAST_KEY, STACK_SORT_KEY, stackEntryName, stackOutput, storedEntry, syntaxSkippedText, wordCount, wordGroups } from '@/utils/stacks'

const ID = 'a'.repeat(32)

function entry(name: string, overrides: Partial<StackEntryDetail> = {}): StackEntryDetail {
  return {
    sha256: '',
    name,
    strength: 1,
    clip_strength: 1,
    active: true,
    missing: false,
    file_path: `D:/loras/${name}`,
    current_name: name,
    model_name: name.replace(/\.safetensors$/, ''),
    base_model: 'SDXL 1.0',
    preview_url: '',
    trigger_words: [], text_encoder: null,
    ...overrides,
  }
}

interface Call {
  url: string
  method: string
  body: Record<string, unknown> | null
  headers: Record<string, string>
}

interface Backend {
  stack: Stack
  calls: Call[]
  posts: (action: string) => Record<string, unknown>[]
  /** More stacks for the list, next to the open one. */
  others: StackSummary[]
  /** The "used" note answers HTTP 500. */
  usedFails: boolean
  /** Answers the next update with this error instead. */
  failNext: { status: number; code: string } | null
  registry: Record<string, unknown>
  sendErrors: { status: number; code: string }[]
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function installBackend(stack: Partial<Stack> = {}): Backend {
  const backend: Backend = {
    stack: { id: ID, name: 'Portrait', created: 1, modified: 1, revision: 3, pinned: false, tags: [], last_used: null, previews: [], entries: [entry('a.safetensors', { trigger_words: ['grain', 'film look, 35mm'] }), entry('b.safetensors', { strength: 0.5, clip_strength: 0.8 }), entry('c.safetensors', { missing: true, file_path: null, current_name: null, model_name: '' })], ...stack },
    others: [],
    usedFails: false,
    calls: [],
    posts: (action) => backend.calls.filter((call) => call.method === 'POST' && call.url.endsWith(action)).map((call) => call.body!),
    failNext: null,
    registry: { nodes: { '7': { id: 7, title: 'Lora Loader', type: 1 } }, tab_count: 2, client_id: 'tab-1', workflow_name: 'portrait.json' },
    sendErrors: [],
  }
  const summary = (): StackSummary => ({ id: backend.stack.id, name: backend.stack.name, count: backend.stack.entries.length, missing: backend.stack.entries.filter((e) => e.missing).length, revision: backend.stack.revision, modified: 1,
    pinned: backend.stack.pinned, tags: backend.stack.tags, last_used: backend.stack.last_used, previews: backend.stack.previews })
  setFetch(async (input, init) => {
    const url = String(input).split('?')[0]
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    backend.calls.push({ url, method, body, headers: (init?.headers ?? {}) as Record<string, string> })
    if (url.endsWith('/settings')) return json({ success: true, settings: {} })
    if (url.endsWith('/get-registry')) return json({ success: true, data: backend.registry })
    if (url.endsWith('/update-lora-code')) {
      const error = backend.sendErrors.shift()
      return error ? json({ success: false, error: 'nope', code: error.code }, error.status) : json({ success: true, results: [] })
    }
    if (url.endsWith('/api/lm/stacks') && method === 'GET') return json({ success: true, stacks: [summary(), ...backend.others] })
    if (url.endsWith('/api/lm/stacks') && method === 'POST') {
      backend.stack = { ...backend.stack, id: body.id ?? 'b'.repeat(32), name: body.name, revision: 1, pinned: body.pinned ?? false, tags: body.tags ?? [], last_used: body.last_used ?? null,
        entries: (body.entries ?? []).map((e: StackEntryDetail) => entry(e.name, e)) }
      return json({ success: true, stack: backend.stack })
    }
    if (url.endsWith(`/stacks/${ID}/syntax`)) return json({ success: true, code: '<lora:a:1:1>', skipped: [{ name: 'c.safetensors', reason: 'missing' }] })
    if (url.endsWith(`/stacks/${ID}`)) return json({ success: true, stack: backend.stack })
    if (url.endsWith(`/stacks/${ID}/used`)) {
      if (backend.usedFails) return json({ success: false, error: 'nope' }, 500)
      backend.stack = { ...backend.stack, last_used: 77 }
      return json({ success: true, last_used: 77 })
    }
    const other = backend.others.find((item) => url.endsWith(`/stacks/${item.id}/update`))
    if (other) {
      if (body.revision !== other.revision) return json({ success: false, error: 'stale', code: 'revision_conflict' }, 409)
      Object.assign(other, { pinned: body.pinned ?? other.pinned })
      return json({ success: true, stack: { ...other, created: 1, entries: [] } })
    }
    if (url.endsWith(`/stacks/${ID}/update`)) {
      if (backend.failNext) {
        const error = backend.failNext
        backend.failNext = null
        backend.stack = { ...backend.stack, revision: backend.stack.revision + 5 }
        return json({ success: false, error: 'conflict', code: error.code, revision: backend.stack.revision }, error.status)
      }
      if (body.revision !== backend.stack.revision) return json({ success: false, error: 'stale', code: 'revision_conflict' }, 409)
      const entries = body.entries ? body.entries.map((e: StackEntryDetail) => ({ ...backend.stack.entries.find((old) => old.name === e.name)!, ...e })) : backend.stack.entries
      backend.stack = { ...backend.stack, name: body.name ?? backend.stack.name, entries, pinned: body.pinned ?? backend.stack.pinned, tags: body.tags ?? backend.stack.tags, revision: backend.stack.revision + Number('name' in body || 'entries' in body) }
      return json({ success: true, stack: backend.stack })
    }
    if (url.endsWith(`/stacks/${ID}/add`)) {
      const added = body.file_paths.map((path: string) => path.split('/').pop())
      backend.stack = { ...backend.stack, entries: [...backend.stack.entries, ...added.map((name: string) => entry(name))], revision: backend.stack.revision + 1 }
      return json({ success: true, stack: backend.stack, added, skipped: [] })
    }
    if (url.endsWith(`/stacks/${ID}/delete`)) return json({ success: true, stack: { id: ID, name: backend.stack.name, created: 1, entries: [], pinned: backend.stack.pinned, tags: backend.stack.tags, last_used: backend.stack.last_used } })
    return json({ success: true, queue: [], groups: [], totals: {} })
  })
  return backend
}

const body = () => new DOMWrapper(document.body)
let wrapper: VueWrapper | null = null

async function mountPage(path = `/stacks?open=${ID}`): Promise<{ page: VueWrapper; router: Router }> {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  wrapper = mount(StacksPage, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return { page: wrapper, router }
}

beforeEach(() => {
  window.localStorage.clear()
  useAppSettings().settings.value = {}
  useToasts().toasts.value = []
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  useNodePicker().pickerState.value?.resolve(null)
  useConfirm().confirmState.value?.resolve(false)
  useStackPicker().close()
  vi.useRealTimers()
  setFetch(null)
  document.body.innerHTML = ''
})

describe('stacks API', () => {
  it('uses the stack routes with the client header and answers the stack', async () => {
    const backend = installBackend()
    expect((await stacksApi.list())[0].name).toBe('Portrait')
    expect((await stacksApi.get(ID)).revision).toBe(3)
    await stacksApi.update(ID, { revision: 3, name: 'Close-up' })
    const result = await stacksApi.add(ID, ['D:/loras/d.safetensors'])
    expect(result.added).toEqual(['d.safetensors'])
    expect((await stacksApi.syntax(ID)).skipped).toHaveLength(1)
    const update = backend.calls.find((call) => call.url.endsWith('/update'))!
    expect(update.url).toMatch(/\/api\/lm\/stacks\/a{32}\/update$/)
    expect(update.headers['X-LM-Client']).toBe('lm-ui')
    expect(update.body).toEqual({ revision: 3, name: 'Close-up' })
    expect(backend.posts('/add')[0]).toEqual({ file_paths: ['D:/loras/d.safetensors'] })
  })

  it('reads the error code of a refused request', async () => {
    const backend = installBackend()
    backend.failNext = { status: 409, code: 'name_taken' }
    const error = await stacksApi.update(ID, { revision: 3, name: 'x' }).catch((err) => err)
    expect(errorCode(error)).toBe('name_taken')
    expect(errorCode(new Error('plain'))).toBeNull()
  })
})

describe('stack helpers', () => {
  it('moves an entry and clamps the target', () => {
    expect(moveEntry(['a', 'b', 'c'], 0, 2)).toEqual(['b', 'c', 'a'])
    expect(moveEntry(['a', 'b', 'c'], 2, -5)).toEqual(['c', 'a', 'b'])
    expect(moveEntry(['a', 'b'], 1, 1)).toEqual(['a', 'b'])
  })

  it('names a library LoRA like the manager: library-relative with extension', () => {
    expect(stackEntryName({ folder: 'style/ink', file_path: 'D:/loras/style/ink/x.safetensors' })).toBe('style/ink/x.safetensors')
    expect(stackEntryName({ folder: '', file_path: 'D:\\loras\\y.safetensors' })).toBe('y.safetensors')
  })

  it('describes skipped LoRAs and checks names', () => {
    expect(syntaxSkippedText([])).toBe('')
    expect(syntaxSkippedText([{ name: 'a', reason: 'inactive' }, { name: 'b', reason: 'missing' }])).toBe('Left out: 1 switched off, 1 not in the library.')
    expect(addResultText('S', 2, [{ reason: 'duplicate' }])).toBe('Added 2 to S. Left out: 1 already in the stack.')
    expect(nameError('  ')).toBe('Enter a name.')
    expect(nameError('x'.repeat(101))).toMatch(/100/)
    expect(nameError('ok')).toBeNull()
  })

  it('splits words like logic.split_words', () => {
    expect(splitWords('a, (b, c), d\\, e')).toEqual(['a', '(b, c)', 'd\\, e'])
    expect(splitWords('a, b,, c,,, d', true)).toEqual(['a, b', 'c', 'd'])
  })

  it('reads the word groups with saved choices, new groups on and absent ones kept', () => {
    const selection = { groups: [
      { text: 'gone', active: false, strength: 1, items: [] },
      { text: 'b, c', active: true, strength: 1.2, items: [{ text: 'c', active: false, strength: 0.7 }] },
    ] }
    const view = wordGroups({ trigger_words: [' a ', 'b, c', 'a', ''], selection })
    expect(view.groups).toEqual([
      { text: 'a', active: true, strength: 1, items: [{ text: 'a', active: true }] },
      { text: 'b, c', active: true, strength: 1.2, items: [{ text: 'b', active: true }, { text: 'c', active: false, strength: 0.7 }] },
    ])
    expect(view.absent).toEqual([selection.groups[0]])
    expect(wordCount({ trigger_words: ['a', 'b, c'], selection })).toEqual({ on: 2, total: 3 })
    expect(wordCount({ trigger_words: ['a', 'b, c'] })).toEqual({ on: 3, total: 3 })
    const next = changedSelection({ trigger_words: ['a', 'b, c'], selection }, (groups) => (groups[0].active = false))
    expect(next.groups.map((group) => [group.text, group.active])).toEqual([['a', false], ['b, c', true], ['gone', false]])
    expect(selection.groups[1].items[0].active).toBe(false)
  })

  it('lists the switched-on words and sets many words at once', () => {
    const base = { trigger_words: ['a', 'b, c', 'd'] }
    const selection = changedSelection(base, (groups) => setWords(groups, (g, w, on) => (g === 1 ? w === 1 : !on)))
    expect(selection.groups.map((group) => [group.active, group.items.map((item) => item.active)])).toEqual([[false, [true]], [true, [false, true]], [false, [true]]])
    expect(activeWords({ ...base, selection })).toEqual(['c'])
    expect(activeWords(base)).toEqual(['a', 'b', 'c', 'd'])
    // A group without a word on is switched off and keeps its choices; on again brings them back.
    const off = changedSelection({ ...base, selection }, (groups) => setWords(groups, () => false))
    expect(off.groups[1]).toMatchObject({ active: false, items: [{ active: false }, { active: true }] })
  })

  it('writes the trigger_words text like the Load LoRA Stack node', () => {
    const selection = { groups: [
      { text: 'a', active: false, strength: 1, items: [{ text: 'a', active: true }] },
      { text: 'b, c', active: true, strength: 1.2, items: [{ text: 'b', active: true, strength: 0.7 }, { text: 'c', active: true }] },
      { text: 'd, e', active: true, strength: 1, items: [{ text: 'd', active: false }, { text: 'e', active: false }] },
    ] }
    const words = ['a', 'b, c', 'd, e', 'f']
    expect(stackOutput([
      entry('one', { trigger_words: words, selection }),
      entry('two', { trigger_words: [' f ', 'g, h', ''] }),
      entry('off', { trigger_words: ['x'], active: false }),
      entry('gone', { trigger_words: ['y'], missing: true }),
    ])).toBe('((b:0.7), c:1.2),, f,, g, h')
    expect(stackOutput([entry('none')])).toBe('')
  })

  it('filters the stack list by every typed word and orders it', () => {
    const stack = (name: string, count: number, modified: number, more: Partial<StackSummary> = {}): StackSummary => ({ id: name, name, count, missing: 0, revision: 1, modified, pinned: false, tags: [], last_used: null, previews: [], ...more })
    const stacks = [stack('Anime base', 3, 10), stack('Detailers', 9, 30, { missing: 1 }), stack('Pony anime chars', 5, 20)]
    const names = (...args: Parameters<typeof listStacks>) => listStacks(...args).map((item) => item.name)
    expect(names(stacks, 'name')).toEqual(['Anime base', 'Detailers', 'Pony anime chars'])
    expect(names(stacks, 'name', { query: ' ANIME  pony ' })).toEqual(['Pony anime chars'])
    expect(names(stacks, 'modified', { query: 'anime' })).toEqual(['Pony anime chars', 'Anime base'])
    expect(names(stacks, 'count')).toEqual(['Detailers', 'Pony anime chars', 'Anime base'])
    expect(names(stacks, 'name', { onlyMissing: true })).toEqual(['Detailers'])
    expect(stacks.map((item) => item.name)).toEqual(['Anime base', 'Detailers', 'Pony anime chars'])
  })

  it('puts pinned stacks first, orders by last use and filters by tags', () => {
    const stack = (name: string, modified: number, more: Partial<StackSummary> = {}): StackSummary => ({ id: name, name, count: 1, missing: 0, revision: 1, modified, pinned: false, tags: [], last_used: null, previews: [], ...more })
    const stacks = [
      stack('A', 10, { tags: ['Anime', 'style'] }),
      stack('B', 40, { last_used: 5, tags: ['anime'] }),
      stack('C', 30, { last_used: 9 }),
      stack('D', 20, { pinned: true, tags: ['Pony', 'style'] }),
      stack('E', 50, { last_used: 5 }),
    ]
    const names = (...args: Parameters<typeof listStacks>) => listStacks(...args).map((item) => item.name)
    expect(names(stacks, 'name')).toEqual(['D', 'A', 'B', 'C', 'E'])
    // Never used comes last, by the last edit; equal times too.
    expect(names(stacks, 'used')).toEqual(['D', 'C', 'E', 'B', 'A'])
    expect(names(stacks, 'modified')).toEqual(['D', 'E', 'B', 'C', 'A'])
    expect(names(stacks, 'name', { onlyPinned: true })).toEqual(['D'])
    expect(names(stacks, 'name', { tags: ['anime'] })).toEqual(['A', 'B'])
    expect(names(stacks, 'name', { tags: ['ANIME', 'style'] })).toEqual(['A'])
    expect(names(stacks, 'name', { query: 'pon' })).toEqual(['D'])
    expect(names(stacks, 'name', { query: 'sty', tags: ['anime'] })).toEqual(['A'])
    expect(stackTags(stacks)).toEqual([{ tag: 'Anime', count: 2 }, { tag: 'Pony', count: 1 }, { tag: 'style', count: 2 }])
    expect(addTag(['a'], '  New   tag ')).toEqual(['a', 'New tag'])
    expect(addTag(['Anime'], 'anime')).toEqual(['Anime'])
    expect(addTag(['a'], '  ')).toEqual(['a'])
    expect(addTag(Array.from({ length: 20 }, (_, index) => `t${index}`), 'more')).toHaveLength(20)
    expect(addTag([], 'x'.repeat(50))[0]).toHaveLength(40)
  })

  it('stores the selection only when the entry has one', () => {
    const base = entry('a.safetensors', { trigger_words: ['x'] })
    expect(storedEntry(base)).toEqual({ sha256: '', name: 'a.safetensors', strength: 1, clip_strength: 1, active: true })
    expect(storedEntry({ ...base, selection: { groups: [] } }).selection).toEqual({ groups: [] })
  })
})

describe('Preset Stacks page', () => {
  it('opens the stack of ?open=, marks the missing LoRA and links equal strengths', async () => {
    installBackend()
    const { page } = await mountPage()
    expect(page.get('#stack-title').text()).toBe('Portrait')
    expect(page.get('[data-testid="stack-list"] [aria-current="true"]').text()).toContain('Portrait')
    expect(page.get('[data-testid="stack-row-2"]').text()).toContain('Not in the library')
    expect(page.get('[data-testid="stack-row-0-link"]').attributes('aria-pressed')).toBe('true')
    expect(page.get('[data-testid="stack-row-1-link"]').attributes('aria-pressed')).toBe('false')
    expect(page.get('[data-testid="stack-row-0-clip"]').attributes('disabled')).toBeDefined()
  })

  it('marks only a LoRA that is known to have no text encoder part', async () => {
    const files = [entry('a.safetensors', { text_encoder: false }), entry('b.safetensors', { text_encoder: true }), entry('c.safetensors', { text_encoder: null })]
    installBackend({ entries: files })
    const { page } = await mountPage()
    expect(files.map((_, index) => page.find(`[data-testid="stack-row-${index}-no-clip"]`).exists())).toEqual([true, false, false])
    expect(page.get('[data-testid="stack-row-0-no-clip"]').attributes('title')).toContain('no text encoder part')
  })

  it('names every control of the rows', async () => {
    installBackend()
    const { page } = await mountPage()
    for (const control of page.get('[data-testid="stack-entries"]').findAll('button, input')) {
      expect(control.attributes('aria-label')?.trim()).toBeTruthy()
    }
    expect(page.get('[data-testid="stack-row-0-active"]').attributes('role')).toBe('switch')
  })

  it('saves a switch with the revision, and a linked model strength moves the CLIP strength too', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-active"]').setValue(false)
    await flushPromises()
    const first = backend.posts('/update')[0]
    expect(first.revision).toBe(3)
    expect((first.entries as StackEntryDetail[])[0]).toEqual({ sha256: '', name: 'a.safetensors', strength: 1, clip_strength: 1, active: false })
    expect(Object.keys(first)).toEqual(['revision', 'entries'])
    await page.get('[data-testid="stack-row-0-strength"]').setValue('0.6')
    await page.get('[data-testid="stack-row-0-strength"]').trigger('change')
    await flushPromises()
    const second = backend.posts('/update')[1]
    expect(second.revision).toBe(4)
    expect((second.entries as StackEntryDetail[])[0]).toMatchObject({ strength: 0.6, clip_strength: 0.6 })
  })

  it('shows the trigger words collapsed with a count and saves a switched word with the revision', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    const toggle = page.get('[data-testid="stack-row-0-words-toggle"]')
    expect(toggle.text()).toContain('3/3 words')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(page.find('[data-testid="stack-row-0-words"]').exists()).toBe(false)
    expect(page.find('[data-testid="stack-row-1-words-toggle"]').exists()).toBe(false)
    await toggle.trigger('click')
    const block = page.get('[data-testid="stack-row-0-words"]')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(toggle.attributes('aria-controls')).toBe(block.attributes('id'))
    for (const control of block.findAll('button, input')) expect(control.attributes('aria-label')?.trim()).toBeTruthy()
    expect(block.get('[aria-label="Trigger word grain"]').attributes('aria-pressed')).toBe('true')

    await block.get('[aria-label="Trigger word grain"]').trigger('click')
    await flushPromises()
    const first = backend.posts('/update')[0]
    expect(first.revision).toBe(3)
    expect((first.entries as StackEntryDetail[])[0].selection).toEqual({ groups: [
      { text: 'grain', active: false, strength: 1, items: [{ text: 'grain', active: true }] },
      { text: 'film look, 35mm', active: true, strength: 1, items: [{ text: 'film look', active: true }, { text: '35mm', active: true }] },
    ] })
    expect(page.get('[data-testid="stack-row-0-words-toggle"]').text()).toContain('2/3 words')

    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word 35mm"]').trigger('click')
    await flushPromises()
    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word grain"]').trigger('click')
    await flushPromises()
    const posts = backend.posts('/update')
    expect(posts.map((post) => post.revision)).toEqual([3, 4, 5])
    expect((posts[2].entries as StackEntryDetail[])[0].selection!.groups.map((group) => [group.active, group.items.map((item) => item.active)])).toEqual([[true, [true]], [true, [true, false]]])
    expect(page.get('[data-testid="stack-row-0-words-toggle"]').text()).toContain('2/3 words')

    await page.get('[data-testid="stack-row-0-words"] [role="switch"]').setValue(false)
    await flushPromises()
    expect((backend.posts('/update')[3].entries as StackEntryDetail[])[0].selection!.groups[1].active).toBe(false)
    expect(page.get('[data-testid="stack-row-0-words-toggle"]').text()).toContain('1/3 words')
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    expect(page.find('[data-testid="stack-row-0-words"]').exists()).toBe(false)
  })

  it('names the switched-on words on the closed row and follows a switch', async () => {
    installBackend()
    const { page } = await mountPage()
    const summary = () => page.get('[data-testid="stack-row-0-words-summary"]').text()
    expect(summary()).toBe('grain, film look, 35mm')
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word film look"]').trigger('click')
    await flushPromises()
    expect(summary()).toBe('grain, 35mm')
    await page.get('[data-testid="stack-words-all-off"]').trigger('click')
    await flushPromises()
    expect(summary()).toBe('No words on')
  })

  it('marks a word that is on with more than colour and locks the words of a group that is off', async () => {
    installBackend()
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    const word = (text: string) => page.get(`[data-testid="stack-row-0-words"] [aria-label="Trigger word ${text}"]`)
    expect(word('grain').find('svg.invisible').exists()).toBe(false)
    await word('grain').trigger('click')
    await flushPromises()
    expect(word('grain').find('svg.invisible').exists()).toBe(true)
    expect(word('grain').classes()).toContain('border-dashed')
    expect(word('35mm').attributes('disabled')).toBeUndefined()
    await page.get('[data-testid="stack-row-0-words"] [role="switch"]').setValue(false)
    await flushPromises()
    expect(word('35mm').attributes('disabled')).toBeDefined()
    expect(page.get('[data-testid="stack-row-0-words"] [role="group"]').text()).toContain('Group 0/2')
  })

  it('switches all words on, off and around in one save each', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    const saved = () => (backend.posts('/update').at(-1)!.entries as StackEntryDetail[])[0].selection!.groups.map((group) => [group.active, group.items.map((item) => item.active)])
    await page.get('[data-testid="stack-words-all-off"]').trigger('click')
    await flushPromises()
    expect(saved()).toEqual([[false, [true]], [false, [true, true]]])
    expect(page.get('[data-testid="stack-row-0-words-toggle"]').text()).toContain('0/3 words')
    await page.get('[data-testid="stack-words-all-on"]').trigger('click')
    await flushPromises()
    expect(saved()).toEqual([[true, [true]], [true, [true, true]]])
    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word 35mm"]').trigger('click')
    await flushPromises()
    await page.get('[data-testid="stack-words-invert"]').trigger('click')
    await flushPromises()
    expect(saved()).toEqual([[false, [true]], [true, [false, true]]])
    expect(backend.posts('/update').map((post) => post.revision)).toEqual([3, 4, 5, 6])
  })

  it('offers a word filter for a LoRA with many words and lets the buttons change the shown words only', async () => {
    const words = ['style', 'cow ears, cow tail, cow print, bell', 'barn, hay, field', 'cowbell', 'sky']
    const backend = installBackend({ entries: [entry('a.safetensors', { trigger_words: words }), entry('b.safetensors', { trigger_words: ['one'] })] })
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    await page.get('[data-testid="stack-row-1-words-toggle"]').trigger('click')
    expect(page.find('[data-testid="stack-row-1-words"] [data-testid="stack-words-filter"]').exists()).toBe(false)
    const block = page.get('[data-testid="stack-row-0-words"]')
    await block.get('[data-testid="stack-words-filter"]').setValue('COW')
    expect(block.findAll('button[aria-pressed]').map((button) => button.text())).toEqual(['cow ears', 'cow tail', 'cow print', 'cowbell'])
    expect(block.text()).toContain('The buttons change the 4 words shown.')
    await block.get('[data-testid="stack-words-all-off"]').trigger('click')
    await flushPromises()
    const selection = (backend.posts('/update')[0].entries as StackEntryDetail[])[0].selection!
    expect(activeWords({ trigger_words: words, selection })).toEqual(['style', 'bell', 'barn', 'hay', 'field', 'sky'])
    await block.get('[data-testid="stack-words-filter"]').setValue('zzz')
    expect(block.text()).toContain('No word matches the filter.')
    // Escape empties the filter first, then closes the words and gives the focus back to the row.
    await block.get('[data-testid="stack-words-filter"]').trigger('keydown', { key: 'Escape' })
    expect(block.findAll('button[aria-pressed]')).toHaveLength(10)
    await block.get('[data-testid="stack-words-filter"]').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(page.find('[data-testid="stack-row-0-words"]').exists()).toBe(false)
    expect(document.activeElement).toBe(page.get('[data-testid="stack-row-0-words-toggle"]').element)
  })

  it('shows the trigger_words text of the stack, follows every switch and copies it', async () => {
    installBackend()
    const { page } = await mountPage()
    const text = () => page.get('[data-testid="stack-output-text"]').text()
    expect(text()).toBe('grain,, film look, 35mm')
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word grain"]').trigger('click')
    await flushPromises()
    expect(text()).toBe('film look, 35mm')
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    await page.get('[data-testid="stack-output-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('film look, 35mm')
    expect(useToasts().toasts.value.at(-1)?.message).toBe('Trigger words copied.')
    await page.get('[data-testid="stack-row-0-active"]').setValue(false)
    await flushPromises()
    expect(text()).toBe('No trigger words are switched on.')
    expect(page.get('[data-testid="stack-output-copy"]').attributes('disabled')).toBeDefined()
  })

  it('sums up the open stack', async () => {
    installBackend()
    const { page } = await mountPage()
    expect(page.get('[data-testid="stack-summary"]').text()).toContain('3 LoRAs, 2 on')
    expect(page.get('[data-testid="stack-summary"]').text()).toContain('1 missing')
  })

  describe('stack list', () => {
    const other = (id: string, name: string, count: number, modified: number, missing = 0, more: Partial<StackSummary> = {}): StackSummary =>
      ({ id: id.repeat(32), name, count, missing, revision: 1, modified, pinned: false, tags: [], last_used: null, previews: [], ...more })

    async function mountList() {
      const backend = installBackend()
      backend.others = [other('c', 'Anime base', 9, 50), other('d', 'Pony chars', 5, 90, 2), other('e', 'Zeta', 1, 20)]
      const mounted = await mountPage()
      const names = () => mounted.page.findAll('[data-testid="stack-item-name"]').map((name) => name.text())
      return { ...mounted, backend, names }
    }

    it('shows count, date and warning per stack and filters by the typed words', async () => {
      const { page, names } = await mountList()
      expect(names()).toEqual(['Portrait', 'Anime base', 'Pony chars', 'Zeta'])
      expect(page.get('[data-testid="stack-count"]').text()).toBe('4 stacks')
      const pony = page.get(`[data-testid="stack-item-${'d'.repeat(32)}"]`)
      expect(pony.text()).toContain('5 LoRAs')
      expect(pony.attributes('aria-label')).toBe('Pony chars, 5 LoRAs, 2 missing')
      await page.get('[data-testid="stack-filter"]').setValue('a an')
      expect(names()).toEqual(['Anime base'])
      expect(page.get('[data-testid="stack-count"]').text()).toBe('1 of 4 stacks')
      await page.get('[data-testid="stack-filter"]').setValue('nothing')
      expect(page.get('[data-testid="stack-list"]').text()).toContain('No stack matches the filter.')
      await page.get('[data-testid="stack-show-all"]').trigger('click')
      expect(names()).toHaveLength(4)
      expect(document.activeElement?.id).toBe('stack-filter')
    })

    it('orders the list, remembers the order and shows the stacks with missing LoRAs alone', async () => {
      const { page, names } = await mountList()
      await page.get('[data-testid="stack-sort"]').setValue('modified')
      expect(names()).toEqual(['Pony chars', 'Anime base', 'Zeta', 'Portrait'])
      expect(window.localStorage.getItem(STACK_SORT_KEY)).toBe('modified')
      await page.get('[data-testid="stack-sort"]').setValue('count')
      expect(names()).toEqual(['Anime base', 'Pony chars', 'Portrait', 'Zeta'])
      await page.get('[data-testid="stack-only-missing"]').trigger('click')
      expect(page.get('[data-testid="stack-only-missing"]').attributes('aria-pressed')).toBe('true')
      expect(names()).toEqual(['Pony chars', 'Portrait'])
      wrapper!.unmount()
      wrapper = null
      const again = await mountList()
      expect((again.page.get('[data-testid="stack-sort"]').element as HTMLSelectElement).value).toBe('count')
    })

    it('is one Tab stop with arrow keys, and the filter box opens the first match with Enter', async () => {
      const { page, router } = await mountList()
      const rows = () => page.findAll('[data-stack-row]')
      expect(rows().map((row) => row.attributes('tabindex'))).toEqual(['0', '-1', '-1', '-1'])
      await page.get('[data-testid="stack-filter"]').trigger('keydown', { key: 'ArrowDown' })
      expect(document.activeElement).toBe(rows()[0].element)
      await rows()[0].trigger('keydown', { key: 'ArrowDown' })
      expect(document.activeElement).toBe(rows()[1].element)
      await rows()[1].trigger('focus')
      expect(rows().map((row) => row.attributes('tabindex'))).toEqual(['-1', '0', '-1', '-1'])
      await rows()[1].trigger('keydown', { key: 'End' })
      expect(document.activeElement).toBe(rows()[3].element)
      await rows()[3].trigger('keydown', { key: 'Home' })
      await rows()[0].trigger('keydown', { key: 'ArrowUp' })
      expect(document.activeElement?.id).toBe('stack-filter')
      await page.get('[data-testid="stack-filter"]').setValue('zet')
      await page.get('[data-testid="stack-filter"]').trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(router.currentRoute.value.query.open).toBe('e'.repeat(32))
      await page.get('[data-testid="stack-filter"]').trigger('keydown', { key: 'Escape' })
      expect(rows()).toHaveLength(4)
    })

    it('pins the open stack from its header, sending the pin alone, and moves it to the top of the list', async () => {
      const { page, backend, names } = await mountList()
      const pin = () => page.get('[data-testid="stack-pin"]')
      expect(pin().attributes('aria-pressed')).toBe('false')
      expect(names()[0]).toBe('Portrait')
      await page.get('[data-testid="stack-sort"]').setValue('count')
      expect(names()).toEqual(['Anime base', 'Pony chars', 'Portrait', 'Zeta'])
      await pin().trigger('click')
      await flushPromises()
      expect(backend.posts('/update')[0]).toEqual({ revision: 3, pinned: true })
      expect(pin().attributes('aria-pressed')).toBe('true')
      expect(pin().text()).toBe('Pinned')
      expect(names()).toEqual(['Portrait', 'Anime base', 'Pony chars', 'Zeta'])
      expect(page.get(`[data-testid="stack-item-${ID}"]`).attributes('aria-label')).toBe('Portrait, 3 LoRAs, 1 missing, pinned')
      expect(page.get(`[data-testid="stack-item-pin-${ID}"]`).attributes('aria-pressed')).toBe('true')
      // The pin of the open stack in its list row takes the same save queue.
      await page.get(`[data-testid="stack-item-pin-${ID}"]`).trigger('click')
      await flushPromises()
      expect(backend.posts('/update')[1]).toEqual({ revision: 3, pinned: false })
      // An edit of the LoRAs sends the LoRAs alone, so a pin or tag set in another tab stays.
      await page.get('[data-testid="stack-row-0-active"]').setValue(false)
      await flushPromises()
      expect(Object.keys(backend.posts('/update')[2])).toEqual(['revision', 'entries'])
      expect(backend.posts('/update')[2].revision).toBe(3)
      await pin().trigger('click')
      await flushPromises()
      expect(backend.posts('/update')[3]).toEqual({ revision: 4, pinned: true })
    })

    it('pins another stack from its list row, shows the pinned ones alone and reloads a stale row', async () => {
      const { page, backend, names } = await mountList()
      expect(page.find('[data-testid="stack-only-pinned"]').exists()).toBe(false)
      const zeta = `[data-testid="stack-item-pin-${'e'.repeat(32)}"]`
      expect(page.get(zeta).attributes('tabindex')).toBe('-1')
      await page.get(zeta).trigger('click')
      await flushPromises()
      expect(backend.calls.find((call) => call.url.endsWith(`/stacks/${'e'.repeat(32)}/update`))!.body).toEqual({ revision: 1, pinned: true })
      expect(names()).toEqual(['Zeta', 'Portrait', 'Anime base', 'Pony chars'])
      expect(page.get('#stack-title').text()).toBe('Portrait')
      await page.get('[data-testid="stack-only-pinned"]').trigger('click')
      expect(page.get('[data-testid="stack-only-pinned"]').attributes('aria-pressed')).toBe('true')
      expect(names()).toEqual(['Zeta'])
      expect(page.get('[data-testid="stack-count"]').text()).toBe('1 of 4 stacks')
      await page.get('[data-testid="stack-only-pinned"]').trigger('click')
      // Another tab changed Pony chars: its row is stale, so nothing is pinned and the list loads again.
      backend.others[1].revision = 9
      const lists = () => backend.calls.filter((call) => call.method === 'GET' && call.url.endsWith('/api/lm/stacks')).length
      const before = lists()
      await page.get(`[data-testid="stack-item-pin-${'d'.repeat(32)}"]`).trigger('click')
      await flushPromises()
      expect(lists()).toBe(before + 1)
      expect(useToasts().toasts.value.at(-1)).toMatchObject({ kind: 'warning', message: expect.stringContaining('changed elsewhere') })
      expect(names()).toEqual(['Zeta', 'Portrait', 'Anime base', 'Pony chars'])
    })

    it('edits the tags of the open stack and suggests the tags of the others', async () => {
      const backend = installBackend({ tags: ['portrait'] })
      backend.others = [other('c', 'Anime base', 9, 50, 0, { tags: ['Anime', 'style'] }), other('d', 'Pony chars', 5, 90, 0, { tags: ['anime', 'Portrait'] })]
      const { page } = await mountPage()
      const tags = () => page.get('[data-testid="stack-tags"]')
      const chips = () => tags().findAll('.lm-chip').map((chip) => chip.text())
      expect(chips()).toEqual(['portrait'])
      expect(tags().findAll('datalist option').map((option) => option.attributes('value'))).toEqual(['Anime', 'style'])
      for (const control of tags().findAll('button, input')) expect(control.attributes('aria-label')?.trim()).toBeTruthy()
      const input = () => page.get('[data-testid="stack-tag-input"]')
      await input().setValue('  Soft   light ')
      await input().trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(backend.posts('/update')[0]).toEqual({ revision: 3, tags: ['portrait', 'Soft light'] })
      expect(chips()).toEqual(['portrait', 'Soft light'])
      expect((input().element as HTMLInputElement).value).toBe('')
      await input().setValue('PORTRAIT')
      await input().trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(backend.posts('/update')).toHaveLength(1)
      await input().setValue('one, two,')
      await flushPromises()
      expect(backend.posts('/update')[1]).toEqual({ revision: 3, tags: ['portrait', 'Soft light', 'one', 'two'] })
      await page.get('[aria-label="Remove the tag portrait"]').trigger('click')
      await flushPromises()
      expect(backend.posts('/update')[2]).toEqual({ revision: 3, tags: ['Soft light', 'one', 'two'] })
      expect(document.activeElement).toBe(input().element)
    })

    it('filters the list by tags that must all match and finds tags with the text filter', async () => {
      const backend = installBackend({ tags: ['portrait'] })
      backend.others = [other('c', 'Anime base', 9, 50, 0, { tags: ['Anime', 'style'] }), other('d', 'Pony chars', 5, 90, 0, { tags: ['anime', 'Portrait'] }), other('e', 'Zeta', 1, 20)]
      const { page } = await mountPage()
      const names = () => page.findAll('[data-testid="stack-item-name"]').map((name) => name.text())
      const toggle = page.get('[data-testid="stack-tags-toggle"]')
      expect(toggle.attributes('aria-expanded')).toBe('false')
      expect(page.find('[data-testid="stack-tag-filter"]').exists()).toBe(false)
      await toggle.trigger('click')
      const chips = () => page.get('[data-testid="stack-tag-filter"]').findAll('button')
      expect(chips().map((chip) => chip.text())).toEqual(['Anime2', 'portrait2', 'style1'])
      await chips()[0].trigger('click')
      expect(chips()[0].attributes('aria-pressed')).toBe('true')
      expect(names()).toEqual(['Anime base', 'Pony chars'])
      await chips()[1].trigger('click')
      expect(names()).toEqual(['Pony chars'])
      expect(toggle.attributes('aria-label')).toBe('Filter by tag, 2 chosen')
      await page.get('[data-testid="stack-filter"]').setValue('zzz')
      await page.get('[data-testid="stack-show-all"]').trigger('click')
      expect(names()).toHaveLength(4)
      await page.get('[data-testid="stack-filter"]').setValue('sty')
      expect(names()).toEqual(['Anime base'])
    })

    it('orders by last use with the stacks never used at the end', async () => {
      const backend = installBackend()
      backend.others = [other('c', 'Anime base', 9, 50, 0, { last_used: 5 }), other('d', 'Pony chars', 5, 90, 0, { last_used: 8 }), other('e', 'Zeta', 1, 20)]
      const { page } = await mountPage()
      await page.get('[data-testid="stack-sort"]').setValue('used')
      expect(page.findAll('[data-testid="stack-item-name"]').map((name) => name.text())).toEqual(['Pony chars', 'Anime base', 'Zeta', 'Portrait'])
      expect(page.get('[data-testid="stack-used"]').text()).toBe('Not used yet')
    })

    it('shows up to three previews per stack, none of a LoRA the SFW switch hides and a mature one blurred', async () => {
      const previews = [{ url: '/api/lm/previews?path=a.png', nsfw: 0, nsfw_level: 0 }, { url: '', nsfw: 0, nsfw_level: 0 }, { url: '/api/lm/previews?path=c.png', nsfw: 8, nsfw_level: 8 }]
      const backend = installBackend({ previews })
      backend.others = [other('e', 'Zeta', 0, 20)]
      const { page } = await mountPage()
      const images = () => page.get(`[data-testid="stack-item-${ID}"]`).findAll('img')
      expect(page.get(`[data-testid="stack-item-${ID}"] [data-testid="stack-item-previews"]`).element.children).toHaveLength(3)
      expect(images().map((image) => image.attributes('src'))).toEqual(['/api/lm/previews?path=a.png', '/api/lm/previews?path=c.png'])
      expect(images().map((image) => image.attributes('loading'))).toEqual(['lazy', 'lazy'])
      expect(images()[1].classes()).not.toContain('blur-[6px]')
      expect(page.find(`[data-testid="stack-item-${'e'.repeat(32)}"] [data-testid="stack-item-previews"]`).exists()).toBe(false)
      useAppSettings().settings.value = { blur_mature_content: true }
      await flushPromises()
      expect(images()[1].classes()).toContain('blur-[6px]')
      expect(images()[0].classes()).not.toContain('blur-[6px]')
      useAppSettings().settings.value = { show_only_sfw: true }
      await flushPromises()
      expect(images().map((image) => image.attributes('src'))).toEqual(['/api/lm/previews?path=a.png'])
    })

    it('counts a send as a use only after ComfyUI took the stack', async () => {
      const backend = installBackend()
      const { page } = await mountPage()
      wrapper = page
      expect(page.get('[data-testid="stack-used"]').text()).toBe('Not used yet')
      await page.get('[data-testid="stack-send"]').trigger('click')
      await vi.waitFor(() => expect(useNodePicker().pickerState.value).not.toBeNull())
      useNodePicker().pickerState.value!.resolve(null)
      await flushPromises()
      expect(backend.posts('/used')).toHaveLength(0)
      backend.sendErrors = [{ status: 500, code: 'boom' }]
      await page.get('[data-testid="stack-send"]').trigger('click')
      await vi.waitFor(() => expect(useNodePicker().pickerState.value).not.toBeNull())
      useNodePicker().pickerState.value!.resolve(['7'])
      await vi.waitFor(() => expect(backend.posts('/update-lora-code')).toHaveLength(1))
      await flushPromises()
      expect(backend.posts('/used')).toHaveLength(0)
      expect(page.get('[data-testid="stack-used"]').text()).toBe('Not used yet')
      await page.get('[data-testid="stack-send"]').trigger('click')
      await vi.waitFor(() => expect(useNodePicker().pickerState.value).not.toBeNull())
      useNodePicker().pickerState.value!.resolve(['7'])
      await vi.waitFor(() => expect(backend.posts('/used')).toHaveLength(1))
      await flushPromises()
      expect(backend.calls.find((call) => call.url.endsWith('/used'))!.url).toMatch(new RegExp(`/api/lm/stacks/${ID}/used$`))
      expect(page.get('[data-testid="stack-used"]').text()).toMatch(/^Used /)
      // A use is not an edit: the next save still goes out with the revision the editor has.
      await page.get('[data-testid="stack-row-0-active"]').setValue(false)
      await flushPromises()
      expect(backend.posts('/update').map((post) => post.revision)).toEqual([3])
    })

    it('opens the stack that was open last when the URL names none, and forgets it after All stacks', async () => {
      installBackend()
      const first = await mountPage('/stacks')
      expect(first.page.find('[data-testid="stack-editor"]').exists()).toBe(false)
      expect(first.page.text()).toContain('Choose a stack on the left to edit it.')
      wrapper!.unmount()
      await mountPage()
      expect(window.localStorage.getItem(STACK_LAST_KEY)).toBe(ID)
      wrapper!.unmount()
      const again = await mountPage('/stacks')
      expect(again.page.get('#stack-title').text()).toBe('Portrait')
      expect(again.router.currentRoute.value.query.open).toBe(ID)
      await again.page.get('[data-testid="stack-back"]').trigger('click')
      await flushPromises()
      expect(again.router.currentRoute.value.query.open).toBeUndefined()
      expect(window.localStorage.getItem(STACK_LAST_KEY)).toBeNull()
      expect(again.page.find('[data-testid="stack-editor"]').exists()).toBe(false)
    })
  })

  it('keeps choices of words the file no longer has and says so', async () => {
    const gone = { text: 'old word', active: false, strength: 1, items: [] }
    const backend = installBackend({ entries: [entry('a.safetensors', { trigger_words: ['grain'], selection: { groups: [gone] } })] })
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-words-toggle"]').trigger('click')
    expect(page.get('[data-testid="stack-row-0-words"]').text()).toContain('Choices for 1 words that are no longer in the file are kept.')
    await page.get('[data-testid="stack-row-0-words"] [aria-label="Trigger word grain"]').trigger('click')
    await flushPromises()
    expect((backend.posts('/update')[0].entries as StackEntryDetail[])[0].selection!.groups.map((group) => group.text)).toEqual(['grain', 'old word'])
    await page.get('[aria-label="Forget the choices of words no longer in the file of a"]').trigger('click')
    await flushPromises()
    expect((backend.posts('/update')[1].entries as StackEntryDetail[])[0].selection!.groups.map((group) => group.text)).toEqual(['grain'])
    expect(page.get('[data-testid="stack-row-0-words"]').text()).not.toContain('no longer in the file')
  })

  it('sends changes made during a save after it, with the new revision', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('[data-testid="stack-row-0-active"]').setValue(false)
    await page.get('[data-testid="stack-row-1-active"]').setValue(false)
    await flushPromises()
    expect(backend.posts('/update').map((post) => post.revision)).toEqual([3, 4])
    expect(backend.stack.entries.map((e) => e.active)).toEqual([false, false, true])
  })

  it('reloads the stack and says so on a revision conflict', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    backend.failNext = { status: 409, code: 'revision_conflict' }
    const gets = () => backend.calls.filter((call) => call.method === 'GET' && call.url.endsWith(`/stacks/${ID}`)).length
    const before = gets()
    await page.get('[data-testid="stack-row-0-active"]').setValue(false)
    await flushPromises()
    expect(gets()).toBe(before + 1)
    expect(useToasts().toasts.value.at(-1)).toMatchObject({ kind: 'warning', message: expect.stringContaining('changed elsewhere') })
    expect((page.get('[data-testid="stack-row-0-active"]').element as HTMLInputElement).checked).toBe(true)
  })

  it('reorders with the Down button, keeps the focus on the row and announces it', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('#stack-row-0-down').trigger('click')
    await flushPromises()
    expect((backend.posts('/update')[0].entries as StackEntryDetail[]).map((e) => e.name)).toEqual(['b.safetensors', 'a.safetensors', 'c.safetensors'])
    expect(document.activeElement?.id).toBe('stack-row-1-down')
    expect(page.text()).toContain('a moved to position 2 of 3.')
    expect(page.get('#stack-row-0-up').attributes('disabled')).toBeDefined()
  })

  it('reorders by dragging a row by its handle', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    const handle = page.get('[data-testid="stack-row-2"] [aria-hidden="true"].cursor-grab')
    await handle.trigger('pointerdown')
    expect(page.get('[data-testid="stack-row-2"]').attributes('draggable')).toBe('true')
    await page.get('[data-testid="stack-row-2"]').trigger('dragstart')
    await page.get('[data-testid="stack-row-0"]').trigger('dragover')
    await page.get('[data-testid="stack-row-0"]').trigger('drop')
    await flushPromises()
    expect((backend.posts('/update')[0].entries as StackEntryDetail[]).map((e) => e.name)).toEqual(['c.safetensors', 'a.safetensors', 'b.safetensors'])
  })

  it('adds a LoRA picked in the search box through /add', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    page.getComponent(SearchCombobox).vm.$emit('choose', { kind: 'item', id: 'x', group: 'loras', item: { key: 'D:/loras/d.safetensors', name: 'd', payload: null } })
    await flushPromises()
    expect(backend.posts('/add')).toEqual([{ file_paths: ['D:/loras/d.safetensors'] }])
    expect(page.findAll('[data-testid^="stack-row-"][draggable]')).toHaveLength(4)
  })

  it('removes a missing entry', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('#stack-row-2-remove').trigger('click')
    await flushPromises()
    expect((backend.posts('/update')[0].entries as StackEntryDetail[]).map((e) => e.name)).toEqual(['a.safetensors', 'b.safetensors'])
  })

  it('deletes after the confirm, offers Undo for 30 seconds and restores with the same id', async () => {
    const backend = installBackend()
    const { page, router } = await mountPage()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    await page.get('[data-testid="stack-delete"]').trigger('click')
    await vi.waitFor(() => expect(useConfirm().confirmState.value).not.toBeNull())
    useConfirm().confirmState.value!.resolve(true)
    await flushPromises()
    expect(backend.posts('/delete')).toHaveLength(1)
    expect(router.currentRoute.value.query.open).toBeUndefined()
    const toast = useToasts().toasts.value.at(-1)!
    expect(toast.action?.label).toBe('Undo')
    vi.advanceTimersByTime(STACK_UNDO_MS - 100)
    expect(useToasts().toasts.value).toContain(toast)
    toast.action!.run()
    await flushPromises()
    expect(backend.posts('/stacks').at(-1)).toMatchObject({ id: ID, name: 'Portrait', created: 1, pinned: false, tags: [], last_used: null })
    expect(useToasts().toasts.value.find((item) => item.id === toast.id)).toBeUndefined()
    expect(router.currentRoute.value.query.open).toBe(ID)
  })

  async function deleteCurrent(page: VueWrapper) {
    await page.get('[data-testid="stack-delete"]').trigger('click')
    await vi.waitFor(() => expect(useConfirm().confirmState.value).not.toBeNull())
    useConfirm().confirmState.value!.resolve(true)
    await flushPromises()
    return useToasts().toasts.value.at(-1)!
  }

  it('lets the Undo toast expire after 30 seconds', async () => {
    installBackend()
    const { page } = await mountPage()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    const toast = await deleteCurrent(page)
    vi.advanceTimersByTime(STACK_UNDO_MS)
    expect(useToasts().toasts.value.find((item) => item.id === toast.id)).toBeUndefined()
  })

  it('takes the Undo toast and its timer away when the page closes', async () => {
    installBackend()
    const { page } = await mountPage()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    const toast = await deleteCurrent(page)
    // jsdom sends the storage event of the forgotten "last opened" stack through a 0 ms timer.
    vi.advanceTimersByTime(0)
    expect(vi.getTimerCount()).toBe(1)
    wrapper!.unmount()
    wrapper = null
    expect(useToasts().toasts.value.find((item) => item.id === toast.id)).toBeUndefined()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('names a taken name at the rename field', async () => {
    const backend = installBackend()
    const { page } = await mountPage()
    await page.get('[data-testid="stack-rename"]').trigger('click')
    await flushPromises()
    backend.failNext = { status: 409, code: 'name_taken' }
    const input = body().get('[role="dialog"] input')
    await input.setValue('Other')
    await body().get('[role="dialog"] form').trigger('submit')
    await flushPromises()
    expect(body().get('[role="dialog"]').text()).toContain('A preset stack with this name already exists.')
  })

  it('shows the empty state without stacks', async () => {
    setFetch(async (input) => json(String(input).includes('/stacks') ? { success: true, stacks: [] } : { success: true, settings: {} }))
    const { page } = await mountPage('/stacks')
    expect(page.text()).toContain('No preset stacks yet')
  })
})

describe('sendStack', () => {
  it('always asks for the node, names the tab and sends the mode with the client id', async () => {
    const backend = installBackend()
    const pending = useSendToWorkflow().sendStack(ID, 'Portrait')
    const { pickerState } = useNodePicker()
    await vi.waitFor(() => expect(pickerState.value).not.toBeNull())
    expect(pickerState.value!.stack).toMatchObject({ mode: 'append', workflowName: 'portrait.json', tabCount: 2 })
    expect(useToasts().toasts.value.at(-1)?.message).toBe('Left out: 1 not in the library.')
    pickerState.value!.stack!.mode = 'prepend'
    pickerState.value!.resolve(['7'])
    expect(await pending).toBe(true)
    expect(backend.posts('/update-lora-code')).toEqual([{ lora_code: '<lora:a:1:1>', mode: 'prepend', node_ids: [{ node_id: 7, graph_id: null }], client_id: 'tab-1' }])
  })

  it('stays a successful send when the use cannot be noted', async () => {
    const backend = installBackend()
    backend.usedFails = true
    const pending = useSendToWorkflow().sendStack(ID, 'Portrait')
    await vi.waitFor(() => expect(useNodePicker().pickerState.value).not.toBeNull())
    useNodePicker().pickerState.value!.resolve(['7'])
    expect(await pending).toBe(true)
    expect(backend.posts('/used')).toHaveLength(1)
    expect(useToasts().toasts.value.some((toast) => toast.kind === 'error')).toBe(false)
  })

  it('lists the nodes again when another tab came to the front', async () => {
    const backend = installBackend()
    backend.sendErrors = [{ status: 409, code: 'tab_changed' }]
    const pending = useSendToWorkflow().sendStack(ID, 'Portrait')
    const { pickerState } = useNodePicker()
    await vi.waitFor(() => expect(pickerState.value).not.toBeNull())
    pickerState.value!.resolve(['7'])
    backend.registry = { ...backend.registry, client_id: 'tab-2' }
    await vi.waitFor(() => expect(backend.posts('/update-lora-code')).toHaveLength(1))
    await vi.waitFor(() => expect(pickerState.value).not.toBeNull())
    expect(useToasts().toasts.value.some((toast) => toast.message.includes('Another ComfyUI tab'))).toBe(true)
    pickerState.value!.resolve(['7'])
    expect(await pending).toBe(true)
    expect(backend.posts('/update-lora-code').map((post) => post.client_id)).toEqual(['tab-1', 'tab-2'])
    expect(backend.calls.filter((call) => call.url.endsWith('/get-registry'))).toHaveLength(2)
  })

  it('shows the mode choice with the overwrite warning in the node picker', async () => {
    installBackend()
    wrapper = mount(NodePickerDialog, { attachTo: document.body })
    const pending = useSendToWorkflow().sendStack(ID, 'Portrait')
    await vi.waitFor(() => expect(useNodePicker().pickerState.value).not.toBeNull())
    await flushPromises()
    const options = body().get('[data-testid="stack-send-options"]')
    expect(options.text()).toContain('Workflow: portrait.json')
    expect(options.text()).toContain('The last focused of 2 open ComfyUI tabs.')
    expect(body().find('[data-testid="stack-send-warning"]').exists()).toBe(false)
    await body().get('input[value="replace"]').setValue(true)
    expect(useNodePicker().pickerState.value!.stack!.mode).toBe('replace')
    expect(body().get('[data-testid="stack-send-warning"]').text()).toContain('removes every LoRA')
    useNodePicker().pickerState.value!.resolve(null)
    expect(await pending).toBe(false)
  })
})

describe('Add to preset stack picker', () => {
  const lora = { model_name: 'D', file_name: 'd', file_path: 'D:/loras/style/d.safetensors', folder: 'style', preview_url: '', base_model: '', tags: [], sha256: 'f'.repeat(64) } as ModelItem

  async function mountPicker() {
    const router = createRouter({ history: createMemoryHistory(), routes })
    wrapper = mount(StackPickerDialog, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }

  it('creates a new stack with the entries', async () => {
    const backend = installBackend()
    useStackPicker().open({ filePaths: [lora.file_path], entries: [{ sha256: lora.sha256!, name: 'style/d.safetensors', strength: 1, clip_strength: 1, active: true }] })
    await mountPicker()
    await body().get('#stack-picker-name').setValue('Ink')
    await body().get('[role="dialog"] form').trigger('submit')
    await flushPromises()
    expect(backend.posts('/stacks')[0]).toEqual({ name: 'Ink', entries: [{ sha256: 'f'.repeat(64), name: 'style/d.safetensors', strength: 1, clip_strength: 1, active: true }] })
    expect(useStackPicker().pickerState.value).toBeNull()
    expect(useToasts().toasts.value.at(-1)?.action?.label).toBe('Open stack')
  })

  it('filters the stacks by the typed text and offers a new stack only for an unknown name', async () => {
    installBackend()
    useStackPicker().open({ filePaths: [lora.file_path], entries: [{ sha256: lora.sha256!, name: 'style/d.safetensors', strength: 1, clip_strength: 1, active: true }] })
    await mountPicker()
    expect(body().find(`[data-testid="stack-picker-option-${ID}"]`).exists()).toBe(true)
    await body().get('#stack-picker-name').setValue('zzz')
    expect(body().find(`[data-testid="stack-picker-option-${ID}"]`).exists()).toBe(false)
    expect(body().get('[data-testid="stack-picker-new"]').text()).toContain('zzz')
  })

  it('adds to an existing stack through /add and keeps the tray strengths', async () => {
    const backend = installBackend()
    useStackPicker().open({ filePaths: ['D:/loras/d.safetensors'], entries: [{ sha256: '', name: 'd.safetensors', strength: 0.4, clip_strength: 0.3, active: true }], fromTray: true })
    await mountPicker()
    await body().get(`[data-testid="stack-picker-option-${ID}"]`).trigger('click')
    await body().get('[role="dialog"] form').trigger('submit')
    await flushPromises()
    expect(backend.posts('/add')).toEqual([{ file_paths: ['D:/loras/d.safetensors'] }])
    expect((backend.posts('/update')[0].entries as StackEntryDetail[]).at(-1)).toMatchObject({ name: 'd.safetensors', strength: 0.4, clip_strength: 0.3 })
  })

  it('opens from the send tray with the tray strengths', async () => {
    installBackend()
    const tray = useSendTray()
    tray.clear()
    tray.add([{ ...lora, usage_tips: '{"strength": 0.8, "clip_strength": 0.4}', civitai: {} }])
    tray.setStrength('D:/loras/style/d.safetensors', 0.6)
    wrapper = mount(SendTraySheet, { attachTo: document.body })
    await flushPromises()
    await body().get('[data-testid="send-tray-stack"]').trigger('click')
    expect(useStackPicker().pickerState.value).toEqual({
      filePaths: ['D:/loras/style/d.safetensors'],
      entries: [{ sha256: 'f'.repeat(64), name: 'style/d.safetensors', strength: 0.6, clip_strength: 0.3, active: true }],
      fromTray: true,
    })
    tray.clear()
  })
})
