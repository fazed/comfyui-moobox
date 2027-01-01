/**
 * Tag Explorer: the copy format against the fixture it shares with web/tags.js, the API client, and the page
 * (catalog states, build and removal with their confirm, the debounced search and its cleanup, paging,
 * favourites, selection, Copy and Send to ComfyUI, the details drawer, and the fall back to "missing" on 409 no_catalog).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import { TAG_MIN_POSTS_STORAGE_KEY, TAG_SEARCH_DEBOUNCE_MS, tagsApi, type TagCatalogState, type TagItem, type TagSlot } from '@/api/tags'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { RAIL_PAGES } from '@/config/navigation'
import TagsPage from '@/pages/TagsPage.vue'
import { routes } from '@/router'
import { formatTag, formatTags } from '@/utils/tagFormat'
import cases from '../../tests/fixtures/tag-format.json'

function tag(name: string, overrides: Partial<TagItem> = {}): TagItem {
  return { name, category: 'general', postCount: 1200, slot: null, slotLabel: null, summary: `About ${name}.`, favorite: false, note: '', aliases: '', ...overrides }
}

interface Call {
  path: string
  query: URLSearchParams
  method: string
  body: Record<string, unknown> | null
}

interface Backend {
  state: TagCatalogState
  /** The search answers 409 no_catalog whatever the status says. */
  noCatalog: boolean
  items: TagItem[]
  hasMore: boolean
  slots: TagSlot[]
  slotTotal: number
  slotLimit: number | null
  format: { spaces: boolean; escape: boolean }
  calls: Call[]
  searches: () => URLSearchParams[]
  posts: (path: string) => Call[]
}

const SLOTS: TagSlot[] = [
  { slot: 'clothing:accents', groupLabel: 'Clothing', label: 'Accessories', count: 1200, examples: ['gloves', 'bow'] },
  { slot: 'clothing:top', groupLabel: 'Clothing', label: 'Top', count: 800, examples: ['shirt'] },
  { slot: 'creature:animal', groupLabel: 'Creatures', label: 'Animals', count: 505, examples: ['bird'] },
]

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function installBackend(overrides: Partial<Backend> = {}): Backend {
  const backend: Backend = {
    state: 'ready',
    noCatalog: false,
    items: [tag('hair_over_one_eye'), tag('fate_(series)', { category: 'copyright' }), tag('score_9_up', { favorite: true, note: 'quality' })],
    hasMore: false,
    slots: [],
    slotTotal: 0,
    slotLimit: null,
    format: { spaces: true, escape: true },
    calls: [],
    searches: () => backend.calls.filter((call) => call.path === 'tags/search').map((call) => call.query),
    posts: (path) => backend.calls.filter((call) => call.method === 'POST' && call.path === path),
    ...overrides,
  }
  setFetch(async (input, init) => {
    const url = new URL(String(input), 'http://localhost')
    const path = url.pathname.split('/api/lm/')[1]
    const body = init?.body ? JSON.parse(String(init.body)) : null
    backend.calls.push({ path, query: url.searchParams, method: init?.method ?? 'GET', body })
    if (path === 'tag-catalog/status') {
      return json({
        success: true, state: backend.state, stage: backend.state === 'building' ? 'taxonomy' : null, builtAt: 1765000000, buildSeconds: 40, tagCount: 140000, generalCount: 90000,
        generalDescribed: 60000, describedCount: 80000, sizeBytes: 55_000_000, path: '/data/tag-catalog.sqlite',
        sources: [
          { repo: 'example/wiki', revision: 'abcdef0123456789', file: 'wiki.parquet', license: 'WTFPL', url: 'https://huggingface.co/datasets/example/wiki' },
          { repo: 'example/taxonomy', revision: '0123456789abcdef', file: 'taxonomy.json', license: 'CC BY 4.0', url: 'https://huggingface.co/datasets/example/taxonomy' },
        ],
      })
    }
    if (path === 'tag-catalog/build') {
      backend.state = 'ready'
      return json({ success: true, message: 'built' })
    }
    if (path === 'tag-catalog/remove') {
      backend.state = 'missing'
      return json({ success: true, message: 'removed' })
    }
    if (path === 'tags/slots') return json({ success: true, slots: backend.slots, total: backend.slotTotal, limit: backend.slotLimit })
    if (path === 'tags/format') return json({ success: true, ...backend.format })
    if (path === 'tags/search') {
      if (backend.noCatalog) return json({ success: false, error: 'No tag catalog', code: 'no_catalog' }, 409)
      return json({ success: true, items: backend.items, hasMore: backend.hasMore })
    }
    if (path === 'tags/detail') {
      const item = backend.items.find((entry) => entry.name === url.searchParams.get('name'))
      if (!item) return json({ success: false, error: 'Unknown tag', code: 'not_found' }, 404)
      const { aliases, ...rest } = item
      return json({ success: true, tag: { ...rest, description: `Long text about ${item.name}.`, aliases: ['peekaboo_hair'], otherNames: ['片目隠れ'], slot: 'hair', userAliases: aliases } })
    }
    if (path === 'tags/notes') {
      const item = backend.items.find((entry) => entry.name === body.name)!
      Object.assign(item, { favorite: body.favorite ?? item.favorite, note: body.note ?? item.note, aliases: body.aliases ?? item.aliases })
      return json({ success: true, notes: { name: item.name, favorite: item.favorite, note: item.note, aliases: item.aliases } })
    }
    // Send to ComfyUI: one open workflow with a single tag node.
    if (path === 'get-registry') return json({ success: true, data: { nodes: { '4': { id: 4, graph_id: null, capabilities: { has_text_widget: true } } } } })
    if (path === 'update-node-widget') return json({ success: true, results: [{ success: true }] })
    return json({ success: false, error: 'not found' }, 404)
  })
  return backend
}

const body = () => new DOMWrapper(document.body)
let wrapper: VueWrapper | null = null

async function mountPage(): Promise<VueWrapper> {
  wrapper = mount(TagsPage, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

async function answerConfirm(value: boolean): Promise<void> {
  await vi.waitFor(() => expect(useConfirm().confirmState.value).not.toBeNull())
  useConfirm().confirmState.value!.resolve(value)
  await flushPromises()
}

const rowNames = (page: VueWrapper) => page.findAll('[data-testid="tag-row"] .font-mono').map((name) => name.text())

beforeEach(() => {
  localStorage.clear()
  useToasts().toasts.value = []
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  useConfirm().confirmState.value?.resolve(false)
  vi.useRealTimers()
  setFetch(null)
  document.body.innerHTML = ''
})

describe('tag copy format', () => {
  it.each(cases)('writes $tag as $expected (spaces $spaces, escape $escape)', ({ tag: name, spaces, escape, expected }) => {
    expect(formatTag(name, { spaces, escape })).toBe(expected)
  })

  it('joins tags with a comma and a space', () => {
    expect(formatTags(['hair_over_one_eye', 'fate_(series)', '^_^'], { spaces: true, escape: true })).toBe('hair over one eye, fate \\(series\\), ^_^')
    expect(formatTags([], { spaces: true, escape: true })).toBe('')
  })
})

describe('tags API and wiring', () => {
  it('sends the search as query parameters and leaves out what is off', async () => {
    const backend = installBackend()
    await tagsApi.search({ q: 'one eye', category: 'all', sort: 'popular', favorites: true, min_posts: 500, offset: 50 })
    expect(Object.fromEntries(backend.searches()[0])).toEqual({ q: 'one eye', category: 'all', sort: 'popular', favorites: '1', min_posts: '500', limit: '50', offset: '50' })
    await tagsApi.search({ q: '', category: 'general', sort: 'relevance', favorites: false, min_posts: 0, offset: 0 })
    expect(Object.fromEntries(backend.searches()[1])).toEqual({ category: 'general', sort: 'relevance', limit: '50', offset: '0' })
    await tagsApi.search({ q: '', category: 'general', sort: 'relevance', favorites: false, min_posts: 0, offset: 0, slot: 'pose:expression' })
    expect(backend.searches()[2].get('slot')).toBe('pose:expression')
    await tagsApi.build('tag_catalog_1')
    expect(backend.posts('tag-catalog/build')[0].query.get('download_id')).toBe('tag_catalog_1')
  })

  it('has its route and its rail entry after Preset Stacks and Characters', () => {
    expect(routes.find((route) => route.path === '/tags')?.meta).toEqual({ title: 'nav.tags', layout: 'content' })
    expect(RAIL_PAGES.map((page) => page.to).slice(0, 3)).toEqual(['/stacks', '/characters', '/tags'])
  })
})

describe('Tag Explorer page', () => {
  it('explains a missing catalog, lists the sources and builds after the confirm', async () => {
    const backend = installBackend({ state: 'missing' })
    const page = await mountPage()
    const panel = page.get('[data-testid="tag-catalog-missing"]')
    expect(panel.text()).toContain('145 MB')
    expect(panel.text()).toContain('example/wiki (WTFPL)')
    expect(panel.text()).toContain('example/taxonomy (CC BY 4.0)')
    expect(page.find('[data-testid="tag-search"]').exists()).toBe(false)
    expect(backend.searches()).toHaveLength(0)

    await page.get('[data-testid="tag-catalog-build"]').trigger('click')
    await answerConfirm(false)
    expect(backend.posts('tag-catalog/build')).toHaveLength(0)

    await page.get('[data-testid="tag-catalog-build"]').trigger('click')
    await answerConfirm(true)
    await vi.waitFor(() => expect(page.find('[data-testid="tag-results"]').exists()).toBe(true))
    expect(backend.posts('tag-catalog/build')[0].query.get('download_id')).toMatch(/^tag_catalog_\d+$/)
    expect(page.find('[data-testid="tag-catalog-missing"]').exists()).toBe(false)
  })

  it('shows the stage of a build that runs elsewhere and no search', async () => {
    installBackend({ state: 'building' })
    const page = await mountPage()
    expect(page.get('[data-testid="tag-catalog-building"]').text()).toContain('Downloading the tag taxonomy')
    expect(page.find('[data-testid="tag-search"]').exists()).toBe(false)
  })

  it('lists the popular general tags of a ready catalog with the catalog facts and the credit', async () => {
    const backend = installBackend()
    const page = await mountPage()
    expect(Object.fromEntries(backend.searches()[0])).toEqual({ category: 'general', sort: 'relevance', min_posts: '100', limit: '50', offset: '0' })
    expect(rowNames(page)).toEqual(['hair_over_one_eye', 'fate_(series)', 'score_9_up'])
    expect(page.get('[data-testid="tag-row"]').text()).toContain('About hair_over_one_eye.')
    expect(page.get('[data-testid="tag-row"]').text()).toContain((1200).toLocaleString())
    const info = page.get('[data-testid="tag-catalog-info"]')
    expect(info.text()).toContain(`${(60000).toLocaleString()} of ${(90000).toLocaleString()} general tags`)
    expect(info.text()).toContain('example/wiki at abcdef01')
    expect(info.text()).not.toContain('abcdef012')
    expect(info.text()).toContain('Danbooru wiki dataset by kierarkia (WTFPL)')
    expect(page.find('[data-testid="tag-catalog-outdated"]').exists()).toBe(false)
  })

  it('says an outdated catalog needs a rebuild and still searches', async () => {
    installBackend({ state: 'outdated' })
    const page = await mountPage()
    expect(page.get('[data-testid="tag-catalog-outdated"]').text()).toContain('Rebuild')
    expect(rowNames(page)).toHaveLength(3)
  })

  it('searches once after the last key, and at once for a category, the order and the favourites', async () => {
    const backend = installBackend()
    const page = await mountPage()
    await page.get('[data-testid="tag-search"]').setValue('hair')
    await page.get('[data-testid="tag-search"]').setValue('hair over eye')
    expect(backend.searches()).toHaveLength(1)
    await vi.waitFor(() => expect(backend.searches()).toHaveLength(2))
    expect(backend.searches()[1].get('q')).toBe('hair over eye')

    await page.get('[data-testid="tag-category-character"]').trigger('click')
    await page.get('[data-testid="tag-sort-popular"]').setValue(true)
    await page.get('[data-testid="tag-favorites"]').trigger('click')
    await flushPromises()
    const last = backend.searches().at(-1)!
    expect([last.get('category'), last.get('sort'), last.get('favorites'), last.get('q')]).toEqual(['character', 'popular', '1', 'hair over eye'])
    await page.get('[data-testid="tag-min-posts"]').setValue('0')
    await flushPromises()
    expect(backend.searches().at(-1)!.has('min_posts')).toBe(false)
    await page.get('[data-testid="tag-min-posts"]').setValue('1000')
    await flushPromises()
    expect(backend.searches().at(-1)!.get('min_posts')).toBe('1000')
    expect(localStorage.getItem(TAG_MIN_POSTS_STORAGE_KEY)).toBe('1000')
    expect(page.get('[data-testid="tag-category-character"]').attributes('aria-pressed')).toBe('true')
    expect(page.get('[data-testid="tag-category-general"]').attributes('aria-pressed')).toBe('false')
  })

  it('lists the groups beside the results and limits the list to a group or one of its slots', async () => {
    const backend = installBackend({ slots: SLOTS, slotTotal: 5000 })
    const page = await mountPage()
    await flushPromises()
    expect(Object.fromEntries(backend.calls.find((call) => call.path === 'tags/slots')!.query)).toEqual({ category: 'general', min_posts: '100' })
    expect(page.findAll('[data-testid^="tag-group-"]').map((button) => button.text())).toEqual([`All groups${(5000).toLocaleString()}`, `Clothing${(2000).toLocaleString()}`, 'Creatures505'])
    expect(page.find('[data-testid^="tag-slot-"]').exists()).toBe(false)
    expect(page.get('[data-testid="tag-group-all"]').attributes('aria-current')).toBe('true')
    expect(page.get('[data-testid="tag-list-hint"]').text()).toBe('Most popular tags. Type to search names and descriptions.')
    expect(page.find('[data-testid="tag-reset"]').exists()).toBe(false)

    await page.get('[data-testid="tag-group-clothing"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.get('slot')).toBe('clothing')
    // A slot shows its own name, tags that explain it and its count.
    expect(page.findAll('[data-testid^="tag-slot-"]').map((button) => button.text())).toEqual([`Accessoriesgloves, bow${(1200).toLocaleString()}`, 'Topshirt800'])
    expect(page.get('[data-testid="tag-group-clothing"]').attributes()).toMatchObject({ 'aria-current': 'true', 'aria-expanded': 'true' })
    expect(page.get('[data-testid="tag-group-creature"]').attributes('aria-expanded')).toBeUndefined()
    await page.get('[data-testid="tag-slot-clothing:accents"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.get('slot')).toBe('clothing:accents')
    expect(page.get('[data-testid="tag-slot-clothing:accents"]').attributes('aria-current')).toBe('true')
    expect(page.get('[data-testid="tag-list-hint"]').text()).toBe('Most popular tags in Clothing · Accessories.')
    // The chosen group does not change the counts, so the groups are not asked for again.
    expect(backend.calls.filter((call) => call.path === 'tags/slots')).toHaveLength(1)

    await page.get('[data-testid="tag-group-clear"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.has('slot')).toBe(false)

    expect(page.find('[data-testid^="tag-slot-"]').exists()).toBe(false)

    await page.get('[data-testid="tag-group-clothing"]').trigger('click')
    await page.get('[data-testid="tag-category-character"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.has('slot')).toBe(false)
    expect(page.find('[data-testid="tag-groups"]').exists()).toBe(false)
  })

  it('counts the tags of a search per group and marks a count that reached the limit', async () => {
    const backend = installBackend({ slots: SLOTS, slotTotal: 5000 })
    const page = await mountPage()
    vi.useFakeTimers()
    backend.slots = [{ ...SLOTS[0], count: 300 }, { ...SLOTS[1], count: 0 }, { ...SLOTS[2], count: 4 }]
    backend.slotTotal = backend.slotLimit = 300
    await page.get('[data-testid="tag-search"]').setValue('bow')
    await vi.advanceTimersByTimeAsync(TAG_SEARCH_DEBOUNCE_MS)
    vi.useRealTimers()
    await flushPromises()
    expect(Object.fromEntries(backend.calls.filter((call) => call.path === 'tags/slots').at(-1)!.query)).toEqual({ category: 'general', q: 'bow', min_posts: '100' })
    expect(page.findAll('[data-testid^="tag-group-"]').map((button) => button.text())).toEqual(['All groups300+', 'Clothing300+', 'Creatures4'])
    expect(page.get('[data-testid="tag-list-hint"]').text()).toBe('Best matches for "bow".')
  })

  it('names the group of a row, which limits the list to it, and leaves the unsorted tags unnamed', async () => {
    const backend = installBackend({
      slots: SLOTS,
      items: [tag('gloves', { slot: 'clothing:accents', slotLabel: 'Clothing · Accessories' }), tag('kimono', { slot: 'other:unclassified', slotLabel: 'Other · Unsorted' }), tag('fate_(series)', { category: 'copyright', slot: 'other:copyright', slotLabel: 'Other · Copyright' })],
    })
    const page = await mountPage()
    await flushPromises()
    const rows = page.findAll('[data-testid="tag-row"]')
    expect(rows.map((row) => row.find('.lm-badge').exists() && row.get('.lm-badge').text())).toEqual(['Clothing · Accessories', false, 'copyright'])
    await rows[0].get('[data-testid="tag-row-group"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.get('slot')).toBe('clothing:accents')
    // Inside its own group a row does not repeat the name.
    expect(page.find('[data-testid="tag-row-group"]').exists()).toBe(false)
  })

  it('offers the other groups when a group holds no match, and resets every filter at once', async () => {
    const backend = installBackend({ slots: SLOTS })
    const page = await mountPage()
    await flushPromises()
    await page.get('[data-testid="tag-group-creature"]').trigger('click')
    backend.items = []
    await page.get('[data-testid="tag-favorites"]').trigger('click')
    await flushPromises()
    expect(page.text()).toContain('Nothing in Creatures matches.')
    await page.get('[data-testid="tag-all-groups"]').trigger('click')
    await flushPromises()
    expect(backend.searches().at(-1)!.has('slot')).toBe(false)
    expect(page.text()).toContain('No favourites here yet.')

    await page.get('[data-testid="tag-group-creature"]').trigger('click')
    await page.get('[data-testid="tag-reset"]').trigger('click')
    await flushPromises()
    const last = backend.searches().at(-1)!
    expect([last.has('slot'), last.has('favorites'), last.get('category')]).toEqual([false, false, 'general'])
    expect(page.find('[data-testid="tag-reset"]').exists()).toBe(false)
  })

  it('folds the group list behind a button that names the chosen group', async () => {
    installBackend({ slots: SLOTS })
    const page = await mountPage()
    await flushPromises()
    const toggle = page.get('[data-testid="tag-groups-toggle"]')
    expect([toggle.text(), toggle.attributes('aria-expanded'), page.get('#tag-group-list').classes('tablet:hidden')]).toEqual(['Group: All groups', 'false', true])
    await toggle.trigger('click')
    expect([toggle.attributes('aria-expanded'), page.get('#tag-group-list').classes('tablet:hidden')]).toEqual(['true', false])
    // A group with slots stays open for the next choice; a slot folds the list again.
    await page.get('[data-testid="tag-group-clothing"]').trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await page.get('[data-testid="tag-slot-clothing:top"]').trigger('click')
    expect([toggle.text(), toggle.attributes('aria-expanded')]).toEqual(['Group: Clothing · Top', 'false'])
  })

  it('shows no group list when the category has no slots', async () => {
    const page = await mountPage()
    await flushPromises()
    expect(page.find('[data-testid="tag-groups"]').exists()).toBe(false)
  })

  it('drops the waiting search when the page closes', async () => {
    const backend = installBackend()
    const page = await mountPage()
    vi.useFakeTimers()
    await page.get('[data-testid="tag-search"]').setValue('hair')
    page.unmount()
    wrapper = null
    vi.advanceTimersByTime(TAG_SEARCH_DEBOUNCE_MS * 4)
    expect(vi.getTimerCount()).toBe(0)
    expect(backend.searches()).toHaveLength(1)
  })

  it('appends the next page with Load more', async () => {
    const backend = installBackend({ hasMore: true })
    const page = await mountPage()
    backend.items = [tag('long_hair')]
    backend.hasMore = false
    await page.get('[data-testid="tag-more"]').trigger('click')
    await flushPromises()
    expect(backend.searches()[1].get('offset')).toBe('3')
    expect(rowNames(page)).toEqual(['hair_over_one_eye', 'fate_(series)', 'score_9_up', 'long_hair'])
    expect(page.find('[data-testid="tag-more"]').exists()).toBe(false)
  })

  it('copies the selection as prompt text in the order it was picked, and clears it', async () => {
    installBackend()
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const page = await mountPage()
    expect(page.find('[data-testid="tag-selection-bar"]').exists()).toBe(false)
    const boxes = page.findAll('[data-testid="tag-row"] input[type="checkbox"]')
    await boxes[1].setValue(true)
    await boxes[0].setValue(true)
    await boxes[2].setValue(true)
    const bar = page.get('[data-testid="tag-selection-bar"]')
    expect(bar.text()).toContain('3 selected')
    expect(bar.get('[data-testid="tag-copy-format"]').text()).toBe('Copies with spaces and escaped brackets. The format follows ComfyUI settings > MooBox > Tag autocomplete.')
    await bar.get('[data-testid="tag-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('fate \\(series\\), hair over one eye, score_9_up')
    expect(useToasts().toasts.value.at(-1)?.message).toBe('Copied 3 tags')

    await bar.get('[data-testid="tag-clear"]').trigger('click')
    expect(page.find('[data-testid="tag-selection-bar"]').exists()).toBe(false)
    expect(boxes.every((box) => !(box.element as HTMLInputElement).checked)).toBe(true)
  })

  it('sends the selection, one row and the opened tag to the tag node of the open workflow', async () => {
    const backend = installBackend()
    const page = await mountPage()
    const sent = () => backend.posts('update-node-widget').map((call) => call.body)
    const boxes = page.findAll('[data-testid="tag-row"] input[type="checkbox"]')
    await boxes[1].setValue(true)
    await boxes[0].setValue(true)
    await page.get('[data-testid="tag-send"]').trigger('click')
    await flushPromises()
    expect(sent()).toEqual([{ action: 'inject_text', value: 'fate \\(series\\), hair over one eye', mode: 'append', node_ids: [{ node_id: 4, graph_id: null }] }])
    expect(useToasts().toasts.value.at(-1)).toMatchObject({ kind: 'success', message: 'Sent 2 tags to ComfyUI' })

    const row = page.findAll('[data-testid="tag-send-row"]')[2]
    expect(row.attributes('aria-label')).toBe('Send score_9_up to ComfyUI')
    await row.trigger('click')
    await flushPromises()
    expect(sent()[1]).toMatchObject({ value: 'score_9_up' })

    await page.get('[data-testid="tag-row"] button[aria-label="Details of hair_over_one_eye"]').trigger('click')
    await flushPromises()
    await body().get('[data-testid="tag-send-name"]').trigger('click')
    await flushPromises()
    expect(sent()[2]).toMatchObject({ value: 'hair over one eye' })
    expect(useToasts().toasts.value.at(-1)?.message).toBe('Sent hair_over_one_eye to ComfyUI')
  })

  it('copies in the format the tag autocomplete is set to', async () => {
    installBackend({ format: { spaces: false, escape: false } })
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const page = await mountPage()
    await page.findAll('[data-testid="tag-row"] input[type="checkbox"]')[1].setValue(true)
    expect(page.get('[data-testid="tag-copy-format"]').text()).toContain('underscores and plain brackets')
    await page.get('[data-testid="tag-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('fate_(series)')
  })

  it('marks a favourite from its row', async () => {
    const backend = installBackend()
    const page = await mountPage()
    const star = page.get('[data-testid="tag-favorite"]')
    expect(star.attributes('aria-label')).toBe('Add hair_over_one_eye to the favourites')
    await star.trigger('click')
    await flushPromises()
    expect(backend.posts('tags/notes')[0].body).toEqual({ name: 'hair_over_one_eye', favorite: true })
    expect(page.get('[data-testid="tag-favorite"]').attributes('aria-pressed')).toBe('true')
  })

  it('opens the details of a tag and saves the note and the search words', async () => {
    const backend = installBackend()
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const page = await mountPage()
    await page.get('[data-testid="tag-row"] button[aria-label="Details of hair_over_one_eye"]').trigger('click')
    await flushPromises()
    const drawer = body().get('[data-testid="tag-drawer"]')
    expect(drawer.get('[data-testid="tag-description"]').text()).toBe('Long text about hair_over_one_eye.')
    expect(drawer.text()).toContain('peekaboo_hair')
    expect(drawer.text()).toContain('片目隠れ')
    expect(drawer.get('[data-testid="tag-save"]').attributes('disabled')).toBeDefined()

    await drawer.get('[data-testid="tag-copy-name"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('hair over one eye')

    await drawer.get('[data-testid="tag-note"]').setValue('use with bangs')
    await drawer.get('[data-testid="tag-user-aliases"]').setValue('emo fringe, covered eye')
    await drawer.get('form').trigger('submit')
    await flushPromises()
    expect(backend.posts('tags/notes')[0].body).toEqual({ name: 'hair_over_one_eye', note: 'use with bangs', aliases: 'emo fringe, covered eye' })
    expect(drawer.get('[data-testid="tag-save"]').attributes('disabled')).toBeDefined()
    expect(page.get('[data-testid="tag-row"] [role="img"]').attributes('aria-label')).toBe('Has a note')
  })

  it('falls back to the missing state when the search answers 409 no_catalog', async () => {
    installBackend({ noCatalog: true })
    const page = await mountPage()
    expect(page.find('[data-testid="tag-catalog-missing"]').exists()).toBe(true)
    expect(page.find('[data-testid="tag-catalog-build"]').exists()).toBe(true)
    expect(page.find('[data-testid="tag-search"]').exists()).toBe(false)
    expect(page.find('[role="alert"]').exists()).toBe(false)
  })

  it('removes the catalog after the confirm', async () => {
    const backend = installBackend()
    const page = await mountPage()
    await page.get('[data-testid="tag-catalog-remove"]').trigger('click')
    await answerConfirm(true)
    expect(backend.posts('tag-catalog/remove')).toHaveLength(1)
    expect(page.find('[data-testid="tag-catalog-missing"]').exists()).toBe(true)
    expect(page.find('[data-testid="tag-results"]').exists()).toBe(false)
  })
})
