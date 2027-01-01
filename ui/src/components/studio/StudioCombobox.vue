<script setup lang="ts">
/**
 * A field that chooses one value of a list, with a search box for it (WAI-ARIA combobox pattern). The closed field shows
 * the chosen value, also one that is not in the list. Typing filters: every word has to occur in the value. What is
 * typed is only a search; leaving the field without a pick keeps the choice.
 *
 * Keyboard: Down/Up open the list and move through it (wrapping), Enter picks, Escape closes the list and nothing else,
 * Tab closes it and moves on. The list lies in a popover on the body, so the scrolling body of a dialog does not cut it.
 *
 * Other attributes (`data-testid`, `aria-describedby`) go to the input. The slot `thumb` stands before a row and, with
 * a choice, in the field. `linkOf` names the page of a value: a link in the field opens it in a new tab, and one on each
 * row does so for the mouse. The links of the rows are no part of the list for the keyboard and for screen readers, as
 * an option cannot hold a control; the field has the same link for the choice.
 */
import { computed, nextTick, ref, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import AppIcon from '../AppIcon.vue'
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover'
import { moveActive, splitHighlight } from '@/utils/suggest'
import { t } from '@/i18n'

export interface ComboOption {
  value: string
  /** Line 1 of the row; default: the value. */
  label?: string
  /** Line 2 of the row, quiet; with an empty text the row keeps one line. */
  detail?: string
}

defineOptions({ inheritAttrs: false })
const props = withDefaults(
  defineProps<{
    id: string
    modelValue: string
    options: ComboOption[]
    /** Shown while nothing is chosen; also the name of the list. */
    placeholder: string
    /** Said when no option matches. */
    emptyText: string
    /** A button takes the choice away. */
    clearable?: boolean
    /** The chosen value is marked as missing. */
    missing?: boolean
    /** False while the options are still being asked for. */
    ready?: boolean
    /** The list may be wider than a narrow field, for long names. */
    wide?: boolean
    /** The page that shows a value, '' for none. */
    linkOf?: (value: string) => string
  }>(),
  { clearable: false, missing: false, ready: true, wide: false, linkOf: undefined },
)
const emit = defineEmits<{ 'update:modelValue': [value: string]; open: [] }>()

/** Rows that are drawn at most: a library can hold thousands of files. */
const SHOWN = 50

const root = ref<HTMLElement | null>(null)
const input = ref<HTMLInputElement | null>(null)
const list = ref<HTMLElement | null>(null)
const open = ref(false)
/** What was typed since the list opened; null while the field still shows the choice. */
const query = ref<string | null>(null)
const active = ref(-1)
const listId = computed(() => `${props.id}-listbox`)
const optionId = (index: number) => `${props.id}-option-${index}`

const link = computed(() => (props.modelValue && props.linkOf?.(props.modelValue)) || '')
/** The room the buttons at the end of the field take: each has its own place, so they never move. */
const room = computed(() => (link.value ? 'pr-[96px]' : props.clearable && props.modelValue ? 'pr-[64px]' : 'pr-[36px]'))
const shownValue = computed(() => (props.missing && props.modelValue ? t('studio.style.form.missingOption', { file: props.modelValue }) : props.modelValue))
const plain = (text: string) => text.toLowerCase().replace(/\\/g, '/')
const searchable = computed(() => props.options.map((option) => ({ option, text: plain(option.value) })))
const matches = computed(() => {
  const words = plain(query.value ?? '').split(/\s+/).filter(Boolean)
  return words.length ? searchable.value.filter(({ text }) => words.every((word) => text.includes(word))).map(({ option }) => option) : props.options
})
const rows = computed(() => matches.value.slice(0, SHOWN))
const more = computed(() => matches.value.length - rows.value.length)
const status = computed(() => {
  if (!props.ready) return t('common.loading')
  return matches.value.length ? '' : props.emptyText
})

/** Scrolls the list only: `scrollIntoView` could move the dialog behind it too. */
async function showActive(): Promise<void> {
  await nextTick()
  const row = list.value?.querySelector<HTMLElement>('[aria-selected="true"]')
  if (!row || !list.value) return
  const bottom = row.offsetTop + row.offsetHeight
  if (row.offsetTop < list.value.scrollTop) list.value.scrollTop = row.offsetTop
  else if (bottom > list.value.scrollTop + list.value.clientHeight) list.value.scrollTop = bottom - list.value.clientHeight
}
// The popover gives the list its height a moment after it opened: only then can it scroll to the choice.
useResizeObserver(list, () => void showActive())

function show(): void {
  if (open.value) return
  open.value = true
  active.value = rows.value.findIndex((option) => option.value === props.modelValue)
  emit('open')
}

function close(): void {
  open.value = false
  query.value = null
  active.value = -1
}

/** Another tab or window took the focus, as a link of a row does: the field has it again on return, with its list. */
function onBlur(): void {
  if (document.activeElement !== input.value) close()
}

function onClick(): void {
  if (open.value) return
  show()
  // Typing replaces the name of the choice.
  input.value?.select()
}

function onInput(event: Event): void {
  query.value = (event.target as HTMLInputElement).value
  show()
  active.value = query.value.trim() && rows.value.length ? 0 : -1
  if (list.value) list.value.scrollTop = 0
}

function pick(option: ComboOption): void {
  close()
  emit('update:modelValue', option.value)
}

function clear(): void {
  close()
  emit('update:modelValue', '')
  input.value?.focus()
}

function onKeydown(event: KeyboardEvent): void {
  if (event.isComposing) return
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const delta = event.key === 'ArrowDown' ? 1 : -1
    const opened = open.value
    show()
    if (opened || active.value < 0) active.value = moveActive(active.value, rows.value.length, delta)
    void showActive()
  } else if (event.key === 'Enter' && open.value) {
    // An open list takes Enter; a closed field submits its form as every other field does.
    event.preventDefault()
    const option = rows.value[active.value]
    if (option) pick(option)
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close()
  } else if (event.key === 'Tab') close()
}

// The options can arrive or change while the list is open.
watch(rows, (now) => {
  if (active.value >= now.length) active.value = -1
})

/** A press on the field itself is no press outside the list. */
function onPressOutside(event: CustomEvent<{ originalEvent: Event }>): void {
  if (root.value?.contains(event.detail.originalEvent.target as Node)) event.preventDefault()
}
</script>

<template>
  <Popover :open="open" @update:open="(value) => value || close()">
    <PopoverAnchor as-child>
      <div ref="root" class="relative">
        <span v-if="$slots.thumb && modelValue" class="pointer-events-none absolute inset-y-0 left-2 z-1 flex items-center" data-testid="studio-picker-thumb"><slot name="thumb" :value="modelValue" :size="24"></slot></span>
        <input
          :id="id"
          ref="input"
          type="text"
          role="combobox"
          class="lm-input truncate phone:min-h-touch"
          :class="[room, $slots.thumb && modelValue && 'pl-[40px]', missing && modelValue && query === null && 'text-warning']"
          autocomplete="off"
          spellcheck="false"
          aria-autocomplete="list"
          :aria-expanded="open"
          :aria-controls="open ? listId : undefined"
          :aria-activedescendant="open && active >= 0 ? optionId(active) : undefined"
          :placeholder="placeholder"
          :title="open ? undefined : shownValue || undefined"
          v-bind="$attrs"
          :value="query ?? shownValue"
          @input="onInput"
          @click="onClick"
          @keydown="onKeydown"
          @blur="onBlur"
        />
        <div class="pointer-events-none absolute inset-y-0 right-2 flex items-center gap-1">
          <a v-if="link" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm pointer-events-auto" :href="link" target="_blank" rel="noopener" :aria-label="t('studio.picker.open', { name: modelValue })" :title="t('studio.picker.open', { name: modelValue })" data-testid="studio-picker-open">
            <AppIcon name="external" :size="14" />
          </a>
          <button v-if="clearable && modelValue" type="button" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm pointer-events-auto" :aria-label="t('studio.picker.clear', { name: modelValue })" :title="t('studio.picker.clear', { name: modelValue })" @click="clear">
            <AppIcon name="close" :size="14" />
          </button>
          <AppIcon name="chevronDown" :size="14" class="mx-1 flex-none text-muted" />
        </div>
      </div>
    </PopoverAnchor>
    <PopoverContent
      :aria-label="placeholder"
      align="start"
      :collision-padding="8"
      hide-when-detached
      class="w-(--reka-popover-trigger-width) overflow-hidden rounded-md p-0 shadow-lg"
      :class="wide ? 'min-w-[24rem] phone:min-w-[12rem]' : 'min-w-[12rem]'"
      @open-auto-focus.prevent
      @close-auto-focus.prevent
      @focus-outside.prevent
      @pointer-down-outside="onPressOutside"
    >
      <!-- The focus stays in the field: a press on a row or the scroll bar does not take it. -->
      <div class="flex max-h-[min(22rem,var(--reka-popover-content-available-height))] flex-col" @mousedown.prevent>
        <ul v-show="!status" :id="listId" ref="list" role="listbox" tabindex="-1" :aria-label="placeholder" class="relative min-h-0 flex-1 overflow-y-auto overscroll-contain p-1">
          <li
            v-for="(option, index) in rows"
            :id="optionId(index)"
            :key="option.value"
            role="option"
            :aria-selected="index === active"
            class="flex min-h-control cursor-pointer items-center gap-3 rounded-sm px-2 py-1 text-sm phone:min-h-touch"
            :class="index === active ? 'bg-accent-soft' : 'hover:bg-sunken'"
            :title="option.value"
            :data-value="option.value"
            @mousemove="active = index"
            @click="pick(option)"
          >
            <slot name="thumb" :value="option.value" :size="36"></slot>
            <span class="flex min-w-0 flex-1 flex-col">
              <span class="line-clamp-2 text-fg wrap-anywhere"><template v-for="(part, at) in splitHighlight(option.label ?? option.value, query ?? '')" :key="at"><mark v-if="part.match" class="bg-transparent font-bold text-accent">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
              <span v-if="option.detail" class="truncate text-xs text-muted">{{ option.detail }}</span>
            </span>
            <AppIcon v-if="option.value === modelValue" name="check" :size="14" class="flex-none text-accent" />
            <!-- Every row keeps the place of the link, so the names line up. -->
            <span v-if="linkOf" class="flex w-[28px] flex-none justify-center phone:hidden" aria-hidden="true">
              <a v-if="linkOf(option.value)" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm" :href="linkOf(option.value)" target="_blank" rel="noopener" tabindex="-1" :title="t('studio.picker.open', { name: option.value })" data-testid="studio-picker-row-open" @click.stop>
                <AppIcon name="external" :size="14" />
              </a>
            </span>
          </li>
        </ul>
        <p v-if="status" class="px-3 py-2 text-sm text-muted">{{ status }}</p>
        <p v-else-if="more > 0" class="hairline-t flex-none border-border px-3 py-2 text-xs text-muted">{{ t('studio.picker.more', { count: more.toLocaleString() }) }}</p>
      </div>
    </PopoverContent>
    <span class="sr-only" aria-live="polite">{{ open ? status || t('suggest.count', { count: matches.length }) : '' }}</span>
  </Popover>
</template>
