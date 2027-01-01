<script setup lang="ts">
/**
 * The first picture of a base sheet or a dress sheet: the picture its views are made from. A base is the picked draft
 * without its outfit, a dress sheet the base in what is written here. Until it is drawn the views cannot be.
 */
import { computed } from 'vue'
import AppIcon from '../AppIcon.vue'
import TagPickerButton from '../TagPickerButton.vue'
import TagTextarea from '../TagTextarea.vue'
import StudioViewTile from './StudioViewTile.vue'
import type { StudioStore } from '@/composables/useStudio'
import { TAG_START } from '@/utils/characters'
import { drawingFor, MAX_WEAR, SOURCE, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore; sheet: StudioSheet; name: string; canDraw: boolean; blur: boolean }>()
const emit = defineEmits<{ open: [picture: string, title: string] }>()

const blocked = computed(() => {
  const drawing = drawingFor(props.studio.state.value, props.sheet, SOURCE, props.studio.picked.value)
  return 'blocked' in drawing ? drawing.blocked : null
})
const explain = computed(() => (props.sheet.kind === 'dress' ? t('studio.sheet.source.dress') : t(props.studio.state.value.look.base === 'nude' ? 'studio.sheet.source.base.nude' : 'studio.sheet.source.base.layer')))
const setWear = (wear: string) => props.studio.editSheet(props.sheet.id, { wear })
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="studio-source-title" data-testid="studio-source">
    <h3 id="studio-source-title" class="lm-overline">{{ t('studio.sheet.source.title') }}</h3>
    <div class="flex min-w-0 items-start gap-4 phone:flex-col">
      <ul class="w-[11rem] flex-none phone:w-[min(100%,11rem)]" :aria-label="t('studio.sheet.source.label', { sheet: name })">
        <StudioViewTile :studio="studio" :sheet="sheet" :place="SOURCE" :label="t('studio.sheet.source.title')" :can-draw="canDraw && !blocked" :blur="blur" @open="(picture, title) => emit('open', picture, title)" />
      </ul>
      <div class="flex min-w-0 flex-1 flex-col gap-3 phone:self-stretch">
        <p class="text-sm text-muted" data-testid="studio-source-explain">{{ explain }}</p>
        <template v-if="sheet.kind === 'dress'">
          <div class="flex flex-col">
            <label class="lm-label" for="studio-source-name">{{ t('studio.sheet.dress.name') }}</label>
            <input id="studio-source-name" class="lm-input phone:min-h-touch" :value="sheet.name" autocomplete="off" maxlength="100" data-testid="studio-source-name" @input="studio.editSheet(sheet.id, { name: ($event.target as HTMLInputElement).value })" />
          </div>
          <div class="flex flex-col">
            <div class="flex items-end justify-between gap-2">
              <label class="lm-label" for="studio-source-wear">{{ t('studio.sheet.dress.wear') }}</label>
              <TagPickerButton :field="t('studio.sheet.dress.wear')" :text="sheet.wear" :max="MAX_WEAR" :slot-filter="TAG_START.outfit" @change="setWear" />
            </div>
            <TagTextarea id="studio-source-wear" class="min-h-[4.5rem]" :rows="2" :maxlength="MAX_WEAR" :model-value="sheet.wear" aria-describedby="studio-source-wear-hint" data-testid="studio-source-wear" @update:model-value="setWear" />
            <p id="studio-source-wear-hint" class="lm-hint">{{ blocked === 'wear' ? t('studio.blocked.wear') : t('studio.sheet.dress.wear.hint') }}</p>
          </div>
        </template>
        <p v-if="blocked === 'base'" class="flex flex-wrap items-center gap-2 text-sm text-warning" role="status" data-testid="studio-source-needs-base">
          <AppIcon name="alert" :size="16" class="flex-none" /><span class="min-w-0 flex-1">{{ t('studio.sheet.source.needsBase') }}</span>
          <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" @click="studio.openSheet('base')">{{ t('studio.sheet.source.openBase') }}</button>
        </p>
      </div>
    </div>
  </section>
</template>
