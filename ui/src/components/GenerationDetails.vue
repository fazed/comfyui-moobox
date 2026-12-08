<script setup lang="ts">
/**
 * Prompt, negative prompt (with copy buttons), the parameters as a label /
 * value grid, resources and "Copy all parameters" of one generation
 * (utils/generation.ts view). Shared by the details flyout, the example
 * lightbox and the recipe drawer; the `empty` slot renders when there is
 * nothing to show.
 */
import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import { copyText, useToasts } from '@/composables/useFeedback'
import type { GenerationView } from '@/utils/generation'
import { t } from '@/i18n'

const props = withDefaults(defineProps<{ view: GenerationView | null; showResources?: boolean }>(), { showResources: true })

const toasts = useToasts()
const blockTitle = 'mb-1 flex items-center justify-between gap-2 text-sm font-medium text-muted'
const copyButton = 'lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm text-muted hover:text-fg'
const textBlock = 'max-h-[220px] overflow-y-auto text-sm leading-normal whitespace-pre-wrap text-muted wrap-anywhere'

/** Prompt, negative prompt and the parameters as one text block (the usual "Negative prompt: … / Steps: …" layout). */
const allText = computed(() => {
  const view = props.view
  if (!view) return ''
  const lines: string[] = []
  if (view.prompt) lines.push(view.prompt)
  if (view.negativePrompt) lines.push(`${t('generation.negativePrompt')}: ${view.negativePrompt}`)
  if (view.params.length) lines.push(view.params.map((param) => `${t(param.label)}: ${param.value}`).join(', '))
  return lines.join('\n')
})

async function copy(value: string): Promise<void> {
  if (await copyText(value)) toasts.brief(t('common.copied'))
  else toasts.error(t('common.copyFailed'))
}
</script>

<template>
  <template v-if="view">
    <section v-if="view.prompt">
      <h3 :class="blockTitle">
        {{ t('generation.prompt') }}
        <button type="button" :class="copyButton" :aria-label="t('generation.copyPrompt')" :title="t('generation.copyPrompt')" @click="copy(view.prompt)">
          <AppIcon name="copy" :size="14" />
        </button>
      </h3>
      <p :class="textBlock">{{ view.prompt }}</p>
    </section>
    <section v-if="view.negativePrompt">
      <h3 :class="blockTitle">
        {{ t('generation.negativePrompt') }}
        <button type="button" :class="copyButton" :aria-label="t('generation.copyNegative')" :title="t('generation.copyNegative')" @click="copy(view.negativePrompt)">
          <AppIcon name="copy" :size="14" />
        </button>
      </h3>
      <p :class="textBlock">{{ view.negativePrompt }}</p>
    </section>
    <dl v-if="view.params.length" class="grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-3" :aria-label="t('generation.parameters')">
      <div v-for="param in view.params" :key="param.key" class="min-w-0">
        <dt class="text-xs text-muted">{{ t(param.label) }}</dt>
        <dd class="font-mono text-sm wrap-anywhere tabular-nums">{{ param.value }}</dd>
      </div>
    </dl>
    <section v-if="showResources && view.resources.length">
      <h3 :class="blockTitle">{{ t('generation.resources') }}</h3>
      <ul class="flex flex-col gap-1 text-sm">
        <li v-for="resource in view.resources" :key="`${resource.type}|${resource.name}`" class="flex items-baseline gap-2">
          <span class="lm-badge flex-none">{{ resource.type }}</span>
          <span class="min-w-0 flex-1 wrap-anywhere">{{ resource.name }}</span>
          <span v-if="resource.weight" class="font-mono text-xs text-muted tabular-nums">{{ resource.weight }}</span>
        </li>
      </ul>
    </section>
    <div v-if="allText" class="flex flex-wrap gap-2">
      <button type="button" class="lm-btn" data-testid="generation-copy-all" @click="copy(allText)">
        <AppIcon name="copy" :size="16" />{{ t('generation.copyAll') }}
      </button>
    </div>
  </template>
  <slot v-else name="empty" />
</template>
