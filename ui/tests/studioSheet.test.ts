/** Step 3 of the Studio, the sheet: its tiles and their states, the first picture, recolour, dress, try, save, and what goes when the step goes. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, ref, shallowRef } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { setFetch } from '@/api/http'
import type { StudioDesign, StudioEngines, StudioPicture } from '@/api/studio'
import StudioSheetStep from '@/components/studio/StudioSheetStep.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { shadeOf } from '@/utils/characterColours'
import { blankLook, blankState, MAX_WEAR, QUICK, SOURCE, withDress, withLook, withSheet, withView, type StudioJob, type StudioLook, type StudioSheet, type StudioState } from '@/utils/studio'
import { json } from './characterBackend'

vi.mock('@/utils/sheet', async (original) => ({
  ...(await original<typeof import('@/utils/sheet')>()),
  // jsdom draws nothing: a picture of 4 x 4 in one colour, and a sheet as an empty file.
  loadPixels: vi.fn(async () => ({ width: 4, height: 4, data: new Uint8ClampedArray(Array.from({ length: 16 }, () => [110, 31, 51, 255]).flat()) })),
  canvasBlob: vi.fn(async () => new Blob(['sheet'], { type: 'image/png' })),
}))

const DESIGN = 'design1'
const VIEWS = ['front', 'threequarter', 'side', 'back', 'face', 'smile', 'laugh', 'angry', 'sad', 'surprised']
const label = (view: string) => `${view[0].toUpperCase()}${view.slice(1)} view`
const ENGINES: StudioEngines = { families: [], views: VIEWS.map((id) => ({ id, label: label(id), size: 'body' })), sizes: {}, limits: { loras: 4, references: 3 }, samplers: [], schedulers: [] }

const look = (more: Partial<StudioLook> = {}): StudioLook => ({
  ...blankLook(),
  face: 'silver hair, blue eyes',
  body: 'adult woman, tall',
  outfit: { name: 'Travel coat', tags: 'brown coat, red scarf, black boots', description: '', palette: {} },
  ...more,
})
const job = (id: string, sheet: string, slot: string, more: Partial<StudioJob> = {}): StudioJob => ({ id, kind: 'view', sheet, slot, seed: 1, text: '', created: 1, failed: '', extra: {}, ...more })
const picture = (id: string, kind: StudioPicture['kind'], note: Record<string, unknown> = {}): StudioPicture => ({ id, kind, width: 832, height: 1216, size: 1000, created: 1, note })
const withPictures = (state: StudioState, sheet: string, views: Record<string, string>) => Object.entries(views).reduce((next, [view, id]) => withView(next, sheet, view, { picture: id }), state)

interface Options {
  state?: StudioState
  picked?: string
  character?: string
  pictures?: StudioPicture[]
  engine?: boolean
  comfy?: boolean | null
}

/** A store of the shape of useStudio: the state follows the changes of the step, everything that draws is a spy. */
function makeStore(options: Options = {}) {
  const state = shallowRef(options.state ?? blankState(look(), 'sheet'))
  const design = shallowRef<StudioDesign<unknown> | null>({ id: DESIGN, name: 'Mira', revision: 1, created: 1, modified: 1, character: options.character ?? '', picked: options.picked ?? 'picked1', state: {}, pictures: options.pictures ?? [], size: 0 })
  const composed = { reference: {} as HTMLCanvasElement, design: {} as HTMLCanvasElement | null, views: 1 }
  const store = {
    design,
    state,
    name: ref('Mira'),
    picked: ref(options.picked ?? 'picked1'),
    character: ref(options.character ?? ''),
    pictures: computed(() => design.value?.pictures ?? []),
    busy: ref<'character' | 'try' | 'clean' | null>(null),
    engines: shallowRef<StudioEngines | null>(ENGINES),
    engine: ref(options.engine === false ? null : { id: 'edit1' }),
    comfy: ref<boolean | null>(options.comfy === undefined ? true : options.comfy),
    wanted: ref<'draft' | 'edit' | null>(null),
    progress: ref<Record<string, number>>({}),
    build: shallowRef(null),
    openSheet: vi.fn((id: string) => void (state.value = { ...state.value, open: id })),
    editSheet: vi.fn((id: string, patch: Partial<StudioSheet>) => void (state.value = withSheet(state.value, id, (entry) => ({ ...entry, ...patch })))),
    setFix: vi.fn((id: string, slot: string, fix: string) => void (state.value = withView(state.value, id, slot, { fix }))),
    setBlocks: vi.fn((blocks: StudioState['blocks']) => void (state.value = { ...state.value, blocks })),
    setLook: vi.fn((next: StudioLook) => void (state.value = withLook(state.value, next))),
    setStep: vi.fn(),
    draw: vi.fn(async () => true),
    drawMissing: vi.fn(async () => undefined),
    quickSheet: vi.fn(async () => true),
    openInComfy: vi.fn(async () => true),
    alter: vi.fn(async () => true),
    cancel: vi.fn(async () => undefined),
    dress: vi.fn(async () => undefined),
    removeSheet: vi.fn((id: string) => void (state.value = { ...state.value, sheets: state.value.sheets.filter((entry) => entry.id !== id), open: 'outfit' })),
    removePictures: vi.fn(async () => undefined),
    compose: vi.fn(async () => composed),
    tryScene: vi.fn(async () => true),
    saveCharacter: vi.fn(async () => ({ id: 'abcd1234', name: 'Mira' })),
  }
  return store
}
type Store = ReturnType<typeof makeStore>

/** The tag routes of the manager, with a catalog; gives the groups the picker searched. */
function tagRoutes() {
  const slots: (string | null)[] = []
  setFetch(async (input) => {
    const url = new URL(String(input), 'http://x')
    const tag = { name: 'red_cape', category: 'general', postCount: 10, alias: null, slot: null, slotLabel: null, summary: '', favorite: false, note: '', aliases: '' }
    if (url.pathname.endsWith('tags/search')) slots.push(url.searchParams.get('slot'))
    return json({ success: true, spaces: true, escape: true, items: [tag], slots: [], total: 0, limit: null, hasMore: false })
  })
  return slots
}

describe('the step Sheet of the Studio', () => {
  let wrapper: VueWrapper | null = null
  let created: string[] = []
  const revoke = vi.fn()
  const body = () => new DOMWrapper(document.body)
  const find = (id: string) => body().find(`[data-testid="${id}"]`)
  const get = (id: string) => body().get(`[data-testid="${id}"]`)
  const tile = (sheet: string, view: string) => get(`studio-tile-${sheet}-${view}`)
  /** Completes the tag at the end of `text` with the first suggestion. */
  async function complete(id: string, text: string): Promise<void> {
    ;(get(id).element as HTMLElement).focus()
    await get(id).setValue(text)
    await vi.waitFor(() => expect(find('tag-suggestions').exists()).toBe(true))
    await get(id).trigger('keydown', { key: 'Enter' })
    await flushPromises()
  }
  async function browse(id: string): Promise<void> {
    await get(id).element.parentElement!.querySelector<HTMLElement>('[data-testid="tag-picker-open"]')!.click()
    await vi.waitFor(() => expect(find('tag-picker-row').exists()).toBe(true))
  }
  const tileStates = () => body().findAll('[data-testid="studio-views"] li').map((entry) => [entry.get('h4').text(), entry.attributes('data-state')])

  async function open(options: Options = {}): Promise<Store> {
    const store = makeStore(options)
    const blank = { template: '<div></div>' }
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: blank }, { path: '/characters', name: 'characters', component: blank }] })
    wrapper = mount(StudioSheetStep, { props: { studio: store as unknown as StudioStore }, global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return store
  }

  async function menu(view: string, item: string): Promise<void> {
    await body().get(`button[aria-label="More for ${label(view)}"]`).trigger('keydown', { key: 'Enter' })
    await flushPromises()
    ;[...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((entry) => entry.textContent?.trim() === item)!.click()
    await flushPromises()
  }

  async function answer(ok: boolean): Promise<void> {
    await flushPromises()
    useConfirm().confirmState.value!.resolve(ok)
    await flushPromises()
  }

  beforeEach(() => {
    created = []
    revoke.mockClear()
    URL.createObjectURL = vi.fn(() => (created.push(`blob:sheet-${created.length + 1}`), created.at(-1)!))
    URL.revokeObjectURL = revoke
    useAppSettings().settings.value = {}
    useToasts().toasts.value = []
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    setFetch(null)
    document.body.innerHTML = ''
  })

  describe('the sheets and their views', () => {
    it('names the sheets: the outfit of the look, the base by its kind, a dress sheet by its name', async () => {
      const store = await open({ state: withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'white sundress') })
      expect(body().findAll('[data-testid="studio-sheet-tab"]').map((tab) => [tab.text(), tab.attributes('aria-selected')])).toEqual([['Travel coat', 'false'], ['Base (grey layer)', 'false'], ['Summer dress', 'true']])
      await body().findAll('[data-testid="studio-sheet-tab"]')[1].trigger('click')
      expect(store.openSheet).toHaveBeenCalledWith('base')
      expect(get('studio-sheet-name').text()).toBe('Base (grey layer)')
      store.setLook(look({ base: 'nude', outfit: { name: ' ', tags: '', description: '', palette: {} } }))
      await flushPromises()
      expect(body().findAll('[data-testid="studio-sheet-tab"]').map((tab) => tab.text()).slice(0, 2)).toEqual(['Outfit', 'Base (nude)'])
    })

    it('moves between the sheets with the arrow keys and removes a dress sheet only after a confirm', async () => {
      const store = await open({ state: withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'white sundress') })
      await body().get('[role="tablist"]').trigger('keydown', { key: 'Home' })
      expect(store.openSheet).toHaveBeenLastCalledWith('outfit')
      expect(find('studio-sheet-remove').exists()).toBe(false)
      await body().get('[role="tablist"]').trigger('keydown', { key: 'End' })
      void get('studio-sheet-remove').trigger('click')
      await answer(false)
      expect(store.removeSheet).not.toHaveBeenCalled()
      void get('studio-sheet-remove').trigger('click')
      await answer(true)
      expect(store.removeSheet).toHaveBeenCalledWith('dress-1')
      expect(document.activeElement?.id).toBe('studio-sheet-tab-outfit')
    })

    it('shows one tile per view of the layout and changes the layout', async () => {
      const store = await open()
      expect(tileStates().map(([name]) => name)).toEqual(['front', 'threequarter', 'side', 'back', 'face', 'smile'].map(label))
      await get('studio-layout-faces').setValue(true)
      expect(store.editSheet).toHaveBeenCalledWith('outfit', { layout: 'faces' })
      expect(tileStates().map(([name]) => name)).toEqual(['face', 'smile', 'laugh', 'angry', 'sad', 'surprised'].map(label))
      await get('studio-layout-outfit').setValue(true)
      expect(tileStates().map(([name]) => name)).toEqual(['front', 'back'].map(label))
    })

    it('shows each tile in its state: empty, waiting, being drawn, failed with the reason, and the picture', async () => {
      const state = withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' })
      const store = await open({ state: { ...state, jobs: [job('j-wait', 'outfit', 'threequarter'), job('j-run', 'outfit', 'side'), job('j-fail', 'outfit', 'back', { failed: 'Out of memory' })] } })
      store.progress.value = { 'j-run': 0.42 }
      await flushPromises()
      expect(tileStates()).toEqual([[label('front'), 'picture'], [label('threequarter'), 'waiting'], [label('side'), 'drawing'], [label('back'), 'failed'], [label('face'), 'empty'], [label('smile'), 'empty']])

      expect(tile('outfit', 'front').get('img').attributes('src')).toContain(`studio/designs/${DESIGN}/pictures/pic-front`)
      expect(tile('outfit', 'front').get('img').attributes('src')).toContain('thumb=1')
      expect(tile('outfit', 'face').text()).toContain('Not drawn yet')
      expect(tile('outfit', 'threequarter').text()).toContain('Waiting in the queue')
      expect(tile('outfit', 'threequarter').find('[role="progressbar"]').exists()).toBe(false)
      expect(tile('outfit', 'side').text()).toContain('Being drawn, 42%')
      expect(tile('outfit', 'side').get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
      expect(tile('outfit', 'back').get('[role="alert"]').text()).toContain('Out of memory')

      await get('studio-tile-outfit-threequarter-cancel').trigger('click')
      expect(store.cancel).toHaveBeenLastCalledWith('j-wait')
      expect(find('studio-tile-outfit-threequarter-draw').exists()).toBe(false)
      await get('studio-tile-outfit-back-dismiss').trigger('click')
      expect(store.cancel).toHaveBeenLastCalledWith('j-fail')
      await get('studio-tile-outfit-back-draw').trigger('click')
      expect(get('studio-tile-outfit-back-draw').text()).toBe('Draw again')
      expect(store.draw).toHaveBeenLastCalledWith('outfit', 'back')
    })

    it('draws a view, and draws it again with what is written as wrong', async () => {
      const store = await open({ state: withPictures(blankState(look(), 'sheet'), 'outfit', { back: 'pic-back' }) })
      expect(get('studio-tile-outfit-face-draw').text()).toBe('Draw')
      expect(find('studio-tile-outfit-face-fix').exists()).toBe(false)
      await get('studio-tile-outfit-face-draw').trigger('click')
      expect(store.draw).toHaveBeenLastCalledWith('outfit', 'face')

      const fix = get('studio-tile-outfit-back-fix')
      expect(fix.attributes('aria-label')).toBe(`What is wrong with ${label('back')}?`)
      await fix.setValue('the scarf is missing')
      expect(store.setFix).toHaveBeenLastCalledWith('outfit', 'back', 'the scarf is missing')
      expect(store.state.value.sheets[0].views.back.fix).toBe('the scarf is missing')
      expect(get('studio-tile-outfit-back-draw').attributes('aria-label')).toBe(`Draw again: ${label('back')}`)
      await get('studio-tile-outfit-back-draw').trigger('click')
      expect(store.draw).toHaveBeenLastCalledWith('outfit', 'back')
    })

    it('draws the missing views and says how many there are', async () => {
      const state = withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front', back: 'pic-back' })
      const store = await open({ state: { ...state, jobs: [job('j-side', 'outfit', 'side')] } })
      expect(get('studio-draw-missing').text()).toBe('Draw missing views (3)')
      await get('studio-draw-missing').trigger('click')
      expect(store.drawMissing).toHaveBeenCalledWith('outfit')
      store.state.value = withPictures(store.state.value, 'outfit', { threequarter: 'a', face: 'b', smile: 'c' })
      await flushPromises()
      expect(get('studio-draw-missing').text()).toBe('Draw missing views (0)')
      expect(get('studio-draw-missing').attributes('disabled')).toBeDefined()
    })

    it('opens a picture large, and the workflow of a view in ComfyUI', async () => {
      const store = await open({ state: withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' }) })
      await get('studio-tile-outfit-front-open').trigger('click')
      await flushPromises()
      const viewer = get('studio-viewer')
      expect(viewer.get('h2').text()).toBe(label('front'))
      expect(viewer.get('img').attributes('src')).toMatch(/pictures\/pic-front$/)
      expect(viewer.attributes('role')).toBe('dialog')
      await viewer.get('button[aria-label="Close"]').trigger('click')
      await flushPromises()
      expect(find('studio-viewer').exists()).toBe(false)

      await menu('front', 'Open in ComfyUI')
      expect(store.openInComfy).toHaveBeenCalledWith('outfit', 'front')
    })
  })

  describe('the first picture of a sheet', () => {
    const onBase = (more: Partial<StudioLook> = {}) => ({ ...blankState(look(more), 'sheet'), open: 'base' })

    it('explains what is drawn for a base and draws it; the views wait for it', async () => {
      const store = await open({ state: onBase() })
      expect(get('studio-source-explain').text()).toContain('grey base layer')
      expect(get('studio-tile-base-front-draw').attributes('disabled')).toBeDefined()
      expect(get('studio-draw-missing').attributes('disabled')).toBeDefined()
      expect(find('studio-source-name').exists()).toBe(false)
      await get('studio-tile-base-source-draw').trigger('click')
      expect(store.draw).toHaveBeenCalledWith('base', SOURCE)

      store.setLook(look({ base: 'nude' }))
      await flushPromises()
      expect(get('studio-source-explain').text()).toContain('nude')
    })

    it('shows the first picture small with Draw again and a field for what is wrong', async () => {
      const store = await open({ state: withView(onBase(), 'base', SOURCE, { picture: 'pic-base' }) })
      expect(get('studio-tile-base-source').get('img').attributes('src')).toContain('pic-base')
      expect(get('studio-tile-base-source-draw').text()).toBe('Draw again')
      await get('studio-tile-base-source-fix').setValue('still wears the scarf')
      expect(store.setFix).toHaveBeenLastCalledWith('base', SOURCE, 'still wears the scarf')
      expect(get('studio-tile-base-front-draw').attributes('disabled')).toBeUndefined()
      expect(get('studio-tile-base-source').find('button[aria-label^="More for"]').exists()).toBe(false)
    })

    it('needs no first picture for an outfit sheet, nor for the base of a look without an outfit', async () => {
      await open()
      expect(find('studio-source').exists()).toBe(false)
      wrapper!.unmount()
      await open({ state: blankState(look({ outfit: null }), 'sheet') })
      expect(find('studio-source').exists()).toBe(false)
      expect(get('studio-tile-base-front-draw').attributes('disabled')).toBeUndefined()
    })

    it('gives a dress sheet its name and what it wears as fields, and asks for the base first', async () => {
      const store = await open({ state: withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'white sundress') })
      expect((get('studio-source-name').element as HTMLInputElement).value).toBe('Summer dress')
      expect(get('studio-source-needs-base').text()).toContain('The base has no picture yet')
      expect(get('studio-tile-dress-1-source-draw').attributes('disabled')).toBeDefined()
      await get('studio-source-needs-base').get('button').trigger('click')
      expect(store.openSheet).toHaveBeenLastCalledWith('base')

      store.state.value = withView({ ...store.state.value, open: 'dress-1' }, 'base', SOURCE, { picture: 'pic-base' })
      await flushPromises()
      expect(find('studio-source-needs-base').exists()).toBe(false)
      await get('studio-source-name').setValue('Beach dress')
      await get('studio-source-wear').setValue('')
      expect(store.editSheet.mock.calls.slice(-2)).toEqual([['dress-1', { name: 'Beach dress' }], ['dress-1', { wear: '' }]])
      expect(get('studio-source').text()).toContain('Say what the character wears first.')
      expect(get('studio-tile-dress-1-source-draw').attributes('disabled')).toBeDefined()
      await get('studio-source-wear').setValue('blue sundress, sandals')
      await get('studio-tile-dress-1-source-draw').trigger('click')
      expect(store.draw).toHaveBeenCalledWith('dress-1', SOURCE)
    })

    it('suggests and browses clothing tags for what a dress sheet wears', async () => {
      const slots = tagRoutes()
      const store = await open({ state: withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'sandals') })
      const wear = get('studio-source-wear')
      expect([wear.attributes('maxlength'), wear.attributes('aria-describedby')]).toEqual([String(MAX_WEAR), 'studio-source-wear-hint'])
      await complete('studio-source-wear', 'sandals, red')
      expect(store.editSheet).toHaveBeenLastCalledWith('dress-1', { wear: 'sandals, red cape, ' })
      expect((wear.element as HTMLTextAreaElement).value).toBe('sandals, red cape, ')
      await browse('studio-source-wear')
      expect(slots).toEqual(['clothing'])
      await get('tag-picker-row').trigger('click')
      expect(store.editSheet).toHaveBeenLastCalledWith('dress-1', { wear: 'sandals, ' })
    })

    it('says that no draft was picked, and leads to the drafts', async () => {
      const store = await open({ picked: '' })
      expect(get('studio-sheet-unpicked').text()).toContain('No draft was picked yet')
      expect(get('studio-tile-outfit-front-draw').attributes('disabled')).toBeDefined()
      await get('studio-sheet-to-drafts').trigger('click')
      expect(store.setStep).toHaveBeenCalledWith('drafts')
      await body().findAll('[data-testid="studio-sheet-tab"]')[1].trigger('click')
      expect(find('studio-sheet-unpicked').exists()).toBe(true)
      expect(get('studio-tile-base-source-draw').attributes('disabled')).toBeDefined()
    })
  })

  describe('changing a picture', () => {
    const drawn = () => withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' })

    it('offers recolour and change only for a view that has a picture', async () => {
      await open({ state: drawn() })
      await body().get(`button[aria-label="More for ${label('back')}"]`).trigger('keydown', { key: 'Enter' })
      await flushPromises()
      const items = body().findAll('[role="menuitem"]').map((entry) => [entry.text(), entry.attributes('data-disabled') !== undefined])
      expect(items).toEqual([['Recolour…', true], ['Change…', true], ['Open in ComfyUI', false]])
    })

    it('recolours a part with the word of the colour, and changes the tags and the swatch of the look', async () => {
      const store = await open({ state: drawn() })
      await menu('front', 'Recolour…')
      const dialog = get('studio-recolour')
      expect(dialog.findAll('input[type="radio"]').map((entry) => entry.attributes('value'))).toEqual(['body:hair', 'body:eyes', 'body:skin', 'outfit:coat', 'outfit:scarf', 'outfit:boots'])
      expect((get('studio-recolour-part-body-hair').element as HTMLInputElement).checked).toBe(true)
      await get('studio-recolour-part-outfit-scarf').setValue(true)
      expect((get('studio-recolour-colour').element as HTMLInputElement).value).toBe(shadeOf('red'))
      await get('studio-recolour-colour').setValue(shadeOf('mustard'))
      expect(get('studio-recolour-word').text()).toBe('The instruction says: change the scarf to mustard.')
      expect((get('studio-recolour-look').element as HTMLInputElement).checked).toBe(true)

      await dialog.trigger('submit')
      await flushPromises()
      expect(store.alter).toHaveBeenCalledWith('outfit', 'front', { kind: 'recolour', part: 'scarf', colour: 'mustard' })
      expect(store.setLook).toHaveBeenCalledTimes(1)
      expect(store.state.value.look.outfit).toMatchObject({ tags: 'brown coat, mustard scarf, black boots', palette: { scarf: shadeOf('mustard') } })
      expect(store.state.value.look.face).toBe('silver hair, blue eyes')
      expect(find('studio-recolour').exists()).toBe(false)
    })

    it('takes the colour from a click in the picture, and leaves the look alone when that is switched off', async () => {
      const store = await open({ state: drawn() })
      await menu('front', 'Recolour…')
      const image = get('studio-recolour-picture')
      image.element.getBoundingClientRect = () => ({ left: 10, top: 20, width: 100, height: 200, right: 110, bottom: 220, x: 10, y: 20, toJSON: () => ({}) })
      await image.trigger('click', { clientX: 60, clientY: 120 })
      expect((get('studio-recolour-colour').element as HTMLInputElement).value).toBe('#6e1f33')
      expect(get('studio-recolour-word').text()).toBe('The instruction says: change the hair to burgundy.')
      await get('studio-recolour-look').setValue(false)
      await get('studio-recolour').trigger('submit')
      await flushPromises()
      expect(store.alter).toHaveBeenCalledWith('outfit', 'front', { kind: 'recolour', part: 'hair', colour: 'burgundy' })
      expect(store.setLook).not.toHaveBeenCalled()
    })

    it('changes a body colour in the face tags and the palette, and the look stays when the picture was not queued', async () => {
      const store = await open({ state: drawn() })
      store.alter.mockResolvedValueOnce(false)
      await menu('front', 'Recolour…')
      await get('studio-recolour-colour').setValue(shadeOf('pink'))
      await get('studio-recolour').trigger('submit')
      await flushPromises()
      expect(store.setLook).not.toHaveBeenCalled()
      expect(get('studio-recolour').get('[role="alert"]').text()).toBe('The picture was not put in the queue.')
      await get('studio-recolour').trigger('submit')
      await flushPromises()
      expect(store.state.value.look).toMatchObject({ face: 'pink hair, blue eyes', palette: { hair: shadeOf('pink') } })
    })

    it('recolours a dress sheet in what it wears', async () => {
      let state = withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'white sundress, sandals')
      state = withPictures(withView(state, 'base', SOURCE, { picture: 'pic-base' }), 'dress-1', { [SOURCE]: 'pic-dress', front: 'pic-front' })
      const store = await open({ state })
      await menu('front', 'Recolour…')
      await get('studio-recolour-part-outfit-sundress').setValue(true)
      await get('studio-recolour-colour').setValue(shadeOf('teal'))
      await get('studio-recolour').trigger('submit')
      await flushPromises()
      expect(store.alter).toHaveBeenCalledWith('dress-1', 'front', { kind: 'recolour', part: 'sundress', colour: 'teal' })
      expect(store.editSheet).toHaveBeenLastCalledWith('dress-1', { wear: 'teal sundress, sandals' })
      expect(store.setLook).not.toHaveBeenCalled()
    })

    it('changes a view in one sentence', async () => {
      const store = await open({ state: drawn() })
      await menu('front', 'Change…')
      const dialog = body().get('[role="dialog"]')
      expect(dialog.get('h2').text()).toBe(`Change ${label('front')}`)
      await dialog.get('form').trigger('submit')
      expect(store.alter).not.toHaveBeenCalled()
      await dialog.get('input').setValue(' shorter hair, no scarf ')
      await dialog.get('form').trigger('submit')
      await flushPromises()
      expect(store.alter).toHaveBeenCalledWith('outfit', 'front', { kind: 'change', sentence: 'shorter hair, no scarf' })
      expect(body().find('[role="dialog"]').exists()).toBe(false)
    })
  })

  describe('dress, try and save', () => {
    it('offers Dress only when the base has a picture, and dresses it in a name and what it wears', async () => {
      const store = await open()
      expect(find('studio-sheet-dress').exists()).toBe(false)
      store.state.value = withView(store.state.value, 'base', SOURCE, { picture: 'pic-base' })
      await flushPromises()
      await get('studio-sheet-dress').trigger('click')
      await flushPromises()
      expect(document.activeElement).toBe(get('studio-dress-name').element)
      await get('studio-dress').trigger('submit')
      expect(store.dress).not.toHaveBeenCalled()
      await get('studio-dress-name').setValue(' Plate armour ')
      await get('studio-dress').trigger('submit')
      expect(get('studio-dress').get('[role="alert"]').text()).toBe('Say what the character wears first.')
      await get('studio-dress-wear').setValue('steel plate armour, red cape')
      await get('studio-dress').trigger('submit')
      await flushPromises()
      expect(store.dress).toHaveBeenCalledWith('Plate armour', 'steel plate armour, red cape')
      expect(find('studio-dress').exists()).toBe(false)
    })

    it('suggests and browses clothing tags while dressing, and offers neither while it is busy', async () => {
      const slots = tagRoutes()
      const store = await open({ state: withView(blankState(look(), 'sheet'), 'base', SOURCE, { picture: 'pic-base' }) })
      store.dress.mockImplementation(() => new Promise(() => undefined))
      await get('studio-sheet-dress').trigger('click')
      await flushPromises()
      await browse('studio-dress-wear')
      expect(slots).toEqual(['clothing'])
      await get('tag-picker-row').trigger('click')
      await get('tag-picker-search').trigger('keydown', { key: 'Escape' })
      await flushPromises()
      expect([find('tag-picker').exists(), (get('studio-dress-wear').element as HTMLTextAreaElement).value]).toEqual([false, 'red cape'])
      await complete('studio-dress-wear', 'boots, red')
      expect((get('studio-dress-wear').element as HTMLTextAreaElement).value).toBe('boots, red cape, ')
      await get('studio-dress-name').setValue('Cape')
      await get('studio-dress').trigger('submit')
      expect([get('studio-dress-wear').attributes('disabled'), get('studio-dress').get('[data-testid="tag-picker-open"]').attributes('disabled')]).toEqual(['', ''])
    })

    it('tries a scene and lists the tries of this sheet, newest first, with the ones that wait', async () => {
      const pictures = [picture('try-old', 'try', { sheet: 'outfit', scene: 'in a tavern' }), picture('try-other', 'try', { sheet: 'base', scene: 'elsewhere' }), picture('draft-1', 'draft'), picture('try-new', 'try', { sheet: 'outfit', scene: 'on a ship' })]
      const state = { ...blankState(look(), 'sheet'), jobs: [job('j-try', 'outfit', 'try:1', { kind: 'try', extra: { scene: 'in the rain' } }), job('j-else', 'base', 'try:2', { kind: 'try', extra: { scene: 'not here' } })] }
      const store = await open({ state, pictures })
      expect(get('studio-try-submit').attributes('disabled')).toBeDefined()
      await get('studio-try-scene').setValue(' reading by a fire ')
      await get('studio-try').get('form').trigger('submit')
      await flushPromises()
      expect(store.tryScene).toHaveBeenCalledWith('outfit', 'reading by a fire')
      expect((get('studio-try-scene').element as HTMLInputElement).value).toBe('')

      expect(body().findAll('[data-testid="studio-try-job"]').map((entry) => entry.get('p').text())).toEqual(['in the rain'])
      expect(get('studio-try-job').text()).toContain('Waiting in the queue')
      await get('studio-try-job-cancel').trigger('click')
      expect(store.cancel).toHaveBeenCalledWith('j-try')
      expect(body().findAll('[data-testid="studio-try-picture"]').map((entry) => entry.get('p').text())).toEqual(['on a ship', 'in a tavern'])

      await body().findAll('[data-testid="studio-try-open"]')[0].trigger('click')
      await flushPromises()
      expect(get('studio-viewer').get('img').attributes('src')).toMatch(/pictures\/try-new$/)
      await get('studio-viewer').get('button[aria-label="Close"]').trigger('click')

      void body().findAll('[data-testid="studio-try-remove"]')[1].trigger('click')
      await answer(false)
      expect(store.removePictures).not.toHaveBeenCalled()
      void body().findAll('[data-testid="studio-try-remove"]')[1].trigger('click')
      await answer(true)
      expect(store.removePictures).toHaveBeenCalledWith(['try-old'])
    })

    it('says so while the sheet of a try is put together', async () => {
      const store = await open()
      await get('studio-try-scene').setValue('on a ship')
      store.busy.value = 'try'
      await flushPromises()
      expect(get('studio-try-submit').text()).toBe('Putting the sheet together…')
      expect(get('studio-try-submit').attributes('disabled')).toBeDefined()
    })

    it('asks for the name of a new character, filled with the name of the look, and links to the character', async () => {
      const store = await open({ state: withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' }) })
      expect(get('studio-sheet-save').text()).toBe('Save character')
      expect(find('studio-sheet-character').exists()).toBe(false)
      await get('studio-sheet-save').trigger('click')
      await flushPromises()
      expect(store.saveCharacter).not.toHaveBeenCalled()
      const dialog = body().get('[role="dialog"]')
      expect((dialog.get('input').element as HTMLInputElement).value).toBe('Mira')
      await dialog.get('input').setValue('Mira the ranger')
      await dialog.get('form').trigger('submit')
      await flushPromises()
      expect(store.saveCharacter).toHaveBeenCalledWith('outfit', 'Mira the ranger')
      expect(body().find('[role="dialog"]').exists()).toBe(false)
      expect(get('studio-sheet-character').text()).toBe('Open the character')
      expect(get('studio-sheet-character').attributes('href')).toBe('/characters?open=abcd1234')
    })

    it('saves at once to the character of the design, a dress sheet as an outfit', async () => {
      let state = withDress(blankState(look(), 'sheet'), 'dress-1', 'Summer dress', 'white sundress')
      state = withPictures(state, 'dress-1', { [SOURCE]: 'pic-dress', front: 'pic-front' })
      const store = await open({ state, character: 'abcd1234' })
      expect(get('studio-sheet-save').text()).toBe('Save as outfit')
      await get('studio-sheet-save').trigger('click')
      await flushPromises()
      expect(body().find('[role="dialog"]').exists()).toBe(false)
      expect(store.saveCharacter).toHaveBeenCalledWith('dress-1', '')
      store.busy.value = 'character'
      await flushPromises()
      expect(get('studio-sheet-save').text()).toBe('Saving…')
      expect(get('studio-sheet-save').attributes('disabled')).toBeDefined()
    })

    it('keeps the name dialog open when the character was not saved, and saves nothing of an empty sheet', async () => {
      const store = await open()
      expect(get('studio-sheet-save').attributes('disabled')).toBeDefined()
      store.state.value = withPictures(store.state.value, 'outfit', { front: 'pic-front' })
      store.saveCharacter.mockResolvedValueOnce(null as never)
      await flushPromises()
      await get('studio-sheet-save').trigger('click')
      await flushPromises()
      await body().get('[role="dialog"] form').trigger('submit')
      await flushPromises()
      expect(body().get('[role="dialog"] [role="alert"]').text()).toBe('The character was not saved.')
      expect(find('studio-sheet-character').exists()).toBe(false)
    })
  })

  describe('without an edit model, and without ComfyUI', () => {
    it('says that views need an edit model, and offers to set one up or a quick sheet', async () => {
      const store = await open({ engine: false })
      expect(get('studio-sheet-no-engine').text()).toBe('Views are drawn by an edit model, and none is set up yet.')
      expect(find('studio-views').exists()).toBe(false)
      await get('studio-sheet-setup').trigger('click')
      expect(store.wanted.value).toBe('edit')
      const quick = get('studio-tile-outfit-quick-draw')
      expect(quick.text()).toBe('Quick sheet')
      await quick.trigger('click')
      expect(store.quickSheet).toHaveBeenCalledWith('outfit')
      expect(store.draw).not.toHaveBeenCalled()
      expect(get('studio-sheet-save').attributes('disabled')).toBeDefined()
    })

    it('shows the quick sheet with its job, and it can be saved like any sheet', async () => {
      const state = withView(blankState(look(), 'sheet'), 'outfit', QUICK, { picture: 'pic-quick' })
      const store = await open({ engine: false, character: 'abcd1234', state: { ...state, jobs: [job('j-quick', 'outfit', QUICK, { kind: 'source' })] } })
      store.progress.value = { 'j-quick': 0.5 }
      await flushPromises()
      expect(get('studio-tile-outfit-quick').attributes('data-state')).toBe('drawing')
      expect(get('studio-tile-outfit-quick').get('img').attributes('src')).toContain('pic-quick')
      expect(find('studio-tile-outfit-quick-fix').exists()).toBe(false)
      await get('studio-tile-outfit-quick-cancel').trigger('click')
      expect(store.cancel).toHaveBeenCalledWith('j-quick')
      await get('studio-sheet-save').trigger('click')
      expect(store.saveCharacter).toHaveBeenCalledWith('outfit', '')
    })

    it('keeps the views that were drawn, but draws none, when the edit model is gone', async () => {
      await open({ engine: false, state: withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' }) })
      expect(get('studio-tile-outfit-front').attributes('data-state')).toBe('picture')
      expect(get('studio-tile-outfit-front-draw').attributes('disabled')).toBeDefined()
      expect(get('studio-draw-missing').attributes('disabled')).toBeDefined()
    })

    it('disables everything that would draw while ComfyUI does not answer', async () => {
      let state = withView(blankState(look(), 'sheet'), 'base', SOURCE, { picture: 'pic-base' })
      state = withView(withPictures(state, 'outfit', { front: 'pic-front' }), 'outfit', QUICK, { picture: 'pic-quick' })
      const store = await open({ comfy: false, state })
      await get('studio-try-scene').setValue('on a ship')
      for (const id of ['studio-tile-outfit-front-draw', 'studio-tile-outfit-back-draw', 'studio-tile-outfit-quick-draw', 'studio-draw-missing', 'studio-sheet-dress', 'studio-try-submit']) expect(get(id).attributes('disabled'), id).toBeDefined()
      await get('studio-try').get('form').trigger('submit')
      expect(store.tryScene).not.toHaveBeenCalled()
      // Saving draws nothing.
      expect(get('studio-sheet-save').attributes('disabled')).toBeUndefined()
      await body().get(`button[aria-label="More for ${label('front')}"]`).trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(body().findAll('[role="menuitem"]').slice(0, 2).every((entry) => entry.attributes('data-disabled') !== undefined)).toBe(true)
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      await flushPromises()

      store.openSheet('base')
      await flushPromises()
      for (const id of ['studio-tile-base-source-draw', 'studio-tile-base-front-draw']) expect(get(id).attributes('disabled'), id).toBeDefined()

      store.comfy.value = null
      await flushPromises()
      expect(get('studio-tile-base-front-draw').attributes('disabled')).toBeUndefined()
    })
  })

  describe('both sheets as pictures', () => {
    const drawn = () => withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' })

    it('puts no sheet together while there is no view', async () => {
      const store = await open()
      expect(store.compose).not.toHaveBeenCalled()
      expect(get('studio-preview-empty').text()).toBe('The sheet is put together here as soon as a view is drawn.')
      expect(find('studio-preview-download').exists()).toBe(false)
    })

    it('shows the reference sheet and the design sheet, with a download, and switches the blocks', async () => {
      const store = await open({ state: drawn() })
      expect(store.compose).toHaveBeenCalledTimes(1)
      expect(store.compose.mock.calls[0]).toEqual([store.state.value.sheets[0]])
      expect(get('studio-preview-image').attributes()).toMatchObject({ src: 'blob:sheet-1', alt: 'Reference sheet of Travel coat' })
      expect(get('studio-preview-download').attributes()).toMatchObject({ href: 'blob:sheet-1', download: 'Mira - Travel coat - reference sheet.png' })
      await get('studio-preview-design').setValue(true)
      expect(get('studio-preview-image').attributes()).toMatchObject({ src: 'blob:sheet-2', alt: 'Design sheet of Travel coat' })
      expect(get('studio-preview-download').attributes('download')).toBe('Mira - Travel coat - design sheet.png')

      await get('studio-block-colours').setValue(false)
      expect(store.setBlocks).toHaveBeenCalledWith({ proportions: true, colours: false })
      await flushPromises()
      expect(store.compose).toHaveBeenCalledTimes(2)
      expect(revoke.mock.calls.flat()).toEqual(['blob:sheet-1', 'blob:sheet-2'])
      expect(get('studio-preview-image').attributes('src')).toBe('blob:sheet-4')
    })

    it('falls back to the reference sheet when no block says something', async () => {
      const store = await open({ state: drawn() })
      await get('studio-preview-design').setValue(true)
      store.compose.mockResolvedValueOnce({ reference: {} as HTMLCanvasElement, design: null, views: 1 })
      await get('studio-block-proportions').setValue(false)
      await flushPromises()
      expect(get('studio-preview-image').attributes('alt')).toBe('Reference sheet of Travel coat')
      expect(get('studio-preview-design').attributes('disabled')).toBeDefined()
    })

    it('puts the sheet together again when a view, the layout or the look changes, and drops an answer that came too late', async () => {
      const store = await open({ state: drawn() })
      let late!: (value: { reference: HTMLCanvasElement; design: HTMLCanvasElement | null; views: number }) => void
      store.compose.mockImplementationOnce(() => new Promise((resolve) => (late = resolve)))
      store.state.value = withPictures(store.state.value, 'outfit', { back: 'pic-back' })
      await flushPromises()
      store.editSheet('outfit', { layout: 'outfit' })
      await flushPromises()
      expect(store.compose).toHaveBeenCalledTimes(3)
      expect(get('studio-preview-image').attributes('src')).toBe('blob:sheet-3')
      late({ reference: {} as HTMLCanvasElement, design: null, views: 2 })
      await flushPromises()
      expect(get('studio-preview-image').attributes('src')).toBe('blob:sheet-3')
      expect(created).toHaveLength(4)

      store.setLook(look({ face: 'black hair' }))
      await flushPromises()
      expect(store.compose).toHaveBeenCalledTimes(4)
      store.setFix('outfit', 'front', 'typing changes no sheet')
      await flushPromises()
      expect(store.compose).toHaveBeenCalledTimes(4)
    })

    it('shows a short message when the sheet cannot be put together, and the rest of the step stays', async () => {
      const store = makeStore({ state: drawn() })
      store.compose.mockRejectedValue(new Error('This browser cannot draw the picture.'))
      wrapper = mount(StudioSheetStep, { props: { studio: store as unknown as StudioStore }, global: { stubs: { RouterLink: true } }, attachTo: document.body })
      await flushPromises()
      expect(get('studio-preview-failed').text()).toBe('The sheet could not be put together: This browser cannot draw the picture.')
      expect(find('studio-preview-image').exists()).toBe(false)
      expect(tileStates()).toHaveLength(6)
      await get('studio-tile-outfit-back-draw').trigger('click')
      expect(store.draw).toHaveBeenCalledWith('outfit', 'back')
    })
  })

  describe('a nude base', () => {
    const nude = () => {
      const state = withView({ ...blankState(look({ base: 'nude' }), 'sheet'), open: 'base' }, 'base', SOURCE, { picture: 'pic-base' })
      return withPictures(state, 'base', { front: 'pic-front' })
    }
    const blurred = (id: string) => get(id).get('img').classes().some((name) => name.startsWith('blur-'))

    it('is shown like any picture while the library blurs nothing', async () => {
      await open({ state: nude(), pictures: [picture('try-1', 'try', { sheet: 'base', scene: 'at the beach' })] })
      expect([blurred('studio-tile-base-front'), blurred('studio-tile-base-source'), blurred('studio-try-picture'), get('studio-preview-image').classes().some((name) => name.startsWith('blur-'))]).toEqual([false, false, false, false])
      expect(find('studio-preview-show').exists()).toBe(false)
    })

    it('is blurred as a mature image when the library blurs those, and shows after Show', async () => {
      useAppSettings().settings.value = { blur_mature_content: true }
      const store = await open({ state: nude(), pictures: [picture('try-1', 'try', { sheet: 'base', scene: 'at the beach' })] })
      expect([blurred('studio-tile-base-front'), blurred('studio-tile-base-source'), blurred('studio-try-picture')]).toEqual([true, true, true])
      await get('studio-preview-show').trigger('click')
      expect(get('studio-preview-image').classes().some((name) => name.startsWith('blur-'))).toBe(false)

      await get('studio-tile-base-front-open').trigger('click')
      await flushPromises()
      expect(blurred('studio-viewer')).toBe(true)
      await get('studio-viewer-show').trigger('click')
      expect(blurred('studio-viewer')).toBe(false)
      await get('studio-viewer').get('button[aria-label="Close"]').trigger('click')
      await flushPromises()

      store.openSheet('outfit')
      store.state.value = withPictures(store.state.value, 'outfit', { front: 'pic-dressed' })
      await flushPromises()
      expect(blurred('studio-tile-outfit-front')).toBe(false)
    })

    it('is blurred by the SFW switch too, and a grey base never is', async () => {
      useAppSettings().settings.value = { show_only_sfw: true }
      const store = await open({ state: nude() })
      expect(blurred('studio-tile-base-front')).toBe(true)
      store.setLook(look({ base: 'bodysuit' }))
      await flushPromises()
      expect(blurred('studio-tile-base-front')).toBe(false)
    })
  })

  describe('when the step goes', () => {
    it('gives back the pictures of the sheets and takes no answer that comes afterwards', async () => {
      const store = await open({ state: withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' }) })
      expect(created).toEqual(['blob:sheet-1', 'blob:sheet-2'])
      let late!: (value: { reference: HTMLCanvasElement; design: HTMLCanvasElement | null; views: number }) => void
      store.compose.mockImplementationOnce(() => new Promise((resolve) => (late = resolve)))
      store.editSheet('outfit', { layout: 'outfit' })
      await flushPromises()
      wrapper!.unmount()
      wrapper = null
      expect(revoke.mock.calls.flat()).toEqual(['blob:sheet-1', 'blob:sheet-2'])
      late({ reference: {} as HTMLCanvasElement, design: {} as HTMLCanvasElement, views: 1 })
      await flushPromises()
      expect(created).toHaveLength(2)
      expect(document.querySelector('[data-testid="studio-sheet-step"]')).toBeNull()
    })

    it('leaves no dialog behind and never started a polling timer', async () => {
      const timers = vi.spyOn(window, 'setInterval')
      const store = await open({ state: withPictures(blankState(look(), 'sheet'), 'outfit', { front: 'pic-front' }) })
      await menu('front', 'Recolour…')
      expect(find('studio-recolour').exists()).toBe(true)
      wrapper!.unmount()
      wrapper = null
      await flushPromises()
      expect(find('studio-recolour').exists()).toBe(false)
      expect(timers).not.toHaveBeenCalled()
      expect(store.state.value.jobs).toEqual([])
      timers.mockRestore()
    })
  })
})
