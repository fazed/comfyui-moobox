/**
 * Filter/sort state for one library page, with active-filter chips, saved
 * views and per-library persistence (`lm-ui.library.<prefix>`: sort, card
 * size, layout, card shape, image fit, "show on cards", search-in fields,
 * "include subfolders", the base-model row;
 * `lm-ui.views.<prefix>`: saved views, migrated from the earlier
 * `lm-ui.fpresets.<prefix>` filter presets). Every stored value is
 * validated on read.
 */

import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import { DEFAULT_SEARCH_IN, SEARCH_FIELDS, type ModelListQuery, type SearchIn } from '@/api/endpoints'
import type { HealthFlag } from '@/api/types'
import type { LibraryConfig } from '@/config/libraries'
import type { BrowseViewState } from '@/utils/browse'
import { readStorage, writeStorage } from '@/utils/storage'
import { formatToken, parseSearchTokens, removeSearchToken, tokenFilters, type TokenValues } from '@/utils/searchTokens'
import { t, type MessageKey } from '@/i18n'

export interface FilterChip {
  key: string
  label: string
  remove: () => void
}

export const CARD_SIZE_MIN = 140
export const CARD_SIZE_MAX = 360
export const CARD_SIZE_DEFAULT = 180

export function clampCardSize(value: number): number {
  if (!Number.isFinite(value)) return CARD_SIZE_DEFAULT
  return Math.min(CARD_SIZE_MAX, Math.max(CARD_SIZE_MIN, Math.round(value)))
}

/** Browse layout of a model library: card grid or compact rows. */
export const VIEW_MODES = ['grid', 'list'] as const
export type ViewMode = (typeof VIEW_MODES)[number]

export function isViewMode(value: unknown): value is ViewMode {
  return typeof value === 'string' && (VIEW_MODES as readonly string[]).includes(value)
}

/** Card image shape and fit (View popover). "Original" (masonry) is not offered: the virtual grid has uniform rows (D5). */
export const CARD_SHAPES = ['portrait', 'square'] as const
export type CardShape = (typeof CARD_SHAPES)[number]
export const CARD_FITS = ['cover', 'contain'] as const
export type CardFit = (typeof CARD_FITS)[number]

/** "Group by" (View popover, model libraries): the list in sections by base model or folder (`section_by`). */
export const SECTION_BYS = ['none', 'base_model', 'folder'] as const
export type SectionBy = (typeof SECTION_BYS)[number]

/** What the model cards show besides the image ("Show on cards" in the View popover). */
export const CARD_SHOW_FIELDS = ['name', 'baseModel', 'meta', 'favorite', 'versionRow', 'tags'] as const
export type CardShow = Record<(typeof CARD_SHOW_FIELDS)[number], boolean>
export const DEFAULT_CARD_SHOW: CardShow = { name: true, baseModel: true, meta: true, favorite: true, versionRow: true, tags: false }

const oneOf = <T extends string>(values: readonly T[], value: unknown, fallback: T): T =>
  typeof value === 'string' && (values as readonly string[]).includes(value) ? (value as T) : fallback

function readCardShow(value: unknown): CardShow {
  const source = value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
  return Object.fromEntries(
    CARD_SHOW_FIELDS.map((field) => [field, typeof source[field] === 'boolean' ? source[field] : DEFAULT_CARD_SHOW[field]]),
  ) as CardShow
}

export type TagLogic = 'any' | 'all'

/** "View local versions": the Civitai model whose local versions the library shows (`name` labels the chip). */
export interface LocalVersionsFilter {
  modelId: number
  name: string
}

function readLocalVersions(value: unknown): LocalVersionsFilter | null {
  if (!value || typeof value !== 'object') return null
  const v = value as Record<string, unknown>
  return typeof v.modelId === 'number' && Number.isInteger(v.modelId) && v.modelId > 0
    ? { modelId: v.modelId, name: typeof v.name === 'string' && v.name ? v.name : `#${v.modelId}` }
    : null
}

/** Licence filters: null = any, true / false = the flag must be set / unset. */
export type Tristate = boolean | null

function readSearchIn(value: unknown): SearchIn {
  const source = value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
  return Object.fromEntries(
    SEARCH_FIELDS.map((field) => [field, typeof source[field] === 'boolean' ? source[field] : DEFAULT_SEARCH_IN[field]]),
  ) as SearchIn
}

/** Library health flags in the order of the Filters flyout group (`no_trigger_words`: LoRAs only). */
export const HEALTH_FLAGS: readonly HealthFlag[] = ['no_preview', 'no_hash', 'no_metadata', 'no_trigger_words', 'never_used']

const isHealthFlag = (value: unknown): value is HealthFlag => (HEALTH_FLAGS as readonly unknown[]).includes(value)

/** The Filters flyout's fields (search, folder and letter are scope, not filters). */
export interface PresetFilters {
  baseModels: string[]
  tags: string[]
  tagLogic: TagLogic
  modelTypes: string[]
  creditRequired: Tristate
  allowSelling: Tristate
  favoritesOnly: boolean
  updatesOnly: boolean
  /** Library health flags (absent in views saved before the group existed). */
  health?: HealthFlag[]
}

/** A saved view: filters plus folder, search, sort and layout. */
export interface SavedView {
  name: string
  filters: PresetFilters
  folder: string
  search: string
  /** null (a migrated filter preset): applying keeps the current sort / layout. */
  sort: string | null
  view: ViewMode | null
}

export function viewsKey(prefix: string): string {
  return `lm-ui.views.${prefix}`
}

/** Filter presets of earlier versions (`{ name, filters }[]`), migrated to saved views on first read. */
export function legacyPresetsKey(prefix: string): string {
  return `lm-ui.fpresets.${prefix}`
}

const isStringList = (value: unknown): value is string[] => Array.isArray(value) && value.every((entry) => typeof entry === 'string')
const isTristate = (value: unknown): value is Tristate => value === null || typeof value === 'boolean'

function readPresetFilters(value: unknown): PresetFilters | null {
  if (!value || typeof value !== 'object') return null
  const v = value as Record<string, unknown>
  if (!isStringList(v.baseModels) || !isStringList(v.tags) || !isStringList(v.modelTypes)) return null
  if ((v.tagLogic !== 'any' && v.tagLogic !== 'all') || !isTristate(v.creditRequired) || !isTristate(v.allowSelling)) return null
  if (typeof v.favoritesOnly !== 'boolean' || typeof v.updatesOnly !== 'boolean') return null
  return {
    baseModels: v.baseModels,
    tags: v.tags,
    tagLogic: v.tagLogic,
    modelTypes: v.modelTypes,
    creditRequired: v.creditRequired,
    allowSelling: v.allowSelling,
    favoritesOnly: v.favoritesOnly,
    updatesOnly: v.updatesOnly,
    ...(Array.isArray(v.health) ? { health: v.health.filter(isHealthFlag) } : {}),
  }
}

function parseViews(raw: string): SavedView[] {
  try {
    const value: unknown = JSON.parse(raw)
    if (!Array.isArray(value)) return []
    return value.flatMap((entry: unknown) => {
      if (!entry || typeof entry !== 'object') return []
      const v = entry as Record<string, unknown>
      const filters = readPresetFilters(v.filters)
      if (typeof v.name !== 'string' || !v.name.trim() || !filters) return []
      return [
        {
          name: v.name.trim(),
          filters,
          folder: typeof v.folder === 'string' ? v.folder : '',
          search: typeof v.search === 'string' ? v.search : '',
          sort: typeof v.sort === 'string' ? v.sort : null,
          view: isViewMode(v.view) ? v.view : null,
        },
      ]
    })
  } catch {
    return []
  }
}

/**
 * Stored saved views; malformed entries (or a malformed list) are dropped.
 * Without saved views, filter presets of earlier versions become views
 * (no folder or search, current sort and layout) and their key is removed.
 */
export function readViews(prefix: string): SavedView[] {
  const stored = readStorage(viewsKey(prefix))
  if (stored !== null) return parseViews(stored)
  const legacy = readStorage(legacyPresetsKey(prefix))
  if (legacy === null) return []
  const views = parseViews(legacy)
  writeStorage(viewsKey(prefix), JSON.stringify(views))
  writeStorage(legacyPresetsKey(prefix), null)
  return views
}

/** Fired on window after a library page wrote its options or saved views, and after another browser's copy was written to storage (appearance sync). */
export const UI_STATE_CHANGED = 'lm-ui:state-changed'
export const UI_STATE_APPLIED = 'lm-ui:state-applied'

/** Saved views of unknown origin (the synced copy) through the same validation as stored ones. */
export function sanitizeViews(value: unknown): SavedView[] {
  return parseViews(JSON.stringify(value ?? null))
}

/** The known keys of a library's options object with valid values only (the sort is checked against the library's options when its page reads it). */
export function sanitizeLibraryState(value: unknown): Record<string, unknown> {
  const v = value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
  return {
    ...(typeof v.sort === 'string' ? { sort: v.sort } : {}),
    ...(typeof v.cardSize === 'number' ? { cardSize: clampCardSize(v.cardSize) } : {}),
    ...(isViewMode(v.view) ? { view: v.view } : {}),
    ...(typeof v.quickRow === 'boolean' ? { quickRow: v.quickRow } : {}),
    ...(CARD_SHAPES.includes(v.shape as CardShape) ? { shape: v.shape } : {}),
    ...(CARD_FITS.includes(v.fit as CardFit) ? { fit: v.fit } : {}),
    ...(SECTION_BYS.includes(v.sectionBy as SectionBy) ? { sectionBy: v.sectionBy } : {}),
    ...(v.show && typeof v.show === 'object' ? { show: readCardShow(v.show) } : {}),
    ...(v.searchIn && typeof v.searchIn === 'object' ? { searchIn: readSearchIn(v.searchIn) } : {}),
    ...(typeof v.recursive === 'boolean' ? { recursive: v.recursive } : {}),
  }
}

/**
 * Model libraries pass their LibraryConfig with `searchTokens` (the search box
 * understands `base:` / `tag:` / ... tokens, utils/searchTokens.ts); the
 * recipes page passes its own prefix and sorts.
 */
export function useLibraryFilters(config: Pick<LibraryConfig, 'sortOptions' | 'defaultSort'> & { prefix: string; searchTokens?: boolean }) {
  const storageKey = `lm-ui.library.${config.prefix}`
  const readStored = (): Record<string, unknown> => {
    try {
      const value: unknown = JSON.parse(readStorage(storageKey) || '{}')
      return (value && typeof value === 'object' ? value : {}) as Record<string, unknown>
    } catch {
      return {}
    }
  }
  const stored = readStored()

  const sort = ref(
    typeof stored.sort === 'string' && config.sortOptions.some((option) => option.value === stored.sort)
      ? stored.sort
      : config.defaultSort,
  )
  const cardSize = ref(clampCardSize(typeof stored.cardSize === 'number' ? stored.cardSize : CARD_SIZE_DEFAULT))
  const view = ref<ViewMode>(isViewMode(stored.view) ? stored.view : 'grid')
  /** The base-model chip row under the toolbar (decision D2: off by default, the Filters flyout has the group). */
  const quickRow = ref(stored.quickRow !== false)
  const shape = ref<CardShape>(oneOf(CARD_SHAPES, stored.shape, 'portrait'))
  const fit = ref<CardFit>(oneOf(CARD_FITS, stored.fit, 'cover'))
  const show = ref<CardShow>(readCardShow(stored.show))
  const sectionBy = ref<SectionBy>(oneOf(SECTION_BYS, stored.sectionBy, 'none'))
  const state = reactive({
    /** Local (library-scoped) text search, sent as the list endpoint's `search`. */
    search: '',
    searchIn: readSearchIn(stored.searchIn),
    folder: '',
    /** A selected folder includes its subfolders. */
    recursive: typeof stored.recursive === 'boolean' ? stored.recursive : true,
    baseModels: [] as string[],
    tags: [] as string[],
    tagLogic: 'any' as TagLogic,
    modelTypes: [] as string[],
    creditRequired: null as Tristate,
    allowSelling: null as Tristate,
    favoritesOnly: false,
    updatesOnly: false,
    health: [] as HealthFlag[],
    /** Alphabet bar: first letter of the model name ('' = all). */
    letter: '',
    /** Only the local versions of one Civitai model (null = off). Scope like the folder: not part of the Filters flyout. */
    localVersions: null as LocalVersionsFilter | null,
  })

  watch([sort, cardSize, view, quickRow, shape, fit, sectionBy, () => ({ ...show.value }), () => ({ ...state.searchIn }), () => state.recursive], () => {
    writeStorage(
      storageKey,
      JSON.stringify({
        sort: sort.value,
        cardSize: cardSize.value,
        view: view.value,
        quickRow: quickRow.value,
        shape: shape.value,
        fit: fit.value,
        sectionBy: sectionBy.value,
        show: show.value,
        searchIn: state.searchIn,
        recursive: state.recursive,
      }),
    )
    window.dispatchEvent(new Event(UI_STATE_CHANGED))
  })

  /** Search tokens: they stay in `state.search` (so Clear all, saved views and tab restore keep them) and are parsed for the query. */
  const tokenValues = shallowRef<TokenValues>({})
  const parsedSearch = computed(() => (config.searchTokens ? parseSearchTokens(state.search) : { tokens: [], text: state.search }))
  const tokens = computed(() => tokenFilters(parsedSearch.value.tokens, tokenValues.value))

  type ListField = 'baseModels' | 'tags' | 'modelTypes'

  function toggle(list: ListField, value: string): void {
    const current = state[list]
    state[list] = current.includes(value) ? current.filter((entry) => entry !== value) : [...current, value]
  }

  /** Adds a value if missing (drawer tag click); never removes. */
  function include(list: ListField, value: string): void {
    if (!state[list].includes(value)) state[list] = [...state[list], value]
  }

  function clearList(list: ListField): void {
    state[list] = []
  }

  function presetFilters(): PresetFilters {
    return {
      baseModels: [...state.baseModels],
      tags: [...state.tags],
      tagLogic: state.tagLogic,
      modelTypes: [...state.modelTypes],
      creditRequired: state.creditRequired,
      allowSelling: state.allowSelling,
      favoritesOnly: state.favoritesOnly,
      updatesOnly: state.updatesOnly,
      health: [...state.health],
    }
  }

  function applyFilters(filters: PresetFilters): void {
    Object.assign(state, {
      ...filters,
      baseModels: [...filters.baseModels],
      tags: [...filters.tags],
      modelTypes: [...filters.modelTypes],
      health: [...(filters.health ?? [])],
    })
  }

  /** Library health group: switches one flag on or off. */
  function toggleHealth(flag: HealthFlag): void {
    state.health = state.health.includes(flag) ? state.health.filter((entry) => entry !== flag) : [...state.health, flag]
  }

  /** Every scope and filter back to "show everything" (the search-in fields are a preference and stay). */
  function clear(): void {
    state.search = ''
    state.folder = ''
    state.recursive = true
    state.letter = ''
    state.localVersions = null
    clearPanel()
  }

  /** "View local versions" of a model: everything else is cleared so every local version shows. */
  function showLocalVersions(modelId: number, name: string): void {
    clear()
    state.localVersions = readLocalVersions({ modelId, name })
  }

  /** The Filters flyout's own "Clear all": its groups only, scope (search, folder, letter) stays. */
  function clearPanel(): void {
    applyFilters({
      baseModels: [],
      tags: [],
      tagLogic: 'any',
      modelTypes: [],
      creditRequired: null,
      allowSelling: null,
      favoritesOnly: false,
      updatesOnly: false,
      health: [],
    })
  }

  /** The browse state of a previous visit (tab switch). */
  function restore(view: BrowseViewState): void {
    state.search = view.search
    state.folder = view.folder
    state.letter = view.letter
    applyFilters(view)
    // After applyFilters: it copies every field of the view it is given.
    state.localVersions = readLocalVersions(view.localVersions)
  }

  /** The filter part of BrowseViewState, for saveBrowseView. */
  function browseFilters() {
    return { search: state.search, folder: state.folder, letter: state.letter, localVersions: state.localVersions, ...presetFilters() }
  }

  /** The model list query of the current state (model libraries). */
  function modelQuery(): Omit<ModelListQuery, 'page' | 'pageSize'> {
    const fromTokens = tokens.value
    const union = (list: string[], extra: string[]) => [...new Set([...list, ...extra])]
    return {
      sortBy: sort.value,
      sectionBy: sectionBy.value === 'none' ? undefined : sectionBy.value,
      search: parsedSearch.value.text,
      searchIn: state.searchIn,
      folder: fromTokens.folder || state.folder,
      recursive: state.recursive,
      baseModels: union(state.baseModels, fromTokens.baseModels),
      tags: union(state.tags, fromTokens.tags),
      excludeTags: fromTokens.excludeTags,
      tagLogic: state.tagLogic,
      modelTypes: union(state.modelTypes, fromTokens.modelTypes),
      creditRequired: state.creditRequired,
      allowSelling: state.allowSelling,
      favoritesOnly: state.favoritesOnly || fromTokens.favoritesOnly,
      updateAvailableOnly: state.updatesOnly || fromTokens.updatesOnly,
      firstLetter: state.letter,
      civitaiModelId: state.localVersions?.modelId ?? null,
      health: union(state.health, fromTokens.health) as HealthFlag[],
      sizeMin: fromTokens.sizeMin,
      sizeMax: fromTokens.sizeMax,
      usedMin: fromTokens.usedMin,
      usedMax: fromTokens.usedMax,
    }
  }

  const licenceChip = (key: 'creditRequired' | 'allowSelling', yes: string, no: string) =>
    state[key] === null ? [] : [{ key, label: state[key] ? yes : no, remove: () => (state[key] = null) }]

  /** The search text without its free words (removing the "Search:" chip keeps the tokens). */
  const tokensOnly = () => parsedSearch.value.tokens.map((token) => state.search.slice(token.start, token.end)).join(' ')

  const chips = computed<FilterChip[]>(() => [
    ...(parsedSearch.value.text
      ? [{ key: 'search', label: t('library.searchChip', { query: parsedSearch.value.text }), remove: () => (state.search = tokensOnly()) }]
      : []),
    ...parsedSearch.value.tokens.map((token) => ({
      key: `token:${token.start}`,
      label: formatToken(token.key, token.value, token.negated),
      remove: () => (state.search = removeSearchToken(state.search, token)),
    })),
    // Always shown, so a folder filter stays visible while the folder panel is hidden.
    ...(state.folder
      ? [{ key: 'folder', label: t('library.folderChip', { name: state.folder }), remove: () => (state.folder = '') }]
      : []),
    ...(state.folder && !state.recursive
      ? [{ key: 'recursive', label: t('filters.chip.noSubfolders'), remove: () => (state.recursive = true) }]
      : []),
    ...(state.localVersions
      ? [{ key: 'versions', label: t('filters.chip.localVersions', { name: state.localVersions.name }), remove: () => (state.localVersions = null) }]
      : []),
    ...(state.letter ? [{ key: 'letter', label: t('filters.chip.letter', { letter: state.letter }), remove: () => (state.letter = '') }] : []),
    ...state.baseModels.map((value) => ({ key: `base:${value}`, label: value, remove: () => toggle('baseModels', value) })),
    ...state.tags.map((value) => ({ key: `tag:${value}`, label: `#${value}`, remove: () => toggle('tags', value) })),
    ...(state.tagLogic === 'all' && state.tags.length > 1
      ? [{ key: 'taglogic', label: t('filters.chip.allTags'), remove: () => (state.tagLogic = 'any') }]
      : []),
    ...state.modelTypes.map((value) => ({ key: `type:${value}`, label: value, remove: () => toggle('modelTypes', value) })),
    ...licenceChip('creditRequired', t('filters.chip.creditRequired'), t('filters.chip.noCredit')),
    ...licenceChip('allowSelling', t('filters.chip.sellingAllowed'), t('filters.chip.noSelling')),
    ...(state.favoritesOnly ? [{ key: 'fav', label: t('library.favoritesOnly'), remove: () => (state.favoritesOnly = false) }] : []),
    ...(state.updatesOnly ? [{ key: 'upd', label: t('library.updatesOnly'), remove: () => (state.updatesOnly = false) }] : []),
    ...state.health.map((flag) => ({ key: `health:${flag}`, label: t(`filters.health.${flag}` as MessageKey), remove: () => toggleHealth(flag) })),
  ])

  /** Number of filters inside the Filters flyout (search, folder and letter excluded). */
  const panelCount = computed(
    () =>
      state.baseModels.length +
      state.tags.length +
      state.modelTypes.length +
      (state.creditRequired === null ? 0 : 1) +
      (state.allowSelling === null ? 0 : 1) +
      (state.favoritesOnly ? 1 : 0) +
      (state.updatesOnly ? 1 : 0) +
      state.health.length,
  )

  /** Stable key that changes whenever the result set must be reloaded. */
  const signature = computed(() =>
    JSON.stringify([
      sort.value,
      sectionBy.value,
      state.search,
      // Token values resolved against the loaded base models / types / folders (`sdxl` -> `SDXL`).
      tokens.value,
      // The search fields and "include subfolders" only matter while there is a search / a folder.
      state.search ? state.searchIn : null,
      state.folder,
      state.folder ? state.recursive : null,
      state.letter,
      state.localVersions?.modelId ?? null,
      presetFilters(),
    ]),
  )

  // --- Saved views (`lm-ui.views.<prefix>`) ---
  const views = ref<SavedView[]>(readViews(config.prefix))

  function writeViews(next: SavedView[]): void {
    views.value = next
    writeStorage(viewsKey(config.prefix), JSON.stringify(next))
    window.dispatchEvent(new Event(UI_STATE_CHANGED))
  }

  /** Another browser's copy arrived (appearance sync): take over the options and views it wrote to storage. */
  useEventListener(window, UI_STATE_APPLIED, () => {
    const next = readStored()
    if (typeof next.sort === 'string' && config.sortOptions.some((option) => option.value === next.sort)) sort.value = next.sort
    if (typeof next.cardSize === 'number') cardSize.value = clampCardSize(next.cardSize)
    if (isViewMode(next.view)) view.value = next.view
    if (typeof next.quickRow === 'boolean') quickRow.value = next.quickRow
    shape.value = oneOf(CARD_SHAPES, next.shape, shape.value)
    fit.value = oneOf(CARD_FITS, next.fit, fit.value)
    sectionBy.value = oneOf(SECTION_BYS, next.sectionBy, sectionBy.value)
    if (next.show) show.value = readCardShow(next.show)
    if (next.searchIn) state.searchIn = readSearchIn(next.searchIn)
    if (typeof next.recursive === 'boolean') state.recursive = next.recursive
    views.value = readViews(config.prefix)
  })

  /** Saves the current filters, folder, search, sort and layout under `name` (replacing a view of the same name). */
  function saveView(name: string): void {
    const clean = name.trim()
    if (!clean) return
    const saved: SavedView = { name: clean, filters: presetFilters(), folder: state.folder, search: state.search, sort: sort.value, view: view.value }
    writeViews([...views.value.filter((entry) => entry.name !== clean), saved])
  }

  /** Shows a saved view; a sort this library no longer offers is ignored. */
  function applyView(saved: SavedView): void {
    applyFilters(saved.filters)
    state.folder = saved.folder
    state.search = saved.search
    if (saved.sort && config.sortOptions.some((option) => option.value === saved.sort)) sort.value = saved.sort
    if (saved.view) view.value = saved.view
  }

  /** Removes the view and returns it (for Undo). */
  function deleteView(name: string): SavedView | undefined {
    const removed = views.value.find((entry) => entry.name === name)
    writeViews(views.value.filter((entry) => entry.name !== name))
    return removed
  }

  /** Puts a deleted view back (Undo), replacing one saved under the same name meanwhile. */
  function restoreView(saved: SavedView): void {
    writeViews([...views.value.filter((entry) => entry.name !== saved.name), saved])
  }

  return {
    sort,
    cardSize,
    view,
    quickRow,
    shape,
    fit,
    sectionBy,
    show,
    state,
    tokenValues,
    toggle,
    include,
    clearList,
    toggleHealth,
    clear,
    clearPanel,
    showLocalVersions,
    restore,
    browseFilters,
    modelQuery,
    chips,
    panelCount,
    signature,
    views,
    saveView,
    applyView,
    deleteView,
    restoreView,
  }
}
