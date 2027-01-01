/** Where the caret of a text field is on the screen, and where a list for it fits. */

export type TextField = HTMLTextAreaElement | HTMLInputElement

const MIRRORED = ['box-sizing', 'width', 'border-width', 'border-style', 'padding', 'font-style', 'font-weight', 'font-size', 'line-height', 'font-family', 'letter-spacing', 'text-transform', 'tab-size', 'word-spacing'] as const

export interface CaretPlace {
  x: number
  /** Top and bottom of the line the caret is on; of the whole field for an input, which has one line. */
  top: number
  bottom: number
}

export interface Box {
  left: number
  top: number
  width: number
  height: number
}

/** A hidden copy of the text up to the caret shows where the caret is; the browser does not tell. */
export function caretPlace(field: TextField): CaretPlace {
  const computed = getComputedStyle(field)
  const oneLine = field instanceof HTMLInputElement
  const mirror = document.createElement('div')
  for (const name of MIRRORED) mirror.style.setProperty(name, computed.getPropertyValue(name))
  Object.assign(mirror.style, { position: 'absolute', visibility: 'hidden', whiteSpace: oneLine ? 'pre' : 'pre-wrap', overflowWrap: 'break-word', top: '0', left: '0' })
  mirror.textContent = field.value.slice(0, field.selectionStart!)
  const marker = document.createElement('span')
  marker.textContent = '\u200b'
  mirror.append(marker)
  document.body.append(mirror)
  const box = field.getBoundingClientRect()
  const x = box.left + field.clientLeft + marker.offsetLeft - field.scrollLeft
  const top = oneLine ? box.top : box.top + field.clientTop + marker.offsetTop - field.scrollTop
  const bottom = oneLine ? box.bottom : top + marker.offsetHeight
  mirror.remove()
  return { x, top, bottom }
}

const EDGE = 8
const GAP = 4

/** Below the caret, above it when there is more room, and always inside the view. `height` is the most the list may take. */
export function placeList(caret: CaretPlace, list: { width: number; height: number }, view: Box): { left: number; top: number; height: number } {
  const below = view.top + view.height - EDGE - caret.bottom - GAP
  const above = caret.top - GAP - view.top - EDGE
  const up = list.height > below && above > below
  const height = Math.max(0, Math.min(list.height, up ? above : below))
  return {
    left: Math.max(view.left + EDGE, Math.min(caret.x, view.left + view.width - EDGE - list.width)),
    top: up ? caret.top - GAP - height : caret.bottom + GAP,
    height,
  }
}
