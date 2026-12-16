<script setup lang="ts">
/**
 * Tag Explorer: find Danbooru tags by describing them. The tag catalog (components/TagCatalogPanel.vue) sits on
 * top; without a catalog the page only offers to build it. The search is debounced with one timer and a newer
 * request aborts the one before it; an empty search lists the most popular tags of the category. Rows can be
 * marked as favourites and selected; the selection keeps its order across searches and Copy writes it as prompt
 * text in the format of the tag autocomplete (read once from `tags/format` when the page opens). Send to ComfyUI
 * adds that same text to a prompt or tag node of the open workflow, for the selection or for one row. A row opens
 * the tag's details (components/TagDrawer.vue).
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
import { TAG_CATEGORIES, TAG_MIN_POSTS, TAG_MIN_POSTS_DEFAULT, TAG_MIN_POSTS_STORAGE_KEY, TAG_SEARCH_DEBOUNCE_MS, TAG_SORTS, groupSlots, tagsApi, type TagCategory, type TagFormatOptions, type TagItem, type TagNotes, type TagSlotGroup, type TagSort } from '@/api/tags'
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

const activeGroup = computed(() => slotGroups.value.find((entry) => entry.group === slot.value.split(':')[0]))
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

/** The groups of the category; without them the group rows stay hidden. */
async function loadSlots(): Promise<void> {
  if (!searchable.value) return
  const wanted = category.value
  try {
    const groups = groupSlots(await tagsApi.slots(wanted))
    if (wanted === category.value) slotGroups.value = groups
  } catch {
    slotGroups.value = []
  }
}
watch([category, searchable], () => void loadSlots(), { immediate: true })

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
    await Promise.all([search(), loadSlots()])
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
                <span class="lm-seg__opt">{{ t(`tags.sort.${value}`) }}</span>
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
            <label class="flex items-center gap-2 text-xs text-muted" :title="t('tags.minPostsHint')">
              {{ t('tags.minPosts') }}
              <select v-model.number="minPosts" class="lm-select min-h-control-sm" data-testid="tag-min-posts">
                <option v-for="value in TAG_MIN_POSTS" :key="value" :value="value">{{ value ? value.toLocaleString() : t('tags.minPosts.any') }}</option>
              </select>
            </label>
          </div>

          <div v-if="slotGroups.length" class="flex flex-col gap-1" role="group" :aria-label="t('tags.group')">
            <div class="flex flex-wrap gap-1">
              <button type="button" class="lm-chip phone:min-h-touch phone:px-3" :class="!slot ? 'lm-chip--active font-medium' : ''" :aria-pressed="!slot" data-testid="tag-group-all" @click="slot = ''">
                {{ t('tags.group.all') }}
              </button>
              <button
                v-for="entry in slotGroups"
                :key="entry.group"
                type="button"
                class="lm-chip phone:min-h-touch phone:px-3"
                :class="activeGroup === entry ? 'lm-chip--active font-medium' : ''"
                :aria-pressed="activeGroup === entry"
                :title="entry.count.toLocaleString()"
                :data-testid="`tag-group-${entry.group}`"
                @click="slot = entry.group"
              >
                {{ entry.label }}
              </button>
            </div>
            <div v-if="activeGroup" class="flex flex-wrap gap-1">
              <button
                type="button"
                class="lm-chip phone:min-h-touch phone:px-3"
                :class="slot === activeGroup.group ? 'lm-chip--active font-medium' : ''"
                :aria-pressed="slot === activeGroup.group"
                :data-testid="`tag-slot-${activeGroup.group}`"
                @click="slot = activeGroup.group"
              >
                {{ t('tags.group.allOf', { name: activeGroup.label.toLowerCase() }) }}
              </button>
              <button
                v-for="entry in activeGroup.slots"
                :key="entry.slot"
                type="button"
                class="lm-chip phone:min-h-touch phone:px-3"
                :class="slot === entry.slot ? 'lm-chip--active font-medium' : ''"
                :aria-pressed="slot === entry.slot"
                :title="entry.count.toLocaleString()"
                :data-testid="`tag-slot-${entry.slot}`"
                @click="slot = entry.slot"
              >
                {{ entry.label }}
              </button>
            </div>
          </div>
        </div>

        <StateBlock v-if="error" kind="error" :message="error" compact @retry="search()" />
        <StateBlock v-else-if="!searched" kind="loading" />
        <StateBlock v-else-if="!items.length" kind="empty" icon="tag" :title="t('tags.emptyTitle')" :message="favorites && !query.trim() ? t('tags.emptyFavorites') : t('tags.emptyMessage')" />
        <template v-else>
          <p v-if="!query.trim() && !favorites" class="lm-hint mt-0">{{ t('tags.popularHint') }}</p>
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
              <button type="button" class="flex min-w-0 flex-1 cursor-pointer flex-col items-start py-1 text-left" :aria-label="t('tags.open', { name: item.name })" @click="opened = item.name">
                <span class="flex max-w-full items-center gap-2">
                  <span class="truncate font-mono text-sm font-medium">{{ item.name }}</span>
                  <AppIcon v-if="item.note" class="flex-none text-muted" name="pencil" :size="12" :label="t('tags.hasNote')" />
                </span>
                <span v-if="item.summary" class="line-clamp-2 text-xs text-muted">{{ item.summary }}</span>
              </button>
              <span class="lm-badge flex-none phone:hidden">{{ item.category }}</span>
              <span class="w-[4.5rem] flex-none text-right text-xs text-muted tabular-nums" :title="t('tags.postsHint', { count: item.postCount.toLocaleString() })">{{ item.postCount.toLocaleString() }}</span>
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
    </template>

    <template v-if="selected.length" #footer>
      <TagSelectionBar :count="selected.length" :hint="formatHint" @send="sendSelected" @copy="copySelected" @clear="selected = []" />
    </template>

    <TagDrawer v-if="opened" :name="opened" :format="format" @close="opened = null" @saved="applyNotes" />
  </PageShell>
</template>
