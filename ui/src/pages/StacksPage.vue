<script setup lang="ts">
/**
 * Preset Stacks: the stored stacks on the left, the open one on the right. Every edit (strengths, the CLIP link, on /
 * off, the trigger words of a row, remove, reorder by dragging the handle or with the Up / Down buttons, adding through
 * the LoRA search) is saved
 * at once with the stack's revision (composables/useStacks.ts). Send to ComfyUI always asks for the node and the mode
 * (useSendToWorkflow.sendStack). `?open=<id>` opens a stack; the URL follows the selection.
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '@/components/AppIcon.vue'
import InputDialog from '@/components/InputDialog.vue'
import LazyMedia from '@/components/LazyMedia.vue'
import PageShell from '@/components/PageShell.vue'
import SearchCombobox from '@/components/SearchCombobox.vue'
import StateBlock from '@/components/StateBlock.vue'
import { useRefreshHandler } from '@/composables/useRefresh'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { useStacks } from '@/composables/useStacks'
import { queryParam } from '@/config/navigation'
import { withMountPrefix } from '@/utils/basePath'
import { entryLabel, moveEntry, nameError, STACK_MAX_ENTRIES, wordCount, wordGroups } from '@/utils/stacks'
import type { SuggestOption } from '@/utils/suggest'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const workflow = useSendToWorkflow()
const stacks = useStacks()
const { current } = stacks

const dialog = ref<'create' | 'rename' | null>(null)
const addQuery = ref('')
const announcement = ref('')
const savedOnce = ref(false)
const dragFrom = ref<number | null>(null)
const dropAt = ref<number | null>(null)
/** The row whose handle is pressed: only that row is draggable, so the inputs keep their own pointer behaviour. */
const armed = ref<number | null>(null)
/** Names of the entries whose trigger words are shown; all start collapsed. */
const openWords = ref(new Set<string>())

const openId = computed(() => queryParam(route.query.open))
const full = computed(() => (current.value?.entries.length ?? 0) >= STACK_MAX_ENTRIES)

onMounted(async () => {
  await stacks.loadList()
  await stacks.select(openId.value || null)
})

watch(openId, (id) => {
  if (id !== (current.value?.id ?? '')) void stacks.select(id || null)
})

// A stack opened by the page itself (created, duplicated, restored by Undo) goes into the URL too.
watch(
  () => current.value?.id,
  (id) => {
    if (id && id !== openId.value) open(id)
  },
)

watch(stacks.saving, (saving) => (savedOnce.value ||= saving))

useRefreshHandler({
  run: async () => {
    await stacks.reload()
    if (stacks.error.value) throw new Error(stacks.error.value)
  },
})

function open(id: string | null): void {
  void router.replace({ query: id ? { ...route.query, open: id } : {} })
}

async function onDelete(): Promise<void> {
  if (await stacks.remove()) open(null)
}

async function send(): Promise<void> {
  await stacks.settled()
  if (current.value) await workflow.sendStack(current.value.id, current.value.name)
}

function onAdd(option: SuggestOption): void {
  addQuery.value = ''
  if ((option.kind === 'item' || option.kind === 'recent') && !full.value) void stacks.addPaths([option.item.key])
}

function onNumber(event: Event, apply: (value: number) => void): void {
  const value = (event.target as HTMLInputElement).valueAsNumber
  if (Number.isFinite(value)) apply(value)
}

async function move(from: number, to: number, focus?: 'up' | 'down'): Promise<void> {
  const entries = current.value?.entries ?? []
  if (to < 0 || to >= entries.length || from === to) return
  const name = entryLabel(entries[from])
  void stacks.edit((list) => moveEntry(list, from, to))
  announcement.value = t('stacks.moved', { name, position: to + 1, total: entries.length })
  if (!focus) return
  await nextTick()
  // At the first or last place the pressed button is disabled: the other one keeps the focus on the row.
  const edge = (focus === 'up' && to === 0) || (focus === 'down' && to === entries.length - 1)
  document.getElementById(`stack-row-${to}-${edge ? (focus === 'up' ? 'down' : 'up') : focus}`)?.focus()
}

function removeEntry(index: number): void {
  const entry = current.value?.entries[index]
  if (!entry) return
  void stacks.edit((list) => list.filter((item) => item.name !== entry.name))
  void nextTick(() => {
    const next = document.getElementById(`stack-row-${Math.min(index, (current.value?.entries.length ?? 1) - 1)}-remove`)
    ;(next ?? document.getElementById('stack-add'))?.focus()
  })
}

function toggleWords(name: string): void {
  const next = new Set(openWords.value)
  if (!next.delete(name)) next.add(name)
  openWords.value = next
}

/** A group switched on again also switches on its only word, so a one-word pill always does what it shows. */
function switchGroup(name: string, index: number, active: boolean): void {
  void stacks.setWords(name, (groups) => {
    groups[index].active = active
    if (active && groups[index].items.length === 1) groups[index].items[0].active = true
  })
}

function switchWord(name: string, group: number, word: number): void {
  void stacks.setWords(name, (groups) => {
    groups[group].items[word].active = !groups[group].items[word].active
  })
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
  <PageShell :title="t('nav.stacks')">
    <template #description>{{ t('stacks.description') }}</template>
    <template #actions>
      <button type="button" class="lm-btn lm-btn--primary" data-testid="stack-new" @click="dialog = 'create'">
        <AppIcon name="plus" :size="16" />{{ t('stacks.new') }}
      </button>
    </template>

    <StateBlock v-if="stacks.loading.value" kind="loading" />
    <StateBlock v-else-if="stacks.error.value" kind="error" :message="t('stacks.loadFailed', { error: stacks.error.value })" @retry="stacks.reload()" />
    <StateBlock v-else-if="!stacks.stacks.value.length && !current" kind="empty" icon="stack" :title="t('stacks.emptyTitle')" :message="t('stacks.emptyMessage')">
      <button type="button" class="lm-btn lm-btn--primary" @click="dialog = 'create'"><AppIcon name="plus" :size="16" />{{ t('stacks.new') }}</button>
    </StateBlock>

    <div v-else class="grid grid-cols-[minmax(12rem,16rem)_minmax(0,1fr)] items-start gap-5 tablet:grid-cols-1">
      <nav :aria-label="t('stacks.list')" class="lm-panel flex flex-col gap-1 p-2" data-testid="stack-list">
        <button
          v-for="stack in stacks.stacks.value"
          :key="stack.id"
          type="button"
          class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center gap-2 px-3 py-1 text-left text-sm phone:min-h-touch"
          :class="{ 'is-selected': stack.id === current?.id }"
          :aria-current="stack.id === current?.id ? 'true' : undefined"
          @click="open(stack.id)"
        >
          <span class="min-w-0 flex-1 truncate">{{ stack.name }}</span>
          <span v-if="stack.missing" class="lm-badge lm-badge--warning flex-none tabular-nums" :title="t('stacks.missingCount', { count: stack.missing })">
            <AppIcon name="alert" :size="12" />{{ stack.missing }}<span class="sr-only">{{ t('stacks.missingCount', { count: stack.missing }) }}</span>
          </span>
          <span class="flex-none text-xs tabular-nums" :class="stack.id === current?.id ? '' : 'text-muted'">{{ stack.count }}</span>
        </button>
      </nav>

      <StateBlock v-if="stacks.detailLoading.value && !current" kind="loading" compact />
      <StateBlock v-else-if="stacks.detailError.value" kind="missing" :message="stacks.detailError.value" compact />
      <p v-else-if="!current" class="lm-hint py-6 text-center">{{ t('stacks.selectHint') }}</p>

      <section v-else class="lm-panel flex min-w-0 flex-col gap-4 p-4" aria-labelledby="stack-title" data-testid="stack-editor">
        <header class="flex flex-wrap items-center gap-2">
          <h2 id="stack-title" class="min-w-0 flex-1 text-xl wrap-anywhere">{{ current.name }}</h2>
          <span class="text-xs text-muted" role="status" aria-live="polite">{{ stacks.saving.value ? t('stacks.saving') : savedOnce ? t('stacks.saved') : '' }}</span>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm" @click="dialog = 'rename'"><AppIcon name="pencil" :size="14" />{{ t('stacks.rename') }}</button>
        </header>

        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="lm-btn lm-btn--primary" :disabled="!current.entries.length" data-testid="stack-send" @click="send">
            <AppIcon name="send" :size="16" />{{ t('stacks.send') }}
          </button>
          <button type="button" class="lm-btn" :disabled="!current.entries.length" data-testid="stack-copy" @click="stacks.copySyntax()">
            <AppIcon name="copy" :size="16" />{{ t('stacks.copySyntax') }}
          </button>
          <span class="flex-1" aria-hidden="true"></span>
          <button type="button" class="lm-btn lm-btn--ghost" data-testid="stack-duplicate" @click="stacks.duplicate()"><AppIcon name="files" :size="16" />{{ t('stacks.duplicate') }}</button>
          <button type="button" class="lm-btn lm-btn--ghost text-danger" data-testid="stack-delete" @click="onDelete"><AppIcon name="trash" :size="16" />{{ t('stacks.delete') }}</button>
        </div>

        <div class="flex flex-col gap-1">
          <SearchCombobox
            id="stack-add"
            v-model="addQuery"
            scope="loras"
            :label="t('stacks.addLabel')"
            :placeholder="t('stacks.addPlaceholder')"
            :max-tags="0"
            @choose="onAdd"
          />
          <p v-if="full" class="lm-hint">{{ t('stacks.full', { max: STACK_MAX_ENTRIES }) }}</p>
        </div>

        <p v-if="!current.entries.length" class="lm-hint">{{ t('stacks.noEntries') }}</p>
        <ol v-else class="flex flex-col gap-2" :aria-label="t('stacks.entries', { name: current.name })" data-testid="stack-entries">
          <li
            v-for="(entry, index) in current.entries"
            :key="entry.name"
            class="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md hairline p-2"
            :class="[entry.missing ? 'border-warning' : 'border-border', dropAt === index && dragFrom !== index ? 'bg-sunken' : '', !entry.active ? 'opacity-70' : '']"
            :draggable="armed === index"
            :data-testid="`stack-row-${index}`"
            @dragstart="onDragStart(index, $event)"
            @dragover.prevent="dropAt = index"
            @drop.prevent="onDrop(index)"
            @dragend="endDrag"
          >
            <span
              class="flex-none cursor-grab text-muted touch:hidden"
              :title="t('stacks.dragHandle', { name: entryLabel(entry) })"
              aria-hidden="true"
              @pointerdown="armed = index"
              @pointerup="armed = null"
            >
              <AppIcon name="grip" :size="16" />
            </span>
            <LazyMedia
              class="size-[40px] flex-none rounded-sm bg-sunken"
              media-class="size-full object-cover"
              :src="entry.preview_url ? withMountPrefix(entry.preview_url) : ''"
              :icon-size="18"
              aria-hidden="true"
            />
            <div class="flex min-w-[10rem] flex-1 flex-col">
              <span class="truncate font-medium" :title="entry.current_name ?? entry.name">{{ entryLabel(entry) }}</span>
              <span v-if="entry.missing" class="flex items-center gap-1 text-xs text-warning" :title="t('stacks.missingHint')">
                <AppIcon name="alert" :size="12" />{{ t('stacks.missing') }}<span class="sr-only">. {{ t('stacks.missingHint') }}</span>
              </span>
              <span v-else class="truncate text-xs text-muted">{{ entry.base_model || entry.name }}</span>
            </div>
            <button
              v-if="entry.trigger_words.length"
              type="button"
              class="lm-btn lm-btn--ghost lm-btn--sm flex-none tabular-nums phone:min-h-touch"
              :aria-expanded="openWords.has(entry.name)"
              :aria-controls="`stack-row-${index}-words`"
              :aria-label="t('stacks.words.toggle', { name: entryLabel(entry), ...wordCount(entry) })"
              :data-testid="`stack-row-${index}-words-toggle`"
              @click="toggleWords(entry.name)"
            >
              <AppIcon name="tag" :size="14" />{{ t('stacks.words.count', wordCount(entry)) }}
              <AppIcon name="chevronDown" :size="14" :class="openWords.has(entry.name) ? '' : '-rotate-90'" />
            </button>
            <div class="flex min-w-0 flex-wrap items-center gap-1">
              <label class="flex items-center gap-1 text-xs text-muted">
                <span aria-hidden="true">{{ t('stacks.strength') }}</span>
                <input
                  class="lm-input w-[4.75rem] tabular-nums"
                  type="number"
                  step="0.05"
                  :value="entry.strength"
                  :aria-label="t('stacks.strengthOf', { name: entryLabel(entry) })"
                  :data-testid="`stack-row-${index}-strength`"
                  @change="onNumber($event, (value) => stacks.setStrength(entry.name, value))"
                />
              </label>
              <button
                type="button"
                class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm"
                :class="stacks.unlinked.value.has(entry.name) ? 'text-muted' : 'text-accent'"
                :aria-pressed="!stacks.unlinked.value.has(entry.name)"
                :aria-label="t('stacks.link', { name: entryLabel(entry) })"
                :title="t('stacks.link', { name: entryLabel(entry) })"
                :data-testid="`stack-row-${index}-link`"
                @click="stacks.toggleLink(entry.name)"
              >
                <AppIcon name="link" :size="14" />
              </button>
              <label class="flex items-center gap-1 text-xs text-muted">
                <span aria-hidden="true">{{ t('stacks.clipStrength') }}</span>
                <input
                  class="lm-input w-[4.75rem] tabular-nums"
                  type="number"
                  step="0.05"
                  :value="entry.clip_strength"
                  :disabled="!stacks.unlinked.value.has(entry.name)"
                  :aria-label="t('stacks.clipStrengthOf', { name: entryLabel(entry) })"
                  :data-testid="`stack-row-${index}-clip`"
                  @change="onNumber($event, (value) => stacks.setClipStrength(entry.name, value))"
                />
              </label>
            </div>
            <div class="flex flex-none items-center gap-1">
              <input
                type="checkbox"
                role="switch"
                class="lm-switch"
                :checked="entry.active"
                :aria-checked="entry.active"
                :aria-label="t('stacks.active', { name: entryLabel(entry) })"
                :data-testid="`stack-row-${index}-active`"
                @change="stacks.updateEntry(entry.name, { active: ($event.target as HTMLInputElement).checked })"
              />
              <button
                :id="`stack-row-${index}-up`"
                type="button"
                class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm phone:min-h-touch phone:min-w-touch"
                :disabled="index === 0"
                :aria-label="t('stacks.moveUp', { name: entryLabel(entry) })"
                @click="move(index, index - 1, 'up')"
              >
                <AppIcon name="arrowUp" :size="14" />
              </button>
              <button
                :id="`stack-row-${index}-down`"
                type="button"
                class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm phone:min-h-touch phone:min-w-touch"
                :disabled="index === current.entries.length - 1"
                :aria-label="t('stacks.moveDown', { name: entryLabel(entry) })"
                @click="move(index, index + 1, 'down')"
              >
                <AppIcon name="arrowDown" :size="14" />
              </button>
              <button
                :id="`stack-row-${index}-remove`"
                type="button"
                class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm phone:min-h-touch phone:min-w-touch"
                :aria-label="t('stacks.remove', { name: entryLabel(entry) })"
                @click="removeEntry(index)"
              >
                <AppIcon name="close" :size="14" />
              </button>
            </div>
            <div
              v-if="entry.trigger_words.length && openWords.has(entry.name)"
              :id="`stack-row-${index}-words`"
              class="flex basis-full flex-col gap-2 hairline-t border-border pt-2"
              role="group"
              :aria-label="t('stacks.words.label', { name: entryLabel(entry) })"
              :data-testid="`stack-row-${index}-words`"
            >
              <div class="flex flex-wrap items-center gap-1">
                <template v-for="(group, g) in wordGroups(entry).groups" :key="g">
                  <button
                    v-if="group.items.length === 1"
                    type="button"
                    class="lm-chip h-[28px] px-3 text-sm phone:min-h-touch"
                    :class="{ 'lm-chip--active': group.active && group.items[0].active }"
                    :aria-pressed="group.active && group.items[0].active"
                    :aria-label="t('stacks.words.word', { text: group.text })"
                    @click="switchGroup(entry.name, g, !(group.active && group.items[0].active))"
                  >
                    <span class="truncate">{{ group.text }}</span>
                  </button>
                  <span
                    v-else
                    class="inline-flex max-w-full flex-wrap items-center gap-1 rounded-md hairline border-border px-1 py-[2px]"
                    :class="group.active ? '' : 'opacity-70'"
                    role="group"
                    :aria-label="t('stacks.words.group', { text: group.text })"
                  >
                    <input
                      type="checkbox"
                      role="switch"
                      class="lm-switch"
                      :checked="group.active"
                      :aria-checked="group.active"
                      :aria-label="t('stacks.words.groupSwitch', { text: group.text })"
                      @change="switchGroup(entry.name, g, ($event.target as HTMLInputElement).checked)"
                    />
                    <button
                      v-for="(word, w) in group.items"
                      :key="w"
                      type="button"
                      class="lm-chip h-[28px] px-3 text-sm phone:min-h-touch"
                      :class="{ 'lm-chip--active': group.active && word.active }"
                      :aria-pressed="word.active"
                      :aria-label="t('stacks.words.word', { text: word.text })"
                      @click="switchWord(entry.name, g, w)"
                    >
                      <span class="truncate">{{ word.text }}</span>
                    </button>
                  </span>
                </template>
              </div>
              <p class="lm-hint">{{ t('stacks.words.hint') }}</p>
              <p v-if="wordGroups(entry).absent.length" class="lm-hint flex flex-wrap items-center gap-2">
                {{ t('stacks.words.absent', { count: wordGroups(entry).absent.length }) }}
                <button
                  type="button"
                  class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch"
                  :aria-label="t('stacks.words.forgetLabel', { name: entryLabel(entry) })"
                  @click="stacks.forgetAbsentWords(entry.name)"
                >
                  {{ t('stacks.words.forget') }}
                </button>
              </p>
            </div>
          </li>
        </ol>
        <p class="sr-only" aria-live="polite">{{ announcement }}</p>
      </section>
    </div>

    <InputDialog
      v-if="dialog === 'create'"
      :title="t('stacks.newTitle')"
      :label="t('stacks.nameLabel')"
      :confirm-label="t('stacks.create')"
      :validate="nameError"
      :submit="stacks.create"
      @close="dialog = null"
    />
    <InputDialog
      v-if="dialog === 'rename' && current"
      :title="t('stacks.renameTitle')"
      :label="t('stacks.nameLabel')"
      :initial="current.name"
      :confirm-label="t('stacks.rename')"
      :validate="nameError"
      :submit="stacks.rename"
      @close="dialog = null"
    />
  </PageShell>
</template>
