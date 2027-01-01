<script setup lang="ts">
/**
 * "Recently deleted" (GET /api/lm/trash): the deleted models, recipes and characters
 * that are still kept, newest first, with Restore, Delete forever and Empty trash.
 * Mounted by the rail (useTrashDialog). A restore re-reads the current page in
 * place (silent refresh: list, folder tree and counts) so restored models
 * reappear. Delete forever works per batch: rows deleted in the same bulk
 * operation are stored together and go together, which the confirm names.
 */
import { computed, onMounted, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import ModalShell from './ModalShell.vue'
import StateBlock from './StateBlock.vue'
import { trashApi } from '@/api/endpoints'
import { ApiError } from '@/api/http'
import type { TrashItem, TrashRestoreResult } from '@/api/types'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { UNDO_WINDOW_SECONDS } from '@/composables/useModelActions'
import { runRefresh } from '@/composables/useRefresh'
import { formatBytes } from '@/utils/format'
import { cardDomId, settingsTabPath } from '@/utils/settingsTabs'
import { daysText, deletedAgoText, expiresInText, itemsWord, summarizeRestore, trashRowKey } from '@/utils/trash'
import { t } from '@/i18n'

const emit = defineEmits<{ close: [] }>()

const PAGE_SIZE = 100
const toasts = useToasts()
const { confirm } = useConfirm()
const appSettings = useAppSettings()

const items = ref<TrashItem[]>([])
const retentionDays = ref(0)
const totalBytes = ref(0)
const loaded = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)
const shown = ref(PAGE_SIZE)
const selected = ref<Set<string>>(new Set())
const failures = ref<{ name: string; reason: string }[]>([])
const failureHeading = ref('')
const now = ref(Date.now() / 1000)

const visible = computed(() => items.value.slice(0, shown.value))
const selectedRows = computed(() => items.value.filter((row) => selected.value.has(trashRowKey(row))))
const allSelected = computed(() => items.value.length > 0 && selected.value.size === items.value.length)
const settingsLink = { path: settingsTabPath('maintenance'), hash: `#${cardDomId('trash')}` }

const label = (row: TrashItem) => row.name || row.file_name

async function load(): Promise<void> {
  if (loading.value) return
  loading.value = true
  error.value = null
  try {
    const response = await trashApi.list()
    items.value = response.items
    retentionDays.value = response.retention_days
    totalBytes.value = response.total_bytes
    now.value = Date.now() / 1000
    const present = new Set(response.items.map(trashRowKey))
    selected.value = new Set([...selected.value].filter((key) => present.has(key)))
    loaded.value = true
    // The delete confirms read the retention from the cached settings; keep it current (never seed an unloaded cache).
    if (appSettings.settings.value) appSettings.patch({ trash_retention_days: response.retention_days })
  } catch (failure) {
    error.value = (failure as Error).message
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())

function toggle(row: TrashItem): void {
  const next = new Set(selected.value)
  const key = trashRowKey(row)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  selected.value = next
}

function toggleAll(): void {
  selected.value = allSelected.value ? new Set() : new Set(items.value.map(trashRowKey))
}

async function restore(rows: TrashItem[]): Promise<void> {
  const targets = rows.filter((row) => row.restorable)
  if (busy.value || !targets.length) return
  busy.value = true
  failures.value = []
  const byBatch = new Map<string, string[]>()
  for (const row of targets) byBatch.set(row.batch_id, [...(byBatch.get(row.batch_id) ?? []), row.original_path])
  let results: TrashRestoreResult[] | null = null
  try {
    results = (await trashApi.restore([...byBatch].map(([batchId, paths]) => ({ batchId, paths })))).results
  } catch (failure) {
    // 404: none of the batches exists any more; the answer still carries the per-batch results.
    const payload = failure instanceof ApiError ? (failure.payload as { results?: TrashRestoreResult[] } | null) : null
    if (payload?.results?.length) results = payload.results
    else toasts.error(t('trash.restoreFailed', { error: (failure as Error).message || t('common.error') }))
  }
  if (results) {
    const summary = summarizeRestore(targets, results)
    const ok = summary.restored.length
    if (summary.failures.length) {
      failureHeading.value = ok
        ? t('trash.restorePartial', { ok, total: targets.length, items: itemsWord(targets.length) })
        : t('trash.restoreNone')
      failures.value = summary.failures
    }
    if (ok) {
      toasts.success(ok === 1 ? t('trash.restoredOne', { name: label(summary.restored[0]) }) : t('trash.restored', { count: ok, items: itemsWord(ok) }))
      void runRefresh({ silent: true })
    }
  }
  busy.value = false
  await load()
}

async function deleteForever(rows: TrashItem[]): Promise<void> {
  if (busy.value || !rows.length) return
  const batches = new Set(rows.map((row) => row.batch_id))
  const chosen = new Set(rows.map(trashRowKey))
  const siblings = items.value.filter((row) => batches.has(row.batch_id) && !chosen.has(trashRowKey(row)))
  const message = [t('trash.forever.message')]
  if (siblings.length) {
    message.push(t('trash.forever.siblings', { count: siblings.length, items: itemsWord(siblings.length), names: siblings.map(label).join(', ') }))
  }
  const ok = await confirm({
    title: rows.length === 1 ? t('trash.forever.titleOne', { name: label(rows[0]) }) : t('trash.forever.title', { count: rows.length, items: itemsWord(rows.length) }),
    message: message.join('\n\n'),
    confirmLabel: t('trash.forever.confirm'),
    danger: true,
  })
  if (!ok) return
  busy.value = true
  failures.value = []
  try {
    const response = await trashApi.purge({ batchIds: [...batches] })
    toasts.success(t('trash.forever.done', { count: response.purged, items: itemsWord(response.purged) }))
  } catch (failure) {
    toasts.error(t('trash.forever.failed', { error: (failure as Error).message || t('common.error') }))
  }
  busy.value = false
  await load()
}

async function emptyTrash(): Promise<void> {
  if (busy.value || !items.value.length) return
  const count = items.value.length
  const ok = await confirm({
    title: t('trash.emptyConfirm.title'),
    message: t('trash.emptyConfirm.message', { count, items: itemsWord(count), size: formatBytes(totalBytes.value) }),
    confirmLabel: t('trash.emptyConfirm.confirm'),
    danger: true,
  })
  if (!ok) return
  busy.value = true
  failures.value = []
  try {
    const response = await trashApi.purge({ all: true })
    toasts.success(t('trash.emptied', { count: response.purged, items: itemsWord(response.purged) }))
  } catch (failure) {
    toasts.error(t('trash.forever.failed', { error: (failure as Error).message || t('common.error') }))
  }
  busy.value = false
  await load()
}
</script>

<template>
  <ModalShell :title="t('trash.title')" title-id="trash-dialog-title" wide :busy="busy" @close="emit('close')">
    <div class="flex min-h-0 flex-col gap-3 px-5 pb-5" data-testid="trash-dialog">
      <div v-if="loaded" class="flex flex-col gap-1 text-sm">
        <p v-if="items.length" class="font-medium tabular-nums" data-testid="trash-summary">
          {{ t('trash.summary', { count: items.length, items: itemsWord(items.length), size: formatBytes(totalBytes) }) }}
        </p>
        <p v-if="retentionDays > 0" class="lm-hint">{{ t('trash.kept', { days: daysText(retentionDays) }) }}</p>
        <p v-else class="lm-hint" data-testid="trash-off">
          {{ t('trash.off', { seconds: UNDO_WINDOW_SECONDS }) }}
          <template v-if="items.length">{{ t('trash.offExisting') }}</template>
          <RouterLink :to="settingsLink" class="text-accent underline" @click="emit('close')">{{ t('trash.openSettings') }}</RouterLink>
        </p>
      </div>

      <div v-if="items.length" class="flex flex-wrap items-center gap-2" role="toolbar" :aria-label="t('trash.title')">
        <label class="mr-auto flex items-center gap-2 text-sm">
          <input class="lm-check" type="checkbox" :checked="allSelected" :disabled="busy" @change="toggleAll" />{{ t('trash.selectAll') }}
        </label>
        <button type="button" class="lm-btn lm-btn--sm" :disabled="busy || !selectedRows.some((row) => row.restorable)" @click="restore(selectedRows)">
          <AppIcon name="reload" :size="14" />{{ t('trash.restoreSelected', { count: selectedRows.filter((row) => row.restorable).length }) }}
        </button>
        <button type="button" class="lm-btn lm-btn--sm" :disabled="busy || !selectedRows.length" @click="deleteForever(selectedRows)">
          <AppIcon name="trash" :size="14" />{{ t('trash.deleteSelected', { count: selectedRows.length }) }}
        </button>
        <button type="button" class="lm-btn lm-btn--sm lm-btn--danger" :disabled="busy" @click="emptyTrash">
          <AppIcon name="trash" :size="14" />{{ t('trash.emptyAll') }}
        </button>
      </div>

      <div v-if="failures.length" class="rounded-md hairline border-border bg-sunken p-3 text-sm" role="alert" data-testid="trash-failures">
        <p class="font-medium">{{ failureHeading }}</p>
        <ul class="mt-1 list-disc pl-5">
          <li v-for="(failure, index) in failures" :key="index">{{ t('trash.failureLine', failure) }}</li>
        </ul>
      </div>

      <div class="flex min-h-0 flex-col gap-1 overflow-y-auto">
        <StateBlock v-if="error && !items.length" kind="error" :message="error" @retry="load" />
        <StateBlock v-else-if="loading && !loaded" kind="loading" />
        <StateBlock v-else-if="loaded && !items.length" kind="empty" icon="trash" :title="t('trash.empty')" :message="t('trash.emptyHint')" />
        <article
          v-for="(row, index) in visible"
          :key="trashRowKey(row)"
          class="flex items-start gap-3 rounded-md hairline border-border bg-surface p-2"
          :class="{ 'ring-selected': selected.has(trashRowKey(row)) }"
          data-testid="trash-row"
        >
          <input
            class="lm-check mt-1"
            type="checkbox"
            :checked="selected.has(trashRowKey(row))"
            :disabled="busy"
            :aria-label="t('trash.selectRow', { name: label(row) })"
            @change="toggle(row)"
          />
          <div class="min-w-0 flex-1">
            <p class="flex flex-wrap items-center gap-2">
              <span class="min-w-0 truncate text-sm font-bold">{{ label(row) }}</span>
              <span class="lm-badge">{{ t(`trash.kind.${row.kind}`) }}</span>
            </p>
            <!-- The file of a character is named after its id and lies in one folder: neither says anything here. -->
            <p v-if="row.kind !== 'character'" class="lm-mono text-xs text-muted wrap-anywhere">{{ row.file_name }}</p>
            <p class="text-xs text-muted">
              {{ [row.base_model, row.folder || (row.kind === 'character' ? '' : t('trash.rootFolder')), formatBytes(row.size), deletedAgoText(row.deleted_at, now), expiresInText(row.expires_at, now)].filter(Boolean).join(' · ') }}
            </p>
            <p v-if="!row.restorable" :id="`trash-why-${index}`" class="text-xs text-warning">{{ t('trash.notRestorable') }}</p>
          </div>
          <div class="flex flex-none items-center gap-1">
            <button
              type="button"
              class="lm-btn lm-btn--sm"
              :disabled="busy || !row.restorable"
              :aria-describedby="row.restorable ? undefined : `trash-why-${index}`"
              @click="restore([row])"
            >
              <AppIcon name="reload" :size="14" />{{ t('trash.restore') }}
            </button>
            <button
              type="button"
              class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm"
              :disabled="busy"
              :aria-label="t('trash.deleteForeverOne', { name: label(row) })"
              :title="t('trash.deleteForever')"
              @click="deleteForever([row])"
            >
              <AppIcon name="trash" :size="14" />
            </button>
          </div>
        </article>
        <button v-if="items.length > shown" type="button" class="lm-btn lm-btn--sm self-center" @click="shown += PAGE_SIZE">
          {{ t('trash.showMore', { count: Math.min(PAGE_SIZE, items.length - shown) }) }}
        </button>
      </div>
    </div>
  </ModalShell>
</template>
