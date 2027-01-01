<script setup lang="ts">
/**
 * One place of a sheet as a tile: a view, the picture the views are made from (SOURCE) or the quick sheet (QUICK). It
 * shows the picture, or what is happening: nothing yet, waiting in the queue, being drawn, or failed with the reason.
 * What is written as wrong goes along with the next drawing. A view has a menu for recolouring, a change in a sentence
 * and the workflow in ComfyUI; the dialogs of those belong to the step (StudioSheetStep.vue).
 */
import { computed } from 'vue'
import AppIcon from '../AppIcon.vue'
import LazyMedia from '../LazyMedia.vue'
import MenuButton, { type MenuEntry } from '../MenuButton.vue'
import { studioPictureUrl } from '@/api/studio'
import type { StudioStore } from '@/composables/useStudio'
import { jobAt, pictureOf, QUICK, SOURCE, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = withDefaults(
  defineProps<{
    studio: StudioStore
    sheet: StudioSheet
    /** A view id, SOURCE or QUICK. */
    place: string
    label: string
    /** Whether a picture can be drawn here now; false also while ComfyUI is away. */
    canDraw: boolean
    /** Blur the picture: a mature one while the library blurs those. */
    blur?: boolean
    /** Why it cannot be drawn, shown under the buttons. */
    reason?: string
    /** The words of the button for the first drawing, when they are not "Draw". */
    drawLabel?: string
  }>(),
  { blur: false, reason: '', drawLabel: '' },
)
const emit = defineEmits<{ open: [picture: string, title: string]; recolour: []; change: [] }>()

const isView = computed(() => props.place !== SOURCE && props.place !== QUICK)
const picture = computed(() => pictureOf(props.sheet, props.place))
const job = computed(() => jobAt(props.studio.state.value, props.sheet.id, props.place))
const active = computed(() => !!job.value && !job.value.failed)
/** 0 to 1 once ComfyUI started the job; null while it waits in the queue. */
const progress = computed(() => (job.value && job.value.id in props.studio.progress.value ? props.studio.progress.value[job.value.id] : null))
const percent = computed(() => Math.round(Math.min(1, Math.max(0, progress.value ?? 0)) * 100))
const fix = computed(() => props.sheet.views[props.place]?.fix ?? '')
const key = computed(() => `${props.sheet.id}-${props.place.replace('@', '')}`)

const items = computed<MenuEntry[]>(() => [
  { id: 'recolour', label: t('studio.sheet.view.recolour'), icon: 'palette', disabled: !picture.value || active.value || !props.canDraw },
  { id: 'change', label: t('studio.sheet.view.change'), icon: 'pencil', disabled: !picture.value || active.value || !props.canDraw },
  { id: 'comfy', label: t('studio.sheet.view.openComfy'), icon: 'external', separator: true },
])

const draw = () => void (props.place === QUICK ? props.studio.quickSheet(props.sheet.id) : props.studio.draw(props.sheet.id, props.place))

function onMenu(id: string): void {
  if (id === 'recolour') emit('recolour')
  else if (id === 'change') emit('change')
  else void props.studio.openInComfy(props.sheet.id, props.place)
}
</script>

<template>
  <li class="flex min-w-0 flex-col gap-2 rounded-md hairline border-border p-2" :data-testid="`studio-tile-${key}`" :data-state="job ? (job.failed ? 'failed' : progress === null ? 'waiting' : 'drawing') : picture ? 'picture' : 'empty'">
    <div class="flex min-h-control-sm items-center gap-1">
      <h4 class="min-w-0 flex-1 truncate text-sm font-medium">{{ label }}</h4>
      <MenuButton
        v-if="isView"
        :label="t('studio.sheet.view.menu', { view: label })"
        :items="items"
        compact
        align="right"
        button-class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch"
        @select="onMenu"
      />
    </div>

    <div class="relative aspect-card w-full overflow-hidden rounded-sm bg-sunken">
      <button
        v-if="picture"
        type="button"
        class="block size-full cursor-pointer -outline-offset-2"
        :aria-label="t('studio.sheet.view.open', { view: label })"
        :data-testid="`studio-tile-${key}-open`"
        @click="emit('open', picture, label)"
      >
        <LazyMedia class="size-full" :media-class="['size-full object-contain', blur && 'scale-110 blur-[18px]']" :src="studioPictureUrl(studio.design.value?.id ?? '', picture, true)" kind="image" />
      </button>
      <p v-else-if="!job" class="grid size-full place-items-center px-2 text-center text-xs text-muted" :data-testid="`studio-tile-${key}-empty`">{{ t('studio.sheet.state.empty') }}</p>

      <div v-if="job" class="absolute inset-x-0 bottom-0 flex flex-col gap-1 bg-surface p-2 text-xs" :class="{ 'top-0 justify-center': !picture }" :role="job.failed ? 'alert' : 'status'" :data-testid="`studio-tile-${key}-job`">
        <template v-if="job.failed">
          <span class="flex items-center gap-1 font-medium text-danger"><AppIcon name="alert" :size="14" />{{ t('studio.sheet.state.failed') }}</span>
          <span class="wrap-anywhere text-fg">{{ job.failed }}</span>
        </template>
        <template v-else>
          <span class="flex items-center gap-1 text-fg"><AppIcon :name="progress === null ? 'clock' : 'sparkle'" :size="14" />{{ progress === null ? t('studio.sheet.state.waiting') : t('studio.sheet.state.drawing', { percent }) }}</span>
          <div v-if="progress !== null" class="h-[6px] overflow-hidden rounded-pill bg-sunken" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="percent" :aria-label="t('studio.sheet.progress', { view: label })">
            <div class="h-full bg-accent transition-[width] motion-reduce:transition-none" :style="{ width: `${percent}%` }"></div>
          </div>
        </template>
      </div>
    </div>

    <input
      v-if="picture && place !== QUICK"
      class="lm-input min-h-control-sm px-2 py-0 text-xs phone:min-h-touch"
      :value="fix"
      :aria-label="t('studio.sheet.fix.label', { view: label })"
      :placeholder="t('studio.sheet.fix.placeholder')"
      autocomplete="off"
      maxlength="300"
      :data-testid="`studio-tile-${key}-fix`"
      @input="studio.setFix(sheet.id, place, ($event.target as HTMLInputElement).value)"
    />

    <div class="flex flex-wrap items-center gap-1">
      <template v-if="active">
        <button type="button" class="lm-btn lm-btn--sm min-w-0 flex-1 phone:min-h-touch" :aria-label="t('studio.sheet.cancelSlot', { view: label })" :data-testid="`studio-tile-${key}-cancel`" @click="studio.cancel(job!.id)">
          {{ t('common.cancel') }}
        </button>
      </template>
      <template v-else>
        <button
          type="button"
          class="lm-btn lm-btn--sm min-w-0 flex-1 phone:min-h-touch"
          :class="{ 'lm-btn--primary': !picture && !job }"
          :disabled="!canDraw"
          :aria-label="picture || job ? t('studio.sheet.drawAgainSlot', { view: label }) : drawLabel || t('studio.sheet.drawSlot', { view: label })"
          :data-testid="`studio-tile-${key}-draw`"
          @click="draw"
        >
          <AppIcon :name="picture || job ? 'refresh' : 'sparkle'" :size="14" />{{ picture || job ? t('studio.sheet.drawAgain') : drawLabel || t('studio.sheet.draw') }}
        </button>
        <button v-if="job" type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" :aria-label="t('studio.sheet.dismissSlot', { view: label })" :data-testid="`studio-tile-${key}-dismiss`" @click="studio.cancel(job.id)">
          {{ t('studio.sheet.dismiss') }}
        </button>
      </template>
    </div>
    <p v-if="reason" class="lm-hint mt-0">{{ reason }}</p>
  </li>
</template>
