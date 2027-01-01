<script setup lang="ts">
/**
 * The neutral figure of a character: a grey proportion figure that follows the measures, seen from the front, the side and the back in one drawing,
 * with a line per head length. It holds no texts of its own: the page passes the label and the captions.
 */
import { computed } from 'vue'
import { FIGURE_VIEWS, figureDrawing, type FigureAmounts, type FigureKind, type FigureTone, type FigureView } from '@/utils/figure'

const props = withDefaults(defineProps<{
  kind: FigureKind
  amounts: FigureAmounts
  label: string
  views?: FigureView[]
  lines?: boolean
  captions?: Record<FigureView, string>
}>(), { views: () => [...FIGURE_VIEWS], lines: true, captions: undefined })

const GUTTER = 44
const CAPTION = 56

/** The figure in the grey of the theme; the shade is that grey darkened and the light that grey lightened, so both read on a light and on a dark page. */
const BODY = 'color-mix(in srgb, var(--lm-color-muted) 44%, var(--lm-color-surface))'
const TONES: Record<FigureTone, string> = {
  body: BODY,
  shade: `color-mix(in srgb, ${BODY} 87%, black)`,
  light: `color-mix(in srgb, ${BODY} 84%, white)`,
  line: `color-mix(in srgb, ${BODY} 68%, black)`,
}

const drawings = computed(() => props.views.map((view) => ({ view, ...figureDrawing(props.kind, view, props.amounts) })))
const box = computed(() => {
  const first = drawings.value[0] ?? figureDrawing(props.kind, 'front', props.amounts)
  const gutter = props.lines ? GUTTER : 0
  return { gutter, view: first.width, width: gutter + first.width * drawings.value.length, height: first.height + (props.captions ? CAPTION : 0), figure: first.height, headLines: first.headLines }
})
const numbers = computed(() => box.value.headLines.slice(1).map((y, index) => ({ text: index + 1, y: (y + box.value.headLines[index]) / 2 })))
</script>

<template>
  <svg class="h-auto w-full" :viewBox="`0 0 ${box.width} ${box.height}`" role="img" :aria-label="label" data-testid="character-figure">
    <g v-if="lines" aria-hidden="true">
      <line v-for="y in box.headLines" :key="y" class="stroke-border-strong" :x1="box.gutter" :x2="box.width" :y1="y" :y2="y" stroke-width="1" vector-effect="non-scaling-stroke" />
      <text v-for="number in numbers" :key="number.text" class="fill-muted" :x="box.gutter / 2" :y="number.y" font-size="30" text-anchor="middle" dominant-baseline="central">{{ number.text }}</text>
    </g>
    <g v-for="(drawing, index) in drawings" :key="drawing.view" :transform="`translate(${box.gutter + index * box.view} 0)`" :data-view="drawing.view">
      <path v-for="(shape, at) in drawing.shapes" :key="at" :d="shape.d" :style="{ fill: TONES[shape.tone] }" />
      <text v-if="captions" class="fill-muted" :x="box.view / 2" :y="box.figure + CAPTION / 2" font-size="32" text-anchor="middle" dominant-baseline="central">{{ captions[drawing.view] }}</text>
    </g>
  </svg>
</template>
