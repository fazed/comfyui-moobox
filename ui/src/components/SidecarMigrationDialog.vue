<script setup lang="ts">
/**
 * Result of a metadata move: four counts, the problems per model (when any), the central folder with Open and
 * Copy. A run with problems is not an error screen: what moved stays moved, the list says what did not.
 */
import { computed } from 'vue'
import ModalShell from './ModalShell.vue'
import type { SidecarMigrationResult } from '@/api/maintenance'
import { copyText, useToasts } from '@/composables/useFeedback'
import { t } from '@/i18n'

const props = defineProps<{ result: SidecarMigrationResult; openFolder: () => Promise<void> }>()
const emit = defineEmits<{ close: [] }>()
const toasts = useToasts()
const id = `sidecar-result-${Math.random().toString(36).slice(2, 8)}`

const tiles = computed(() => [
  { key: 'moved', label: t('sidecar.result.moved'), value: props.result.moved },
  { key: 'models', label: t(props.result.direction === 'relocate_root' ? 'sidecar.result.files' : 'sidecar.result.models'), value: props.result.models_total },
  { key: 'skipped', label: t('sidecar.result.skipped'), value: props.result.skipped },
  { key: 'conflicts', label: t('sidecar.result.conflicts'), value: props.result.conflicts },
])

async function copyRoot(): Promise<void> {
  if (await copyText(props.result.sidecar_root)) toasts.brief(t('sidecar.result.pathCopied'))
}
</script>

<template>
  <ModalShell :title="t(result.errors.length ? 'sidecar.result.titleErrors' : 'sidecar.result.title')" :title-id="`${id}-title`" @close="emit('close')">
    <div class="flex min-h-0 flex-col gap-4 overflow-y-auto px-5 pb-5" data-testid="sidecar-result">
      <dl class="grid grid-cols-4 gap-2 phone:grid-cols-2">
        <div v-for="tile in tiles" :key="tile.key" class="flex flex-col gap-1 rounded-md hairline border-border p-3" :data-tile="tile.key">
          <dt class="text-xs text-muted">{{ tile.label }}</dt>
          <dd class="text-xl font-bold tabular-nums">{{ tile.value }}</dd>
        </div>
      </dl>
      <p v-if="result.skipped" class="text-xs text-muted">{{ t('sidecar.result.skippedHint') }}</p>

      <section v-if="result.errors.length" :aria-label="t('sidecar.result.errors')" data-testid="sidecar-errors">
        <h3 class="lm-overline mb-1">{{ t('sidecar.result.errors') }}: {{ result.errors.length }}</h3>
        <ul class="flex max-h-[min(220px,30vh)] flex-col gap-1 overflow-y-auto rounded-md hairline border-border bg-surface p-2 text-xs">
          <li v-for="(problem, index) in result.errors" :key="index" class="grid gap-[2px] hairline-b border-border pb-1 last:border-b-0">
            <span class="font-medium wrap-anywhere">{{ problem.model }}</span>
            <span class="text-danger wrap-anywhere">{{ problem.error }}</span>
          </li>
        </ul>
      </section>

      <div v-if="result.sidecar_root" class="flex flex-col gap-1">
        <p class="text-xs text-muted">{{ t('sidecar.result.location') }}</p>
        <p class="lm-mono text-xs wrap-anywhere">{{ result.sidecar_root }}</p>
        <div class="flex flex-wrap gap-2">
          <button type="button" class="lm-btn lm-btn--sm" @click="openFolder()">{{ t('sidecar.openFolder') }}</button>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm" @click="copyRoot">{{ t('sidecar.result.copyPath') }}</button>
        </div>
      </div>

      <div class="flex justify-end">
        <button type="button" class="lm-btn lm-btn--primary" @click="emit('close')">{{ t('sidecar.result.close') }}</button>
      </div>
    </div>
  </ModalShell>
</template>
