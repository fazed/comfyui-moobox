<script setup lang="ts">
/** A draft of a design, large. Left / Right show the others; a blurred draft shows after "Show". */
import { computed, ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import LazyMedia from '../LazyMedia.vue'
import { studioPictureUrl, type StudioPicture } from '@/api/studio'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { formatBytes } from '@/utils/format'
import { t } from '@/i18n'

const props = defineProps<{ design: string; title: string; pictures: StudioPicture[]; blurred: (picture: StudioPicture) => boolean }>()
const emit = defineEmits<{ close: [] }>()
const index = defineModel<number>('index', { required: true })

/** Ids of the drafts shown in spite of the blur setting; not remembered. */
const revealed = ref(new Set<string>())
const count = computed(() => props.pictures.length)
const picture = computed(() => props.pictures[index.value])
const hidden = computed(() => props.blurred(picture.value) && !revealed.value.has(picture.value.id))
const position = computed(() => ({ index: index.value + 1, count: count.value }))

function go(delta: number): void {
  index.value = Math.max(0, Math.min(count.value - 1, index.value + delta))
}

const navButton =
  'absolute top-1/2 z-2 inline-grid size-[44px] -translate-y-1/2 cursor-pointer place-items-center rounded-pill bg-scrim text-on-scrim hover:bg-accent hover:text-on-accent disabled:cursor-default disabled:opacity-0'
</script>

<template>
  <Dialog :open="true" @update:open="(open) => open || emit('close')">
    <DialogContent
      :show-close-button="false"
      class="flex h-[calc(100dvh-var(--lm-space-8))] w-[min(1100px,calc(100vw-var(--lm-space-8)))] max-w-none flex-col gap-0 overflow-hidden p-0 phone:h-dvh phone:w-screen phone:rounded-none phone:border-0"
      :aria-describedby="undefined"
      data-testid="studio-draft-viewer"
    >
      <div class="contents" @keydown.left.prevent="go(-1)" @keydown.right.prevent="go(1)">
        <header class="flex flex-none items-center gap-2 hairline-b border-border py-2 pr-2 pl-4">
          <DialogTitle as-child>
            <h2 class="min-w-0 flex-1 truncate text-md">{{ title }}</h2>
          </DialogTitle>
          <span class="text-xs text-muted tabular-nums" role="status">
            <span class="sr-only">{{ t('studio.drafts.label', position) }}</span><span aria-hidden="true">{{ t('lightbox.counter', position) }}</span>
          </span>
          <span class="text-xs text-muted tabular-nums phone:hidden">{{ t('characters.images.size', { width: picture.width, height: picture.height }) }} · {{ formatBytes(picture.size) }}</span>
          <a class="lm-btn lm-btn--ghost lm-btn--icon" :href="studioPictureUrl(design, picture.id)" target="_blank" rel="noopener noreferrer" :aria-label="t('lightbox.openOriginal')" :title="t('lightbox.openOriginal')">
            <AppIcon name="external" :size="16" />
          </a>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon" :aria-label="t('common.close')" @click="emit('close')"><AppIcon name="close" /></button>
        </header>
        <div class="relative min-h-0 flex-1 bg-sunken">
          <LazyMedia
            class="size-full"
            :media-class="['size-full object-contain', hidden && 'scale-110 blur-[24px]']"
            :src="studioPictureUrl(design, picture.id)"
            kind="image"
            :alt="t('studio.drafts.label', position)"
            loading="eager"
            retry
            :icon-size="40"
          />
          <button v-if="hidden" type="button" class="absolute inset-0 z-1 grid cursor-pointer place-items-center bg-transparent -outline-offset-2" @click="revealed = new Set(revealed).add(picture.id)">
            <span class="inline-flex min-h-control items-center gap-2 rounded-pill bg-scrim px-4 text-on-scrim"><AppIcon name="eye" :size="18" />{{ t('lightbox.showMature') }}</span>
          </button>
          <template v-if="count > 1">
            <button type="button" :class="[navButton, 'left-3']" :disabled="index <= 0" :aria-label="t('studio.drafts.previous')" @click="go(-1)"><AppIcon name="chevronLeft" :size="22" /></button>
            <button type="button" :class="[navButton, 'right-3']" :disabled="index >= count - 1" :aria-label="t('studio.drafts.next')" @click="go(1)"><AppIcon name="chevronRight" :size="22" /></button>
          </template>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>
