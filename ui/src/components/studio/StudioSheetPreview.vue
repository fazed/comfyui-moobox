<script setup lang="ts">
/**
 * Both sheets of a sheet as pictures: the reference sheet with only the views, and the design sheet with the blocks
 * Proportions and Colours below them. They are put together again when the pictures of the views, the layout, the
 * blocks or the look change; an answer that is older than the last request is dropped. The pictures are object URLs,
 * which are given back on every change and when the step goes.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from '../AppIcon.vue'
import type { StudioStore } from '@/composables/useStudio'
import { canvasBlob } from '@/utils/sheet'
import { pictureOf, viewIds, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore; sheet: StudioSheet; name: string; blur: boolean }>()

type Which = 'reference' | 'design'
const urls = ref<Record<Which, string>>({ reference: '', design: '' })
const which = ref<Which>('reference')
const busy = ref(false)
const failed = ref('')
const revealed = ref(false)
let request = 0

const blocks = computed(() => props.studio.state.value.blocks)
const drawn = computed(() => viewIds(props.sheet).map((view) => pictureOf(props.sheet, view)))
const shown = computed<Which>(() => (which.value === 'design' && urls.value.design ? 'design' : 'reference'))
const file = computed(() => `${(props.studio.name.value || props.name).trim() || 'sheet'} - ${props.name} - ${shown.value} sheet.png`.replace(/[\\/:*?"<>|]+/g, ' '))

function release(): void {
  for (const url of Object.values(urls.value)) if (url) URL.revokeObjectURL(url)
  urls.value = { reference: '', design: '' }
}

async function compose(): Promise<void> {
  const mine = ++request
  failed.value = ''
  if (!drawn.value.some(Boolean)) {
    busy.value = false
    release()
    return
  }
  busy.value = true
  let made: string[] = []
  try {
    const composed = await props.studio.compose(props.sheet)
    const blobs = await Promise.all([canvasBlob(composed.reference), composed.design ? canvasBlob(composed.design) : null])
    if (mine !== request) return
    made = blobs.map((blob) => (blob ? URL.createObjectURL(blob) : ''))
    release()
    urls.value = { reference: made[0], design: made[1] }
  } catch (err) {
    if (mine !== request) return
    for (const url of made) if (url) URL.revokeObjectURL(url)
    release()
    failed.value = (err as Error)?.message || t('common.error')
  } finally {
    if (mine === request) busy.value = false
  }
}

// One source per thing a sheet is made of: what is typed as wrong with a view changes none of them.
watch(
  [
    () => props.sheet.id,
    () => props.sheet.layout,
    () => (props.sheet.kind === 'dress' ? `${props.sheet.name}\n${props.sheet.wear}` : props.sheet.kind),
    () => drawn.value.join('|'),
    () => blocks.value.proportions,
    () => blocks.value.colours,
    () => props.studio.state.value.look,
    () => props.studio.build.value,
  ],
  () => void compose(),
  { immediate: true },
)
watch(() => props.sheet.id, () => (revealed.value = false))

onBeforeUnmount(() => {
  request++
  release()
})

const setBlock = (block: 'proportions' | 'colours', on: boolean) => props.studio.setBlocks({ ...blocks.value, [block]: on })
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="studio-preview-title" data-testid="studio-preview">
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
      <h3 id="studio-preview-title" class="lm-overline">{{ t('studio.sheet.preview') }}</h3>
      <fieldset class="flex flex-wrap items-center gap-x-4 gap-y-1">
        <legend class="sr-only">{{ t('studio.sheet.blocks') }}</legend>
        <label v-for="block in ['proportions', 'colours'] as const" :key="block" class="lm-check text-sm phone:min-h-touch">
          <input type="checkbox" :checked="blocks[block]" :data-testid="`studio-block-${block}`" @change="setBlock(block, ($event.target as HTMLInputElement).checked)" />
          {{ t(`studio.sheet.blocks.${block}`) }}
        </label>
      </fieldset>
      <span class="flex-1" aria-hidden="true"></span>
      <fieldset v-if="urls.reference">
        <legend class="sr-only">{{ t('studio.sheet.preview.which') }}</legend>
        <div class="lm-seg lm-seg--sm">
          <label v-for="option in ['reference', 'design'] as const" :key="option" class="flex-none">
            <input v-model="which" type="radio" class="peer sr-only" name="studio-preview-which" :value="option" :disabled="option === 'design' && !urls.design" :data-testid="`studio-preview-${option}`" />
            <span class="lm-seg__opt whitespace-nowrap phone:min-h-touch" :class="{ 'opacity-50': option === 'design' && !urls.design }">{{ t(`studio.sheet.preview.${option}`) }}</span>
          </label>
        </div>
      </fieldset>
      <a v-if="urls[shown]" class="lm-btn lm-btn--sm phone:min-h-touch" :href="urls[shown]" :download="file" data-testid="studio-preview-download"><AppIcon name="download" :size="14" />{{ t('studio.sheet.preview.download') }}</a>
    </div>

    <p v-if="failed" class="flex items-start gap-2 text-sm text-warning" role="status" data-testid="studio-preview-failed">
      <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="min-w-0 wrap-anywhere">{{ t('studio.sheet.preview.failed', { error: failed }) }}</span>
    </p>
    <div v-else-if="urls[shown]" class="relative overflow-hidden rounded-md bg-sunken hairline border-border" :aria-busy="busy || undefined">
      <img class="mx-auto block max-h-[70dvh] max-w-full" :class="{ 'scale-110 blur-[24px]': blur && !revealed }" :src="urls[shown]" :alt="t(`studio.sheet.preview.alt.${shown}`, { name })" data-testid="studio-preview-image" />
      <button v-if="blur && !revealed" type="button" class="absolute inset-0 z-1 grid cursor-pointer place-items-center bg-transparent -outline-offset-2" data-testid="studio-preview-show" @click="revealed = true">
        <span class="inline-flex min-h-control items-center gap-2 rounded-pill bg-scrim px-4 text-on-scrim"><AppIcon name="eye" :size="18" />{{ t('lightbox.showMature') }}</span>
      </button>
    </div>
    <p v-else class="lm-hint mt-0 rounded-md bg-sunken px-3 py-6 text-center" role="status" data-testid="studio-preview-empty">{{ t(busy ? 'studio.sheet.preview.busy' : 'studio.sheet.preview.empty') }}</p>
  </section>
</template>
