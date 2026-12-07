<script setup lang="ts">
/**
 * The stack list of the Preset Stacks page, made for many stacks: a filter box (every typed word must be in the name
 * or in a tag), a sort choice that is remembered, switches to the pinned stacks and to the stacks with missing LoRAs,
 * a tag filter that opens on demand (a stack must carry every chosen tag), and one compact row per stack with up to
 * three previews of its first LoRAs, its number of LoRAs, the day of its last edit, a warning count and its pin.
 * Pinned stacks come first in every order.
 *
 * Previews follow the library's settings: a LoRA the SFW switch hides shows no preview, a mature one is blurred.
 *
 * Keyboard: the list is one Tab stop; Up / Down / Home / End move through the rows, Enter opens one. In the filter box
 * Down goes to the rows, Enter opens the first match and Escape clears the text. The pin of a row is a pointer
 * shortcut; with the keyboard a stack is pinned in its editor. Rows off screen are skipped by the browser when it lays
 * out and paints (content-visibility), so hundreds of rows stay cheap without a virtual list.
 */
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import SearchThumb from './SearchThumb.vue'
import type { StackSummary } from '@/api/stacks'
import { useAppSettings } from '@/composables/useAppSettings'
import { formatDate } from '@/utils/format'
import { MATURE_LEVEL } from '@/utils/mature'
import { listStacks, STACK_SORT_KEY, STACK_SORTS, stackTags, type StackSort } from '@/utils/stacks'
import { readStorage, writeStorage } from '@/utils/storage'
import { t } from '@/i18n'

const props = defineProps<{ stacks: StackSummary[]; currentId: string | null }>()
const emit = defineEmits<{ open: [id: string]; pin: [id: string] }>()

const { settings } = useAppSettings()
const saved = readStorage(STACK_SORT_KEY) as StackSort
const query = ref('')
const sort = ref<StackSort>(STACK_SORTS.includes(saved) ? saved : 'name')
const onlyMissing = ref(false)
const onlyPinned = ref(false)
const tags = ref<string[]>([])
const tagsOpen = ref(false)
/** The row that had the keyboard focus last; it stays the Tab stop of the list. */
const focused = ref<string | null>(null)
const rows = ref<HTMLElement | null>(null)

const shown = computed(() => listStacks(props.stacks, sort.value, { query: query.value, onlyMissing: onlyMissing.value, onlyPinned: onlyPinned.value, tags: tags.value }))
const allTags = computed(() => stackTags(props.stacks))
const anyMissing = computed(() => props.stacks.some((stack) => stack.missing > 0))
const anyPinned = computed(() => props.stacks.some((stack) => stack.pinned))
const filtered = computed(() => shown.value.length !== props.stacks.length)
const tabStop = computed(() => {
  const has = (id: string | null) => !!id && shown.value.some((stack) => stack.id === id)
  return has(focused.value) ? focused.value : has(props.currentId) ? props.currentId : (shown.value[0]?.id ?? null)
})

watch(sort, (value) => writeStorage(STACK_SORT_KEY, value))
watch(anyMissing, (any) => (onlyMissing.value &&= any))
watch(anyPinned, (any) => (onlyPinned.value &&= any))
// A tag that no stack carries any more (removed, renamed) leaves the filter.
watch(allTags, (all) => {
  const kept = tags.value.filter((tag) => all.some((entry) => entry.tag.toLowerCase() === tag.toLowerCase()))
  if (kept.length !== tags.value.length) tags.value = kept
})
watch(
  () => props.currentId,
  async (id) => {
    await nextTick()
    if (id) rows.value?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' })
  },
  { immediate: true },
)

/** The previews a row may show: none of a LoRA the SFW switch hides. */
function thumbs(stack: StackSummary) {
  const sfwOnly = settings.value?.show_only_sfw === true
  return stack.previews.filter((preview) => !sfwOnly || preview.nsfw < MATURE_LEVEL).map((preview) => ({ thumb: preview.url, nsfwLevel: preview.nsfw_level }))
}

function rowLabel(stack: StackSummary): string {
  const label = stack.missing ? t('stacks.rowMissing', { name: stack.name, count: stack.count, missing: stack.missing }) : t('stacks.rowLabel', { name: stack.name, count: stack.count })
  return stack.pinned ? `${label}, ${t('stacks.pinned')}` : label
}

function toggleTag(tag: string): void {
  tags.value = tags.value.includes(tag) ? tags.value.filter((own) => own !== tag) : [...tags.value, tag]
}

function buttons(): HTMLElement[] {
  return [...(rows.value?.querySelectorAll<HTMLElement>('[data-stack-row]') ?? [])]
}

function onRowKey(event: KeyboardEvent): void {
  const list = buttons()
  const at = list.indexOf(event.target as HTMLElement)
  const to = event.key === 'ArrowDown' ? at + 1 : event.key === 'ArrowUp' ? at - 1 : event.key === 'Home' ? 0 : event.key === 'End' ? list.length - 1 : null
  if (to === null || at < 0) return
  event.preventDefault()
  ;(to < 0 ? document.getElementById('stack-filter') : list[Math.min(to, list.length - 1)])?.focus()
}

function onFilterKey(event: KeyboardEvent): void {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    ;(buttons().find((button) => button.tabIndex === 0) ?? buttons()[0])?.focus()
  } else if (event.key === 'Enter') {
    if (shown.value.length) emit('open', shown.value[0].id)
  } else if (event.key === 'Escape' && query.value) {
    event.stopPropagation()
    query.value = ''
  }
}

function clear(): void {
  query.value = ''
  onlyMissing.value = onlyPinned.value = false
  tags.value = []
  document.getElementById('stack-filter')?.focus()
}

const toggle = 'lm-btn lm-btn--sm lm-btn--icon flex-none phone:min-h-touch phone:min-w-touch'
</script>

<template>
  <nav :aria-label="t('stacks.list')" class="lm-panel flex min-h-0 flex-col" data-testid="stack-list">
    <div class="flex flex-col gap-2 hairline-b border-border p-2">
      <div class="relative">
        <AppIcon name="search" :size="16" class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
        <input
          id="stack-filter"
          v-model="query"
          type="text"
          class="lm-input pr-[2.25rem] pl-[2.25rem] phone:min-h-touch"
          autocomplete="off"
          spellcheck="false"
          :aria-label="t('stacks.filter')"
          :placeholder="t('stacks.filterPlaceholder')"
          aria-controls="stack-rows"
          data-testid="stack-filter"
          @keydown="onFilterKey"
        />
        <button
          v-if="query"
          type="button"
          class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm absolute top-1/2 right-1 -translate-y-1/2"
          :aria-label="t('stacks.filterClear')"
          :title="t('stacks.filterClear')"
          @click="clear"
        >
          <AppIcon name="close" :size="14" />
        </button>
      </div>
      <div class="flex items-center gap-1">
        <AppIcon name="sort" :size="14" class="flex-none text-muted" />
        <select v-model="sort" class="lm-select min-h-control-sm min-w-0 flex-1 px-2 py-0 text-xs phone:min-h-touch" :aria-label="t('stacks.sort')" data-testid="stack-sort">
          <option v-for="option in STACK_SORTS" :key="option" :value="option">{{ t(`stacks.sort.${option}`) }}</option>
        </select>
        <button
          v-if="allTags.length"
          type="button"
          :class="[toggle, tags.length ? 'border-accent bg-accent-soft text-accent' : '']"
          :aria-expanded="tagsOpen"
          aria-controls="stack-tag-filter"
          :aria-label="tags.length ? t('stacks.tagFilterOn', { count: tags.length }) : t('stacks.tagFilter')"
          :title="tags.length ? t('stacks.tagFilterOn', { count: tags.length }) : t('stacks.tagFilter')"
          data-testid="stack-tags-toggle"
          @click="tagsOpen = !tagsOpen"
        >
          <AppIcon name="tag" :size="14" />
        </button>
        <button
          v-if="anyPinned"
          type="button"
          :class="[toggle, onlyPinned ? 'border-accent bg-accent-soft text-accent' : '']"
          :aria-pressed="onlyPinned"
          :aria-label="t('stacks.onlyPinned')"
          :title="t('stacks.onlyPinned')"
          data-testid="stack-only-pinned"
          @click="onlyPinned = !onlyPinned"
        >
          <AppIcon name="star" :size="14" :filled="onlyPinned" />
        </button>
        <button
          v-if="anyMissing"
          type="button"
          :class="[toggle, onlyMissing ? 'border-warning bg-warning-soft text-warning' : '']"
          :aria-pressed="onlyMissing"
          :aria-label="t('stacks.onlyMissing')"
          :title="t('stacks.onlyMissing')"
          data-testid="stack-only-missing"
          @click="onlyMissing = !onlyMissing"
        >
          <AppIcon name="alert" :size="14" />
        </button>
      </div>
      <div
        v-if="allTags.length && tagsOpen"
        id="stack-tag-filter"
        class="flex max-h-[6.5rem] flex-wrap gap-1 overflow-y-auto p-px phone:max-h-[10rem]"
        role="group"
        :aria-label="t('stacks.tagFilter')"
        data-testid="stack-tag-filter"
      >
        <button
          v-for="entry in allTags"
          :key="entry.tag"
          type="button"
          class="lm-chip phone:min-h-touch phone:px-3"
          :class="tags.includes(entry.tag) ? 'lm-chip--active font-medium' : ''"
          :aria-pressed="tags.includes(entry.tag)"
          @click="toggleTag(entry.tag)"
        >
          <AppIcon v-if="tags.includes(entry.tag)" name="check" :size="12" />
          <span class="truncate">{{ entry.tag }}</span>
          <span class="tabular-nums opacity-70">{{ entry.count }}</span>
        </button>
      </div>
      <p class="px-1 text-xs text-muted tabular-nums" role="status" data-testid="stack-count">
        {{ filtered ? t('stacks.shown', { shown: shown.length, count: stacks.length }) : t('stacks.total', { count: stacks.length }) }}
      </p>
    </div>

    <div v-if="!shown.length" class="flex flex-col items-center gap-2 px-3 py-6 text-center">
      <p class="text-sm text-muted">{{ t('stacks.noMatch') }}</p>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="stack-show-all" @click="clear">{{ t('stacks.showAll') }}</button>
    </div>
    <ul v-else id="stack-rows" ref="rows" class="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto p-2" @keydown="onRowKey">
      <li
        v-for="stack in shown"
        :key="stack.id"
        class="lm-row lm-row--nav flex items-center [contain-intrinsic-size:auto_2.75rem] [content-visibility:auto]"
        :class="{ 'is-selected': stack.id === currentId }"
      >
        <button
          type="button"
          data-stack-row
          class="flex min-h-[2.75rem] min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-md py-1 pr-1 pl-3 text-left -outline-offset-2"
          :aria-current="stack.id === currentId ? 'true' : undefined"
          :aria-label="rowLabel(stack)"
          :tabindex="stack.id === tabStop ? 0 : -1"
          :data-testid="`stack-item-${stack.id}`"
          @focus="focused = stack.id"
          @click="emit('open', stack.id)"
        >
          <span class="flex min-w-0 flex-1 flex-col">
            <span class="truncate text-sm" :class="stack.id === currentId ? '' : 'text-fg'" :title="stack.name" data-testid="stack-item-name">{{ stack.name }}</span>
            <span class="truncate text-xs tabular-nums">{{ t('stacks.count', { count: stack.count }) }} · {{ formatDate(stack.modified) }}</span>
          </span>
          <span v-if="thumbs(stack).length" class="flex flex-none gap-px narrow:hidden tablet:flex" data-testid="stack-item-previews">
            <SearchThumb v-for="(preview, index) in thumbs(stack)" :key="index" :item="preview" :size="24" />
          </span>
          <span v-if="stack.missing" class="lm-badge lm-badge--warning flex-none tabular-nums" :title="t('stacks.missingCount', { count: stack.missing })">
            <AppIcon name="alert" :size="12" />{{ stack.missing }}
          </span>
        </button>
        <button
          type="button"
          class="grid size-[2rem] flex-none cursor-pointer place-items-center rounded-md -outline-offset-2 phone:size-[44px]"
          :class="stack.pinned || stack.id === currentId ? '' : 'text-muted opacity-60 hover:opacity-100'"
          tabindex="-1"
          :aria-pressed="stack.pinned"
          :aria-label="t('stacks.pin', { name: stack.name })"
          :title="t('stacks.pin', { name: stack.name })"
          :data-testid="`stack-item-pin-${stack.id}`"
          @click="emit('pin', stack.id)"
        >
          <AppIcon name="star" :size="14" :filled="stack.pinned" />
        </button>
      </li>
    </ul>
  </nav>
</template>
