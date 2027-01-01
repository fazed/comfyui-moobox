<script setup lang="ts">
/**
 * The LoRAs of one character: the character itself, a piece of clothing, a part of the body. A draft loads them after
 * those of the style, and a picture takes only so many together, which the section says before one is drawn.
 */
import { computed } from 'vue'
import AppIcon from '../AppIcon.vue'
import StudioFilePicker from './StudioFilePicker.vue'
import { useModelThumbs } from '@/composables/useModelThumbs'
import { drawnLoras, type StudioLora } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{
  loras: StudioLora[]
  ofStyle: StudioLora[]
  /** How many LoRAs a picture takes; 0 while the manager did not say. */
  max: number
  /** The LoRA files of ComfyUI, with `ready` once it listed them. */
  files: string[]
  ready: boolean
  offline: boolean
}>()
const emit = defineEmits<{ update: [loras: StudioLora[]] }>()

const LIMIT = 10
const thumbs = useModelThumbs()

const total = computed(() => drawnLoras(props.ofStyle, props.loras).length)
const empty = computed(() => props.loras.filter((lora) => !lora.name).length)
const over = computed(() => (props.max ? Math.max(0, total.value - props.max) : 0))
const inStyle = (lora: StudioLora) => !!lora.name && drawnLoras(props.ofStyle, [lora]).length === props.ofStyle.length

const edit = (index: number, patch: Partial<StudioLora>) => emit('update', props.loras.map((lora, at) => (at === index ? { ...lora, ...patch } : lora)))
const remove = (index: number) => emit('update', props.loras.filter((_, at) => at !== index))

/** An emptied or unreadable field takes the strength back that it had. */
function setStrength(index: number, event: Event): void {
  const field = event.target as HTMLInputElement
  const value = field.value.trim() ? Number(field.value) : NaN
  const strength = Number.isFinite(value) ? Math.min(LIMIT, Math.max(-LIMIT, value)) : props.loras[index].strength
  field.value = String(strength)
  if (strength !== props.loras[index].strength) edit(index, { strength })
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-2" aria-labelledby="studio-look-loras-title" data-testid="studio-look-loras">
    <h3 id="studio-look-loras-title" class="lm-overline">{{ t('studio.look.loras') }}</h3>
    <div v-for="(lora, index) in loras" :key="index" class="grid grid-cols-[minmax(0,1fr)_6rem_auto] items-end gap-x-2 phone:grid-cols-[minmax(0,1fr)_auto] phone:gap-y-2" data-testid="studio-look-lora">
      <div class="flex min-w-0 flex-col phone:col-span-full">
        <label class="lm-label" :for="`studio-look-lora-${index}`">{{ t('studio.style.form.lora', { index: index + 1 }) }}</label>
        <StudioFilePicker :id="`studio-look-lora-${index}`" :model-value="lora.name" :files="files" folder="loras" :thumbs="thumbs" :ready="ready" :offline="offline" :data-testid="`studio-look-lora-${index}`" @update:model-value="edit(index, { name: $event })" />
      </div>
      <div class="flex flex-col">
        <label class="lm-label" :for="`studio-look-lora-${index}-strength`">{{ t('studio.style.form.strength') }}</label>
        <input :id="`studio-look-lora-${index}-strength`" type="number" class="lm-input phone:min-h-touch" :min="-LIMIT" :max="LIMIT" step="0.05" :value="lora.strength" :data-testid="`studio-look-lora-${index}-strength`" @change="setStrength(index, $event)" />
      </div>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon text-danger phone:min-h-touch phone:min-w-touch" :aria-label="t('studio.style.form.removeLora', { index: index + 1 })" :title="t('studio.style.form.removeLora', { index: index + 1 })" :data-testid="`studio-look-lora-${index}-remove`" @click="remove(index)">
        <AppIcon name="trash" :size="14" />
      </button>
      <p v-if="inStyle(lora)" class="lm-hint col-span-full" :data-testid="`studio-look-lora-${index}-in-style`">{{ t('studio.look.loras.inStyle') }}</p>
    </div>
    <div class="flex flex-wrap items-center gap-3">
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="total + empty >= max" data-testid="studio-look-lora-add" @click="emit('update', [...loras, { name: '', strength: 1 }])"><AppIcon name="plus" :size="14" />{{ t('studio.style.form.addLora') }}</button>
      <span v-if="max" class="text-xs text-muted">{{ t('studio.look.loras.room', { max, count: ofStyle.length }) }}</span>
    </div>
    <p v-if="over" class="flex items-start gap-2 text-sm text-warning" role="status" data-testid="studio-look-loras-over">
      <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="min-w-0">{{ t('studio.look.loras.over', { count: total, max, over }) }}</span>
    </p>
    <p class="lm-hint">{{ t('studio.look.loras.hint') }}</p>
  </section>
</template>
