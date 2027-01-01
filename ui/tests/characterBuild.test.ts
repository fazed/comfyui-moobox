/** Proportions, colours and base of a character: the colours the tags give, the measures of the figure, the design blocks, and their parts of the editor. */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { CharacterBuild } from '@/api/characters'
import { figureAmounts, resetCharacterBuild, withFigure, withMeasure } from '@/composables/useCharacterBuild'
import { useAppSettings } from '@/composables/useAppSettings'
import { useToasts } from '@/composables/useFeedback'
import CharactersPage from '@/pages/CharactersPage.vue'
import { routes } from '@/router'
import { bodySwatches, colourOf, inkOn, outfitSwatches, shadeOf, tinted, withColour } from '@/utils/characterColours'
import { coloursBlock, proportionsBlock, stacked } from '@/utils/designBlocks'
import { type CharacterBackend, ID, installCharacters, json, OUTFIT } from './characterBackend'

const steps = (...rows: [string, number, string][]) => rows.map(([id, amount, tags]) => ({ id, label: id.toUpperCase(), amount, tags }))
const scale = { label: '', average: 'average', steps: steps(['narrow', -1, 'narrow x'], ['average', 0, ''], ['wide', 1, 'wide x']) }
const measures = (chest: CharacterBuild['figures']['female']['measures'][string]) => ({
  chest,
  waist: { ...scale, label: 'Waistline' },
  hips: { ...scale, label: 'Hips' },
  fat: { ...scale, label: 'Body fat' },
  height: { label: 'Height', average: '7.5', steps: steps(['6', 6, ''], ['7.5', 7.5, ''], ['9', 9, 'tall']) },
})
const BUILD: CharacterBuild = {
  figures: {
    female: { groups: [['chest', 'waist'], ['hips', 'height'], ['fat']], measures: measures({ label: 'Bust', average: 'c', steps: steps(['a', -0.7, 'small breasts'], ['c', 0, ''], ['e', 0.5, 'large breasts']) }) },
    male: { groups: [['chest'], ['waist', 'height'], ['fat', 'hips']], measures: measures({ label: 'Chest', average: 'average', steps: steps(['narrow', -1, 'narrow chest'], ['average', 0, ''], ['broad', 0.5, 'pectorals']) }) },
  },
  presets: [{ id: 'slim', label: 'Slim', measures: { female: { waist: 'narrow', fat: 'narrow' }, male: { waist: 'narrow' } } }],
  bases: [{ id: 'nude', label: 'Nude' }, { id: 'bodysuit', label: 'Grey bodysuit' }],
}

describe('the colours the tags give', () => {
  it('reads the colour word and the part of a tag', () => {
    const cases: Record<string, [string, string] | null> = {
      'silver hair': ['silver', 'hair'], 'Red_Scarf': ['red', 'scarf'], '(blue eyes:1.2)': ['blue', 'eyes'], 'light brown hair': ['light brown', 'hair'], 'dark blue thighhighs': ['dark blue', 'thighhighs'],
      'orange hair ornament': ['orange', 'hair ornament'], 'dark skin': ['dark', 'skin'], 'dark-skinned female': ['dark', 'skin'], 'pale skin': ['pale', 'skin'], 'blue skin': ['blue', 'skin'], tan: ['tan', 'skin'],
      'short red hair': ['red', 'hair'], 'long_dark_blue_coat': ['dark blue', 'coat'], 'thigh-high black boots': ['black', 'boots'], 'dark red': null, 'hair dyed red': null,
      'long hair': null, red: null, 'dark': null, 'freckles': null, 'light smile': null, '1girl': null, 'soft skin': null,
    }
    for (const [tag, expected] of Object.entries(cases)) expect(colourOf(tag), tag).toEqual(expected && { word: expected[0], part: expected[1] })
  })

  it('shows hair, eyes and skin always, then what the tags name, with the set colour before the shade of the word', () => {
    const swatches = bodySwatches('silver hair, (heterochromia:1.2), red eyes, blue eyes', 'tan, white tail, long legs', { eyes: '#112233', gone: '#000000', tail: 'red' })
    expect(swatches.map(({ part, word, set }) => [part, word, set])).toEqual([['hair', 'silver', false], ['eyes', 'red', true], ['skin', 'tan', false], ['tail', 'white', false]])
    expect(swatches.map((swatch) => swatch.colour)).toEqual([shadeOf('silver'), '#112233', '#c6916a', shadeOf('white')])
    expect(bodySwatches('', '', {}).map(({ part, colour }) => [part, colour])).toEqual([['hair', ''], ['eyes', ''], ['skin', '']])
  })

  it('gives an outfit one swatch per coloured part and none without a colour', () => {
    expect(outfitSwatches('red scarf, brown coat,\nblack boots, belt, red scarf', { coat: '#6e1f33' }).map(({ part, colour, set }) => [part, colour, set])).toEqual([
      ['scarf', shadeOf('red'), false], ['coat', '#6e1f33', true], ['boots', shadeOf('black'), false],
    ])
    expect(outfitSwatches('', {})).toEqual([])
  })

  it('makes a lighter and a darker shade, and sets and forgets a colour', () => {
    expect([shadeOf('teal'), shadeOf('Light  Red') === tinted(shadeOf('red'), 0.35), shadeOf('dark red') < shadeOf('red'), shadeOf('stripy'), shadeOf('light')]).toEqual(['#2a8f8c', true, true, '', ''])
    expect(withColour({ hair: '#111111' }, 'eyes', '#AABBCC')).toEqual({ hair: '#111111', eyes: '#aabbcc' })
    expect(withColour({ hair: '#111111', eyes: '#aabbcc' }, 'eyes', null)).toEqual({ hair: '#111111' })
    expect(withColour({ hair: '#111111' }, 'hair', 'silver')).toEqual({})
    expect([inkOn('#f4f4f1'), inkOn('#1f1f23')]).toEqual(['#000000', '#ffffff'])
  })
})

describe('the measures', () => {
  const proportions = { figure: 'female' as const, measures: { chest: 'e', waist: 'narrow', height: '9' } }

  it('gives the figure the amount of each step', () => {
    expect(figureAmounts(BUILD, proportions)).toEqual({ chest: 0.5, waist: -1, height: 9 })
    expect(figureAmounts(BUILD, { figure: 'female', measures: { waist: 'gone', nose: 'wide' } })).toEqual({})
    expect(figureAmounts(BUILD, { figure: '', measures: { waist: 'narrow' } })).toEqual({})
  })

  it('does not store the average step', () => {
    expect(withMeasure(BUILD, proportions, 'hips', 'wide').measures).toEqual({ ...proportions.measures, hips: 'wide' })
    expect(withMeasure(BUILD, proportions, 'chest', 'c').measures).toEqual({ waist: 'narrow', height: '9' })
    expect(withMeasure(BUILD, proportions, 'height', '7.5').measures).toEqual({ chest: 'e', waist: 'narrow' })
  })

  it('keeps for another figure the measures that figure has too', () => {
    expect(withFigure(BUILD, proportions, 'male')).toEqual({ figure: 'male', measures: { waist: 'narrow', height: '9' } })
    expect(withFigure(BUILD, proportions, 'female')).toEqual(proportions)
    expect(withFigure(BUILD, proportions, '')).toEqual({ figure: '', measures: {} })
  })
})

describe('the design blocks', () => {
  const labels = { title: 'Proportions', views: { front: 'Front', side: 'Side', back: 'Back' } }
  const texts = (block: { steps: { kind: string }[] }) => block.steps.flatMap((step) => (step.kind === 'text' ? [(step as unknown as { text: string }).text] : []))

  it('draws the three views with their head lines and lists the measures', () => {
    const block = proportionsBlock('female', { waist: -1 }, [{ label: 'Waistline', value: 'Narrow' }, { label: 'Hips', value: 'Average' }], labels)
    expect(texts(block)).toEqual(expect.arrayContaining(['Proportions', 'Front', 'Side', 'Back', 'Waistline', 'Narrow', 'Hips', 'Average', '1', '7']))
    const paths = block.steps.filter((step) => step.kind === 'path') as { x: number; y: number; scale: number }[]
    expect(new Set(paths.map((path) => path.x)).size).toBe(3)
    expect(block.steps.filter((step) => step.kind === 'line')).toHaveLength(9)
    // Everything lies inside the block.
    expect(Math.max(...paths.map((path) => path.y + 800 * path.scale))).toBeLessThan(block.height)
    expect(proportionsBlock('male', {}, [], labels).steps.filter((step) => step.kind === 'path').length).toBeGreaterThan(20)
  })

  it('draws a swatch with its part, word and value, leaves out a part without a colour, and stacks blocks', () => {
    const colours = coloursBlock([{ title: 'Body', swatches: bodySwatches('silver hair', '', { eyes: '#112233' }) }, { title: 'Coat', swatches: [] }], { title: 'Colours' })
    expect(texts(colours)).toEqual(['Colours', 'Body', shadeOf('silver'), 'hair', 'silver', '#112233', 'eyes'])
    expect(colours.steps.filter((step) => step.kind === 'rect').map((step) => (step as { fill: string }).fill)).toEqual([shadeOf('silver'), '#112233'])
    const first = proportionsBlock('female', {}, [], labels)
    const both = stacked([first, colours])
    expect([both.width, both.height, both.steps.length]).toEqual([1600, first.height + colours.height, first.steps.length + colours.steps.length])
    const moved = both.steps[first.steps.length] as { y: number }
    expect(moved.y).toBe((colours.steps[0] as { y: number }).y + first.height)
  })
})

describe('the editor', () => {
  const body = () => new DOMWrapper(document.body)
  const get = (id: string) => body().get(`[data-testid="${id}"]`)
  const find = (id: string) => body().find(`[data-testid="${id}"]`)
  let wrapper: VueWrapper | null = null
  let backend: CharacterBackend

  async function open(overrides: Parameters<typeof installCharacters>[0] = {}, refuse = false) {
    backend = installCharacters(overrides)
    backend.intercept = (call) => {
      if (call.path === 'characters/build') return json({ success: true, ...BUILD })
      if (refuse && call.body?.base === 'nude') return json({ success: false, error: 'A character whose texts name someone who is no adult (child) cannot have a nude base.', code: 'nude_base_refused' }, 400)
    }
    const router = createRouter({ history: createMemoryHistory(), routes })
    await router.push(`/characters?open=${ID}`)
    wrapper = mount(CharactersPage, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }
  const updates = () => backend.posts('update')
  async function slide(measure: string, index: number) {
    const input = get(`character-measure-${measure}`)
    ;(input.element as HTMLInputElement).value = String(index)
    await input.trigger('change')
    await flushPromises()
  }

  beforeEach(() => {
    localStorage.clear()
    resetCharacterBuild()
    useAppSettings().settings.value = {}
    useToasts().toasts.value = []
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    document.body.innerHTML = ''
  })

  it('shows no measures until a figure is chosen, and the first two groups after', async () => {
    await open()
    expect(find('character-measure').exists()).toBe(false)
    await get('character-figure-female').setValue(true)
    await flushPromises()
    expect(updates().at(-1)).toMatchObject({ proportions: { figure: 'female', measures: {} } })
    expect(body().findAll('[data-testid="character-measure"]').map((row) => row.get('label').text())).toEqual(['Bust', 'Waistline', 'Hips', 'Height'])
    expect(body().get('svg[role="img"]').attributes('aria-label')).toContain('Female')
    await get('character-build-more').trigger('click')
    expect(body().findAll('[data-testid="character-measure"]')).toHaveLength(5)
    expect(get('character-build-more').attributes('aria-expanded')).toBe('true')
  })

  it('saves a step, leaves the average one out, and names the step and its tags', async () => {
    await open({ proportions: { figure: 'female', measures: { chest: 'e' } } })
    expect([get('character-measure-chest-value').text(), (get('character-measure-chest').element as HTMLInputElement).value, get('character-measure-chest').attributes('aria-valuetext')]).toEqual(['E', '2', 'E'])
    expect(get('character-measure-chest').element.closest('[data-testid="character-measure"]')!.textContent).toContain('large breasts')
    await slide('waist', 0)
    expect(updates().at(-1)).toMatchObject({ proportions: { figure: 'female', measures: { chest: 'e', waist: 'narrow' } } })
    await slide('chest', 1)
    expect(updates().at(-1)!.proportions).toEqual({ figure: 'female', measures: { waist: 'narrow' } })
    expect(get('character-measure-chest-value').text()).toBe('C')
  })

  it('sets all measures with a preset, resets them, and keeps what another figure has too', async () => {
    await open({ proportions: { figure: 'female', measures: { chest: 'e', hips: 'wide' } } })
    expect(get('character-preset-slim').attributes('aria-pressed')).toBe('false')
    await get('character-preset-slim').trigger('click')
    await flushPromises()
    expect(updates().at(-1)!.proportions).toEqual({ figure: 'female', measures: { waist: 'narrow', fat: 'narrow' } })
    expect(get('character-preset-slim').attributes('aria-pressed')).toBe('true')
    await get('character-figure-male').setValue(true)
    await flushPromises()
    expect(updates().at(-1)!.proportions).toEqual({ figure: 'male', measures: { waist: 'narrow', fat: 'narrow' } })
    await get('character-build-reset').trigger('click')
    await flushPromises()
    expect(updates().at(-1)!.proportions).toEqual({ figure: 'male', measures: {} })
    expect((get('character-build-reset').element as HTMLButtonElement).disabled).toBe(true)
    await get('character-figure-none').setValue(true)
    await flushPromises()
    expect(updates().at(-1)!.proportions).toEqual({ figure: '', measures: {} })
    expect(find('character-build-picture').exists()).toBe(false)
  })

  it('shows the words the manager made of the measures', async () => {
    await open({ proportions: { figure: 'male', measures: { waist: 'wide' } }, words: { build_tags: 'wide waist', build_text: '', base_tags: '', base_text: '' } })
    expect(get('character-build-words').text()).toBe('Adds: wide waist')
  })

  it('sets the colour of a body part and of a part of the outfit, and forgets one', async () => {
    await open({ face: 'red hair', palette: { eyes: '#112233' }, outfits: [{ id: OUTFIT, name: 'Armor', tags: 'silver armor, red cape', description: '', palette: {} }] })
    const palettes = body().findAll('[data-testid="character-palette"]')
    expect(palettes.map((palette) => palette.findAll('[data-testid="character-swatch"]').map((swatch) => swatch.text()))).toEqual([
      ['Choose the colour of hairhairfrom "red"', 'Choose the colour of eyeseyes#112233', 'Choose the colour of skinskinnot set'], ['Choose the colour of armorarmorfrom "silver"', 'Choose the colour of capecapefrom "red"'],
    ])
    const pick = async (id: string, colour: string) => {
      const input = get(id)
      ;(input.element as HTMLInputElement).value = colour
      await input.trigger('change')
      await flushPromises()
    }
    await pick('character-swatch-skin', '#c6916a')
    expect(updates().at(-1)).toMatchObject({ palette: { eyes: '#112233', skin: '#c6916a' } })
    await pick('character-swatch-cape', '#6e1f33')
    expect((updates().at(-1)!.outfits as { palette: object }[])[0].palette).toEqual({ cape: '#6e1f33' })
    await body().get('button[aria-label="Forget the colour of eyes"]').trigger('click')
    await flushPromises()
    expect(updates().at(-1)!.palette).toEqual({ skin: '#c6916a' })
  })

  it('saves the base, and goes back to the stored one with the reason when a nude base is refused', async () => {
    await open({ face: 'child' }, true)
    await get('character-base-bodysuit').setValue(true)
    await flushPromises()
    expect(updates().at(-1)).toMatchObject({ base: 'bodysuit' })
    expect(body().get('[data-testid="character-base"] .lm-hint').text()).toContain('plain grey layer')
    await get('character-base-nude').setValue(true)
    await flushPromises()
    expect(useToasts().toasts.value.at(-1)!.message).toBe('Could not set the base: A character whose texts name someone who is no adult (child) cannot have a nude base.')
    expect([(get('character-base-nude').element as HTMLInputElement).checked, (get('character-base-bodysuit').element as HTMLInputElement).checked]).toEqual([false, true])
    expect(backend.stored.base).toBe('bodysuit')
  })

  it('shows no proportions or base while the manager gave no measures', async () => {
    backend = installCharacters()
    const router = createRouter({ history: createMemoryHistory(), routes })
    await router.push(`/characters?open=${ID}`)
    wrapper = mount(CharactersPage, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    expect([find('character-build').exists(), find('character-base').exists(), find('character-palette').exists()]).toEqual([false, false, true])
  })
})
