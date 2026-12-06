/**
 * Other models tabs: All (default) plus one tab per sub-type enabled in
 * `enabled_other_sub_types`, the selected tab in `?type=` (reload and Back),
 * the list request narrowed to that sub-type, counts from `/model-types` and
 * a per-tab empty state.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { defineComponent, h, type PropType } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { setFetch } from '@/api/http'
import { useAppSettings } from '@/composables/useAppSettings'
import { clearBrowseView } from '@/utils/browse'

const json = (value: unknown) => new Response(JSON.stringify(value), { status: 200, headers: { 'Content-Type': 'application/json' } })

const GridStub = defineComponent({
  props: { items: { type: Array as PropType<unknown[]>, required: true } },
  setup(props, { expose }) {
    expose({ scrollToTop: () => undefined, scrollToIndex: () => undefined, scrollTo: () => undefined, scrollOffset: () => 0 })
    return () => h('div', { 'data-testid': 'grid' }, String(props.items.length))
  },
})

let wrapper: VueWrapper | null = null

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  setFetch(null)
  useAppSettings().settings.value = null
  clearBrowseView()
  localStorage.clear()
  document.body.innerHTML = ''
})

async function open(path = '/other', { items = 1, enabled = ['vae', 'upscaler', 'text_encoder'] } = {}) {
  const lists: URL[] = []
  setFetch(async (input) => {
    const url = new URL(String(input), 'http://local')
    if (url.pathname.endsWith('/other/list')) {
      lists.push(url)
      return json({ items: Array.from({ length: items }, (_, index) => ({ file_path: `/m/${index}.safetensors`, file_name: `${index}`, sub_type: 'vae' })), total: items, page: 1, total_pages: 1 })
    }
    if (url.pathname.endsWith('/model-types')) return json({ success: true, model_types: [{ type: 'vae', count: 4 }, { type: 'text_encoder', count: 2 }] })
    if (url.pathname.endsWith('/facets')) return json({ success: true, total: items, facets: {} })
    if (url.pathname.includes('folder-tree')) return json({ tree: {} })
    if (url.pathname.endsWith('/settings')) return json({ success: true, settings: { enable_other_models: true, enabled_other_sub_types: enabled } })
    return json({ success: true, base_models: [], tags: [] })
  })
  const LibraryPage = (await import('@/pages/LibraryPage.vue')).default
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/other', component: LibraryPage, props: { prefix: 'other' } },
      { path: '/settings/library', component: { render: () => null } },
    ],
  })
  await router.push(path)
  wrapper = mount(RouterView, { global: { plugins: [router], stubs: { VirtualGrid: GridStub, ModelDrawer: true } }, attachTo: document.body })
  await flushPromises()
  const tabs = () => wrapper!.findAll('[role="tab"]')
  const lastType = () => lists.at(-1)?.searchParams.getAll('model_type') ?? []
  return { router, tabs, lists, lastType }
}

const names = (tabs: { text(): string }[]) => tabs.map((tab) => tab.text())
const selectedName = (tabs: { text(): string; attributes(name: string): string | undefined }[]) =>
  tabs.filter((tab) => tab.attributes('aria-selected') === 'true').map((tab) => tab.text())

describe('Other models tabs', () => {
  it('shows All first and a tab per enabled sub-type with its count; All is selected and unfiltered', async () => {
    const { tabs, lastType } = await open()
    expect(wrapper!.get('[role="tablist"]').attributes('aria-label')).toBe('Model types')
    expect(names(tabs())).toEqual(['All6', 'Text encoders2', 'VAE4', 'Upscalers0'])
    expect(selectedName(tabs())).toEqual(['All6'])
    expect(lastType()).toEqual([])
  })

  it('a tab narrows the list to its sub-type and goes into the URL; Back returns to All', async () => {
    const { router, tabs, lastType } = await open()
    await tabs()[2].trigger('mousedown', { button: 0 })
    await flushPromises()
    expect(router.currentRoute.value.query.type).toBe('vae')
    expect(selectedName(tabs())).toEqual(['VAE4'])
    expect(lastType()).toEqual(['vae'])
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.type).toBeUndefined()
    expect(selectedName(tabs())).toEqual(['All6'])
    expect(lastType()).toEqual([])
  })

  it('a reload with ?type= opens that tab and keeps the other filters', async () => {
    const { tabs, lists, lastType } = await open('/other?type=upscaler&q=4x')
    expect(selectedName(tabs())).toEqual(['Upscalers0'])
    expect(lastType()).toEqual(['upscaler'])
    expect(lists.at(-1)?.searchParams.get('search')).toBe('4x')
  })

  it('has no tab for a turned-off sub-type and shows All for it', async () => {
    const { tabs, lastType } = await open('/other?type=controlnet')
    expect(names(tabs())).not.toContain('ControlNets')
    expect(selectedName(tabs())).toEqual(['All6'])
    expect(lastType()).toEqual([])
  })

  it('names the sub-type in the empty state of an empty tab', async () => {
    await open('/other?type=vae', { items: 0 })
    const empty = wrapper!.get('[data-empty="library"]')
    expect(empty.text()).toContain('No VAE models yet')
    expect(empty.text()).toContain('Put these files in their ComfyUI model folder')
  })

  it('moves the focus with the arrow keys and opens a tab with Enter', async () => {
    const { router, tabs } = await open()
    ;(tabs()[0].element as HTMLElement).focus()
    await tabs()[0].trigger('keydown', { key: 'ArrowRight' })
    expect(document.activeElement).toBe(tabs()[1].element)
    expect(router.currentRoute.value.query.type).toBeUndefined()
    await tabs()[1].trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(router.currentRoute.value.query.type).toBe('text_encoder')
  })

  it('the other libraries have no tabs', async () => {
    const { LIBRARIES } = await import('@/config/libraries')
    expect(Object.values(LIBRARIES).filter((config) => config.subTypeTabs).map((config) => config.prefix)).toEqual(['other'])
  })
})
