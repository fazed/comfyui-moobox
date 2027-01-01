import { createMemoryHistory, createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { basePaths } from '@/utils/basePath'
import { embedStartRoute, isEmbedded, readEmbedRoute, rememberEmbedRoute } from '@/utils/embed'
import type { LibraryPrefix } from '@/api/types'
import { LIBRARIES } from '@/config/libraries'
import type { MessageKey } from '@/i18n'

/**
 * Layout kind of a routed page (see ui/README.md "Page layout"):
 * - `content`: centered PageShell container (Downloads, Stats, Settings, ...);
 * - `grid`: full-width library page with its own toolbar and virtualised grid.
 */
export const LAYOUT_KINDS = ['content', 'grid'] as const
export type LayoutKind = (typeof LAYOUT_KINDS)[number]

declare module 'vue-router' {
  interface RouteMeta {
    title?: MessageKey
    layout?: LayoutKind
  }
}

/** A library page route (`/<prefix>`); the gate inside LibraryRoute handles opt-in libraries. */
const libraryRoute = (prefix: LibraryPrefix): RouteRecordRaw => ({
  path: `/${prefix}`,
  name: prefix,
  component: () => import('@/pages/LibraryRoute.vue'),
  props: { prefix },
  meta: { title: LIBRARIES[prefix].title, layout: 'grid' },
})

export const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/loras' },
  libraryRoute('loras'),
  libraryRoute('checkpoints'),
  libraryRoute('embeddings'),
  libraryRoute('other'),
  libraryRoute('workflows'),
  libraryRoute('wildcards'),
  {
    path: '/recipes',
    name: 'recipes',
    component: () => import('@/pages/RecipesPage.vue'),
    meta: { title: 'nav.recipes', layout: 'grid' },
  },
  {
    path: '/stacks',
    name: 'stacks',
    component: () => import('@/pages/StacksPage.vue'),
    meta: { title: 'nav.stacks', layout: 'content' },
  },
  {
    path: '/characters',
    name: 'characters',
    component: () => import('@/pages/CharactersPage.vue'),
    meta: { title: 'nav.characters', layout: 'content' },
  },
  {
    path: '/characters/studio/:id?',
    name: 'studio',
    component: () => import('@/pages/StudioPage.vue'),
    meta: { title: 'studio.title', layout: 'content' },
  },
  {
    path: '/tags',
    name: 'tags',
    component: () => import('@/pages/TagsPage.vue'),
    meta: { title: 'nav.tags', layout: 'content' },
  },
  {
    path: '/search',
    name: 'search',
    component: () => import('@/pages/SearchPage.vue'),
    meta: { title: 'search.title', layout: 'content' },
  },
  {
    path: '/downloads',
    name: 'downloads',
    component: () => import('@/pages/DownloadsPage.vue'),
    meta: { title: 'nav.downloads', layout: 'content' },
  },
  {
    path: '/updates',
    name: 'updates',
    component: () => import('@/pages/UpdatesPage.vue'),
    meta: { title: 'nav.updates', layout: 'content' },
  },
  {
    path: '/settings/:tab?',
    name: 'settings',
    component: () => import('@/pages/SettingsPage.vue'),
    meta: { title: 'nav.settings', layout: 'content' },
  },
  {
    path: '/stats',
    name: 'stats',
    component: () => import('@/pages/StatsPage.vue'),
    meta: { title: 'nav.stats', layout: 'content' },
  },
  {
    path: '/assistant',
    name: 'assistant',
    component: () => import('@/pages/AssistantPage.vue'),
    meta: { title: 'nav.assistant', layout: 'content' },
  },
  {
    path: '/doctor',
    name: 'doctor',
    component: () => import('@/pages/DoctorPage.vue'),
    meta: { title: 'nav.doctor', layout: 'content' },
  },
  { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/pages/NotFoundPage.vue'), meta: { layout: 'content' } },
]

/**
 * The app's router. Inside ComfyUI's MooBox LM panel (embed mode, utils/embed.ts) the history lives in memory, so the
 * Back button of the ComfyUI tab is not filled with the manager's pages, and every page is remembered for the next
 * time the panel opens.
 */
export function createAppRouter() {
  const base = basePaths().appPath
  if (!isEmbedded()) return createRouter({ history: createWebHistory(base), routes })
  const history = createMemoryHistory(base)
  history.replace(embedStartRoute(window.location, base, readEmbedRoute()))
  const router = createRouter({ history, routes })
  router.afterEach((to) => rememberEmbedRoute(to.fullPath))
  return router
}
