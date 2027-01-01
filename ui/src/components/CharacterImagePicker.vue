<script setup lang="ts">
/** One image to start a character with: pick it, drop it or paste it. While this is shown, a drop anywhere on the page counts. */
import { ref } from 'vue'
import { useEventListener } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import { CHARACTER_IMAGE_ACCEPT } from '@/utils/characters'
import { t } from '@/i18n'

defineProps<{ busy: boolean }>()
const emit = defineEmits<{ pick: [file: File] }>()

const input = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

function take(files: FileList | File[] | null | undefined): void {
  if (files?.[0]) emit('pick', files[0])
}

function onPick(event: Event): void {
  const target = event.target as HTMLInputElement
  const files = [...(target.files ?? [])]
  target.value = ''
  take(files)
}

const hasFiles = (event: DragEvent) => !!event.dataTransfer?.types.includes('Files')

useEventListener(document, 'dragover', (event: DragEvent) => {
  if (!hasFiles(event)) return
  event.preventDefault()
  dragging.value = true
})
useEventListener(document, 'dragleave', (event: DragEvent) => {
  if (!event.relatedTarget) dragging.value = false
})
useEventListener(document, 'drop', (event: DragEvent) => {
  if (!hasFiles(event)) return
  event.preventDefault()
  dragging.value = false
  take(event.dataTransfer!.files)
})
useEventListener(document, 'paste', (event: ClipboardEvent) => {
  const files = [...(event.clipboardData?.files ?? [])].filter((file) => file.type.startsWith('image/'))
  if (!files.length) return
  event.preventDefault()
  take(files)
})
</script>

<template>
  <div
    class="flex min-h-[10rem] flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed p-4 text-center"
    :class="dragging ? 'border-accent bg-accent-soft' : 'border-border-strong bg-sunken'"
    :aria-busy="busy"
  >
    <button type="button" class="lm-btn phone:min-h-touch" aria-describedby="character-create-image-hint" data-testid="character-create-pick" @click="busy || input?.click()">
      <AppIcon name="image" :size="16" />{{ t('characters.create.pick') }}
    </button>
    <p id="character-create-image-hint" class="lm-hint">{{ t('characters.create.pickHint') }}</p>
    <p class="min-h-[1.2em] text-sm text-muted" role="status">{{ busy ? t('characters.create.reading') : '' }}</p>
    <input ref="input" type="file" class="hidden" :accept="CHARACTER_IMAGE_ACCEPT" :aria-label="t('characters.create.pick')" data-testid="character-create-image" @change="onPick" />
  </div>
</template>
