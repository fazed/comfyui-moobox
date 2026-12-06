<script setup lang="ts">
/**
 * An ordered list of values as chips with a text box and suggestions
 * (Settings: priority tags, skipped base models). Enter or a comma adds the
 * typed text (or the highlighted suggestion), Backspace in an empty box takes
 * the last chip back into the box, the × on a chip removes it and Alt+arrow
 * on a focused chip moves it (the order matters for priority tags). With
 * `aliases`, a chip is `tag(alias|alias)`: the aliases show smaller after the
 * tag and clicking the chip edits them. A value the library does not know
 * (`unknown`) gets a muted "0 models" note; it is never refused. Suggestions
 * come from the `lookup` the caller passes (local routes only).
 */
import { computed, nextTick, ref } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import { useValueSuggestions, type SuggestionLookup, type ValueSuggestion } from '@/composables/useValueSuggestions'
import { splitHighlight } from '@/utils/suggest'
import { formatPriorityTag, parsePriorityTags } from '@/utils/tags'
import { t } from '@/i18n'

const props = defineProps<{
  values: string[]
  lookup: SuggestionLookup
  inputId: string
  describedBy?: string
  placeholder?: string
  aliases?: boolean
  /** Values (tag names) the library has no model for. */
  unknown?: Set<string>
}>()
const emit = defineEmits<{ 'update:values': [values: string[]] }>()

const text = ref('')
const input = ref<HTMLInputElement | null>(null)
const chips = ref<HTMLElement[]>([])
const editing = ref<number | null>(null)
const aliasText = ref('')
const listId = computed(() => `${props.inputId}-options`)
const nameOf = (value: string) => (props.aliases ? (parsePriorityTags(value)[0]?.tag ?? value) : value)
const aliasesOf = (value: string) => (props.aliases ? (parsePriorityTags(value)[0]?.aliases ?? []) : [])
const taken = computed(() => new Set(props.values.map((value) => nameOf(value).toLowerCase())))
// Values already in the list are not suggested again.
const suggestions = useValueSuggestions(async (query, signal) => (await props.lookup(query, signal)).filter((option) => !taken.value.has(option.value.toLowerCase())))
const visibleOptions = suggestions.options

function add(raw: string): void {
  const value = raw.trim().replace(/,+$/, '').trim()
  text.value = ''
  suggestions.close()
  if (!value || taken.value.has(nameOf(value).toLowerCase())) return
  emit('update:values', [...props.values, value])
}

function remove(index: number): void {
  emit('update:values', props.values.filter((_, i) => i !== index))
  void nextTick(() => input.value?.focus())
}

async function move(index: number, delta: -1 | 1): Promise<void> {
  const target = index + delta
  if (target < 0 || target >= props.values.length) return
  const next = [...props.values]
  ;[next[index], next[target]] = [next[target], next[index]]
  emit('update:values', next)
  await nextTick()
  chips.value[target]?.focus()
}

function pick(option: ValueSuggestion): void {
  add(option.value)
}

function onInput(): void {
  if (text.value.includes(',')) {
    const parts = text.value.split(',')
    for (const part of parts.slice(0, -1)) add(part)
    text.value = parts.at(-1)!
  }
  suggestions.suggest(text.value)
}

function onKey(event: KeyboardEvent): void {
  if (suggestions.onKeydown(event, pick)) return
  if (event.key === 'Enter') {
    event.preventDefault()
    add(text.value)
  } else if (event.key === 'Backspace' && !text.value && props.values.length) {
    event.preventDefault()
    text.value = props.values.at(-1)!
    emit('update:values', props.values.slice(0, -1))
  }
}

function onChipKey(event: KeyboardEvent, index: number): void {
  if (!event.altKey) return
  if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
    event.preventDefault()
    void move(index, -1)
  } else if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
    event.preventDefault()
    void move(index, 1)
  }
}

async function editAliases(index: number): Promise<void> {
  editing.value = index
  aliasText.value = aliasesOf(props.values[index]).join(' | ')
  await nextTick()
  document.getElementById(`${props.inputId}-aliases`)?.focus()
}

function saveAliases(): void {
  const index = editing.value
  if (index === null) return
  const aliases = aliasText.value.split(/[|,]/).map((alias) => alias.trim()).filter(Boolean)
  const next = [...props.values]
  next[index] = formatPriorityTag({ tag: nameOf(next[index]), aliases })
  editing.value = null
  emit('update:values', next)
  void nextTick(() => chips.value[index]?.focus())
}

function onFocus(): void {
  // An empty box offers the most used values right away.
  if (!text.value) suggestions.suggest('', true)
}
</script>

<template>
  <div class="flex flex-col gap-2">
    <ul v-if="values.length" class="flex flex-wrap gap-1" :aria-label="t('chips.list')">
      <li v-for="(value, index) in values" :key="`${index}-${value}`" class="inline-flex items-center rounded-sm hairline border-border-strong bg-sunken text-xs">
        <component
          :is="aliases ? 'button' : 'span'"
          ref="chips"
          :type="aliases ? 'button' : undefined"
          tabindex="0"
          class="inline-flex min-h-control-sm items-center gap-1 px-2 phone:min-h-touch"
          :class="aliases ? 'cursor-pointer hover:text-fg' : ''"
          :title="aliases ? t('chips.editAliases') : undefined"
          :aria-label="t('chips.chipLabel', { value: nameOf(value), position: index + 1, count: values.length })"
          data-testid="chip"
          @click="aliases && editAliases(index)"
          @keydown="onChipKey($event, index)"
        >
          <span class="font-medium text-fg">{{ nameOf(value) }}</span>
          <span v-if="aliasesOf(value).length" class="text-muted">({{ aliasesOf(value).join(' | ') }})</span>
          <span v-if="unknown?.has(nameOf(value).toLowerCase())" class="text-muted italic" data-testid="chip-unknown">· {{ t('chips.noModels') }}</span>
        </component>
        <button type="button" class="lm-icon-btn mr-1 size-[20px] rounded-sm text-muted hover:bg-border hover:text-fg phone:size-touch" :aria-label="t('chips.remove', { value: nameOf(value) })" @click="remove(index)">
          <AppIcon name="close" :size="12" />
        </button>
      </li>
    </ul>
    <div v-if="editing !== null" class="flex flex-wrap items-center gap-2 rounded-md hairline border-border p-2">
      <label class="text-xs text-muted" :for="`${inputId}-aliases`">{{ t('chips.aliasesOf', { tag: nameOf(values[editing]) }) }}</label>
      <input :id="`${inputId}-aliases`" v-model="aliasText" class="lm-input min-w-0 flex-1 font-mono text-xs" spellcheck="false" :placeholder="t('chips.aliasesPlaceholder')" @keydown.enter.prevent="saveAliases" @keydown.escape.prevent="editing = null" />
      <button type="button" class="lm-btn lm-btn--sm" @click="saveAliases">{{ t('common.save') }}</button>
      <button type="button" class="lm-btn lm-btn--sm lm-btn--ghost" @click="editing = null">{{ t('common.cancel') }}</button>
    </div>
    <div class="relative">
      <input
        :id="inputId"
        ref="input"
        v-model="text"
        class="lm-input font-mono text-xs"
        type="text"
        spellcheck="false"
        autocomplete="off"
        role="combobox"
        aria-autocomplete="list"
        :aria-controls="listId"
        :aria-expanded="suggestions.open.value && visibleOptions.length > 0"
        :aria-activedescendant="suggestions.active.value >= 0 ? `${listId}-${suggestions.active.value}` : undefined"
        :aria-describedby="describedBy"
        :placeholder="placeholder ?? t('chips.placeholder')"
        @input="onInput"
        @keydown="onKey"
        @focus="onFocus"
        @blur="suggestions.close()"
      />
      <ul v-if="suggestions.open.value && visibleOptions.length" :id="listId" role="listbox" class="absolute inset-x-0 top-full z-30 mt-1 max-h-[16rem] overflow-y-auto rounded-md hairline border-border-strong bg-elevated py-1 shadow-lg">
        <li
          v-for="(option, index) in visibleOptions"
          :id="`${listId}-${index}`"
          :key="option.value"
          role="option"
          :aria-selected="index === suggestions.active.value"
          class="flex cursor-pointer items-center gap-2 px-3 py-2 text-sm"
          :class="index === suggestions.active.value ? 'bg-accent-soft' : 'hover:bg-sunken'"
          data-testid="chip-option"
          @mousedown.prevent="pick(option)"
        >
          <span class="min-w-0 flex-1 truncate">
            <span v-for="(part, i) in splitHighlight(option.label ?? option.value, text)" :key="i" :class="part.match ? 'font-bold text-fg' : ''">{{ part.text }}</span>
          </span>
          <span v-if="option.detail" class="text-xs text-muted tabular-nums">{{ option.detail }}</span>
        </li>
      </ul>
    </div>
  </div>
</template>
