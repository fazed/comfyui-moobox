/** The Characters page with its parts, the New character dialog, and the places that lead to characters or show them. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { type Component, defineComponent, h } from 'vue'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import { setFetch } from '@/api/http'
import type { RecipeItem } from '@/api/types'
import ActivityPanel from '@/components/ActivityPanel.vue'
import CharacterCreateDialog from '@/components/CharacterCreateDialog.vue'
import GlobalSearchDialog from '@/components/GlobalSearchDialog.vue'
import RecipeCard from '@/components/RecipeCard.vue'
import RecipeDrawer from '@/components/RecipeDrawer.vue'
import SearchCombobox from '@/components/SearchCombobox.vue'
import TrashDialog from '@/components/TrashDialog.vue'
import BackupsPanel from '@/components/settings/BackupsPanel.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useNodePicker } from '@/composables/useSendToWorkflow'
import type { RecipeActions } from '@/composables/useRecipeActions'
import { SETTINGS_TABS } from '@/config/settingsTabs'
import { ALL_FIELDS } from '@/config/settingsSchema'
import CharactersPage from '@/pages/CharactersPage.vue'
import RecipesPage from '@/pages/RecipesPage.vue'
import { routes } from '@/router'
import { CHARACTER_LAST_KEY, summaryOf } from '@/utils/characters'
import { character, type CharacterBackend, ID, image, installCharacters, json, lora, OUTFIT } from './characterBackend'

const OTHER = 'd'.repeat(32)
const body = () => new DOMWrapper(document.body)
const get = (id: string) => body().get(`[data-testid="${id}"]`)
const find = (id: string) => body().find(`[data-testid="${id}"]`)
const click = async (id: string) => {
  await get(id).trigger('click')
  await flushPromises()
}
let wrapper: VueWrapper | null = null

async function show(component: object, path = '/loras', props: Record<string, unknown> = {}, stubs: Record<string, Component> = {}): Promise<Router> {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  wrapper = mount(component, { props, global: { plugins: [router], stubs }, attachTo: document.body })
  await flushPromises()
  return router
}
const openPage = (path = `/characters?open=${ID}`) => show(CharactersPage, path)

/** Types without leaving the field. */
async function type(selector: string, text: string) {
  const field = body().get(selector)
  await field.trigger('focus')
  await field.setValue(text)
  return field
}

async function answerConfirm(yes: boolean) {
  await flushPromises()
  useConfirm().confirmState.value!.resolve(yes)
  await flushPromises()
}

beforeEach(() => {
  localStorage.clear()
  useAppSettings().settings.value = {}
  useToasts().toasts.value = []
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn(async () => undefined) } })
})

afterEach(async () => {
  wrapper?.unmount()
  wrapper = null
  await flushPromises()
  useNodePicker().pickerState.value?.resolve(null)
  useConfirm().confirmState.value?.resolve(false)
  setFetch(null)
  document.body.innerHTML = ''
})

describe('Characters page', () => {
  it('opens ?open=, starts at the default outfit and shows its text; without a character it says how to start', async () => {
    installCharacters()
    await openPage()
    expect(body().get('#character-title').text()).toBe('Mira')
    expect(get(`character-item-${ID}`).attributes('aria-current')).toBe('true')
    expect(body().get('[role="tab"][aria-selected="true"]').text()).toContain('Armor')
    expect(get('character-output-tags').text()).toBe('red hair, tall, silver armor')
    wrapper!.unmount()

    installCharacters().stored.id = ''
    await openPage('/characters')
    expect(body().text()).toContain('No characters yet')
  })

  it('opens the last character again and puts it into the URL; names files it could not read', async () => {
    const backend = installCharacters()
    backend.unreadable = ['broken.character.json']
    localStorage.setItem(CHARACTER_LAST_KEY, ID)
    const router = await openPage('/characters')
    expect(router.currentRoute.value.query.open).toBe(ID)
    expect(get('character-unreadable').text()).toContain('broken.character.json')
  })

  it('saves a text field when it loses the focus and keeps what is typed while an answer arrives', async () => {
    const backend = installCharacters()
    await openPage()
    const field = await type('#character-face', 'blue hair')
    expect(get('character-status').text()).toBe('Not saved yet')
    await field.trigger('blur')
    await flushPromises()
    expect(backend.posts('/update')).toEqual([{ revision: 3, face: 'blue hair' }])
    expect(get('character-status').text()).toBe('Saved')
    expect(get('character-output-tags').text()).toContain('blue hair')

    await type('#character-face', 'blue hair, br')
    await get('character-pin').trigger('click')
    await flushPromises()
    expect((body().get('#character-face').element as HTMLTextAreaElement).value).toBe('blue hair, br')
  })

  it('shows a conflict with the field and both choices, and a failed save with Save again', async () => {
    const backend = installCharacters()
    await openPage()
    backend.changeElsewhere({ body: 'theirs' })
    await (await type('#character-body', 'mine')).trigger('blur')
    await flushPromises()
    expect(get('character-conflict').text()).toContain('Body')
    expect((body().get('#character-body').element as HTMLTextAreaElement).value).toBe('mine')
    await click('character-conflict-stored')
    expect((body().get('#character-body').element as HTMLTextAreaElement).value).toBe('theirs')

    backend.intercept = (call) => (call.path.endsWith('/update') ? json({ success: false, error: 'disk full' }, 500) : undefined)
    await (await type('#character-body', 'later')).trigger('blur')
    await flushPromises()
    expect(get('character-save-error').text()).toContain('disk full')
    backend.intercept = null
    await click('character-save-again')
    expect(find('character-save-error').exists()).toBe(false)
    expect(backend.stored.body).toBe('later')
  })

  it('stays on the page with unsaved text unless the user gives it up, also when another character is chosen', async () => {
    const backend = installCharacters()
    backend.others = [{ ...summaryOf(character()), id: OTHER, name: 'Anna' }]
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/characters', component: CharactersPage }, { path: '/tags', component: { template: '<p>tags</p>' } }] })
    await router.push(`/characters?open=${ID}`)
    wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    backend.intercept = (call) => (call.path.endsWith('/update') ? json({ success: false, error: 'no' }, 500) : undefined)
    await type('#character-body', 'typed')
    await click(`character-item-${OTHER}`)
    await answerConfirm(false)
    expect(router.currentRoute.value.query.open).toBe(ID)
    const leaving = router.push('/tags')
    await answerConfirm(false)
    await leaving
    expect(router.currentRoute.value.path).toBe('/characters')
    expect((body().get('#character-body').element as HTMLTextAreaElement).value).toBe('typed')
    backend.intercept = null
    await router.push('/tags')
    expect(backend.stored.body).toBe('typed')
  })

  it('filters, sorts and walks the list with the keyboard; covers follow the SFW and blur settings', async () => {
    const backend = installCharacters({ images: [image('cover', { nsfw_level: 8 })], cover: 'cover' })
    backend.others = [{ ...summaryOf(character()), id: OTHER, name: 'Anna', tags: ['knight'] }]
    useAppSettings().settings.value = { blur_mature_content: true }
    await openPage()
    const row = () => get(`character-item-${ID}`)
    expect(row().get('img').attributes('src')).toContain(`/characters/${ID}/images/cover?thumb=1`)
    expect(row().get('img').classes()).toContain('blur-[6px]')
    useAppSettings().settings.value = { show_only_sfw: true }
    await flushPromises()
    expect(row().find('img').exists()).toBe(false)

    const filter = get('character-filter')
    await filter.trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(row().element)
    await row().trigger('keydown', { key: 'ArrowUp' })
    expect(document.activeElement).toBe(get(`character-item-${OTHER}`).element)
    await filter.setValue('knight')
    expect(body().findAll('[data-testid="character-item-name"]').map((name) => name.text())).toEqual(['Anna'])
    expect(get('character-count').text()).toBe('1 of 2 characters')
  })

  it('has the outfits as tabs: arrows, add, default and delete with the focus on the next tab', async () => {
    const backend = installCharacters()
    await openPage()
    const tabs = () => body().findAll('[data-testid="character-outfit-tab"]')
    const active = () => body().get('[role="tab"][aria-selected="true"]')
    expect(body().get('#character-outfit-panel').attributes('aria-labelledby')).toBe(active().attributes('id'))
    await active().trigger('keydown', { key: 'ArrowLeft' })
    expect(active().text()).toBe('No outfit')
    expect(document.activeElement).toBe(active().element)
    expect(get('character-output-tags').text()).toBe('red hair, tall')

    await click('character-outfit-add')
    await body().get('[role="dialog"] input').setValue('Casual')
    await body().get('[role="dialog"] form').trigger('submit')
    await flushPromises()
    expect(tabs().map((tab) => tab.text())).toEqual(['No outfit', 'Armor(default)', 'Casual'])
    expect(active().text()).toBe('Casual')
    await get('character-outfit-default').setValue(true)
    await flushPromises()
    expect(backend.stored.default_outfit).toBe(backend.stored.outfits[1].id)
    await (await type('#character-outfit-tags', 'jeans')).trigger('blur')
    await flushPromises()
    expect(get('character-output-tags').text()).toBe('red hair, tall, jeans')

    await get('character-outfit-delete').trigger('click')
    await answerConfirm(true)
    expect(backend.stored.outfits.map((outfit) => outfit.id)).toEqual([OUTFIT])
    expect(document.activeElement).toBe(active().element)
  })

  it('adds dropped and pasted images to the chosen outfit, but leaves a paste of text alone', async () => {
    const backend = installCharacters()
    await openPage()
    const files = [new File(['1'], 'drop.png', { type: 'image/png' })]
    await get('character-editor').trigger('drop', { dataTransfer: { types: ['Files'], files } })
    await flushPromises()
    expect(backend.stored.images.map((entry) => [entry.id, entry.outfit])).toEqual([['hash-drop.png', OUTFIT]])

    const paste = async (target: Element, types: string[]) => {
      const event = new Event('paste', { bubbles: true, cancelable: true })
      Object.assign(event, { clipboardData: { types, files: [new File(['2'], 'paste.png', { type: 'image/png' })] } })
      target.dispatchEvent(event)
      await flushPromises()
    }
    await paste(body().get('#character-face').element, ['text/plain', 'Files'])
    expect(backend.stored.images).toHaveLength(1)
    await paste(document.body, ['Files'])
    expect(backend.stored.images).toHaveLength(2)
  })

  it('sets kind, rating and cover of an image, shows it large with the arrows, and deletes after a confirm', async () => {
    const backend = installCharacters({ images: [image('one'), image('two', { nsfw_level: 8 })], cover: 'one' })
    useAppSettings().settings.value = { blur_mature_content: true }
    await openPage()
    await get('character-image-1-role').setValue('face')
    await get('character-image-0-level').setValue('2')
    await click('character-image-1-cover')
    expect(backend.stored.images.map((entry) => [entry.role, entry.nsfw_level])).toEqual([['other', 2], ['face', 8]])
    expect(backend.stored.cover).toBe('two')

    await click('character-image-0-open')
    const dialog = () => body().get('[role="dialog"]')
    expect(dialog().text()).toContain('Image 1 of 2')
    await dialog().get('header').trigger('keydown', { key: 'ArrowRight' })
    expect(dialog().text()).toContain('Image 2 of 2')
    expect(dialog().text()).toContain('Show')
    await dialog().get('button[aria-label="Close"]').trigger('click')
    await flushPromises()

    await body().get('#character-image-0-delete').trigger('click')
    await answerConfirm(true)
    expect(backend.stored.images.map((entry) => entry.id)).toEqual(['two'])
    expect(document.activeElement?.id).toBe('character-image-0-delete')
  })

  it('adds a LoRA from the search and the missing ones of a preset stack', async () => {
    const backend = installCharacters()
    const stack = 'e'.repeat(32)
    backend.intercept = (call) => {
      if (call.path === 'stacks') return json({ success: true, stacks: [{ id: stack, name: 'Portrait', count: 2, missing: 0, revision: 1, modified: 1, pinned: false, tags: [], last_used: null, previews: [] }] })
      if (call.path === `stacks/${stack}`) return json({ success: true, stack: { id: stack, name: 'Portrait', entries: [lora('a.safetensors'), lora('c.safetensors', { strength: 0.4 })] } })
    }
    await openPage()
    wrapper!.getComponent(SearchCombobox).vm.$emit('choose', { kind: 'item', item: { key: 'D:/loras/b.safetensors' } })
    await flushPromises()
    await click('character-copy-stack')
    await body().get('[data-testid="character-stack-dialog"] li button').trigger('click')
    await flushPromises()
    expect(backend.stored.loras.map((entry) => [entry.name, entry.strength])).toEqual([['a.safetensors', 1], ['b.safetensors', 1], ['c.safetensors', 0.4]])
  })

  it('copies the text with the last edit, and sends tags and LoRAs as two actions', async () => {
    const backend = installCharacters()
    backend.intercept = (call) => {
      if (call.path === 'get-registry') return json({ success: true, data: { nodes: { '7': { id: 7, title: 'Prompt', type: 'CLIPTextEncode', widget_names: ['text'], capabilities: { supports_lora: true, widget_names: ['text'] } } }, client_id: 'tab', workflow_name: 'w', tab_count: 1 } })
      if (call.path.startsWith('update-')) return json({ success: true, results: [] })
    }
    await openPage()
    await type('#character-face', 'green hair')
    await click('character-output-copy')
    expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith('green hair, tall, silver armor')
    await click('character-send-loras')
    expect(backend.calls.some((call) => call.path === `characters/${ID}/syntax`)).toBe(true)
    await click('character-send-tags')
    expect(backend.calls.filter((call) => call.path === 'get-registry')).toHaveLength(2)
  })

  it('deletes the character, closes it and moves the focus to the filter or the New button', async () => {
    installCharacters()
    const router = await openPage()
    await get('character-delete').trigger('click')
    await answerConfirm(true)
    expect(router.currentRoute.value.query.open).toBeUndefined()
    expect(body().find('#character-title').exists()).toBe(false)
    expect(document.activeElement?.id).toBe('character-new')
  })

  it('names every control of the editor', async () => {
    installCharacters({ images: [image('one')] })
    await openPage()
    for (const control of get('character-editor').findAll('button, input, select, textarea')) {
      const element = control.element as HTMLInputElement
      expect(control.attributes('aria-label')?.trim() || control.text() || element.labels?.[0]?.textContent?.trim(), control.html()).toBeTruthy()
    }
  })
})

describe('New character dialog', () => {
  const submit = async () => {
    await body().get('form').trigger('submit')
    await flushPromises()
  }

  it('makes an empty character and opens it, and shows a taken name', async () => {
    const backend = installCharacters()
    const router = await openPage('/characters')
    await click('character-new')
    await body().get('#character-create-name').setValue('Anna')
    backend.intercept = (call) => (call.path === 'characters' && call.method === 'POST' ? json({ success: false, error: 'x', code: 'name_taken' }, 409) : undefined)
    await submit()
    expect(body().get('[role="dialog"]').text()).toContain('A character with this name already exists.')
    backend.intercept = null
    await submit()
    expect(backend.calls.filter((call) => call.path === 'characters' && call.method === 'POST').at(-1)!.body).toEqual({ name: 'Anna' })
    expect(body().get('#character-title').text()).toBe('Anna')
    expect(router.currentRoute.value.query.open).toBe('b'.repeat(32))
  })

  it('divides a prompt, moves a tag to another section with the focus, and creates from the result', async () => {
    const backend = installCharacters()
    await show(CharacterCreateDialog)
    await body().get('input[value="prompt"]').setValue(true)
    await body().get('#character-create-prompt').setValue('blue eyes, petite, red dress, forest')
    await submit()
    expect(backend.posts('/draft')).toEqual([{ text: 'blue eyes, petite, red dress, forest' }])
    expect(get('character-draft-left').text()).toContain('forest')
    expect(find('character-no-catalog').exists()).toBe(false)

    await get('character-draft-left').get('li button').trigger('click')
    await flushPromises()
    const item = body().findAll('[role="menuitem"]').find((entry) => entry.text() === 'Move to Outfit')!
    await item.trigger('click')
    await flushPromises()
    await vi.waitFor(() => expect(document.activeElement?.textContent).toContain('forest'))
    expect(get('character-draft-outfit').text()).toContain('forest')
    expect(body().get('[aria-live="polite"]').text()).toBe('forest moved to Outfit.')

    await body().get('#character-create-name').setValue('Anna')
    await submit()
    expect(backend.posts('characters').at(-1)).toEqual({
      name: 'Anna', face: 'blue eyes', body: 'petite', description: 'A calm girl.', negative: '', loras: [],
      outfits: [{ name: 'Outfit 1', tags: 'red dress, forest', description: '' }],
    })
    expect(wrapper!.emitted('created')).toHaveLength(1)
  })

  it('says when there is no tag catalog and links to the Tags page', async () => {
    const backend = installCharacters()
    backend.draft.catalog = false
    await show(CharacterCreateDialog, '/recipes', { recipe: { id: 'r1', title: 'Sunset' } })
    expect(backend.posts('/draft')).toEqual([{ recipe_id: 'r1' }])
    expect(get('character-no-catalog').get('a').attributes('href')).toBe('/tags')
  })

  it('finds a recipe by title', async () => {
    const backend = installCharacters()
    backend.intercept = (call) => (call.path === 'recipes' ? json({ items: [{ id: 'r1', title: 'Sunset' }], total: 1 }) : undefined)
    await show(CharacterCreateDialog)
    await body().get('input[value="recipe"]').setValue(true)
    await flushPromises()
    await get('character-create-recipes').get('button').trigger('click')
    await flushPromises()
    expect(backend.posts('/draft')).toEqual([{ recipe_id: 'r1' }])
  })
})

describe('characters elsewhere in the app', () => {
  let backend: CharacterBackend
  beforeEach(() => (backend = installCharacters()))

  it('offers Create character in the recipe menu and the recipe drawer', async () => {
    const recipe = { id: 'r1', title: 'Sunset', file_path: 'D:/r/r1.webp', file_url: '', loras: [] } as RecipeItem
    backend.intercept = (call) => (call.path === 'recipes' ? json({ items: [recipe], total: 1, page: 1, page_size: 50, total_pages: 1 }) : call.path.startsWith('recipe') ? json({ ...recipe, tags: [], roots: [], tree: {}, base_models: [] }) : undefined)
    // jsdom has no layout: the virtual grid is a plain list here.
    const grid = defineComponent({ props: ['items'], setup: (props, { slots, expose }) => (expose({ scrollOffset: () => 0, scrollTo: () => undefined, scrollToIndex: () => undefined }), () => h('div', props.items.map((item: RecipeItem, index: number) => slots.default?.({ item, index })))) })
    const router = await show(RecipesPage, '/recipes', {}, { VirtualGrid: grid })
    const push = vi.spyOn(router, 'push')
    wrapper!.getComponent(RecipeCard).vm.$emit('menu', recipe, { x: 0, y: 0 }, null)
    await flushPromises()
    await body().findAll('[role="menuitem"]').find((entry) => entry.text() === 'Create character')!.trigger('click')
    await flushPromises()
    expect(backend.posts('/draft')).toEqual([{ recipe_id: 'r1' }])
    await body().get('#character-create-name').setValue('Anna')
    await body().get('[data-testid="character-create"]').trigger('submit')
    await flushPromises()
    expect(push).toHaveBeenCalledWith({ path: '/characters', query: { open: 'b'.repeat(32) } })
    wrapper!.unmount()

    await show(RecipeDrawer, '/recipes', { item: recipe, actions: {} as RecipeActions })
    await click('recipe-create-character')
    expect(wrapper!.emitted('character')![0][0]).toMatchObject({ id: 'r1' })
  })

  it('finds characters by name and tag in the global search', async () => {
    const router = await show(GlobalSearchDialog, '/loras', { open: true })
    const group = () => body().find('[data-group="characters"]')
    expect(group().exists()).toBe(false)
    for (const query of ['oc', 'mir']) {
      await body().get('#global-search').setValue(query)
      await flushPromises()
      expect(group().text()).toContain('Mira')
    }
    await group().get('[role="option"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe(`/characters?open=${ID}`))
  })

  it('shows a deleted character in Recently deleted without its file name and folder', async () => {
    backend.intercept = (call) =>
      call.path === 'trash'
        ? json({ success: true, retention_days: 7, total_bytes: 5, items: [{ batch_id: 'f'.repeat(32), kind: 'character', model_type: null, original_path: `D:/c/${ID}.character.json`, name: 'Mira', file_name: ID, base_model: '', folder: '', size: 5, deleted_at: 1, expires_at: 2, restorable: true }] })
        : undefined
    await show(TrashDialog)
    const row = get('trash-row').text()
    expect(row).toContain('MiraCharacter')
    expect(row).not.toContain(ID)
    expect(row).not.toContain('Library root')
  })

  it('marks a character in the history', async () => {
    const record = (id: string, source: string) => ({ id, ts: 1, op: 'restore', model_type: null, summary: { total: 1, ok: 1, failed: 0, skipped: 0 }, items: [{ source, target: null, status: 'ok', error: null }], items_truncated: false, undo: null })
    backend.intercept = (call) => (/operation/.test(call.path) ? json({ success: true, enabled: true, entries: [record('1', `D:/c/${ID}.character.json`), record('2', 'D:/loras/a.safetensors')], next: null, has_more: false }) : undefined)
    await show(ActivityPanel)
    expect(body().findAll('[data-testid="history-list"] > li').map((row) => row.find('.lm-badge').exists())).toEqual([true, false])
  })

  it('has a folder setting beside the recipes folder that does not promise to move files', () => {
    const cards = SETTINGS_TABS.flatMap((tab) => tab.cards).map((card) => card.id)
    expect(cards.indexOf('characters')).toBe(cards.indexOf('recipes') + 1)
    expect(ALL_FIELDS.find((field) => field.key === 'characters_path')).toMatchObject({ type: 'path', default: '' })
    expect(ALL_FIELDS.find((field) => field.key === 'characters_path')!.effect).toBeUndefined()
  })

  it('shows what recipes and characters add to a backup, warns over the limit, and names the counts of a restore', async () => {
    const contents = { recipes: 12, characters: 3, bytes: 3 * 1024 ** 3, limit: 2 * 1024 ** 3, over: true }
    backend.intercept = (call) => (call.path === 'backup/status' ? json({ success: true, status: {}, snapshots: [], contents }) : call.path === 'backup/import' ? json({ success: true, restored_files: 4, recipes: 12, characters: 3, skipped_files: 2 }) : undefined)
    await show(BackupsPanel)
    expect(get('backups-contents').text()).toContain('12 recipes, 3 characters')
    expect(get('backups-over').text()).toContain('left out')
    expect(get('backups-inside').text()).toContain('recipes and characters with their images')
    await body().findAll('button').find((button) => button.text() === 'Restore from a backup…')!.trigger('click')
    await flushPromises()
    expect(get('restore-added').text()).toContain('Nothing is removed')
    const input = body().get('#restore-file')
    Object.defineProperty(input.element, 'files', { value: [new File(['zip'], 'b.zip')] })
    await input.trigger('change')
    await body().get('#restore-word').setValue('RESTORE')
    await body().get('form').trigger('submit')
    await flushPromises()
    const toast = useToasts().toasts.value.at(-1)!
    expect(toast.kind).toBe('warning')
    expect(toast.message).toContain('12 recipes, 3 characters')
    expect(toast.message).toContain('2 files were skipped')
  })
})
