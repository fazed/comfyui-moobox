<script setup lang="ts">
/**
 * The proportions of a character: the neutral figure (female or male), presets, and a slider per measure, with the
 * figure beside them following every change. The measures that matter most for the figure stand first, the last group
 * under More. The words the measures add to a prompt come from the manager, which makes them on every save.
 *
 * With `character` and `state` it edits that character of the library and can add the figure as a picture. With
 * `proportions` alone it edits nothing itself and reports every change as `update`, as the Look step of the Studio
 * uses it.
 */
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import CharacterFigure from './CharacterFigure.vue'
import { CHARACTER_FIGURES, type Character, type CharacterBuild, type CharacterFigureKind, type CharacterProportions } from '@/api/characters'
import { figureAmounts, withFigure, withMeasure } from '@/composables/useCharacterBuild'
import type { CharactersState } from '@/composables/useCharacters'
import { useToasts } from '@/composables/useFeedback'
import { blockImage } from '@/utils/designBlocks'
import { designBlock } from '@/utils/designSheet'
import { FIGURE_VIEWS, type FigureView } from '@/utils/figure'
import { t } from '@/i18n'

const props = defineProps<{ build: CharacterBuild; character?: Character; state?: CharactersState; outfit?: string; proportions?: CharacterProportions }>()
const emit = defineEmits<{ update: [proportions: CharacterProportions, typing: boolean] }>()

const toasts = useToasts()
const more = ref(false)
const drawing = ref(false)

const value = computed<CharacterProportions>(() => props.proportions ?? props.character?.proportions ?? { figure: '', measures: {} })
const kind = computed(() => value.value.figure)
const part = computed(() => (kind.value ? props.build.figures[kind.value] : null))
const amounts = computed(() => figureAmounts(props.build, value.value))
const captions = computed(() => Object.fromEntries(FIGURE_VIEWS.map((view) => [view, t(`characters.build.view.${view}`)])) as Record<FigureView, string>)
const groups = computed(() => (part.value ? (more.value ? part.value.groups : part.value.groups.slice(0, 2)) : []))

const stepOf = (measure: string) => {
  const entry = part.value!.measures[measure]
  return entry.steps.find((step) => step.id === (value.value.measures[measure] ?? entry.average)) ?? entry.steps[0]
}
const indexOf = (measure: string) => part.value!.measures[measure].steps.indexOf(stepOf(measure))

function change(proportions: CharacterProportions, typing = false): void {
  if (props.state) void props.state.edit({ proportions }, typing)
  else emit('update', proportions, typing)
}

const setFigure = (figure: CharacterFigureKind | '') => change(withFigure(props.build, value.value, figure))

const reset = () => change({ figure: kind.value, measures: {} })

function slide(measure: string, event: Event, typing: boolean): void {
  const step = part.value!.measures[measure].steps[Number((event.target as HTMLInputElement).value)]
  if (step) change(withMeasure(props.build, value.value, measure, step.id), typing)
}

function applyPreset(id: string): void {
  const preset = props.build.presets.find((entry) => entry.id === id)
  if (preset && kind.value) change({ figure: kind.value, measures: { ...preset.measures[kind.value] } })
}

const presetOn = (id: string) => {
  const measures = props.build.presets.find((entry) => entry.id === id)?.measures[kind.value as CharacterFigureKind] ?? {}
  return JSON.stringify(Object.entries(measures).sort()) === JSON.stringify(Object.entries(value.value.measures).sort())
}

/** The proportions and the colours as one picture, added to the images of the character. */
async function addPicture(): Promise<void> {
  const { character, state } = props
  if (!kind.value || !character || !state) return
  drawing.value = true
  try {
    const outfit = character.outfits.find((entry) => entry.id === props.outfit)
    const block = designBlock(props.build, {
      face: character.face,
      body: character.body,
      proportions: value.value,
      palette: character.palette ?? {},
      outfit: outfit ? { name: outfit.name, tags: outfit.tags, palette: outfit.palette ?? {} } : null,
    })
    if (!block) return
    const blob = await blockImage(block)
    await state.addImages([new File([blob], t('characters.build.pictureName', { name: character.name }), { type: 'image/png' })], outfit?.id ?? '')
  } catch (err) {
    toasts.error(t('characters.build.pictureFailed', { error: (err as Error).message }))
  } finally {
    drawing.value = false
  }
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="character-build-title" data-testid="character-build">
    <div class="flex flex-wrap items-center gap-2">
      <h3 id="character-build-title" class="lm-overline">{{ t('characters.build.title') }}</h3>
      <span class="flex-1" aria-hidden="true"></span>
      <slot name="actions" />
      <button v-if="kind && character && state" type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="drawing" :title="t('characters.build.pictureHint')" data-testid="character-build-picture" @click="addPicture">
        <AppIcon name="image" :size="14" />{{ t('characters.build.picture') }}
      </button>
    </div>
    <div class="lm-seg max-w-[24rem]" role="radiogroup" :aria-label="t('characters.build.figure')">
      <label v-for="value in (['', ...CHARACTER_FIGURES] as const)" :key="value">
        <input type="radio" class="peer sr-only" name="character-figure" :value="value" :checked="kind === value" :data-testid="`character-figure-${value || 'none'}`" @change="setFigure(value)" />
        <span class="lm-seg__opt whitespace-nowrap">{{ t(`characters.build.figure.${value || 'none'}`) }}</span>
      </label>
    </div>
    <p v-if="!kind" class="lm-hint">{{ t('characters.build.noneHint') }}</p>

    <div v-if="part && kind" class="grid grid-cols-[minmax(0,24rem)_minmax(0,1fr)] items-start gap-6 phone:grid-cols-1">
      <div class="flex min-w-0 flex-col gap-3">
        <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="t('characters.build.presets')">
          <span class="lm-label mb-0">{{ t('characters.build.presets') }}</span>
          <button
            v-for="preset in build.presets"
            :key="preset.id"
            type="button"
            class="lm-chip phone:min-h-touch phone:px-3"
            :class="presetOn(preset.id) ? 'lm-chip--active font-medium' : ''"
            :aria-pressed="presetOn(preset.id)"
            :data-testid="`character-preset-${preset.id}`"
            @click="applyPreset(preset.id)"
          >
            {{ preset.label }}
          </button>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" :disabled="!Object.keys(value.measures).length" data-testid="character-build-reset" @click="reset">
            {{ t('characters.build.reset') }}
          </button>
        </div>
        <template v-for="(group, at) in groups" :key="at">
          <div v-for="measure in group" :key="measure" class="grid grid-cols-[6.5rem_minmax(0,1fr)] items-start gap-x-3 phone:grid-cols-1" data-testid="character-measure">
            <label class="lm-label mb-0 flex items-baseline justify-between gap-2" :for="`character-measure-${measure}`">
              <span>{{ part.measures[measure].label }}</span>
            </label>
            <div class="flex min-w-0 flex-col">
              <input
                :id="`character-measure-${measure}`"
                class="w-full accent-accent phone:min-h-touch"
                type="range"
                min="0"
                :max="part.measures[measure].steps.length - 1"
                step="1"
                :value="indexOf(measure)"
                :aria-valuetext="stepOf(measure).label"
                :data-testid="`character-measure-${measure}`"
                @input="slide(measure, $event, true)"
                @change="slide(measure, $event, false)"
              />
              <p class="flex flex-wrap items-baseline justify-between gap-x-3 text-xs">
                <span class="font-medium" :data-testid="`character-measure-${measure}-value`">{{ stepOf(measure).label }}</span>
                <span v-if="stepOf(measure).tags" class="text-muted">{{ stepOf(measure).tags }}</span>
              </p>
            </div>
          </div>
        </template>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm self-start phone:min-h-touch" :aria-expanded="more" data-testid="character-build-more" @click="more = !more">
          <AppIcon :name="more ? 'chevronDown' : 'chevronRight'" :size="14" />{{ t(more ? 'characters.build.less' : 'characters.build.more') }}
        </button>
        <p class="lm-hint">{{ t('characters.build.hint') }}</p>
        <p v-if="character?.words.build_tags" class="text-xs text-muted" data-testid="character-build-words">
          <span class="font-medium text-fg">{{ t('characters.build.words') }}</span> {{ character?.words.build_tags }}
        </p>
      </div>
      <CharacterFigure class="sticky top-4 phone:static" :kind="kind" :amounts="amounts" :label="t('characters.build.figureLabel', { figure: t(`characters.build.figure.${kind}`) })" :captions="captions" />
    </div>
  </section>
</template>
