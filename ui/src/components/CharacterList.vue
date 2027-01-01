<script setup lang="ts">
/**
 * The list of the Characters page: one card per character with its cover, name, tags and pin, a filter box (every typed
 * word must be in the name or in a tag), a remembered order and a tag filter that opens on demand. Pinned ones come first.
 *
 * Covers follow the library's settings: the SFW switch hides a mature one, the blur setting blurs it.
 * Keyboard as in the stack list: one Tab stop, Up / Down / Home / End move through the cards, Enter opens one; in the
 * filter box Down goes to the cards, Enter opens the first match and Escape clears the text.
 */
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import LazyMedia from './LazyMedia.vue'
import { characterImageUrl, type CharacterSummary } from '@/api/characters'
import { useAppSettings } from '@/composables/useAppSettings'
import { CHARACTER_SORT_KEY, CHARACTER_SORTS, listCharacters, type CharacterSort } from '@/utils/characters'
import { isBlurred, MATURE_LEVEL } from '@/utils/mature'
import { stackTags } from '@/utils/stacks'
import { readStorage, writeStorage } from '@/utils/storage'
import { t } from '@/i18n'

const props = defineProps<{ characters: CharacterSummary[]; currentId: string | null }>()
const emit = defineEmits<{ open: [id: string]; pin: [id: string] }>()

const { settings } = useAppSettings()
const saved = readStorage(CHARACTER_SORT_KEY) as CharacterSort
const query = ref('')
const sort = ref<CharacterSort>(CHARACTER_SORTS.includes(saved) ? saved : 'name')
const tags = ref<string[]>([])
const tagsOpen = ref(false)
/** The card that had the keyboard focus last; it stays the Tab stop of the list. */
const focused = ref<string | null>(null)
const rows = ref<HTMLElement | null>(null)

const shown = computed(() => listCharacters(props.characters, sort.value, query.value, tags.value))
const allTags = computed(() => stackTags(props.characters))
const tabStop = computed(() => [focused.value, props.currentId].find((id) => shown.value.some((entry) => entry.id === id)) ?? shown.value[0]?.id)

watch(sort, (value) => writeStorage(CHARACTER_SORT_KEY, value))
// A tag that no character carries any more leaves the filter.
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

function coverUrl(character: CharacterSummary): string {
  const { cover } = character
  return cover && !(settings.value?.show_only_sfw === true && cover.nsfw_level >= MATURE_LEVEL) ? characterImageUrl(character.id, cover.id, true) : ''
}

const blurred = (character: CharacterSummary) => isBlurred(character.cover?.nsfw_level, !!settings.value?.blur_mature_content)

function toggleTag(tag: string): void {
  tags.value = tags.value.includes(tag) ? tags.value.filter((own) => own !== tag) : [...tags.value, tag]
}

const buttons = () => [...(rows.value?.querySelectorAll<HTMLElement>('[data-character-row]') ?? [])]

function onRowKey(event: KeyboardEvent): void {
  const list = buttons()
  const at = list.indexOf(event.target as HTMLElement)
  const to = event.key === 'ArrowDown' ? at + 1 : event.key === 'ArrowUp' ? at - 1 : event.key === 'Home' ? 0 : event.key === 'End' ? list.length - 1 : null
  if (to === null || at < 0) return
  event.preventDefault()
  ;(to < 0 ? document.getElementById('character-filter') : list[Math.min(to, list.length - 1)])?.focus()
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
  tags.value = []
  document.getElementById('character-filter')?.focus()
}
</script>

<template>
  <nav :aria-label="t('characters.list')" class="lm-panel flex min-h-0 flex-col" data-testid="character-list">
    <div class="flex flex-col gap-2 hairline-b border-border p-2">
      <div class="relative">
        <AppIcon name="search" :size="16" class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
        <input
          id="character-filter"
          v-model="query"
          type="text"
          class="lm-input pr-[2.25rem] pl-[2.25rem] phone:min-h-touch"
          autocomplete="off"
          spellcheck="false"
          :aria-label="t('characters.filter')"
          :placeholder="t('characters.filterPlaceholder')"
          aria-controls="character-rows"
          data-testid="character-filter"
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
        <select v-model="sort" class="lm-select min-h-control-sm min-w-0 flex-1 px-2 py-0 text-xs phone:min-h-touch" :aria-label="t('characters.sort')" data-testid="character-sort">
          <option v-for="option in CHARACTER_SORTS" :key="option" :value="option">{{ t(`characters.sort.${option}`) }}</option>
        </select>
        <button
          v-if="allTags.length"
          type="button"
          class="lm-btn lm-btn--sm lm-btn--icon flex-none phone:min-h-touch phone:min-w-touch"
          :class="tags.length ? 'border-accent bg-accent-soft text-accent' : ''"
          :aria-expanded="tagsOpen"
          aria-controls="character-tag-filter"
          :aria-label="tags.length ? t('stacks.tagFilterOn', { count: tags.length }) : t('stacks.tagFilter')"
          :title="tags.length ? t('stacks.tagFilterOn', { count: tags.length }) : t('stacks.tagFilter')"
          data-testid="character-tags-toggle"
          @click="tagsOpen = !tagsOpen"
        >
          <AppIcon name="tag" :size="14" />
        </button>
      </div>
      <div
        v-if="allTags.length && tagsOpen"
        id="character-tag-filter"
        class="flex max-h-[6.5rem] flex-wrap gap-1 overflow-y-auto p-px phone:max-h-[10rem]"
        role="group"
        :aria-label="t('stacks.tagFilter')"
        data-testid="character-tag-filter"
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
      <p class="px-1 text-xs text-muted tabular-nums" role="status" data-testid="character-count">
        {{ shown.length === characters.length ? t('characters.total', { count: characters.length }) : t('characters.shown', { shown: shown.length, count: characters.length }) }}
      </p>
    </div>

    <div v-if="!shown.length" class="flex flex-col items-center gap-2 px-3 py-6 text-center">
      <p class="text-sm text-muted">{{ t('characters.noMatch') }}</p>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="character-show-all" @click="clear">{{ t('characters.showAll') }}</button>
    </div>
    <ul v-else id="character-rows" ref="rows" class="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto p-2" @keydown="onRowKey">
      <li
        v-for="character in shown"
        :key="character.id"
        class="lm-row lm-row--nav flex items-center [contain-intrinsic-size:auto_4.5rem] [content-visibility:auto]"
        :class="{ 'is-selected': character.id === currentId }"
      >
        <button
          type="button"
          data-character-row
          class="flex min-h-[4.5rem] min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-md py-1 pr-1 pl-2 text-left -outline-offset-2"
          :aria-current="character.id === currentId ? 'true' : undefined"
          :tabindex="character.id === tabStop ? 0 : -1"
          :data-testid="`character-item-${character.id}`"
          @focus="focused = character.id"
          @click="emit('open', character.id)"
        >
          <LazyMedia
            class="h-[4rem] w-[3.25rem] flex-none rounded-sm bg-sunken"
            :media-class="['size-full object-cover object-top', blurred(character) && 'blur-[6px]']"
            :src="coverUrl(character)"
            kind="image"
            aria-hidden="true"
          >
            <template #fallback><AppIcon name="user" :size="22" /></template>
          </LazyMedia>
          <span class="flex min-w-0 flex-1 flex-col">
            <span class="truncate text-sm font-medium" :class="character.id === currentId ? '' : 'text-fg'" :title="character.name" data-testid="character-item-name">{{ character.name }}</span>
            <span v-if="character.tags.length" class="truncate text-xs">{{ character.tags.join(', ') }}</span>
            <span v-if="character.pinned" class="sr-only">{{ t('stacks.pinned') }}</span>
          </span>
          <span v-if="character.missing" class="lm-badge lm-badge--warning flex-none tabular-nums" :title="t('characters.rowMissing', { count: character.missing })">
            <AppIcon name="alert" :size="12" /><span aria-hidden="true">{{ character.missing }}</span><span class="sr-only">{{ t('characters.rowMissing', { count: character.missing }) }}</span>
          </span>
        </button>
        <button
          type="button"
          class="grid size-[2rem] flex-none cursor-pointer place-items-center rounded-md -outline-offset-2 phone:size-[44px]"
          :class="character.pinned || character.id === currentId ? '' : 'text-muted opacity-60 hover:opacity-100'"
          tabindex="-1"
          :aria-pressed="character.pinned"
          :aria-label="t('stacks.pin', { name: character.name })"
          :title="t('stacks.pin', { name: character.name })"
          :data-testid="`character-item-pin-${character.id}`"
          @click="emit('pin', character.id)"
        >
          <AppIcon name="star" :size="14" :filled="character.pinned" />
        </button>
      </li>
    </ul>
  </nav>
</template>
