/** The character sheet: cutting a figure out of a picture with a plain background, and the places of the views on the sheet. */
import { describe, expect, it } from 'vitest'
import { arrange, colourAt, cutFigure, LAYOUTS, type Box, type Pixels, type Placed, type SheetLayout } from '@/utils/sheet'

type Colour = [number, number, number]
const WHITE: Colour = [250, 250, 248]
const GREY: Colour = [128, 130, 133]
const GREEN: Colour = [40, 220, 60]
const SKIN: Colour = [226, 172, 140]
const COAT: Colour = [70, 60, 110]
const INK: Colour = [30, 26, 28]

/** A picture of one flat colour with a few levels of noise, the same on every run. */
function picture(width: number, height: number, background: Colour, noise = 3): Pixels {
  const data = new Uint8ClampedArray(width * height * 4)
  let seed = 12345
  for (let at = 0; at < data.length; at += 4) {
    for (let channel = 0; channel < 3; channel++) {
      seed = (seed * 1664525 + 1013904223) >>> 0
      data[at + channel] = background[channel] + Math.round(((seed >>> 8) / 0xffffff - 0.5) * 2 * noise)
    }
    data[at + 3] = 255
  }
  return { width, height, data }
}

function rect(pixels: Pixels, box: Box, colour: Colour): void {
  for (let y = Math.max(0, box.y); y < Math.min(pixels.height, box.y + box.height); y++) {
    for (let x = Math.max(0, box.x); x < Math.min(pixels.width, box.x + box.width); x++) pixels.data.set(colour, (y * pixels.width + x) * 4)
  }
}

/** The ellipse that fills the box. */
function ellipse(pixels: Pixels, box: Box, colour: Colour): void {
  const cx = box.x + box.width / 2
  const cy = box.y + box.height / 2
  for (let y = Math.max(0, box.y); y < Math.min(pixels.height, box.y + box.height); y++) {
    for (let x = Math.max(0, box.x); x < Math.min(pixels.width, box.x + box.width); x++) {
      if (((x + 0.5 - cx) / (box.width / 2)) ** 2 + ((y + 0.5 - cy) / (box.height / 2)) ** 2 <= 1) pixels.data.set(colour, (y * pixels.width + x) * 4)
    }
  }
}

/** A standing figure: a head on a coat on two legs. Its box is 200 wide and 700 high. */
const FIGURE: Box = { x: 301, y: 151, width: 200, height: 700 }
function figure(pixels: Pixels, at: Box = FIGURE): void {
  ellipse(pixels, { x: at.x + 50, y: at.y, width: 100, height: 120 }, SKIN)
  rect(pixels, { x: at.x, y: at.y + 110, width: at.width, height: 330 }, COAT)
  rect(pixels, { x: at.x + 30, y: at.y + 440, width: 50, height: at.height - 440 }, INK)
  rect(pixels, { x: at.x + 120, y: at.y + 440, width: 50, height: at.height - 440 }, INK)
}

function near(found: Box | null, expected: Box, by = 2): void {
  expect(found).not.toBeNull()
  if (!found) return
  for (const [name, value, wanted] of [
    ['left', found.x, expected.x], ['top', found.y, expected.y],
    ['right', found.x + found.width, expected.x + expected.width], ['bottom', found.y + found.height, expected.y + expected.height],
  ] as const) expect(Math.abs(value - wanted), `${name}: ${value} for ${wanted}`).toBeLessThanOrEqual(by)
}

const alphaAt = (pixels: Pixels, alpha: Uint8ClampedArray, x: number, y: number) => alpha[y * pixels.width + x]

describe('cutting a figure out of a picture', () => {
  it('finds the box on white, on grey and on bright green', () => {
    for (const [name, background] of [['white', WHITE], ['grey', GREY], ['green', GREEN]] as const) {
      // 832 x 1216 is searched at half size, 600 x 780 at full size.
      for (const [width, height] of [[832, 1216], [600, 780]] as const) {
        const at = { ...FIGURE, x: width === 600 ? 199 : FIGURE.x, y: width === 600 ? 41 : FIGURE.y }
        const pixels = picture(width, height, background)
        figure(pixels, at)
        const cut = cutFigure(pixels)
        near(cut.box, at)
        expect(cut.touches, name).toBe(false)
        for (const [channel, value] of cut.background.entries()) expect(Math.abs(value - background[channel]), name).toBeLessThanOrEqual(3)
        expect(cut.share).toBeGreaterThan(0.05)
        expect(cut.share).toBeLessThan(0.25)
      }
    }
  })

  it('keeps a white shape inside a darker figure, and a white part behind an outline on white', () => {
    const pixels = picture(832, 1216, WHITE)
    figure(pixels)
    // A white shirt in the coat.
    rect(pixels, { x: 360, y: 300, width: 80, height: 120 }, [252, 252, 252])
    // A white hat on the head, with only an outline between it and the white background.
    rect(pixels, { x: 341, y: 91, width: 120, height: 70 }, INK)
    rect(pixels, { x: 347, y: 97, width: 108, height: 58 }, [251, 251, 250])
    const cut = cutFigure(pixels)
    near(cut.box, { x: 301, y: 91, width: 200, height: 760 })
    expect(alphaAt(pixels, cut.alpha, 400, 360)).toBe(255)
    expect(alphaAt(pixels, cut.alpha, 400, 125)).toBe(255)
  })

  it('ignores specks and a thin shadow line under the feet', () => {
    const pixels = picture(832, 1216, WHITE)
    figure(pixels)
    for (const [x, y, size] of [[60, 80, 4], [700, 300, 6], [120, 1100, 3], [640, 1000, 5]] as const) rect(pixels, { x, y, width: size, height: size }, INK)
    // A bit of text: thin strokes.
    for (let stroke = 0; stroke < 8; stroke++) rect(pixels, { x: 600 + stroke * 9, y: 1150, width: 3, height: 24 }, INK)
    // A faint shadow, and a darker thin line where the feet stand.
    rect(pixels, { x: 250, y: 851, width: 300, height: 14 }, [236, 236, 234])
    rect(pixels, { x: 270, y: 851, width: 260, height: 3 }, [196, 196, 194])
    const cut = cutFigure(pixels)
    // Right under the soles the dark line cannot be told from a sole, so the bottom may be its 3 pixels lower; it is 260 wide and the box is not.
    near(cut.box, FIGURE, 3)
    expect(cut.box?.width).toBeLessThanOrEqual(202)
    expect(cut.touches).toBe(false)
    expect(alphaAt(pixels, cut.alpha, 62, 82)).toBe(0)
    expect(alphaAt(pixels, cut.alpha, 702, 302)).toBe(0)
    expect(alphaAt(pixels, cut.alpha, 280, 852)).toBe(0)
  })

  it('keeps a thin part that hangs on the figure', () => {
    const pixels = picture(832, 1216, GREY)
    figure(pixels)
    // A strand of hair beside the head: too thin to be a figure of its own, but part of this one.
    rect(pixels, { x: 445, y: 200, width: 40, height: 4 }, INK)
    const cut = cutFigure(pixels)
    near(cut.box, FIGURE)
    expect(alphaAt(pixels, cut.alpha, 470, 201)).toBeGreaterThan(200)
  })

  it('says when the figure touches an edge', () => {
    const pixels = picture(832, 1216, WHITE)
    figure(pixels, { ...FIGURE, y: 700 })
    const cut = cutFigure(pixels)
    expect(cut.touches).toBe(true)
    near(cut.box, { x: 301, y: 700, width: 200, height: 516 })
    // The cut stays solid at the edge it was cropped by.
    expect(alphaAt(pixels, cut.alpha, 340, 1215)).toBe(255)
  })

  it('finds no figure in an empty picture', () => {
    for (const background of [WHITE, GREEN]) {
      const cut = cutFigure(picture(640, 640, background))
      expect([cut.box, cut.touches, cut.share]).toEqual([null, false, 0])
      expect(cut.alpha.every((value) => value === 0)).toBe(true)
    }
    const nothing = cutFigure({ width: 0, height: 0, data: new Uint8ClampedArray(0) })
    expect([nothing.box, nothing.alpha.length, nothing.share]).toEqual([null, 0, 0])
    expect(cutFigure({ width: 10, height: 10, data: new Uint8ClampedArray(8) }).box).toBeNull()
  })

  it('gives an alpha that is 0 outside, 255 inside and soft at the edge', () => {
    const pixels = picture(832, 1216, GREEN)
    figure(pixels)
    const { alpha } = cutFigure(pixels)
    expect(alpha.length).toBe(832 * 1216)
    for (const [x, y] of [[5, 5], [100, 600], [290, 400], [400, 140], [800, 1200], [400, 870]]) expect(alphaAt(pixels, alpha, x, y), `${x},${y}`).toBe(0)
    for (const [x, y] of [[400, 210], [310, 300], [400, 500], [355, 800], [450, 845]]) expect(alphaAt(pixels, alpha, x, y), `${x},${y}`).toBe(255)
    // Across the left edge of the coat the alpha rises over a few pixels without a jump from 0 to 255.
    const across = Array.from({ length: 12 }, (_, step) => alphaAt(pixels, alpha, 295 + step, 400))
    expect(across[0]).toBe(0)
    expect(across[11]).toBe(255)
    expect(across.some((value) => value > 0 && value < 255)).toBe(true)
    expect(across.every((value, index) => index === 0 || value >= across[index - 1])).toBe(true)
  })

  it('cuts a picture of 1216 x 832 in good time', () => {
    const pixels = picture(1216, 832, WHITE)
    figure(pixels, { x: 500, y: 60, width: 200, height: 700 })
    cutFigure(pixels)
    const start = performance.now()
    const cut = cutFigure(pixels)
    const took = performance.now() - start
    near(cut.box, { x: 500, y: 60, width: 200, height: 700 })
    expect(took).toBeLessThan(400)
  })
})

describe('the places on the sheet', () => {
  const overlap = (a: Placed, b: Placed) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height
  function sound(layout: SheetLayout, items: Parameters<typeof arrange>[1], bodyHeight?: number) {
    const sheet = arrange(layout, items, { bodyHeight })
    expect(sheet.places.map((place) => place.view)).toEqual(LAYOUTS[layout].map((entry) => entry.view))
    for (const value of [sheet.width, sheet.height, sheet.ground]) expect(Number.isInteger(value) && value > 0 && value < 20000, String(value)).toBe(true)
    for (const [index, place] of sheet.places.entries()) {
      for (const value of Object.values(place).slice(1)) expect(Number.isInteger(value), `${place.view}: ${value}`).toBe(true)
      expect(place.width > 0 && place.height > 0, place.view).toBe(true)
      expect(place.x >= 40 && place.y >= 40 && place.x + place.width <= sheet.width - 40 && place.y + place.height <= sheet.height - 40, place.view).toBe(true)
      for (const other of sheet.places.slice(index + 1)) expect(overlap(place, other), `${place.view} over ${other.view}`).toBe(false)
    }
    const bodies = sheet.places.filter((place) => LAYOUTS[layout].find((entry) => entry.view === place.view)?.kind === 'body')
    return { sheet, bodies, faces: sheet.places.filter((place) => !bodies.includes(place)) }
  }

  it('puts the bodies of a turnaround at one height on one ground line, with the faces beside them', () => {
    const items = { front: { width: 210, height: 705 }, threequarter: { width: 180, height: 640 }, side: { width: 120, height: 900 }, back: { width: 400, height: 1100 }, face: { width: 300, height: 380 }, smile: { width: 500, height: 320 } }
    const { sheet, bodies, faces } = sound('turnaround', items)
    expect(bodies.map((place) => place.height)).toEqual([1000, 1000, 1000, 1000])
    expect(bodies.map((place) => place.y + place.height)).toEqual(Array(4).fill(sheet.ground))
    expect(bodies.map((place) => place.width)).toEqual([298, 281, 133, 364])
    expect(bodies.map((place, index) => (index ? place.x - bodies[index - 1].x - bodies[index - 1].width : place.x))).toEqual([40, 36, 36, 36])
    expect(sheet.height).toBe(1080)
    // The faces stand one above the other at the right, each fitted in a square cell of half the height.
    expect(faces.map((place) => [place.width, place.height])).toEqual([[381, 482], [482, 308]])
    expect(faces[0].x).toBeGreaterThan(bodies[3].x + bodies[3].width)
    expect(faces[1].y).toBeGreaterThan(faces[0].y + faces[0].height)
    expect(faces[1].y + faces[1].height).toBeLessThanOrEqual(sheet.ground)
    expect(sheet.width).toBe(faces[1].x + faces[1].width + 40)
    expect(sound('turnaround', items, 500).bodies.map((place) => place.height)).toEqual([500, 500, 500, 500])
  })

  it('lays six faces in a grid of three by two and an outfit as two bodies', () => {
    const size = { width: 400, height: 400 }
    const { sheet, bodies, faces } = sound('faces', { face: size, smile: size, laugh: size, angry: size, sad: size, surprised: size })
    expect(bodies).toEqual([])
    expect(new Set(faces.map((place) => `${place.width}x${place.height}`))).toEqual(new Set(['482x482']))
    expect([new Set(faces.map((place) => place.x)).size, new Set(faces.map((place) => place.y)).size]).toEqual([3, 2])
    expect(faces.slice(0, 3).map((place) => place.y)).toEqual([40, 40, 40])
    expect([sheet.width, sheet.height]).toEqual([40 + 3 * 482 + 2 * 36 + 40, 1080])

    const outfit = sound('outfit', { front: { width: 300, height: 900 }, back: { width: 270, height: 900 }, face: size })
    expect(outfit.bodies.map((place) => [place.width, place.height, place.y + place.height])).toEqual([[333, 1000, outfit.sheet.ground], [300, 1000, outfit.sheet.ground]])
    expect(outfit.sheet.width).toBe(40 + 333 + 36 + 300 + 40)
  })

  it('keeps a place for a view that is missing, so the other views do not move much', () => {
    for (const layout of ['turnaround', 'faces', 'outfit'] as const) {
      const { sheet, bodies, faces } = sound(layout, {})
      expect(bodies.every((place) => place.width === 400 && place.height === 1000 && place.y + place.height === sheet.ground)).toBe(true)
      expect(faces.every((place) => place.width === 482 && place.height === 482)).toBe(true)
    }
    const empty = arrange('turnaround', {})
    const one = arrange('turnaround', { side: { width: 400, height: 1000 } })
    expect(one).toEqual(empty)
  })

  it('does not throw or grow without end on sizes that make no sense', () => {
    const odd = [{ width: 0, height: 700 }, { width: 300, height: 0 }, { width: Number.NaN, height: 700 }, { width: 300, height: Number.POSITIVE_INFINITY }, { width: -20, height: 700 }, { width: 1e9, height: 1 }, { width: 1, height: 1e9 }, { width: 5000, height: 700 }]
    for (const size of odd) {
      for (const layout of ['turnaround', 'faces', 'outfit'] as const) {
        const { sheet, bodies } = sound(layout, { front: size, back: size, face: size, sad: size })
        expect(sheet.width).toBeLessThanOrEqual(40 + 4 * 1036 + 482 + 40)
        // A box wider than it is tall still stands on the ground line.
        expect(bodies.every((place) => place.width <= 1000 && place.y + place.height === sheet.ground)).toBe(true)
      }
    }
    for (const bodyHeight of [0, -5, Number.NaN, Number.POSITIVE_INFINITY, 1e9]) {
      const { sheet } = sound('turnaround', { front: { width: 200, height: 700 } }, bodyHeight)
      expect(sheet.height).toBeLessThanOrEqual(4096 + 80)
    }
  })
})

describe('the colour at a point', () => {
  it('takes the colour of a patch and not that of the lines and the shadow in it', () => {
    const pixels = picture(60, 60, [212, 64, 80], 2)
    // Line art through the patch and a shaded corner: less than half of the square around the point.
    rect(pixels, { x: 29, y: 0, width: 2, height: 60 }, INK)
    rect(pixels, { x: 0, y: 32, width: 60, height: 1 }, INK)
    rect(pixels, { x: 31, y: 33, width: 10, height: 10 }, [150, 40, 55])
    const [red, green, blue] = (colourAt(pixels, 30, 30).match(/^#(..)(..)(..)$/) ?? []).slice(1).map((part) => Number.parseInt(part, 16))
    expect([Math.abs(red - 212), Math.abs(green - 64), Math.abs(blue - 80)].every((difference) => difference <= 3)).toBe(true)
  })

  it('works at the edge, outside the picture and with a radius of nothing', () => {
    const pixels = picture(20, 20, [10, 200, 90], 0)
    expect([colourAt(pixels, 0, 0), colourAt(pixels, 19.4, 19.6), colourAt(pixels, 7, 7, 0)]).toEqual(['#0ac85a', '#0ac85a', '#0ac85a'])
    expect([colourAt(pixels, -50, 400), colourAt({ width: 0, height: 0, data: new Uint8ClampedArray(0) }, 0, 0)]).toEqual(['#000000', '#000000'])
  })
})
