<script setup lang="ts">
/**
 * The tags of one field of a look as chips: each can be removed, and a small field adds tags on Enter or a comma. The
 * text of the look stays what it is, tags with commas between them. While a tag catalog is built (`suggest`) the field
 * suggests tags for what is typed, from the manager's tag search; without one, or after a failed answer, it is a plain
 * field with chips.
 *
 * The tag in a chip is a button for its weight (utils/tagWeight.ts): it opens a popover, and Ctrl+Up and Ctrl+Down on it
 * change the weight at once, as in a prompt of ComfyUI.
 */
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useTimeoutFn } from '@vueuse/core'
import AppIcon from '../AppIcon.vue'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { TAG_MIN_POSTS_DEFAULT, TAG_SEARCH_DEBOUNCE_MS, tagsApi, type TagCategory, type TagFormatOptions } from '@/api/tags'
import { splitWords } from '@/utils/stacks'
import { formatTag } from '@/utils/tagFormat'
import { clampWeight, hasTag, readTag, TAG_WEIGHT, withWeight } from '@/utils/tagWeight'
import { t } from '@/i18n'

const props = withDefaults(
  defineProps<{ id: string; label: string; hint?: string; value: string; max: number; suggest?: boolean; category?: TagCategory; group?: string; format?: TagFormatOptions }>(),
  { hint: '', suggest: false, category: 'general', group: '', format: () => ({ spaces: true, escape: true }) },
)
const emit = defineEmits<{ update: [value: string] }>()

/** How many suggestions the list shows. */
const SHOWN = 12

const text = ref('')
const input = ref<HTMLInputElement | null>(null)
const offered = ref<string[]>([])
/** The search answered with an error: this field stops asking. */
const failed = ref(false)
let asking: AbortController | null = null

// The manager ends a tag at a line end too.
const tags = computed(() => splitWords(props.value.replace(/[\r\n]+/g, ',')))
const chips = computed(() => tags.value.map((tag) => ({ tag, ...readTag(tag) })))
const shown = computed(() => offered.value.filter((tag) => !hasTag(tags.value, tag)))

function add(): void {
  stop()
  const next = splitWords(text.value).reduce((list, tag) => (hasTag(list, tag) ? list : [...list, tag]), tags.value)
  text.value = ''
  offered.value = []
  const joined = next.join(', ')
  if (next.length !== tags.value.length && joined.length <= props.max) emit('update', joined)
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

async function search(): Promise<void> {
  const q = text.value.trim()
  asking?.abort()
  if (!q) return void (offered.value = [])
  const own = (asking = new AbortController())
  try {
    const { items } = await tagsApi.search({ q, category: props.category, sort: 'relevance', favorites: false, min_posts: TAG_MIN_POSTS_DEFAULT, offset: 0, slot: props.group }, own.signal)
    if (asking === own) offered.value = items.slice(0, SHOWN).map((item) => formatTag(item.name, props.format))
  } catch {
    if (asking !== own) return
    // No catalog after all, or the manager is gone: the field goes on without suggestions.
    failed.value = true
    offered.value = []
  }
}
const { start, stop } = useTimeoutFn(() => void search(), TAG_SEARCH_DEBOUNCE_MS, { immediate: false })

function onInput(event: Event): void {
  // A comma ends a tag, unless it stands inside a group `(a, b:1.2)`; a suggestion picked from the list (the browser reports a replacement) is added at once.
  if ((text.value.includes(',') && splitWords(`${text.value}x`).length > 1) || (event as InputEvent).inputType === 'insertReplacementText') return add()
  if (props.suggest && !failed.value) start()
}

onBeforeUnmount(() => asking?.abort())
</script>

<template>
  <div class="flex min-w-0 flex-col" role="group" :aria-labelledby="`${id}-label`" :data-testid="id">
    <span :id="`${id}-label`" class="lm-label">{{ label }}</span>
    <div class="flex flex-wrap items-center gap-1">
      <span v-for="({ tag, text: name, weight, raw }, index) in chips" :key="`${index}-${name}`" class="lm-chip max-w-full gap-0 p-0 phone:min-h-[2rem]" data-testid="studio-look-chip">
        <Popover :open="opened === index" @update:open="(open) => (opened = open ? index : -1)">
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
        :list="`${id}-suggestions`"
        :aria-label="t('studio.look.tags.add', { field: label })"
        :aria-describedby="hint ? `${id}-hint` : undefined"
        :placeholder="t('studio.look.tags.placeholder')"
        :data-testid="`${id}-input`"
        @input="onInput"
        @keydown.enter.prevent="add"
        @blur="add"
      />
      <datalist :id="`${id}-suggestions`">
        <option v-for="tag in shown" :key="tag" :value="tag" />
      </datalist>
    </div>
    <span class="sr-only" aria-live="polite">{{ said }}</span>
    <p v-if="hint" :id="`${id}-hint`" class="lm-hint">{{ hint }}</p>
  </div>
</template>
