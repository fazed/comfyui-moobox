/**
 * The two blocks a design sheet has below its views: **Proportions** (the neutral figure from the front, the side and
 * the back, with the measures) and **Colours** (the swatches with name and hex value). `proportionsBlock` and
 * `coloursBlock` lay a block out as a list of drawing steps, which `paint` draws on a canvas; the figure is the one of
 * utils/figure.ts. The colours are fixed: a sheet is a picture on white, whatever the theme of the page.
 */

import { FIGURE_VIEWS, figureDrawing, type FigureAmounts, type FigureKind, type FigureTone, type FigureView } from './figure'
import { inkOn, type Swatch } from './characterColours'

export type BlockStep =
  | { kind: 'rect'; x: number; y: number; width: number; height: number; fill: string; stroke?: string }
  | { kind: 'line'; x1: number; y1: number; x2: number; y2: number; stroke: string }
  | { kind: 'text'; x: number; y: number; text: string; size: number; weight: number; fill: string; align: 'left' | 'center' | 'right' }
  | { kind: 'path'; x: number; y: number; scale: number; d: string; fill: string }

export interface Block {
  width: number
  height: number
  steps: BlockStep[]
}

export const SHEET = { paper: '#ffffff', ink: '#1f1f23', muted: '#6b7078', line: '#d9dbe0', swatchEdge: '#c4c7cd' } as const
const TONES: Record<FigureTone, string> = { body: '#bfc2c7', shade: '#a9adb3', light: '#d2d4d8', line: '#8d9198' }
const MARGIN = 48
const TITLE = 34
const TEXT = 24

const title = (text: string, y: number): BlockStep => ({ kind: 'text', x: MARGIN, y, text, size: TITLE, weight: 600, fill: SHEET.ink, align: 'left' })

/** The figure of a kind in the three views with its head lines, and beside it the measures as rows of name and value. */
export function proportionsBlock(kind: FigureKind, amounts: FigureAmounts, rows: { label: string; value: string }[], labels: { title: string; views: Record<FigureView, string> }, width = 1600): Block {
  const steps: BlockStep[] = [title(labels.title, MARGIN + TITLE)]
  const top = MARGIN + TITLE + 40
  const figureHeight = 620
  const drawings = FIGURE_VIEWS.map((view) => figureDrawing(kind, view, amounts))
  const scale = figureHeight / drawings[0].height
  const column = drawings[0].width * scale
  const left = MARGIN + 44
  for (const [index, y] of drawings[0].headLines.entries()) {
    steps.push({ kind: 'line', x1: MARGIN + 30, y1: top + y * scale, x2: left + column * drawings.length, y2: top + y * scale, stroke: SHEET.line })
    if (index < drawings[0].headLines.length - 1) steps.push({ kind: 'text', x: MARGIN + 22, y: top + y * scale + 22, text: String(index + 1), size: 18, weight: 400, fill: SHEET.muted, align: 'right' })
  }
  for (const [index, drawing] of drawings.entries()) {
    const x = left + column * index
    for (const shape of drawing.shapes) steps.push({ kind: 'path', x, y: top, scale, d: shape.d, fill: TONES[shape.tone] })
    steps.push({ kind: 'text', x: x + column / 2, y: top + figureHeight + 36, text: labels.views[FIGURE_VIEWS[index]], size: TEXT, weight: 500, fill: SHEET.muted, align: 'center' })
  }
  const listLeft = Math.max(left + column * drawings.length + 60, width * 0.62)
  for (const [index, row] of rows.entries()) {
    const y = top + 30 + index * 44
    steps.push({ kind: 'text', x: listLeft, y, text: row.label, size: TEXT, weight: 400, fill: SHEET.muted, align: 'left' })
    steps.push({ kind: 'text', x: width - MARGIN, y, text: row.value, size: TEXT, weight: 600, fill: SHEET.ink, align: 'right' })
  }
  return { width, height: Math.max(top + figureHeight + 36, top + 30 + rows.length * 44) + MARGIN, steps }
}

/** The swatches per group (body, and the outfit) with the part, the colour word and the hex value under each. */
export function coloursBlock(groups: { title: string; swatches: Swatch[] }[], labels: { title: string }, width = 1600): Block {
  const steps: BlockStep[] = [title(labels.title, MARGIN + TITLE)]
  const size = 132
  const gap = 28
  const perRow = Math.max(1, Math.floor((width - MARGIN * 2 + gap) / (size + gap)))
  let y = MARGIN + TITLE + 34
  for (const group of groups) {
    const shown = group.swatches.filter((swatch) => swatch.colour)
    if (!shown.length) continue
    steps.push({ kind: 'text', x: MARGIN, y: y + TEXT, text: group.title, size: TEXT, weight: 500, fill: SHEET.muted, align: 'left' })
    y += TEXT + 18
    for (const [index, swatch] of shown.entries()) {
      const x = MARGIN + (index % perRow) * (size + gap)
      const rowY = y + Math.floor(index / perRow) * (size + 84)
      steps.push({ kind: 'rect', x, y: rowY, width: size, height: size, fill: swatch.colour, stroke: SHEET.swatchEdge })
      steps.push({ kind: 'text', x: x + size / 2, y: rowY + size - 14, text: swatch.colour, size: 18, weight: 500, fill: inkOn(swatch.colour), align: 'center' })
      steps.push({ kind: 'text', x, y: rowY + size + 30, text: swatch.part, size: 22, weight: 600, fill: SHEET.ink, align: 'left' })
      if (swatch.word) steps.push({ kind: 'text', x, y: rowY + size + 58, text: swatch.word, size: 20, weight: 400, fill: SHEET.muted, align: 'left' })
    }
    y += Math.ceil(shown.length / perRow) * (size + 84) + 10
  }
  return { width, height: y + MARGIN - 10, steps }
}

/** The blocks one under the other as one list of steps. */
export function stacked(blocks: Block[]): Block {
  let height = 0
  const steps: BlockStep[] = []
  for (const block of blocks) {
    const offset = height
    steps.push(...block.steps.map((step): BlockStep => (step.kind === 'line' ? { ...step, y1: step.y1 + offset, y2: step.y2 + offset } : { ...step, y: step.y + offset })))
    height += block.height
  }
  return { width: Math.max(0, ...blocks.map((block) => block.width)), height, steps }
}

const FONT = "Geist, ui-sans-serif, system-ui, 'Segoe UI', Roboto, Arial, sans-serif"

/** Draws the steps, moved by (left, top). */
export function paint(context: CanvasRenderingContext2D, steps: BlockStep[], left = 0, top = 0): void {
  for (const step of steps) {
    if (step.kind === 'rect') {
      context.fillStyle = step.fill
      context.fillRect(left + step.x, top + step.y, step.width, step.height)
      if (step.stroke) {
        context.strokeStyle = step.stroke
        context.lineWidth = 2
        context.strokeRect(left + step.x, top + step.y, step.width, step.height)
      }
    } else if (step.kind === 'line') {
      context.strokeStyle = step.stroke
      context.lineWidth = 2
      context.beginPath()
      context.moveTo(left + step.x1, top + step.y1)
      context.lineTo(left + step.x2, top + step.y2)
      context.stroke()
    } else if (step.kind === 'text') {
      context.fillStyle = step.fill
      context.font = `${step.weight} ${step.size}px ${FONT}`
      context.textAlign = step.align
      context.textBaseline = 'alphabetic'
      context.fillText(step.text, left + step.x, top + step.y)
    } else {
      context.save()
      context.translate(left + step.x, top + step.y)
      context.scale(step.scale, step.scale)
      context.fillStyle = step.fill
      context.fill(new Path2D(step.d))
      context.restore()
    }
  }
}

/** The text of a block is drawn in the font of the app, which the page may not have used in these weights yet. */
export async function blockFonts(): Promise<void> {
  await Promise.all([400, 500, 600].map((weight) => document.fonts?.load(`${weight} 24px Geist`).catch(() => undefined)))
}

/** The block as a PNG on white. */
export async function blockImage(block: Block): Promise<Blob> {
  const canvas = document.createElement('canvas')
  canvas.width = block.width
  canvas.height = block.height
  const context = canvas.getContext('2d')
  if (!context) throw new Error('This browser cannot draw the picture.')
  await blockFonts()
  context.fillStyle = SHEET.paper
  context.fillRect(0, 0, block.width, block.height)
  paint(context, block.steps)
  return new Promise((resolve, reject) => canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('This browser cannot draw the picture.'))), 'image/png'))
}
