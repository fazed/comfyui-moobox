/**
 * Embed mode (the app inside ComfyUI's MooBox LM panel): when it is on, the start route, the in-memory router that
 * leaves the tab's history alone, the remembered page, the pause while the frame is off screen and the "open in a
 * browser tab" link of the status bar and the phone sheet.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import AppRail from '@/components/AppRail.vue'
import StatusBar from '@/components/StatusBar.vue'
import { setFetch } from '@/api/http'
import { createPoller } from '@/composables/usePolling'
import { createAppRouter } from '@/router'
import { setBasePathsForTesting } from '@/utils/basePath'
import { EMBED_ROUTE_KEY, embedOnScreen, embedStartRoute, isEmbedPage, onEmbedScreenChange, rememberEmbedRoute, setEmbeddedForTesting, validRoute, watchEmbedOnScreen } from '@/utils/embed'

const at = (pathname: string, search = '', hash = '') => ({ pathname, search, hash })

describe('embed flag', () => {
  it('needs both ?embed=1 and a frame around the page', () => {
    expect(isEmbedPage('?embed=1', true)).toBe(true)
    expect(isEmbedPage('?open=a.safetensors&embed=1', true)).toBe(true)
    expect(isEmbedPage('?embed=1', false)).toBe(false)
    expect(isEmbedPage('', true)).toBe(false)
  })

  it('ignores every other value of the flag', () => {
    for (const search of ['?embed', '?embed=', '?embed=0', '?embed=true', '?embed=11', '?embedded=1', '?open=embed=1']) {
      expect(isEmbedPage(search, true)).toBe(false)
    }
  })
})

describe('remembered route', () => {
  it('accepts only a path inside the app', () => {
    expect(validRoute('/loras')).toBe(true)
    expect(validRoute('/loras?open=a%2Fb.safetensors#x')).toBe(true)
    expect(validRoute('/')).toBe(true)
    for (const value of ['', 'loras', '//evil.example/x', '/\\evil.example', 'https://evil.example/', null, undefined, 7, {}]) {
      expect(validRoute(value)).toBe(false)
    }
  })

  it('refuses a route longer than the limit', () => {
    expect(validRoute(`/${'a'.repeat(1999)}`)).toBe(true)
    expect(validRoute(`/${'a'.repeat(2000)}`)).toBe(false)
  })
})

describe('start route', () => {
  it('opens the remembered page from the app root', () => {
    expect(embedStartRoute(at('/lm-ui/', '?embed=1'), '/lm-ui/', '/checkpoints?open=a.safetensors')).toBe('/checkpoints?open=a.safetensors')
  })

  it('opens the app root when nothing valid is remembered', () => {
    for (const remembered of [null, '', '//evil.example/x', 'loras']) {
      expect(embedStartRoute(at('/lm-ui/', '?embed=1'), '/lm-ui/', remembered)).toBe('/')
    }
  })

  it('lets a page in the address win over the remembered one, without the embed flag', () => {
    expect(embedStartRoute(at('/lm-ui/loras', '?open=a%2Fb.safetensors&embed=1'), '/lm-ui/', '/stats')).toBe('/loras?open=a%2Fb.safetensors')
    expect(embedStartRoute(at('/lm-ui/settings/library', '?embed=1', '#folders'), '/lm-ui/', '/stats')).toBe('/settings/library#folders')
    expect(embedStartRoute(at('/lm-ui/', '?embed=1&q=ink'), '/lm-ui/', '/stats')).toBe('/?q=ink')
    expect(embedStartRoute(at('/lm-ui/', '?embed=1', '#top'), '/lm-ui/', '/stats')).toBe('/#top')
  })

  it('starts on the first page, whatever is remembered, when a fresh start is asked for', () => {
    expect(embedStartRoute(at('/lm-ui/', '?embed=1&fresh=1'), '/lm-ui/', '/checkpoints?open=a.safetensors')).toBe('/')
    expect(embedStartRoute(at('/lm-ui/stats', '?embed=1&fresh=1'), '/lm-ui/', '/checkpoints')).toBe('/stats')
    for (const search of ['?embed=1&fresh=0', '?embed=1&fresh', '?embed=1&fresh=true']) {
      expect(embedStartRoute(at('/lm-ui/', search), '/lm-ui/', '/checkpoints')).toBe('/checkpoints')
    }
  })

  it('keeps working behind a reverse-proxy prefix', () => {
    expect(embedStartRoute(at('/comfy/lm-ui/recipes', '?embed=1'), '/comfy/lm-ui/', null)).toBe('/recipes')
    expect(embedStartRoute(at('/comfy/lm-ui/', '?embed=1'), '/comfy/lm-ui/', '/downloads')).toBe('/downloads')
  })

  it('falls back to the app root for an address outside the app', () => {
    expect(embedStartRoute(at('/elsewhere/page', '?embed=1'), '/lm-ui/', null)).toBe('/')
    expect(embedStartRoute(at('/lm-ui', '?embed=1'), '/lm-ui/', null)).toBe('/')
  })
})

describe('router', () => {
  beforeEach(() => {
    setBasePathsForTesting({ appBase: 'http://localhost/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
    window.sessionStorage.clear()
  })

  afterEach(() => {
    setEmbeddedForTesting(null)
    setBasePathsForTesting(null)
    window.sessionStorage.clear()
  })

  it('embedded: starts on the remembered page and never touches the history of the tab', async () => {
    window.sessionStorage.setItem(EMBED_ROUTE_KEY, '/checkpoints')
    setEmbeddedForTesting(true)
    const pushState = vi.spyOn(window.history, 'pushState')
    const replaceState = vi.spyOn(window.history, 'replaceState')
    const entries = window.history.length
    const router = createAppRouter()
    // What installing the router in the app does: the first navigation goes to the location of the history.
    await router.push(router.options.history.location)
    expect(router.currentRoute.value.fullPath).toBe('/checkpoints')
    await router.push('/stats')
    await router.push({ path: '/loras', query: { open: 'a/b.safetensors' } })
    expect(pushState).not.toHaveBeenCalled()
    expect(replaceState).not.toHaveBeenCalled()
    expect(window.history.length).toBe(entries)
    pushState.mockRestore()
    replaceState.mockRestore()
  })

  it('embedded: remembers every page for the next time the panel opens', async () => {
    setEmbeddedForTesting(true)
    const router = createAppRouter()
    await router.push('/downloads')
    expect(window.sessionStorage.getItem(EMBED_ROUTE_KEY)).toBe('/downloads')
    await router.push({ path: '/loras', query: { open: 'a/b.safetensors' } })
    expect(window.sessionStorage.getItem(EMBED_ROUTE_KEY)).toBe('/loras?open=a/b.safetensors')
  })

  it('embedded: links still point at the real address of the page', () => {
    setEmbeddedForTesting(true)
    const router = createAppRouter()
    expect(router.resolve('/loras?open=a.safetensors').href).toBe('/lm-ui/loras?open=a.safetensors')
  })

  it('standalone: uses the history of the tab and remembers nothing', async () => {
    setEmbeddedForTesting(false)
    const pushState = vi.spyOn(window.history, 'pushState')
    const router = createAppRouter()
    // The first navigation replaces the entry of the page load; the second one adds an entry.
    await router.push('/stats')
    await router.push('/downloads')
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.getItem(EMBED_ROUTE_KEY)).toBeNull()
    pushState.mockRestore()
    window.history.replaceState(null, '', '/')
  })

  it('does not remember a route that is not a path inside the app', () => {
    rememberEmbedRoute('//evil.example/x')
    expect(window.sessionStorage.getItem(EMBED_ROUTE_KEY)).toBeNull()
  })
})

describe('frame off screen', () => {
  type Report = (entries: Array<{ isIntersecting: boolean }>) => void
  let report: Report
  let observed: Element[]

  beforeEach(() => {
    observed = []
    vi.stubGlobal('IntersectionObserver', class {
      constructor(callback: Report) {
        report = callback
      }
      observe(target: Element) {
        observed.push(target)
      }
    })
    watchEmbedOnScreen()
  })

  afterEach(() => {
    report([{ isIntersecting: true }])
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('watches the page itself against the window around the frame and tells its listeners about every change once', () => {
    expect(observed).toEqual([document.documentElement])
    const changes: boolean[] = []
    const stop = onEmbedScreenChange(() => changes.push(embedOnScreen()))
    expect(embedOnScreen()).toBe(true)
    report([{ isIntersecting: true }])
    report([{ isIntersecting: false }])
    report([{ isIntersecting: false }])
    expect(embedOnScreen()).toBe(false)
    report([{ isIntersecting: false }, { isIntersecting: true }])
    expect(changes).toEqual([false, true])
    stop()
    report([{ isIntersecting: false }])
    expect(changes).toEqual([false, true])
  })

  it('pauses polling until the frame is back, then polls at once', async () => {
    vi.useFakeTimers()
    const task = vi.fn()
    const poller = createPoller(task, 1000)
    poller.start()
    await vi.advanceTimersByTimeAsync(1000)
    expect(task).toHaveBeenCalledTimes(2)
    report([{ isIntersecting: false }])
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).toHaveBeenCalledTimes(2)
    report([{ isIntersecting: true }])
    await vi.advanceTimersByTimeAsync(0)
    expect(task).toHaveBeenCalledTimes(3)
    poller.stop()
  })

  it('a poller that starts off screen waits, and a stopped one no longer listens', async () => {
    vi.useFakeTimers()
    report([{ isIntersecting: false }])
    const task = vi.fn()
    const poller = createPoller(task, 1000)
    poller.start()
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).not.toHaveBeenCalled()
    poller.stop()
    report([{ isIntersecting: true }])
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).not.toHaveBeenCalled()
  })
})

describe('link to a browser tab', () => {
  let wrapper: VueWrapper | null = null
  const originalMatchMedia = window.matchMedia

  beforeEach(() => {
    setBasePathsForTesting({ appBase: 'http://localhost/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
    setFetch(vi.fn(async () => new Response(JSON.stringify({ success: true, queue: [], stats: {}, groups: [], totals: {} }), { status: 200 })))
    window.sessionStorage.clear()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    setFetch(null)
    setEmbeddedForTesting(null)
    setBasePathsForTesting(null)
    window.matchMedia = originalMatchMedia
    window.sessionStorage.clear()
    window.history.replaceState(null, '', '/')
    document.body.innerHTML = ''
  })

  async function mountShell(component: typeof StatusBar | typeof AppRail, embedded: boolean, path: string) {
    setEmbeddedForTesting(embedded)
    const router = createAppRouter()
    await router.push(path)
    wrapper = mount(component, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return router
  }

  it('embedded: the status bar opens the current page, without the embed flag, in a new tab', async () => {
    const router = await mountShell(StatusBar, true, '/checkpoints?open=a.safetensors')
    const link = wrapper!.get('[data-testid="status-open-tab"]')
    expect(link.attributes('href')).toBe('/lm-ui/checkpoints?open=a.safetensors')
    expect(link.attributes('target')).toBe('_blank')
    expect(link.attributes('rel')).toBe('noopener')
    expect(link.text()).toBe('Open in a browser tab')
    await router.push('/stats')
    await flushPromises()
    expect(wrapper!.get('[data-testid="status-open-tab"]').attributes('href')).toBe('/lm-ui/stats')
  })

  it('standalone: the status bar has no such link', async () => {
    await mountShell(StatusBar, false, '/checkpoints')
    expect(wrapper!.find('[data-testid="status-open-tab"]').exists()).toBe(false)
  })

  describe('at phone width, where the status bar is hidden', () => {
    beforeEach(() => {
      window.matchMedia = ((query: string) => ({
        matches: query.includes('max-width: 720px'),
        media: query,
        onchange: null,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
        dispatchEvent: () => false,
      })) as typeof window.matchMedia
    })

    async function openMore() {
      await wrapper!.get('nav button[aria-haspopup="dialog"]').trigger('click')
      await flushPromises()
    }

    it('embedded: the More sheet ends with the link', async () => {
      await mountShell(AppRail, true, '/recipes')
      await openMore()
      const link = document.body.querySelector('[data-testid="more-open-tab"]')
      expect(link?.getAttribute('href')).toBe('/lm-ui/recipes')
      expect(link?.getAttribute('target')).toBe('_blank')
      expect(link?.getAttribute('rel')).toBe('noopener')
      expect(link?.textContent?.trim()).toBe('Open in a browser tab')
    })

    it('standalone: the More sheet has no such link', async () => {
      await mountShell(AppRail, false, '/recipes')
      await openMore()
      expect(document.body.querySelector('[data-testid="more-open-tab"]')).toBeNull()
    })
  })
})
