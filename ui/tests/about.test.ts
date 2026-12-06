/**
 * Settings > About (Phase 10 item 13): local facts (version, commit, install type, UI build stamp) and the credits
 * block; no update check. Mocked fetch.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import AboutPanel from '@/components/settings/AboutPanel.vue'
import { CREDITS } from '@/config/credits'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const VERSION = { success: true, version: '1.3.0-abc1234', app_version: '1.3.0', commit: 'abc1234', branch: 'main', commit_date: '2026-11-01', has_git: true }

describe('About panel', () => {
  const fetchMock = vi.fn()
  const requested = () => (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => `${init?.method ?? 'GET'} ${url}`)

  beforeEach(() => {
    fetchMock.mockReset()
    fetchMock.mockImplementation(async (url: string) => {
      if (url.includes('version-info')) return json(VERSION)
      if (url.includes('environment')) return json({ success: true, environment: { app_version: '1.3.0', python_version: '3.13', platform: 'Windows' } })
      return json({ success: false, error: 'unexpected' }, 500)
    })
    setFetch(fetchMock)
  })
  afterEach(() => setFetch(null))

  it('shows version, commit, install type and the UI build stamp, and asks nothing from the network on its own', async () => {
    const wrapper = mount(AboutPanel)
    await flushPromises()
    const facts = wrapper.get('[data-testid="about-facts"]').text()
    expect(facts).toContain('1.3.0')
    expect(facts).toContain('abc1234 (2026-11-01)')
    expect(wrapper.get('[data-testid="about-install"]').text()).toMatch(/git pull/)
    expect(wrapper.get('[data-testid="about-ui-build"]').text()).toBe('test build')
    expect(requested().some((call) => call.includes('check-updates'))).toBe(false)
  })

  it('an archive install says to replace the folder', async () => {
    fetchMock.mockImplementation(async (url: string) => (url.includes('version-info') ? json({ ...VERSION, has_git: false, commit: 'stable', branch: 'unknown' }) : json({ success: true, environment: {} })))
    const wrapper = mount(AboutPanel)
    await flushPromises()
    expect(wrapper.get('[data-testid="about-install"]').text()).toMatch(/replace the plugin folder/)
    expect(wrapper.get('[data-testid="about-facts"]').text()).not.toContain('Branch')
  })

  it('offers no update check of the app itself', async () => {
    const wrapper = mount(AboutPanel)
    await flushPromises()
    expect(wrapper.findAll('button').some((b) => /check for updates/i.test(b.text()))).toBe(false)
    expect(requested().every((call) => !call.includes('check-updates'))).toBe(true)
  })

  it('credits the inspiration and names the MIT licence, without claiming a fork', async () => {
    const wrapper = mount(AboutPanel)
    await flushPromises()
    const text = wrapper.get('[data-testid="about-credits"]').text()
    expect(text).toContain(`Inspired by ${CREDITS.inspiredBy} by ${CREDITS.inspiredByAuthor}`)
    expect(text).toContain('MIT')
    expect(text).not.toMatch(/fork|modified version|GPL|GNU/i)
    expect(wrapper.find('[data-testid="about-credits"] a').exists()).toBe(false)
  })
})
