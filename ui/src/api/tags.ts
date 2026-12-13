/**
 * Tag Explorer: the tag catalog (status, build, removal) and the search over it, with the user's own notes per tag.
 * The catalog is built on this machine from two downloaded datasets; progress of a build comes from
 * `modelSourcesApi.downloadProgress(id)`.
 */

import { request } from './http'

export type TagCatalogState = 'missing' | 'building' | 'ready' | 'outdated'
export type TagBuildStage = 'wiki' | 'taxonomy' | 'building'

export interface TagCatalogSource {
  repo: string
  revision: string
  file: string
  license: string
  url: string
}

export interface TagCatalogStatus {
  state: TagCatalogState
  stage: TagBuildStage | null
  /** Epoch seconds. */
  builtAt: number | null
  buildSeconds: number | null
  tagCount: number
  generalCount: number
  generalDescribed: number
  describedCount: number
  sizeBytes: number
  path: string
  sources: TagCatalogSource[]
}

export const TAG_CATEGORIES = ['general', 'character', 'copyright', 'artist', 'meta', 'all'] as const
export type TagCategory = (typeof TAG_CATEGORIES)[number]
export const TAG_SORTS = ['relevance', 'popular', 'rare'] as const
export type TagSort = (typeof TAG_SORTS)[number]

export interface TagItem {
  name: string
  category: string
  postCount: number
  slot: string | null
  summary: string
  favorite: boolean
  note: string
  /** The user's own search words, comma-separated. */
  aliases: string
}

export interface TagDetail {
  name: string
  category: string
  postCount: number
  slot: string | null
  summary: string
  description: string
  aliases: string[]
  otherNames: string[]
  favorite: boolean
  note: string
  userAliases: string
}

export interface TagNotes {
  name: string
  favorite: boolean
  note: string
  aliases: string
}

export interface TagSearchParams {
  q: string
  category: TagCategory
  sort: TagSort
  favorites: boolean
  /** General tags with fewer posts are left out; 0 shows all. */
  min_posts: number
  offset: number
}

export interface TagFormatOptions {
  spaces: boolean
  escape: boolean
}

export const TAG_PAGE_SIZE = 50
/** The choices of the least post count; a model has rarely seen a tag below a few hundred posts often enough to know it. */
export const TAG_MIN_POSTS = [0, 100, 500, 1000, 5000, 10000] as const
export const TAG_MIN_POSTS_DEFAULT = 100
export const TAG_MIN_POSTS_STORAGE_KEY = 'lm-ui.tags.minPosts'

/** Pause after the last key before the page searches. */
export const TAG_SEARCH_DEBOUNCE_MS = 250

export const tagsApi = {
  status: () => request<TagCatalogStatus>('tag-catalog/status'),
  /** Blocks until the catalog is built; answers 409 `busy` while another build runs. */
  build: (downloadId: string) => request<{ success: boolean; message?: string }>('tag-catalog/build', { method: 'POST', query: { download_id: downloadId }, body: {} }),
  remove: () => request<{ success: boolean; message?: string }>('tag-catalog/remove', { method: 'POST', body: {} }),
  /** Answers 409 `no_catalog` when no catalog is ready. */
  search: ({ favorites, min_posts, ...params }: TagSearchParams, signal?: AbortSignal) =>
    request<{ items: TagItem[]; hasMore: boolean }>('tags/search', { query: { ...params, favorites: favorites ? 1 : undefined, min_posts: min_posts || undefined, limit: TAG_PAGE_SIZE }, signal }),
  detail: async (name: string) => (await request<{ tag: TagDetail }>('tags/detail', { query: { name } })).tag,
  notes: async (body: { name: string; favorite?: boolean; note?: string; aliases?: string }) =>
    (await request<{ notes: TagNotes }>('tags/notes', { method: 'POST', body })).notes,
  format: () => request<TagFormatOptions>('tags/format'),
}
