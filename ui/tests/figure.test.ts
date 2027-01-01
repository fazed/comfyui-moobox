/** The neutral figure: its box, its head lines, what every measure changes and leaves alone, and the paths it gives. */
import { describe, expect, it } from 'vitest'
import { FIGURE_TONES, FIGURE_VIEWS, figureDrawing, type FigureAmounts, type FigureDrawing, type FigureKind, type FigureShape } from '@/utils/figure'

const KINDS: FigureKind[] = ['female', 'male']
const MEASURES = ['chest', 'waist', 'glutes', 'hips', 'shoulders', 'legs', 'arms', 'muscle', 'fat'] as const
const every = (value: number): FigureAmounts => Object.fromEntries(MEASURES.map((key) => [key, value]))
const EXTREMES: FigureAmounts[] = [{}, { ...every(-1), height: 6 }, { ...every(1), height: 9 }, { ...every(1), height: 6 }, { ...every(-1), height: 9 }]

interface Box { left: number; right: number; top: number; bottom: number }

/** The box around every point a path names; an arc counts as a full circle around its ends, which is what the figure uses it for. */
function boxOf(d: string): Box {
  const xs: number[] = []
  const ys: number[] = []
  for (const [, command, rest] of d.matchAll(/([A-Z])([^A-Z]*)/g)) {
    const values = rest.trim().split(/\s+/).filter(Boolean).map(Number)
    if (command === 'A') {
      for (let at = 0; at < values.length; at += 7) {
        xs.push(values[at + 5])
        ys.push(values[at + 6] - values[at + 1], values[at + 6] + values[at + 1])
      }
    } else {
      for (let at = 0; at < values.length; at += 2) {
        xs.push(values[at])
        ys.push(values[at + 1])
      }
    }
  }
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) }
}

function around(shapes: FigureShape[]): Box {
  const boxes = shapes.map((shape) => boxOf(shape.d))
  return { left: Math.min(...boxes.map((box) => box.left)), right: Math.max(...boxes.map((box) => box.right)), top: Math.min(...boxes.map((box) => box.top)), bottom: Math.max(...boxes.map((box) => box.bottom)) }
}

const width = (shapes: FigureShape[]) => around(shapes).right - around(shapes).left
const paths = (shapes: FigureShape[]) => shapes.map((shape) => shape.d)
/** The shapes that lie wholly between two heights. */
const between = (drawing: FigureDrawing, from: number, to: number) => drawing.shapes.filter((shape) => boxOf(shape.d).top >= from && boxOf(shape.d).bottom <= to)
const toned = (drawing: FigureDrawing, tone: FigureShape['tone']) => drawing.shapes.filter((shape) => shape.tone === tone)

/** The points along a path of lines and curves, twelve to a curve. */
function trace(d: string): [number, number][] {
  const points: [number, number][] = []
  for (const [, command, rest] of d.matchAll(/([A-Z])([^A-Z]*)/g)) {
    const values = rest.trim().split(/\s+/).filter(Boolean).map(Number)
    if (command === 'M' || command === 'L') points.push([values[0], values[1]])
    if (command !== 'C') continue
    const [x0, y0] = points[points.length - 1]
    const [x1, y1, x2, y2, x3, y3] = values
    for (let step = 1; step <= 12; step += 1) {
      const t = step / 12
      const u = 1 - t
      points.push([u * u * u * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3, u * u * u * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3])
    }
  }
  return points
}

/** The outline of the figure is its first shape. Where it crosses the height `y`, from left to right. */
function crossings(drawing: FigureDrawing, y: number): number[] {
  const points = trace(drawing.shapes[0].d)
  const xs: number[] = []
  points.forEach(([x, py], index) => {
    const [nx, ny] = points[(index + 1) % points.length]
    if ((py < y) !== (ny < y)) xs.push(x + ((y - py) / (ny - py)) * (nx - x))
  })
  return xs.sort((a, b) => a - b)
}
/** How wide the trunk is at a height: between the crossings nearest to the middle, so without the arms. */
function trunk(drawing: FigureDrawing, y: number): number {
  const xs = crossings(drawing, y)
  const middle = drawing.width / 2
  return Math.min(...xs.filter((x) => x > middle)) - Math.max(...xs.filter((x) => x < middle))
}
/** The part of the outline between two heights. */
const stretch = (drawing: FigureDrawing, from: number, to: number) => trace(drawing.shapes[0].d).filter(([, y]) => y >= from && y <= to)
const foremost = (drawing: FigureDrawing, from: number, to: number) => Math.max(...stretch(drawing, from, to).map(([x]) => x))
/** Front and back: the crotch, the lowest point of the outline on the middle. Side: the height where the glutes reach furthest back. */
function hipHeight(drawing: FigureDrawing, side: boolean): number {
  const points = trace(drawing.shapes[0].d)
  if (side) return stretch(drawing, 300, 520).reduce((best, point) => (point[0] < best[0] ? point : best))[1]
  return Math.max(...points.filter(([x]) => x === drawing.width / 2).map(([, y]) => y))
}
/** The seam of the knee is the first fine line under the hands. */
const kneeHeight = (drawing: FigureDrawing) => Math.min(...toned(drawing, 'line').map((shape) => boxOf(shape.d)).filter((box) => box.top > 500).map(centre))
/** Front and back: the upper arm, the outermost part of the outline at the chest. Side: the arm is the one light shape. */
function armWidth(drawing: FigureDrawing, side: boolean): number {
  if (side) return width(toned(drawing, 'light'))
  const xs = crossings(drawing, 250)
  return xs[xs.length - 1] - xs[xs.length - 2]
}
const centre = (box: Box) => Math.round((box.top + box.bottom) * 50) / 100

describe('the box of the figure', () => {
  it('is the same for every kind, view and amount, and the figure stands in it from the crown to the ground', () => {
    const first = figureDrawing('female', 'front')
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) for (const amounts of EXTREMES) {
      const drawing = figureDrawing(kind, view, amounts)
      expect([drawing.width, drawing.height, drawing.ground, drawing.top]).toEqual([first.width, first.height, first.ground, first.top])
      const box = around(drawing.shapes)
      expect(box.top).toBe(drawing.top)
      expect(box.bottom).toBe(drawing.ground)
      expect(box.left).toBeGreaterThanOrEqual(0)
      expect(box.right).toBeLessThanOrEqual(drawing.width)
    }
    expect(first.ground).toBeLessThan(first.height)
    expect(first.top).toBeGreaterThan(0)
  })

  it('draws the front and the back the same on both sides of the middle', () => {
    for (const kind of KINDS) for (const view of ['front', 'back'] as const) for (const amounts of EXTREMES) {
      const drawing = figureDrawing(kind, view, amounts)
      const boxes = drawing.shapes.map((shape) => ({ tone: shape.tone, ...boxOf(shape.d) }))
      for (const box of boxes) {
        const twin = boxes.find((other) => other.tone === box.tone && Math.abs(other.left - (drawing.width - box.right)) < 0.03 && Math.abs(other.right - (drawing.width - box.left)) < 0.03 && Math.abs(other.top - box.top) < 0.03 && Math.abs(other.bottom - box.bottom) < 0.03)
        expect(twin, `${kind} ${view}`).toBeDefined()
      }
    }
  })
})

describe('the amounts', () => {
  it('counts a missing or unusable amount as average', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      const average = figureDrawing(kind, view)
      expect(figureDrawing(kind, view, {})).toEqual(average)
      expect(figureDrawing(kind, view, { ...every(0), height: 7.5 })).toEqual(average)
      expect(figureDrawing(kind, view, { ...every(Number.NaN), height: Number.NaN })).toEqual(average)
      expect(figureDrawing(kind, view, { muscle: -1 })).toEqual(average)
    }
  })

  it('clamps an amount to its range', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      expect(figureDrawing(kind, view, { ...every(7), height: 20 })).toEqual(figureDrawing(kind, view, { ...every(1), height: 9 }))
      expect(figureDrawing(kind, view, { ...every(-7), height: 2 })).toEqual(figureDrawing(kind, view, { ...every(-1), muscle: 0, height: 6 }))
    }
  })
})

describe('the head lines', () => {
  it('stand a head length apart from the crown down and end on the ground', () => {
    const { headLines, top, ground } = figureDrawing('female', 'front')
    expect(headLines).toHaveLength(9)
    headLines.slice(0, 8).forEach((y, index) => expect(y).toBeCloseTo(top + (index * (ground - top)) / 7.5, 1))
    expect(headLines[8]).toBe(ground)
    for (const heads of [6, 7, 8, 9]) {
      const lines = figureDrawing('male', 'side', { height: heads }).headLines
      expect(lines).toHaveLength(heads + 1)
      lines.forEach((y, index) => expect(y).toBeCloseTo(top + (index * (ground - top)) / heads, 1))
    }
    expect(figureDrawing('male', 'back', { height: 6.5 }).headLines).toHaveLength(8)
  })

  it('make the head smaller with more heads while the figure keeps its height', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      const headOf = (heads: number) => {
        const drawing = figureDrawing(kind, view, { height: heads })
        const head = drawing.shapes.map((shape) => boxOf(shape.d)).find((box) => box.top === drawing.top)!
        expect(head.bottom).toBeCloseTo(drawing.headLines[1], 1)
        return head
      }
      expect(headOf(9).right - headOf(9).left).toBeLessThan(headOf(6).right - headOf(6).left)
    }
  })
})

describe('what a measure changes', () => {
  const HEAD = 130
  const KNEES = 520
  const views = (kind: FigureKind, amounts?: FigureAmounts) => ({ front: figureDrawing(kind, 'front', amounts), side: figureDrawing(kind, 'side', amounts), back: figureDrawing(kind, 'back', amounts) })

  it('shoulders: a wider front and back above the waist, the same side and legs', () => {
    for (const kind of KINDS) {
      const [narrow, average, broad] = [-1, 0, 1].map((shoulders) => views(kind, { shoulders }))
      for (const view of ['front', 'back'] as const) {
        const upper = (drawing: FigureDrawing) => width(between(drawing, 0, 330))
        expect(upper(narrow[view])).toBeLessThan(upper(average[view]))
        expect(upper(average[view])).toBeLessThan(upper(broad[view]))
        expect(paths(between(broad[view], KNEES, 800))).toEqual(paths(between(average[view], KNEES, 800)))
        expect(stretch(broad[view], KNEES, 800)).toEqual(stretch(average[view], KNEES, 800))
      }
      expect(broad.side).toEqual(average.side)
    }
  })

  it('chest: a deeper side; for the female figure the back stays the same', () => {
    for (const kind of KINDS) {
      const [small, average, half, large] = [-1, 0, 0.5, 1].map((chest) => views(kind, { chest }))
      const front = (drawing: FigureDrawing) => foremost(drawing, HEAD, 420)
      expect(front(small.side)).toBeLessThan(front(average.side))
      expect(front(average.side)).toBeLessThan(front(half.side))
      expect(front(half.side)).toBeLessThan(front(large.side))
      expect(around(large.side.shapes).left).toBeCloseTo(around(average.side.shapes).left, 0)
      expect(paths(between(large.side, KNEES, 800))).toEqual(paths(between(average.side, KNEES, 800)))
      expect(stretch(large.side, KNEES, 800)).toEqual(stretch(average.side, KNEES, 800))
      expect(paths(large.front.shapes)).not.toEqual(paths(average.front.shapes))
      expect(paths(between(large.front, KNEES, 800))).toEqual(paths(between(average.front, KNEES, 800)))
      expect(stretch(large.front, KNEES, 800)).toEqual(stretch(average.front, KNEES, 800))
    }
    expect(views('female', { chest: 1 }).back).toEqual(views('female').back)
    expect(views('female', { chest: -1 }).back).toEqual(views('female').back)
    expect(paths(views('male', { chest: 1 }).back.shapes)).not.toEqual(paths(views('male').back.shapes))
  })

  it('waist: a wider middle in the front and the back, the same side, head and legs', () => {
    for (const kind of KINDS) {
      const [narrow, average, wide] = [-1, 0, 1].map((waist) => views(kind, { waist }))
      for (const view of ['front', 'back'] as const) {
        const middle = (drawing: FigureDrawing) => trunk(drawing, 290)
        expect(middle(narrow[view])).toBeLessThan(middle(average[view]))
        expect(middle(average[view])).toBeLessThan(middle(wide[view]))
        expect(paths(between(wide[view], 0, HEAD))).toEqual(paths(between(average[view], 0, HEAD)))
        expect(paths(between(wide[view], KNEES, 800))).toEqual(paths(between(average[view], KNEES, 800)))
        expect(stretch(wide[view], KNEES, 800)).toEqual(stretch(average[view], KNEES, 800))
      }
      expect(wide.side).toEqual(average.side)
    }
  })

  it('glutes: a deeper side behind, the same front', () => {
    for (const kind of KINDS) {
      const [flat, average, large] = [-1, 0, 1].map((glutes) => views(kind, { glutes }))
      const behind = (drawing: FigureDrawing) => around(drawing.shapes).left
      expect(behind(large.side)).toBeLessThan(behind(average.side))
      expect(behind(average.side)).toBeLessThanOrEqual(behind(flat.side))
      expect(paths(flat.side.shapes)).not.toEqual(paths(average.side.shapes))
      expect(around(large.side.shapes).right).toBe(around(average.side.shapes).right)
      expect(large.front).toEqual(average.front)
      expect(paths(large.back.shapes)).not.toEqual(paths(average.back.shapes))
    }
  })

  it('hips: a wider pelvis in the front and the back, the same side and chest', () => {
    for (const kind of KINDS) {
      const [narrow, average, wide] = [-1, 0, 1].map((hips) => views(kind, { hips }))
      for (const view of ['front', 'back'] as const) {
        const pelvis = (drawing: FigureDrawing) => trunk(drawing, 375)
        expect(pelvis(narrow[view])).toBeLessThan(pelvis(average[view]))
        expect(pelvis(average[view])).toBeLessThan(pelvis(wide[view]))
        expect(paths(between(wide[view], 0, HEAD))).toEqual(paths(between(average[view], 0, HEAD)))
      }
      expect(wide.side).toEqual(average.side)
    }
  })

  it('legs: the hips and knees move, the head, the shoulders and the ground stay', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      const [short, average, long] = [-1, 0, 1].map((legs) => figureDrawing(kind, view, { legs }))
      const side = view === 'side'
      expect(hipHeight(long, side)).toBeLessThan(hipHeight(average, side))
      expect(hipHeight(average, side)).toBeLessThan(hipHeight(short, side))
      expect(kneeHeight(long)).toBeLessThan(kneeHeight(average))
      expect(kneeHeight(average)).toBeLessThan(kneeHeight(short))
      const shoulder = (drawing: FigureDrawing) => (side ? boxOf(toned(drawing, 'light')[0].d).top : crossings(drawing, 170))
      expect(shoulder(long)).toEqual(shoulder(average))
      expect(stretch(long, 770, 800)).toEqual(stretch(average, 770, 800))
      expect(paths(between(long, 0, HEAD))).toEqual(paths(between(average, 0, HEAD)))
      expect(around(long.shapes).bottom).toBe(average.ground)
    }
  })

  it('arms: thicker arms, the same legs and head', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      const [thin, average, thick] = [-1, 0, 1].map((arms) => figureDrawing(kind, view, { arms }))
      const arm = (drawing: FigureDrawing) => armWidth(drawing, view === 'side')
      expect(arm(thin)).toBeLessThan(arm(average))
      expect(arm(average)).toBeLessThan(arm(thick))
      expect(stretch(thick, KNEES, 800)).toEqual(stretch(average, KNEES, 800))
      expect(paths(between(thick, 0, HEAD))).toEqual(paths(between(average, 0, HEAD)))
      expect(paths(between(thick, KNEES, 800))).toEqual(paths(between(average, KNEES, 800)))
    }
  })

  it('muscle and fat: more girth in every view', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) {
      const average = figureDrawing(kind, view)
      expect(width(figureDrawing(kind, view, { muscle: 1 }).shapes)).toBeGreaterThan(width(average.shapes))
      expect(width(figureDrawing(kind, view, { fat: 1 }).shapes)).toBeGreaterThan(width(average.shapes))
      expect(paths(figureDrawing(kind, view, { fat: -1 }).shapes)).not.toEqual(paths(average.shapes))
      expect(paths(between(figureDrawing(kind, view, { fat: 1 }), 0, 100))).toEqual(paths(between(average, 0, 100)))
    }
    for (const kind of KINDS) {
      const belly = (fat: number) => foremost(figureDrawing(kind, 'side', { fat }), 300, 370)
      expect(belly(1)).toBeGreaterThan(belly(0))
      expect(belly(0)).toBeGreaterThan(belly(-1))
    }
  })
})

describe('the shapes', () => {
  it('are closed paths of absolute commands and finite numbers of at most two decimals', () => {
    for (const kind of KINDS) for (const view of FIGURE_VIEWS) for (const amounts of EXTREMES) {
      for (const { d, tone } of figureDrawing(kind, view, amounts).shapes) {
        expect(FIGURE_TONES).toContain(tone)
        expect(d).toMatch(/^M [^a-z]* Z$/)
        expect(d.replace(/-?\d+(\.\d{1,2})?(?![\d.e])/g, '').replace(/[MLCQZA ]/g, '')).toBe('')
      }
    }
  })

  it('differ between the female and the male figure, and between the front and the back', () => {
    for (const view of FIGURE_VIEWS) expect(paths(figureDrawing('female', view).shapes)).not.toEqual(paths(figureDrawing('male', view).shapes))
    const upper = (kind: FigureKind) => width(between(figureDrawing(kind, 'front'), 0, 330))
    expect(upper('male')).toBeGreaterThan(upper('female'))
    for (const kind of KINDS) {
      const front = figureDrawing(kind, 'front').shapes
      const back = figureDrawing(kind, 'back').shapes
      expect(paths(back)).not.toEqual(paths(front))
      for (const view of FIGURE_VIEWS) {
        const drawing = figureDrawing(kind, view)
        expect(drawing.shapes[0].tone).toBe('body')
        expect(toned(drawing, 'light')).toHaveLength(view === 'side' ? 1 : 0)
        expect(toned(drawing, 'line').length).toBeGreaterThan(0)
        expect(toned(drawing, 'shade').length).toBeGreaterThan(0)
      }
    }
  })
})
