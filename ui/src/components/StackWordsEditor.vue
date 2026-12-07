<script setup lang="ts">
/**
 * The trigger words of one LoRA of a preset stack, shown under its row. A group of several words is a line of its own
 * with a switch and its count; words that stand alone share a line. A word that is on carries a check mark, so on and
 * off do not differ by colour only. All on / All off / Invert change every word, or the words the filter shows; the
 * filter box appears for a LoRA with many words. Every change is one `change` for the page to save.
 */
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import type { StackEntryDetail, StackWordGroup } from '@/api/stacks'
import { setWords, wordCount, wordGroups } from '@/utils/stacks'
import { t } from '@/i18n'

/** A LoRA with more words than this gets the filter box. */
const FILTER_FROM = 8

interface Word {
  group: number
  index: number
  text: string
  on: boolean
}

interface Line {
  key: string
  /** The group of several words this line shows, or null for words that stand alone. */
  group: (StackWordGroup & { index: number; on: number }) | null
  words: Word[]
}

const props = defineProps<{ entry: StackEntryDetail; name: string; panelId: string }>()
const emit = defineEmits<{ change: [change: (groups: StackWordGroup[]) => void]; forget: []; close: [] }>()

const filter = ref('')
const view = computed(() => wordGroups(props.entry))
const count = computed(() => wordCount(props.entry))
const needle = computed(() => filter.value.trim().toLowerCase())

const lines = computed(() => {
  const result: Line[] = []
  view.value.groups.forEach((group, g) => {
    const words = group.items
      .map((item, w) => ({ group: g, index: w, text: item.text, on: group.active && item.active }))
      .filter((word) => word.text.toLowerCase().includes(needle.value))
    if (!words.length) return
    const last = result.at(-1)
    if (group.items.length > 1) result.push({ key: `g${g}`, group: { ...group, index: g, on: group.active ? group.items.filter((item) => item.active).length : 0 }, words })
    else if (last && !last.group) last.words.push(...words)
    else result.push({ key: `s${g}`, group: null, words })
  })
  return result
})
const shownWords = computed(() => new Set(lines.value.flatMap((line) => line.words.map((word) => `${word.group}:${word.index}`))))

/** Sets the shown words; the others keep what they are. */
function setShown(next: (current: boolean) => boolean): void {
  const shown = shownWords.value
  emit('change', (groups) => setWords(groups, (g, w, current) => (shown.has(`${g}:${w}`) ? next(current) : current)))
}

/** A group switched on again also switches on its only word, so a one-word pill always does what it shows. */
function switchGroup(index: number, active: boolean): void {
  emit('change', (groups) => {
    groups[index].active = active
    if (active && groups[index].items.length === 1) groups[index].items[0].active = true
  })
}

function switchWord(word: Word): void {
  if (view.value.groups[word.group].items.length === 1) switchGroup(word.group, !word.on)
  else emit('change', (groups) => (groups[word.group].items[word.index].active = !groups[word.group].items[word.index].active))
}

function onEscape(event: KeyboardEvent): void {
  if (filter.value) filter.value = ''
  else emit('close')
  event.stopPropagation()
}
</script>

<template>
  <div :id="panelId" class="flex flex-col gap-2 hairline-t border-border bg-sunken p-3" role="group" :aria-label="t('stacks.words.label', { name })" @keydown.esc="onEscape">
    <div class="flex flex-wrap items-center gap-2">
      <input
        v-if="count.total > FILTER_FROM"
        v-model="filter"
        type="text"
        class="lm-input min-h-control-sm w-[12rem] px-2 text-xs phone:min-h-touch phone:w-full"
        autocomplete="off"
        spellcheck="false"
        :aria-label="t('stacks.words.filter', { name })"
        :placeholder="t('stacks.words.filterPlaceholder')"
        data-testid="stack-words-filter"
      />
      <span class="text-xs text-muted tabular-nums phone:hidden">{{ t('stacks.words.onOf', count) }}</span>
      <span class="flex-1" aria-hidden="true"></span>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :aria-label="t('stacks.words.allOnLabel', { name })" data-testid="stack-words-all-on" @click="setShown(() => true)">
        {{ t('stacks.words.allOn') }}
      </button>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :aria-label="t('stacks.words.allOffLabel', { name })" data-testid="stack-words-all-off" @click="setShown(() => false)">
        {{ t('stacks.words.allOff') }}
      </button>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :aria-label="t('stacks.words.invertLabel', { name })" data-testid="stack-words-invert" @click="setShown((current) => !current)">
        {{ t('stacks.words.invert') }}
      </button>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm phone:min-h-touch phone:min-w-touch" :aria-label="t('stacks.words.closeLabel', { name })" :title="t('stacks.words.close')" @click="emit('close')">
        <AppIcon name="close" :size="14" />
      </button>
    </div>
    <p v-if="needle && lines.length" class="text-xs text-muted">{{ t('stacks.words.shown', { count: shownWords.size }) }}</p>
    <p v-if="!lines.length" class="py-2 text-sm text-muted" role="status">{{ t('stacks.words.noMatch') }}</p>

    <ul class="flex flex-col">
      <li
        v-for="line in lines"
        :key="line.key"
        class="flex items-start gap-3 border-border py-2 not-first:hairline-t phone:flex-col phone:gap-2"
        :role="line.group ? 'group' : undefined"
        :aria-label="line.group ? t('stacks.words.group', { text: line.group.text }) : undefined"
      >
        <div class="flex min-h-[28px] w-[7.5rem] flex-none items-center gap-2 text-xs text-muted phone:w-full">
          <template v-if="line.group">
            <input
              type="checkbox"
              role="switch"
              class="lm-switch"
              :checked="line.group.active"
              :aria-checked="line.group.active"
              :aria-label="t('stacks.words.groupSwitch', { text: line.group.text })"
              @change="switchGroup(line.group.index, ($event.target as HTMLInputElement).checked)"
            />
            <span class="tabular-nums">{{ t('stacks.words.groupName') }} {{ line.group.on }}/{{ line.group.items.length }}</span>
          </template>
          <span v-else>{{ t('stacks.words.single') }}</span>
        </div>
        <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1" :title="line.group && !line.group.active ? t('stacks.words.groupOff') : undefined">
          <button
            v-for="word in line.words"
            :key="word.index + ':' + word.group"
            type="button"
            class="lm-chip h-[28px] px-2 text-sm disabled:cursor-not-allowed phone:min-h-touch phone:px-3"
            :class="word.on ? 'lm-chip--active font-medium' : 'border-dashed text-muted'"
            :aria-pressed="line.group ? view.groups[word.group].items[word.index].active : word.on"
            :aria-label="t('stacks.words.word', { text: word.text })"
            :disabled="!!line.group && !line.group.active"
            @click="switchWord(word)"
          >
            <AppIcon name="check" :size="12" class="flex-none" :class="word.on ? '' : 'invisible'" />
            <span class="truncate">{{ word.text }}</span>
          </button>
        </div>
      </li>
    </ul>

    <p v-if="view.absent.length" class="flex flex-wrap items-center gap-2 text-xs text-muted">
      <AppIcon name="clock" :size="14" class="flex-none" />
      <span>{{ t('stacks.words.absent', { count: view.absent.length }) }}</span>
      <span class="max-w-full truncate italic" :title="view.absent.map((group) => group.text).join(',, ')">{{ view.absent.map((group) => group.text).join(',, ') }}</span>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :aria-label="t('stacks.words.forgetLabel', { name })" @click="emit('forget')">
        {{ t('stacks.words.forget') }}
      </button>
    </p>
  </div>
</template>
