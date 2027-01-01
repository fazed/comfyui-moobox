/**
 * The measures of the neutral figure with their steps, the presets and the bases (GET characters/build). They are the
 * same for every character, so they are asked for once per page load and shared.
 */
import { ref } from 'vue'
import { charactersApi, type CharacterBuild, type CharacterProportions } from '@/api/characters'
import type { FigureAmounts } from '@/utils/figure'

const catalog = ref<CharacterBuild | null>(null)
const failed = ref(false)
let asked: Promise<void> | null = null

export function useCharacterBuild() {
  asked ??= charactersApi
    .build()
    .then((answer) => void (catalog.value = answer))
    .catch(() => {
      failed.value = true
      asked = null
    })
  return { catalog, failed }
}

/** For tests: forget the answer. */
export function resetCharacterBuild(): void {
  catalog.value = null
  failed.value = false
  asked = null
}

/** Where each measure of the proportions stands for the figure (utils/figure.ts); average ones are left out. */
export function figureAmounts(build: CharacterBuild, proportions: CharacterProportions): FigureAmounts {
  const part = proportions.figure && build.figures[proportions.figure]
  if (!part) return {}
  return Object.fromEntries(
    Object.entries(proportions.measures).flatMap(([measure, id]) => {
      const step = part.measures[measure]?.steps.find((entry) => entry.id === id)
      return step ? [[measure, step.amount]] : []
    }),
  )
}

/** The proportions with one measure at another step; the average step is not stored. */
export function withMeasure(build: CharacterBuild, proportions: CharacterProportions, measure: string, step: string): CharacterProportions {
  const measures = { ...proportions.measures }
  if (!proportions.figure || step === build.figures[proportions.figure].measures[measure]?.average) delete measures[measure]
  else measures[measure] = step
  return { figure: proportions.figure, measures }
}

/** The proportions for another figure: the measures stay where that figure has the same step, the others become average. */
export function withFigure(build: CharacterBuild, proportions: CharacterProportions, figure: CharacterProportions['figure']): CharacterProportions {
  if (!figure) return { figure: '', measures: {} }
  const known = build.figures[figure].measures
  return { figure, measures: Object.fromEntries(Object.entries(proportions.measures).filter(([measure, id]) => known[measure]?.steps.some((step) => step.id === id && id !== known[measure].average))) }
}
