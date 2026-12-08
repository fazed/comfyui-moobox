<script setup lang="ts">
/**
 * Library-wide example-image download (background job on the server) with
 * pause / resume / stop, polled every 2 s while it runs. Uses the SAVED
 * folder and optimize setting, not unsaved edits.
 */
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { cleanupSummary, useExampleCleanup } from '@/composables/useExampleCleanup'
import { useExampleDownload } from '@/composables/useExampleImages'
import { copyText, useToasts } from '@/composables/useFeedback'
import AppIcon from '@/components/AppIcon.vue'
import { formatElapsed } from '@/utils/exampleImages'
import { t, type MessageKey } from '@/i18n'

const props = defineProps<{ savedPath: string; optimize: boolean }>()
const dl = useExampleDownload()
const { status, actionBusy } = dl
const running = computed(() => status.value.downloading)
const cleanup = useExampleCleanup()
const toasts = useToasts()

async function copyMoved(path: string): Promise<void> {
  if (await copyText(path)) toasts.brief(t('examples.pathCopied'))
}

onMounted(() => void dl.init())
onBeforeUnmount(() => dl.dispose())
void props
</script>

<template>
  <div class="flex flex-col gap-2">
    <p v-if="!savedPath" class="text-sm text-muted">{{ t('examples.needPath') }}</p>
    <div class="flex flex-wrap items-center gap-2">
      <button v-if="!running" type="button" class="lm-btn lm-btn--sm lm-btn--primary" :disabled="!savedPath || actionBusy" @click="dl.start(optimize)">{{ t('examples.allStart') }}</button>
      <template v-else>
        <button v-if="status.state === 'paused'" type="button" class="lm-btn lm-btn--sm" :disabled="actionBusy" @click="dl.resume()">{{ t('examples.resume') }}</button>
        <button v-else type="button" class="lm-btn lm-btn--sm" :disabled="actionBusy || status.state === 'stopping'" @click="dl.pause()">{{ t('examples.pause') }}</button>
        <button type="button" class="lm-btn lm-btn--sm lm-btn--danger" :disabled="actionBusy || status.state === 'stopping'" @click="dl.stop()">{{ t('examples.stop') }}</button>
      </template>
      <!-- The job state as text with a dot, not a badge that reads as a third button. -->
      <span class="inline-flex items-center gap-1 text-xs" :class="status.state === 'error' ? 'text-danger' : status.state === 'completed' ? 'text-success' : 'text-muted'" role="status">
        <span class="size-[6px] rounded-pill" :class="status.state === 'error' ? 'bg-danger' : status.state === 'completed' ? 'bg-success' : running ? 'bg-accent' : 'bg-border-strong'" aria-hidden="true"></span>
        {{ t(`examples.state.${status.state}` as MessageKey) }}
      </span>
    </div>
    <div v-if="running || status.total" class="flex flex-col gap-1" aria-live="polite">
      <div class="h-[8px] overflow-hidden rounded-pill bg-sunken" role="progressbar" :aria-valuenow="status.percent" aria-valuemin="0" aria-valuemax="100" :aria-label="t('examples.progress', { completed: status.completed, total: status.total })">
        <div class="h-full bg-accent transition-[width]" :style="{ width: `${status.percent}%` }"></div>
      </div>
      <p class="text-xs text-muted">
        {{ t('examples.progress', { completed: status.completed, total: status.total }) }}
        <template v-if="status.elapsedSeconds"> · {{ t('examples.elapsed', { time: formatElapsed(status.elapsedSeconds) }) }}</template>
        <template v-if="status.failed"> · {{ t('examples.failed', { count: status.failed, retryable: status.retryable }) }}</template>
      </p>
      <p v-if="status.current && running" class="truncate text-xs text-muted">{{ t('examples.current', { name: status.current }) }}</p>
      <ul v-if="status.errors.length" class="text-xs text-danger">
        <li v-for="(err, i) in status.errors" :key="i" class="wrap-anywhere">{{ err }}</li>
      </ul>
    </div>

    <div class="mt-2 flex flex-col gap-2 hairline-t border-border pt-3" data-testid="cleanup">
      <p class="text-xs text-muted">{{ t('cleanup.hint') }}</p>
      <div>
        <button type="button" class="lm-btn lm-btn--sm" :disabled="!savedPath || cleanup.busy.value || running" :aria-busy="cleanup.busy.value" @click="cleanup.run()">
          {{ cleanup.busy.value ? t('cleanup.running') : t('cleanup.button') }}
        </button>
      </div>
      <div v-if="cleanup.result.value" class="flex flex-col gap-1 text-xs" aria-live="polite" data-testid="cleanup-result">
        <p class="text-fg">{{ cleanupSummary(cleanup.result.value) }}</p>
        <p v-if="cleanup.result.value.skipped_non_hash" class="text-muted">{{ t('cleanup.skipped', { count: cleanup.result.value.skipped_non_hash }) }}</p>
        <p v-if="cleanup.result.value.moved_total && cleanup.result.value.deleted_root" class="flex flex-wrap items-center gap-2 text-muted">
          {{ t('cleanup.movedTo') }}
          <code class="font-mono wrap-anywhere">{{ cleanup.result.value.deleted_root }}</code>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm" @click="copyMoved(cleanup.result.value.deleted_root)">{{ t('cleanup.copyPath') }}</button>
        </p>
        <p v-if="cleanup.result.value.move_failures" class="flex items-center gap-1 text-warning" role="alert">
          <AppIcon name="alert" :size="12" class="flex-none" />{{ t('cleanup.failures', { count: cleanup.result.value.move_failures }) }}
        </p>
      </div>
      <p v-if="cleanup.error.value" class="flex items-center gap-1 text-xs text-danger" role="alert" data-testid="cleanup-error">
        <AppIcon name="alert" :size="12" class="flex-none" />{{ cleanup.error.value }}
      </p>
    </div>
  </div>
</template>
