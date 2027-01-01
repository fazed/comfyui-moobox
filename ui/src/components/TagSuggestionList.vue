<script setup lang="ts">
/**
 * The list of tag suggestions at the caret of a field (composables/useTagSuggestions.ts), mounted while it is open. It
 * stands in the browser's top layer (`popover`), so a dialog around the field neither clips it nor takes a click in it for
 * one outside. The field keeps the focus and names the list and its active row: `id` and `<id>-<index>`.
 */
import { ref, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import type { TagSuggestion } from '@/api/tags'
import { caretPlace, placeList, type TextField } from '@/utils/caret'
import { splitHighlight } from '@/utils/suggest'
import { t, type MessageKey } from '@/i18n'

const props = defineProps<{ id: string; field: TextField; options: TagSuggestion[]; active: number; query: string }>()
const emit = defineEmits<{ accept: [option: TagSuggestion]; close: [] }>()

const list = ref<HTMLUListElement | null>(null)

/** Measures the whole list first: what it may take depends on the room above and below the caret. */
function place(el: HTMLElement): void {
  el.style.maxHeight = ''
  const view = window.visualViewport
  const spot = placeList(caretPlace(props.field), el.getBoundingClientRect(), {
    left: view?.offsetLeft ?? 0,
    top: view?.offsetTop ?? 0,
    width: view?.width ?? window.innerWidth,
    height: view?.height ?? window.innerHeight,
  })
  Object.assign(el.style, { left: `${spot.left}px`, top: `${spot.top}px`, maxHeight: `${spot.height}px` })
}

watch(
  [list, () => props.options],
  ([el], [before]) => {
    if (!el) return
    if (el !== before) el.showPopover?.()
    place(el)
  },
  { flush: 'post' },
)
watch(
  () => props.active,
  (index) => list.value?.children[index]?.scrollIntoView({ block: 'nearest' }),
  { flush: 'post' },
)

// The list does not move along with the field.
useEventListener(window, 'scroll', (event: Event) => event.target !== list.value && emit('close'), { capture: true, passive: true })
useEventListener(window, 'resize', () => emit('close'))
</script>

<template>
  <ul
    :id="id"
    ref="list"
    popover="manual"
    role="listbox"
    :aria-label="t('tagSuggest.list')"
    class="fixed inset-auto m-0 w-max max-w-[min(26rem,calc(100vw-1rem))] min-w-[12rem] overflow-y-auto rounded-md hairline border-border-strong bg-elevated p-0 py-1 text-fg shadow-lg"
    data-testid="tag-suggestions"
    @mousedown.prevent
  >
    <li
      v-for="(option, index) in options"
      :id="`${id}-${index}`"
      :key="option.name"
      role="option"
      :aria-selected="index === active"
      class="flex cursor-pointer items-center gap-2 px-3 py-1 text-sm phone:min-h-touch"
      :class="index === active ? 'bg-accent-soft' : 'hover:bg-sunken'"
      @mousedown="emit('accept', option)"
    >
      <span class="min-w-0 flex-1 truncate font-mono text-xs">
        <span v-for="(part, i) in splitHighlight(option.alias ?? option.name, query)" :key="i" :class="part.match ? 'font-bold' : ''">{{ part.text }}</span>
        <template v-if="option.alias"> → {{ option.name }}</template>
      </span>
      <span v-if="option.category !== 'general'" class="lm-badge flex-none">{{ t(`tags.category.${option.category}` as MessageKey) }}</span>
      <span class="flex-none text-xs text-muted tabular-nums">{{ option.postCount.toLocaleString() }}</span>
    </li>
  </ul>
</template>
