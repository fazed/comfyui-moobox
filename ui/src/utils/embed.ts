/**
 * Embed mode: the app runs in the iframe of the MooBox LM panel or overlay inside ComfyUI (`web/embed.js`), which
 * loads it with `?embed=1`.
 *
 * An iframe that navigates adds entries to the history of the tab around it, so the Back button of the ComfyUI tab
 * would walk through the manager's pages. In embed mode the router therefore keeps its history in memory. The last
 * page is kept in sessionStorage (one per browser tab) and opened again by a frame that is new; the address of the
 * frame itself never changes. A frame with `fresh=1` in its address starts on the first page instead.
 *
 * ComfyUI keeps the frame of a closed panel off screen until the panel opens again, when its setting says so. The app
 * then stays as it was left and only stops its refreshing (`embedOnScreen`, used by `usePolling`).
 */

export const EMBED_PARAM = 'embed'
export const EMBED_FRESH_PARAM = 'fresh'
export const EMBED_ROUTE_KEY = 'lm-ui.embed.route'
const ROUTE_LIMIT = 2000

/** True for a page that was asked to embed (`?embed=1`) and really sits in a frame. */
export function isEmbedPage(search: string, framed: boolean): boolean {
  return framed && new URLSearchParams(search).get(EMBED_PARAM) === '1'
}

let cached: boolean | null = null

export function isEmbedded(): boolean {
  if (cached === null) {
    try {
      cached = isEmbedPage(window.location.search, window.parent !== window)
    } catch {
      cached = false
    }
  }
  return cached
}

/** Test hook. */
export function setEmbeddedForTesting(value: boolean | null): void {
  cached = value
}

/** A remembered route is used only when it is a path inside the app. */
export function validRoute(value: unknown): value is string {
  return typeof value === 'string' && value.length <= ROUTE_LIMIT && value.startsWith('/') && !value.startsWith('//') && !value.includes('\\')
}

/**
 * The route the embedded app starts on: the one in the frame's address (without the embed flags), or, when that is the
 * app root and no fresh start is asked for, the page that was open when the panel was closed.
 */
export function embedStartRoute(location: { pathname: string; search: string; hash: string }, appPath: string, remembered: string | null): string {
  const root = appPath.replace(/\/+$/, '')
  const path = location.pathname.startsWith(`${root}/`) ? location.pathname.slice(root.length) : '/'
  const query = new URLSearchParams(location.search)
  query.delete(EMBED_PARAM)
  const fresh = query.get(EMBED_FRESH_PARAM) === '1'
  query.delete(EMBED_FRESH_PARAM)
  const search = query.toString()
  if (path === '/' && !search && !location.hash && !fresh && validRoute(remembered)) return remembered
  return `${path}${search ? `?${search}` : ''}${location.hash}`
}

export function readEmbedRoute(): string | null {
  try {
    return window.sessionStorage.getItem(EMBED_ROUTE_KEY)
  } catch {
    return null
  }
}

export function rememberEmbedRoute(fullPath: string): void {
  if (!validRoute(fullPath)) return
  try {
    window.sessionStorage.setItem(EMBED_ROUTE_KEY, fullPath)
  } catch {
    /* storage unavailable: the panel opens on the first page again */
  }
}

let onScreen = true
const screenListeners = new Set<() => void>()

/** False while the frame of the embedded app is parked off screen; always true outside embed mode. */
export function embedOnScreen(): boolean {
  return onScreen
}

/** Calls `listener` whenever `embedOnScreen` changes; returns what stops that. */
export function onEmbedScreenChange(listener: () => void): () => void {
  screenListeners.add(listener)
  return () => void screenListeners.delete(listener)
}

/**
 * Follows whether the frame is on screen, for as long as the page lives. An observer without a root tests against
 * the window of the ComfyUI tab, so it sees the frame leave and come back.
 */
export function watchEmbedOnScreen(): void {
  new IntersectionObserver((entries) => {
    const shown = entries[entries.length - 1].isIntersecting
    if (shown === onScreen) return
    onScreen = shown
    for (const listener of [...screenListeners]) listener()
  }).observe(document.documentElement)
}
