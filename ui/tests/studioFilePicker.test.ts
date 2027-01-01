/** The file picker of the Studio: its keyboard, its search, the missing file and the previews from the library. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import StudioFilePicker from '@/components/studio/StudioFilePicker.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useModelThumbs, type ModelThumbs } from '@/composables/useModelThumbs'
import { setBasePathsForTesting } from '@/utils/basePath'
import { json } from './characterBackend'

const FILES = ['characters/holo_ilxl.safetensors', 'styles/ink_lines.safetensors', 'styles\\Flat Colour.safetensors', 'detail.safetensors']

interface Item { file_path: string; folder: string; preview_url: string; preview_nsfw_level?: number; sub_type?: string }
const item = (folder: string, file: string, preview = file, more: Partial<Item> = {}): Item => ({ file_path: `/models/${folder ? `${folder}/` : ''}${file}`, folder, preview_url: preview && `/api/lm/previews?path=${preview}.png`, ...more })

/** The library lists of the manager; `hold` leaves every answer out. */
function library(items: Record<string, Item[]>, options: { hold?: boolean; fail?: boolean; pageSize?: number } = {}) {
  const calls: { path: string; page: number; signal?: AbortSignal | null }[] = []
  setFetch(async (input, init) => {
    const url = new URL(String(input), 'http://x')
    const path = url.pathname.replace(/^.*\/api\/lm\//, '')
    if (path === 'settings') return json({ success: true, settings: {} })
    const page = Number(url.searchParams.get('page'))
    calls.push({ path, page, signal: init?.signal })
    if (options.hold) return new Promise<Response>((_, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))
    if (options.fail) return json({ success: false, error: 'broken' }, 500)
    const all = items[path.split('/')[0]] ?? []
    const size = options.pageSize ?? 500
    return json({ success: true, items: all.slice((page - 1) * size, page * size), total: all.length, page, page_size: size, total_pages: Math.ceil(all.length / size) })
  })
  return { calls, options }
}

let wrapper: VueWrapper | null = null
let thumbs: ModelThumbs
const value = ref('')
const body = () => new DOMWrapper(document.body)
const field = () => body().get<HTMLInputElement>('#pick')
const options = () => body().findAll<HTMLElement>('[role="option"]')
const names = () => options().map((option) => option.attributes('data-value'))
const active = () => body().find('[role="option"][aria-selected="true"]').attributes('data-value')
const key = (name: string) => field().trigger('keydown', { key: name })
const images = () => options().map((option) => (option.find('img').exists() ? option.get('img').attributes('src') : ''))

/** The picker as a caller shows it, with one set of previews and a label of its own. */
function show(props: Record<string, unknown> = {}) {
  const Caller = defineComponent({
    setup() {
      thumbs = useModelThumbs()
      return () => h('div', [
        h('label', { for: 'pick' }, 'LoRA'),
        h(StudioFilePicker, { id: 'pick', files: FILES, folder: 'loras', 'data-testid': 'picker', thumbs, modelValue: value.value, 'onUpdate:modelValue': (next: string) => (value.value = next), ...props }),
      ])
    },
  })
  wrapper = mount(Caller, { attachTo: document.body })
}

beforeEach(() => {
  value.value = ''
  useAppSettings().settings.value = {}
  library({})
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
  setFetch(null)
  vi.restoreAllMocks()
})

describe('the file picker', () => {
  it('opens on a click with the name over the folder, and picks with a click', async () => {
    show()
    expect([field().attributes('role'), field().attributes('data-testid'), field().attributes('aria-expanded'), field().attributes('placeholder')]).toEqual(['combobox', 'picker', 'false', 'Choose a file'])
    await field().trigger('click')
    expect(field().attributes('aria-expanded')).toBe('true')
    expect(field().attributes('aria-controls')).toBe(body().get('[role="listbox"]').attributes('id'))
    expect(options()[0].findAll('span.line-clamp-2, span.text-xs').map((line) => line.text())).toEqual(['holo_ilxl.safetensors', 'characters'])
    expect(options()[3].findAll('span.line-clamp-2, span.text-xs').map((line) => line.text())).toEqual(['detail.safetensors'])
    // Without a preview the tile stays empty, never a broken image.
    expect(options()[0].find('img').exists()).toBe(false)
    await options()[1].trigger('click')
    expect([value.value, field().element.value, names()]).toEqual(['styles/ink_lines.safetensors', 'styles/ink_lines.safetensors', []])
  })

  it('searches every typed word in the name and the folder, whatever the case and the slash', async () => {
    show()
    await field().setValue('LINES sty')
    expect(names()).toEqual(['styles/ink_lines.safetensors'])
    await field().setValue('styles/flat')
    expect(names()).toEqual(['styles\\Flat Colour.safetensors'])
    await field().setValue('ink holo')
    expect(names()).toEqual([])
    expect(body().text()).toContain('No file matches.')
    await key('Enter')
    expect(value.value).toBe('')
  })

  it('is driven by the keyboard', async () => {
    show()
    await key('ArrowDown')
    expect(active()).toBe(FILES[0])
    expect(field().attributes('aria-activedescendant')).toBe(options()[0].attributes('id'))
    await key('ArrowUp')
    expect(active()).toBe(FILES[3])
    await key('ArrowDown')
    expect(active()).toBe(FILES[0])
    await key('ArrowDown')
    await key('Enter')
    expect(value.value).toBe(FILES[1])
    // It opens again at the choice.
    await key('ArrowDown')
    expect(active()).toBe(FILES[1])
    await key('Tab')
    expect([options().length, value.value]).toEqual([0, FILES[1]])
  })

  it('keeps Escape to itself while the list is open', async () => {
    const outside = vi.fn()
    window.addEventListener('keydown', outside)
    show()
    await field().setValue('ink')
    await key('Escape')
    expect([options().length, field().element.value, outside.mock.calls.length]).toEqual([0, '', 0])
    await key('Escape')
    expect(outside).toHaveBeenCalledTimes(1)
    window.removeEventListener('keydown', outside)
  })

  it('leaves the choice as it was when the field is left without a pick, and clears it with the button', async () => {
    value.value = FILES[1]
    show()
    await field().setValue('holo')
    await field().trigger('blur')
    expect([value.value, field().element.value]).toEqual([FILES[1], FILES[1]])
    await body().get('button[aria-label^="Clear"]').trigger('click')
    expect([value.value, field().element.value, document.activeElement === field().element]).toEqual(['', '', true])
    expect(body().find('button[aria-label^="Clear"]').exists()).toBe(false)
  })

  it('marks a file that is gone, once the files are known', async () => {
    value.value = 'gone.safetensors'
    show({ ready: false })
    expect(field().element.value).toBe('gone.safetensors')
    await field().trigger('click')
    expect(body().text()).toContain('Loading')
    wrapper!.unmount()
    show()
    expect(field().element.value).toBe('gone.safetensors (missing)')
    expect(value.value).toBe('gone.safetensors')
  })

  it('draws a part of a long list and says how many more there are', async () => {
    show({ files: Array.from({ length: 3000 }, (_, index) => `folder/file${index}.safetensors`) })
    await field().trigger('click')
    expect(options()).toHaveLength(50)
    expect(body().text()).toContain(`${(2950).toLocaleString()} more. Type to narrow the list.`)
    await field().setValue('file2999')
    expect(names()).toEqual(['folder/file2999.safetensors'])
  })

  it('leaves nothing on the page when it goes away with its list open', async () => {
    show()
    await field().trigger('click')
    expect(options()).toHaveLength(4)
    wrapper!.unmount()
    wrapper = null
    await flushPromises()
    expect(body().findAll('[role="listbox"], [data-slot="popover-content"]')).toHaveLength(0)
  })
})

describe('the previews of the file picker', () => {
  it('asks for the library once, when a list opens, and matches by path before file name', async () => {
    const { calls } = library({ loras: [item('characters', 'holo_ilxl.safetensors', 'right'), item('other', 'holo_ilxl.safetensors', 'wrong'), item('moved', 'ink_lines.safetensors', 'ink'), item('a', 'detail.safetensors', 'one'), item('b', 'detail.safetensors', 'two')] })
    show()
    await flushPromises()
    expect(calls).toHaveLength(0)
    await field().trigger('click')
    await flushPromises()
    // Two files with the name of the last one: none of them is guessed.
    expect(images()).toEqual(['/api/lm/previews?path=right.png', '/api/lm/previews?path=ink.png', '', ''])
    await key('Escape')
    await field().trigger('click')
    await flushPromises()
    expect(calls.map((call) => call.path)).toEqual(['loras/list'])
  })

  it('reads every page', async () => {
    const { calls } = library({ loras: FILES.map((name) => item(name.split(/[\\/]/).slice(0, -1).join('/'), name.split(/[\\/]/).pop()!)) }, { pageSize: 3 })
    show()
    await field().trigger('click')
    await flushPromises()
    expect(calls.map((call) => call.page)).toEqual([1, 2])
    expect(images().every(Boolean)).toBe(true)
  })

  it('tells a checkpoint from a diffusion model with the same path', async () => {
    library({ checkpoints: [item('', 'base.safetensors', 'checkpoint', { sub_type: 'checkpoint' }), item('', 'base.safetensors', 'unet', { sub_type: 'diffusion_model' })] })
    show({ folder: 'checkpoints', files: ['base.safetensors'] })
    await field().trigger('click')
    await flushPromises()
    expect([thumbs.of('checkpoints', 'base.safetensors').thumb, thumbs.of('diffusion_models', 'base.safetensors').thumb]).toEqual(['/api/lm/previews?path=checkpoint.png', '/api/lm/previews?path=unet.png'])
  })

  it('blurs a mature preview when the setting says so', async () => {
    useAppSettings().settings.value = { blur_mature_content: true }
    library({ loras: [item('characters', 'holo_ilxl.safetensors', 'a', { preview_nsfw_level: 8 }), item('styles', 'ink_lines.safetensors', 'b', { preview_nsfw_level: 1 })] })
    show()
    await field().trigger('click')
    await flushPromises()
    expect(options().slice(0, 2).map((option) => option.get('img').classes('blur-[6px]'))).toEqual([true, false])
  })

  it('works without them: a folder the library does not show, and a request that failed', async () => {
    const { calls, options: server } = library({}, { fail: true })
    show({ folder: 'upscale_models' })
    await field().trigger('click')
    await flushPromises()
    expect([calls.length, options().length]).toEqual([0, 4])
    wrapper!.unmount()
    show()
    await field().trigger('click')
    await flushPromises()
    expect([calls.length, options().length]).toEqual([1, 4])
    // The next list that opens tries again.
    server.fail = false
    await key('Escape')
    await key('ArrowDown')
    await flushPromises()
    expect(calls).toHaveLength(2)
  })

  it('shows the preview of the choice in the closed field, and asks for its library without opening the list', async () => {
    value.value = FILES[0]
    useAppSettings().settings.value = { blur_mature_content: true }
    const { calls } = library({ loras: [item('characters', 'holo_ilxl.safetensors', 'holo', { preview_nsfw_level: 8 })] })
    show()
    const tile = () => body().find('[data-testid="studio-picker-thumb"]')
    // The empty tile holds the place until the library answered.
    expect([tile().exists(), tile().find('img').exists()]).toEqual([true, false])
    await flushPromises()
    expect([tile().get('img').attributes('src'), tile().get('img').classes('blur-[6px]')]).toEqual(['/api/lm/previews?path=holo.png', true])
    await field().trigger('click')
    await flushPromises()
    expect(calls.map((call) => call.path)).toEqual(['loras/list'])
    await options()[1].trigger('click')
    expect([tile().exists(), tile().find('img').exists()]).toEqual([true, false])
    await body().get('button[aria-label^="Clear"]').trigger('click')
    expect(tile().exists()).toBe(false)
  })

  it('aborts the request for the choice when the dialog goes away', async () => {
    value.value = FILES[0]
    const { calls } = library({}, { hold: true })
    show()
    await flushPromises()
    wrapper!.unmount()
    wrapper = null
    expect(calls.map((call) => call.signal!.aborted)).toEqual([true])
  })

  it('aborts the request when the dialog goes away', async () => {
    const { calls } = library({}, { hold: true })
    show()
    await field().trigger('click')
    await flushPromises()
    expect(calls[0].signal!.aborted).toBe(false)
    wrapper!.unmount()
    wrapper = null
    await flushPromises()
    expect([calls[0].signal!.aborted, calls.length]).toEqual([true, 1])
  })
})

describe('the link to the library', () => {
  const link = () => body().find('[data-testid="studio-picker-open"]')
  const rowLinks = () => options().map((option) => option.find('[data-testid="studio-picker-row-open"]'))
  const opened = (element: DOMWrapper<Element>) => {
    const url = new URL(element.attributes('href')!)
    return [url.pathname, url.searchParams.get('open'), [...url.searchParams.keys()].join()]
  }

  beforeEach(() => setBasePathsForTesting({ appBase: 'http://x/proxy/lm-ui/', appPath: '/proxy/lm-ui/', mountPrefix: '/proxy' }))
  afterEach(() => setBasePathsForTesting(null))

  it('opens the chosen file in a new tab, and is there only for a file the library knows', async () => {
    value.value = FILES[2]
    library({ loras: [{ ...item('styles', 'Flat Colour.safetensors'), file_path: 'D:\\models\\styles\\Flat Colour.safetensors' }] })
    show()
    expect(link().exists()).toBe(false)
    await flushPromises()
    expect(opened(link())).toEqual(['/proxy/lm-ui/loras', 'D:/models/styles/Flat Colour.safetensors', 'open'])
    expect([link().element.tagName, link().attributes('target'), link().attributes('rel'), link().attributes('tabindex'), link().attributes('aria-label')]).toEqual(['A', '_blank', 'noopener', undefined, `Open ${FILES[2]} in the library (new tab)`])
    value.value = FILES[1]
    await flushPromises()
    expect(link().exists()).toBe(false)
  })

  it('has one on each known row, outside the list of a screen reader, that does not pick the row', async () => {
    library({ loras: [item('characters', 'holo_ilxl.safetensors')] })
    show()
    await field().trigger('click')
    await flushPromises()
    expect(rowLinks().map((row) => row.exists())).toEqual([true, false, false, false])
    const [row] = rowLinks()
    expect([row.attributes('target'), row.attributes('rel'), row.attributes('tabindex'), row.element.closest('[aria-hidden="true"]') !== null]).toEqual(['_blank', 'noopener', '-1', true])
    expect(opened(row)[0]).toBe('/proxy/lm-ui/loras')
    row.element.addEventListener('click', (event) => event.preventDefault())
    await row.trigger('click')
    expect([value.value, options().length]).toEqual(['', 4])
  })

  it('keeps the list while another tab has the focus', async () => {
    show()
    field().element.focus()
    await field().trigger('click')
    await field().trigger('blur')
    expect(options()).toHaveLength(4)
    field().element.blur()
    await flushPromises()
    expect(options()).toHaveLength(0)
  })

  it('finds text encoders and VAE among the other models, each only in its own folder', async () => {
    const { calls } = library({ other: [item('', 'same.safetensors', 'vae', { sub_type: 'vae' }), item('', 'clip.safetensors', 'clip', { sub_type: 'text_encoder' })] })
    show({ folder: 'vae', files: ['same.safetensors', 'clip.safetensors'] })
    await field().trigger('click')
    await flushPromises()
    expect(calls.map((call) => call.path)).toEqual(['other/list'])
    expect(images()).toEqual(['/proxy/api/lm/previews?path=vae.png', ''])
    expect(opened(rowLinks()[0])[0]).toBe('/proxy/lm-ui/other')
    expect([thumbs.of('text_encoders', 'clip.safetensors').thumb, thumbs.of('text_encoders', 'same.safetensors').thumb]).toEqual(['/api/lm/previews?path=clip.png', undefined])
  })
})
