<script setup lang="ts">
/** One picture of a design, large. A blurred picture shows after "Show", as an image of a character does. */
import { ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import LazyMedia from '../LazyMedia.vue'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { t } from '@/i18n'

defineProps<{ title: string; src: string; blur: boolean }>()
const emit = defineEmits<{ close: [] }>()

/** Shown in spite of the blur; not remembered. */
const revealed = ref(false)
</script>

<template>
  <Dialog :open="true" @update:open="(open) => open || emit('close')">
    <DialogContent
      :show-close-button="false"
      class="flex h-[calc(100dvh-var(--lm-space-8))] w-[min(1100px,calc(100vw-var(--lm-space-8)))] max-w-none flex-col gap-0 overflow-hidden p-0 phone:h-dvh phone:w-screen phone:rounded-none phone:border-0"
      :aria-describedby="undefined"
      data-testid="studio-viewer"
    >
      <header class="flex flex-none items-center gap-2 hairline-b border-border py-2 pr-2 pl-4">
        <DialogTitle as-child>
          <h2 class="min-w-0 flex-1 truncate text-md">{{ title }}</h2>
        </DialogTitle>
        <a class="lm-btn lm-btn--ghost lm-btn--icon" :href="src" target="_blank" rel="noopener noreferrer" :aria-label="t('lightbox.openOriginal')" :title="t('lightbox.openOriginal')">
          <AppIcon name="external" :size="16" />
        </a>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon" :aria-label="t('common.close')" @click="emit('close')"><AppIcon name="close" /></button>
      </header>
      <div class="relative min-h-0 flex-1 bg-sunken">
        <LazyMedia class="size-full" :media-class="['size-full object-contain', blur && !revealed && 'scale-110 blur-[24px]']" :src="src" kind="image" :alt="title" loading="eager" retry :icon-size="40" />
        <button v-if="blur && !revealed" type="button" class="absolute inset-0 z-1 grid cursor-pointer place-items-center bg-transparent -outline-offset-2" data-testid="studio-viewer-show" @click="revealed = true">
          <span class="inline-flex min-h-control items-center gap-2 rounded-pill bg-scrim px-4 text-on-scrim"><AppIcon name="eye" :size="18" />{{ t('lightbox.showMature') }}</span>
        </button>
      </div>
    </DialogContent>
  </Dialog>
</template>
