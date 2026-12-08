<script setup lang="ts" generic="T">
/**
 * Windowed card grid or row list: only the rows inside (or near) the viewport
 * are rendered. Grid: card aspect ratio and gap come from --lm-card-aspect and
 * --lm-card-gap. List (`layout="list"`): one full-width column of
 * --lm-row-height rows, --lm-row-gap apart. The tokens live in base.css /
 * density; built-in themes do not override them, user themes may. The maths is
 * shared with the skeleton (utils/gridLayout.ts).
 *
 * Keyboard: one tab stop (`v-model:active-key`, useGridKeyboard.ts). The slot
 * gets `tabbable` for the active item, or for the first item in view while the
 * active one is not rendered; items mark their main button `data-grid-primary`.
 *
 * Sections (`sections`, the list response's counts for the whole filtered set):
 * `items` stays one flat list, so selection, Ctrl+A and the keyboard cursor are
 * unaffected. Each section with a loaded item gets a full-width header row
 * (`section` slot, SECTION_HEADER_HEIGHT) and starts a new grid row; the row
 * map is built from the counts and the column count (gridLayout.ts buildRows).
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useEventListener, useMutationObserver, useResizeObserver } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import { useGridKeyboard } from '@/composables/useGridKeyboard'
import { scrollTopToReveal } from '@/utils/drawerNav'
import {
  anchorInRows,
  buildRows,
  gridMetrics,
  itemRowTop,
  parseLength,
  SECTION_HEADER_HEIGHT,
  type GridLayout,
  type GridRow,
  type GridSection,
  type LayoutTokens,
  type VirtualGridExposed,
} from '@/utils/gridLayout'
import { t } from '@/i18n'

const props = withDefaults(
  defineProps<{
    items: T[]
    itemKey: (item: T) => string
    minItemWidth: number
    /** Card grid (default) or one-column row list. */
    layout?: GridLayout
    /** Extra rows rendered above/below the viewport. */
    overscan?: number
    label?: string
    /** Loading: render placeholder cells with the real columns, gap and aspect instead of items. */
    skeleton?: boolean
    /** Status text read while the skeleton shows (default "Loading…"). */
    skeletonLabel?: string
    /** Card image width / height; default --lm-card-aspect (the View popover's Portrait). */
    aspect?: number
    /** Grid: height of the text under each card image in px at the 16px root (scaled with the text size, like minItemWidth). */
    extraHeight?: number
    /** Section headers (`section` slot): counts per section for the whole filtered set, in item order. */
    sections?: GridSection[]
  }>(),
  { layout: 'grid', overscan: 2, label: '', skeleton: false, extraHeight: 0 },
)

const emit = defineEmits<{ 'reach-end': [] }>()
/** Key of the item that holds the grid's tab stop (keyboard cursor; the page's quick view follows it). */
const activeKey = defineModel<string | null>('activeKey', { default: null })
defineSlots<{
  default(props: { item: T; index: number; tabbable: boolean }): unknown
  section?(props: { section: GridSection; index: number }): unknown
  footer?(): unknown
}>()

const scroller = ref<HTMLElement | null>(null)
const width = ref(0)
const viewportHeight = ref(0)
const scrollTop = ref(0)
const tokens = ref<LayoutTokens>({ aspect: 3 / 4, cardGap: 14, rowHeight: 56, rowGap: 6 })
// Root font size in px: the rem tokens and the card-size slider follow the text-size setting.
const remPx = ref(16)

/** Parse "2 / 3", "0.75" or "16/9" into width/height. */
function parseAspect(value: string): number | null {
  const parts = value.split('/').map((part) => Number.parseFloat(part.trim()))
  const ratio = parts.length === 2 ? parts[0] / parts[1] : parts[0]
  return Number.isFinite(ratio) && ratio > 0 ? ratio : null
}

function readTokens(): void {
  const style = getComputedStyle(scroller.value ?? document.documentElement)
  remPx.value = parseLength(getComputedStyle(document.documentElement).fontSize, 16)
  tokens.value = {
    aspect: parseAspect(style.getPropertyValue('--lm-card-aspect')) ?? 3 / 4,
    cardGap: parseLength(style.getPropertyValue('--lm-card-gap'), 14, remPx.value),
    rowHeight: parseLength(style.getPropertyValue('--lm-row-height'), 56, remPx.value),
    rowGap: parseLength(style.getPropertyValue('--lm-row-gap'), 6, remPx.value),
  }
}

// On phone widths the card grid always allows two columns, whatever the card-size slider says.
const metrics = computed(() =>
  gridMetrics(
    props.layout,
    width.value,
    (props.minItemWidth * remPx.value) / 16,
    props.aspect ? { ...tokens.value, aspect: props.aspect } : tokens.value,
    (props.extraHeight * remPx.value) / 16,
  ),
)
const columns = computed(() => metrics.value.columns)
const itemHeight = computed(() => metrics.value.itemHeight)
const rowHeight = computed(() => itemHeight.value + metrics.value.gap)
const headerHeight = computed(() => (SECTION_HEADER_HEIGHT * remPx.value) / 16)
const layout = computed(() => buildRows(props.items.length, props.sections, metrics.value, headerHeight.value))
const rowCount = computed(() => layout.value.rowCount)
const startRow = computed(() => Math.max(0, layout.value.rowAtOffset(scrollTop.value) - props.overscan))
const endRow = computed(() => Math.min(rowCount.value, layout.value.rowAtOffset(scrollTop.value + viewportHeight.value - 1) + 1 + props.overscan))
type Entry = { header: GridRow; section: GridSection } | { item: T; index: number }
// The rows startRow .. endRow as one flat run of header and item cells (the CSS grid wraps them).
const visible = computed<Entry[]>(() => {
  const entries: Entry[] = []
  for (let row = startRow.value; row < endRow.value; row++) {
    const current = layout.value.at(row)
    if (current.header) entries.push({ header: current, section: props.sections![current.section] })
    else for (let index = current.first; index < current.last; index++) entries.push({ item: props.items[index], index })
  }
  return entries
})
// The tab stop: the active item while it is rendered, otherwise the first item of the top visible row.
const tabKey = computed(() => {
  if (visible.value.some((entry) => 'item' in entry && props.itemKey(entry.item) === activeKey.value)) return activeKey.value
  if (!props.items.length) return null
  const first = layout.value.at(layout.value.rowAtOffset(Math.ceil(scrollTop.value))).first
  return props.itemKey(props.items[Math.min(props.items.length - 1, first)])
})
// The back-to-top button shows once the list has scrolled past one screen.
const showTop = computed(() => !props.skeleton && scrollTop.value > viewportHeight.value)
const totalHeight = computed(() => layout.value.height)
const gapClass = computed(() => (props.layout === 'list' ? 'gap-[var(--lm-row-gap)]' : 'gap-card'))
const trackStyle = computed(() => ({ gridTemplateColumns: `repeat(${columns.value}, minmax(0, 1fr))` }))
const cellStyle = computed(() => ({ height: `${itemHeight.value}px` }))
const headerStyle = computed(() => ({ gridColumn: '1 / -1', height: `${headerHeight.value}px` }))
const trackOffset = computed(() => (rowCount.value ? layout.value.at(Math.min(startRow.value, rowCount.value - 1)).top : 0))

function onScroll(): void {
  if (scroller.value) scrollTop.value = scroller.value.scrollTop
}

function measure(): void {
  const el = scroller.value
  if (!el) return
  width.value = el.clientWidth - Number.parseFloat(getComputedStyle(el).paddingLeft) * 2
  viewportHeight.value = el.clientHeight
}

function remeasure(): void {
  readTokens()
  measure()
}

onMounted(remeasure)
useResizeObserver(scroller, measure)
// Theme / density / text-size switches change the card tokens.
useMutationObserver(document.documentElement, remeasure, {
  attributes: true,
  attributeFilter: ['data-theme', 'data-density', 'data-scale', 'style'],
})
// A user theme's stylesheet arrives after data-theme flips: re-read the tokens once it has loaded.
useEventListener(
  document,
  'load',
  (event: Event) => {
    if ((event.target as Element | null)?.tagName === 'LINK') remeasure()
  },
  true,
)

// Ask for more data when the rendered window reaches the last rows.
watch(
  [endRow, rowCount, width],
  () => {
    if (width.value > 0 && endRow.value >= rowCount.value - props.overscan) emit('reach-end')
  },
  { immediate: false },
)

// Switching grid <-> list, the card shape or the text under the cards keeps the first visible item at the top
// instead of jumping to an unrelated pixel offset.
watch([metrics, () => [props.layout, props.aspect, props.extraHeight].join()], async ([next, view], [prev, prevView]) => {
  const el = scroller.value
  if (!el || view === prevView || !prev) return
  const rowsFor = (shape: typeof next) => buildRows(props.items.length, props.sections, shape, headerHeight.value)
  const firstIndex = anchorInRows(el.scrollTop, rowsFor(prev)).index
  await nextTick()
  scrollTo(itemRowTop(firstIndex, rowsFor(next)))
})

/** Scroll back to the top (after filters change). */
function scrollToTop(): void {
  if (scroller.value) scroller.value.scrollTop = 0
  scrollTop.value = 0
}

/** Scroll the row of an item into view with the least movement (drawer prev/next). */
function scrollToIndex(index: number): void {
  const el = scroller.value
  if (!el || index < 0) return
  if (index >= props.items.length) return
  const row = layout.value.rowOfItem(index)
  // The first row of a section reveals its header too.
  const top = (row > 0 && layout.value.at(row - 1).header ? layout.value.at(row - 1) : layout.value.at(row)).top
  const next = scrollTopToReveal(top, layout.value.at(row).top + itemHeight.value - top, el.scrollTop, el.clientHeight)
  if (next === el.scrollTop) return
  el.scrollTop = next
  scrollTop.value = next
}

const scrollOffset = () => scroller.value?.scrollTop ?? 0

/** Restore a saved scroll position (after the list has been re-loaded). */
function scrollTo(top: number): void {
  if (!scroller.value) return
  scroller.value.scrollTop = top
  scrollTop.value = scroller.value.scrollTop
}

/** Refresh: remember the top visible item, then put it back at the same spot after the items were replaced. */
const anchor = () => anchorInRows(scroller.value?.scrollTop ?? 0, layout.value)

function scrollToAnchor(index: number, offset: number): void {
  scrollTo(itemRowTop(index, layout.value) + offset)
}

const keyboard = useGridKeyboard({
  root: scroller,
  keys: () => props.items.map(props.itemKey),
  shape: () => ({ columns: columns.value, pageRows: Math.max(1, Math.floor(viewportHeight.value / rowHeight.value)), sections: layout.value.sizes }),
  activeKey,
  scrollToIndex,
})

/** Placeholder cells that fill the viewport at the real column count. */
const skeletonCount = computed(() => columns.value * (Math.ceil(viewportHeight.value / rowHeight.value) + 1))

defineExpose<VirtualGridExposed>({ scrollToTop, scrollToIndex, scrollTo, scrollOffset, anchor, scrollToAnchor })
</script>

<template>
  <div
    ref="scroller"
    class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain px-6 pb-6 phone:px-3 phone:pb-4"
    :aria-label="label || undefined"
    :aria-busy="skeleton || undefined"
    role="region"
    @scroll.passive="onScroll"
    @keydown="keyboard.onKeydown"
    @focusin="keyboard.onFocusin"
  >
    <template v-if="skeleton">
      <p class="sr-only" role="status">{{ skeletonLabel || t('common.loading') }}</p>
      <div class="grid" :class="gapClass" aria-hidden="true" :style="trackStyle">
        <div v-for="n in skeletonCount" :key="n" class="lm-skeleton rounded-md" :style="cellStyle"></div>
      </div>
    </template>
    <div v-else class="relative" :style="{ height: `${totalHeight}px` }">
      <div
        class="absolute inset-x-0 top-0 grid"
        :class="gapClass"
        role="list"
        :style="{ ...trackStyle, transform: `translateY(${trackOffset}px)` }"
      >
        <template v-for="entry in visible" :key="'item' in entry ? itemKey(entry.item) : `section:${entry.header.section}`">
          <div v-if="'item' in entry" class="min-w-0" role="listitem" :style="cellStyle" :data-grid-key="itemKey(entry.item)">
            <slot :item="entry.item" :index="entry.index" :tabbable="itemKey(entry.item) === tabKey" />
          </div>
          <div v-else class="min-w-0" role="presentation" :style="headerStyle" data-grid-section>
            <slot name="section" :section="entry.section" :index="entry.header.section" />
          </div>
        </template>
      </div>
    </div>
    <div v-if="showTop" class="pointer-events-none sticky bottom-4 z-10 h-0 phone:bottom-2">
      <button
        type="button"
        class="pointer-events-auto absolute right-0 bottom-0 grid size-9 cursor-pointer place-items-center rounded-full hairline border-border-strong bg-elevated text-fg shadow-lg hover:bg-accent hover:text-on-accent"
        :title="t('grid.backToTop')"
        :aria-label="t('grid.backToTop')"
        data-testid="back-to-top"
        @click="scrollToTop"
      >
        <AppIcon name="arrowUp" :size="18" />
      </button>
    </div>
    <slot name="footer" />
  </div>
</template>
