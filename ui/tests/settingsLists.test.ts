/**
 * The list editors of the Settings page: tag and base model chips with
 * suggestions from the local library routes, the folder rows and the base
 * model table. All of them write the same draft text as before. Mocked fetch only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import BaseModelMapInput from '@/components/settings/BaseModelMapInput.vue'
import ChipListInput from '@/components/settings/ChipListInput.vue'
import ListFieldEditor from '@/components/settings/ListFieldEditor.vue'
import PathListInput from '@/components/settings/PathListInput.vue'
import { ALL_FIELDS } from '@/config/settingsSchema'
import { formatPriorityTags, parsePriorityTags } from '@/utils/tags'
import { t } from '@/i18n'

const field = (key: string) => ALL_FIELDS.find((f) => f.key === key)!
const mounted: VueWrapper[] = []
const track = <T extends VueWrapper>(wrapper: T): T => {
  mounted.push(wrapper as VueWrapper)
  return wrapper
}
const urls: string[] = []

beforeEach(() => {
  urls.length = 0
  setFetch(
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      let body: unknown = { success: true }
      if (url.includes('/top-tags')) body = { tags: [{ tag: 'character', count: 3 }, { tag: 'style', count: 2 }] }
      else if (url.includes('/search-tags')) body = { tags: url.includes('q=sty') ? [{ tag: 'style', count: 2 }] : [] }
      else if (url.includes('/base-models')) body = { base_models: url.includes('/loras/') ? [{ name: 'Pony', count: 2 }, { name: 'Illustrious', count: 1 }] : [{ name: 'pony', count: 1 }] }
      else if (url.includes('validate')) body = { exists: false, error_code: 'not_found' }
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }),
  )
})
afterEach(() => {
  while (mounted.length) mounted.pop()!.unmount()
  setFetch(null)
})

describe('priority tag text', () => {
  it('parses commas and new lines with aliases and formats it back on one line', () => {
    const entries = parsePriorityTags('character(characters | person),\nstyle\n, concept')
    expect(entries).toEqual([
      { tag: 'character', aliases: ['characters', 'person'] },
      { tag: 'style', aliases: [] },
      { tag: 'concept', aliases: [] },
    ])
    expect(formatPriorityTags(entries)).toBe('character(characters|person), style, concept')
  })
})

describe('ChipListInput', () => {
  const lookup = vi.fn(async () => [{ value: 'style', detail: '2' }, { value: 'concept', detail: '1' }])
  const chips = (values: string[], extra: Record<string, unknown> = {}) =>
    track(mount(ChipListInput, { props: { values, lookup, inputId: 'x', ...extra }, attachTo: document.body }))
  const last = (wrapper: VueWrapper) => (wrapper.emitted('update:values') as string[][][]).at(-1)![0]

  it('Enter and a comma add the typed text; a value already listed is not added twice', async () => {
    const wrapper = chips(['a'])
    const input = wrapper.get('input')
    await input.setValue('b')
    await input.trigger('keydown', { key: 'Enter' })
    expect(last(wrapper)).toEqual(['a', 'b'])
    await input.setValue('A,')
    expect(wrapper.emitted('update:values')).toHaveLength(1)
    await input.setValue('c, d')
    expect(last(wrapper)).toEqual(['a', 'c'])
    expect((input.element as HTMLInputElement).value).toBe(' d')
  })

  it('Backspace in an empty box takes the last chip back into the box', async () => {
    const wrapper = chips(['a', 'b'])
    const input = wrapper.get('input')
    await input.trigger('keydown', { key: 'Backspace' })
    expect(last(wrapper)).toEqual(['a'])
    expect((input.element as HTMLInputElement).value).toBe('b')
  })

  it('Alt+arrow moves a chip and the × removes it', async () => {
    const wrapper = chips(['a', 'b', 'c'])
    await wrapper.findAll('[data-testid="chip"]')[0].trigger('keydown', { key: 'ArrowRight', altKey: true })
    expect(last(wrapper)).toEqual(['b', 'a', 'c'])
    await wrapper.get(`[aria-label="${t('chips.remove', { value: 'c' })}"]`).trigger('click')
    expect(last(wrapper)).toEqual(['a', 'b'])
  })

  it('an empty box offers suggestions on focus without the values already listed, and Enter picks the highlighted one', async () => {
    const wrapper = chips(['style'])
    const input = wrapper.get('input')
    await input.trigger('focus')
    await flushPromises()
    const options = wrapper.findAll('[data-testid="chip-option"]')
    expect(options.map((o) => o.text())).toEqual(['concept1'])
    expect(input.attributes('aria-expanded')).toBe('true')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })
    expect(last(wrapper)).toEqual(['style', 'concept'])
  })

  it('edits the aliases of a chip and marks a value the library does not know', async () => {
    const wrapper = chips(['character(person)', 'ghost'], { aliases: true, unknown: new Set(['ghost']) })
    expect(wrapper.findAll('[data-testid="chip-unknown"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-testid="chip"]')[1].text()).toContain(t('chips.noModels'))
    await wrapper.findAll('[data-testid="chip"]')[0].trigger('click')
    const aliases = wrapper.get('#x-aliases')
    expect((aliases.element as HTMLInputElement).value).toBe('person')
    await aliases.setValue('person | people')
    await aliases.trigger('keydown', { key: 'Enter' })
    expect(last(wrapper)).toEqual(['character(person|people)', 'ghost'])
  })
})

describe('ListFieldEditor', () => {
  it('priority tags: chips write the draft text, a tag no model has is marked, and Edit as text shows the raw list', async () => {
    const wrapper = track(mount(ListFieldEditor, { props: { field: field('priority_tags.lora'), text: 'character, ghost', inputId: 'p', label: 'Priority' }, attachTo: document.body }))
    await flushPromises()
    expect(urls.some((url) => url.includes('/loras/top-tags'))).toBe(true)
    expect(wrapper.findAll('[data-testid="chip-unknown"]').map((c) => c.element.closest('li')!.textContent)).toEqual([expect.stringContaining('ghost')])
    const input = wrapper.get('#p')
    await input.setValue('style')
    await input.trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update')!.at(-1)).toEqual(['character, ghost, style'])
    await wrapper.get('[data-testid="priority-as-text"]').trigger('click')
    expect((wrapper.get('textarea#p').element as HTMLTextAreaElement).value).toBe('character, ghost')
  })

  it('skipped base models: chips from the libraries, merged case-insensitively, one per line in the draft', async () => {
    const wrapper = track(mount(ListFieldEditor, { props: { field: field('download_skip_base_models'), text: 'Pony\nSD 1.5', inputId: 'b', label: 'Skip' }, attachTo: document.body }))
    await flushPromises()
    expect(wrapper.findAll('[data-testid="chip-unknown"]')).toHaveLength(1)
    await wrapper.get('#b').trigger('focus')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="chip-option"]').map((o) => o.text())).toEqual(['Illustrious1'])
    await wrapper.get('#b').trigger('keydown', { key: 'ArrowDown' })
    await wrapper.get('#b').trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update')!.at(-1)).toEqual(['Pony\nSD 1.5\nIllustrious'])
  })

  it('base model map: adds the missing library base models as rows', async () => {
    const wrapper = track(mount(ListFieldEditor, { props: { field: field('base_model_path_mappings'), text: 'Pony = pony', inputId: 'm', label: 'Map' }, attachTo: document.body }))
    await flushPromises()
    const addKnown = wrapper.get('[data-testid="basemap-add-known"]')
    expect(addKnown.text()).toBe(t('basemap.addKnown', { count: 1 }))
    await addKnown.trigger('click')
    expect(wrapper.emitted('update')!.at(-1)).toEqual(['Pony = pony\nIllustrious = Illustrious'])
  })
})

describe('PathListInput', () => {
  it('keeps a new empty row although the draft text cannot hold it, focuses it and checks a folder on blur', async () => {
    const wrapper = track(mount(PathListInput, { props: { values: [], inputId: 'f', label: 'Folders' }, attachTo: document.body }))
    await wrapper.get('[data-testid="path-add"]').trigger('click')
    await wrapper.setProps({ values: [] })
    await flushPromises()
    const input = wrapper.get('input#f')
    expect(document.activeElement).toBe(input.element)
    await input.setValue('D:/nope')
    expect((wrapper.emitted('update:values') as string[][][]).at(-1)).toEqual([['D:/nope']])
    await wrapper.setProps({ values: ['D:/nope'] })
    await input.trigger('blur')
    await flushPromises()
    expect(wrapper.find('[data-testid="path-check"]').exists()).toBe(true)
    await wrapper.get(`[aria-label="${t('paths.remove', { path: 'D:/nope' })}"]`).trigger('click')
    expect((wrapper.emitted('update:values') as string[][][]).at(-1)).toEqual([[]])
  })

  it('takes over a value set from outside, such as Reset', async () => {
    const wrapper = track(mount(PathListInput, { props: { values: ['a'], inputId: 'f', label: 'Folders' } }))
    await wrapper.setProps({ values: ['b', 'c'] })
    expect(wrapper.findAll('input').map((i) => (i.element as HTMLInputElement).value)).toEqual(['b', 'c'])
  })
})

describe('BaseModelMapInput', () => {
  it('edits a cell, removes a row and focuses a new row', async () => {
    const wrapper: VueWrapper = track(
      mount(BaseModelMapInput, {
        props: { rows: [['Pony', 'pony']], inputId: 'm', known: [], 'onUpdate:rows': (rows: [string, string][]) => void wrapper.setProps({ rows }) },
        attachTo: document.body,
      }),
    )
    const cells = wrapper.findAll('input')
    await cells[1].setValue('ponies')
    expect((wrapper.emitted('update:rows') as [string, string][][][]).at(-1)).toEqual([[['Pony', 'ponies']]])
    await wrapper.get(`[aria-label="${t('basemap.removeRow', { base: 'Pony' })}"]`).trigger('click')
    expect((wrapper.emitted('update:rows') as [string, string][][][]).at(-1)).toEqual([[]])
    await wrapper.findAll('button').find((b) => b.text().includes(t('basemap.add')))!.trigger('click')
    await wrapper.findAll('button').find((b) => b.text().includes(t('basemap.add')))!.trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('m-base-1')
  })
})
