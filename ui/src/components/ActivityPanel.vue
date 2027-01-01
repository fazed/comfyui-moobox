<script setup lang="ts">
/**
 * Activity centre (Activity dialog of the rail): what is running or just
 * finished (useActivity: scan, download queue, example images, bulk jobs,
 * fetch all) with progress, then this session's messages (the toast history;
 * a message keeps its action, an Undo only while it still works), then the
 * operation log ("History": finished moves, renames, deletes and bulk edits,
 * from the backend, with Restore for a delete that is still in Recently
 * deleted). Opening it marks the errors and warnings as read (the dot on the
 * rail's Activity button).
 */
import { onBeforeUnmount, onMounted } from 'vue'
import AppIcon, { type IconName } from './AppIcon.vue'
import { useActivity } from '@/composables/useActivity'
import { useOperationLog } from '@/composables/useOperationLog'
import type { ToastKind } from '@/composables/useFeedback'
import { formatDateTime } from '@/utils/format'
import { t, type MessageKey } from '@/i18n'

const emit = defineEmits<{ navigate: [] }>()
const { entries, finished, clearFinished, history, markRead, act, clearHistory, loadExamples } = useActivity()
// The example-image job runs on the server: read its state once (it keeps polling only while it runs).
const log = useOperationLog()
const opened = Date.now()
onMounted(() => {
  markRead()
  void loadExamples()
  void log.load()
})
onBeforeUnmount(markRead)
const ITEMS_SHOWN = 20

/** A record about character files only; the log itself names no kind. */
const isCharacter = (items: { source: string | null }[]) => items.length > 0 && items.every((item) => item.source?.endsWith('.character.json'))

const ICON: Record<ToastKind, IconName> = { info: 'sparkle', success: 'check', warning: 'alert', error: 'ban' }
</script>

<template>
  <div class="flex flex-col gap-5">
    <section aria-labelledby="activity-running-title">
      <div class="mb-2 flex items-center justify-between gap-2">
        <h3 id="activity-running-title" class="lm-overline">{{ t('activity.running') }}</h3>
        <button v-if="finished" type="button" class="lm-btn lm-btn--sm" data-testid="activity-clear-finished" @click="clearFinished()">{{ t('activity.clearFinished') }}</button>
      </div>
      <p v-if="!entries.length" class="text-sm text-muted">{{ t('activity.idle') }}</p>
      <ul v-else class="flex flex-col gap-2" data-testid="activity-list">
        <li v-for="entry in entries" :key="entry.id" class="grid gap-1 rounded-md hairline border-border bg-surface px-3 py-2 text-sm" :data-status="entry.status">
          <div class="flex items-center gap-2">
            <AppIcon :name="entry.icon" :size="16" class="flex-none" :class="entry.status === 'failed' ? 'text-danger' : 'text-muted'" />
            <span class="min-w-0 flex-1 font-medium wrap-anywhere">{{ entry.label }}</span>
            <button v-if="entry.cancel" type="button" class="lm-btn lm-btn--sm flex-none" @click="entry.cancel()">{{ t('common.cancel') }}</button>
            <RouterLink v-if="entry.to" :to="entry.to" class="flex-none text-xs" @click="emit('navigate')">{{ t('activity.open') }}</RouterLink>
          </div>
          <p v-if="entry.detail" class="text-xs whitespace-pre-line text-muted wrap-anywhere">{{ entry.detail }}</p>
          <div
            v-if="entry.status === 'running' || entry.status === 'paused'"
            class="h-[6px] overflow-hidden rounded-pill bg-sunken"
            role="progressbar"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="entry.percent ?? undefined"
            :aria-label="entry.label"
          >
            <div v-if="entry.percent === null" class="h-full w-full animate-skeleton bg-accent motion-reduce:animate-none"></div>
            <div v-else class="h-full bg-accent transition-[width]" :style="{ width: `${entry.percent}%` }"></div>
          </div>
        </li>
      </ul>
    </section>

    <section aria-labelledby="activity-messages-title">
      <div class="mb-1 flex items-center justify-between gap-2">
        <h3 id="activity-messages-title" class="lm-overline">{{ t('notifications.messages') }}</h3>
        <button v-if="history.length" type="button" class="lm-btn lm-btn--sm" data-testid="activity-clear-messages" @click="clearHistory()">{{ t('notifications.clear') }}</button>
      </div>
      <p class="lm-hint mb-2">{{ t('notifications.messagesIntro') }}</p>
      <p v-if="!history.length" class="text-sm text-muted">{{ t('notifications.empty') }}</p>
      <ul v-else class="flex flex-col">
        <li v-for="entry in history" :key="entry.id" class="flex items-start gap-3 hairline-b border-border py-2 text-sm last:border-b-0">
          <AppIcon :name="ICON[entry.kind]" :size="16" class="mt-px flex-none" :class="entry.kind === 'error' ? 'text-danger' : 'text-muted'" />
          <span class="min-w-0 flex-1 whitespace-pre-line wrap-anywhere">{{ entry.message }}<template v-if="entry.count > 1"> ({{ t('toast.times', { count: entry.count }) }})</template></span>
          <button
            v-if="entry.action && (!entry.action.until || entry.action.until > opened)"
            type="button"
            class="lm-btn lm-btn--sm flex-none"
            @click="act(entry.id)"
          >
            {{ entry.action.label }}
          </button>
          <time class="flex-none text-xs text-muted tabular-nums" :datetime="new Date(entry.at).toISOString()">{{ formatDateTime(entry.at) }}</time>
        </li>
      </ul>
    </section>

    <section aria-labelledby="activity-history-title">
      <h3 id="activity-history-title" class="lm-overline mb-1">{{ t('oplog.title') }}</h3>
      <p class="lm-hint mb-2">{{ t('oplog.intro') }}</p>
      <p v-if="log.error.value" class="lm-error-text text-sm" role="alert">{{ log.error.value }}</p>
      <p v-else-if="!log.enabled.value" class="text-sm text-muted">{{ t('oplog.off') }}</p>
      <p v-else-if="!log.entries.value.length && !log.loading.value" class="text-sm text-muted">{{ t('oplog.empty') }}</p>
      <ul v-else class="flex flex-col" data-testid="history-list">
        <li v-for="record in log.entries.value" :key="record.id" class="grid gap-1 hairline-b border-border py-2 text-sm last:border-b-0" :data-op="record.op">
          <div class="flex items-center gap-2">
            <span class="min-w-0 flex-1 font-medium">{{ t(`oplog.op.${record.op}` as MessageKey) }} <span v-if="isCharacter(record.items)" class="lm-badge">{{ t('trash.kind.character') }}</span></span>
            <button
              v-if="record.undo && log.restorable.value.has(record.undo.batch_id)"
              type="button"
              class="lm-btn lm-btn--sm"
              @click="log.restore(record)"
            >
              {{ t('oplog.restore') }}
            </button>
            <time class="flex-none text-xs text-muted tabular-nums" :datetime="new Date(record.ts * 1000).toISOString()">{{ formatDateTime(record.ts * 1000) }}</time>
          </div>
          <p class="text-xs text-muted">{{ t('oplog.summary', record.summary) }}</p>
          <details v-if="record.items.length" class="text-xs">
            <summary class="cursor-pointer text-muted">{{ t('oplog.files', { count: record.items.length }) }}</summary>
            <ul class="mt-1 flex flex-col gap-1">
              <li v-for="(item, index) in record.items.slice(0, ITEMS_SHOWN)" :key="index" class="wrap-anywhere" :class="item.status === 'failed' ? 'text-danger' : ''">
                <span class="lm-mono">{{ item.source }}</span>
                <template v-if="item.target && item.target !== item.source"> → <span class="lm-mono">{{ item.target }}</span></template>
                <template v-if="item.error">: {{ item.error }}</template>
              </li>
              <li v-if="record.items.length > ITEMS_SHOWN || record.items_truncated" class="text-muted">
                {{ record.items_truncated ? t('oplog.truncated', { count: record.items.length }) : t('plan.more', { count: record.items.length - ITEMS_SHOWN }) }}
              </li>
            </ul>
          </details>
        </li>
      </ul>
      <div v-if="log.enabled.value && (log.hasMore.value || log.entries.value.length)" class="mt-2 flex gap-2">
        <button v-if="log.hasMore.value" type="button" class="lm-btn lm-btn--sm" :disabled="log.loading.value" @click="log.more()">{{ t('oplog.more') }}</button>
        <button v-if="log.entries.value.length" type="button" class="lm-btn lm-btn--sm" @click="log.clear()">{{ t('oplog.clear') }}</button>
      </div>
    </section>
  </div>
</template>
