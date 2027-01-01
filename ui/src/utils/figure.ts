/**
 * The neutral figure of Character Studio: a proportion figure that follows the measures of a character, seen from the front, the side and the back.
 * Every view is one outline, a smooth curve through the landmarks of the body, with a few planes of shade and fine lines on it.
 * Pure geometry: every shape is a closed path to fill, in a tone and not a colour, so the page (SVG) and the design sheet (canvas) draw the same figure.
 * The side view faces right.
 */

export type FigureKind = 'female' | 'male'
export type FigureView = 'front' | 'side' | 'back'
export const FIGURE_VIEWS: readonly FigureView[] = ['front', 'side', 'back']

/** Every amount runs from -1 to 1 with 0 = average, except `height`: the height in head lengths, 6 to 9 (7.5 = average). Missing keys count as average. */
export interface FigureAmounts {
  /** Female: the bust, cup AA (-1) to H (1); male: the chest, narrow (-1) to very broad (1). */
  chest?: number
  /** Narrow to wide. */
  waist?: number
  /** Flat to very large. */
  glutes?: number
  /** Narrow to very wide. */
  hips?: number
  /** Narrow to broad. */
  shoulders?: number
  /** Short to long: the share of the legs in the height, the total height stays. */
  legs?: number
  /** Thin to thick. */
  arms?: number
  /** 0 to 1 only: average to very muscular. */
  muscle?: number
  /** Lean (-1) to heavy (1). */
  fat?: number
  /** Head lengths, 6 to 9. */
  height?: number
}

/** `body` is the figure, `shade` a plane that lies away from the light, `light` a part that lies nearer, and `line` a fine line: a seam or a fold. */
export type FigureTone = 'body' | 'shade' | 'light' | 'line'
export const FIGURE_TONES: readonly FigureTone[] = ['body', 'shade', 'light', 'line']

/** `d` is a closed SVG path that `new Path2D(d)` also takes: absolute commands only, numbers rounded to 2 decimals. */
export interface FigureShape {
  d: string
  tone: FigureTone
}

export interface FigureDrawing {
  /** Box of one view in its own units, the same for every view, kind and amount: the figure stands on `ground` and is centred on `width / 2`. */
  width: number
  height: number
  /** The y of the soles. */
  ground: number
  /** The y of the crown. */
  top: number
  /** The y of every head length line from the crown down; the last one is the ground, after a part of a head when the height is not a whole number. */
  headLines: number[]
  /** Back to front. */
  shapes: FigureShape[]
}

export const FIGURE_HEADS = { min: 6, max: 9, average: 7.5 } as const

const WIDTH = 340
const HEIGHT = 800
const TOP = 25
const GROUND = 775
const STATURE = GROUND - TOP
const CENTRE = WIDTH / 2
/** The side view is deeper in front (bust, feet) than behind, so its axis, the line through the ankle, stands a little left of the centre of the box. */
const SIDE_AXIS = CENTRE - 8
const LINE = 2.2

/** A `corner` keeps its angle; at a `level` point the curve runs level, so it does not pass over the crown, the chin or the ground. */
type Point = readonly [x: number, y: number, bend?: 'corner' | 'level']
/** A point of a curve with the direction the curve has there (none at a corner). */
interface Node {
  x: number
  y: number
  tx: number
  ty: number
}
interface Spot {
  x: number
  y: number
}

const clamp = (value: unknown, low: number, high: number, fallback: number): number =>
  typeof value === 'number' && Number.isFinite(value) ? Math.min(high, Math.max(low, value)) : fallback
const lerp = (from: number, to: number, t: number): number => from + (to - from) * t

function num(value: number): string {
  const rounded = Math.round(value * 100) / 100
  return rounded === 0 ? '0' : String(rounded)
}

/** The smooth curve through the points: at every point it runs in the mean direction of the two stretches that meet there. */
function spline(points: readonly Point[], closed = false): Node[] {
  const count = points.length
  return points.map(([x, y, bend], index) => {
    if (bend === 'corner') return { x, y, tx: 0, ty: 0 }
    const before = closed ? points[(index + count - 1) % count] : points[index - 1]
    const after = closed ? points[(index + 1) % count] : points[index + 1]
    let tx = 0
    let ty = 0
    for (const [from, to] of [[before, points[index]], [points[index], after]] as const) {
      if (!from || !to) continue
      const length = Math.hypot(to[0] - from[0], to[1] - from[1]) || 1
      tx += (to[0] - from[0]) / length
      ty += (to[1] - from[1]) / length
    }
    if (bend === 'level') return { x, y, tx: Math.sign(tx) || 1, ty: 0 }
    const length = Math.hypot(tx, ty) || 1
    return { x, y, tx: tx / length, ty: ty / length }
  })
}

const reversed = (nodes: readonly Node[]): Node[] => nodes.map((node) => ({ ...node, tx: -node.tx, ty: -node.ty })).reverse()
const flipped = (nodes: readonly Node[]): Node[] => nodes.map((node) => ({ ...node, x: -node.x, tx: -node.tx }))

/**
 * The closed path along the stretches in turn, around the axis `cx`; `side` -1 draws its mirror image.
 * A stretch that does not begin where the one before ends is reached by a straight line.
 */
function outline(stretches: readonly (readonly Node[])[], cx: number, side: 1 | -1 = 1): string {
  const at = (x: number) => num(cx + side * x)
  let d = ''
  let last: Node | undefined
  for (const stretch of stretches) {
    stretch.forEach((node, index) => {
      if (index > 0) {
        const from = stretch[index - 1]
        const handle = Math.hypot(node.x - from.x, node.y - from.y) / 3
        d += ` C ${at(from.x + from.tx * handle)} ${num(from.y + from.ty * handle)} ${at(node.x - node.tx * handle)} ${num(node.y - node.ty * handle)} ${at(node.x)} ${num(node.y)}`
      } else if (!last) d = `M ${at(node.x)} ${num(node.y)}`
      else if (last.x !== node.x || last.y !== node.y) d += ` L ${at(node.x)} ${num(node.y)}`
    })
    last = stretch[stretch.length - 1]
  }
  return `${d} Z`
}

/** A closed smooth shape through the points. */
function blob(points: readonly Point[], cx: number, side: 1 | -1 = 1): string {
  const nodes = spline(points, true)
  return outline([[...nodes, nodes[0]]], cx, side)
}

/** A fine line as a shape: along the curve through the points (three or more), `width` wide in the middle and running out to a point at both ends. */
function stroke(points: readonly Point[], cx: number, side: 1 | -1 = 1, width = LINE): string {
  const nodes = spline(points)
  const last = nodes.length - 1
  const edge = (sign: number) => nodes.map((node, index) => {
    const half = (sign * width * Math.sin((Math.PI * index) / last) ** 0.5) / 2
    return { ...node, x: node.x - node.ty * half, y: node.y + node.tx * half }
  })
  return outline([edge(1), reversed(edge(-1))], cx, side)
}

/** A plane of shade along a stretch of an outline that runs clockwise: the stretch itself, and back along a line that lies `widths` inside it. */
function plane(stretch: readonly Node[], widths: readonly number[], cx: number, side: 1 | -1 = 1): string {
  const inner = spline(stretch.map((node, index): Point => [node.x - node.ty * (widths[index] ?? 0), node.y + node.tx * (widths[index] ?? 0)]))
  return outline([stretch, reversed(inner)], cx, side)
}

/** The point beside the line from `a` to `b`: at the share `t` of the way and `r` to its left, seen along the line on the page. */
function beside(a: Spot, b: Spot, t: number, r: number): Point {
  const length = Math.hypot(b.x - a.x, b.y - a.y) || 1
  return [lerp(a.x, b.x, t) + ((b.y - a.y) / length) * r, lerp(a.y, b.y, t) - ((b.x - a.x) / length) * r]
}

function clampAmounts(amounts: FigureAmounts = {}): Required<FigureAmounts> {
  const amount = (value: unknown) => clamp(value, -1, 1, 0)
  return {
    chest: amount(amounts.chest),
    waist: amount(amounts.waist),
    glutes: amount(amounts.glutes),
    hips: amount(amounts.hips),
    shoulders: amount(amounts.shoulders),
    legs: amount(amounts.legs),
    arms: amount(amounts.arms),
    muscle: clamp(amounts.muscle, 0, 1, 0),
    fat: amount(amounts.fat),
    height: clamp(amounts.height, FIGURE_HEADS.min, FIGURE_HEADS.max, FIGURE_HEADS.average),
  }
}

/** The heights and girths both the front and the side are drawn from. Lengths hang on the body under the chin, so the head alone follows `height`. */
function measure(kind: FigureKind, amounts?: FigureAmounts) {
  const a = clampAmounts(amounts)
  const female = kind === 'female'
  const heavy = Math.max(0, a.fat)
  const lean = Math.min(0, a.fat)
  const head = STATURE / a.height
  const chin = TOP + head
  const body = GROUND - chin
  const shoulderY = chin + (female ? 0.056 : 0.05) * body
  const crotchY = chin + (0.425 - 0.04 * a.legs) * body
  const torso = crotchY - shoulderY
  const hipY = shoulderY + (female ? 0.9 : 0.88) * torso
  const ankleY = GROUND - 33
  const kneeY = lerp(hipY, ankleY, 0.5)
  const arm = (female ? 13.5 : 17.5) + 4 * a.arms + 3.5 * a.muscle + 3 * heavy + 1.5 * lean
  return {
    a,
    female,
    heavy,
    lean,
    head,
    headHalf: head * (female ? 0.36 : 0.375),
    chin,
    body,
    shoulderY,
    crotchY,
    torso,
    hipY,
    ankleY,
    kneeY,
    armpitY: shoulderY + 0.2 * torso,
    bustY: shoulderY + 0.28 * torso,
    ribY: shoulderY + 0.44 * torso,
    waistY: shoulderY + (female ? 0.53 : 0.6) * torso,
    highHipY: shoulderY + (female ? 0.68 : 0.72) * torso,
    neck: Math.min((female ? 16 : 21) + 4 * a.muscle + 2.5 * heavy + lean, head * 0.3),
    arm,
    wrist: Math.max(6, arm * 0.5),
    upperArm: 0.2 * body,
    foreArm: 0.165 * body,
    hand: 0.11 * body,
    palm: (female ? 10.5 : 12.5) + 1.2 * a.arms + heavy + lean,
    knee: (female ? 17.5 : 19.5) + 1.5 * a.muscle + 5 * heavy + lean,
    calf: (female ? 20.5 : 23) + 3 * a.muscle + 6 * heavy + 1.5 * lean,
    ankle: (female ? 10 : 11.5) + 2 * heavy,
  }
}

type Measure = ReturnType<typeof measure>

/** The hand as a relaxed mitt below the wrist `w`: down the side `out` points to (1 or -1 on the page), around the fingers and up the side of the thumb. */
function mitt(w: Spot, m: Measure, out: 1 | -1, lean: number, thumb: number): Point[] {
  const { hand: length, palm, wrist } = m
  const at = (along: number, across: number): Point => [w.x + out * across + lean * along * length, w.y + along * length]
  return [
    at(0, wrist),
    at(0.2, palm * 0.92),
    at(0.45, palm),
    at(0.72, palm * 0.8),
    at(0.93, palm * 0.42),
    at(1, -palm * 0.05),
    at(0.93, -palm * 0.5),
    at(0.74, -palm * 0.78),
    at(0.6, -palm * (0.8 + 0.45 * thumb)),
    at(0.4, -palm * (0.9 + 0.5 * thumb)),
    at(0.18, -palm * (0.85 + 0.2 * thumb)),
    at(0, -wrist),
  ]
}

function frontShapes(m: Measure, back: boolean): FigureShape[] {
  const { a, female, heavy, lean, head, chin, shoulderY, crotchY, hipY, ankleY, kneeY, armpitY, bustY, ribY, waistY, highHipY, neck, arm, torso } = m
  const cx = CENTRE
  const shapes: FigureShape[] = []
  const add = (tone: FigureTone, d: string) => shapes.push({ d, tone })
  const both = (tone: FigureTone, draw: (side: 1 | -1) => string) => {
    add(tone, draw(1))
    add(tone, draw(-1))
  }

  const jointX = (female ? 69 : 85) + 12 * a.shoulders + 4 * a.muscle + 2 * a.fat
  const chest = (female ? 57 : 72) + (female ? 0 : 7 * a.chest) + 6 * a.shoulders + 3 * a.muscle + 5 * heavy + 2 * lean
  const waist = (female ? 48 : 60) + 11 * a.waist + 18 * heavy + 3 * lean + 1.5 * a.muscle
  const hip = (female ? 75 : 70) + (female ? 12 : 10) * a.hips + 9 * heavy + 3 * lean
  const rib = lerp(chest, waist, female ? 0.4 : 0.3)
  const highHip = lerp(waist, hip, 0.52)

  // The outline of the right half, clockwise from under the head; the left half is its mirror image.
  const half: Point[] = []
  const put = (x: number, y: number, bend?: 'corner' | 'level') => half.push([x, y, bend]) - 1
  const place = (point: Point) => half.push(point) - 1

  put(0, chin - 0.4 * head, 'level')
  const neckTop = put(neck * 0.98, chin - 0.3 * head)
  const neckLow = put(neck * 0.96, chin + 0.03 * head)
  const trapY = lerp(chin, shoulderY, 0.18) - 5 * a.muscle
  put(neck * 1.08, trapY)
  put(lerp(neck, jointX, 0.32), lerp(trapY, shoulderY, 0.5))
  put(lerp(neck, jointX, 0.72), lerp(trapY, shoulderY, 0.84))

  // The arm: from the shoulder joint a little away from the body to the elbow, and from there nearly straight down.
  const joint = { x: jointX, y: shoulderY + arm }
  const reach = m.upperArm + 0.35 * m.foreArm
  const clear = hip + m.palm + 7 + 4 * heavy
  const away = Math.min(0.3, Math.max(0.07, (clear - jointX) / reach))
  const elbow = { x: joint.x + Math.sin(away) * m.upperArm, y: joint.y + Math.cos(away) * m.upperArm }
  const wrist = { x: elbow.x + Math.sin(away * 0.35) * m.foreArm, y: elbow.y + Math.cos(away * 0.35) * m.foreArm }
  const bulk = 1 + 0.08 * a.muscle
  put(jointX + arm * 0.8, shoulderY + arm * 0.42)
  place(beside(joint, elbow, 0.14, arm * 1.06))
  place(beside(joint, elbow, 0.32, arm * 1.02 * bulk))
  place(beside(joint, elbow, 0.62, arm * 0.88))
  place(beside(joint, elbow, 0.9, arm * 0.78))
  const elbowOut = place(beside(elbow, wrist, 0.06, arm * 0.8))
  place(beside(elbow, wrist, 0.28, arm * 0.9))
  place(beside(elbow, wrist, 0.62, arm * 0.72))
  const wristOut = half.length
  for (const point of mitt(wrist, m, 1, -0.05, back ? 0.35 : 1)) place(point)
  const wristIn = half.length - 1
  place(beside(elbow, wrist, 0.62, -arm * 0.66))
  place(beside(elbow, wrist, 0.26, -arm * 0.86))
  const elbowIn = place(beside(elbow, wrist, 0.02, -arm * 0.74))
  place(beside(joint, elbow, 0.68, -arm * 0.86 * bulk))
  place(beside(joint, elbow, 0.38, -arm * 0.9))
  const armpit = put(Math.min(jointX - arm * 0.88, chest + 2), armpitY, 'corner')

  // The trunk and the outside of the leg.
  put(chest, bustY + 0.03 * torso)
  put(rib, ribY)
  put(waist, waistY)
  put(highHip, highHipY)
  put(hip, hipY)
  const gap = 1 - 4 * lean
  const kneeX = 8 - lean + m.knee
  const ankleX = 12 + m.ankle
  const thigh = kneeY - crotchY
  const shin = ankleY - kneeY
  const outer = (share: number, t: number, more = 0) => put(lerp(hip * 0.985, kneeX + m.knee, t) + more, crotchY + share * thigh)
  outer(0.12, 0.05)
  outer(0.36, 0.27, 2.5 * a.muscle)
  outer(0.62, 0.58, 1.5 * a.muscle)
  outer(0.86, 0.9)
  const kneeOut = put(kneeX + m.knee, kneeY)
  const leg = (share: number) => lerp(kneeX, ankleX, share) + 1.5 * Math.sin(Math.PI * share)
  const low = (share: number, r: number) => put(leg(share) + r, kneeY + share * shin)
  low(0.1, m.knee * 0.96)
  low(0.28, m.calf)
  low(0.55, lerp(m.calf, m.ankle, 0.55))
  low(0.8, m.ankle * 1.04)
  low(0.95, m.ankle * 1.1)

  // The foot: from the front wider at the toes and turned out a little, from behind the heel.
  const toes = back ? m.ankle * 1.02 : m.ankle * 1.5
  const turn = back ? 1 : 7
  if (!back) put(ankleX + turn * 0.5 + toes * 0.92, GROUND - 19)
  put(ankleX + turn + toes, GROUND - 8)
  put(ankleX + turn + toes - 4, GROUND, 'corner')
  put(ankleX + turn - toes + 4, GROUND, 'corner')
  put(ankleX + turn - toes, GROUND - 8)

  // Up the inside of the leg to the crotch.
  const ankleIn = low(0.9, -m.ankle * 1.08)
  low(0.76, -m.ankle)
  low(0.55, -lerp(m.calf, m.ankle, 0.42))
  low(0.36, -m.calf * 0.96)
  low(0.12, -m.knee * 0.96)
  const kneeIn = put(kneeX - m.knee, kneeY)
  const inner = (share: number, t: number) => put(lerp(gap, kneeX - m.knee, t), crotchY + share * thigh)
  inner(0.86, 0.92)
  inner(0.6, 0.55)
  inner(0.32, 0.18)
  const crotchIn = inner(0.04, 0)
  put(0, crotchY, 'level')

  const mirror = half.filter(([x]) => x !== 0).map(([x, y, bend]): Point => [-x, y, bend]).reverse()
  const nodes = spline([...half, ...mirror], true)
  add('body', outline([[...nodes, nodes[0]]], cx))

  // The shade the head throws on the neck.
  const throat = nodes.slice(neckTop, neckLow + 1)
  const fall = spline([[throat[throat.length - 1].x, throat[throat.length - 1].y], [0, chin + 0.1 * head], [-throat[throat.length - 1].x, throat[throat.length - 1].y]])
  add('shade', outline([throat, fall, reversed(flipped(throat))], cx))

  // The planes that turn away: the side of the trunk at the waist, the inside of the arm and the inside of the leg.
  const ramp = (count: number, width: number) => Array.from({ length: count }, (_value, index) => width * Math.sin((Math.PI * index) / (count - 1)) ** 0.8)
  both('shade', (side) => plane(nodes.slice(wristIn, armpit + 1), ramp(armpit + 1 - wristIn, arm * 0.32), cx, side))
  both('shade', (side) => plane(nodes.slice(ankleIn, crotchIn + 1), ramp(crotchIn + 1 - ankleIn, 6), cx, side))

  add('body', blob(frontHead(m), cx))

  const jointSeam = (spot: Spot, from: number, to: number, sag: number) => (side: 1 | -1) => stroke([[from, spot.y - sag], [(from + to) / 2, spot.y + sag], [to, spot.y - sag]], cx, side, 1.7)
  // The seams: shoulder, elbow, wrist, hip, knee and ankle.
  both('line', (side) => stroke([[jointX + arm * 0.2, shoulderY + arm * 0.15], [jointX - arm * 0.5, shoulderY + arm * 1.1], [nodes[armpit].x + 1, armpitY - 2]], cx, side))
  both('line', jointSeam({ x: 0, y: nodes[elbowOut].y }, nodes[elbowIn].x + 1, nodes[elbowOut].x - 1, 1.5))
  both('line', jointSeam({ x: 0, y: nodes[wristOut].y + 1 }, nodes[wristIn].x + 1.5, nodes[wristOut].x - 1.5, 1))
  both('line', jointSeam({ x: 0, y: kneeY + m.knee * 0.55 }, nodes[kneeIn].x + 4, nodes[kneeOut].x - 4, back ? -2 : 2.5))
  both('line', jointSeam({ x: 0, y: ankleY - 2 }, ankleX - m.ankle + 2.5, ankleX + m.ankle - 2.5, 1.2))

  if (back) {
    add('line', stroke([[0, shoulderY - 6], [0, lerp(shoulderY, waistY, 0.5)], [0, lerp(waistY, highHipY, 0.6)]], cx, 1, 2.6))
    add('line', stroke([[0, lerp(highHipY, hipY, 0.55)], [0, lerp(hipY, crotchY, 0.3)], [0, crotchY - 2]], cx, 1, 2.4))
    // The fold under the glutes.
    const drop = crotchY + 4 + 3 * a.glutes
    const deep = 5 + 2 * a.glutes
    both('shade', (side) => outline([
      spline([[2, drop - 7], [hip * 0.2, drop + 1], [hip * 0.45, drop + 3], [hip * 0.7, drop - 2], [hip * 0.86, drop - 12]]),
      reversed(spline([[2, drop - 7], [hip * 0.2, drop + 1 - deep * 0.7], [hip * 0.45, drop + 3 - deep], [hip * 0.7, drop - 2 - deep * 0.6], [hip * 0.86, drop - 12]])),
    ], cx, side))
  } else {
    // The collarbones and the folds of the hips.
    both('line', (side) => stroke([[4, shoulderY + 7], [jointX * 0.42, shoulderY + 5.5], [jointX * 0.8, shoulderY + 1.5]], cx, side))
    both('line', (side) => stroke([[highHip - 5, highHipY + 0.04 * torso], [hip * 0.5, lerp(highHipY, crotchY, 0.62)], [7, crotchY - 0.035 * torso]], cx, side))
    if (female) {
      // The bust: two soft forms, each shown by the shade along its lower edge.
      const size = 18 + (a.chest > 0 ? 13 : 8) * a.chest
      const x = Math.max(chest * 0.5, size + 1.5)
      const y = bustY + 1 + 7 * Math.max(0, a.chest)
      const form = (angle: number, lift = 0): Point => [x + Math.sin((angle * Math.PI) / 180) * size, y + Math.cos((angle * Math.PI) / 180) * size - lift * size * Math.cos((angle * Math.PI) / 160)]
      const edge = [-80, -50, -20, 10, 45, 80]
      both('body', (side) => blob([-150, -100, -50, 0, 50, 100, 150].map((angle) => form(angle)), cx, side))
      both('shade', (side) => outline([spline(edge.map((angle) => form(angle))), reversed(spline(edge.map((angle) => form(angle, 0.24))))], cx, side))
    } else {
      // The lower edge of the chest muscles.
      const y = bustY + 0.05 * torso + 2 * a.chest
      both('shade', (side) => outline([
        spline([[3, y - 1], [chest * 0.4, y + 4 + a.muscle], [chest * 0.8, y - 3], [nodes[armpit].x - 1, armpitY + 3]]),
        reversed(spline([[3, y - 1], [chest * 0.4, y + 1.5], [chest * 0.8, y - 5.5], [nodes[armpit].x - 1, armpitY + 3]])),
      ], cx, side))
    }
  }
  return shapes
}

/** The head from the front, the right half from the crown to the chin: an egg with a jaw. */
function frontHead(m: Measure): Point[] {
  const { head, headHalf: w, female } = m
  const right: Point[] = [
    [0, TOP, 'level'],
    [w * 0.46, TOP + head * 0.03],
    [w * 0.86, TOP + head * 0.16],
    [w, TOP + head * 0.4],
    [w * 0.96, TOP + head * 0.57],
    [w * (female ? 0.83 : 0.88), TOP + head * 0.75],
    [w * (female ? 0.6 : 0.68), TOP + head * 0.9],
    [w * (female ? 0.32 : 0.38), TOP + head * 0.98],
    [0, TOP + head, 'level'],
  ]
  return [...right, ...right.filter(([x]) => x !== 0).map(([x, y, bend]): Point => [-x, y, bend]).reverse()]
}

function sideShapes(m: Measure): FigureShape[] {
  const { a, female, heavy, lean, head, chin, shoulderY, crotchY, hipY, ankleY, kneeY, bustY, ribY, waistY, highHipY, neck, arm, torso } = m
  const cx = SIDE_AXIS
  const shapes: FigureShape[] = []
  const add = (tone: FigureTone, d: string) => shapes.push({ d, tone })

  const chest = (female ? 38 : 50) + (female ? 0 : 11 * a.chest) + 6 * a.muscle + 5 * heavy + 2 * lean
  const back = (female ? 45 : 50) + 4 * a.muscle + 5 * heavy
  const lumbar = (female ? 29 : 32) + 5 * heavy + 2 * a.muscle
  const bellyHigh = (female ? 33 : 39) + 24 * heavy + 4 * lean + a.muscle
  const belly = (female ? 38 : 41.5) + 32 * heavy + 4 * lean
  const bellyLow = (female ? 30 : 31) + 18 * heavy + 2 * lean
  const glute = (female ? 55 : 49) + (female ? 19 : 16) * a.glutes + 6 * heavy + 2.5 * a.muscle
  const thighFront = (female ? 36 : 37) + 8 * heavy + 1.5 * lean + 3 * a.muscle
  const thighBack = (female ? 30 : 31) + 7 * heavy + lean + 3 * a.muscle
  const kneeX = 4
  const ankleX = -3
  const thigh = kneeY - crotchY
  const shin = ankleY - kneeY

  const points: Point[] = []
  const put = (x: number, y: number, bend?: 'corner' | 'level') => points.push([x, y, bend]) - 1

  let bust: number[] | undefined
  // Clockwise from the throat: down the front.
  put(0.1 * head, chin - 0.14 * head)
  put(0.1 * head + 2, chin + 0.05 * head)
  put(16, shoulderY - 3)
  if (female) {
    // The bust: a long slope from the collarbone to the fullest point, and a round, fuller underside.
    const reach = 19 + (a.chest > 0 ? 30 : 15) * a.chest
    const size = 20 + reach * 0.75
    const apex = bustY + 4 + 15 * Math.max(0, a.chest)
    const start = shoulderY + 0.09 * torso
    put(chest * 0.68, start)
    put(chest + reach * 0.42, lerp(start, apex, 0.55))
    put(chest + reach * 0.9, apex - size * 0.2)
    const apexAt = put(chest + reach, apex)
    put(chest + reach * 0.86, apex + size * 0.25)
    const rest = Math.max(chest + 2, lerp(chest, bellyHigh, 0.8) - 1)
    put(lerp(rest, chest + reach, 0.45), apex + size * 0.43)
    const foldAt = put(rest, apex + size * 0.5, 'corner')
    bust = [apexAt, foldAt]
    put(Math.max(rest - 1, lerp(chest, bellyHigh, 0.5)), Math.max(ribY, apex + size * 0.5) + 0.07 * torso)
  } else {
    put(chest * 0.7, shoulderY + 0.08 * torso)
    put(chest, bustY - 0.02 * torso)
    put(chest - 2, bustY + 0.08 * torso)
    put(lerp(chest, bellyHigh, 0.7), ribY + 0.04 * torso)
  }
  put(bellyHigh, waistY)
  put(belly, lerp(waistY, hipY, 0.45 + 0.1 * heavy))
  put(bellyLow, crotchY - 0.07 * torso + 4 * heavy)
  put(thighFront, crotchY + 0.18 * thigh)
  put(thighFront + 1, crotchY + 0.45 * thigh)
  put(kneeX + m.knee + 5, kneeY - 0.17 * thigh)
  put(kneeX + m.knee + 4, kneeY - 3)
  put(kneeX + m.knee, kneeY + 0.12 * shin)
  put(lerp(kneeX, ankleX, 0.45) + lerp(m.knee, m.ankle, 0.5) + 3.5, kneeY + 0.45 * shin)
  put(ankleX + m.ankle + 1, ankleY - 9)

  // The foot, standing on the ground.
  put(ankleX + m.ankle + 13, GROUND - 23)
  put(40, GROUND - 16)
  put(59, GROUND - 11)
  put(68, GROUND - 5)
  put(61, GROUND, 'level')
  put(40, GROUND, 'level')
  put(14, GROUND - 3)
  put(-8, GROUND, 'level')
  put(-20, GROUND, 'level')
  put(-29, GROUND - 8)
  put(-26, GROUND - 21)

  // Up the back.
  const ankleBack = put(ankleX - m.ankle - 1, ankleY - 8)
  put(lerp(kneeX, ankleX, 0.62) - lerp(m.calf, m.ankle, 0.5) - 3, kneeY + 0.62 * shin)
  put(lerp(kneeX, ankleX, 0.28) - m.calf - 6, kneeY + 0.3 * shin)
  put(kneeX - m.knee - 4, kneeY + 1)
  put(-thighBack, crotchY + 0.5 * thigh)
  const full = Math.max(0, glute - 50)
  put(-lerp(thighBack, glute, 0.45), crotchY + 0.05 * thigh + full * 0.3)
  const gluteAt = put(-glute, hipY - 0.02 * torso + full * 0.15)
  put(-lerp(lumbar, glute, 0.97), hipY - 0.07 * torso + full * 0.12)
  put(-lerp(lumbar, glute, 0.62), lerp(highHipY, hipY, 0.25))
  put(-lumbar, waistY + 0.03 * torso)
  put(-lerp(back, lumbar, 0.45), ribY)
  put(-back, shoulderY + 0.24 * torso)
  put(-back * 0.9, shoulderY + 0.06 * torso)
  put(2 - neck * 2.05, lerp(chin, shoulderY, 0.45) - 2 * a.muscle)
  put(-0.25 * head - (neck - 16) * 0.3, chin - 0.08 * head)
  put(-0.24 * head, chin - 0.3 * head)

  const nodes = spline(points, true)
  add('body', outline([[...nodes, nodes[0]]], cx))

  // The planes away from the light: under the bust, and the back of the leg under the glutes.
  const ramp = (count: number, width: number) => Array.from({ length: count }, (_value, index) => width * Math.sin((Math.PI * index) / (count - 1)) ** 0.8)
  if (bust && a.chest > -0.7) add('shade', plane(nodes.slice(bust[0], bust[1] + 1), ramp(bust[1] + 1 - bust[0], 5 + 3 * a.chest), cx))
  add('shade', plane(nodes.slice(ankleBack, gluteAt + 1), ramp(gluteAt + 1 - ankleBack, 6), cx))
  add('line', stroke([[kneeX + 2, kneeY + 7], [kneeX + m.knee * 0.55, kneeY + 9], [kneeX + m.knee + 1, kneeY + 5]], cx, 1, 1.7))

  add('body', blob(sideHead(m), cx))

  // The near arm, along the trunk.
  const joint = { x: -4, y: shoulderY + arm * 1.05 }
  const elbow = { x: joint.x - 0.05 * m.upperArm, y: joint.y + m.upperArm }
  const wrist = { x: elbow.x + 0.1 * m.foreArm, y: elbow.y + m.foreArm * 0.99 }
  const deep = arm * 1.1
  add('light', blob([
    [joint.x + 1, shoulderY - 1],
    beside(joint, elbow, 0.02, deep * 1.02),
    beside(joint, elbow, 0.3, deep),
    beside(joint, elbow, 0.62, deep * 0.86),
    beside(joint, elbow, 0.9, deep * 0.72),
    beside(elbow, wrist, 0.08, deep * 0.74),
    beside(elbow, wrist, 0.3, deep * 0.8),
    beside(elbow, wrist, 0.65, deep * 0.6),
    ...mitt(wrist, m, 1, 0.06, 1).map(([x, y]): Point => [x, y]),
    beside(elbow, wrist, 0.65, -deep * 0.58),
    beside(elbow, wrist, 0.28, -deep * 0.76),
    beside(elbow, wrist, 0.02, -deep * 0.72),
    beside(joint, elbow, 0.68, -deep * 0.84),
    beside(joint, elbow, 0.34, -deep * 0.98),
    beside(joint, elbow, 0.04, -deep),
  ], cx))
  return shapes
}

/** The head from the side, facing right: the skull behind, the jaw and the chin forward, and a hint of the brow and the nose. */
function sideHead(m: Measure): Point[] {
  const { head } = m
  const at = (x: number, y: number, bend?: 'level'): Point => [x * head, TOP + y * head, bend]
  return [
    at(-0.05, 0, 'level'),
    at(0.18, 0.05),
    at(0.32, 0.2),
    at(0.365, 0.39),
    at(0.35, 0.46),
    at(0.4, 0.635),
    at(0.355, 0.695),
    at(0.345, 0.79),
    at(0.3, 0.93),
    at(0.2, 1, 'level'),
    at(0.04, 0.93),
    at(-0.1, 0.79),
    at(-0.26, 0.78),
    at(-0.36, 0.64),
    at(-0.45, 0.42),
    at(-0.37, 0.15),
  ]
}

export function figureDrawing(kind: FigureKind, view: FigureView, amounts?: FigureAmounts): FigureDrawing {
  const m = measure(kind, amounts)
  const headLines: number[] = []
  for (let line = 0; TOP + line * m.head < GROUND - 0.01; line += 1) headLines.push(Math.round((TOP + line * m.head) * 100) / 100)
  headLines.push(GROUND)
  return {
    width: WIDTH,
    height: HEIGHT,
    ground: GROUND,
    top: TOP,
    headLines,
    shapes: view === 'side' ? sideShapes(m) : frontShapes(m, view === 'back'),
  }
}
