<script setup lang="ts">
/**
 * The tag picker of a text field: the search of the Tags page (composables/useTagSearch.ts) with the tags of the field
 * below it. A row adds its tag to the field (`add`, as it is written there) or takes it out (`remove`, by its key), at once;
 * the dialog stays open to choose more.
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import AppIcon from './AppIcon.vue'
import ModalShell from './ModalShell.vue'
import StateBlock from './StateBlock.vue'
import { useTagFormat } from '@/composables/useTagFormat'
import { useTagSearch } from '@/composables/useTagSearch'
import { formatTag } from '@/utils/tagFormat'
import { addTag, fieldTags, tagKey } from '@/utils/tagText'
import { t } from '@/i18n'

const props = defineProps<{ field: string; text: string; max: number; slotFilter?: string }>()
const emit = defineEmits<{ add: [tag: string]; remove: [key: string]; close: []; leave: [] }>()

const SORTS = ['relevance', 'popular'] as const

const missing = ref(false)
const { query, sort, slot, slotGroups, favorites, items, hasMore, loading, searched, error, activeGroup, slotName, search, rowGroup } = useTagSearch({
  category: 'all',
  slot: props.slotFilter,
  searchable: () => !missing.value,
  onNoCatalog: () => (missing.value = true),
})
const { format, load: loadFormat } = useTagFormat()

const searchField = ref<HTMLInputElement | null>(null)
const results = ref<HTMLUListElement | null>(null)
const chosenList = ref<HTMLUListElement | null>(null)
const chosen = computed(() => fieldTags(props.text))
const keys = computed(() => new Set(chosen.value.map((tag) => tag.key)))
const has = (name: string) => keys.value.has(tagKey(name))

/** What the last choice did, for a screen reader; shown when the tag did not fit. */
const message = ref('')
const full = ref(false)

function remove(key: string, name: string): void {
  emit('remove', key)
  full.value = false
  message.value = t('tagPicker.removed', { name, field: props.field })
}

function toggle(name: string): void {
  if (has(name)) return remove(tagKey(name), name)
  const tag = formatTag(name, format.value)
  full.value = addTag(props.text, tag).length > props.max
  if (!full.value) emit('add', tag)
  message.value = t(full.value ? 'tagPicker.full' : 'tagPicker.added', { name, field: props.field })
}

/** The focus goes to the tag that takes the place of the removed one. */
async function removeChosen(index: number): Promise<void> {
  const tag = chosen.value[index]
  remove(tag.key, tag.text)
  await nextTick()
  const buttons = chosenList.value?.querySelectorAll('button')
  ;(buttons?.[Math.min(index, buttons.length - 1)] ?? searchField.value)?.focus()
}

/** Up and Down walk from the search box through the rows and back. */
function onArrow(event: KeyboardEvent, step: 1 | -1): void {
  const rows = [...(results.value?.querySelectorAll<HTMLElement>('button') ?? [])]
  const next = rows.indexOf(document.activeElement as HTMLElement) + step
  if (next >= rows.length || (next < 0 && document.activeElement === searchField.value)) return
  event.preventDefault()
  ;(rows[next] ?? searchField.value)?.focus()
}

onMounted(async () => {
  void search()
  void loadFormat()
  await nextTick()
  searchField.value?.focus()
})
</script>

<template>
  <ModalShell :title="t('tagPicker.title', { field })" title-id="tag-picker-title" wide @close="emit('close')">
    <div class="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pt-1 pb-4" data-testid="tag-picker">
      <StateBlock v-if="missing" kind="empty" icon="tag" :title="t('tagPicker.noCatalog')">
        <RouterLink to="/tags" class="lm-btn phone:min-h-touch" @click="emit('leave')">{{ t('tagPicker.openTags') }}</RouterLink>
      </StateBlock>
      <template v-else>
        <div class="flex flex-none flex-wrap items-center gap-2">
          <input
            ref="searchField"
            v-model="query"
            type="search"
            class="lm-input min-w-[12rem] flex-1 phone:min-h-touch phone:basis-full"
            autocomplete="off"
            spellcheck="false"
            :aria-label="t('tags.search')"
            :placeholder="t('tags.searchPlaceholder')"
            data-testid="tag-picker-search"
            @keydown.down="onArrow($event, 1)"
          />
          <div class="lm-seg lm-seg--sm flex-none" role="radiogroup" :aria-label="t('tags.sort')">
            <label v-for="value in SORTS" :key="value">
              <input v-model="sort" type="radio" class="peer sr-only" name="tag-picker-sort" :value="value" />
              <span class="lm-seg__opt whitespace-nowrap phone:min-h-touch phone:px-3">{{ t(`tags.sort.${value}`) }}</span>
            </label>
          </div>
          <button type="button" class="lm-chip flex-none phone:min-h-touch phone:px-3" :class="favorites ? 'lm-chip--active font-medium' : ''" :aria-pressed="favorites" @click="favorites = !favorites">
            <AppIcon name="star" :size="12" :filled="favorites" />{{ t('tags.favorites') }}
          </button>
        </div>

        <div v-if="slotGroups.length" class="flex flex-none flex-col gap-1" role="group" :aria-label="t('tags.groups')" data-testid="tag-picker-groups">
          <div class="flex flex-wrap gap-1 phone:flex-nowrap phone:overflow-x-auto">
            <button type="button" class="lm-chip flex-none phone:min-h-touch phone:px-3" :class="slot ? '' : 'lm-chip--active font-medium'" :aria-pressed="!slot" @click="slot = ''">{{ t('tags.group.all') }}</button>
            <button
              v-for="entry in slotGroups"
              :key="entry.group"
              type="button"
              class="lm-chip flex-none phone:min-h-touch phone:px-3"
              :class="activeGroup === entry ? 'lm-chip--active font-medium' : ''"
              :aria-pressed="activeGroup === entry"
              :data-testid="`tag-picker-group-${entry.group}`"
              @click="slot = entry.group"
            >
              {{ entry.label }}
            </button>
          </div>
          <div v-if="activeGroup && activeGroup.slots.length > 1" class="flex flex-wrap gap-1 phone:flex-nowrap phone:overflow-x-auto">
            <button
              v-for="entry in activeGroup.slots"
              :key="entry.slot"
              type="button"
              class="lm-chip flex-none phone:min-h-touch phone:px-3"
              :class="slot === entry.slot ? 'lm-chip--active font-medium' : ''"
              :aria-pressed="slot === entry.slot"
              :data-testid="`tag-picker-slot-${entry.slot}`"
              @click="slot = slot === entry.slot ? activeGroup.group : entry.slot"
            >
              {{ entry.label }}
            </button>
          </div>
        </div>

        <div class="h-[24rem] min-h-[9rem] overflow-y-auto rounded-md hairline border-border" :aria-busy="loading">
          <StateBlock v-if="error" kind="error" :message="error" compact @retry="search()" />
          <StateBlock v-else-if="!searched" kind="loading" />
          <StateBlock v-else-if="!items.length" kind="empty" icon="tag" :title="t('tags.emptyTitle')" :message="slotName ? t('tags.emptyGroup', { name: slotName }) : favorites && !query.trim() ? t('tags.emptyFavorites') : t('tags.emptyMessage')">
            <button v-if="slot" type="button" class="lm-btn phone:min-h-touch" @click="slot = ''">{{ t('tags.searchAllGroups') }}</button>
          </StateBlock>
          <template v-else>
            <ul ref="results" class="flex flex-col" :aria-label="t('tags.results')" @keydown.down="onArrow($event, 1)" @keydown.up="onArrow($event, -1)">
              <li v-for="item in items" :key="item.name">
                <button
                  type="button"
                  class="lm-row flex w-full cursor-pointer items-center gap-2 px-3 py-1 text-left -outline-offset-2 phone:min-h-touch"
                  :class="has(item.name) ? 'bg-accent-soft' : 'hover:bg-sunken'"
                  :aria-pressed="has(item.name)"
                  data-testid="tag-picker-row"
                  @click="toggle(item.name)"
                >
                  <AppIcon :name="has(item.name) ? 'check' : 'plus'" :size="14" class="flex-none" :class="has(item.name) ? 'text-accent' : 'text-muted'" />
                  <span class="flex min-w-0 flex-1 flex-col">
                    <span class="flex max-w-full flex-wrap items-center gap-x-2">
                      <span class="min-w-0 truncate font-mono text-sm font-medium">{{ item.name }}</span>
                      <span v-if="rowGroup(item)" class="lm-badge min-w-0 truncate">{{ rowGroup(item) }}</span>
                      <span v-else-if="item.category !== 'general'" class="lm-badge flex-none">{{ item.category }}</span>
                    </span>
                    <span v-if="item.summary" class="line-clamp-2 text-xs text-muted">{{ item.summary }}</span>
                  </span>
                  <span class="flex-none text-xs text-muted tabular-nums">{{ item.postCount.toLocaleString() }}</span>
                </button>
              </li>
            </ul>
            <div v-if="hasMore" class="flex justify-center p-2">
              <button type="button" class="lm-btn phone:min-h-touch" :disabled="loading" data-testid="tag-picker-more" @click="search(true)">{{ t('tags.loadMore') }}</button>
            </div>
          </template>
        </div>

        <section class="flex-none" aria-labelledby="tag-picker-chosen">
          <h3 id="tag-picker-chosen" class="lm-label">{{ t('tagPicker.chosen') }}</h3>
          <ul v-if="chosen.length" ref="chosenList" class="flex max-h-[6.5rem] flex-wrap gap-1 overflow-y-auto" data-testid="tag-picker-chosen">
            <li v-for="(tag, index) in chosen" :key="tag.key" class="max-w-full">
              <button type="button" class="lm-chip phone:min-h-touch phone:px-3" :aria-label="t('tagPicker.remove', { name: tag.text })" :title="t('tagPicker.remove', { name: tag.text })" @click="removeChosen(index)">
                <span class="truncate">{{ tag.text }}</span><AppIcon name="close" :size="12" class="flex-none" />
              </button>
            </li>
          </ul>
          <p v-else class="text-xs text-muted">{{ t('tagPicker.chosenNone') }}</p>
        </section>
      </template>
    </div>
    <div class="lm-dialog-footer">
      <p class="mr-auto min-w-0 text-sm" :class="full ? 'text-danger' : 'sr-only'" aria-live="polite" data-testid="tag-picker-message">{{ message }}</p>
      <button type="button" class="lm-btn lm-btn--primary" @click="emit('close')">{{ t('tagPicker.done') }}</button>
    </div>
  </ModalShell>
</template>
