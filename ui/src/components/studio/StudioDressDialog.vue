<script setup lang="ts">
/** Dress the base in something else: a name and what the character wears. It makes a new sheet and draws its first picture. */
import { computed, nextTick, onMounted, ref } from 'vue'
import ModalShell from '../ModalShell.vue'
import TagPickerButton from '../TagPickerButton.vue'
import TagTextarea from '../TagTextarea.vue'
import type { StudioStore } from '@/composables/useStudio'
import { TAG_START } from '@/utils/characters'
import { nameError } from '@/utils/stacks'
import { MAX_WEAR } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore }>()
const emit = defineEmits<{ close: [] }>()

const name = ref('')
const wear = ref('')
const touched = ref(false)
const busy = ref(false)
const field = ref<HTMLInputElement | null>(null)

const problem = computed(() => nameError(name.value) ?? (wear.value.trim() ? null : t('studio.blocked.wear')))

onMounted(async () => {
  await nextTick()
  field.value?.focus()
})

async function submit(): Promise<void> {
  touched.value = true
  if (problem.value || busy.value) return
  busy.value = true
  try {
    await props.studio.dress(name.value.trim(), wear.value.trim())
    emit('close')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('studio.sheet.dress.title')" title-id="studio-dress-title" :busy="busy" @close="emit('close')">
    <form class="flex min-h-0 flex-1 flex-col" novalidate data-testid="studio-dress" @submit.prevent="submit">
      <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-4">
        <p class="text-sm text-muted">{{ t('studio.sheet.dress.hint') }}</p>
        <div class="flex flex-col">
          <label class="lm-label" for="studio-dress-name">{{ t('studio.sheet.dress.name') }}</label>
          <input id="studio-dress-name" ref="field" v-model="name" class="lm-input" autocomplete="off" maxlength="100" :disabled="busy" data-testid="studio-dress-name" />
        </div>
        <div class="flex flex-col">
          <div class="flex items-end justify-between gap-2">
            <label class="lm-label" for="studio-dress-wear">{{ t('studio.sheet.dress.wear') }}</label>
            <TagPickerButton :field="t('studio.sheet.dress.wear')" :text="wear" :max="MAX_WEAR" :slot-filter="TAG_START.outfit" :disabled="busy" @change="wear = $event" @leave="emit('close')" />
          </div>
          <TagTextarea id="studio-dress-wear" v-model="wear" class="min-h-[4.5rem]" :rows="3" :maxlength="MAX_WEAR" :disabled="busy" aria-describedby="studio-dress-wear-hint studio-dress-error" data-testid="studio-dress-wear" @leave="emit('close')" />
          <p id="studio-dress-wear-hint" class="lm-hint">{{ t('studio.sheet.dress.wear.hint') }}</p>
        </div>
        <p id="studio-dress-error" class="lm-error-text min-h-[1.2em]" role="alert">{{ touched ? (problem ?? '') : '' }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
        <button type="submit" class="lm-btn lm-btn--primary" :disabled="busy" data-testid="studio-dress-submit">{{ busy ? t('common.loading') : t('studio.sheet.dress.confirm') }}</button>
      </div>
    </form>
  </ModalShell>
</template>
