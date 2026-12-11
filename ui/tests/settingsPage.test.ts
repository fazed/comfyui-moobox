/**
 * The Settings page itself, mounted with a memory router and a fake manager:
 * Enter in a field never saves, Ctrl+S saves, Discard offers Undo, a saved
 * restart setting keeps a notice until the server reports a new start.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { watch } from 'vue'
import SettingsPage from '@/pages/SettingsPage.vue'
import SettingsField from '@/components/settings/SettingsField.vue'
import { ALL_FIELDS } from '@/config/settingsSchema'
import { setFetch } from '@/api/http'
import { routes } from '@/router'
import { useDirectoryPicker } from '@/composables/useDirectoryPicker'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { t } from '@/i18n'

let wrapper: VueWrapper | null = null
let stored: Record<string, unknown>
let started: number
let posts: Record<string, unknown>[]

function answer(url: string, init?: RequestInit): unknown {
  if (url.includes('/api/lm/settings') && !url.includes('open-location')) {
    if (init?.method === 'POST') {
      const patch = JSON.parse(String(init.body)) as Record<string, unknown>
      posts.push(patch)
      stored = { ...stored, ...patch }
      return { success: true }
    }
    return { settings: { ...stored, server_started: started, settings_file: 'C:/data/settings.json' } }
  }
  if (url.includes('/roots')) return { roots: ['D:/models/loras'] }
  if (url.includes('/base-models')) return { base_models: [] }
  if (url.includes('/top-tags') || url.includes('/search-tags')) return { tags: [] }
  return { success: true }
}

beforeEach(() => {
  stored = { backup_retention_count: 5, backup_auto_enabled: true, extra_folder_paths: {}, download_queue_max_concurrent: 2 }
  started = 1000
  posts = []
  localStorage.clear()
  setFetch(vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => new Response(JSON.stringify(answer(String(input), init)), { status: 200 })))
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  setFetch(null)
  document.body.innerHTML = ''
  useToasts().toasts.value = []
})

async function mountPage(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  wrapper = mount(SettingsPage, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return router
}

const input = (key: string) => wrapper!.get<HTMLInputElement>(`#field-${key.replace(/[^\w-]/g, '_')}`)

describe('settings page: saving', () => {
  it('Enter in the only text field of a tab does not save', async () => {
    await mountPage('/settings/maintenance')
    await input('backup_retention_count').setValue('6')
    await input('backup_retention_count').trigger('keydown', { key: 'Enter' })
    expect(wrapper!.find('form').exists()).toBe(false)
    await flushPromises()
    expect(posts).toEqual([])
    expect(document.body.textContent).toContain(t('set.unsavedOne'))
  })

  it('Ctrl+S saves the changes; without changes it does nothing', async () => {
    await mountPage('/settings/maintenance')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }))
    await flushPromises()
    expect(posts).toEqual([])
    await input('backup_retention_count').setValue('7')
    const event = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, cancelable: true })
    window.dispatchEvent(event)
    await flushPromises()
    expect(event.defaultPrevented).toBe(true)
    expect(posts).toEqual([{ backup_retention_count: 7 }])
  })

  it('offers "Reset tab to defaults" only when something differs from its default', async () => {
    await mountPage('/settings/maintenance')
    const resetButton = () => wrapper!.findAll('button').find((b) => b.text() === t('set.resetTab'))
    expect(resetButton()).toBeUndefined()
    expect(wrapper!.text()).toContain(t('set.resetTabNone'))
    await input('backup_retention_count').setValue('8')
    expect(resetButton()).toBeDefined()
  })

  it('Discard offers Undo, which puts the edits back', async () => {
    await mountPage('/settings/maintenance')
    await input('backup_retention_count').setValue('9')
    const discard = wrapper!.findAll('button').find((b) => b.text() === t('settings.reset'))!
    await discard.trigger('click')
    expect(input('backup_retention_count').element.value).toBe('5')
    const toast = useToasts().toasts.value.at(-1)!
    expect(toast.message).toBe(t('set.discarded', { count: 1 }))
    toast.action!.run()
    await flushPromises()
    expect(input('backup_retention_count').element.value).toBe('9')
  })

  it('a saved restart setting shows a notice until the server started again', async () => {
    const stop = watch(useConfirm().confirmState, (state) => state?.resolve(true))
    await mountPage('/settings/example-images')
    await wrapper!.get('input#field-example_images_path').setValue('D:/examples')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }))
    await flushPromises()
    expect(Object.assign({}, ...posts)).toMatchObject({ example_images_path: 'D:/examples' })
    expect(wrapper!.get('[data-testid="restart-notice"]').text()).toContain(t('set.example_images_path'))
    // Another page load against a restarted server: the notice is gone.
    wrapper!.unmount()
    started = 2000
    await mountPage('/settings/example-images')
    expect(wrapper!.find('[data-testid="restart-notice"]').exists()).toBe(false)
    stop()
  })
})

describe('settings row layout', () => {
  const field = (key: string) => ALL_FIELDS.find((f) => f.key === key)!
  const row = (key: string, value: unknown) => mount(SettingsField, { props: { field: field(key), value: value as string } }).get(`[data-key="${key}"]`)

  it('long values take the full row, short controls stay on the right, a switch stays on its line', () => {
    for (const key of ['recipes_path', 'download_path_templates.lora', 'download_filename_templates.lora', 'extra_folder_paths.loras', 'base_model_path_mappings', 'priority_tags.lora', 'llm_api_base']) {
      expect(row(key, '').classes(), key).toContain('grid-cols-1')
    }
    expect(row('backup_retention_count', '5').classes()).toContain('grid-cols-[minmax(0,1fr)_minmax(0,22rem)]')
    expect(row('backup_auto_enabled', true as never).classes()).toContain('grid-cols-[minmax(0,1fr)_auto]')
  })

  it('Reset is a labelled icon button in the label line, shown only for a changed default', async () => {
    const wrapper = mount(SettingsField, { props: { field: field('backup_retention_count'), value: '5' } })
    expect(wrapper.find('[data-testid="field-reset"]').exists()).toBe(false)
    await wrapper.setProps({ value: '9' })
    const reset = wrapper.get('[data-testid="field-reset"]')
    expect(reset.attributes('aria-label')).toBe(t('set.resetDefaultOf', { label: t('set.backup_retention_count') }))
    await reset.trigger('click')
    expect(wrapper.emitted('reset')).toHaveLength(1)
  })
})

describe('downloads tab: where files go', () => {
  const card = () => wrapper!.get('#card-where-files-go')

  it('shows the fields of one model type at a time and switches with the type picker', async () => {
    await mountPage('/settings/downloads')
    expect(card().find('#field-download_path_templates_lora').exists()).toBe(true)
    expect(card().find('#field-download_path_templates_checkpoint').exists()).toBe(false)
    expect(card().findAll('[data-testid="template-types"] input').map((i) => (i.element as HTMLInputElement).value)).toEqual(['lora', 'checkpoint', 'embedding'])
    await card().get('[data-testid="template-types"] input[value="checkpoint"]').setValue(true)
    expect(card().find('#field-download_filename_templates_checkpoint').exists()).toBe(true)
    expect(card().find('#field-priority_tags_checkpoint').exists()).toBe(true)
    expect(card().find('#field-download_path_templates_lora').exists()).toBe(false)
  })

  it('inserts a placeholder at the cursor and marks the type as changed', async () => {
    await mountPage('/settings/downloads')
    const path = wrapper!.get<HTMLInputElement>('#field-download_path_templates_lora')
    await path.setValue('{base_model}/')
    path.element.setSelectionRange(13, 13)
    await path.trigger('focusin')
    await card().get('[data-placeholder="author"]').trigger('click')
    await flushPromises()
    expect(path.element.value).toBe('{base_model}/{author}')
    expect(card().find('[data-testid="template-type-changed"]').exists()).toBe(true)
    // A file-name-only placeholder goes to the file name template.
    await card().get('[data-placeholder="hash_short"]').trigger('click')
    expect(wrapper!.get<HTMLInputElement>('#field-download_filename_templates_lora').element.value).toBe('{hash_short}')
  })

  it('copies the values of one type to the other model types', async () => {
    await mountPage('/settings/downloads')
    await wrapper!.get('#field-download_path_templates_lora').setValue('{author}')
    await card().get('[data-testid="template-copy"]').trigger('click')
    await card().get('[data-testid="template-types"] input[value="embedding"]').setValue(true)
    expect(wrapper!.get<HTMLInputElement>('#field-download_path_templates_embedding').element.value).toBe('{author}')
  })

  it('offers the workflow type only while workflows are managed', async () => {
    stored = { ...stored, enable_workflows: true }
    await mountPage('/settings/downloads')
    await card().get('[data-testid="template-types"] input[value="workflow"]').setValue(true)
    expect(card().find('#field-download_path_templates_workflow').exists()).toBe(true)
    expect(card().find('[data-testid="template-copy"]').exists()).toBe(false)
  })

  it('a search hit on a template field of another type opens that type', async () => {
    await mountPage('/settings/downloads')
    const search = wrapper!.get<HTMLInputElement>('#settings-filter')
    await search.setValue('file name template embeddings')
    await search.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(card().find('#field-download_filename_templates_embedding').exists()).toBe(true)
  })
})

describe('settings page: search and cards', () => {
  it('a hidden field is found, names the field that shows it and opens that one', async () => {
    await mountPage('/settings/general')
    const search = wrapper!.get<HTMLInputElement>('#settings-filter')
    expect(search.attributes('placeholder')).toBe(t('set.search'))
    await search.setValue('proxy host')
    const hit = wrapper!.get('#settings-search-results button')
    expect(hit.get('mark').text()).toBe('Host')
    expect(hit.get('[data-testid="search-hidden-by"]').text()).toContain(t('set.proxy_enabled'))
    // The active tab is not filled while results cover every tab.
    expect(wrapper!.get('#settings-tab-general').classes()).not.toContain('bg-accent')
    await hit.trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('field-proxy_enabled')
  })

  it('shows the card badges; an extra folder needs no restart and says it rescans', async () => {
    await mountPage('/settings/library')
    const extra = wrapper!.get('#card-extra-paths')
    expect(extra.find('[data-testid="card-badge"]').exists()).toBe(false)
    expect(extra.findAll('.lm-badge--warning')).toHaveLength(0)
    expect(extra.get('#field-extra_folder_paths_loras-row .lm-badge').text()).toBe(t('set.chip.rescan'))
    expect(wrapper!.get('#card-sidecar [data-testid="card-badge"]').text()).toBe(t('setCard.badge.immediate'))
    expect(wrapper!.find('#card-trash').exists()).toBe(false)
  })

  it('explains the current trash retention under the field', async () => {
    await mountPage('/settings/maintenance')
    expect(wrapper!.get('[data-testid="trash-now"]').text()).toBe(t('set.trash_retention_days.off'))
    await input('trash_retention_days').setValue('7')
    expect(wrapper!.get('[data-testid="trash-now"]').text()).toBe(t('set.trash_retention_days.on', { count: 7 }))
  })

  it('shows the API base only for Ollama, Custom or a kept value, with the preset as placeholder', async () => {
    stored = { ...stored, llm_provider: 'openai', llm_api_base: '' }
    await mountPage('/settings/integrations')
    expect(wrapper!.find('#field-llm_api_base').exists()).toBe(false)
    await wrapper!.get('#field-llm_provider').setValue('ollama')
    expect(input('llm_api_base').attributes('placeholder')).toBe('http://localhost:11434/v1')
  })

  it('the recipes folder shows the folder an empty value means; a root shows its last segments and the full path', async () => {
    stored = { ...stored, default_lora_root: 'D:/models/loras' }
    await mountPage('/settings/library')
    expect(input('recipes_path').attributes('placeholder')).toBe('D:/models/loras/recipes')
    const root = wrapper!.get('#field-default_lora_root-row')
    expect(root.findAll('option').map((o) => o.text())).toEqual([t('set.noRoot'), '…/models/loras', t('set.root.add')])
    expect(root.get('[data-testid="root-full-path"]').text()).toBe('D:/models/loras')
    // Every other row keeps its single control.
    expect(wrapper!.get('#field-enable_workflows-row').findAll('input')).toHaveLength(1)
  })

  it('"Add folder…" of a root adds the picked folder to the extra folders of that type and selects it', async () => {
    stored = { ...stored, enable_other_models: true, enabled_other_sub_types: ['controlnet'] }
    await mountPage('/settings/library')
    const select = wrapper!.get('select#field-default_other_roots_controlnet')
    const add = select.findAll('option').at(-1)!
    expect(add.text()).toBe(t('set.root.add'))
    await select.setValue(add.attributes('value'))
    useDirectoryPicker().pickerState.value!.resolve('E:\\shared\\controlnet')
    await flushPromises()
    const row = wrapper!.get('#field-default_other_roots_controlnet-row')
    expect(row.get('[data-testid="root-full-path"]').text()).toBe('E:/shared/controlnet')
    expect(row.get('[data-testid="root-note"]').text()).toBe(t('set.root.pending'))
    // A folder that is a root already is only selected.
    const lora = wrapper!.get('select#field-default_lora_root')
    await lora.setValue(lora.findAll('option').at(-1)!.attributes('value'))
    useDirectoryPicker().pickerState.value!.resolve('d:\\models\\loras\\')
    await flushPromises()
    expect((lora.element as HTMLSelectElement).value).toBe('D:/models/loras')
    const stop = watch(useConfirm().confirmState, (state) => state?.resolve(true))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }))
    await flushPromises()
    stop()
    const sent = Object.assign({}, ...posts) as Record<string, Record<string, unknown>>
    expect(sent).toMatchObject({ extra_folder_paths: { controlnet: ['E:/shared/controlnet'] }, default_other_roots: { controlnet: 'E:/shared/controlnet' }, default_lora_root: 'D:/models/loras' })
    expect(sent.extra_folder_paths.loras ?? []).toEqual([])
  })
})
