<script setup lang="ts">
/**
 * Tag Explorer: find Danbooru tags by describing them. The tag catalog (components/TagCatalogPanel.vue) sits on
 * top; without a catalog the page only offers to build it. The search is debounced with one timer and a newer
 * request aborts the one before it; an empty search lists the most popular tags of the category. Rows can be
 * marked as favourites and selected; the selection keeps its order across searches and Copy writes it as prompt
 * text in the format of the tag autocomplete (read once from `tags/format` when the page opens). Send to ComfyUI
 * adds that same text to a prompt or tag node of the open workflow, for the selection or for one row. A row opens
 * the tag's details (components/TagDrawer.vue).
 *
 * General tags are divided into taxonomy groups (Clothing > Headwear). The groups are the list beside the results,
 * with the number of tags the current search finds in each, and every row names its group; that name limits the
 * list to the group. Below the `tablet` width the list folds into a button above the results.
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useLocalStorage } from '@vueuse/core'
import AppIcon from '@/components/AppIcon.vue'
import PageShell from '@/components/PageShell.vue'
import StateBlock from '@/components/StateBlock.vue'
import TagCatalogPanel from '@/components/TagCatalogPanel.vue'
import TagDrawer from '@/components/TagDrawer.vue'
import TagSelectionBar from '@/components/TagSelectionBar.vue'
import { errorCode } from '@/api/stacks'
import { TAG_CATEGORIES, TAG_MIN_POSTS, TAG_MIN_POSTS_DEFAULT, TAG_MIN_POSTS_STORAGE_KEY, TAG_SEARCH_DEBOUNCE_MS, TAG_SLOT_UNSORTED, TAG_SORTS, groupSlots, tagsApi, type TagCategory, type TagFormatOptions, type TagItem, type TagNotes, type TagSlotGroup, type TagSort } from '@/api/tags'
import { copyText, useToasts } from '@/composables/useFeedback'
import { useRefreshHandler } from '@/composables/useRefresh'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { useTagCatalog } from '@/composables/useTagCatalog'
import { formatTag, formatTags } from '@/utils/tagFormat'
import { t } from '@/i18n'

const toasts = useToasts()
const { sendTags } = useSendToWorkflow()
const catalog = useTagCatalog()
const { status } = catalog

const query = ref('')
const category = ref<TagCategory>('general')
const sort = ref<TagSort>('relevance')
/** A taxonomy group or slot (`clothing`, `clothing:headwear`) the list is limited to; empty shows all. */
const slot = ref('')
const slotGroups = ref<TagSlotGroup[]>([])
/** The tags the search finds over all groups, and the most a search with words lists. */
const slotTotal = ref(0)
const slotLimit = ref<number | null>(null)
/** Below the `tablet` width the group list is folded away until its button opens it. */
const groupsOpen = ref(false)
const favorites = ref(false)
/** Kept between visits; general tags with fewer posts stay out of the list. */
const minPosts = useLocalStorage<number>(TAG_MIN_POSTS_STORAGE_KEY, TAG_MIN_POSTS_DEFAULT)
const items = shallowRef<TagItem[]>([])
const hasMore = ref(false)
const loading = ref(false)
const searched = ref(false)
const error = ref<string | null>(null)
/** Selected tag names in the order they were picked, which is the order Copy writes. */
const selected = ref<string[]>([])
const opened = ref<string | null>(null)
const format = ref<TagFormatOptions>({ spaces: true, escape: true })

/** Only general tags have a group; the other categories each fall into one slot of their own. */
const grouped = computed(() => (category.value === 'general' || category.value === 'all') && slotGroups.value.length > 0)
const activeGroup = computed(() => slotGroups.value.find((entry) => entry.group === slot.value.split(':')[0]))
const activeSlot = computed(() => activeGroup.value?.slots.find((entry) => entry.slot === slot.value))
const slotName = computed(() => (activeSlot.value ? `${activeGroup.value!.label} · ${activeSlot.value.label}` : (activeGroup.value?.label ?? '')))
const filtered = computed(() => Boolean(query.value.trim() || slot.value || favorites.value || category.value !== 'general'))
const listHint = computed(() => {
  const text = query.value.trim()
  const name = slotName.value
  if (favorites.value) return name ? t('tags.favoritesIn', { name }) : t('tags.favoritesHint')
  if (text) return name ? t('tags.matchesIn', { query: text, name }) : t('tags.matches', { query: text })
  return name ? t('tags.popularIn', { name }) : t('tags.popularHint')
})
const searchable = computed(() => catalog.busy.value !== 'build' && (status.value?.state === 'ready' || status.value?.state === 'outdated'))
const formatHint = computed(() =>
  t('tags.formatHint', {
    spaces: t(format.value.spaces ? 'tags.format.spaces' : 'tags.format.underscores'),
    brackets: t(format.value.escape ? 'tags.format.escaped' : 'tags.format.plain'),
  }),
)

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
  if (!searchable.value) return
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
      catalog.markMissing()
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
// `searchable` turns true when the status arrives and again after a build: both start the list over.
watch(category, () => {
  slot.value = ''
})
watch([category, sort, favorites, minPosts, slot, searchable], () => void search())

let slotsFor = ''

/** The groups with the counts of the current search; the chosen group does not change them, so it asks nothing. */
async function loadSlots(force = false): Promise<void> {
  if (!searchable.value) return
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

/** A group with slots stays open below the `tablet` width so one of them can be picked next. */
function pickSlot(value: string): void {
  slot.value = value
  const group = slotGroups.value.find((entry) => entry.group === value)
  if (!group || group.slots.length < 2) groupsOpen.value = false
}

/** The group a row names: general tags only, and not the tags the taxonomy left unsorted. */
const rowGroup = (item: TagItem): string | null => (item.category === 'general' && item.slot !== TAG_SLOT_UNSORTED && item.slot !== slot.value ? item.slotLabel : null)

function resetFilters(): void {
  query.value = ''
  favorites.value = false
  category.value = 'general'
  slot.value = ''
}

function toggleSelected(name: string): void {
  selected.value = selected.value.includes(name) ? selected.value.filter((item) => item !== name) : [...selected.value, name]
}

async function copySelected(): Promise<void> {
  if (await copyText(formatTags(selected.value, format.value))) toasts.brief(t('tags.copied', { count: selected.value.length }))
  else toasts.error(t('common.copyFailed'))
}

const sendSelected = () => sendTags(formatTags(selected.value, format.value), selected.value.length === 1 ? selected.value[0] : t('tags.send.count', { count: selected.value.length }))

function applyNotes(notes: TagNotes): void {
  items.value = items.value.map((item) => (item.name === notes.name ? { ...item, favorite: notes.favorite, note: notes.note, aliases: notes.aliases } : item))
}

async function toggleFavorite(item: TagItem): Promise<void> {
  try {
    applyNotes(await tagsApi.notes({ name: item.name, favorite: !item.favorite }))
  } catch (err) {
    toasts.error(t('tags.favoriteFailed', { error: (err as Error).message }))
  }
}

useRefreshHandler({
  run: async () => {
    await catalog.load()
    await Promise.all([search(), loadSlots(true)])
    const failed = catalog.error.value ?? error.value
    if (failed) throw new Error(failed)
  },
})

onMounted(() => {
  void catalog.load()
  void tagsApi
    .format()
    .then(({ spaces, escape }) => (format.value = { spaces, escape }))
    .catch(() => undefined)
})
onBeforeUnmount(cancelPending)
</script>

<template>
  <PageShell :title="t('nav.tags')">
    <template #description>{{ t('tags.description') }}</template>

    <StateBlock v-if="!status && catalog.error.value" kind="error" :message="t('tagCatalog.loadFailed', { error: catalog.error.value })" @retry="catalog.load()" />
    <StateBlock v-else-if="!status" kind="loading" />
    <template v-else>
      <TagCatalogPanel :status="status" :busy="catalog.busy.value" :progress="catalog.progress.value" @build="catalog.build()" @remove="catalog.remove()" />

      <template v-if="searchable">
        <div class="flex flex-col gap-3">
          <div class="relative" role="search">
            <AppIcon name="search" :size="16" class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
            <input
              v-model="query"
              type="search"
              class="lm-input pr-[2.25rem] pl-[2.25rem] phone:min-h-touch"
              autocomplete="off"
              spellcheck="false"
              :aria-label="t('tags.search')"
              :placeholder="t('tags.searchPlaceholder')"
              aria-controls="tag-results"
              data-testid="tag-search"
            />
            <button
              v-if="query"
              type="button"
              class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm absolute top-1/2 right-1 -translate-y-1/2"
              :aria-label="t('tags.searchClear')"
              :title="t('tags.searchClear')"
              @click="query = ''"
            >
              <AppIcon name="close" :size="14" />
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div class="flex flex-wrap gap-1" role="group" :aria-label="t('tags.category')">
              <button
                v-for="value in TAG_CATEGORIES"
                :key="value"
                type="button"
                class="lm-chip phone:min-h-touch phone:px-3"
                :class="category === value ? 'lm-chip--active font-medium' : ''"
                :aria-pressed="category === value"
                :data-testid="`tag-category-${value}`"
                @click="category = value"
              >
                {{ t(`tags.category.${value}`) }}
              </button>
            </div>
            <div class="lm-seg lm-seg--sm" role="radiogroup" :aria-label="t('tags.sort')">
              <label v-for="value in TAG_SORTS" :key="value">
                <input v-model="sort" type="radio" class="peer sr-only" name="tag-sort" :value="value" :data-testid="`tag-sort-${value}`" />
                <span class="lm-seg__opt whitespace-nowrap">{{ t(`tags.sort.${value}`) }}</span>
              </label>
            </div>
            <button
              type="button"
              class="lm-chip phone:min-h-touch phone:px-3"
              :class="favorites ? 'lm-chip--active font-medium' : ''"
              :aria-pressed="favorites"
              data-testid="tag-favorites"
              @click="favorites = !favorites"
            >
              <AppIcon name="star" :size="12" :filled="favorites" />{{ t('tags.favorites') }}
            </button>
            <label class="flex items-center gap-2 text-xs whitespace-nowrap text-muted" :title="t('tags.minPostsHint')">
              {{ t('tags.minPosts') }}
              <select v-model.number="minPosts" class="lm-select min-h-control-sm" data-testid="tag-min-posts">
                <option v-for="value in TAG_MIN_POSTS" :key="value" :value="value">{{ value ? value.toLocaleString() : t('tags.minPosts.any') }}</option>
              </select>
            </label>
          </div>
        </div>

        <div class="grid items-start gap-5 narrow:gap-4 tablet:grid-cols-1" :class="grouped ? 'grid-cols-[minmax(12rem,15rem)_minmax(0,1fr)]' : 'grid-cols-1'">
          <nav v-if="grouped" class="lm-panel sticky top-0 flex max-h-[calc(100dvh-2rem)] flex-col overflow-y-auto p-2 tablet:static tablet:max-h-none" :aria-label="t('tags.groups')" data-testid="tag-groups">
            <h2 class="lm-overline px-2 py-1 tablet:hidden">{{ t('tags.groups') }}</h2>
            <button
              type="button"
              class="lm-row hidden w-full cursor-pointer items-center gap-2 px-2 py-1 text-left text-sm tablet:flex phone:min-h-touch"
              :aria-expanded="groupsOpen"
              aria-controls="tag-group-list"
              data-testid="tag-groups-toggle"
              @click="groupsOpen = !groupsOpen"
            >
              <AppIcon name="filter" :size="14" class="flex-none text-muted" />
              <span class="min-w-0 flex-1 truncate font-medium">{{ t('tags.group.choose', { name: slotName || t('tags.group.all') }) }}</span>
              <AppIcon :name="groupsOpen ? 'chevronDown' : 'chevronRight'" :size="14" class="flex-none text-muted" />
            </button>
            <ul id="tag-group-list" class="flex flex-col gap-px" :class="groupsOpen ? '' : 'tablet:hidden'">
              <li>
                <button type="button" class="lm-row flex w-full cursor-pointer items-center gap-2 px-2 py-1 text-left text-sm phone:min-h-touch" :class="!slot ? 'is-selected' : ''" :aria-current="!slot" data-testid="tag-group-all" @click="pickSlot('')">
                  <span class="min-w-0 flex-1 truncate pl-[1.375rem]">{{ t('tags.group.all') }}</span>
                  <span class="flex-none text-xs tabular-nums opacity-70">{{ counted(slotTotal) }}</span>
                </button>
              </li>
              <li v-for="entry in slotGroups" :key="entry.group">
                <button
                  type="button"
                  class="lm-row flex w-full cursor-pointer items-center gap-2 px-2 py-1 text-left text-sm phone:min-h-touch"
                  :class="[slot === entry.group ? 'is-selected' : activeGroup === entry ? 'font-medium' : '', entry.count ? '' : 'text-muted']"
                  :aria-current="slot === entry.group"
                  :aria-expanded="entry.slots.length > 1 ? activeGroup === entry : undefined"
                  :title="t('tags.group.examples', { tags: entry.slots.map((child) => child.examples[0]).join(', ') })"
                  :data-testid="`tag-group-${entry.group}`"
                  @click="pickSlot(entry.group)"
                >
                  <AppIcon v-if="entry.slots.length > 1" :name="activeGroup === entry ? 'chevronDown' : 'chevronRight'" :size="14" class="flex-none opacity-70" />
                  <span class="min-w-0 flex-1 truncate" :class="entry.slots.length > 1 ? '' : 'pl-[1.375rem]'">{{ entry.label }}</span>
                  <span class="flex-none text-xs tabular-nums opacity-70">{{ counted(entry.count) }}</span>
                </button>
                <ul v-if="activeGroup === entry && entry.slots.length > 1" class="flex flex-col gap-px">
                  <li v-for="child in entry.slots" :key="child.slot">
                    <button
                      type="button"
                      class="lm-row flex w-full cursor-pointer items-start gap-2 py-1 pr-2 pl-[1.875rem] text-left text-sm phone:min-h-touch"
                      :class="[slot === child.slot ? 'is-selected' : '', child.count ? '' : 'text-muted']"
                      :aria-current="slot === child.slot"
                      :data-testid="`tag-slot-${child.slot}`"
                      @click="pickSlot(child.slot)"
                    >
                      <span class="flex min-w-0 flex-1 flex-col">
                        <span class="truncate">{{ child.label }}</span>
                        <span class="truncate font-mono text-[0.6875rem] opacity-70">{{ child.examples.join(', ') }}</span>
                      </span>
                      <span class="flex-none text-xs tabular-nums opacity-70">{{ counted(child.count) }}</span>
                    </button>
                  </li>
                </ul>
              </li>
            </ul>
          </nav>

          <div class="flex min-w-0 flex-col gap-3">
            <StateBlock v-if="error" kind="error" :message="error" compact @retry="search()" />
            <StateBlock v-else-if="!searched" kind="loading" />
            <template v-else>
              <div class="flex flex-wrap items-center gap-2">
                <p class="lm-hint mt-0 min-w-0 flex-1 phone:basis-full" data-testid="tag-list-hint">{{ listHint }}</p>
                <button v-if="slotName" type="button" class="lm-chip lm-chip--active phone:min-h-touch phone:px-3" :aria-label="t('tags.group.remove', { name: slotName })" :title="t('tags.group.remove', { name: slotName })" data-testid="tag-group-clear" @click="slot = ''">
                  {{ slotName }}<AppIcon name="close" :size="12" />
                </button>
                <button v-if="filtered" type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="tag-reset" @click="resetFilters">{{ t('tags.reset') }}</button>
              </div>
              <StateBlock v-if="!items.length" kind="empty" icon="tag" :title="t('tags.emptyTitle')" :message="slotName ? t('tags.emptyGroup', { name: slotName }) : favorites && !query.trim() ? t('tags.emptyFavorites') : t('tags.emptyMessage')">
                <button v-if="slotName" type="button" class="lm-btn phone:min-h-touch" data-testid="tag-all-groups" @click="slot = ''">{{ t('tags.searchAllGroups') }}</button>
              </StateBlock>
              <template v-else>
                <ul id="tag-results" class="flex flex-col" :aria-label="t('tags.results')" :aria-busy="loading" data-testid="tag-results">
                  <li
                    v-for="item in items"
                    :key="item.name"
                    class="lm-row flex items-center gap-2 px-2 py-1 hover:bg-sunken"
                    :class="selected.includes(item.name) ? 'bg-accent-soft' : ''"
                    data-testid="tag-row"
                  >
                    <input
                      type="checkbox"
                      class="size-[1rem] flex-none cursor-pointer accent-accent phone:size-[1.25rem]"
                      :checked="selected.includes(item.name)"
                      :aria-label="t('tags.select', { name: item.name })"
                      @change="toggleSelected(item.name)"
                    />
                    <div class="flex min-w-0 flex-1 flex-col items-start py-1">
                      <span class="flex max-w-full flex-wrap items-center gap-x-2 gap-y-1">
                        <button type="button" class="max-w-full min-w-0 cursor-pointer truncate font-mono text-sm font-medium" :aria-label="t('tags.open', { name: item.name })" data-testid="tag-open" @click="opened = item.name">{{ item.name }}</button>
                        <AppIcon v-if="item.note" class="flex-none text-muted" name="pencil" :size="12" :label="t('tags.hasNote')" />
                        <button v-if="rowGroup(item)" type="button" class="lm-badge max-w-full min-w-0 cursor-pointer truncate hover:text-fg" :title="t('tags.group.only', { name: rowGroup(item)! })" data-testid="tag-row-group" @click="pickSlot(item.slot!)">
                          {{ rowGroup(item) }}
                        </button>
                        <span v-else-if="item.category !== 'general'" class="lm-badge flex-none">{{ item.category }}</span>
                      </span>
                      <!-- The summary opens the details for the mouse; the name above is the button for the keyboard. -->
                      <p v-if="item.summary" class="line-clamp-2 cursor-pointer text-xs text-muted" @click="opened = item.name">{{ item.summary }}</p>
                    </div>
                    <span class="w-[4.5rem] flex-none text-right text-xs text-muted tabular-nums phone:hidden" :title="t('tags.postsHint', { count: item.postCount.toLocaleString() })">{{ item.postCount.toLocaleString() }}</span>
                    <button
                      type="button"
                      class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch"
                      :aria-label="t('tags.sendOne', { name: item.name })"
                      :title="t('tags.sendOne', { name: item.name })"
                      data-testid="tag-send-row"
                      @click="sendTags(formatTag(item.name, format), item.name)"
                    >
                      <AppIcon name="send" :size="14" />
                    </button>
                    <button
                      type="button"
                      class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch"
                      :class="item.favorite ? 'text-accent' : ''"
                      :aria-pressed="item.favorite"
                      :aria-label="t(item.favorite ? 'tags.favoriteRemove' : 'tags.favoriteAdd', { name: item.name })"
                      data-testid="tag-favorite"
                      @click="toggleFavorite(item)"
                    >
                      <AppIcon name="star" :size="14" :filled="item.favorite" />
                    </button>
                  </li>
                </ul>
                <button v-if="hasMore" type="button" class="lm-btn self-center phone:min-h-touch" :disabled="loading" data-testid="tag-more" @click="search(true)">{{ t('tags.loadMore') }}</button>
              </template>
            </template>
          </div>
        </div>
      </template>
    </template>

    <template v-if="selected.length" #footer>
      <TagSelectionBar :count="selected.length" :hint="formatHint" @send="sendSelected" @copy="copySelected" @clear="selected = []" />
    </template>

    <TagDrawer v-if="opened" :name="opened" :format="format" @close="opened = null" @saved="applyNotes" />
  </PageShell>
</template>
