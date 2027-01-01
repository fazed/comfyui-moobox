<script setup lang="ts">
/**
 * The tags of one field of a look as chips: each can be removed, and a small field adds tags on Enter or a comma. The
 * text of the look stays what it is, tags with commas between them. The field suggests tags while typing, as every tag
 * field does (composables/useTagSuggestions.ts), and a chosen one is a chip at once; that no tag catalog is built is for
 * the page to say. The tag picker starts at the group `slotFilter`.
 *
 * The tag in a chip is a button for its weight (utils/tagWeight.ts): it opens a popover, and Ctrl+Up and Ctrl+Down on it
 * change the weight at once, as in a prompt of ComfyUI.
 */
import { computed, nextTick, ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import TagPickerButton from '../TagPickerButton.vue'
import TagSuggestionList from '../TagSuggestionList.vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { useTagSuggestions } from '@/composables/useTagSuggestions'
import { splitWords } from '@/utils/stacks'
import { removeTag } from '@/utils/tagText'
import { clampWeight, hasTag, readTag, TAG_WEIGHT, withWeight } from '@/utils/tagWeight'
import { t } from '@/i18n'

const props = withDefaults(defineProps<{ id: string; label: string; hint?: string; value: string; max: number; slotFilter?: string }>(), { hint: '', slotFilter: '' })
const emit = defineEmits<{ update: [value: string] }>()

const text = ref('')
const input = ref<HTMLInputElement | null>(null)
const listId = computed(() => `${props.id}-suggestions`)
const { options, active, open, query, accept, stop, close, onFocus, onInput: suggest, onKeydown } = useTagSuggestions(input)

// The manager ends a tag at a line end too.
const tags = computed(() => splitWords(props.value.replace(/[\r\n]+/g, ',')))
const chips = computed(() => tags.value.map((tag) => ({ tag, ...readTag(tag) })))

/** Makes chips of `typed`, by default all that is in the field; `rest` stays there. */
function add(typed = text.value, rest = ''): void {
  stop()
  const next = splitWords(typed).reduce((list, tag) => (hasTag(list, tag) ? list : [...list, tag]), tags.value)
  text.value = rest
  const joined = next.join(', ')
  if (next.length !== tags.value.length && joined.length <= props.max) emit('update', joined)
}

/** A comma ends a tag, unless it stands inside a group `(a, b:1.2)`. A chosen suggestion comes in with its comma. */
function onInput(event: Event): void {
  if ((event as InputEvent).isComposing) return
  const caret = input.value!.selectionStart!
  const before = text.value.slice(0, caret)
  const words = splitWords(`${before}x`)
  if (words.length > 1 && words.at(-1) === 'x') add(before, text.value.slice(caret).trimStart())
  else if (splitWords(`${text.value}x`).length > 1) add()
  else suggest(event)
}

function onKey(event: KeyboardEvent): void {
  onKeydown(event)
  if (event.key !== 'Enter' || event.defaultPrevented || event.isComposing) return
  event.preventDefault()
  add()
}

/** The tag picker took a tag out: a group keeps its other members, and every other chip stays as it is. */
function take(key: string): void {
  emit('update', tags.value.map((tag) => removeTag(tag, key)).filter(Boolean).join(', '))
}

// --- The weight of a tag -----------------------------------------------------

/** The chip whose weight is open, -1 for none. */
const opened = ref(-1)
/** The last change, for a screen reader: the focused button is not read again when its name changes. */
const said = ref('')
const number = ref<HTMLInputElement | null>(null)

function setWeight(index: number, weight: number): void {
  const next = tags.value.map((tag, at) => (at === index ? withWeight(tag, weight) : tag))
  const joined = next.join(', ')
  if (next[index] === tags.value[index] || joined.length > props.max) return
  emit('update', joined)
  said.value = t('studio.look.tags.weightOf', { tag: chips.value[index].text, weight: clampWeight(weight) })
}
const nudge = (index: number, steps: number) => setWeight(index, chips.value[index].weight + steps * TAG_WEIGHT.step)

function onChipKey(event: KeyboardEvent, index: number): void {
  if (!(event.ctrlKey || event.metaKey) || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return
  event.preventDefault()
  nudge(index, event.key === 'ArrowUp' ? 1 : -1)
}

/** A typed weight counts when it is done: on the way to 1.25 stand 1 and 1.2. What is no number goes back. */
async function onNumber(event: Event, index: number): Promise<void> {
  const field = event.target as HTMLInputElement
  const weight = field.value.trim() ? Number(field.value) : NaN
  if (Number.isFinite(weight)) setWeight(index, weight)
  await nextTick()
  if (chips.value[index]) field.value = String(chips.value[index].weight)
}

function onOpenFocus(event: Event): void {
  event.preventDefault()
  number.value?.select()
}

async function remove(index: number): Promise<void> {
  opened.value = -1
  emit('update', tags.value.filter((_, at) => at !== index).join(', '))
  await nextTick()
  input.value?.focus()
}
</script>

<template>
  <div class="flex min-w-0 flex-col" role="group" :aria-labelledby="`${id}-label`" :data-testid="id">
    <div class="flex items-end justify-between gap-2">
      <span :id="`${id}-label`" class="lm-label">{{ label }}</span>
      <TagPickerButton :field="label" :text="value" :max="max" :slot-filter="slotFilter" @add="add($event, text)" @remove="take" />
    </div>
    <div class="flex flex-wrap items-center gap-1">
      <span v-for="({ tag, text: name, weight, raw }, index) in chips" :key="`${index}-${name}`" class="lm-chip max-w-full gap-0 p-0 phone:min-h-[2rem]" data-testid="studio-look-chip">
        <Popover :open="opened === index" @update:open="(show) => (opened = show ? index : -1)">
          <PopoverTrigger as-child>
            <button
              type="button"
              class="flex min-w-0 cursor-pointer items-center gap-1 self-stretch rounded-pill py-[2px] pl-2"
              :aria-label="t('studio.look.tags.weightOf', { tag: name, weight })"
              :title="t('studio.look.tags.weightHint', { tag })"
              data-testid="studio-look-weight"
              @keydown="onChipKey($event, index)"
            >
              <span class="truncate">{{ raw ? tag : name }}</span> <span v-if="!raw && weight !== 1" class="flex-none text-muted tabular-nums">{{ weight }}</span>
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" :collision-padding="8" hide-when-detached class="flex w-auto max-w-[18rem] flex-col gap-2 p-3" :aria-label="t('studio.look.tags.weight', { tag: name })" data-testid="studio-look-weight-popover" @open-auto-focus="onOpenFocus">
            <label class="text-sm text-muted" :for="`${id}-weight`">{{ t('studio.look.tags.weightLabel') }}</label>
            <div class="flex items-center gap-1">
              <button type="button" class="lm-btn lm-btn--icon phone:min-h-touch phone:min-w-touch" :disabled="weight <= TAG_WEIGHT.min" :aria-label="t('studio.look.tags.lighter')" :title="t('studio.look.tags.lighter')" data-testid="studio-look-weight-less" @click="nudge(index, -1)"><AppIcon name="minus" :size="14" /></button>
              <input :id="`${id}-weight`" :ref="(element) => (number = element as HTMLInputElement | null)" type="number" class="lm-input w-[5rem] tabular-nums phone:min-h-touch" :min="TAG_WEIGHT.min" :max="TAG_WEIGHT.max" :step="TAG_WEIGHT.step" :value="weight" data-testid="studio-look-weight-number" @change="onNumber($event, index)" />
              <button type="button" class="lm-btn lm-btn--icon phone:min-h-touch phone:min-w-touch" :disabled="weight >= TAG_WEIGHT.max" :aria-label="t('studio.look.tags.heavier')" :title="t('studio.look.tags.heavier')" data-testid="studio-look-weight-more" @click="nudge(index, 1)"><AppIcon name="plus" :size="14" /></button>
              <button type="button" class="lm-btn lm-btn--ghost phone:min-h-touch" data-testid="studio-look-weight-reset" @click="setWeight(index, 1)">{{ t('studio.look.tags.reset') }}</button>
            </div>
          </PopoverContent>
        </Popover>
        <button type="button" class="lm-icon-btn size-[1.375rem] flex-none rounded-pill phone:size-[2rem]" :aria-label="t('studio.look.tags.remove', { tag: name })" :title="t('studio.look.tags.remove', { tag: name })" @click="remove(index)">
          <AppIcon name="close" :size="12" />
        </button>
      </span>
      <input
        :id="`${id}-input`"
        ref="input"
        v-model="text"
        type="text"
        class="lm-input min-h-control-sm w-[11rem] max-w-full px-2 text-xs phone:min-h-touch"
        autocomplete="off"
        spellcheck="false"
        role="combobox"
        aria-autocomplete="list"
        :aria-controls="open ? listId : undefined"
        :aria-expanded="open"
        :aria-activedescendant="open ? `${listId}-${active}` : undefined"
        :aria-label="t('studio.look.tags.add', { field: label })"
        :aria-describedby="hint ? `${id}-hint` : undefined"
        :placeholder="t('studio.look.tags.placeholder')"
        :data-testid="`${id}-input`"
        @input="onInput"
        @keydown="onKey"
        @focus="onFocus"
        @blur="add()"
        @pointerdown="stop"
      />
      <TagSuggestionList v-if="open" :id="listId" :field="input!" :options="options" :active="active" :query="query" @accept="accept" @close="close" />
    </div>
    <span class="sr-only" aria-live="polite">{{ said }}</span>
    <p v-if="hint" :id="`${id}-hint`" class="lm-hint">{{ hint }}</p>
  </div>
</template>
