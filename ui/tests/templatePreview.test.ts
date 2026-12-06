/**
 * Live template preview: the display helpers, and the component asking the
 * manager with the draft values (debounced, previous request aborted), the
 * warnings for empty and unknown placeholders and the example for an empty library.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import TemplatePreview from '@/components/settings/TemplatePreview.vue'
import { setFetch } from '@/api/http'
import { exampleEntry, templateParts, unknownPlaceholders } from '@/utils/templatePreview'
import { t } from '@/i18n'

describe('template preview helpers', () => {
  it('splits a filled template into literal text and placeholder parts', () => {
    expect(templateParts('{base_model}/{author}', { base_model: 'SDXL', author: 'me' }, 'SDXL/me')).toEqual([
      { text: 'SDXL', placeholder: 'base_model' },
      { text: '/' },
      { text: 'me', placeholder: 'author' },
    ])
    // The manager trimmed a segment: no highlighting, the caller shows the plain text.
    expect(templateParts('{model_name}', { model_name: 'x. ' }, 'x')).toBeNull()
  })

  it('knows unknown placeholders per template kind and fills the marked example', () => {
    expect(unknownPlaceholders('{base_model}/{hash_short}/{x}', false)).toEqual(['hash_short', 'x'])
    expect(unknownPlaceholders('{hash_short}', true)).toEqual([])
    const entry = exampleEntry('{base_model}/{first_tag}', '{model_name}-{version_name}')
    expect([entry.folder, entry.filename]).toEqual(['Illustrious/character', 'Example LoRA-v1.0'])
    expect(exampleEntry('{nope}', '').folder).toBeNull()
    expect(exampleEntry('', '').folder).toBe('')
  })
})

describe('template preview component', () => {
  let bodies: Record<string, unknown>[]
  let models: unknown[]
  const draft = { 'download_path_templates.lora': '{base_model}/{author}', 'download_filename_templates.lora': '', 'priority_tags.lora': 'style', base_model_path_mappings: 'SDXL 1.0 = sdxl', unsorted_fallback_enabled: false, unsorted_fallback_folder: 'unsorted' }

  beforeEach(() => {
    vi.useFakeTimers()
    bodies = []
    models = [
      { model_name: 'Alpha', file_path: 'D:/l/alpha.safetensors', extension: '.safetensors', values: { base_model: 'sdxl', author: 'me', version_name: 'v1', original_name: 'alpha' }, folder: 'sdxl/me', folder_unfilled: [], filename: null, filename_unfilled: [], cleaned: [] },
      { model_name: 'Beta', file_path: 'D:/l/beta.safetensors', extension: '.safetensors', values: { base_model: 'sdxl', author: '', original_name: 'beta' }, folder: null, folder_unfilled: ['author'], filename: null, filename_unfilled: [], cleaned: [] },
    ]
    setFetch(vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(JSON.parse(String(init?.body)))
      return new Response(JSON.stringify({ success: true, models }), { status: 200 })
    }))
  })
  afterEach(() => {
    vi.useRealTimers()
    setFetch(null)
  })

  it('sends the draft values and explains an unfillable model', async () => {
    const wrapper = mount(TemplatePreview, { props: { type: 'lora', draft } })
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(bodies).toEqual([{ path_template: '{base_model}/{author}', filename_template: '', priority_tags: 'style', base_model_path_mappings: { 'SDXL 1.0': 'sdxl' }, unsorted_fallback_enabled: false, unsorted_fallback_folder: 'unsorted' }])
    const paths = wrapper.findAll('[data-testid="template-preview-path"]').map((p) => p.text().replace(/\s+/g, ''))
    expect(paths).toEqual(['loras/sdxl/me/alpha.safetensors', 'loras/beta.safetensors'])
    expect(wrapper.get('[data-testid="template-preview-warning"]').text()).toBe(t('tpl.previewEmpty', { placeholders: '{author}' }))
    expect(wrapper.find('[aria-live="polite"]').exists()).toBe(true)
  })

  it('waits 250 ms after the last edit and sends one request', async () => {
    const wrapper = mount(TemplatePreview, { props: { type: 'lora', draft } })
    await vi.advanceTimersByTimeAsync(300)
    bodies = []
    await wrapper.setProps({ draft: { ...draft, 'download_path_templates.lora': '{a' } })
    await vi.advanceTimersByTimeAsync(100)
    await wrapper.setProps({ draft: { ...draft, 'download_path_templates.lora': '{author}' } })
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(bodies.map((b) => b.path_template)).toEqual(['{author}'])
  })

  it('shows a marked example when the library has no models of this type', async () => {
    models = []
    const wrapper = mount(TemplatePreview, { props: { type: 'checkpoint', draft: { 'download_path_templates.checkpoint': '{base_model}', 'download_filename_templates.checkpoint': '{nope}' } } })
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(wrapper.text()).toContain(t('tpl.previewExample', { type: t('tpl.type.checkpoint') }))
    expect(wrapper.text()).toContain(t('tpl.previewUnknown', { placeholders: '{nope}' }))
    expect(wrapper.get('[data-testid="template-preview-path"]').text().replace(/\s+/g, '')).toBe('checkpoints/Illustrious/example_lora_v1.safetensors')
  })
})
