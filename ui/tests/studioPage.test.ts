/** The page of one design: the name of the design is the only name, and a design from a character takes its LoRAs along. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { setFetch } from '@/api/http'
import { resetCharacterBuild } from '@/composables/useCharacterBuild'
import StudioPage from '@/pages/StudioPage.vue'
import { blankState } from '@/utils/studio'
import { character, json, lora } from './characterBackend'
import { DESIGN, installStudio, type StudioBackend } from './studioBackend'

let wrapper: VueWrapper | null = null
let backend: StudioBackend

async function open(path: string) {
  const blank = { template: '<div />' }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/studio/:id?', name: 'studio', component: StudioPage }, { path: '/characters', name: 'characters', component: blank }] })
  await router.push(path)
  wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] }, attachTo: document.body })
  for (let turn = 0; turn < 5; turn++) await flushPromises()
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  resetCharacterBuild()
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
  setFetch(null)
  vi.unstubAllGlobals()
})

describe('the page of a design', () => {
  it('has one name, with a visible label, that the design and its pictures go by', async () => {
    const state = { ...blankState(), look: { ...blankState().look, name: 'An old name', face: 'red hair' } }
    backend = installStudio({ state })
    await open(`/studio/${DESIGN}`)
    const label = wrapper!.get('label[for="studio-name"]')
    expect([label.text(), label.classes('sr-only')]).toEqual(['Name', false])
    expect([...document.querySelectorAll('label')].filter((entry) => entry.textContent === 'Name')).toHaveLength(1)
    expect((wrapper!.get('#studio-name').element as HTMLInputElement).value).toBe('Mira')
    await wrapper!.get('#studio-name').setValue('Nova')
    await wrapper!.get('[data-testid="studio-step-drafts"]').trigger('click')
    await wrapper!.get('[data-testid="studio-drafts-draw"]').trigger('click')
    await flushPromises()
    expect(backend.posts('studio/prompt')[0].look).toMatchObject({ name: 'Nova', face: 'red hair' })
    expect(JSON.stringify(backend.calls.map((call) => call.body))).not.toContain('An old name')
  })

  it('starts a design from a character with its active LoRAs, by the names ComfyUI has for them', async () => {
    backend = installStudio()
    backend.character = character({ loras: [lora('old/mira.safetensors', { current_name: 'people/mira.safetensors', strength: 0.8 }), lora('off.safetensors', { active: false }), lora('gone.safetensors', { missing: true, current_name: null })] })
    backend.intercept = (call) => (call.path === 'comfy/models/loras' ? json(['people\\mira.safetensors']) : undefined)
    await open(`/studio?character=${backend.character.id}`)
    const [made] = backend.posts('studio/designs')
    expect(made).toMatchObject({ name: 'Mira', character: backend.character.id, state: { look: { loras: [{ name: 'people\\mira.safetensors', strength: 0.8 }, { name: 'gone.safetensors', strength: 1 }] } } })
    expect((made.state as { look: object }).look).not.toHaveProperty('name')
  })
})
