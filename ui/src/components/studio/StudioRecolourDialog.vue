<script setup lang="ts">
/**
 * Recolour one part of a view: choose the part from the swatches of the look, choose the new colour with the colour
 * field or by a click in the picture, and the edit model changes only that part. The instruction names the colour by
 * its word. With "Also change it in the look" the colour word in the tags and the swatch follow, once the picture is
 * in the queue, so later pictures use the new colour.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import ModalShell from '../ModalShell.vue'
import { studioPictureUrl } from '@/api/studio'
import type { StudioStore } from '@/composables/useStudio'
import { bodySwatches, outfitSwatches, withColour, withColourWord, wordFor, type Swatch } from '@/utils/characterColours'
import { colourAt, loadPixels, type Pixels } from '@/utils/sheet'
import { pictureOf, sheetOf, sheetSubject, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore; sheet: StudioSheet; view: string; label: string; blur: boolean }>()
const emit = defineEmits<{ close: [] }>()

type Group = 'body' | 'outfit'
const look = computed(() => props.studio.state.value.look)
const subject = computed(() => sheetSubject(look.value, props.sheet))
const groups = computed<{ id: Group; swatches: Swatch[] }[]>(() =>
  [
    { id: 'body' as const, swatches: bodySwatches(look.value.face, look.value.body, look.value.palette) },
    { id: 'outfit' as const, swatches: subject.value.outfit ? outfitSwatches(subject.value.outfit.tags, subject.value.outfit.palette) : [] },
  ].filter((group) => group.swatches.length),
)

const chosen = ref('')
const colour = ref('#808080')
const alsoLook = ref(true)
const busy = ref(false)
const error = ref('')
const revealed = ref(false)
const pixels = ref<Pixels | null>(null)
const unreadable = ref(false)
let gone = false

const picture = computed(() => pictureOf(props.sheet, props.view))
const url = computed(() => studioPictureUrl(props.studio.design.value?.id ?? '', picture.value))
const [group, part] = [computed(() => chosen.value.split(':')[0] as Group), computed(() => chosen.value.split(':').slice(1).join(':'))]
const word = computed(() => wordFor(colour.value))

function choose(id: Group, swatch: Swatch): void {
  chosen.value = `${id}:${swatch.part}`
  if (swatch.colour) colour.value = swatch.colour
}

onMounted(() => {
  const first = groups.value[0]
  if (first) choose(first.id, first.swatches[0])
  loadPixels(url.value).then(
    (loaded) => gone || (pixels.value = loaded),
    () => gone || (unreadable.value = true),
  )
})
onBeforeUnmount(() => (gone = true))

/** A click in the picture takes the colour at that point. */
function take(event: MouseEvent): void {
  const image = event.currentTarget as HTMLImageElement
  const box = image.getBoundingClientRect()
  if (!pixels.value || !box.width || !box.height) return
  colour.value = colourAt(pixels.value, ((event.clientX - box.left) / box.width) * pixels.value.width, ((event.clientY - box.top) / box.height) * pixels.value.height)
}

function changeLook(): void {
  const now = props.studio.state.value.look
  if (group.value === 'body') {
    props.studio.setLook({ ...now, face: withColourWord(now.face, part.value, word.value), body: withColourWord(now.body, part.value, word.value), palette: withColour(now.palette, part.value, colour.value) })
    return
  }
  const entry = sheetOf(props.studio.state.value, props.sheet.id)
  // The outfit of a dress sheet is what the sheet itself wears; it has no swatches of its own.
  if (entry?.kind === 'dress') props.studio.editSheet(entry.id, { wear: withColourWord(entry.wear, part.value, word.value) })
  else if (now.outfit) props.studio.setLook({ ...now, outfit: { ...now.outfit, tags: withColourWord(now.outfit.tags, part.value, word.value), palette: withColour(now.outfit.palette, part.value, colour.value) } })
}

async function submit(): Promise<void> {
  if (!part.value || !word.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!(await props.studio.alter(props.sheet.id, props.view, { kind: 'recolour', part: part.value, colour: word.value }))) {
      error.value = t('studio.sheet.notQueued')
      return
    }
    if (alsoLook.value) changeLook()
    emit('close')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="t('studio.sheet.recolour.title', { view: label })" title-id="studio-recolour-title" :busy="busy" wide @close="emit('close')">
    <form class="flex min-h-0 flex-1 flex-col" novalidate data-testid="studio-recolour" @submit.prevent="submit">
      <div class="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-5 overflow-y-auto px-5 pb-4 phone:grid-cols-1">
        <div class="flex min-w-0 flex-col gap-4">
          <fieldset v-for="entry in groups" :key="entry.id" class="flex min-w-0 flex-col">
            <legend class="lm-label">{{ t('studio.sheet.recolour.part') }}: {{ t(`studio.sheet.recolour.${entry.id}`) }}</legend>
            <div class="flex flex-wrap gap-2">
              <label
                v-for="swatch in entry.swatches"
                :key="swatch.part"
                class="flex cursor-pointer items-center gap-2 rounded-md py-1 pr-3 pl-1 hairline has-focus-visible:focus-ring phone:min-h-touch"
                :class="chosen === `${entry.id}:${swatch.part}` ? 'border-accent bg-accent-soft' : 'border-border bg-sunken'"
              >
                <input type="radio" class="sr-only" name="studio-recolour-part" :value="`${entry.id}:${swatch.part}`" :checked="chosen === `${entry.id}:${swatch.part}`" :disabled="busy" :data-testid="`studio-recolour-part-${entry.id}-${swatch.part}`" @change="choose(entry.id, swatch)" />
                <span class="block size-6 flex-none rounded-sm hairline border-border-strong" :style="swatch.colour ? { backgroundColor: swatch.colour } : undefined" aria-hidden="true"></span>
                <span class="flex min-w-0 flex-col text-xs leading-tight">
                  <span class="truncate font-medium">{{ swatch.part }}</span>
                  <span class="truncate text-muted">{{ swatch.word || t('characters.colours.unset') }}</span>
                </span>
              </label>
            </div>
          </fieldset>

          <div class="flex flex-col">
            <label class="lm-label" for="studio-recolour-colour">{{ t('studio.sheet.recolour.colour') }}</label>
            <div class="flex items-center gap-3">
              <input id="studio-recolour-colour" v-model="colour" type="color" class="h-control w-[4rem] flex-none cursor-pointer rounded-sm hairline border-border-strong bg-surface p-[2px] phone:h-touch" :disabled="busy" aria-describedby="studio-recolour-hint" data-testid="studio-recolour-colour" />
              <span class="text-sm tabular-nums">{{ colour }}</span>
            </div>
            <p id="studio-recolour-hint" class="lm-hint">{{ t(unreadable ? 'studio.sheet.recolour.pictureFailed' : 'studio.sheet.recolour.pickHint') }}</p>
          </div>

          <p class="text-sm" role="status" data-testid="studio-recolour-word">{{ part && word ? t('studio.sheet.recolour.word', { part, word }) : t('studio.sheet.recolour.noWord') }}</p>

          <div class="flex flex-col">
            <label class="lm-check text-sm phone:min-h-touch">
              <input v-model="alsoLook" type="checkbox" :disabled="busy" aria-describedby="studio-recolour-look-hint" data-testid="studio-recolour-look" />
              {{ t('studio.sheet.recolour.look') }}
            </label>
            <p id="studio-recolour-look-hint" class="lm-hint">{{ t('studio.sheet.recolour.look.hint') }}</p>
          </div>
          <p class="lm-error-text min-h-[1.2em]" role="alert">{{ error }}</p>
        </div>

        <div class="relative min-w-0 self-start overflow-hidden rounded-md bg-sunken hairline border-border">
          <img
            class="block h-auto w-full"
            :class="[blur && !revealed ? 'scale-110 blur-[24px]' : pixels && 'cursor-crosshair']"
            :src="url"
            :alt="t('studio.sheet.recolour.picture', { view: label })"
            data-testid="studio-recolour-picture"
            @click="take"
          />
          <button v-if="blur && !revealed" type="button" class="absolute inset-0 z-1 grid cursor-pointer place-items-center bg-transparent -outline-offset-2" @click="revealed = true">
            <span class="inline-flex min-h-control items-center gap-2 rounded-pill bg-scrim px-4 text-on-scrim"><AppIcon name="eye" :size="18" />{{ t('lightbox.showMature') }}</span>
          </button>
        </div>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
        <button type="submit" class="lm-btn lm-btn--primary" :disabled="busy || !part || !word" data-testid="studio-recolour-submit">{{ busy ? t('common.loading') : t('studio.sheet.recolour.confirm') }}</button>
      </div>
    </form>
  </ModalShell>
</template>
