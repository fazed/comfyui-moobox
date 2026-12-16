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

/** A taxonomy slot as `group:subgroup` (`pose:expression`) with the number of tags in it. */
export interface TagSlot {
  slot: string
  count: number
}

export interface TagSlotGroup {
  group: string
  label: string
  count: number
  slots: { slot: string; label: string; count: number }[]
}

const capitalized = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1)

/** The slots as groups in the order the catalog gives them; labels are the capitalized taxonomy words. */
export function groupSlots(slots: TagSlot[]): TagSlotGroup[] {
  const groups = new Map<string, TagSlotGroup>()
  for (const { slot, count } of slots) {
    const [group, name] = slot.split(':')
    const entry = groups.get(group) ?? { group, label: capitalized(group), count: 0, slots: [] }
    entry.count += count
    entry.slots.push({ slot, label: capitalized(name), count })
    groups.set(group, entry)
  }
  return [...groups.values()]
}

export interface TagSearchParams {
  q: string
  category: TagCategory
  sort: TagSort
  favorites: boolean
  /** General tags with fewer posts are left out; 0 shows all. */
  min_posts: number
  offset: number
  /** A taxonomy group (`clothing`) or one slot (`clothing:headwear`); empty or left out shows all. */
  slot?: string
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
  search: ({ favorites, min_posts, slot, ...params }: TagSearchParams, signal?: AbortSignal) =>
    request<{ items: TagItem[]; hasMore: boolean }>('tags/search', { query: { ...params, favorites: favorites ? 1 : undefined, min_posts: min_posts || undefined, slot: slot || undefined, limit: TAG_PAGE_SIZE }, signal }),
  /** The slots with tags in a category; answers 409 `no_catalog` when no catalog is ready. */
  slots: async (category: TagCategory) => (await request<{ slots: TagSlot[] }>('tags/slots', { query: { category } })).slots,
  detail: async (name: string) => (await request<{ tag: TagDetail }>('tags/detail', { query: { name } })).tag,
  notes: async (body: { name: string; favorite?: boolean; note?: string; aliases?: string }) =>
    (await request<{ notes: TagNotes }>('tags/notes', { method: 'POST', body })).notes,
  format: () => request<TagFormatOptions>('tags/format'),
}
