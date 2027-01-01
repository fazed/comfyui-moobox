/**
 * The character sheet: every view of a character is one picture of one figure on a plain background. `cutFigure` finds
 * the figure in such a picture, `arrange` says where each cut figure goes (full bodies at one height on one ground
 * line, faces beside them) and `drawSheet` puts them together on white. The search and the layout are plain functions
 * over pixel arrays and sizes; only the last part of this file needs a browser.
 */

import { paint, SHEET, type Block } from './designBlocks'

/** The pixels of a picture as ImageData gives them: RGBA, row by row. */
export interface Pixels {
  width: number
  height: number
  data: Uint8ClampedArray
}

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

export interface Cut {
  /** The figure's bounding box in the picture, null when no figure was found (an empty or unreadable picture). */
  box: Box | null
  background: [number, number, number]
  /** Per pixel 0..255: how much of it is figure (soft at the edge), same size as the picture. */
  alpha: Uint8ClampedArray
  /** The figure touches an edge of the picture: it was probably cropped (feet or head cut off). */
  touches: boolean
  /** Share of the picture that is figure, 0..1. */
  share: number
}

/** How far a channel may be from the background colour: above the noise and the gradients of a drawn background, below pale skin and light grey clothes. */
const TOLERANCE = 30
/** The search runs on a reduced picture whose longer side is at most this, which is a reduction by 2 for the usual sizes. */
const SEARCH_SIDE = 800
/** Anything thinner than 2 * OPEN + 1 reduced pixels is no figure of its own: dust, a signature, the shadow line under the feet. */
const OPEN = 2
/** A row or column is part of the box only when more than this share of it is figure. */
const BOX_SHARE = 0.006

/** The picture reduced by `factor`, as three planes of block averages. */
function reduced(pixels: Pixels, factor: number, width: number, height: number): [Uint8Array, Uint8Array, Uint8Array] {
  const planes: [Uint8Array, Uint8Array, Uint8Array] = [new Uint8Array(width * height), new Uint8Array(width * height), new Uint8Array(width * height)]
  const { data } = pixels
  for (let y = 0; y < height; y++) {
    const y0 = y * factor
    const y1 = Math.min(pixels.height, y0 + factor)
    for (let x = 0; x < width; x++) {
      const x0 = x * factor
      const x1 = Math.min(pixels.width, x0 + factor)
      let red = 0
      let green = 0
      let blue = 0
      for (let sy = y0; sy < y1; sy++) {
        for (let at = (sy * pixels.width + x0) * 4, end = (sy * pixels.width + x1) * 4; at < end; at += 4) {
          red += data[at]
          green += data[at + 1]
          blue += data[at + 2]
        }
      }
      const count = (y1 - y0) * (x1 - x0)
      const index = y * width + x
      planes[0][index] = red / count
      planes[1][index] = green / count
      planes[2][index] = blue / count
    }
  }
  return planes
}

/** The median of a plane over the outer frame of the picture, which is background unless the figure fills the picture. */
function frameMedian(plane: Uint8Array, width: number, height: number): number {
  const frame = Math.max(1, Math.round(Math.min(width, height) * 0.02))
  const counts = new Uint32Array(256)
  let total = 0
  for (let y = 0; y < height; y++) {
    const inner = y >= frame && y < height - frame
    for (let x = 0; x < width; x++) {
      // Inside the frame only the left and the right strip count.
      if (inner && x === frame && width > frame * 2) x = width - frame
      counts[plane[y * width + x]]++
      total++
    }
  }
  let seen = 0
  for (let value = 0; value < 256; value++) {
    seen += counts[value]
    if (seen * 2 >= total) return value
  }
  return 255
}

/** The passable pixels that can be reached from a seed, with a stack instead of recursion: a picture has too many pixels for the call stack. */
function reach(passable: Uint8Array, seeds: Uint8Array, width: number, height: number, diagonal: boolean): Uint8Array {
  const reached = new Uint8Array(passable.length)
  const stack = new Int32Array(passable.length)
  let top = 0
  for (let index = 0; index < passable.length; index++) {
    if (seeds[index] && passable[index]) {
      reached[index] = 1
      stack[top++] = index
    }
  }
  while (top) {
    const index = stack[--top]
    const x = index % width
    const y = (index - x) / width
    for (let dy = -1; dy <= 1; dy++) {
      const ny = y + dy
      if (ny < 0 || ny >= height) continue
      for (let dx = -1; dx <= 1; dx++) {
        const nx = x + dx
        if (nx < 0 || nx >= width || (dx !== 0 && dy !== 0 && !diagonal)) continue
        const next = ny * width + nx
        if (passable[next] && !reached[next]) {
          reached[next] = 1
          stack[top++] = next
        }
      }
    }
  }
  return reached
}

/** Every pixel that has `value` within OPEN pixels in its row and column window gets it: with 0 this shrinks the mask, with 1 it grows it. */
function spread(mask: Uint8Array, width: number, height: number, value: 0 | 1): Uint8Array {
  const other = 1 - value
  const rows = new Uint8Array(mask.length)
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let found = other
      for (let k = Math.max(0, x - OPEN), end = Math.min(width - 1, x + OPEN); k <= end; k++) if (mask[y * width + k] === value) found = value
      rows[y * width + x] = found
    }
  }
  const result = new Uint8Array(mask.length)
  for (let y = 0; y < height; y++) {
    const from = Math.max(0, y - OPEN)
    const to = Math.min(height - 1, y + OPEN)
    for (let x = 0; x < width; x++) {
      let found = other
      for (let k = from; k <= to; k++) if (rows[k * width + x] === value) found = value
      result[y * width + x] = found
    }
  }
  return result
}

/** The first and the last line (row or column) of which more than BOX_SHARE is figure, null when there is none. */
function span(counts: Uint32Array, length: number): [number, number] | null {
  const needed = length * BOX_SHARE
  let first = 0
  let last = counts.length - 1
  while (first <= last && counts[first] <= needed) first++
  while (last >= first && counts[last] <= needed) last--
  return first <= last ? [first, last] : null
}

/** One pass of the blur 1-2-1 in both directions inside the given part of the picture; the edge of the picture repeats, so a cropped figure stays solid there. */
function soften(alpha: Uint8ClampedArray, width: number, height: number, x0: number, y0: number, x1: number, y1: number): void {
  const line = new Uint16Array(Math.max(x1 - x0, y1 - y0))
  for (let y = y0; y < y1; y++) {
    for (let x = x0; x < x1; x++) line[x - x0] = alpha[y * width + Math.max(0, x - 1)] + 2 * alpha[y * width + x] + alpha[y * width + Math.min(width - 1, x + 1)]
    for (let x = x0; x < x1; x++) alpha[y * width + x] = (line[x - x0] + 2) >> 2
  }
  for (let x = x0; x < x1; x++) {
    for (let y = y0; y < y1; y++) line[y - y0] = alpha[Math.max(0, y - 1) * width + x] + 2 * alpha[y * width + x] + alpha[Math.min(height - 1, y + 1) * width + x]
    for (let y = y0; y < y1; y++) alpha[y * width + x] = (line[y - y0] + 2) >> 2
  }
}

/**
 * Finds the figure of a picture with a plain background. Background is what looks like the colour of the outer frame
 * and is connected to the border, so a white shirt or white hair inside the figure stays figure.
 */
export function cutFigure(pixels: Pixels): Cut {
  const { width, height, data } = pixels
  const sized = Number.isInteger(width) && Number.isInteger(height) && width > 0 && height > 0 && data.length >= width * height * 4
  const alpha = new Uint8ClampedArray(sized ? width * height : 0)
  if (!sized) return { box: null, background: [255, 255, 255], alpha, touches: false, share: 0 }

  const factor = Math.max(1, Math.ceil(Math.max(width, height) / SEARCH_SIDE))
  const w = Math.ceil(width / factor)
  const h = Math.ceil(height / factor)
  const [reds, greens, blues] = reduced(pixels, factor, w, h)
  const background: [number, number, number] = [frameMedian(reds, w, h), frameMedian(greens, w, h), frameMedian(blues, w, h)]
  const [red, green, blue] = background

  const like = new Uint8Array(w * h)
  const border = new Uint8Array(w * h)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const index = y * w + x
      if (Math.abs(reds[index] - red) <= TOLERANCE && Math.abs(greens[index] - green) <= TOLERANCE && Math.abs(blues[index] - blue) <= TOLERANCE) like[index] = 1
      if (x === 0 || y === 0 || x === w - 1 || y === h - 1) border[index] = 1
    }
  }
  // Straight steps only: the background must not leak through a thin diagonal outline.
  const outside = reach(like, border, w, h, false)
  const raw = new Uint8Array(w * h)
  for (let index = 0; index < raw.length; index++) raw[index] = 1 - outside[index]

  // The box comes from the opened mask, which has lost the specks and the thin shadow under the feet.
  const solid = spread(spread(raw, w, h, 0), w, h, 1)
  const perRow = new Uint32Array(h)
  const perColumn = new Uint32Array(w)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (!solid[y * w + x]) continue
      perRow[y]++
      perColumn[x]++
    }
  }
  const rows = span(perRow, w)
  const columns = span(perColumn, h)
  if (!rows || !columns) return { box: null, background, alpha, touches: false, share: 0 }
  const [top, bottom] = rows
  const [left, right] = columns

  // The figure itself keeps its thin parts (fingers, strands of hair): all that hangs together with a solid part, inside the box.
  const figure = reach(raw, solid, w, h, true)
  let count = 0
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const index = y * w + x
      if (x < left || x > right || y < top || y > bottom) figure[index] = 0
      else count += figure[index]
    }
  }
  const rim = new Uint8Array(w * h)
  for (let y = top; y <= bottom; y++) {
    for (let x = left; x <= right; x++) {
      if (!figure[y * w + x]) continue
      for (let ny = Math.max(0, y - 1); ny <= Math.min(h - 1, y + 1); ny++) for (let nx = Math.max(0, x - 1); nx <= Math.min(w - 1, x + 1); nx++) if (!figure[ny * w + nx]) rim[y * w + x] = 1
    }
  }

  const box: Box = { x: left * factor, y: top * factor, width: Math.min(width, (right + 1) * factor) - left * factor, height: Math.min(height, (bottom + 1) * factor) - top * factor }
  for (let y = box.y; y < box.y + box.height; y++) {
    const row = Math.floor(y / factor) * w
    for (let x = box.x; x < box.x + box.width; x++) {
      const cell = row + Math.floor(x / factor)
      if (!figure[cell]) continue
      const at = (y * width + x) * 4
      // A reduced pixel at the rim is partly background; there each pixel of the picture decides for itself.
      const isBackground = rim[cell] && Math.abs(data[at] - red) <= TOLERANCE && Math.abs(data[at + 1] - green) <= TOLERANCE && Math.abs(data[at + 2] - blue) <= TOLERANCE
      if (!isBackground) alpha[y * width + x] = 255
    }
  }
  const x0 = Math.max(0, box.x - 2)
  const y0 = Math.max(0, box.y - 2)
  const x1 = Math.min(width, box.x + box.width + 2)
  const y1 = Math.min(height, box.y + box.height + 2)
  // Twice 1-2-1 is a blur of about one pixel: the cut-out is not jagged on white.
  soften(alpha, width, height, x0, y0, x1, y1)
  soften(alpha, width, height, x0, y0, x1, y1)

  return { box, background, alpha, touches: left === 0 || top === 0 || right === w - 1 || bottom === h - 1, share: count / (w * h) }
}

export type SheetLayout = 'turnaround' | 'faces' | 'outfit'

const body = (view: string) => ({ view, kind: 'body' as const })
const face = (view: string) => ({ view, kind: 'face' as const })

/** The views a layout shows, in order; `body` views stand on the ground line, `face` views fill a cell. */
export const LAYOUTS: Record<SheetLayout, { view: string; kind: 'body' | 'face' }[]> = {
  turnaround: [body('front'), body('threequarter'), body('side'), body('back'), face('face'), face('smile')],
  faces: [face('face'), face('smile'), face('laugh'), face('angry'), face('sad'), face('surprised')],
  outfit: [body('front'), body('back')],
}

export interface Placed {
  view: string
  x: number
  y: number
  width: number
  height: number
}

export interface Arrangement {
  width: number
  height: number
  ground: number
  places: Placed[]
}

const BODY_HEIGHT = 1000
const GAP = 36
const MARGIN = 40
/** The place of a body that is not drawn yet, as a share of the body height: about as wide as a standing figure. */
const EMPTY_BODY = 0.4

/** A size scaled to fit a cell, null when it is no usable size. */
function fitted(size: { width: number; height: number } | undefined, width: number, height: number): { width: number; height: number } | null {
  if (!size || !Number.isFinite(size.width) || !Number.isFinite(size.height) || size.width <= 0 || size.height <= 0) return null
  const scale = Math.min(width / size.width, height / size.height)
  return { width: Math.max(1, Math.round(size.width * scale)), height: Math.max(1, Math.round(size.height * scale)) }
}

/**
 * Where each cut figure goes. `items` holds the size of each view's box; a view that is missing keeps an empty place of
 * a default width so the sheet does not jump while views are still being drawn.
 */
export function arrange(layout: SheetLayout, items: Record<string, { width: number; height: number } | undefined>, options: { bodyHeight?: number } = {}): Arrangement {
  const asked = options.bodyHeight
  const bodyHeight = typeof asked === 'number' && Number.isFinite(asked) ? Math.round(Math.min(4096, Math.max(64, asked))) : BODY_HEIGHT
  const ground = MARGIN + bodyHeight
  const places: Placed[] = []
  let x = MARGIN

  for (const { view } of LAYOUTS[layout].filter((entry) => entry.kind === 'body')) {
    // A body fills the height; only a box wider than it is tall, which no standing figure is, is held to the height as its width too.
    const size = fitted(items[view], bodyHeight, bodyHeight) ?? { width: Math.round(bodyHeight * EMPTY_BODY), height: bodyHeight }
    places.push({ view, x, y: ground - size.height, ...size })
    x += size.width + GAP
  }

  const faces = LAYOUTS[layout].filter((entry) => entry.kind === 'face')
  // Two rows of square cells, as high together as a body.
  const cell = Math.floor((bodyHeight - GAP) / 2)
  const columns = Math.ceil(faces.length / 2)
  for (const [index, { view }] of faces.entries()) {
    const left = x + (index % columns) * (cell + GAP)
    const top = MARGIN + Math.floor(index / columns) * (cell + GAP)
    const size = fitted(items[view], cell, cell)
    if (size) places.push({ view, x: left + Math.round((cell - size.width) / 2), y: top + Math.round((cell - size.height) / 2), ...size })
    else places.push({ view, x: left, y: top, width: cell, height: cell })
  }
  x += columns * (cell + GAP)

  return { width: x - GAP + MARGIN, height: ground + MARGIN, ground, places }
}

/**
 * The colour at a point of a picture, as #rrggbb: the median of the lighter half of a small square around it (a click
 * in the picture takes a colour; the darker half is shadow and line art).
 */
export function colourAt(pixels: Pixels, x: number, y: number, radius = 4): string {
  const reach = Math.max(0, Math.round(radius))
  const samples: [number, number, number][] = []
  for (let sy = Math.max(0, Math.round(y) - reach); sy <= Math.min(pixels.height - 1, Math.round(y) + reach); sy++) {
    for (let sx = Math.max(0, Math.round(x) - reach); sx <= Math.min(pixels.width - 1, Math.round(x) + reach); sx++) {
      const at = (sy * pixels.width + sx) * 4
      samples.push([pixels.data[at], pixels.data[at + 1], pixels.data[at + 2]])
    }
  }
  if (!samples.length) return '#000000'
  const light = ([red, green, blue]: [number, number, number]) => red * 0.299 + green * 0.587 + blue * 0.114
  const lighter = samples.sort((a, b) => light(a) - light(b)).slice(Math.floor(samples.length / 2))
  const median = (channel: 0 | 1 | 2) => lighter.map((sample) => sample[channel]).sort((a, b) => a - b)[Math.floor(lighter.length / 2)]
  return `#${[median(0), median(1), median(2)].map((value) => value.toString(16).padStart(2, '0')).join('')}`
}

// The browser part: loading pictures and drawing the sheets.

function canvasOf(width: number, height: number): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d', { willReadFrequently: false })
  if (!context) throw new Error('This browser cannot draw the picture.')
  return [canvas, context]
}

function imageOf(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('The picture could not be loaded.'))
    image.src = url
  })
}

/** The pixels of a picture file, or of a picture at an address of this app. */
export async function loadPixels(source: Blob | string): Promise<Pixels> {
  const image = typeof source === 'string' ? await imageOf(source) : await createImageBitmap(source)
  const width = 'naturalWidth' in image ? image.naturalWidth : image.width
  const height = 'naturalHeight' in image ? image.naturalHeight : image.height
  const [, context] = canvasOf(width, height)
  context.drawImage(image, 0, 0)
  if ('close' in image) image.close()
  return { width, height, data: context.getImageData(0, 0, width, height).data }
}

export interface SheetView {
  view: string
  pixels: Pixels
  cut: Cut
}

/** The reference sheet as a canvas: only the views, on white. */
export function drawSheet(layout: SheetLayout, views: SheetView[], options: { bodyHeight?: number } = {}): HTMLCanvasElement {
  const boxes: Record<string, Box | undefined> = {}
  for (const { view, cut } of views) boxes[view] = cut.box ?? undefined
  const arrangement = arrange(layout, boxes, options)
  const [canvas, context] = canvasOf(arrangement.width, arrangement.height)
  context.fillStyle = SHEET.paper
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.imageSmoothingEnabled = true
  context.imageSmoothingQuality = 'high'
  for (const { view, pixels, cut } of views) {
    const place = arrangement.places.find((entry) => entry.view === view)
    const box = cut.box
    if (!place || !box) continue
    // putImageData ignores what is on the canvas, so the cut figure goes through a canvas of its own to be drawn over the white.
    const figure = new ImageData(box.width, box.height)
    for (let y = 0; y < box.height; y++) {
      for (let x = 0; x < box.width; x++) {
        const from = (box.y + y) * pixels.width + box.x + x
        const to = (y * box.width + x) * 4
        figure.data[to] = pixels.data[from * 4]
        figure.data[to + 1] = pixels.data[from * 4 + 1]
        figure.data[to + 2] = pixels.data[from * 4 + 2]
        figure.data[to + 3] = cut.alpha[from]
      }
    }
    const [helper, helperContext] = canvasOf(box.width, box.height)
    helperContext.putImageData(figure, 0, 0)
    context.drawImage(helper, place.x, place.y, place.width, place.height)
  }
  return canvas
}

/** The design sheet: the reference sheet with the blocks (Proportions, Colours) below it, as wide as the wider of the two, centred, on white. */
export function drawDesignSheet(reference: HTMLCanvasElement, block: Block | null): HTMLCanvasElement {
  const width = Math.max(reference.width, Math.ceil(block?.width ?? 0))
  const [canvas, context] = canvasOf(width, reference.height + Math.ceil(block?.height ?? 0))
  context.fillStyle = SHEET.paper
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(reference, Math.round((width - reference.width) / 2), 0)
  if (block) paint(context, block.steps, Math.round((width - block.width) / 2), reference.height)
  return canvas
}

export function canvasBlob(canvas: HTMLCanvasElement, type: 'image/png' | 'image/webp' = 'image/png'): Promise<Blob> {
  return new Promise((resolve, reject) => canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('This browser cannot draw the picture.'))), type, 0.92))
}
