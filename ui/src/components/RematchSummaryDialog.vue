<script setup lang="ts">
/**
 * What a re-match run did: the state line, four counts, the file-name matches to review (each with Undo through the
 * restore routes) and a text report. Hosted once in App.vue and opened through `rematchSummary`.
 */
import { computed, ref, watch } from 'vue'
import ModalShell from './ModalShell.vue'
import AppIcon from './AppIcon.vue'
import { recipesApi } from '@/api/recipes'
import { rematchSummary } from '@/composables/useRematch'
import { copyText, useToasts } from '@/composables/useFeedback'
import { reportText, summaryState, type RematchSummary } from '@/utils/rematch'
import { t, type MessageKey } from '@/i18n'

const props = defineProps<{ summary: RematchSummary }>()
const toasts = useToasts()
const id = `rematch-summary-${Math.random().toString(36).slice(2, 8)}`
const undone = ref<Set<number>>(new Set())
const undoing = ref<number | null>(null)

watch(() => props.summary, () => (undone.value = new Set()))

const state = computed(() => summaryState(props.summary))
const headline = computed(() => t(`rematch.summary.${state.value}` as MessageKey, { entries: props.summary.matchedEntries }))
const tiles = computed(() => [
  { key: 'matched', label: t('rematch.stat.matched'), value: props.summary.matchedEntries },
  { key: 'review', label: t('rematch.stat.review'), value: props.summary.l4Matches.length },
  { key: 'unresolved', label: t('rematch.stat.unresolved'), value: props.summary.unresolvedEntries },
  { key: 'errors', label: t('rematch.stat.errors'), value: props.summary.errors },
])

async function undo(index: number): Promise<void> {
  const match = props.summary.l4Matches[index]
  if (!match || undoing.value !== null || undone.value.has(index)) return
  undoing.value = index
  try {
    if (match.type === 'checkpoint') await recipesApi.restoreCheckpoint(match.recipe_id)
    else await recipesApi.restore(match.recipe_id, match.lora_index ?? 0)
    undone.value = new Set([...undone.value, index])
  } catch (error) {
    toasts.error(t('rematch.undoFailed', { error: (error as Error).message }))
  } finally {
    undoing.value = null
  }
}

async function copyReport(): Promise<void> {
  if (await copyText(reportText(props.summary, undone.value))) toasts.brief(t('rematch.reportCopied'))
  else toasts.error(t('common.copyFailed'))
}

const close = () => (rematchSummary.value = null)
</script>

<template>
  <ModalShell :title="t('rematch.summary.title')" :title-id="`${id}-title`" wide @close="close">
    <div class="flex min-h-0 flex-col gap-4 overflow-y-auto px-5 pb-5" data-testid="rematch-summary" :data-state="state">
      <p class="flex items-center gap-2 text-sm font-medium" role="status">
        <AppIcon :name="state === 'success' ? 'check' : 'alert'" :size="16" :class="state === 'error' ? 'text-danger' : ''" />
        <span>{{ headline }}</span>
        <span class="ml-auto text-xs text-muted tabular-nums">{{ summary.matchedRecipes }}/{{ summary.total }}</span>
      </p>
      <p v-if="summary.cancelled" class="text-xs text-muted" data-testid="rematch-cancelled">{{ t('rematch.cancelledNote') }}</p>

      <dl class="grid grid-cols-4 gap-2 phone:grid-cols-2">
        <div v-for="tile in tiles" :key="tile.key" class="flex flex-col gap-1 rounded-md hairline border-border p-3" :data-tile="tile.key">
          <dt class="text-xs text-muted">{{ tile.label }}</dt>
          <dd class="text-xl font-bold tabular-nums">{{ tile.value }}</dd>
        </div>
      </dl>

      <section v-if="summary.l4Matches.length" :aria-label="t('rematch.review', { count: summary.l4Matches.length })" data-testid="rematch-review">
        <h3 class="lm-overline mb-1">{{ t('rematch.review', { count: summary.l4Matches.length }) }}</h3>
        <p class="lm-hint mb-2">{{ t('rematch.reviewHint') }}</p>
        <ul class="flex max-h-[min(320px,40vh)] flex-col overflow-y-auto rounded-md hairline border-border bg-surface text-sm">
          <li
            v-for="(match, index) in summary.l4Matches"
            :key="index"
            class="flex items-center gap-3 hairline-b border-border px-3 py-2 last:border-b-0"
            :data-row="index"
            :data-undone="undone.has(index) || undefined"
          >
            <div class="grid min-w-0 flex-1 gap-[2px]">
              <span class="font-medium wrap-anywhere">{{ summary.titles[match.recipe_id] ?? match.recipe_id }}</span>
              <span class="text-xs text-muted wrap-anywhere">{{ match.entry }}</span>
              <span class="lm-mono text-xs wrap-anywhere">{{ match.file_name }}</span>
            </div>
            <button type="button" class="lm-btn lm-btn--sm flex-none" :disabled="undone.has(index) || undoing !== null" @click="undo(index)">
              {{ undone.has(index) ? t('rematch.undone') : t('rematch.undo') }}
            </button>
          </li>
        </ul>
      </section>

      <div class="flex justify-end gap-2">
        <button type="button" class="lm-btn" @click="copyReport"><AppIcon name="copy" :size="14" />{{ t('rematch.copyReport') }}</button>
        <button type="button" class="lm-btn lm-btn--primary" @click="close">{{ t('common.close') }}</button>
      </div>
    </div>
  </ModalShell>
</template>
