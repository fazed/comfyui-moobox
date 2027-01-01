/**
 * MCP server card: placement, the switch-off hint, creating, replacing and revoking the token, showing the new token
 * and its command once, the address below a path prefix, and the card inside the Settings page. Mocked fetch only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { watch } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import McpServerPanel from '@/components/settings/McpServerPanel.vue'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { SETTINGS_TABS } from '@/config/settingsTabs'
import SettingsPage from '@/pages/SettingsPage.vue'
import { setBasePathsForTesting } from '@/utils/basePath'
import { t } from '@/i18n'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const fetchMock = vi.fn()
const writeText = vi.fn()
let wrapper: VueWrapper | undefined
let hasToken: boolean
let made: number
const posts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST').map(([url]) => new URL(String(url), 'http://x').pathname.split('/lm/')[1])

function answerConfirm(answer: boolean) {
  const { confirmState } = useConfirm()
  const titles: string[] = []
  const stop = watch(confirmState, (state) => {
    if (!state) return
    titles.push(state.title)
    state.resolve(answer)
  })
  return { titles, stop }
}

const panel = (props: { enabled: boolean; hasToken: boolean }) => (wrapper = mount(McpServerPanel, { props }))
const click = async (id: string) => {
  await wrapper!.get(`[data-testid="${id}"]`).trigger('click')
  await flushPromises()
}

beforeEach(() => {
  setBasePathsForTesting({ appBase: 'http://host:8000/comfy/lm-ui/', appPath: '/comfy/lm-ui/', mountPrefix: '/comfy' })
  hasToken = false
  made = 0
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    const path = new URL(String(url), 'http://x').pathname.split('/lm/')[1]
    if (path === 'mcp/token') {
      hasToken = true
      return json({ success: true, token: `token-${++made}` })
    }
    if (path === 'mcp/token/delete') {
      hasToken = false
      return json({ success: true })
    }
    if (path === 'settings') return json({ success: true, settings: { mcp_enabled: false, mcp_token_hash_set: hasToken } })
    return json({ success: true })
  })
  setFetch(fetchMock)
  writeText.mockReset().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  useToasts().toasts.value = []
  setFetch(null)
  setBasePathsForTesting(null)
})

describe('MCP server card', () => {
  it('lives in the Integrations tab and says agents cannot change anything', () => {
    const card = SETTINGS_TABS.find((tab) => tab.id === 'integrations')!.cards.find((c) => c.id === 'mcp')!
    expect([card.fields, card.panels]).toEqual([['mcp_enabled', 'mcp_canvas'], ['mcpServer']])
    expect(t(card.description!)).toContain('cannot change')
  })

  it('says when the server is off, and shows no token to begin with', async () => {
    panel({ enabled: false, hasToken: true })
    expect(wrapper!.find('[data-testid="mcp-off"]').exists()).toBe(true)
    expect(wrapper!.find('[data-testid="mcp-new-token"]').exists()).toBe(false)
    await wrapper!.setProps({ enabled: true })
    expect(wrapper!.find('[data-testid="mcp-off"]').exists()).toBe(false)
  })

  it('creates the first token without a question and copies it and the command, below the path prefix', async () => {
    panel({ enabled: true, hasToken: false })
    expect(wrapper!.find('[data-testid="mcp-revoke"]').exists()).toBe(false)
    await click('mcp-create')
    expect(posts()).toEqual(['mcp/token'])
    expect(wrapper!.emitted('changed')).toHaveLength(1)
    expect((wrapper!.get('#mcp-token').element as HTMLInputElement).value).toBe('token-1')
    const command = 'claude mcp add --transport http moobox http://host:8000/comfy/api/lm/mcp --header "Authorization: Bearer token-1"'
    expect(wrapper!.get('[data-testid="mcp-command"]').text()).toBe(command)
    await click('mcp-copy-token')
    await click('mcp-copy-command')
    expect(writeText.mock.calls).toEqual([['token-1'], [command]])
  })

  it('asks before it replaces or revokes', async () => {
    panel({ enabled: true, hasToken: true })
    const no = answerConfirm(false)
    await click('mcp-create')
    await click('mcp-revoke')
    no.stop()
    expect([no.titles, posts()]).toEqual([[t('mcp.replace.title'), t('mcp.revoke.title')], []])
    const yes = answerConfirm(true)
    await click('mcp-create')
    expect(wrapper!.text()).toContain('token-1')
    await click('mcp-revoke')
    yes.stop()
    expect(posts()).toEqual(['mcp/token', 'mcp/token/delete'])
    expect(wrapper!.find('[data-testid="mcp-new-token"]').exists()).toBe(false)
  })

  it('shows a refusal and can be tried again', async () => {
    fetchMock.mockImplementationOnce(async () => json({ success: false, error: 'The settings file is read only.' }, 500))
    panel({ enabled: true, hasToken: false })
    await click('mcp-create')
    expect(wrapper!.get('[role="alert"]').text()).toContain('read only')
    expect(wrapper!.emitted('changed')).toBeUndefined()
    await click('mcp-create')
    expect(wrapper!.find('[role="alert"]').exists()).toBe(false)
  })

  it('in the Settings page: the switch for the open tab comes with the server, starts off and is saved', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings/:tab?', component: SettingsPage }, { path: '/:rest(.*)', component: { template: '<i />' } }] })
    await router.push('/settings/integrations')
    wrapper = mount(SettingsPage, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    const canvas = '[data-key="mcp_canvas"] [role="switch"]'
    expect(wrapper.find(canvas).exists()).toBe(false)
    await wrapper.get('[data-key="mcp_enabled"] [role="switch"]').setValue(true)
    expect((wrapper.get(canvas).element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.get('[data-key="mcp_canvas"]').text()).toContain('never save or run')
    await wrapper.get(canvas).setValue(true)
    await wrapper.findAll('button').find((button) => button.text() === t('settings.saveAll'))!.trigger('click')
    await flushPromises()
    const save = fetchMock.mock.calls.find(([url, init]) => init?.method === 'POST' && String(url).endsWith('/lm/settings'))!
    expect(JSON.parse(String(save[1].body))).toMatchObject({ mcp_enabled: true, mcp_canvas: true })
  })

  it('in the Settings page: a new token keeps the unsaved switch and stays on screen', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings/:tab?', component: SettingsPage }, { path: '/:rest(.*)', component: { template: '<i />' } }] })
    await router.push('/settings/integrations')
    wrapper = mount(SettingsPage, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    const toggle = () => wrapper!.get('[data-key="mcp_enabled"] [role="switch"]').element as HTMLInputElement
    await wrapper.get('[data-key="mcp_enabled"] [role="switch"]').setValue(true)
    await click('mcp-create')
    expect(wrapper.get('[data-testid="mcp-token-state"]').text()).toBe(t('mcp.tokenSet'))
    expect(wrapper.get('[data-testid="mcp-command"]').text()).toContain('token-1')
    expect(toggle().checked).toBe(true)
    expect(wrapper.find('[data-testid="mcp-off"]').exists()).toBe(true)
    expect(posts()).toEqual(['mcp/token'])
  })
})
