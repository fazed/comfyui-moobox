<script setup lang="ts">
/**
 * The trigger words a preset stack outputs, kept in view at the bottom of the editor: it follows every switch of a
 * LoRA, a group or a word, shows two lines until it is opened and copies the whole text.
 */
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import type { StackEntryDetail } from '@/api/stacks'
import { copyText, useToasts } from '@/composables/useFeedback'
import { stackOutput } from '@/utils/stacks'
import { t } from '@/i18n'

/** Text longer than this may not fit the two lines, so it gets the Show all button. */
const LONG = 120

const props = defineProps<{ entries: StackEntryDetail[] }>()

const toasts = useToasts()
const expanded = ref(false)
const text = computed(() => stackOutput(props.entries))

async function copy(): Promise<void> {
  if (await copyText(text.value)) toasts.success(t('stacks.output.copied'))
  else toasts.error(t('common.copyFailed'))
}
</script>

<template>
  <section class="flex flex-col gap-1 hairline-t border-border bg-surface" aria-labelledby="stack-output-title" data-testid="stack-output">
    <div class="flex items-center gap-2">
      <AppIcon name="tag" :size="14" class="flex-none text-muted" />
      <h3 id="stack-output-title" class="flex-none text-sm font-medium">{{ t('stacks.output.title') }}</h3>
      <p class="min-w-0 flex-1 truncate text-xs text-muted phone:hidden" :title="t('stacks.output.hint')">{{ t('stacks.output.hint') }}</p>
      <span class="hidden flex-1 phone:block" aria-hidden="true"></span>
      <button
        v-if="text.length > LONG"
        type="button"
        class="lm-btn lm-btn--ghost lm-btn--sm flex-none phone:min-h-touch"
        :aria-expanded="expanded"
        aria-controls="stack-output-text"
        @click="expanded = !expanded"
      >
        {{ expanded ? t('stacks.output.less') : t('stacks.output.more') }}
      </button>
      <button type="button" class="lm-btn lm-btn--sm flex-none phone:min-h-touch" :disabled="!text" :aria-label="t('stacks.output.copyLabel')" data-testid="stack-output-copy" @click="copy">
        <AppIcon name="copy" :size="14" />{{ t('stacks.output.copy') }}
      </button>
    </div>
    <p
      id="stack-output-text"
      class="text-sm wrap-anywhere"
      :class="[text ? '' : 'text-muted', expanded ? 'max-h-[40vh] overflow-y-auto' : 'line-clamp-2']"
      data-testid="stack-output-text"
    >
      {{ text || t('stacks.output.empty') }}
    </p>
  </section>
</template>
