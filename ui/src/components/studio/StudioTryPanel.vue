<script setup lang="ts">
/**
 * Try it: a scene in one sentence, drawn with the sheet as the only reference. Below the field the tries of this sheet
 * that wait or run, and the ones that were drawn, newest first.
 */
import { computed, ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import LazyMedia from '../LazyMedia.vue'
import { studioPictureUrl, type StudioPicture } from '@/api/studio'
import { useConfirm } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { triesOf, type StudioJob, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore; sheet: StudioSheet; canDraw: boolean; blur: boolean }>()
const emit = defineEmits<{ open: [picture: string, title: string] }>()

const { confirm } = useConfirm()
const scene = ref('')
const field = ref<HTMLInputElement | null>(null)

const busy = computed(() => props.studio.busy.value === 'try')
const jobs = computed(() => props.studio.state.value.jobs.filter((job) => job.kind === 'try' && job.sheet === props.sheet.id))
const tries = computed(() => triesOf(props.studio.pictures.value, props.sheet.id))

const sceneOf = (from: Record<string, unknown>) => (typeof from.scene === 'string' && from.scene.trim()) || t('studio.sheet.try.noScene')
const progressOf = (job: StudioJob) => (job.id in props.studio.progress.value ? Math.round(Math.min(1, Math.max(0, props.studio.progress.value[job.id])) * 100) : null)

async function submit(): Promise<void> {
  const text = scene.value.trim()
  if (!text || busy.value || !props.canDraw) return
  if (await props.studio.tryScene(props.sheet.id, text)) scene.value = ''
}

async function remove(picture: StudioPicture): Promise<void> {
  if (!(await confirm({ title: t('studio.sheet.try.remove.title'), message: t('studio.sheet.try.remove.message'), confirmLabel: t('studio.sheet.try.remove.confirm'), danger: true }))) return
  await props.studio.removePictures([picture.id])
  field.value?.focus()
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="studio-try-title" data-testid="studio-try">
    <h3 id="studio-try-title" class="lm-overline">{{ t('studio.sheet.try') }}</h3>
    <form class="flex flex-col" novalidate @submit.prevent="submit">
      <label class="lm-label" for="studio-try-scene">{{ t('studio.sheet.try.scene') }}</label>
      <div class="flex flex-wrap items-center gap-2">
        <input id="studio-try-scene" ref="field" v-model="scene" class="lm-input min-w-[min(100%,14rem)] flex-1 phone:min-h-touch" autocomplete="off" maxlength="500" :placeholder="t('studio.sheet.try.placeholder')" aria-describedby="studio-try-hint" data-testid="studio-try-scene" />
        <button type="submit" class="lm-btn phone:min-h-touch" :disabled="!canDraw || busy || !scene.trim()" :aria-busy="busy || undefined" data-testid="studio-try-submit">
          <AppIcon name="sparkle" :size="16" />{{ busy ? t('studio.sheet.try.busy') : t('studio.sheet.try') }}
        </button>
      </div>
      <p id="studio-try-hint" class="lm-hint">{{ t('studio.sheet.try.hint') }}</p>
    </form>

    <ul v-if="jobs.length || tries.length" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,12rem),1fr))] gap-2" :aria-label="t('studio.sheet.try.list')">
      <li v-for="job in jobs" :key="job.id" class="flex min-w-0 flex-col gap-2 rounded-md hairline border-border p-2" data-testid="studio-try-job">
        <p class="text-sm wrap-anywhere">{{ sceneOf(job.extra) }}</p>
        <div class="flex flex-col gap-1 text-xs" :role="job.failed ? 'alert' : 'status'">
          <template v-if="job.failed">
            <span class="flex items-center gap-1 font-medium text-danger"><AppIcon name="alert" :size="14" />{{ t('studio.sheet.state.failed') }}</span>
            <span class="wrap-anywhere">{{ job.failed }}</span>
          </template>
          <template v-else>
            <span class="flex items-center gap-1"><AppIcon :name="progressOf(job) === null ? 'clock' : 'sparkle'" :size="14" />{{ progressOf(job) === null ? t('studio.sheet.state.waiting') : t('studio.sheet.state.drawing', { percent: progressOf(job)! }) }}</span>
            <div v-if="progressOf(job) !== null" class="h-[6px] overflow-hidden rounded-pill bg-sunken" role="progressbar" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="progressOf(job)!" :aria-label="t('studio.sheet.progress', { view: sceneOf(job.extra) })">
              <div class="h-full bg-accent transition-[width] motion-reduce:transition-none" :style="{ width: `${progressOf(job)}%` }"></div>
            </div>
          </template>
        </div>
        <button type="button" class="lm-btn lm-btn--sm mt-auto phone:min-h-touch" :aria-label="t(job.failed ? 'studio.sheet.dismissSlot' : 'studio.sheet.cancelSlot', { view: sceneOf(job.extra) })" data-testid="studio-try-job-cancel" @click="studio.cancel(job.id)">
          {{ job.failed ? t('studio.sheet.dismiss') : t('common.cancel') }}
        </button>
      </li>
      <li v-for="picture in tries" :key="picture.id" class="flex min-w-0 flex-col gap-2 rounded-md hairline border-border p-2" data-testid="studio-try-picture">
        <button type="button" class="block aspect-video w-full cursor-pointer overflow-hidden rounded-sm bg-sunken -outline-offset-2" :aria-label="t('studio.sheet.try.open', { scene: sceneOf(picture.note) })" data-testid="studio-try-open" @click="emit('open', picture.id, sceneOf(picture.note))">
          <LazyMedia class="size-full" :media-class="['size-full object-contain', blur && 'scale-110 blur-[18px]']" :src="studioPictureUrl(studio.design.value?.id ?? '', picture.id, true)" kind="image" />
        </button>
        <div class="flex items-start gap-1">
          <p class="min-w-0 flex-1 text-sm wrap-anywhere">{{ sceneOf(picture.note) }}</p>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none text-danger phone:min-h-touch phone:min-w-touch" :disabled="studio.busy.value === 'clean'" :aria-label="t('studio.sheet.try.remove', { scene: sceneOf(picture.note) })" :title="t('studio.sheet.try.remove.confirm')" data-testid="studio-try-remove" @click="remove(picture)">
            <AppIcon name="trash" :size="14" />
          </button>
        </div>
      </li>
    </ul>
  </section>
</template>
