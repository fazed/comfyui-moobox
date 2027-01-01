/**
 * App shell: the icon rail (entries, names, active state, no pages the UI
 * does not have) and the global search dialog it opens (rail button, `/`,
 * Ctrl/Cmd+K). Overlay content is teleported to document.body.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import AppRail from '@/components/AppRail.vue'
import { setFetch } from '@/api/http'
import { routes } from '@/router'
import { DOCS_URL } from '@/config/credits'
import { SHORTCUTS } from '@/config/shortcuts'
import { useToasts } from '@/composables/useFeedback'
import { t } from '@/i18n'
// Lazily loaded dialogs, preloaded so a flushPromises() after opening finds them rendered.
import '@/components/GlobalSearchDialog.vue'
import '@/components/HelpDialog.vue'
import '@/components/NotificationsDialog.vue'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  // Queue poll and update counts: empty answers, nothing else is fetched.
  setFetch(vi.fn(async () => new Response(JSON.stringify({ success: true, queue: [], groups: [], totals: {} }), { status: 200 })))
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  setFetch(null)
  document.body.innerHTML = ''
})

async function mountRail(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  wrapper = mount(AppRail, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return { rail: wrapper.get('nav[aria-label="Main navigation"]'), router }
}

const body = () => new DOMWrapper(document.body)

async function openMore(rail: { get: (selector: string) => { trigger: (event: string, init?: object) => Promise<void> } }) {
  await rail.get('button[aria-label="More"]').trigger('keydown', { key: 'Enter' })
  await flushPromises()
}

describe('icon rail', () => {
  it('names every entry and marks only the current page', async () => {
    const { rail } = await mountRail('/checkpoints')
    const entries = rail.findAll('a, button')
    expect(entries.length).toBeGreaterThan(10)
    for (const entry of entries) expect(entry.attributes('aria-label')?.trim()).toBeTruthy()
    const current = rail.findAll('[aria-current="page"]')
    expect(current.map((entry) => entry.attributes('aria-label'))).toEqual(['Checkpoints'])
  })

  it('lists the libraries, Preset Stacks, Characters, the Tag Explorer, Updates, Downloads, Search, Appearance, Settings, Activity and the More menu', async () => {
    const { rail } = await mountRail('/loras')
    const hrefs = rail.findAll('a').map((link) => link.attributes('href'))
    expect(hrefs).toEqual(['/loras', '/loras', '/checkpoints', '/embeddings', '/recipes', '/stacks', '/characters', '/tags', '/updates', '/downloads', '/settings'])
    const labels = rail.findAll('button').map((button) => button.attributes('aria-label'))
    expect(labels).toEqual(['Search all libraries', 'Appearance', 'Activity', 'More'])
    // Decision D3: no rail entries for pages the UI does not have.
    expect(rail.text()).not.toMatch(/Workflows|Wildcards|Other/)
  })

  it('marks Settings on its page (sub-paths included) and fills More while one of its pages is open', async () => {
    const { rail, router } = await mountRail('/settings/library')
    expect(rail.get('[aria-current="page"]').attributes('aria-label')).toBe('Settings')
    expect(rail.get('button[aria-label="More"]').classes()).not.toContain('bg-accent')
    await router.push('/stats')
    await flushPromises()
    expect(rail.find('[aria-current="page"]').exists()).toBe(false)
    expect(rail.get('button[aria-label="More"]').classes()).toContain('bg-accent')
  })

  it('opens Statistics, Assistant, Diagnostics and Help from the More menu', async () => {
    const { rail, router } = await mountRail('/loras')
    await openMore(rail)
    const items = () => [...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    expect(items().map((entry) => entry.textContent?.trim())).toEqual(['Statistics', 'Assistant', 'Diagnostics', 'Help'])
    items()[2].click()
    await flushPromises()
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/doctor'))
    await openMore(rail)
    items()[3].click()
    await flushPromises()
    expect(body().get('[role="dialog"]').attributes('aria-labelledby')).toBe('help-dialog-title')
  })

  it('opens the appearance options next to the rail', async () => {
    const { rail } = await mountRail('/loras')
    await rail.get('button[aria-label="Appearance"]').trigger('click')
    await flushPromises()
    const popover = new DOMWrapper(document.body).get('[role="dialog"][aria-label="Appearance"]')
    expect(popover.text()).toContain('Theme')
    expect(popover.text()).toContain('Text size')
  })
})

describe('rail dialogs', () => {
  it('Help lists every shortcut of config/shortcuts.ts and links the MooBox docs in a new tab', async () => {
    const { rail } = await mountRail('/loras')
    await openMore(rail)
    ;[...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((entry) => entry.textContent?.trim() === 'Help')!.click()
    await flushPromises()
    const dialog = body().get('[role="dialog"]')
    expect(dialog.attributes('aria-labelledby')).toBe('help-dialog-title')
    for (const entry of Object.values(SHORTCUTS)) expect(dialog.text()).toContain(t(entry.label))
    const docsTab = dialog.findAll('[role="tab"]').find((tab) => tab.text() === 'Documentation')!
    // Reka tabs activate on mousedown (left button).
    await docsTab.trigger('mousedown', { button: 0 })
    await flushPromises()
    const links = body().findAll('[role="dialog"] [role="tabpanel"] a')
    expect(links.map((link) => [link.text(), link.attributes('href')])).toEqual([['MooBox docs', DOCS_URL]])
    expect(body().find('[role="dialog"] a[href*="willmiao"]').exists()).toBe(false)
    expect(links[0].attributes('target')).toBe('_blank')
    expect(links[0].attributes('rel')).toBe('noopener noreferrer')
  })

  it('Help has a plain-text tour whose keys come from config/shortcuts.ts', async () => {
    const { rail } = await mountRail('/loras')
    await openMore(rail)
    ;[...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]')].find((entry) => entry.textContent?.trim() === 'Help')!.click()
    await flushPromises()
    const tourTab = body().findAll('[role="dialog"] [role="tab"]').find((tab) => tab.text() === 'Tour')!
    await tourTab.trigger('mousedown', { button: 0 })
    await flushPromises()
    const steps = body().findAll('[data-testid="help-tour"] > li')
    expect(steps.map((step) => step.get('h3').text())).toEqual([
      'Library and folders',
      'Filters and views',
      'Search tokens',
      'Selecting and bulk actions',
      'Details and Send to ComfyUI',
      'Send tray',
      'Command palette',
      'Appearance',
    ])
    const keys = body().findAll('[data-testid="help-tour"] kbd').map((kbd) => kbd.text())
    for (const key of SHORTCUTS.search.keys) expect(keys).toContain(key)
    for (const key of keys) expect(Object.values(SHORTCUTS).some((entry) => (entry.keys as readonly string[]).includes(key))).toBe(true)
    expect(body().findAll('[data-testid="help-tour"] a, [data-testid="help-tour"] video, [data-testid="help-tour"] img')).toHaveLength(0)
  })

  it('opens Help with ? outside text fields', async () => {
    await mountRail('/loras')
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '?', shiftKey: true, bubbles: true, cancelable: true }))
    await flushPromises()
    expect(body().get('[role="dialog"]').attributes('aria-labelledby')).toBe('help-dialog-title')
    expect(body().get('[role="dialog"]').text()).toContain(t('shortcuts.send'))
  })

  it('Activity lists the session messages', async () => {
    useToasts().push('Moved 3 models', 'success')
    const { rail } = await mountRail('/loras')
    await rail.get('button[aria-label="Activity"]').trigger('click')
    await flushPromises()
    const tab = body().findAll('[role="dialog"] [role="tab"]').find((entry) => entry.text() === 'Activity')!
    expect(tab.attributes('aria-selected')).toBe('true')
    expect(body().get('[role="dialog"]').text()).toContain('Nothing is running.')
    expect(body().get('[role="dialog"]').text()).toContain('Moved 3 models')
    expect(rail.text()).not.toMatch(/Support MooBox LM|Classic UI/)
  })

  it('Activity shows a dot for errors and warnings until its dialog is opened', async () => {
    const toasts = useToasts()
    toasts.markRead()
    const { rail } = await mountRail('/loras')
    toasts.success('Moved 3 models')
    await flushPromises()
    expect(rail.find('[data-testid="rail-unread"]').exists()).toBe(false)
    toasts.error('Could not move a.safetensors')
    toasts.warning('1 model was skipped')
    await flushPromises()
    expect(rail.find('[data-testid="rail-unread"]').exists()).toBe(true)
    await rail.get('button[aria-label="Activity (2 unread)"]').trigger('click')
    await flushPromises()
    expect(rail.find('[data-testid="rail-unread"]').exists()).toBe(false)
    expect(toasts.unread.value).toBe(0)
  })
})

describe('global search dialog', () => {
  const body = () => new DOMWrapper(document.body)
  const searchDialog = () => body().find('[role="dialog"] #global-search')

  it('opens from the rail button, `/` and Ctrl+K, but not while typing', async () => {
    const { rail } = await mountRail('/loras')
    await rail.get('button[aria-label="Search all libraries"]').trigger('click')
    await flushPromises()
    expect(searchDialog().exists()).toBe(true)
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()
    expect(searchDialog().exists()).toBe(false)

    const input = document.createElement('input')
    document.body.appendChild(input)
    input.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(searchDialog().exists()).toBe(false)

    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(searchDialog().exists()).toBe(true)
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await flushPromises()

    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true, cancelable: true }))
    await flushPromises()
    expect(searchDialog().exists()).toBe(true)
  })
})
