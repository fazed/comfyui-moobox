<script setup lang="ts">
/**
 * One LoRA of the open preset stack. Wide: a single line (drag handle, on / off, preview, name with base model, the
 * trigger words that are on, model and CLIP strength with their link, Up / Down / Remove). When the editor gets
 * narrower the strengths and the row buttons take a second line, and on a phone the words take their own line too, so
 * nothing wraps by accident (container queries on the list, not on the window). The words open below the row
 * (StackWordsEditor). The page owns the stack: every control and the drag of the row only report the change.
 */
import { computed, nextTick, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import LazyMedia from './LazyMedia.vue'
import StackWordsEditor from './StackWordsEditor.vue'
import type { StackEntryDetail, StackWordGroup } from '@/api/stacks'
import { withMountPrefix } from '@/utils/basePath'
import { activeWords, entryLabel, wordCount } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{
  entry: StackEntryDetail
  index: number
  /** Number of LoRAs in the stack: the last one cannot move down. */
  total: number
  /** The CLIP strength is edited on its own. */
  unlinked: boolean
  wordsOpen: boolean
  /** The drag handle of this row is pressed: only then the row can be dragged, so the inputs keep their own pointer behaviour. */
  armed: boolean
  /** Another row is dragged over this one. */
  dropTarget: boolean
}>()
const emit = defineEmits<{
  strength: [value: number]
  clip: [value: number]
  link: []
  active: [value: boolean]
  move: [direction: 'up' | 'down']
  remove: []
  /** The drag handle is pressed (true) or let go. */
  arm: [armed: boolean]
  dragstart: [event: DragEvent]
  dragover: []
  drop: []
  dragend: []
  'toggle-words': []
  words: [change: (groups: StackWordGroup[]) => void]
  forget: []
}>()

const wordsToggle = ref<HTMLButtonElement | null>(null)
const label = computed(() => entryLabel(props.entry))
const count = computed(() => wordCount(props.entry))
const summary = computed(() => activeWords(props.entry).join(', ') || t('stacks.words.none'))

function onNumber(event: Event, name: 'strength' | 'clip'): void {
  const value = (event.target as HTMLInputElement).valueAsNumber
  if (!Number.isFinite(value)) return
  if (name === 'strength') emit('strength', value)
  else emit('clip', value)
}

async function closeWords(): Promise<void> {
  emit('toggle-words')
  await nextTick()
  wordsToggle.value?.focus()
}

const iconButton = 'lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm phone:min-h-touch phone:min-w-touch'
const strengthInput = 'lm-input min-h-control-sm w-[4.5rem] px-2 tabular-nums phone:min-h-touch'
</script>

<template>
  <li
    class="rounded-md hairline bg-surface [&_:is(button,input)]:scroll-mb-[8rem]"
    :class="[entry.missing ? 'border-warning' : 'border-border', dropTarget ? 'bg-sunken' : '']"
    :draggable="armed"
    @dragstart="emit('dragstart', $event)"
    @dragover.prevent="emit('dragover')"
    @drop.prevent="emit('drop')"
    @dragend="emit('dragend')"
  >
    <div class="flex flex-wrap items-center gap-x-3 gap-y-2 p-2">
      <span
        class="flex-none cursor-grab text-muted touch:hidden"
        :title="t('stacks.dragHandle', { name: label })"
        aria-hidden="true"
        @pointerdown="emit('arm', true)"
        @pointerup="emit('arm', false)"
      >
        <AppIcon name="grip" :size="16" />
      </span>
      <input
        type="checkbox"
        role="switch"
        class="lm-switch"
        :checked="entry.active"
        :aria-checked="entry.active"
        :aria-label="t('stacks.active', { name: label })"
        :title="t('stacks.active', { name: label })"
        :data-testid="`stack-row-${index}-active`"
        @change="emit('active', ($event.target as HTMLInputElement).checked)"
      />
      <LazyMedia
        class="size-[40px] flex-none rounded-sm bg-sunken"
        :class="entry.active ? '' : 'opacity-60'"
        media-class="size-full object-cover"
        :src="entry.preview_url ? withMountPrefix(entry.preview_url) : ''"
        :icon-size="18"
        aria-hidden="true"
      />
      <div class="flex min-w-[8rem] flex-[1_1_0%] flex-col">
        <span class="truncate font-medium" :class="entry.active ? '' : 'text-muted'" :title="entry.current_name ?? entry.name">{{ label }}</span>
        <span v-if="entry.missing" class="flex items-center gap-1 text-xs text-warning" :title="t('stacks.missingHint')">
          <AppIcon name="alert" :size="12" class="flex-none" /><span class="truncate">{{ t('stacks.missing') }}</span><span class="sr-only">. {{ t('stacks.missingHint') }}</span>
        </span>
        <span v-else class="flex items-center gap-1 text-xs text-muted">
          <span v-if="entry.text_encoder === false" class="lm-badge flex-none" :title="t('stacks.noClipHint')" :data-testid="`stack-row-${index}-no-clip`">{{ t('stacks.noClip') }}<span class="sr-only">. {{ t('stacks.noClipHint') }}</span></span>
          <span class="truncate">{{ entry.base_model || entry.name }}</span>
        </span>
      </div>
      <button
        v-if="entry.trigger_words.length"
        ref="wordsToggle"
        type="button"
        class="lm-row flex min-h-[40px] min-w-[7.5rem] flex-[1.2_1_0%] cursor-pointer flex-col justify-center px-2 py-px text-left @max-[30rem]:basis-full phone:min-h-touch"
        :class="wordsOpen ? 'bg-sunken' : ''"
        :aria-expanded="wordsOpen"
        :aria-controls="`stack-row-${index}-words`"
        :aria-label="t('stacks.words.toggle', { name: label, ...count })"
        :title="summary"
        :data-testid="`stack-row-${index}-words-toggle`"
        @click="emit('toggle-words')"
      >
        <span class="flex items-center gap-1 text-xs tabular-nums">
          <AppIcon name="tag" :size="12" class="flex-none text-muted" />{{ t('stacks.words.count', count) }}
          <AppIcon name="chevronDown" :size="12" class="flex-none text-muted" :class="wordsOpen ? '' : '-rotate-90'" />
        </span>
        <span class="w-full truncate text-xs text-muted" :data-testid="`stack-row-${index}-words-summary`">{{ summary }}</span>
      </button>
      <div class="flex flex-wrap items-end justify-between gap-x-3 gap-y-2 @max-[46rem]:basis-full @max-[46rem]:pl-[calc(40px+var(--lm-space-3))] @max-[30rem]:pl-0">
        <div class="flex items-end gap-1">
          <label class="flex flex-col text-xs text-muted">
            <span aria-hidden="true">{{ t('stacks.strengthShort') }}</span>
            <input
              :class="strengthInput"
              type="number"
              step="0.05"
              :value="entry.strength"
              :aria-label="t('stacks.strengthOf', { name: label })"
              :data-testid="`stack-row-${index}-strength`"
              @change="onNumber($event, 'strength')"
            />
          </label>
          <button
            type="button"
            :class="[iconButton, unlinked ? 'text-muted' : 'text-accent']"
            :aria-pressed="!unlinked"
            :aria-label="t('stacks.link', { name: label })"
            :title="t('stacks.link', { name: label })"
            :data-testid="`stack-row-${index}-link`"
            @click="emit('link')"
          >
            <AppIcon name="link" :size="14" />
          </button>
          <label class="flex flex-col text-xs text-muted">
            <span aria-hidden="true">{{ t('stacks.clipShort') }}</span>
            <input
              :class="strengthInput"
              type="number"
              step="0.05"
              :value="entry.clip_strength"
              :disabled="!unlinked"
              :aria-label="t('stacks.clipStrengthOf', { name: label })"
              :data-testid="`stack-row-${index}-clip`"
              @change="onNumber($event, 'clip')"
            />
          </label>
        </div>
        <div class="ml-auto flex flex-none items-center">
          <button :id="`stack-row-${index}-up`" type="button" :class="iconButton" :disabled="index === 0" :aria-label="t('stacks.moveUp', { name: label })" :title="t('stacks.moveUp', { name: label })" @click="emit('move', 'up')">
            <AppIcon name="arrowUp" :size="14" />
          </button>
          <button
            :id="`stack-row-${index}-down`"
            type="button"
            :class="iconButton"
            :disabled="index === total - 1"
            :aria-label="t('stacks.moveDown', { name: label })"
            :title="t('stacks.moveDown', { name: label })"
            @click="emit('move', 'down')"
          >
            <AppIcon name="arrowDown" :size="14" />
          </button>
          <button :id="`stack-row-${index}-remove`" type="button" :class="iconButton" :aria-label="t('stacks.remove', { name: label })" :title="t('stacks.remove', { name: label })" @click="emit('remove')">
            <AppIcon name="close" :size="14" />
          </button>
        </div>
      </div>
    </div>
    <StackWordsEditor
      v-if="entry.trigger_words.length && wordsOpen"
      :panel-id="`stack-row-${index}-words`"
      class="rounded-b-md"
      :entry="entry"
      :name="label"
      :data-testid="`stack-row-${index}-words`"
      @change="emit('words', $event)"
      @forget="emit('forget')"
      @close="closeWords"
    />
  </li>
</template>
