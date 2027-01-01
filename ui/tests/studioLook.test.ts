/** The Studio: the steps Look and Drafts and the style dialog, each with a hand-made store in place of the real one. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref, shallowRef } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { CharacterBuild } from '@/api/characters'
import { setFetch } from '@/api/http'
import type { StudioDesign, StudioEngines, StudioPicture, StudioStyle, StyleFields } from '@/api/studio'
import type { RecipeItem } from '@/api/types'
import StudioDraftsStep from '@/components/studio/StudioDraftsStep.vue'
import StudioLookStep from '@/components/studio/StudioLookStep.vue'
import StudioStyleDialog from '@/components/studio/StudioStyleDialog.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { routes } from '@/router'
import { shadeOf } from '@/utils/characterColours'
import { blankLook, blankState, lookOfCharacter, type StudioJob, type StudioLook, type StudioState } from '@/utils/studio'
import { character, ID, json, OUTFIT } from './characterBackend'

const steps = (...rows: [string, number, string][]) => rows.map(([id, amount, tags]) => ({ id, label: id.toUpperCase(), amount, tags }))
const scale = (label: string) => ({ label, average: 'average', steps: steps(['narrow', -1, `narrow ${label}`], ['average', 0, ''], ['wide', 1, `wide ${label}`]) })
const measures = { chest: scale('Chest'), waist: scale('Waist'), hips: scale('Hips') }
const BUILD: CharacterBuild = {
  figures: { female: { groups: [['chest'], ['waist'], ['hips']], measures }, male: { groups: [['chest'], ['waist'], ['hips']], measures } },
  presets: [{ id: 'slim', label: 'Slim', measures: { female: { waist: 'narrow' }, male: { waist: 'narrow' } } }],
  bases: [{ id: 'nude', label: 'Nude' }, { id: 'tshirt_leggings', label: 'Grey t-shirt and leggings' }, { id: 'tshirt_shorts', label: 'Grey t-shirt and shorts' }, { id: 'bodysuit', label: 'Grey bodysuit' }],
}

const ENGINES: StudioEngines = {
  families: [
    { id: 'tags', label: 'Tag models', task: 'draft', models: { model: 'checkpoints' }, settings: { steps: 26, cfg: 5, sampler: 'euler_ancestral', scheduler: 'normal', width: 832, height: 1216 }, positive: 'masterpiece', negative: 'lowres' },
    {
      id: 'prose', label: 'Prose models', task: 'draft', models: { model: 'diffusion_models', text_encoder: 'text_encoders', vae: 'vae' },
      settings: { steps: 30, cfg: 4, sampler: 'euler', scheduler: 'simple', width: 1024, height: 1024 }, positive: 'a clean drawing', negative: '', note: 'These numbers fit the fast kind.',
      downloads: { vae: { file: 'tested-vae.safetensors', url: 'https://example.com/models/tested-vae' } },
    },
    { id: 'edit', label: 'Edit models', task: 'edit', models: { model: 'diffusion_models' }, settings: { steps: 10, cfg: 3, shift: 3.1, sampler: 'euler', scheduler: 'simple', width: 832, height: 1216 }, positive: '', negative: 'blurry' },
  ],
  views: [],
  sizes: {},
  limits: { loras: 2, references: 3 },
  samplers: ['euler', 'euler_ancestral', 'dpmpp_2m'],
  schedulers: ['normal', 'simple', 'karras', 'bong_tangent'],
}
const MODELS: Record<string, string[]> = { checkpoints: ['anime/model-a.safetensors', 'model-b.safetensors'], diffusion_models: ['edit-a.safetensors'], text_encoders: ['encoder-a.safetensors'], vae: [], loras: ['style/ink.safetensors', 'soft.safetensors'] }

const style = (id: string, overrides: Partial<StudioStyle> = {}): StudioStyle => ({
  id, created: 1, modified: 1, name: `Style ${id}`, family: 'tags', models: { model: 'model-b.safetensors' }, loras: [], positive: 'masterpiece', negative: 'lowres',
  steps: 26, cfg: 5, sampler: 'euler_ancestral', scheduler: 'normal', width: 832, height: 1216, ...overrides,
})

const LOOK: StudioLook = { ...blankLook(), face: 'red hair, freckles', body: 'tall', base: 'bodysuit', outfit: { name: 'Travel', tags: 'brown coat, boots', description: '', palette: {} } }
const picture = (id: string, note: Record<string, unknown> = {}, overrides: Partial<StudioPicture> = {}): StudioPicture => ({ id, kind: 'draft', width: 832, height: 1216, size: 1024 * 1024, created: 1, note, ...overrides })
const job = (id: string, overrides: Partial<StudioJob> = {}): StudioJob => ({ id, kind: 'draft', sheet: '', slot: `draft:${id}`, seed: 1, text: '', created: 1, failed: '', extra: {}, ...overrides })

/** A store of the shape the steps take, with the look kept as the real one keeps it. */
function fakeStore(look: StudioLook = LOOK, first: Partial<StudioState> = {}) {
  const state = shallowRef<StudioState>({ ...blankState(look), ...first })
  const styles = ref<StudioStyle[]>([style('one'), style('two', { name: 'Ink' }), style('edit', { family: 'edit', models: { model: 'edit-a.safetensors' }, shift: 3.1 })])
  const engines = shallowRef<StudioEngines | null>(ENGINES)
  const taskOf = (family: string) => engines.value?.families.find((entry) => entry.id === family)?.task
  const studio = {
    design: shallowRef<StudioDesign<unknown> | null>({ id: 'design', name: 'Mira', revision: 1, created: 1, modified: 1, character: '', picked: '', state: {}, pictures: [], size: 0 }),
    state,
    picked: ref(''),
    pictures: ref<StudioPicture[]>([]),
    style: ref<StudioStyle | null>(styles.value[0]),
    engine: ref<StudioStyle | null>(null),
    comfy: ref<boolean | null>(true),
    models: ref<Record<string, string[]>>({}),
    wanted: ref<'draft' | 'edit' | null>(null),
    progress: ref<Record<string, number>>({}),
    unused: ref<StudioPicture[]>([]),
    busy: ref<'character' | 'try' | 'clean' | null>(null),
    build: ref<CharacterBuild | null>(BUILD),
    engines,
    styles,
    setLook: vi.fn((next: StudioLook) => void (state.value = { ...state.value, look: next })),
    setStep: vi.fn(),
    drawDrafts: vi.fn(async () => true),
    alterDraft: vi.fn(async () => true),
    cancel: vi.fn(async () => undefined),
    pick: vi.fn(),
    useLook: vi.fn(),
    removePictures: vi.fn(async () => undefined),
    removeUnused: vi.fn(async () => undefined),
    addOwn: vi.fn(async (_file: Blob) => 'own'),
    stylesFor: (task: 'draft' | 'edit') => styles.value.filter((entry) => taskOf(entry.family) === task),
    choose: vi.fn(),
    saveStyle: vi.fn(async (fields: StyleFields, id?: string): Promise<StudioStyle | null> => ({ ...style(id ?? 'new'), ...fields })),
    removeStyle: vi.fn(async () => undefined),
    loadModels: vi.fn(async () => void (studio.models.value = MODELS)),
  }
  return studio
}
type FakeStore = ReturnType<typeof fakeStore>
const asStore = (studio: FakeStore) => studio as unknown as StudioStore

interface Call {
  path: string
  query: URLSearchParams
  body: Record<string, unknown> | null
  signal?: AbortSignal | null
}

const RECIPE: RecipeItem = {
  id: 'recipe-1', title: 'Ink portrait', base_model: 'Tag model',
  checkpoint: { file_name: 'model-a' },
  loras: [{ file_name: 'ink', strength: 0.8 }, { file_name: 'gone-lora', strength: 0.5 }, { file_name: 'soft', strength: 1 }, { file_name: 'left', exclude: true }],
  gen_params: { prompt: '1girl, red hair, forest', negative_prompt: 'bad hands', steps: '32', cfg_scale: '6.5', sampler: 'Euler a', scheduler: 'Karras', size: '896x1152' },
}

/** The routes of the manager the steps ask themselves: the tag catalog, the characters and the recipes. */
function backend(options: { catalog?: boolean; hold?: boolean } = {}) {
  const calls: Call[] = []
  const stored = character({ face: 'silver hair', body: 'slim', description: 'A calm traveller.', base: 'nude', proportions: { figure: 'female', measures: { waist: 'narrow' } }, palette: { eyes: '#112233' } })
  setFetch(async (input, init) => {
    const path = String(input).split('?')[0].replace(/^.*\/api\/lm\//, '')
    const call: Call = { path, query: new URL(String(input), 'http://x').searchParams, body: init?.body && typeof init.body === 'string' ? JSON.parse(init.body) : null, signal: init?.signal }
    calls.push(call)
    if (path === 'tag-catalog/status') return json({ success: true, state: options.catalog ? 'ready' : 'missing' })
    if (path === 'tags/format') return json({ success: true, spaces: true, escape: true })
    if (path === 'tags/suggest') {
      if (options.hold) return new Promise<Response>((_, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))
      if (!options.catalog) return json({ success: false, error: 'No catalog', code: 'no_catalog' }, 409)
      return json({ success: true, items: [['long_hair', null], ['longcat_(meme)', null], ['very_long_hair', 'longer_hair']].map(([name, alias]) => ({ name, category: 'general', postCount: 1200, alias })) })
    }
    if (path === 'tags/slots') return json({ success: true, slots: [], total: 0, limit: null })
    if (path === 'tags/search') {
      if (!options.catalog) return json({ success: false, error: 'No catalog', code: 'no_catalog' }, 409)
      const names = call.query.get('slot') === 'clothing' ? ['red_scarf', 'long_coat', 'boots', 'hat'] : ['freckles', 'green_eyes', 'long_hair']
      return json({ success: true, items: names.map((name) => ({ name, category: 'general', postCount: 1000, slot: null, slotLabel: null, summary: '', favorite: false, note: '', aliases: '' })), hasMore: false })
    }
    if (path === 'characters') return json({ success: true, characters: [{ id: ID, name: stored.name }], unreadable: [], folder: '' })
    if (path === `characters/${ID}`) return json({ success: true, character: stored })
    if (path === 'characters/draft') return json({ success: true, catalog: true, found: true, draft: { name: '', face: 'blue eyes', body: 'petite', outfit: 'red dress', description: 'A calm woman.', negative: 'hat', loras: [], left_out: [] } })
    if (path === 'recipes') return json({ success: true, items: [RECIPE], total: 1, page: 1, page_size: 20, total_pages: 1 })
    return json({ success: true, settings: {} })
  })
  const asked = (path: string) => calls.filter((call) => call.path === path)
  return { calls, stored, options, searches: () => asked('tags/search'), suggests: () => asked('tags/suggest') }
}

const body = () => new DOMWrapper(document.body)
const get = (id: string) => body().get(`[data-testid="${id}"]`)
const find = (id: string) => body().find(`[data-testid="${id}"]`)
const all = (id: string) => body().findAll(`[data-testid="${id}"]`)
const disabled = (id: string) => (get(id).element as HTMLButtonElement).disabled
const answer = async (yes: boolean) => {
  useConfirm().confirmState.value!.resolve(yes)
  await flushPromises()
}
/** Waits out the pause before the suggestions are asked for. */
const wait = async (ms = 250) => {
  await new Promise((resolve) => setTimeout(resolve, ms))
  await flushPromises()
}
const rows = () => body().findAll('[data-testid="tag-suggestions"] [role="option"]')
/** Opens the tag picker of a field and waits for its list. */
async function browse(field: string) {
  await body().get(`[aria-label="Browse tags for ${field}"]`).trigger('click')
  await wait(0)
}
const pickerRow = (name: string) => body().findAll('[data-testid="tag-picker-row"]').find((row) => row.text().startsWith(name))!
async function closePicker() {
  get('tag-picker-search').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
  await flushPromises()
}
const router = () => createRouter({ history: createMemoryHistory(), routes })

let wrapper: VueWrapper | null = null

beforeEach(() => {
  localStorage.clear()
  useAppSettings().settings.value = {}
  useToasts().toasts.value = []
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  useConfirm().confirmState.value?.resolve(false)
  document.body.innerHTML = ''
  vi.restoreAllMocks()
  setFetch(null)
})

describe('the Look step', () => {
  async function open(studio = fakeStore(), options: Parameters<typeof backend>[0] = {}) {
    const server = backend(options)
    wrapper = mount(StudioLookStep, { props: { studio: asStore(studio) }, global: { plugins: [router()] }, attachTo: document.body })
    await flushPromises()
    return { studio, ...server }
  }
  const last = (studio: FakeStore) => studio.setLook.mock.calls.at(-1)![0]
  const chips = (id: string) => get(id).findAll('[data-testid="studio-look-chip"]').map((chip) => chip.text())
  async function type(id: string, text: string, key = true) {
    const input = get(`${id}-input`)
    await input.setValue(text)
    if (key) await input.trigger('keydown', { key: 'Enter' })
  }

  it('sends every text field of the look to the store', async () => {
    const { studio } = await open()
    // The name is the one of the design, above the steps.
    expect(find('studio-look-name').exists()).toBe(false)
    await body().get('#studio-look-description').setValue('A calm traveller.')
    await body().get('#studio-look-negative').setValue('hat')
    expect(last(studio)).toMatchObject({ description: 'A calm traveller.', negative: 'hat' })
    await get('studio-look-outfit-name').setValue('Winter')
    await body().get('#studio-look-outfit-description').setValue('Worn on the road.')
    expect(last(studio).outfit).toEqual({ name: 'Winter', tags: 'brown coat, boots', description: 'Worn on the road.', palette: {} })
    expect(last(studio).face).toBe(LOOK.face)
  })

  it('adds and removes the tags of a field as chips', async () => {
    const { studio } = await open()
    expect([chips('studio-look-face'), chips('studio-look-body'), chips('studio-look-outfit-tags')]).toEqual([['red hair', 'freckles'], ['tall'], ['brown coat', 'boots']])
    await type('studio-look-face', 'green eyes')
    expect(last(studio).face).toBe('red hair, freckles, green eyes')
    // A comma ends a tag, a tag that is there already is not added twice, and brackets keep their comma.
    await type('studio-look-body', 'Tall, (long legs, bare:1.1),', false)
    expect(last(studio).body).toBe('tall, (long legs, bare:1.1)')
    await type('studio-look-outfit-tags', 'red scarf')
    expect(last(studio).outfit!.tags).toBe('brown coat, boots, red scarf')
    await get('studio-look-face').get('button[aria-label="Remove freckles"]').trigger('click')
    expect(last(studio).face).toBe('red hair, green eyes')
    expect(chips('studio-look-face')).toEqual(['red hair', 'green eyes'])
  })

  const chip = (id: string, index: number) => get(id).findAll<HTMLButtonElement>('[data-testid="studio-look-weight"]')[index]
  const ctrl = (id: string, index: number, key: string) => chip(id, index).trigger('keydown', { key, ctrlKey: true })

  it('sets the weight of a tag in the popover of its chip', async () => {
    const { studio } = await open()
    expect(chip('studio-look-face', 0).attributes('aria-label')).toBe('red hair, weight 1')
    await chip('studio-look-face', 0).trigger('click')
    await flushPromises()
    await get('studio-look-weight-more').trigger('click')
    expect(last(studio).face).toBe('(red hair:1.05), freckles')
    await get('studio-look-weight-number').setValue('1.25')
    await flushPromises()
    expect(last(studio).face).toBe('(red hair:1.25), freckles')
    expect(chips('studio-look-face')).toEqual(['red hair 1.25', 'freckles'])
    expect(chip('studio-look-face', 0).attributes('aria-label')).toBe('red hair, weight 1.25')
    // What is out of range ends at the limit; what is no number goes back.
    await get('studio-look-weight-number').setValue('7')
    await flushPromises()
    expect([last(studio).face, (get('studio-look-weight-number').element as HTMLInputElement).value, disabled('studio-look-weight-more')]).toEqual(['(red hair:2), freckles', '2', true])
    await get('studio-look-weight-number').setValue('')
    await flushPromises()
    expect((get('studio-look-weight-number').element as HTMLInputElement).value).toBe('2')
    await get('studio-look-weight-reset').trigger('click')
    expect(last(studio).face).toBe('red hair, freckles')
    get('studio-look-weight-number').element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(find('studio-look-weight-popover').exists()).toBe(false)
  })

  it('changes the weight with Ctrl and the arrows, and keeps the chip and its focus', async () => {
    const { studio } = await open()
    chip('studio-look-outfit-tags', 1).element.focus()
    for (const key of ['ArrowUp', 'ArrowUp', 'ArrowUp', 'ArrowDown']) await ctrl('studio-look-outfit-tags', 1, key)
    expect(last(studio).outfit!.tags).toBe('brown coat, (boots:1.1)')
    expect(document.activeElement).toBe(chip('studio-look-outfit-tags', 1).element)
    expect(find('studio-look-weight-popover').exists()).toBe(false)
    await chip('studio-look-outfit-tags', 1).trigger('keydown', { key: 'ArrowUp' })
    expect(last(studio).outfit!.tags).toBe('brown coat, (boots:1.1)')
  })

  it('takes a typed weight, and adds no tag that is there in another one', async () => {
    const { studio } = await open(fakeStore({ ...LOOK, face: '(blue eyes:1.2), ((freckles)), (hat, scarf:1.1)' }))
    expect(chips('studio-look-face')).toEqual(['blue eyes 1.2', '((freckles))', '(hat, scarf:1.1)'])
    await type('studio-look-face', 'blue eyes')
    await type('studio-look-face', 'scarf')
    expect(studio.setLook).not.toHaveBeenCalled()
    await type('studio-look-face', '(red hair:1.3)')
    expect(last(studio).face).toBe('(blue eyes:1.2), ((freckles)), (hat, scarf:1.1), (red hair:1.3)')
    await ctrl('studio-look-face', 1, 'ArrowUp')
    await ctrl('studio-look-face', 2, 'ArrowDown')
    expect(last(studio).face).toBe('(blue eyes:1.2), (freckles:1.26), (hat, scarf:1.05), (red hair:1.3)')
    // The comma of a group that is being typed does not end it.
    await type('studio-look-body', '(long legs,', false)
    expect((get('studio-look-body-input').element as HTMLInputElement).value).toBe('(long legs,')
  })

  it('keeps the other tags in a field of their own', async () => {
    const { studio } = await open(fakeStore({ ...blankLook(), extra: 'red bag' }))
    expect(chips('studio-look-extra')).toEqual(['red bag'])
    await type('studio-look-extra', 'mira_v1')
    expect(last(studio)).toMatchObject({ body: '', extra: 'red bag, mira_v1' })
    // They count as a look that is there.
    await get('studio-look-start-open').trigger('click')
    await flushPromises()
    await get('studio-look-start-pick').setValue(ID)
    await flushPromises()
    await get('studio-look-start').trigger('submit')
    await flushPromises()
    await answer(true)
    expect(last(studio).extra).toBe('')
  })

  const strength = (index: number) => get(`studio-look-lora-${index}-strength`)

  it('adds, changes and removes the LoRAs of the character up to what a picture takes', async () => {
    const { studio } = await open()
    expect(studio.loadModels).toHaveBeenCalledWith(['loras'])
    await get('studio-look-lora-add').trigger('click')
    expect(last(studio).loras).toEqual([{ name: '', strength: 1 }])
    await get('studio-look-lora-0').trigger('click')
    await body().get('[role="option"][data-value="soft.safetensors"]').trigger('click')
    await strength(0).setValue('0.65')
    expect(last(studio).loras).toEqual([{ name: 'soft.safetensors', strength: 0.65 }])
    await strength(0).setValue('')
    await strength(0).setValue('40')
    expect(last(studio).loras[0].strength).toBe(10)
    await get('studio-look-lora-add').trigger('click')
    expect(disabled('studio-look-lora-add')).toBe(true)
    expect(find('studio-look-loras-over').exists()).toBe(false)
    await get('studio-look-lora-1-remove').trigger('click')
    expect(last(studio).loras).toHaveLength(1)
    // Another style pushes the total over the limit; a LoRA both name counts once.
    studio.style.value = style('full', { loras: [{ name: 'style/ink.safetensors', strength: 1 }, { name: 'x.safetensors', strength: 1 }] })
    await flushPromises()
    expect(get('studio-look-loras-over').text()).toContain('have 3 LoRAs together, and a picture takes at most 2. Remove 1')
    studio.style.value = style('same', { loras: [{ name: 'soft.safetensors', strength: 1 }, { name: 'x.safetensors', strength: 1 }] })
    await flushPromises()
    expect([find('studio-look-loras-over').exists(), find('studio-look-lora-0-in-style').exists()]).toEqual([false, true])
  })

  it('marks a LoRA as missing only when ComfyUI listed its files', async () => {
    const studio = fakeStore({ ...LOOK, loras: [{ name: 'gone.safetensors', strength: 1 }] })
    studio.comfy.value = false
    await open(studio)
    const shown = () => (get('studio-look-lora-0').element as HTMLInputElement).value
    expect([shown(), studio.loadModels.mock.calls.length]).toEqual(['gone.safetensors', 0])
    await get('studio-look-lora-0').trigger('click')
    expect(body().text()).toContain('ComfyUI does not answer, so its files are not listed.')
    studio.comfy.value = true
    await flushPromises()
    expect(shown()).toBe('gone.safetensors (missing)')
  })

  const input = (id: string) => get(`${id}-input`).element as HTMLInputElement
  /** Types as a user does, with the caret after `caret` characters, and waits for the suggestions. */
  async function typing(id: string, text: string, caret = text.length) {
    const el = input(id)
    el.focus()
    el.value = text
    el.setSelectionRange(caret, caret)
    el.dispatchEvent(new InputEvent('input', { bubbles: true }))
    await wait()
    return el
  }
  async function press(el: HTMLElement, key: string) {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
    el.dispatchEvent(event)
    await flushPromises()
    return event
  }

  it('suggests tags while typing and makes the one chosen with Enter a chip, without the half-typed text', async () => {
    const { studio, suggests } = await open(fakeStore(), { catalog: true })
    expect(find('studio-look-no-catalog').exists()).toBe(false)
    const el = await typing('studio-look-body', 'lon')
    expect(suggests().map((call) => Object.fromEntries(call.query))).toEqual([{ q: 'lon', category: 'all' }])
    expect(rows().map((row) => row.text())).toEqual(['long_hair1,200', 'longcat_(meme)1,200', 'longer_hair → very_long_hair1,200'])
    expect([el.getAttribute('role'), el.getAttribute('aria-expanded'), el.getAttribute('aria-activedescendant')]).toEqual(['combobox', 'true', rows()[0].element.id])
    await press(el, 'ArrowDown')
    await press(el, 'Enter')
    expect(studio.setLook).toHaveBeenCalledTimes(1)
    expect(last(studio).body).toBe('tall, longcat \\(meme\\)')
    expect([el.value, document.activeElement, rows().length]).toEqual(['', el, 0])
    // Without the list Enter adds what is typed.
    await typing('studio-look-body', 'lon')
    await press(el, 'Escape')
    expect([rows().length, el.value]).toEqual([0, 'lon'])
    await press(el, 'Enter')
    expect(last(studio).body).toBe('tall, longcat \\(meme\\), lon')
  })

  it('takes a suggestion with the mouse without adding the half-typed text first', async () => {
    const { studio } = await open(fakeStore(), { catalog: true })
    const el = await typing('studio-look-face', 'lon')
    const press = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
    rows()[0].element.dispatchEvent(press)
    await flushPromises()
    // The focus stays in the field, so nothing is added by losing it.
    expect([press.defaultPrevented, document.activeElement]).toEqual([true, el])
    expect(studio.setLook).toHaveBeenCalledTimes(1)
    expect(last(studio).face).toBe('red hair, freckles, long hair')
    el.blur()
    expect(studio.setLook).toHaveBeenCalledTimes(1)
  })

  it('completes inside a weight group and keeps what stands behind the caret', async () => {
    const { studio } = await open(fakeStore(), { catalog: true })
    const el = await typing('studio-look-body', '(long ha')
    await press(el, 'Enter')
    expect([el.value, studio.setLook.mock.calls.length]).toEqual(['(long hair', 0])
    await typing('studio-look-body', '(long hair:1.2),')
    expect(last(studio).body).toBe('tall, (long hair:1.2)')
    await typing('studio-look-extra', 'lon bag', 3)
    await press(input('studio-look-extra'), 'Tab')
    expect([last(studio).extra, input('studio-look-extra').value]).toEqual(['long hair', 'bag'])
    input('studio-look-extra').blur()
    expect(last(studio).extra).toBe('long hair, bag')
  })

  it('adds no suggestion that is there in another weight, nor one that does not fit', async () => {
    const { studio } = await open(fakeStore({ ...LOOK, face: '(long hair:1.2)', body: 'x'.repeat(7995) }), { catalog: true })
    for (const id of ['studio-look-face', 'studio-look-body']) {
      await press(await typing(id, 'lon'), 'Enter')
      expect(input(id).value).toBe('')
    }
    expect(studio.setLook).not.toHaveBeenCalled()
  })

  it('browses the tags of each field from its own group, and keeps the other chips as they are', async () => {
    const { studio, searches } = await open(fakeStore({ ...LOOK, face: '(freckles:1.3), (green eyes, hat:1.2), ((solo))' }), { catalog: true })
    for (const [field, slot] of [['Face and hair', 'appearance:hair'], ['Body', 'appearance'], ['Other tags', null], ['Clothing tags', 'clothing'], ['Negative', null]] as const) {
      await browse(field)
      expect(searches().at(-1)!.query.get('slot'), field).toBe(slot)
      await closePicker()
    }
    await browse('Face and hair')
    await pickerRow('long_hair').trigger('click')
    expect(last(studio).face).toBe('(freckles:1.3), (green eyes, hat:1.2), ((solo)), long hair')
    await pickerRow('green_eyes').trigger('click')
    expect(last(studio).face).toBe('(freckles:1.3), (hat:1.2), ((solo)), long hair')
    await pickerRow('freckles').trigger('click')
    expect(last(studio).face).toBe('(hat:1.2), ((solo)), long hair')
    expect(chips('studio-look-face')).toEqual(['hat 1.2', '((solo))', 'long hair'])
  })

  it('leaves room for the other tags when a tag is picked', async () => {
    const { studio } = await open(fakeStore({ ...LOOK, extra: 'x'.repeat(7990) }), { catalog: true })
    await browse('Body')
    await pickerRow('long_hair').trigger('click')
    expect(get('tag-picker-message').text()).toContain('is full')
    expect(studio.setLook).not.toHaveBeenCalled()
  })

  it('says once that there is no catalog, and suggests when one was built since', async () => {
    const { options, suggests } = await open()
    for (const text of ['lo', 'lon']) await typing('studio-look-face', text)
    expect(suggests()).toHaveLength(1)
    const negative = body().get<HTMLTextAreaElement>('#studio-look-negative')
    negative.element.focus()
    await negative.setValue('lon')
    await wait()
    expect(suggests()).toHaveLength(2)
    expect([find('studio-look-no-catalog').exists(), find('tag-suggestions-missing').exists()]).toEqual([true, false])
    options.catalog = true
    await typing('studio-look-body', 'lon')
    expect(rows()).toHaveLength(3)
    expect(find('studio-look-no-catalog').exists()).toBe(false)
  })

  it('suggests tags in the negative and not in the descriptions', async () => {
    const { studio } = await open(fakeStore(), { catalog: true })
    const role = (id: string) => body().get(`#studio-look-${id}`).attributes('role')
    expect([role('negative'), role('description'), role('outfit-description')]).toEqual(['combobox', undefined, undefined])
    const negative = body().get<HTMLTextAreaElement>('#studio-look-negative')
    negative.element.focus()
    await negative.setValue('hat, lon')
    await wait()
    await press(negative.element, 'Enter')
    expect(last(studio).negative).toBe('hat, long hair, ')
  })

  it('stops asking for suggestions when the field goes away', async () => {
    const { suggests } = await open(fakeStore(), { catalog: true, hold: true })
    await typing('studio-look-face', 'fre')
    expect(suggests()).toHaveLength(1)
    expect(suggests()[0].signal!.aborted).toBe(false)
    wrapper!.unmount()
    wrapper = null
    expect(suggests()[0].signal!.aborted).toBe(true)
  })

  it('switches to no outfit and back without losing what was typed', async () => {
    const { studio } = await open()
    await get('studio-look-outfit-none').setValue(true)
    expect(last(studio).outfit).toBeNull()
    expect([find('studio-look-outfit-tags').exists(), find('studio-look-lock-outfit').exists(), get('studio-look-outfit-hint').text()]).toEqual([false, false, expect.stringContaining('drawn in its base')])
    await get('studio-look-outfit-on').setValue(true)
    expect(last(studio).outfit).toEqual(LOOK.outfit)
  })

  it('changes the proportions with the figure, a measure and a preset', async () => {
    const { studio } = await open()
    expect(find('character-measure').exists()).toBe(false)
    expect(find('character-build-picture').exists()).toBe(false)
    await get('character-figure-female').setValue(true)
    expect(last(studio).proportions).toEqual({ figure: 'female', measures: {} })
    const slider = get('character-measure-chest')
    ;(slider.element as HTMLInputElement).value = '2'
    await slider.trigger('change')
    expect(last(studio).proportions).toEqual({ figure: 'female', measures: { chest: 'wide' } })
    expect(body().get('svg[role="img"]').attributes('aria-label')).toContain('Female')
    await get('character-preset-slim').trigger('click')
    expect(last(studio).proportions).toEqual({ figure: 'female', measures: { waist: 'narrow' } })
    expect(last(studio).face).toBe(LOOK.face)
  })

  it('sets and forgets a colour of the body and of the outfit', async () => {
    const { studio } = await open()
    const pick = async (id: string, colour: string) => {
      const input = get(id)
      ;(input.element as HTMLInputElement).value = colour
      await input.trigger('change')
    }
    expect(all('character-palette').map((palette) => palette.findAll('[data-testid="character-swatch"]').length)).toEqual([3, 1])
    await pick('character-swatch-eyes', '#112233')
    expect(last(studio).palette).toEqual({ eyes: '#112233' })
    await pick('character-swatch-coat', '#6e1f33')
    expect(last(studio).outfit!.palette).toEqual({ coat: '#6e1f33' })
    await body().get('button[aria-label="Forget the colour of eyes"]').trigger('click')
    expect(last(studio).palette).toEqual({})
  })

  it('offers nude and the grey layers as base, with the hint for a nude one', async () => {
    const { studio } = await open()
    expect(get('character-base').findAll('input[type="radio"]').map((input) => input.attributes('data-testid'))).toEqual(['character-base-nude', 'character-base-tshirt_leggings', 'character-base-tshirt_shorts', 'character-base-bodysuit'])
    expect((get('character-base-bodysuit').element as HTMLInputElement).checked).toBe(true)
    await get('character-base-nude').setValue(true)
    expect(last(studio).base).toBe('nude')
    expect(get('character-base').get('.lm-hint').text()).toContain('drawn nude')
  })

  it('starts from a character in one of its outfits, after asking when the look is not empty', async () => {
    const { studio, stored } = await open()
    await get('studio-look-start-open').trigger('click')
    await flushPromises()
    expect(disabled('studio-look-start-use')).toBe(true)
    await get('studio-look-start-pick').setValue(ID)
    await flushPromises()
    expect((get('studio-look-start-outfit').element as HTMLSelectElement).value).toBe(OUTFIT)
    await get('studio-look-start').trigger('submit')
    await flushPromises()
    expect([find('studio-look-start').exists(), studio.setLook.mock.calls.length]).toEqual([false, 0])
    expect(useConfirm().confirmState.value!.title).toBe('Replace the look?')
    await answer(false)
    expect(studio.setLook).not.toHaveBeenCalled()

    await get('studio-look-start-open').trigger('click')
    await flushPromises()
    await get('studio-look-start-pick').setValue(ID)
    await flushPromises()
    await get('studio-look-start-outfit').setValue('')
    await get('studio-look-start').trigger('submit')
    await flushPromises()
    await answer(true)
    expect(last(studio)).toEqual(lookOfCharacter(stored, ''))
    expect(last(studio)).toMatchObject({ face: 'silver hair', extra: '', loras: [{ name: 'a.safetensors', strength: 1 }], base: 'nude', outfit: null, proportions: { figure: 'female', measures: { waist: 'narrow' } } })
  })

  it('starts an empty look from a prompt without asking', async () => {
    const { studio, calls } = await open(fakeStore(blankLook()))
    await get('studio-look-start-open').trigger('click')
    await flushPromises()
    await get('studio-look-start-prompt').setValue(true)
    await get('studio-look-start-text').setValue('1girl, blue eyes, petite, red dress')
    await get('studio-look-start').trigger('submit')
    await flushPromises()
    expect(calls.find((call) => call.path === 'characters/draft')!.body).toEqual({ text: '1girl, blue eyes, petite, red dress' })
    expect(useConfirm().confirmState.value).toBeNull()
    expect(last(studio)).toEqual({ ...blankLook(), face: 'blue eyes', body: 'petite', description: 'A calm woman.', negative: 'hat', outfit: { name: '', tags: 'red dress', description: '', palette: {} } })
  })

  it('suggests tags in a pasted prompt, and closes for the Tags page', async () => {
    const { options } = await open(fakeStore(blankLook()), { catalog: true })
    await get('studio-look-start-open').trigger('click')
    await flushPromises()
    await get('studio-look-start-prompt').setValue(true)
    const prompt = get('studio-look-start-text')
    ;(prompt.element as HTMLElement).focus()
    await prompt.setValue('1girl, lon')
    await wait()
    await press(prompt.element as HTMLElement, 'Enter')
    expect((prompt.element as HTMLTextAreaElement).value).toBe('1girl, long hair, ')
    options.catalog = false
    await prompt.setValue('lon')
    await wait()
    await get('tag-suggestions-missing').get('a').trigger('click')
    await flushPromises()
    expect(find('studio-look-start').exists()).toBe(false)
  })

  it('rolls the parts that are not locked and leaves the locked ones alone', async () => {
    const { studio } = await open(fakeStore(), { catalog: true })
    vi.spyOn(Math, 'random').mockReturnValue(0)
    for (const part of ['proportions', 'outfit']) await get(`studio-look-lock-${part}`).trigger('click')
    expect(['colours', 'proportions', 'base', 'outfit'].map((part) => get(`studio-look-lock-${part}`).attributes('aria-pressed'))).toEqual(['false', 'true', 'false', 'true'])
    await get('studio-look-roll').trigger('click')
    await flushPromises()
    // Locked: the proportions and the outfit, with its colour words. Rolled: the colour words, the colours and the base.
    expect(last(studio)).toEqual({ ...LOOK, face: 'black hair, freckles', palette: { eyes: shadeOf('black'), skin: '#f6e4d8' }, base: 'tshirt_leggings' })

    for (const part of ['colours', 'proportions', 'base', 'outfit']) await get(`studio-look-lock-${part}`).trigger('click')
    const before = last(studio)
    await get('studio-look-roll').trigger('click')
    await flushPromises()
    // Now the other way round: the first step of every measure of a figure, and three clothing tags of the catalog.
    expect(last(studio)).toEqual({ ...before, proportions: { figure: 'female', measures: { chest: 'narrow', waist: 'narrow', hips: 'narrow' } }, outfit: { ...LOOK.outfit!, tags: 'red scarf, long coat, boots' } })
  })

  it('rolls no clothing tags without a tag catalog', async () => {
    const { studio, searches } = await open()
    vi.spyOn(Math, 'random').mockReturnValue(0)
    await get('studio-look-roll').trigger('click')
    await flushPromises()
    expect(searches()).toHaveLength(0)
    expect(last(studio).outfit).toEqual({ ...LOOK.outfit!, tags: 'black coat, boots' })
  })

  it('shows the style of the drafts, asks for the style dialog and goes on to the drafts', async () => {
    const { studio } = await open()
    expect(get('studio-look-style').text()).toContain('Style one')
    expect(get('studio-look-style').text()).toContain('model-b.safetensors · 832 × 1216')
    await get('studio-look-style-open').trigger('click')
    expect(studio.wanted.value).toBe('draft')
    studio.style.value = null
    await flushPromises()
    expect(get('studio-look-style').text()).toContain('No style of the drafts yet')
    await get('studio-look-next').trigger('click')
    expect(studio.setStep).toHaveBeenCalledWith('drafts')
  })

  it('shows no proportions or base while the manager gave no measures', async () => {
    const studio = fakeStore()
    studio.build.value = null
    await open(studio)
    expect([find('character-build').exists(), find('character-base').exists(), find('studio-look-lock-colours').exists()]).toEqual([false, false, true])
  })
})

describe('the Drafts step', () => {
  const DRAFT_LOOK = { ...LOOK, face: 'silver hair', outfit: null }
  const PICTURES = [picture('one', { look: LOOK }), picture('two', { look: DRAFT_LOOK }), picture('sheet', {}, { kind: 'sheet' }), picture('three', { look: LOOK, own: true })]

  async function open(studio = fakeStore()) {
    backend()
    wrapper = mount(StudioDraftsStep, { props: { studio: asStore(studio) }, attachTo: document.body })
    await flushPromises()
    return studio
  }
  function withDrafts() {
    const studio = fakeStore()
    studio.pictures.value = PICTURES
    studio.picked.value = 'one'
    return studio
  }

  it('draws four drafts of the look', async () => {
    const studio = await open()
    expect(body().text()).toContain('No drafts yet')
    await get('studio-drafts-draw').trigger('click')
    expect(studio.drawDrafts).toHaveBeenCalledWith()
    await get('studio-drafts-back').trigger('click')
    expect(studio.setStep).toHaveBeenCalledWith('look')
  })

  it('says that there is no style and offers the style dialog', async () => {
    const studio = fakeStore()
    studio.style.value = null
    await open(studio)
    expect(get('studio-drafts-no-style').text()).toContain('Drafts need a style')
    await get('studio-drafts-style').trigger('click')
    expect(studio.wanted.value).toBe('draft')
  })

  it('shows the jobs of drafts with their state, and cancels or dismisses them', async () => {
    const studio = fakeStore(LOOK, { jobs: [job('waiting'), job('running'), job('failed', { failed: 'The model file is gone.' }), job('view', { kind: 'view', sheet: 'outfit', slot: 'back' })] })
    studio.progress.value = { running: 0.42 }
    await open(studio)
    expect(get('studio-drafts-jobs').findAll('li').map((item) => [item.attributes('data-state'), item.get('[role="status"]').text()])).toEqual([
      ['waiting', 'Waiting in the queue'], ['running', 'Drawing, 42%'], ['failed', 'Not drawn'],
    ])
    expect(get('studio-draft-job-running').get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
    expect(get('studio-draft-job-failed').text()).toContain('The model file is gone.')
    expect([get('studio-draft-job-waiting-cancel').text(), get('studio-draft-job-failed-cancel').text()]).toEqual(['Cancel', 'Dismiss'])
    await get('studio-draft-job-waiting-cancel').trigger('click')
    await get('studio-draft-job-failed-cancel').trigger('click')
    expect(studio.cancel.mock.calls).toEqual([['waiting'], ['failed']])
    // A board with jobs only is not called empty.
    expect(body().text()).not.toContain('No drafts yet')
  })

  it('shows the drafts newest first with the picked one marked, and opens one large', async () => {
    await open(withDrafts())
    const tiles = get('studio-drafts-board').findAll('li')
    expect(tiles.map((tile) => tile.attributes('data-testid'))).toEqual(['studio-draft-three', 'studio-draft-two', 'studio-draft-one'])
    expect(tiles.map((tile) => tile.attributes('data-picked'))).toEqual([undefined, undefined, 'true'])
    expect([get('studio-draft-one').text(), get('studio-draft-three').text()]).toEqual([expect.stringContaining('Picked'), expect.stringContaining('Own')])
    expect(get('studio-draft-two').get('img').attributes('src')).toContain('studio/designs/design/pictures/two?thumb=1')
    await get('studio-draft-two-open').trigger('click')
    await flushPromises()
    expect(get('studio-draft-viewer').text()).toContain('Draft 2 of 3')
    expect(get('studio-draft-viewer').get('img').attributes('src')).toMatch(/pictures\/two$/)
  })

  it('picks a draft, draws more like it with its own look, and takes its tags back to the look', async () => {
    const studio = await open(withDrafts())
    await get('studio-draft-two-pick').trigger('click')
    expect(studio.pick).toHaveBeenCalledWith('two')
    await get('studio-draft-two-more').trigger('click')
    expect(studio.drawDrafts).toHaveBeenCalledWith(DRAFT_LOOK)
    await get('studio-draft-two-tags').trigger('click')
    expect(studio.useLook).toHaveBeenCalledWith(PICTURES[1])
    expect(studio.setStep).toHaveBeenCalledWith('look')
  })

  it('changes a draft in one sentence', async () => {
    const studio = await open(withDrafts())
    await get('studio-draft-two-change').trigger('click')
    await flushPromises()
    const form = body().get('[role="dialog"] form')
    await form.trigger('submit')
    expect(form.get('[role="alert"]').text()).toBe('Say what to change.')
    await form.get('input').setValue(' shorter hair, no scarf ')
    await form.trigger('submit')
    await flushPromises()
    expect(studio.alterDraft).toHaveBeenCalledWith('two', 'shorter hair, no scarf')
    expect(body().find('[role="dialog"]').exists()).toBe(false)
  })

  it('removes a draft, and the unused pictures, only after a confirm', async () => {
    const studio = withDrafts()
    studio.unused.value = [PICTURES[1], PICTURES[2], PICTURES[3]]
    await open(studio)
    await get('studio-draft-two-remove').trigger('click')
    await answer(false)
    expect(studio.removePictures).not.toHaveBeenCalled()
    await get('studio-draft-two-remove').trigger('click')
    await answer(true)
    expect(studio.removePictures).toHaveBeenCalledWith(['two'])

    expect(get('studio-drafts-unused').text()).toContain('3 pictures are no longer shown anywhere (3.0 MB).')
    await get('studio-drafts-unused-remove').trigger('click')
    expect(useConfirm().confirmState.value!.message).toContain('3 pictures (3.0 MB) are removed for good')
    await answer(false)
    expect(studio.removeUnused).not.toHaveBeenCalled()
    await get('studio-drafts-unused-remove').trigger('click')
    await answer(true)
    expect(studio.removeUnused).toHaveBeenCalledTimes(1)
  })

  it('disables everything that draws while ComfyUI does not answer', async () => {
    const studio = withDrafts()
    studio.comfy.value = false
    await open(studio)
    expect(get('studio-drafts-offline').text()).toContain('ComfyUI does not answer')
    expect(['studio-drafts-draw', 'studio-draft-two-more', 'studio-draft-two-change'].map(disabled)).toEqual([true, true, true])
    expect(['studio-draft-two-pick', 'studio-draft-two-tags', 'studio-draft-two-remove', 'studio-drafts-own'].map(disabled)).toEqual([false, false, false, false])
    studio.comfy.value = null
    await flushPromises()
    expect(disabled('studio-drafts-draw')).toBe(false)
  })

  it('blurs a nude draft as the library blurs mature pictures', async () => {
    const studio = fakeStore()
    studio.pictures.value = [picture('bare', { look: { ...DRAFT_LOOK, base: 'nude' } }), picture('dressed', { look: { ...LOOK, base: 'nude' } })]
    useAppSettings().settings.value = { blur_mature_content: true }
    await open(studio)
    expect(['bare', 'dressed'].map((id) => get(`studio-draft-${id}`).get('img').classes().some((name) => name.startsWith('blur-')))).toEqual([true, false])
  })

  const png = (name: string) => new File(['x'], name, { type: 'image/png' })
  const paste = (files: File[], target: EventTarget = document.body) => {
    const event = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'clipboardData', { value: { files, types: ['Files'] } })
    target.dispatchEvent(event)
    return event
  }

  it('adds a picture of the user, chosen, dropped or pasted, and stops listening when it goes away', async () => {
    const studio = await open()
    const input = get('studio-drafts-own-input')
    Object.defineProperty(input.element, 'files', { value: [png('own.png')], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(studio.addOwn.mock.calls.map(([file]) => (file as File).name)).toEqual(['own.png'])

    await get('studio-drafts').trigger('drop', { dataTransfer: { types: ['Files'], files: [png('dropped.png'), new File(['x'], 'notes.txt', { type: 'text/plain' })] } })
    await flushPromises()
    expect(studio.addOwn.mock.calls.map(([file]) => (file as File).name)).toEqual(['own.png', 'dropped.png'])
    expect(useToasts().toasts.value.some((toast) => toast.kind === 'error')).toBe(true)

    expect(paste([png('pasted.png')]).defaultPrevented).toBe(true)
    await flushPromises()
    expect(studio.addOwn).toHaveBeenCalledTimes(3)

    wrapper!.unmount()
    wrapper = null
    expect(paste([png('late.png')]).defaultPrevented).toBe(false)
    await flushPromises()
    expect(studio.addOwn).toHaveBeenCalledTimes(3)
  })
})

describe('the style dialog', () => {
  async function open(task: 'draft' | 'edit' = 'draft', studio = fakeStore(), options: Parameters<typeof backend>[0] = {}) {
    const server = backend(options)
    wrapper = mount(StudioStyleDialog, { props: { studio: asStore(studio), task }, global: { plugins: [router()] }, attachTo: document.body })
    await flushPromises()
    return { studio, ...server }
  }
  const value = (id: string) => (get(id).element as HTMLInputElement | HTMLSelectElement).value
  /** The rows of the open list of a combobox. */
  const options = () => body().findAll<HTMLElement>('[role="option"]')
  async function pick(id: string, file: string) {
    await get(id).trigger('click')
    await options().find((option) => option.attributes('data-value') === file)!.trigger('click')
  }
  const saved = (studio: FakeStore) => studio.saveStyle.mock.calls.at(-1)!

  it('asks for the model files, lists the styles of its task and marks the chosen one', async () => {
    const { studio } = await open()
    expect(studio.loadModels).toHaveBeenCalledWith(['checkpoints', 'diffusion_models', 'text_encoders', 'vae', 'loras'])
    expect(get('studio-style-list').findAll('ul[aria-label] > li').map((item) => [item.attributes('data-testid'), item.attributes('data-chosen')])).toEqual([['studio-style-one', 'true'], ['studio-style-two', undefined]])
    expect(get('studio-style-one').text()).toContain('Tag models · model-b.safetensors · 832 × 1216')
    expect([disabled('studio-style-one-use'), disabled('studio-style-two-use')]).toEqual([true, false])
    await get('studio-style-two-use').trigger('click')
    expect(studio.choose).toHaveBeenCalledWith('draft', 'two')
  })

  it('lists the edit models for the other task, without From recipe', async () => {
    const studio = fakeStore()
    studio.engine.value = studio.styles.value[2]
    await open('edit', studio)
    expect(body().get('h2').text()).toBe('Edit model')
    expect(get('studio-style-list').findAll('ul[aria-label] > li').map((item) => item.attributes('data-testid'))).toEqual(['studio-style-edit'])
    expect(find('studio-style-from-recipe').exists()).toBe(false)
    await get('studio-style-new').trigger('click')
    expect([value('studio-style-family'), value('studio-style-shift'), value('studio-style-model-model'), value('studio-style-negative')]).toEqual(['edit', '3.1', 'edit-a.safetensors', 'blurry'])
  })

  it('offers the download dialog for a missing model of the library', async () => {
    const studio = fakeStore()
    studio.engines.value = { ...ENGINES, families: ENGINES.families.map((family) => (family.id === 'edit' ? { ...family, downloads: { model: { file: '', url: 'https://example.com/models/edit' } } } : family)) }
    studio.loadModels.mockImplementation(async () => void (studio.models.value = { ...MODELS, diffusion_models: [] }))
    await open('edit', studio)
    await get('studio-style-new').trigger('click')
    expect(get('studio-style-missing').text()).not.toContain('Tested with')
    expect([find('studio-style-download-model').exists(), find('studio-style-page-model').exists()]).toEqual([true, false])
  })

  it('removes a style only after a confirm', async () => {
    const { studio } = await open()
    await get('studio-style-two-remove').trigger('click')
    expect(useConfirm().confirmState.value!.title).toBe('Remove the style "Ink"?')
    await answer(false)
    expect(studio.removeStyle).not.toHaveBeenCalled()
    await get('studio-style-two-remove').trigger('click')
    await answer(true)
    expect(studio.removeStyle).toHaveBeenCalledWith('two')
  })

  it('starts a new style from the defaults of its family, and takes those of another family', async () => {
    const { studio } = await open()
    await get('studio-style-new').trigger('click')
    expect(['family', 'steps', 'cfg', 'sampler', 'scheduler', 'width', 'height', 'positive', 'negative'].map((field) => value(`studio-style-${field}`))).toEqual(['tags', '26', '5', 'euler_ancestral', 'normal', '832', '1216', 'masterpiece', 'lowres'])
    expect([find('studio-style-shift').exists(), find('studio-style-model-vae').exists(), find('studio-style-note').exists()]).toEqual([false, false, false])
    expect(get('studio-style-model-model').attributes('placeholder')).toBe('Choose a file')
    await body().get('label[for="studio-style-model-model"]').trigger('click')
    await get('studio-style-model-model').trigger('click')
    expect(options().map((option) => option.attributes('data-value'))).toEqual(['anime/model-a.safetensors', 'model-b.safetensors'])
    await get('studio-style-model-model').trigger('keydown', { key: 'Escape' })

    await get('studio-style-name').setValue('Soft ink')
    await get('studio-style-family').setValue('prose')
    expect(['name', 'steps', 'cfg', 'sampler', 'width', 'positive', 'negative'].map((field) => value(`studio-style-${field}`))).toEqual(['Soft ink', '30', '4', 'euler', '1024', 'a clean drawing', ''])
    // What a family says about its numbers stands under them.
    expect(get('studio-style-note').text()).toBe('These numbers fit the fast kind.')
    // The only file of a folder is taken; a folder without files is named, with the file the family was tested with.
    expect(['model', 'text_encoder', 'vae'].map((part) => value(`studio-style-model-${part}`))).toEqual(['edit-a.safetensors', 'encoder-a.safetensors', ''])
    expect(get('studio-style-missing').text()).toContain('Missing: the folder vae of ComfyUI has no files.')
    expect(get('studio-style-missing').text()).toContain('Tested with tested-vae.safetensors.')
    // A VAE is no file of the library: its page opens in a new tab, and no download dialog is offered.
    expect(find('studio-style-download-vae').exists()).toBe(false)
    expect(get('studio-style-page-vae').attributes()).toMatchObject({ target: '_blank', rel: 'noopener noreferrer' })

    await get('studio-style-form').trigger('submit')
    expect(body().get('#studio-style-error').text()).toBe('Choose a file for: VAE.')
    expect(studio.saveStyle).not.toHaveBeenCalled()
  })

  it('saves a new style with its model, LoRAs, words and numbers', async () => {
    const { studio } = await open()
    await get('studio-style-new').trigger('click')
    await get('studio-style-form').trigger('submit')
    expect(body().get('#studio-style-error').text()).not.toBe('')
    await get('studio-style-name').setValue(' Soft ink ')
    await pick('studio-style-model-model', 'anime/model-a.safetensors')
    await get('studio-style-lora-add').trigger('click')
    await get('studio-style-lora-add').trigger('click')
    expect(disabled('studio-style-lora-add')).toBe(true)
    await pick('studio-style-lora-0', 'style/ink.safetensors')
    await get('studio-style-lora-0-strength').setValue('0.7')
    await get('studio-style-steps').setValue('32')
    await get('studio-style-positive').setValue('masterpiece, ink drawing')
    expect(find('studio-style-missing').exists()).toBe(false)
    await get('studio-style-form').trigger('submit')
    await flushPromises()
    expect(saved(studio)).toEqual([
      { name: 'Soft ink', family: 'tags', models: { model: 'anime/model-a.safetensors' }, loras: [{ name: 'style/ink.safetensors', strength: 0.7 }], positive: 'masterpiece, ink drawing', negative: 'lowres', steps: 32, cfg: 5, sampler: 'euler_ancestral', scheduler: 'normal', width: 832, height: 1216 },
      undefined,
    ])
    expect([find('studio-style-form').exists(), find('studio-style-list').exists()]).toEqual([false, true])
  })

  it('keeps the form when the manager refuses the style', async () => {
    const studio = fakeStore()
    studio.saveStyle.mockResolvedValueOnce(null)
    await open('draft', studio)
    await get('studio-style-two-edit').trigger('click')
    expect([value('studio-style-name'), value('studio-style-model-model')]).toEqual(['Ink', 'model-b.safetensors'])
    await get('studio-style-name').setValue('Style one')
    await get('studio-style-form').trigger('submit')
    await flushPromises()
    expect(saved(studio)).toEqual([expect.objectContaining({ name: 'Style one' }), 'two'])
    expect(find('studio-style-form').exists()).toBe(true)
  })

  it('names the file of a stored style that ComfyUI does not list, with its folder', async () => {
    const studio = fakeStore()
    studio.styles.value = [style('one', { models: { model: 'gone.safetensors' }, loras: [{ name: 'lost-lora.safetensors', strength: 1 }] }), style('two')]
    await open('draft', studio)
    expect(get('studio-style-one-missing').findAll('li').map((item) => item.text())).toEqual([
      'Missing: gone.safetensors is not in the folder checkpoints of ComfyUI.', 'Missing: lost-lora.safetensors is not in the folder loras of ComfyUI.',
    ])
    expect(find('studio-style-two-missing').exists()).toBe(false)
    await get('studio-style-one-edit').trigger('click')
    expect(get('studio-style-missing').text()).toContain('Missing: gone.safetensors is not in the folder checkpoints of ComfyUI.')
    expect(value('studio-style-model-model')).toBe('gone.safetensors (missing)')
    // Searching for another file and leaving keeps it.
    await get('studio-style-model-model').setValue('model-b')
    await get('studio-style-model-model').trigger('blur')
    expect(value('studio-style-model-model')).toBe('gone.safetensors (missing)')
  })

  it('offers the samplers and schedulers the manager named, and keeps one that is not among them', async () => {
    const studio = fakeStore()
    studio.styles.value = [style('one', { sampler: 'old_sampler' })]
    await open('draft', studio)
    await get('studio-style-one-edit').trigger('click')
    expect(value('studio-style-sampler')).toBe('old_sampler')
    await get('studio-style-scheduler').trigger('click')
    expect(options().map((option) => option.text())).toEqual(['normal', 'simple', 'karras', 'bong_tangent'])
    await get('studio-style-scheduler').setValue('bong')
    await get('studio-style-scheduler').trigger('keydown', { key: 'Enter' })
    await get('studio-style-form').trigger('submit')
    await flushPromises()
    expect(saved(studio)[0]).toMatchObject({ sampler: 'old_sampler', scheduler: 'bong_tangent' })
  })

  it('closes an open list with Escape, and the dialog with the next one', async () => {
    await open()
    await get('studio-style-new').trigger('click')
    const field = get('studio-style-model-model')
    await field.trigger('click')
    expect(body().find('[role="listbox"]').exists()).toBe(true)
    await field.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect([body().find('[role="listbox"]').exists(), wrapper!.emitted('close')]).toEqual([false, undefined])
    await field.trigger('keydown', { key: 'Escape' })
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('calls nothing missing before ComfyUI listed its files', async () => {
    const studio = fakeStore()
    studio.loadModels.mockImplementation(() => new Promise(() => undefined))
    await open('draft', studio)
    expect(find('studio-style-one-missing').exists()).toBe(false)
  })

  it('fills a new style from a recipe: model, LoRAs and numbers, not the words of its prompt', async () => {
    const { studio, calls } = await open()
    await get('studio-style-from-recipe').trigger('click')
    await flushPromises()
    expect(calls.some((call) => call.path === 'recipes')).toBe(true)
    await get('studio-style-recipe-recipe-1').trigger('click')
    await flushPromises()
    expect(get('studio-style-filled').text()).toContain('Filled from the recipe "Ink portrait"')
    expect(['name', 'family', 'model-model', 'steps', 'cfg', 'sampler', 'scheduler', 'width', 'height', 'positive', 'negative'].map((field) => value(`studio-style-${field}`))).toEqual([
      'Ink portrait', 'tags', 'anime/model-a.safetensors', '32', '6.5', 'euler_ancestral', 'karras', '896', '1152', 'masterpiece', 'lowres',
    ])
    // At most as many LoRAs as the manager takes; one that is not in the folder is named.
    expect(all('studio-style-lora').map((_, index) => [value(`studio-style-lora-${index}`), value(`studio-style-lora-${index}-strength`)])).toEqual([['style/ink.safetensors', '0.8'], ['gone-lora (missing)', '0.5']])
    expect(get('studio-style-missing').text()).toContain('Missing: gone-lora is not in the folder loras of ComfyUI.')
    await get('studio-style-form').trigger('submit')
    await flushPromises()
    expect(saved(studio)[0]).toMatchObject({ name: 'Ink portrait', models: { model: 'anime/model-a.safetensors' }, positive: 'masterpiece', negative: 'lowres', steps: 32, cfg: 6.5, width: 896, height: 1152 })
  })

  it('suggests and browses tags for the words, and saves them', async () => {
    const { studio, searches } = await open('draft', fakeStore(), { catalog: true })
    await get('studio-style-two-edit').trigger('click')
    const positive = get('studio-style-positive')
    expect([positive.attributes('id'), positive.attributes('maxlength'), positive.attributes('aria-describedby')]).toEqual(['studio-style-positive', '4000', 'studio-style-words-hint'])
    ;(positive.element as HTMLElement).focus()
    await positive.setValue('masterpiece, lon')
    await wait()
    await rows()[0].trigger('mousedown')
    expect(value('studio-style-positive')).toBe('masterpiece, long hair, ')
    await browse(body().get('label[for="studio-style-negative"]').text())
    expect(searches().at(-1)!.query.has('slot')).toBe(false)
    await pickerRow('green_eyes').trigger('click')
    await closePicker()
    expect([value('studio-style-negative'), wrapper!.emitted('close')]).toEqual(['lowres, green eyes', undefined])
    await get('studio-style-form').trigger('submit')
    await flushPromises()
    expect(saved(studio)[0]).toMatchObject({ positive: 'masterpiece, long hair, ', negative: 'lowres, green eyes' })
  })

  it('closes when the link to the Tags page is followed', async () => {
    await open()
    await get('studio-style-two-edit').trigger('click')
    await browse(body().get('label[for="studio-style-positive"]').text())
    await get('tag-picker').get('a').trigger('click')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('closes from the list', async () => {
    await open()
    await get('studio-style-list').get('.lm-dialog-footer button').trigger('click')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })
})
