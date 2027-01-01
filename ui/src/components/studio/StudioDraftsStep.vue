<script setup lang="ts">
/**
 * Step 2 of the Studio: the drafts. Draw 4 adds four pictures of the look to the board; nothing disappears until the
 * user removes it. A draft can be picked (the sheet is made from it), varied, changed in one sentence by the edit
 * model, or give its tags back to the look. A picture of the user's own can be added, dropped or pasted. Drawing is
 * done by ComfyUI: without it every button that would draw is disabled.
 */
import { computed, ref } from 'vue'
import { useEventListener } from '@vueuse/core'
import AppIcon from '../AppIcon.vue'
import InputDialog from '../InputDialog.vue'
import LazyMedia from '../LazyMedia.vue'
import StateBlock from '../StateBlock.vue'
import StudioDraftViewer from './StudioDraftViewer.vue'
import { studioPictureUrl, type StudioPicture } from '@/api/studio'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { CHARACTER_IMAGE_ACCEPT, checkImages } from '@/utils/characters'
import { rekaLayerOpen } from '@/utils/dismiss'
import { formatBytes } from '@/utils/format'
import { draftsOf, studioState, type StudioJob, type StudioLook } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore }>()

const { confirm } = useConfirm()
const toasts = useToasts()
const { settings } = useAppSettings()

const design = computed(() => props.studio.design.value?.id ?? '')
const drafts = computed(() => draftsOf(props.studio.pictures.value))
const jobs = computed(() => props.studio.state.value.jobs.filter((job) => job.kind === 'draft'))
const picked = computed(() => props.studio.picked.value)
const style = computed(() => props.studio.style.value)
/** ComfyUI does not answer here: nothing can be drawn. */
const offline = computed(() => props.studio.comfy.value === false)
const cleaning = computed(() => props.studio.busy.value === 'clean')
const unused = computed(() => props.studio.unused.value)
const unusedSize = computed(() => unused.value.reduce((sum, picture) => sum + picture.size, 0))

/** The look a draft was drawn with. */
const lookOf = (picture: StudioPicture): StudioLook => studioState({ look: picture.note.look }).look

const blurMature = computed(() => !!settings.value?.blur_mature_content || settings.value?.show_only_sfw === true)
/** A draft of a nude base without an outfit is blurred as the library blurs mature pictures. */
function blurred(picture: StudioPicture): boolean {
  const look = lookOf(picture)
  return blurMature.value && look.base === 'nude' && !look.outfit
}

// --- The state of a job ------------------------------------------------------

const progressOf = (job: StudioJob): number | null => (job.id in props.studio.progress.value ? Math.round(Math.min(1, Math.max(0, props.studio.progress.value[job.id])) * 100) : null)
const stateOf = (job: StudioJob) => (job.failed ? t('studio.drafts.job.failed') : progressOf(job) === null ? t('studio.drafts.job.waiting') : t('studio.drafts.job.running', { percent: progressOf(job)! }))

// --- Actions on a draft ------------------------------------------------------

const opened = ref<number | null>(null)
const changing = ref<StudioPicture | null>(null)

function useTags(picture: StudioPicture): void {
  props.studio.useLook(picture)
  props.studio.setStep('look')
}

async function remove(picture: StudioPicture): Promise<void> {
  const ok = await confirm({ title: t('studio.drafts.removeTitle'), message: t(picture.id === picked.value ? 'studio.drafts.removePicked' : 'studio.drafts.removeMessage'), confirmLabel: t('studio.drafts.remove'), danger: true })
  if (ok) await props.studio.removePictures([picture.id])
}

const sentenceError = (value: string) => (value.trim() ? null : t('studio.drafts.change.required'))

/** The store shows why a change was not queued, or asks for an edit model; the dialog closes either way. */
async function change(sentence: string): Promise<string | null> {
  await props.studio.alterDraft(changing.value!.id, sentence.trim())
  return null
}

async function removeUnused(): Promise<void> {
  const ok = await confirm({
    title: t('studio.drafts.unused.title'),
    message: t('studio.drafts.unused.message', { count: unused.value.length, size: formatBytes(unusedSize.value) }),
    confirmLabel: t('studio.drafts.unused.confirm'),
    danger: true,
  })
  if (ok) await props.studio.removeUnused()
}

// --- A picture of the user's own: pick, drop or paste ------------------------

const picker = ref<HTMLInputElement | null>(null)
const dropping = ref(false)
const adding = ref(false)

async function addOwn(list: File[]): Promise<void> {
  const { files, errors } = checkImages(list)
  for (const error of errors) toasts.error(error)
  if (!files.length || adding.value) return
  adding.value = true
  try {
    for (const file of files) await props.studio.addOwn(file)
  } finally {
    adding.value = false
  }
}

function onPick(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = [...(input.files ?? [])]
  input.value = ''
  void addOwn(files)
}

const hasFiles = (event: DragEvent) => !!event.dataTransfer?.types.includes('Files')

function onDragOver(event: DragEvent): void {
  if (!hasFiles(event)) return
  event.preventDefault()
  dropping.value = true
}

function onDragLeave(event: DragEvent): void {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) dropping.value = false
}

function onDrop(event: DragEvent): void {
  if (!hasFiles(event)) return
  event.preventDefault()
  dropping.value = false
  void addOwn([...event.dataTransfer!.files])
}

useEventListener(document, 'paste', (event: ClipboardEvent) => {
  const files = [...(event.clipboardData?.files ?? [])].filter((file) => file.type.startsWith('image/'))
  // Text copied from a document can carry a picture of itself; in a text field the text is meant.
  const typing = (event.target as HTMLElement | null)?.closest?.('input, textarea') && event.clipboardData?.types.includes('text/plain')
  if (!files.length || typing || rekaLayerOpen()) return
  event.preventDefault()
  void addOwn(files)
})

const iconButton = 'lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch'
</script>

<template>
  <section class="lm-panel relative flex min-w-0 flex-col gap-4 p-4 phone:p-3" aria-labelledby="studio-drafts-title" data-testid="studio-drafts" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <div v-if="dropping" class="pointer-events-none absolute inset-0 z-20 grid place-items-center rounded-lg border-2 border-dashed border-accent bg-overlay" aria-hidden="true">
      <span class="rounded-pill bg-elevated px-4 py-2 font-medium">{{ t('studio.drafts.drop') }}</span>
    </div>

    <header class="flex flex-wrap items-center gap-2">
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="studio-drafts-back" @click="studio.setStep('look')"><AppIcon name="chevronLeft" :size="14" />{{ t('studio.drafts.back') }}</button>
      <h2 id="studio-drafts-title" class="min-w-0 flex-1 text-xl phone:order-first phone:basis-full">{{ t('studio.drafts.title') }}</h2>
      <button type="button" class="lm-btn phone:min-h-touch" :disabled="adding || !design" data-testid="studio-drafts-own" @click="picker?.click()"><AppIcon name="image" :size="16" />{{ t('studio.drafts.own') }}</button>
      <input ref="picker" type="file" multiple class="hidden" :accept="CHARACTER_IMAGE_ACCEPT" :aria-label="t('studio.drafts.own')" data-testid="studio-drafts-own-input" @change="onPick" />
      <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" :disabled="offline" data-testid="studio-drafts-draw" @click="studio.drawDrafts()"><AppIcon name="wand" :size="16" />{{ t('studio.drafts.draw') }}</button>
    </header>
    <p class="lm-hint mt-0">{{ t('studio.drafts.hint') }}</p>

    <p v-if="offline" class="flex items-start gap-2 text-sm text-warning" role="status" data-testid="studio-drafts-offline">
      <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span>{{ t('studio.drafts.offline') }}</span>
    </p>
    <div v-if="!style" class="flex flex-wrap items-center gap-3 rounded-md bg-sunken p-3 hairline border-border" role="status" data-testid="studio-drafts-no-style">
      <p class="min-w-0 flex-1 text-sm">{{ t('studio.drafts.noStyle') }}</p>
      <button type="button" class="lm-btn phone:min-h-touch" data-testid="studio-drafts-style" @click="studio.wanted.value = 'draft'"><AppIcon name="sliders" :size="16" />{{ t('studio.look.style.open') }}</button>
    </div>
    <p v-else class="flex flex-wrap items-center gap-2 text-xs text-muted">
      <span class="min-w-0 wrap-anywhere">{{ t('studio.drafts.style', { name: style.name }) }}</span>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="studio-drafts-style" @click="studio.wanted.value = 'draft'">{{ t('studio.look.style.open') }}</button>
    </p>

    <ul v-if="jobs.length" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,14rem),1fr))] gap-2" :aria-label="t('studio.drafts.jobs')" data-testid="studio-drafts-jobs">
      <li v-for="job in jobs" :key="job.id" class="flex min-w-0 flex-col gap-2 rounded-md p-3 hairline" :class="job.failed ? 'border-danger' : 'border-border'" :data-testid="`studio-draft-job-${job.id}`" :data-state="job.failed ? 'failed' : progressOf(job) === null ? 'waiting' : 'running'">
        <p class="flex items-center gap-2 text-sm font-medium" :class="job.failed ? 'text-danger' : ''" role="status">
          <AppIcon :name="job.failed ? 'alert' : progressOf(job) === null ? 'clock' : 'wand'" :size="14" class="flex-none" />{{ stateOf(job) }}
        </p>
        <p v-if="job.failed" class="text-xs text-muted wrap-anywhere">{{ job.failed }}</p>
        <div v-else-if="progressOf(job) !== null" class="h-[6px] overflow-hidden rounded-pill bg-sunken" role="progressbar" :aria-valuenow="progressOf(job)!" aria-valuemin="0" aria-valuemax="100" :aria-label="t('studio.drafts.job.progress')">
          <span class="block h-full rounded-[inherit] bg-accent transition-[width] duration-(--lm-motion-normal)" :style="{ width: `${progressOf(job)}%` }"></span>
        </div>
        <button type="button" class="lm-btn lm-btn--sm self-start phone:min-h-touch" :data-testid="`studio-draft-job-${job.id}-cancel`" @click="studio.cancel(job.id)">{{ t(job.failed ? 'studio.drafts.job.dismiss' : 'common.cancel') }}</button>
      </li>
    </ul>

    <ul v-if="drafts.length" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,11rem),1fr))] gap-2" :aria-label="t('studio.drafts.title')" data-testid="studio-drafts-board">
      <li
        v-for="(picture, index) in drafts"
        :key="picture.id"
        class="flex min-w-0 flex-col gap-1 rounded-md p-1 hairline"
        :class="picture.id === picked ? 'border-accent bg-accent-soft' : 'border-border'"
        :data-testid="`studio-draft-${picture.id}`"
        :data-picked="picture.id === picked || undefined"
      >
        <button type="button" class="relative block aspect-card w-full cursor-pointer overflow-hidden rounded-sm bg-sunken" :aria-label="t('studio.drafts.open', { index: index + 1, count: drafts.length })" :data-testid="`studio-draft-${picture.id}-open`" @click="opened = index">
          <LazyMedia class="size-full" :media-class="['size-full object-contain', blurred(picture) && 'scale-110 blur-[18px]']" :src="studioPictureUrl(design, picture.id, true)" kind="image" />
          <span v-if="picture.id === picked" class="lm-badge absolute top-1 left-1 bg-accent text-on-accent"><AppIcon name="check" :size="12" />{{ t('studio.drafts.picked') }}</span>
          <span v-else-if="picture.note.own" class="lm-badge absolute top-1 left-1">{{ t('studio.drafts.ownBadge') }}</span>
        </button>
        <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :class="picture.id === picked ? '' : 'lm-btn--primary'" :aria-label="t('studio.drafts.pickIndex', { index: index + 1 })" :data-testid="`studio-draft-${picture.id}-pick`" @click="studio.pick(picture.id)">
          <AppIcon name="check" :size="14" />{{ t(picture.id === picked ? 'studio.drafts.toSheet' : 'studio.drafts.pick') }}
        </button>
        <div class="flex items-center justify-between gap-1">
          <button type="button" :class="iconButton" :disabled="offline" :aria-label="t('studio.drafts.moreIndex', { index: index + 1 })" :title="t('studio.drafts.more')" :data-testid="`studio-draft-${picture.id}-more`" @click="studio.drawDrafts(lookOf(picture))">
            <AppIcon name="files" :size="14" />
          </button>
          <button type="button" :class="iconButton" :disabled="offline" :aria-label="t('studio.drafts.changeIndex', { index: index + 1 })" :title="t('studio.drafts.change')" :data-testid="`studio-draft-${picture.id}-change`" @click="changing = picture">
            <AppIcon name="pencil" :size="14" />
          </button>
          <button type="button" :class="iconButton" :aria-label="t('studio.drafts.tagsIndex', { index: index + 1 })" :title="t('studio.drafts.tags')" :data-testid="`studio-draft-${picture.id}-tags`" @click="useTags(picture)">
            <AppIcon name="tag" :size="14" />
          </button>
          <button type="button" :class="[iconButton, 'text-danger']" :disabled="cleaning" :aria-label="t('studio.drafts.removeIndex', { index: index + 1 })" :title="t('studio.drafts.remove')" :data-testid="`studio-draft-${picture.id}-remove`" @click="remove(picture)">
            <AppIcon name="trash" :size="14" />
          </button>
        </div>
      </li>
    </ul>
    <StateBlock v-else-if="!jobs.length" kind="empty" icon="image" :title="t('studio.drafts.emptyTitle')" :message="t('studio.drafts.emptyMessage')" compact />

    <div v-if="unused.length" class="flex flex-wrap items-center gap-3 text-sm" data-testid="studio-drafts-unused">
      <p class="min-w-0 flex-1 text-muted">{{ t('studio.drafts.unused', { count: unused.length, size: formatBytes(unusedSize) }) }}</p>
      <button type="button" class="lm-btn lm-btn--sm text-danger phone:min-h-touch" :disabled="cleaning" data-testid="studio-drafts-unused-remove" @click="removeUnused"><AppIcon name="trash" :size="14" />{{ t('studio.drafts.unused.remove') }}</button>
    </div>

    <StudioDraftViewer v-if="opened !== null && drafts[opened]" v-model:index="opened" :design="design" :title="t('studio.drafts.title')" :pictures="drafts" :blurred="blurred" @close="opened = null" />
    <InputDialog
      v-if="changing"
      :title="t('studio.drafts.change.title')"
      :label="t('studio.drafts.change.label')"
      :hint="t('studio.drafts.change.hint')"
      :confirm-label="t('studio.drafts.change.confirm')"
      :validate="sentenceError"
      :submit="change"
      @close="changing = null"
    />
  </section>
</template>
