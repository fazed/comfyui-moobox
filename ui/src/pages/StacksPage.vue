<script setup lang="ts">
/**
 * Preset Stacks: the stored stacks on the left (StackList: filter, sort, one compact row each), the open one on the
 * right. At tablet width and below the two do not fit side by side: the list shows until a stack is open, and the
 * editor has an "All stacks" button back to it. Every edit (strengths, the CLIP link, on / off, the trigger words of a
 * row, remove, reorder by dragging the handle or with the Up / Down buttons, adding through the LoRA search) is saved
 * at once with the stack's revision (composables/useStacks.ts). The bar at the bottom of the editor shows the trigger
 * words the stack outputs. The header pins the stack and edits its tags, saved like every other edit. Send to ComfyUI
 * always asks for the node and the mode (useSendToWorkflow.sendStack) and, once ComfyUI took it, counts as a use.
 * `?open=<id>` opens a stack and the URL follows the selection; without it a wide screen opens the stack that was
 * open last (remembered in this browser).
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '@/components/AppIcon.vue'
import InputDialog from '@/components/InputDialog.vue'
import PageShell from '@/components/PageShell.vue'
import SearchCombobox from '@/components/SearchCombobox.vue'
import StackEntryRow from '@/components/StackEntryRow.vue'
import StackList from '@/components/StackList.vue'
import StackTagsEditor from '@/components/StackTagsEditor.vue'
import StackWordsOutput from '@/components/StackWordsOutput.vue'
import StateBlock from '@/components/StateBlock.vue'
import { useRefreshHandler } from '@/composables/useRefresh'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { useStacks } from '@/composables/useStacks'
import { queryParam } from '@/config/navigation'
import { formatDateTime } from '@/utils/format'
import { entryLabel, moveEntry, nameError, STACK_LAST_KEY, STACK_MAX_ENTRIES, stackTags } from '@/utils/stacks'
import { readStorage, writeStorage } from '@/utils/storage'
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

const activeCount = computed(() => current.value?.entries.filter((entry) => entry.active && !entry.missing).length ?? 0)
const knownTags = computed(() => stackTags(stacks.stacks.value).map((entry) => entry.tag))
const missingCount = computed(() => current.value?.entries.filter((entry) => entry.missing).length ?? 0)

/** The stack that was open last, when it still exists and the list and the editor fit side by side. */
function lastOpened(): string | null {
  const id = readStorage(STACK_LAST_KEY)
  const narrow = window.matchMedia?.('(max-width: 900px)').matches
  return id && !narrow && stacks.stacks.value.some((stack) => stack.id === id) ? id : null
}

onMounted(async () => {
  await stacks.loadList()
  await stacks.select(openId.value || lastOpened())
})

watch(openId, (id) => {
  if (id !== (current.value?.id ?? '')) void stacks.select(id || null)
})

// A stack opened by the page itself (created, duplicated, restored by Undo) goes into the URL too.
watch(
  () => current.value?.id,
  (id) => {
    if (id) writeStorage(STACK_LAST_KEY, id)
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

/** Back to the list (tablet and phone): the stack is closed, so it is not opened again by itself. */
function close(): void {
  writeStorage(STACK_LAST_KEY, null)
  open(null)
}

async function onDelete(): Promise<void> {
  if (await stacks.remove()) close()
}

async function send(): Promise<void> {
  await stacks.settled()
  const stack = current.value
  if (stack && (await workflow.sendStack(stack.id, stack.name))) stacks.markUsed(stack.id, Date.now() / 1000)
}

function onAdd(option: SuggestOption): void {
  addQuery.value = ''
  if ((option.kind === 'item' || option.kind === 'recent') && !full.value) void stacks.addPaths([option.item.key])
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

    <div v-else class="grid grid-cols-[minmax(13rem,18rem)_minmax(0,1fr)] items-start gap-5 narrow:gap-4 tablet:grid-cols-1">
      <StackList
        class="sticky top-0 max-h-[calc(100dvh-11rem)] tablet:static tablet:max-h-none"
        :class="{ 'tablet:hidden': openId }"
        :stacks="stacks.stacks.value"
        :current-id="current?.id ?? null"
        @open="open"
        @pin="stacks.togglePin"
      />

      <div v-if="!current" class="flex min-w-0 flex-col items-start gap-3" :class="{ 'tablet:hidden': !openId }">
        <button v-if="openId" type="button" class="lm-btn lm-btn--sm hidden tablet:inline-flex phone:min-h-touch" @click="close">
          <AppIcon name="chevronLeft" :size="14" />{{ t('stacks.back') }}
        </button>
        <StateBlock v-if="stacks.detailLoading.value" class="self-stretch" kind="loading" compact />
        <StateBlock v-else-if="stacks.detailError.value" class="self-stretch" kind="missing" :message="stacks.detailError.value" compact />
        <p v-else class="lm-hint self-stretch py-6 text-center">{{ t('stacks.selectHint') }}</p>
      </div>

      <section v-else class="lm-panel flex min-w-0 flex-col gap-4 p-4 pb-0 phone:p-3 phone:pb-0" aria-labelledby="stack-title" data-testid="stack-editor">
        <header class="flex flex-col gap-1">
          <div class="flex flex-wrap items-center gap-2">
            <button type="button" class="lm-btn lm-btn--sm hidden tablet:inline-flex phone:mr-auto phone:min-h-touch" data-testid="stack-back" @click="close">
              <AppIcon name="chevronLeft" :size="14" />{{ t('stacks.back') }}
            </button>
            <h2 id="stack-title" class="min-w-0 flex-1 text-xl wrap-anywhere phone:order-last phone:basis-full">{{ current.name }}</h2>
            <span class="text-xs text-muted" role="status" aria-live="polite">{{ stacks.saving.value ? t('stacks.saving') : savedOnce ? t('stacks.saved') : '' }}</span>
            <button
              type="button"
              class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch"
              :class="current.pinned ? 'text-accent' : ''"
              :aria-pressed="current.pinned"
              :aria-label="t('stacks.pin', { name: current.name })"
              data-testid="stack-pin"
              @click="stacks.mark({ pinned: !current.pinned })"
            >
              <AppIcon name="star" :size="14" :filled="current.pinned" />{{ current.pinned ? t('stacks.pinnedShort') : t('stacks.pinShort') }}
            </button>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="stack-rename" @click="dialog = 'rename'">
              <AppIcon name="pencil" :size="14" />{{ t('stacks.rename') }}
            </button>
          </div>
          <p class="flex flex-wrap items-center gap-x-3 text-xs text-muted tabular-nums" data-testid="stack-summary">
            <span>{{ t('stacks.summary', { count: current.entries.length, on: activeCount }) }}</span>
            <span v-if="missingCount" class="flex items-center gap-1 text-warning"><AppIcon name="alert" :size="12" />{{ t('stacks.missingCount', { count: missingCount }) }}</span>
            <span>{{ t('stacks.edited', { date: formatDateTime(current.modified) }) }}</span>
            <span data-testid="stack-used">{{ current.last_used ? t('stacks.used', { date: formatDateTime(current.last_used) }) : t('stacks.neverUsed') }}</span>
          </p>
          <StackTagsEditor class="mt-1" :tags="current.tags" :suggestions="knownTags" @update="stacks.mark({ tags: $event })" />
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
          <SearchCombobox id="stack-add" v-model="addQuery" scope="loras" :label="t('stacks.addLabel')" :placeholder="t('stacks.addPlaceholder')" :max-tags="0" @choose="onAdd" />
          <p v-if="full" class="lm-hint">{{ t('stacks.full', { max: STACK_MAX_ENTRIES }) }}</p>
        </div>

        <p v-if="!current.entries.length" class="lm-hint">{{ t('stacks.noEntries') }}</p>
        <ol v-else class="@container flex flex-col gap-2" :aria-label="t('stacks.entries', { name: current.name })" data-testid="stack-entries">
          <StackEntryRow
            v-for="(entry, index) in current.entries"
            :key="entry.name"
            :entry="entry"
            :index="index"
            :total="current.entries.length"
            :unlinked="stacks.unlinked.value.has(entry.name)"
            :words-open="openWords.has(entry.name)"
            :drop-target="dropAt === index && dragFrom !== index"
            :armed="armed === index"
            :data-testid="`stack-row-${index}`"
            @dragstart="onDragStart(index, $event)"
            @dragover="dropAt = index"
            @drop="onDrop(index)"
            @dragend="endDrag"
            @arm="armed = $event ? index : null"
            @strength="stacks.setStrength(entry.name, $event)"
            @clip="stacks.setClipStrength(entry.name, $event)"
            @link="stacks.toggleLink(entry.name)"
            @active="stacks.updateEntry(entry.name, { active: $event })"
            @move="move(index, $event === 'up' ? index - 1 : index + 1, $event)"
            @remove="removeEntry(index)"
            @toggle-words="toggleWords(entry.name)"
            @words="stacks.setWords(entry.name, $event)"
            @forget="stacks.forgetAbsentWords(entry.name)"
          />
        </ol>
        <p class="sr-only" aria-live="polite">{{ announcement }}</p>

        <StackWordsOutput class="sticky bottom-0 z-10 -mx-4 mt-auto rounded-b-md px-4 py-3 phone:-mx-3 phone:px-3" :entries="current.entries" />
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
