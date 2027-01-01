/**
 * The search over the tag catalog, for the Tags page and the tag picker: its filters, the pages of the list and the
 * taxonomy groups with their counts. Typing is debounced with one timer and a newer request aborts the one before it.
 */

import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useLocalStorage } from '@vueuse/core'
import { errorCode } from '@/api/stacks'
import { TAG_MIN_POSTS_DEFAULT, TAG_MIN_POSTS_STORAGE_KEY, TAG_SEARCH_DEBOUNCE_MS, TAG_SLOT_UNSORTED, groupSlots, tagsApi, type TagCategory, type TagItem, type TagSlotGroup, type TagSort } from '@/api/tags'
import { t } from '@/i18n'

interface TagSearchOptions {
  category: TagCategory
  /** The group or slot the list starts with. */
  slot?: string
  /** Nothing is asked while this is false; the list starts over when it turns true. */
  searchable: () => boolean
  /** The manager answered that there is no catalog. */
  onNoCatalog: () => void
}

export function useTagSearch(options: TagSearchOptions) {
  const query = ref('')
  const category = ref<TagCategory>(options.category)
  const sort = ref<TagSort>('relevance')
  /** A taxonomy group or slot (`clothing`, `clothing:headwear`) the list is limited to; empty shows all. */
  const slot = ref(options.slot ?? '')
  const slotGroups = ref<TagSlotGroup[]>([])
  /** The tags the search finds over all groups, and the most a search with words lists. */
  const slotTotal = ref(0)
  const slotLimit = ref<number | null>(null)
  const favorites = ref(false)
  /** Kept between visits; general tags with fewer posts stay out of the list. */
  const minPosts = useLocalStorage<number>(TAG_MIN_POSTS_STORAGE_KEY, TAG_MIN_POSTS_DEFAULT)
  const items = shallowRef<TagItem[]>([])
  const hasMore = ref(false)
  const loading = ref(false)
  const searched = ref(false)
  const error = ref<string | null>(null)

  const activeGroup = computed(() => slotGroups.value.find((entry) => entry.group === slot.value.split(':')[0]))
  const activeSlot = computed(() => activeGroup.value?.slots.find((entry) => entry.slot === slot.value))
  const slotName = computed(() => (activeSlot.value ? `${activeGroup.value!.label} · ${activeSlot.value.label}` : (activeGroup.value?.label ?? '')))

  let timer: ReturnType<typeof setTimeout> | null = null
  let controller: AbortController | null = null

  function cancelPending(): void {
    if (timer) clearTimeout(timer)
    timer = null
    controller?.abort()
    controller = null
    loading.value = false
  }

  /** `more` appends the next page; otherwise the list starts over. */
  async function search(more = false): Promise<void> {
    cancelPending()
    if (!options.searchable()) return
    const request = (controller = new AbortController())
    loading.value = true
    if (!more) void loadSlots()
    try {
      const offset = more ? items.value.length : 0
      const page = await tagsApi.search({ q: query.value.trim(), category: category.value, slot: slot.value, sort: sort.value, favorites: favorites.value, min_posts: minPosts.value, offset }, request.signal)
      items.value = more ? [...items.value, ...page.items] : page.items
      hasMore.value = page.hasMore
      error.value = null
      searched.value = true
    } catch (err) {
      if (request.signal.aborted) return
      if (errorCode(err) === 'no_catalog') {
        items.value = []
        options.onNoCatalog()
      } else {
        error.value = t('tags.searchFailed', { error: (err as Error).message })
      }
    } finally {
      if (controller === request) cancelPending()
    }
  }

  watch(query, () => {
    cancelPending()
    timer = setTimeout(() => void search(), TAG_SEARCH_DEBOUNCE_MS)
  })
  watch(category, () => {
    slot.value = ''
  })
  watch([category, sort, favorites, minPosts, slot, options.searchable], () => void search())

  let slotsFor = ''

  /** The groups with the counts of the current search; the chosen group does not change them, so it asks nothing. */
  async function loadSlots(force = false): Promise<void> {
    if (!options.searchable()) return
    const params = { q: query.value.trim(), category: category.value, favorites: favorites.value, min_posts: minPosts.value }
    const wanted = JSON.stringify(params)
    if (wanted === slotsFor && !force) return
    slotsFor = wanted
    try {
      const answer = await tagsApi.slots(params)
      if (wanted !== slotsFor) return
      slotGroups.value = groupSlots(answer.slots, answer.limit)
      slotTotal.value = answer.total
      slotLimit.value = answer.limit
    } catch {
      if (wanted === slotsFor) slotGroups.value = []
    }
  }

  const counted = (count: number): string => (slotLimit.value && count >= slotLimit.value ? `${slotLimit.value.toLocaleString()}+` : count.toLocaleString())

  /** The group a row names: general tags only, and not the tags the taxonomy left unsorted. */
  const rowGroup = (item: TagItem): string | null => (item.category === 'general' && item.slot !== TAG_SLOT_UNSORTED && item.slot !== slot.value ? item.slotLabel : null)

  onScopeDispose(cancelPending)

  return { query, category, sort, slot, slotGroups, slotTotal, favorites, minPosts, items, hasMore, loading, searched, error, activeGroup, slotName, search, loadSlots, counted, rowGroup }
}
