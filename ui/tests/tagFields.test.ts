/**
 * Tags in the fields of a character: the token rules against the fixtures they share with web/tags.js and
 * manager/core/charactertext.py, the suggestions while typing, and the tag picker.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { setFetch } from '@/api/http'
import type { TagItem, TagSuggestion } from '@/api/tags'
import CharacterCreateDialog from '@/components/CharacterCreateDialog.vue'
import CharactersPage from '@/pages/CharactersPage.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { routes } from '@/router'
import { caretPlace, placeList } from '@/utils/caret'
import { addTag, completion, currentToken, fieldTags, inGroup, removeTag, tagKey } from '@/utils/tagText'
import keyCases from '../../tests/fixtures/tag-keys.json'
import tokenCases from '../../tests/fixtures/tag-token.json'
import { type CharacterBackend, ID, installCharacters, json } from './characterBackend'

const body = () => new DOMWrapper(document.body)
const find = (id: string) => body().find(`[data-testid="${id}"]`)
const get = (id: string) => body().get(`[data-testid="${id}"]`)
let wrapper: VueWrapper | null = null

const suggestion = (name: string, overrides: Partial<TagSuggestion> = {}): TagSuggestion => ({ name, category: 'general', postCount: 1200, alias: null, ...overrides })
const item = (name: string, overrides: Partial<TagItem> = {}): TagItem => ({ name, category: 'general', postCount: 1200, slot: 'appearance:hair', slotLabel: 'Appearance · Hair', summary: `About ${name}.`, favorite: false, note: '', aliases: '', ...overrides })
const SLOTS = [
  { slot: 'appearance:hair', groupLabel: 'Appearance', label: 'Hair', count: 9, examples: ['long_hair'] },
  { slot: 'appearance:eyes', groupLabel: 'Appearance', label: 'Eyes', count: 5, examples: ['blue_eyes'] },
  { slot: 'clothing:top', groupLabel: 'Clothing', label: 'Top', count: 4, examples: ['shirt'] },
]

/** The character routes with a tag catalog. */
function install(overrides: Parameters<typeof installCharacters>[0] = {}) {
  const backend = installCharacters(overrides)
  const tags = {
    catalog: true,
    format: { spaces: true, escape: true },
    suggestions: [suggestion('long_hair'), suggestion('longcat_(meme)', { category: 'character' }), suggestion('very_long_hair', { alias: 'longer_hair' })],
    items: [item('long_hair'), item('fate_(series)', { category: 'copyright', slotLabel: null })],
    wait: null as Promise<void> | null,
  }
  backend.intercept = async ({ path }) => {
    if (path === 'tags/format') return json({ success: true, ...tags.format })
    if (!['tags/suggest', 'tags/search', 'tags/slots'].includes(path)) return
    await tags.wait
    if (!tags.catalog) return json({ success: false, error: 'No catalog', code: 'no_catalog' }, 409)
    if (path === 'tags/suggest') return json({ success: true, items: tags.suggestions })
    return json(path === 'tags/slots' ? { success: true, slots: SLOTS, total: 18, limit: null } : { success: true, items: tags.items, hasMore: true })
  }
  return { backend, tags, asked: (path: string) => queries(backend, path) }
}
const queries = (backend: CharacterBackend, path: string) => backend.calls.filter((call) => call.path === path).map((call) => Object.fromEntries(call.query))

async function show(component: object, path = '/characters', props = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  wrapper = mount(component, { props, global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
}
const openPage = () => show(CharactersPage, `/characters?open=${ID}`)
async function openPrompt() {
  await show(CharacterCreateDialog)
  await body().get('input[value="prompt"]').setValue(true)
  return field('#character-create-prompt')
}

const field = (selector: string) => body().get(selector).element as HTMLTextAreaElement

/** Types `text` in place of what the field holds, with the caret after `caret` characters, and waits for the suggestions. */
async function type(el: HTMLTextAreaElement, text: string, caret = text.length, wait = true) {
  el.focus()
  el.value = text
  el.setSelectionRange(caret, caret)
  el.dispatchEvent(new InputEvent('input', { bubbles: true }))
  if (wait) await settle()
}
async function settle() {
  await vi.advanceTimersByTimeAsync(200)
  await flushPromises()
}
async function press(el: HTMLElement, key: string, init: KeyboardEventInit = {}) {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
  el.dispatchEvent(event)
  await flushPromises()
  return event
}
const rows = () => body().findAll('[data-testid="tag-suggestions"] [role="option"]')

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  localStorage.clear()
  useAppSettings().settings.value = {}
})
afterEach(async () => {
  wrapper?.unmount()
  wrapper = null
  await flushPromises()
  vi.useRealTimers()
  setFetch(null)
  document.body.innerHTML = ''
})

describe('tag text', () => {
  it('finds the token at the caret and writes the chosen tag as web/tags.js does', () => {
    for (const { before, token, start, group } of tokenCases.tokens) {
      expect(currentToken(before), before).toEqual(token === null ? null : { token, start })
      expect(inGroup(before), before).toBe(group)
    }
    for (const { after, tag, comma, expected } of tokenCases.completions) expect(completion(after, tag, { spaces: true, escape: true, comma }), `${tag} before "${after}"`).toBe(expected)
  })

  it('takes every spelling of a tag for the same one, as the manager does', () => {
    for (const { text, key } of keyCases) expect(tagKey(text), text).toBe(key)
  })

  it('lists the tags of a field once, also those inside a weight group', () => {
    expect(fieldTags('1girl, (long hair, blue eyes:1.2),\nLong_Hair, (solo:1.1), :(').map((tag) => tag.text)).toEqual(['1girl', 'long hair', 'blue eyes', '(solo:1.1)', ':('])
    expect(fieldTags(' , ')).toEqual([])
  })

  it('adds a tag at the end and removes every spelling of it, and leaves the rest as written', () => {
    expect(addTag('', 'solo')).toBe('solo')
    expect(addTag('1girl,  ', 'solo')).toBe('1girl, solo')
    const cases = [
      ['solo', 'solo', ''],
      ['1girl, Solo', 'solo', '1girl'],
      ['solo, 1girl', 'solo', '1girl'],
      ['a, (long hair:1.2), b, long_hair', 'long_hair', 'a, b'],
      ['(a, b:1.2), c', 'b', '(a:1.2), c'],
      ['(a, b:1.2), c', 'a', '(b:1.2), c'],
      ['(a, a:1.2), c', 'a', 'c'],
      ['a,\nb,\nc', 'b', 'a,\nc'],
      ['fate \\(series\\),  x', 'fate_(series)', 'x'],
      ['long hair ornament', 'long_hair', 'long hair ornament'],
    ]
    for (const [text, key, expected] of cases) expect(removeTag(text, key), text).toBe(expected)
  })

  it('places the list under the caret, above it without room, and inside the view', () => {
    const view = { left: 0, top: 0, width: 360, height: 600 }
    expect(placeList({ x: 20, top: 80, bottom: 100 }, { width: 200, height: 300 }, view)).toEqual({ left: 20, top: 104, height: 300 })
    expect(placeList({ x: 300, top: 480, bottom: 500 }, { width: 200, height: 300 }, view)).toEqual({ left: 152, top: 176, height: 300 })
    expect(placeList({ x: 0, top: 280, bottom: 300 }, { width: 200, height: 900 }, view)).toEqual({ left: 8, top: 304, height: 288 })
  })
})

describe('the place of the caret', () => {
  it('is its line in a textarea, and the whole height of an input', () => {
    const box = { left: 10, top: 20, bottom: 52, width: 100, height: 32 } as DOMRect
    const at = (tag: 'input' | 'textarea') => {
      const el = document.createElement(tag)
      document.body.append(el)
      el.value = 'solo'
      el.getBoundingClientRect = () => box
      return caretPlace(el)
    }
    // jsdom has no layout: a line has no height there.
    expect(at('textarea')).toEqual({ x: 10, top: 20, bottom: 20 })
    expect(at('input')).toEqual({ x: 10, top: 20, bottom: 52 })
    expect(document.body.children).toHaveLength(2)
  })
})

describe('tag suggestions', () => {
  it('completes the tag at the caret, and the character saves it', async () => {
    const { backend, asked } = install({ face: '' })
    await openPage()
    const el = field('#character-face')
    await type(el, 'red hair, lon')
    expect(asked('tags/suggest')).toEqual([{ q: 'lon', category: 'all' }])
    expect(rows().map((row) => row.text())).toEqual(['long_hair1,200', 'longcat_(meme)Character1,200', 'longer_hair → very_long_hair1,200'])
    expect(rows()[0].get('.font-bold').text()).toBe('lon')
    const list = get('tag-suggestions').element
    expect([el.getAttribute('aria-expanded'), el.getAttribute('aria-controls'), el.getAttribute('aria-activedescendant')]).toEqual(['true', list.id, rows()[0].element.id])

    await press(el, 'ArrowUp')
    expect(rows()[2].attributes('aria-selected')).toBe('true')
    await press(el, 'ArrowDown')
    await press(el, 'ArrowDown')
    expect((await press(el, 'Enter')).defaultPrevented).toBe(true)
    expect(el.value).toBe('red hair, longcat \\(meme\\), ')
    expect(el.selectionStart).toBe(el.value.length)
    expect(find('tag-suggestions').exists()).toBe(false)
    expect(el.getAttribute('aria-expanded')).toBe('false')
    await vi.advanceTimersByTimeAsync(1200)
    expect(backend.posts('/update').at(-1)).toMatchObject({ face: 'red hair, longcat \\(meme\\), ' })
    expect(find('tag-suggestions').exists()).toBe(false)
  })

  it('replaces only up to the caret, keeps @ for artists and adds no second comma', async () => {
    const { tags, asked } = install()
    await openPage()
    const el = field('#character-body')
    await type(el, 'lon, solo', 3)
    await press(el, 'Tab')
    expect([el.value, el.selectionStart]).toEqual(['long hair, solo', 9])
    await settle()
    expect(find('tag-suggestions').exists()).toBe(false)

    tags.suggestions = [suggestion('wlop', { category: 'artist' })]
    await type(el, '(@wl')
    expect(asked('tags/suggest').at(-1)).toEqual({ q: 'wl', category: 'artist' })
    await rows()[0].trigger('mousedown')
    expect(el.value).toBe('(@wlop')

    const before = asked('tags/suggest').length
    for (const text of ['<lora:abc', 'a', '(solo:1.25']) await type(el, text)
    expect(asked('tags/suggest')).toHaveLength(before)
  })

  it('leaves Tab, Enter, Shift+Tab and Ctrl+Enter alone when they are not meant for the list', async () => {
    install()
    await openPage()
    const el = field('#character-face')
    await type(el, '')
    for (const key of ['Tab', 'Enter', 'ArrowDown']) expect((await press(el, key)).defaultPrevented).toBe(false)
    await type(el, 'lon')
    expect((await press(el, 'Tab', { shiftKey: true })).defaultPrevented).toBe(false)
    expect((await press(el, 'Enter', { ctrlKey: true })).defaultPrevented).toBe(false)
    expect((await press(el, 'Enter', { isComposing: true })).defaultPrevented).toBe(false)
    expect(el.value).toBe('lon')
    expect(rows()).toHaveLength(3)
    await press(el, 'ArrowLeft')
    expect(rows()).toHaveLength(0)
  })

  it('closes only the list with Escape inside the dialog', async () => {
    install()
    const el = await openPrompt()
    await type(el, '1girl, lon')
    expect(rows()).toHaveLength(3)
    expect(get('tag-suggestions').element.closest('[role="dialog"]')).not.toBeNull()
    await press(el, 'Escape')
    expect(rows()).toHaveLength(0)
    expect(wrapper!.emitted('close')).toBeUndefined()
    await press(el, 'Escape')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('ignores an answer that comes after the field lost the focus or the text changed', async () => {
    const { tags } = install()
    await openPage()
    const el = field('#character-face')
    let answer = () => {}
    tags.wait = new Promise((resolve) => (answer = resolve))
    await type(el, 'lon')
    el.blur()
    answer()
    await settle()
    expect(rows()).toHaveLength(0)

    tags.wait = new Promise((resolve) => (answer = resolve))
    await type(el, 'lon')
    await type(el, 'lon, ')
    answer()
    await settle()
    expect(rows()).toHaveLength(0)
  })

  it('keeps only what still matches while the next answer is on its way, and closes on a click and a scroll', async () => {
    install()
    await openPage()
    const el = field('#character-face')
    await type(el, 'lon')
    await type(el, 'longc', 5, false)
    await flushPromises()
    expect(rows().map((row) => row.text())).toEqual(['longcat_(meme)Character1,200'])
    await press(el, 'Enter')
    expect(el.value).toBe('longcat \\(meme\\), ')
    await type(el, 'lon')
    el.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(rows()).toHaveLength(0)
    await type(el, 'lon')
    document.dispatchEvent(new Event('scroll'))
    await flushPromises()
    expect(rows()).toHaveLength(0)
  })

  it('never writes past the limit of the field', async () => {
    install()
    await openPage()
    const el = field('#character-face')
    el.maxLength = 9
    await type(el, 'lon')
    await press(el, 'Enter')
    expect(el.value).toBe('long hair')
    el.maxLength = 8
    await type(el, 'lon')
    await press(el, 'Enter')
    expect(el.value).toBe('lon')
  })

  it('says once that there is no catalog, asks no more, and finds one that was built since', async () => {
    const { tags, asked } = install()
    tags.catalog = false
    await openPage()
    const el = field('#character-face')
    for (const text of ['lo', 'lon', 'long']) await type(el, text)
    expect(asked('tags/suggest')).toHaveLength(1)
    expect(get('tag-suggestions-missing').get('a').attributes('href')).toBe('/tags')
    const other = field('#character-body')
    await type(other, 'lon')
    expect(body().findAll('[data-testid="tag-suggestions-missing"]')).toHaveLength(1)
    tags.catalog = true
    await type(el, 'lon')
    expect(rows()).toHaveLength(3)
    expect(find('tag-suggestions-missing').exists()).toBe(false)
  })

  it('shows nothing when the request fails otherwise', async () => {
    const { backend } = install()
    backend.intercept = ({ path }) => (path === 'tags/suggest' ? json({ success: false, error: 'boom' }, 500) : undefined)
    await openPage()
    await type(field('#character-face'), 'lon')
    expect(rows()).toHaveLength(0)
    expect(find('tag-suggestions-missing').exists()).toBe(false)
  })

  it('is in the fields of tags and not in those of sentences', async () => {
    install()
    await openPage()
    const combobox = (selector: string) => field(selector).getAttribute('role') === 'combobox'
    for (const id of ['face', 'body', 'negative', 'outfit-tags']) expect(combobox(`#character-${id}`), id).toBe(true)
    for (const id of ['description', 'notes', 'outfit-description']) expect(combobox(`#character-${id}`), id).toBe(false)
    expect(body().findAll('[data-testid="tag-picker-open"]').map((button) => button.attributes('aria-label'))).toEqual(['Face and hair', 'Body', 'Clothing tags', 'Negative'].map((name) => `Browse tags for ${name}`))
    wrapper!.unmount()
    await show(CharacterCreateDialog, '/recipes', { recipe: { id: 'r1', title: 'Sunset' } })
    expect([combobox('#character-create-negative'), combobox('#character-create-description')]).toEqual([true, false])
  })
})

describe('tag picker', () => {
  const pickerRow = (name: string) => body().findAll('[data-testid="tag-picker-row"]').find((row) => row.text().startsWith(name))!
  const chosen = () => body().findAll('[data-testid="tag-picker-chosen"] li').map((tag) => tag.text())
  async function open(name: string) {
    const button = body().get(`[aria-label="Browse tags for ${name}"]`)
    ;(button.element as HTMLElement).focus()
    await button.trigger('click')
    await settle()
    return button.element
  }

  it('starts at the group that belongs to the field', async () => {
    const { asked } = install()
    await openPage()
    for (const [name, slot] of [['Face and hair', 'appearance:hair'], ['Body', 'appearance'], ['Clothing tags', 'clothing'], ['Negative', undefined]] as const) {
      await open(name)
      expect(asked('tags/search').at(-1)!.slot, name).toBe(slot)
      await press(document.activeElement as HTMLElement, 'Escape')
    }
    await open('Face and hair')
    await get('tag-picker-slot-appearance:eyes').trigger('click')
    await settle()
    expect(asked('tags/search').at(-1)!.slot).toBe('appearance:eyes')
  })

  it('adds and removes tags at once in the format of the user, and typing afterwards keeps them', async () => {
    const { backend } = install({ face: '(Long Hair:1.2), red eyes' })
    await openPage()
    const button = await open('Face and hair')
    expect(document.activeElement).toBe(get('tag-picker-search').element)
    expect(pickerRow('long_hair').attributes('aria-pressed')).toBe('true')
    await pickerRow('fate_(series)').trigger('click')
    expect(get('tag-picker-message').text()).toBe('fate_(series) added to Face and hair.')
    expect(chosen()).toEqual(['(Long Hair:1.2)', 'red eyes', 'fate \\(series\\)'])
    await pickerRow('long_hair').trigger('click')
    expect(field('#character-face').value).toBe('red eyes, fate \\(series\\)')
    expect(pickerRow('long_hair').attributes('aria-pressed')).toBe('false')

    await body().get('[aria-label="Remove red eyes"]').trigger('click')
    await flushPromises()
    expect(chosen()).toEqual(['fate \\(series\\)'])
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Remove fate \\(series\\)')
    await press(document.activeElement as HTMLElement, 'Escape')
    await settle()
    expect(find('tag-picker').exists()).toBe(false)
    expect(document.activeElement).toBe(button)
    expect(backend.posts('/update').at(-1)).toMatchObject({ face: 'fate \\(series\\)' })

    const el = field('#character-face')
    expect(el.value).toBe('fate \\(series\\)')
    await type(el, `${el.value}, solo`)
    await vi.advanceTimersByTimeAsync(1200)
    expect(backend.posts('/update').at(-1)).toMatchObject({ face: 'fate \\(series\\), solo' })
  })

  it('walks the rows with the arrows, loads more, and says when a tag does not fit', async () => {
    const { asked } = install({ body: 'x'.repeat(7995) })
    await openPage()
    await open('Body')
    const search = get('tag-picker-search').element as HTMLElement
    await press(search, 'ArrowDown')
    expect(document.activeElement).toBe(pickerRow('long_hair').element)
    await press(pickerRow('long_hair').element as HTMLElement, 'ArrowDown')
    expect(document.activeElement).toBe(pickerRow('fate').element)
    await press(pickerRow('fate').element as HTMLElement, 'ArrowUp')
    await press(pickerRow('long_hair').element as HTMLElement, 'ArrowUp')
    expect(document.activeElement).toBe(search)
    await pickerRow('long_hair').trigger('click')
    expect(get('tag-picker-message').text()).toBe('Body is full: long_hair does not fit.')
    expect(field('#character-body').value).toHaveLength(7995)
    await get('tag-picker-more').trigger('click')
    await settle()
    expect(asked('tags/search').at(-1)!.offset).toBe('2')
  })

  it('closes alone over the New character dialog', async () => {
    install()
    await show(CharacterCreateDialog, '/recipes', { recipe: { id: 'r1', title: 'Sunset' } })
    const button = await open('Negative')
    await pickerRow('long_hair').trigger('click')
    await press(document.activeElement as HTMLElement, 'Escape')
    await settle()
    expect(find('tag-picker').exists()).toBe(false)
    expect(find('character-create').exists()).toBe(true)
    expect(wrapper!.emitted('close')).toBeUndefined()
    expect(document.activeElement).toBe(button)
    expect(field('#character-create-negative').value).toBe('long hair')

    await open('Negative')
    document.querySelectorAll('[data-slot="dialog-overlay"]')[1].dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
    await settle()
    expect(find('tag-picker').exists()).toBe(false)
    expect(find('character-create').exists()).toBe(true)
    expect(wrapper!.emitted('close')).toBeUndefined()
  })

  it('adds, moves and removes the tags of a draft, and Create sends the result', async () => {
    const { backend, asked, tags } = install()
    backend.draft.draft = { ...backend.draft.draft, face: 'blue eyes, (a, b:1.2)', body: 'petite', outfit: '(long hair:1.1), red dress' }
    tags.items = [item('long_hair'), item('forest'), item('solo')]
    await show(CharacterCreateDialog, '/recipes', { recipe: { id: 'r1', title: 'Sunset' } })
    expect(body().findAll('[data-testid="tag-picker-open"]').map((button) => button.attributes('aria-label'))).toEqual(['Face and hair', 'Body', 'Outfit', 'Negative'].map((name) => `Browse tags for ${name}`))
    for (const [name, slot] of [['Body', 'appearance'], ['Outfit', 'clothing'], ['Face and hair', 'appearance:hair']] as const) {
      await open(name)
      expect(asked('tags/search').at(-1)!.slot, name).toBe(slot)
      if (name !== 'Face and hair') await press(document.activeElement as HTMLElement, 'Escape')
    }
    const chips = (section: string) => body().findAll(`[data-testid="character-draft-${section}"] li button`)
    const ids = chips('face').map((chip) => chip.element.id)
    for (const name of ['long_hair', 'forest', 'solo']) await pickerRow(name).trigger('click')
    expect(chips('face').map((chip) => chip.text())).toEqual(['blue eyes', '(a, b:1.2)', '(long hair:1.1)', 'forest', 'solo'])
    expect(chips('face').slice(0, 2).map((chip) => chip.element.id)).toEqual(ids)
    expect(chips('outfit').map((chip) => chip.text())).toEqual(['red dress'])
    expect(find('character-draft-left').exists()).toBe(false)
    await pickerRow('solo').trigger('click')
    await body().get('[aria-label="Remove blue eyes"]').trigger('click')
    await press(document.activeElement as HTMLElement, 'Escape')
    await settle()
    expect(find('character-draft-left').exists()).toBe(false)

    await body().get('#character-create-name').setValue('Anna')
    await body().get('form').trigger('submit')
    await flushPromises()
    expect(backend.posts('characters').at(-1)).toMatchObject({ face: '(a, b:1.2), (long hair:1.1), forest', body: 'petite', outfits: [{ tags: 'red dress' }] })
  })

  it('offers the sections of a draft without tags, and closes the dialog with the link to the Tags page', async () => {
    const { backend, tags } = install()
    backend.draft.draft = { ...backend.draft.draft, face: '', body: '', outfit: '', left_out: [] }
    await show(CharacterCreateDialog, '/recipes', { recipe: { id: 'r1', title: 'Sunset' } })
    expect(get('character-create').text()).not.toContain('Check the tags')
    await open('Outfit')
    await pickerRow('long_hair').trigger('click')
    expect(get('character-draft-outfit').get('li').text()).toBe('long hair')
    await press(document.activeElement as HTMLElement, 'Escape')
    await settle()
    tags.catalog = false
    await open('Body')
    await get('tag-picker').get('a').trigger('click')
    expect(wrapper!.emitted('close')).toHaveLength(1)
  })

  it('explains a missing catalog with the way to the Tags page', async () => {
    const { tags } = install()
    tags.catalog = false
    await openPage()
    await open('Body')
    expect(get('tag-picker').text()).toContain('Browsing tags needs the tag catalog')
    expect(get('tag-picker').get('a').attributes('href')).toBe('/tags')
  })
})
