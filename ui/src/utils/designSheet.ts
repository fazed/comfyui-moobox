/**
 * The blocks under the views of a design sheet, for one look: the proportions (the neutral figure from the front, the
 * side and the back with its measures) and the colours. The editor of a character adds the same blocks as a picture.
 */

import type { CharacterBuild, CharacterPalette, CharacterProportions } from '@/api/characters'
import { figureAmounts } from '@/composables/useCharacterBuild'
import { bodySwatches, outfitSwatches } from './characterColours'
import { coloursBlock, proportionsBlock, stacked, type Block } from './designBlocks'
import { FIGURE_VIEWS, type FigureView } from './figure'
import { t } from '@/i18n'

export interface DesignSubject {
  face: string
  body: string
  proportions: CharacterProportions
  palette: CharacterPalette
  outfit: { name: string; tags: string; palette: CharacterPalette } | null
}

/** The label of the step each measure of the figure stands at, in the order of the figure's list. */
export function measureRows(build: CharacterBuild, proportions: CharacterProportions): { label: string; value: string }[] {
  const part = proportions.figure && build.figures[proportions.figure]
  if (!part) return []
  return part.groups.flat().map((measure) => {
    const entry = part.measures[measure]
    return { label: entry.label, value: (entry.steps.find((step) => step.id === (proportions.measures[measure] ?? entry.average)) ?? entry.steps[0]).label }
  })
}

/** The blocks that say something: proportions with a figure, colours with a colour; null when there is neither. */
export function designBlock(build: CharacterBuild, subject: DesignSubject, show: { proportions: boolean; colours: boolean } = { proportions: true, colours: true }): Block | null {
  const figure = subject.proportions.figure
  const views = Object.fromEntries(FIGURE_VIEWS.map((view) => [view, t(`characters.build.view.${view}`)])) as Record<FigureView, string>
  const groups = [
    { title: t('characters.colours.body'), swatches: bodySwatches(subject.face, subject.body, subject.palette) },
    ...(subject.outfit ? [{ title: subject.outfit.name || t('characters.outfits'), swatches: outfitSwatches(subject.outfit.tags, subject.outfit.palette) }] : []),
  ]
  const blocks = [
    ...(show.proportions && figure ? [proportionsBlock(figure, figureAmounts(build, subject.proportions), measureRows(build, subject.proportions), { title: t('characters.build.title'), views })] : []),
    ...(show.colours && groups.some((group) => group.swatches.some((swatch) => swatch.colour)) ? [coloursBlock(groups, { title: t('characters.colours.title') })] : []),
  ]
  return blocks.length ? stacked(blocks) : null
}
