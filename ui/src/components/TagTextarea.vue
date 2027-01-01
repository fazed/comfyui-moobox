<script setup lang="ts">
/**
 * A textarea for tags that suggests them while typing (composables/useTagSuggestions.ts). Other attributes go to
 * the textarea. The list stands at the caret in the browser's top layer (`popover`), so a dialog around the field neither
 * clips it nor takes a click in it for one outside. `leave` tells a dialog that the link to the Tags page was followed.
 */
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { useEventListener } from '@vueuse/core'
import { useTagSuggestions } from '@/composables/useTagSuggestions'
import { caretPlace, placeList } from '@/utils/caret'
import { splitHighlight } from '@/utils/suggest'
import { t, type MessageKey } from '@/i18n'

defineOptions({ inheritAttrs: false })

const props = defineProps<{ id: string; rows: number; maxlength: number; placeholder?: string }>()
const model = defineModel<string>({ required: true })
const emit = defineEmits<{ focus: []; blur: []; leave: [] }>()

const field = ref<HTMLTextAreaElement | null>(null)
const list = ref<HTMLUListElement | null>(null)
const listId = computed(() => `${props.id}-suggestions`)
const { options, active, open, query, noCatalog, accept, stop, close, update, onFocus, onInput, onKeydown } = useTagSuggestions(field)

function onType(event: Event): void {
  model.value = field.value!.value
  onInput(event)
}

function focused(): void {
  onFocus()
  emit('focus')
}

function blurred(): void {
  stop()
  emit('blur')
}

/** Measures the whole list first: what it may take depends on the room above and below the caret. */
function place(el: HTMLElement): void {
  el.style.maxHeight = ''
  const view = window.visualViewport
  const spot = placeList(caretPlace(field.value!), el.getBoundingClientRect(), {
    left: view?.offsetLeft ?? 0,
    top: view?.offsetTop ?? 0,
    width: view?.width ?? window.innerWidth,
    height: view?.height ?? window.innerHeight,
  })
  Object.assign(el.style, { left: `${spot.left}px`, top: `${spot.top}px`, maxHeight: `${spot.height}px` })
}

watch(
  [list, options],
  ([el], [before]) => {
    if (!el) return
    if (el !== before) el.showPopover?.()
    place(el)
  },
  { flush: 'post' },
)
watch(active, (index) => list.value?.children[index]?.scrollIntoView({ block: 'nearest' }), { flush: 'post' })

// The list does not move along with the field.
const whileOpen = () => (open.value ? window : null)
useEventListener(whileOpen, 'scroll', (event: Event) => event.target !== list.value && close(), { capture: true, passive: true })
useEventListener(whileOpen, 'resize', close)
</script>

<template>
  <textarea
    v-bind="$attrs"
    :id="id"
    ref="field"
    class="lm-textarea"
    :rows="rows"
    :maxlength="maxlength"
    :placeholder="placeholder"
    :value="model"
    spellcheck="false"
    autocomplete="off"
    role="combobox"
    aria-autocomplete="list"
    :aria-controls="open ? listId : undefined"
    :aria-expanded="open"
    :aria-activedescendant="open ? `${listId}-${active}` : undefined"
    @input="onType"
    @compositionend="update"
    @keydown="onKeydown"
    @focus="focused"
    @blur="blurred"
    @pointerdown="stop"
  ></textarea>
  <ul
    v-if="open"
    :id="listId"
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
      :id="`${listId}-${index}`"
      :key="option.name"
      role="option"
      :aria-selected="index === active"
      class="flex cursor-pointer items-center gap-2 px-3 py-1 text-sm phone:min-h-touch"
      :class="index === active ? 'bg-accent-soft' : 'hover:bg-sunken'"
      @mousedown="accept(option)"
    >
      <span class="min-w-0 flex-1 truncate font-mono text-xs">
        <span v-for="(part, i) in splitHighlight(option.alias ?? option.name, query)" :key="i" :class="part.match ? 'font-bold' : ''">{{ part.text }}</span>
        <template v-if="option.alias"> → {{ option.name }}</template>
      </span>
      <span v-if="option.category !== 'general'" class="lm-badge flex-none">{{ t(`tags.category.${option.category}` as MessageKey) }}</span>
      <span class="flex-none text-xs text-muted tabular-nums">{{ option.postCount.toLocaleString() }}</span>
    </li>
  </ul>
  <p v-if="noCatalog()" class="lm-hint" role="status" data-testid="tag-suggestions-missing">
    {{ t('tagSuggest.noCatalog') }} <RouterLink to="/tags" class="underline" @click="emit('leave')">{{ t('tagPicker.openTags') }}</RouterLink>
  </p>
</template>
