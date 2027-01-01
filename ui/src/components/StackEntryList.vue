<script setup lang="ts">
/**
 * The LoRA rows of a preset stack or a character (StackEntryRow): reorder by dragging the handle or with the Up / Down
 * buttons, remove, and the trigger words that open below a row. Every change goes through the `editor` of the owner
 * (composables/useStackEntries.ts).
 */
import { nextTick, ref } from 'vue'
import StackEntryRow from './StackEntryRow.vue'
import type { StackEntryDetail } from '@/api/stacks'
import type { StackEntriesEditor } from '@/composables/useStackEntries'
import { entryLabel, moveEntry } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{
  entries: StackEntryDetail[]
  editor: StackEntriesEditor
  label: string
  /** Id of the search box that adds a LoRA: it gets the focus when the last row is removed. */
  addId: string
}>()

const announcement = ref('')
const dragFrom = ref<number | null>(null)
const dropAt = ref<number | null>(null)
/** The row whose handle is pressed: only that row is draggable, so the inputs keep their own pointer behaviour. */
const armed = ref<number | null>(null)
/** Names of the entries whose trigger words are shown; all start collapsed. */
const openWords = ref(new Set<string>())

async function move(from: number, to: number, focus?: 'up' | 'down'): Promise<void> {
  const entries = props.entries
  if (to < 0 || to >= entries.length || from === to) return
  const name = entryLabel(entries[from])
  void props.editor.edit((list) => moveEntry(list, from, to))
  announcement.value = t('stacks.moved', { name, position: to + 1, total: entries.length })
  if (!focus) return
  await nextTick()
  // At the first or last place the pressed button is disabled: the other one keeps the focus on the row.
  const edge = (focus === 'up' && to === 0) || (focus === 'down' && to === entries.length - 1)
  document.getElementById(`stack-row-${to}-${edge ? (focus === 'up' ? 'down' : 'up') : focus}`)?.focus()
}

function removeEntry(index: number): void {
  const entry = props.entries[index]
  if (!entry) return
  void props.editor.edit((list) => list.filter((item) => item.name !== entry.name))
  void nextTick(() => {
    const next = document.getElementById(`stack-row-${Math.min(index, props.entries.length - 1)}-remove`)
    ;(next ?? document.getElementById(props.addId))?.focus()
  })
}

function toggleWords(name: string): void {
  const next = new Set(openWords.value)
  if (!next.delete(name)) next.add(name)
  openWords.value = next
}

function onDragStart(index: number, event: DragEvent): void {
  dragFrom.value = index
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', String(index))
  }
}

function onDrop(index: number): void {
  if (dragFrom.value !== null) void move(dragFrom.value, index)
  endDrag()
}

function endDrag(): void {
  dragFrom.value = dropAt.value = armed.value = null
}
</script>

<template>
  <div>
    <ol class="@container flex flex-col gap-2" :aria-label="label" data-testid="stack-entries">
      <StackEntryRow
        v-for="(entry, index) in entries"
        :key="entry.name"
        :entry="entry"
        :index="index"
        :total="entries.length"
        :unlinked="editor.unlinked.value.has(entry.name)"
        :words-open="openWords.has(entry.name)"
        :drop-target="dropAt === index && dragFrom !== index"
        :armed="armed === index"
        :data-testid="`stack-row-${index}`"
        @dragstart="onDragStart(index, $event)"
        @dragover="dropAt = index"
        @drop="onDrop(index)"
        @dragend="endDrag"
        @arm="armed = $event ? index : null"
        @strength="editor.setStrength(entry.name, $event)"
        @clip="editor.setClipStrength(entry.name, $event)"
        @link="editor.toggleLink(entry.name)"
        @active="editor.updateEntry(entry.name, { active: $event })"
        @move="move(index, $event === 'up' ? index - 1 : index + 1, $event)"
        @remove="removeEntry(index)"
        @toggle-words="toggleWords(entry.name)"
        @words="editor.setWords(entry.name, $event)"
        @forget="editor.forgetAbsentWords(entry.name)"
      />
    </ol>
    <p class="sr-only" aria-live="polite">{{ announcement }}</p>
  </div>
</template>
