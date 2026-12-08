/**
 * Send tray (Phase 8, idea #7): the staging list (useSendTray), the sheet's
 * preview and its one `update-lora-code` call, the rail button that opens it
 * empty or full, and the card / row Alt+click entry point.
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { setFetch } from '@/api/http'
import type { ModelItem } from '@/api/types'
import AppRail from '@/components/AppRail.vue'
import ModelCard from '@/components/ModelCard.vue'
import ModelRow from '@/components/ModelRow.vue'
import SendTraySheet from '@/components/SendTraySheet.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { buildTrayCode, trayWords, useSendTray } from '@/composables/useSendTray'
import { routes } from '@/router'

function item(overrides: Partial<ModelItem> = {}): ModelItem {
  return {
    model_name: 'Model A',
    file_name: 'model-a',
    file_path: 'D:/loras/model-a.safetensors',
    folder: '',
    preview_url: '',
    base_model: 'SDXL 1.0',
    tags: [],
    usage_tips: '{"strength": 0.7}',
    civitai: { trainedWords: ['ink style, sketch', 'mono'] },
    ...overrides,
  }
}

const B = item({ model_name: 'Model B', file_name: 'model-b', file_path: 'D:/loras/model-b.safetensors', usage_tips: '{"strength": 0.5, "clipStrength": 0.9}', civitai: {} })

interface Backend {
  sent: { lora_code: string; mode: string }[]
}

function installBackend(): Backend {
  const backend: Backend = { sent: [] }
  setFetch(async (input, init) => {
    const url = String(input)
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
    if (url.includes('/get-registry')) return json({ success: true, data: { nodes: { '7': { id: 7, title: 'Lora Loader', type: 1 } } } })
    if (url.includes('/update-lora-code')) {
      backend.sent.push(JSON.parse(String(init?.body)))
      return json({ success: true, results: [] })
    }
    if (url.includes('/settings')) return json({ success: true, settings: {} })
    return json({ success: true, queue: [], groups: [], totals: {} })
  })
  return backend
}

const body = () => new DOMWrapper(document.body)
let wrapper: VueWrapper | null = null

beforeEach(() => {
  useSendTray().clear()
  useSendTray().open.value = false
  useAppSettings().settings.value = {}
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  setFetch(null)
  document.body.innerHTML = ''
})

describe('useSendTray', () => {
  it('splits the trigger-word groups into single words, once each', () => {
    expect(trayWords(item({ civitai: { trainedWords: ['a, b', 'b', ' c '] } }))).toEqual(['a', 'b', 'c'])
    expect(trayWords(item({ civitai: undefined }))).toEqual([])
  })

  it('stages each LoRA once with the usage-tip strength; words start off unless include_trigger_words is on', () => {
    const tray = useSendTray()
    expect(tray.add([item(), item()])).toBe(1)
    expect(tray.add([item(), B])).toBe(1)
    expect(tray.entries.value.map((entry) => [entry.item.file_name, entry.strength, entry.enabled])).toEqual([
      ['model-a', 0.7, []],
      ['model-b', 0.5, []],
    ])
    tray.clear()
    useAppSettings().settings.value = { include_trigger_words: true }
    tray.add([item()])
    expect(tray.entries.value[0].enabled).toEqual(['ink style', 'sketch', 'mono'])
  })

  it('changes strength and words, keeps the model word order, removes and clears', () => {
    const tray = useSendTray()
    tray.add([item(), B])
    const path = item().file_path
    tray.toggleWord(path, 'mono')
    tray.toggleWord(path, 'ink style')
    expect(tray.entries.value[0].enabled).toEqual(['ink style', 'mono'])
    tray.toggleWord(path, 'mono')
    expect(tray.entries.value[0].enabled).toEqual(['ink style'])
    tray.setStrength(path, 1.25)
    tray.setStrength(path, Number.NaN)
    expect(tray.entries.value[0].strength).toBe(1.25)
    const code = buildTrayCode(tray.entries.value, (entry, strength) => `<lora:${entry.file_name}:${strength}>`)
    expect(code).toBe('<lora:model-a:1.25>, ink style, <lora:model-b:0.5>')
    tray.remove(path)
    expect(tray.count.value).toBe(1)
    tray.clear()
    expect(tray.count.value).toBe(0)
  })
})

describe('SendTraySheet', () => {
  it('previews the code live and sends it in one update with the chosen mode', async () => {
    const backend = installBackend()
    const tray = useSendTray()
    tray.add([item(), B])
    wrapper = mount(SendTraySheet, { attachTo: document.body })
    await flushPromises()
    const sheet = body().get('[data-testid="send-tray"]')
    const code = () => sheet.get('[data-testid="send-tray-code"]').text()
    expect(code()).toBe('<lora:model-a:0.7>, <lora:model-b:0.5:0.9>')

    const words = sheet.findAll('button[aria-pressed]')
    expect(words.map((word) => word.text())).toEqual(['ink style', 'sketch', 'mono'])
    await words[2].trigger('click')
    expect(words[2].attributes('aria-pressed')).toBe('true')
    await sheet.findAll('input[type="number"]')[0].setValue('1.1')
    expect(code()).toBe('<lora:model-a:1.1>, mono, <lora:model-b:0.5:0.9>')

    await sheet.get('[data-testid="send-tray-append"]').trigger('click')
    await flushPromises()
    await sheet.findAll('button').find((button) => button.text() === 'Replace the LoRAs')!.trigger('click')
    await flushPromises()
    expect(backend.sent.map((entry) => [entry.mode, entry.lora_code])).toEqual([
      ['append', '<lora:model-a:1.1>, mono, <lora:model-b:0.5:0.9>'],
      ['replace', '<lora:model-a:1.1>, mono, <lora:model-b:0.5:0.9>'],
    ])

    await sheet.get('button[aria-label="Remove Model B from the tray"]').trigger('click')
    expect(code()).toBe('<lora:model-a:1.1>, mono')
  })

  it('explains how to stage LoRAs when empty, without send buttons', async () => {
    installBackend()
    wrapper = mount(SendTraySheet, { attachTo: document.body })
    await flushPromises()
    expect(body().find('[data-testid="send-tray-empty"]').exists()).toBe(true)
    expect(body().find('[data-testid="send-tray-append"]').exists()).toBe(false)
  })
})

describe('send tray entry points', () => {
  it('the rail button is hidden while the tray is empty, then shows the count and opens the tray', async () => {
    installBackend()
    const router = createRouter({ history: createMemoryHistory(), routes })
    await router.push('/loras')
    // Preloaded so the lazily loaded sheet renders after one flush.
    await import('@/components/SendTraySheet.vue')
    wrapper = mount(AppRail, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    expect(wrapper.find('[data-testid="rail-tray"]').exists()).toBe(false)

    useSendTray().add([item(), B])
    await flushPromises()
    const button = wrapper.get('[data-testid="rail-tray"]')
    expect(button.attributes('aria-label')).toBe('Send tray: 2 staged')
    expect(button.text()).toContain('2')
    await button.trigger('click')
    await flushPromises()
    expect(body().find('[data-testid="send-tray"]').exists()).toBe(true)
  })

  it('Alt+click on Send stages the LoRA on cards and rows instead of sending', async () => {
    const props = { item: item(), selectionMode: false, selected: false, blurMature: false, canSend: true, civitaiHost: 'civitai.com' }
    for (const component of [ModelCard, ModelRow]) {
      const view = mount(component, { props })
      await view.get('button[aria-label="Send to ComfyUI"]').trigger('click', { altKey: true })
      expect(view.emitted('tray')?.[0]).toEqual([props.item])
      expect(view.emitted('send')).toBeUndefined()
      view.unmount()
    }
  })
})
