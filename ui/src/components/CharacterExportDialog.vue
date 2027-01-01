<script setup lang="ts">
/** Export: the character with its images as one file, without the metadata of the images unless the user keeps it. */
import { nextTick, onMounted, ref } from 'vue'
import ModalShell from './ModalShell.vue'
import { charactersApi, type Character } from '@/api/characters'
import { saveBlob } from '@/api/maintenance'
import { useToasts } from '@/composables/useFeedback'
import { formatBytes } from '@/utils/format'
import { filenameFromDisposition } from '@/utils/maintenance'
import { t } from '@/i18n'

const props = defineProps<{ character: Character }>()
const emit = defineEmits<{ close: [] }>()

const toasts = useToasts()
const metadata = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
const checkbox = ref<HTMLInputElement | null>(null)

onMounted(async () => {
  await nextTick()
  checkbox.value?.focus()
})

async function run(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    const { blob, disposition, headers } = await charactersApi.export(props.character.id, metadata.value)
    const name = filenameFromDisposition(disposition, 'character.zip')
    const skipped = Number(headers.get('X-MooBox-Skipped')) || 0
    saveBlob(blob, name)
    const done = t('characters.export.done', { name, size: formatBytes(blob.size) })
    if (skipped) toasts.warning(`${done}\n${t('characters.export.skipped', { count: skipped })}`)
    else toasts.success(done)
    emit('close')
  } catch (err) {
    error.value = t('characters.export.failed', { error: (err as Error).message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('characters.export.title', { name: character.name })" title-id="character-export-title" :busy="busy" @close="emit('close')">
    <form class="flex min-h-0 flex-1 flex-col" data-testid="character-export-dialog" @submit.prevent="run">
      <div class="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pb-4 text-sm">
        <p>{{ t('characters.export.contents') }}</p>
        <div>
          <label class="flex items-start gap-2 phone:min-h-touch">
            <input ref="checkbox" v-model="metadata" class="lm-check mt-1" type="checkbox" :disabled="busy" aria-describedby="character-export-hint" data-testid="character-export-metadata" />
            <span>{{ t('characters.export.metadata') }}</span>
          </label>
          <p id="character-export-hint" class="lm-hint">{{ t('characters.export.metadataHint') }}</p>
        </div>
        <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
        <button type="submit" class="lm-btn lm-btn--primary" :disabled="busy">{{ busy ? t('characters.export.busy') : t('characters.export') }}</button>
      </div>
    </form>
  </ModalShell>
</template>
