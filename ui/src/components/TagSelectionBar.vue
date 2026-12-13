<script setup lang="ts">
/**
 * Selection bar of the Tag Explorer, in the footer of the page shell: the count, Send, Copy and Clear, with the copy
 * format underneath. The toasts move up by the room the bar takes (--lm-toast-lift, read by ToastHost.vue).
 */
import { onBeforeUnmount, ref } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import { t } from '@/i18n'

defineProps<{ count: number; hint: string }>()
const emit = defineEmits<{ send: []; copy: []; clear: [] }>()

const bar = ref<HTMLElement | null>(null)
const root = document.documentElement
useResizeObserver(bar, () => {
  const scroller = bar.value?.parentElement
  if (bar.value && scroller) root.style.setProperty('--lm-toast-lift', `${scroller.getBoundingClientRect().bottom - bar.value.getBoundingClientRect().top}px`)
})
onBeforeUnmount(() => root.style.removeProperty('--lm-toast-lift'))
</script>

<template>
  <div ref="bar" class="sticky bottom-0 z-10 mt-auto px-6 pb-4 phone:px-2 phone:pb-2">
    <div
      class="mx-auto flex w-fit max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-lg hairline border-border-strong bg-elevated py-1 pr-1 pl-4 shadow-lg phone:pl-3"
      role="toolbar"
      :aria-label="t('selection.toolbar', { count })"
      data-testid="tag-selection-bar"
    >
      <strong class="font-mono whitespace-nowrap tabular-nums" aria-live="polite">{{ t('library.selected', { count }) }}</strong>
      <button type="button" class="lm-btn lm-btn--primary lm-btn--sm phone:min-h-touch" aria-describedby="tag-copy-format" data-testid="tag-send" @click="emit('send')">
        <AppIcon name="send" :size="14" />{{ t('tags.send') }}
      </button>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" aria-describedby="tag-copy-format" data-testid="tag-copy" @click="emit('copy')">
        <AppIcon name="copy" :size="14" />{{ t('common.copy') }}
      </button>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="tag-clear" @click="emit('clear')">{{ t('tags.clear') }}</button>
      <p id="tag-copy-format" class="basis-full pr-3 pb-1 text-xs text-muted" data-testid="tag-copy-format">{{ hint }}</p>
    </div>
  </div>
</template>
