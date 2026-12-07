<script setup lang="ts">
/**
 * Target-node picker for "Send to ComfyUI" when the workflow has several LoRA
 * nodes. On the Reka UI Dialog, so it also opens above the details flyout;
 * Escape and an outside click cancel the pick. A preset stack send (`stack`)
 * adds the workflow and tab it targets and the Append / Prepend / Overwrite
 * choice, written back into `stack.mode`.
 */
import { computed, ref, watch } from 'vue'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { useNodePicker } from '@/composables/useSendToWorkflow'
import { nodeLabel, type StackSendMode } from '@/utils/workflow'
import { t } from '@/i18n'

const STACK_MODES: StackSendMode[] = ['append', 'prepend', 'replace']

const { pickerState } = useNodePicker()
const checked = ref<string[]>([])

const entries = computed(() =>
  Object.entries(pickerState.value?.nodes ?? {})
    .map(([key, node]) => ({ key, label: nodeLabel(node) }))
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true })),
)

watch(
  pickerState,
  (state) => {
    checked.value = state ? Object.keys(state.nodes).slice(0, 1) : []
  },
  { immediate: true },
)

function answer(keys: string[] | null): void {
  pickerState.value?.resolve(keys)
}
</script>

<template>
  <Dialog :open="!!pickerState" @update:open="(open) => open || answer(null)">
    <DialogContent
      :show-close-button="false"
      class="block w-[min(27.5rem,calc(100vw-var(--lm-space-8)))] max-w-none p-0"
      aria-labelledby="node-picker-title"
      :aria-describedby="undefined"
    >
      <form v-if="pickerState" class="flex max-h-[calc(100vh-var(--lm-space-8))] flex-col" @submit.prevent="answer(checked)">
        <DialogTitle as-child>
          <h2 id="node-picker-title" class="hairline-b border-border px-5 py-3 text-lg">
            {{ pickerState.labels?.title ?? t(pickerState.mode === 'replace' ? 'workflow.pickTitleReplace' : 'workflow.pickTitleAppend') }}
          </h2>
        </DialogTitle>
        <p class="px-5 pt-4 pb-3 text-sm text-muted">{{ t(pickerState.labels?.hint ?? 'workflow.pickHint') }}</p>
        <div v-if="pickerState.stack" class="flex flex-col gap-3 px-5 pb-4" data-testid="stack-send-options">
          <p class="text-sm">
            <span class="block font-medium wrap-anywhere">{{ t('stacks.sendTarget', { workflow: pickerState.stack.workflowName }) }}</span>
            <span class="text-muted">{{ pickerState.stack.tabCount > 1 ? t('stacks.sendTab', { count: pickerState.stack.tabCount }) : t('stacks.sendTabOne') }}</span>
          </p>
          <fieldset class="flex flex-col gap-2">
            <legend class="lm-label mb-1">{{ t('stacks.sendMode.legend') }}</legend>
            <div class="lm-seg self-start">
              <label v-for="mode in STACK_MODES" :key="mode">
                <input v-model="pickerState.stack.mode" type="radio" class="peer sr-only" name="stack-send-mode" :value="mode" />
                <span class="lm-seg__opt">{{ t(`stacks.sendMode.${mode}`) }}</span>
              </label>
            </div>
            <p v-if="pickerState.stack.mode === 'replace'" class="text-sm text-warning" data-testid="stack-send-warning">{{ t('stacks.sendMode.replaceWarning') }}</p>
          </fieldset>
        </div>
        <fieldset class="flex min-h-0 flex-col gap-1 overflow-y-auto px-5 pb-4">
          <legend class="sr-only">{{ t('workflow.pickLegend') }}</legend>
          <label v-for="entry in entries" :key="entry.key" class="lm-check lm-row px-2 py-1 text-sm">
            <input v-model="checked" type="checkbox" :value="entry.key" />
            <span class="wrap-anywhere">{{ entry.label }}</span>
          </label>
        </fieldset>
        <div class="flex flex-wrap justify-end gap-2 hairline-t border-border px-5 py-3">
          <button type="button" class="lm-btn" @click="answer(null)">{{ t('common.cancel') }}</button>
          <button type="button" class="lm-btn" @click="answer(entries.map((entry) => entry.key))">{{ t('workflow.sendAll') }}</button>
          <button type="submit" class="lm-btn lm-btn--primary" :disabled="!checked.length">{{ t('workflow.send') }}</button>
        </div>
      </form>
    </DialogContent>
  </Dialog>
</template>
