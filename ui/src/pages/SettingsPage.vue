<script setup lang="ts">
/**
 * Settings: every settings section, driven by
 * config/settingsSchema.ts and grouped into tabs and cards by
 * config/settingsTabs.ts (presentation only; the model, validation and save
 * flow are useSettingsForm / utils/settingsModel.ts).
 *
 * - Tabs: WAI-ARIA tab list, the active tab is in the URL
 *   (/settings/<tab>, reload-safe, deep-linkable) and remembered in
 *   localStorage; legacy `#set-<section>` / `#field-<key>` links still work.
 * - Search: one box searches every tab; results are grouped by tab, tabs show
 *   their number of matches, picking a result opens its tab and highlights it.
 * - Changes: per-tab unsaved counts, a sticky save bar (N unsaved changes,
 *   Discard, Save) that only appears with unsaved edits, per-field "Reset"
 *   when a value differs from its default and "Reset tab to defaults…" with
 *   a confirm that lists what changes. Nothing is stored before Save.
 * - Unsaved-changes guard on route leave and tab close. Ctrl+S saves; Enter in a field never does.
 * - Discard offers Undo; a saved setting that needs a restart keeps a notice until the server restarted.
 */
import { computed, nextTick, onMounted, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useEventListener, useLocalStorage, useMediaQuery, useTimeoutFn } from '@vueuse/core'
import AppIcon from '@/components/AppIcon.vue'
import PageShell from '@/components/PageShell.vue'
import ThemeOptions from '@/components/ThemeOptions.vue'
import AboutPanel from '@/components/settings/AboutPanel.vue'
import BackupsPanel from '@/components/settings/BackupsPanel.vue'
import ExampleImagesPanel from '@/components/settings/ExampleImagesPanel.vue'
import McpServerPanel from '@/components/settings/McpServerPanel.vue'
import MetadataArchivePanel from '@/components/settings/MetadataArchivePanel.vue'
import PriorityTagsHelp from '@/components/settings/PriorityTagsHelp.vue'
import SettingsField from '@/components/settings/SettingsField.vue'
import SidecarStoragePanel from '@/components/settings/SidecarStoragePanel.vue'
import TemplatesPanel from '@/components/settings/TemplatesPanel.vue'
import SettingsTabList from '@/components/settings/SettingsTabList.vue'
import { createModelApi } from '@/api/endpoints'
import { systemApi } from '@/api/maintenance'
import { ALL_FIELDS, LLM_PRESETS, SETTINGS_SECTIONS } from '@/config/settingsSchema'
import { DEFAULT_SETTINGS_TAB, SETTINGS_TAB_STORAGE_KEY, SETTINGS_TABS, TEMPLATE_TYPES, type TemplateType } from '@/config/settingsTabs'
import { SHORTCUTS } from '@/config/shortcuts'
import { useConfirm, useToasts, copyText } from '@/composables/useFeedback'
import { useLlmModels } from '@/composables/useLlmModels'
import { confirmLeave, useSettingsForm } from '@/composables/useSettingsForm'
import { useRefreshHandler } from '@/composables/useRefresh'
import { useTheme } from '@/composables/useTheme'
import { useTrashDialog } from '@/composables/useTrashDialog'
import { isVisible, samePath, splitList, type DraftValue, type FieldDef } from '@/utils/settingsModel'
import {
  applyReset,
  buildTabs,
  cardDomId,
  fieldDomId,
  resolveSettingsLocation,
  searchSettings,
  settingsTabPath,
  tabChangeCounts,
  tabResetPlan,
  type ResolvedCard,
  type ResolvedTab,
  type SearchHit,
} from '@/utils/settingsTabs'
import { splitHighlight, type HighlightPart } from '@/utils/suggest'
import { t } from '@/i18n'

const toasts = useToasts()
const { confirm } = useConfirm()
const route = useRoute()
const router = useRouter()
const { userThemesDir } = useTheme()
const form = useSettingsForm(ALL_FIELDS)
const { server, draft, errors, changed, dirty, loadError, saveError, saving, showErrors } = form
const tabs = buildTabs(SETTINGS_TABS, ALL_FIELDS)
const phone = useMediaQuery('(max-width: 720px)')
const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
const storedTab = useLocalStorage<string>(SETTINGS_TAB_STORAGE_KEY, DEFAULT_SETTINGS_TAB, { writeDefaults: false, onError: () => undefined })

const query = ref('')
const roots = shallowRef<Record<string, string[]>>({})
const llmModels = useLlmModels(draft, changed)
const trashDialog = useTrashDialog()
const shell = ref<InstanceType<typeof PageShell> | null>(null)
const scroller = computed(() => shell.value?.scroller ?? null)
const searchInput = ref<HTMLInputElement | null>(null)
const highlight = ref<string | null>(null)
const { start: clearHighlightLater } = useTimeoutFn(() => (highlight.value = null), 2200, { immediate: false })

// --------------------------------------------------------------------------- tabs and URL

const routeTab = computed(() => (typeof route.params.tab === 'string' ? route.params.tab : ''))
const activeId = computed(() => resolveSettingsLocation(tabs, SETTINGS_SECTIONS, { param: routeTab.value, stored: storedTab.value }).tab)
const activeTab = computed(() => tabs.find((tab) => tab.id === activeId.value)!)
const scrollByTab = new Map<string, number>()
/** Set while reveal() switches tabs: it scrolls to its own target, so the tab watcher must not restore. */
let revealing = false

function selectTab(id: string): void {
  if (query.value) query.value = ''
  if (id === activeId.value && routeTab.value === id) return
  if (scroller.value) scrollByTab.set(activeId.value, scroller.value.scrollTop)
  void router.replace({ path: settingsTabPath(id) })
}

// Remember the tab, restore its scroll position (top for a tab not seen yet), canonicalise the URL.
watch(
  activeId,
  async (id, previous) => {
    storedTab.value = id
    if (previous === undefined || revealing) return
    await nextTick()
    if (scroller.value) scroller.value.scrollTop = scrollByTab.get(id) ?? 0
  },
  { immediate: true },
)
watch(routeTab, (param) => {
  // Only while this page is the current route (the route also changes when leaving it).
  if (route.name === 'settings' && param !== activeId.value) void router.replace({ path: settingsTabPath(activeId.value) })
})

// --------------------------------------------------------------------------- fields

const changedSet = computed(() => new Set(changed.value))
const changeCounts = computed(() => tabChangeCounts(tabs, changed.value))
const visibleFields = (card: ResolvedCard): FieldDef[] => (draft.value ? card.fields.filter((field) => isVisible(field, draft.value!)) : [])

function update(field: FieldDef, value: DraftValue): void {
  if (!draft.value) return
  draft.value = { ...draft.value, [field.key]: value }
}

/** "Add folder…" of a root field: the folder joins the extra folders of that model type and becomes the default root. */
function addRoot(field: FieldDef, chosen: string): void {
  if (!draft.value || !field.extraKey) return
  // The roots the manager reports use forward slashes; the same spelling keeps the choice selected after Save.
  const path = chosen.replace(/\\/g, '/')
  const known = rootOptionsFor(field).find((root) => samePath(root, path))
  const extra = splitList(String(draft.value[field.extraKey] ?? ''))
  const listed = known ?? extra.find((root) => samePath(root, path))
  draft.value = { ...draft.value, [field.key]: listed ?? path, ...(listed ? {} : { [field.extraKey]: [...extra, path].join('\n') }) }
}

function errorOf(field: FieldDef) {
  const error = errors.value[field.key]
  // Errors show while typing for changed fields, and for all fields after a save attempt.
  return error && (showErrors.value || changedSet.value.has(field.key)) ? error : null
}

/** The model type shown in "Where files go"; a search hit or deep link to one of its fields switches it. */
const templateType = ref<TemplateType>('lora')

function showTemplateType(key: string): void {
  const type = /^(?:download_path_templates|download_filename_templates|priority_tags)\.(\w+)$/.exec(key)?.[1]
  if (type && (TEMPLATE_TYPES as readonly string[]).includes(type)) templateType.value = type as TemplateType
}

/** Props of one SettingsField row (shared by the plain card list and the templates panel). */
function fieldProps(field: FieldDef, card?: ResolvedCard) {
  return {
    hideChip: card?.badge === 'restart',
    field,
    value: draft.value![field.key],
    error: errorOf(field),
    changed: changedSet.value.has(field.key),
    highlighted: highlight.value === field.key,
    rootOptions: rootOptionsFor(field),
    extraRoots: field.extraKey ? splitList(String(draft.value![field.extraKey] ?? '')) : undefined,
    configured: field.secretFlag ? !!server.value?.[field.secretFlag] : false,
    suggestions: suggestionsFor(field),
    placeholder: placeholderFor(field),
  }
}

/** Placeholders that show what an empty value means right now. */
function placeholderFor(field: FieldDef): string | undefined {
  if (field.key === 'llm_api_base') return LLM_PRESETS[String(draft.value?.llm_provider ?? '')] ?? 'https://'
  if (field.key === 'recipes_path' && roots.value.loras?.[0]) return `${roots.value.loras[0].replace(/[\\/]+$/, '')}/recipes`
  return undefined
}

const CARD_BADGES = {
  immediate: { label: 'setCard.badge.immediate', tone: '' },
  restart: { label: 'set.restartBadge', tone: 'lm-badge--warning' },
  experimental: { label: 'setCard.badge.experimental', tone: 'lm-badge--accent' },
} as const

function rootOptionsFor(field: FieldDef): string[] {
  return field.rootsSource ? (roots.value[field.rootsSource] ?? []) : []
}

function suggestionsFor(field: FieldDef): string[] | undefined {
  if (field.key === 'llm_model') return llmModels.list.value
  if (field.key === 'llm_api_base') return Object.values(LLM_PRESETS)
  return undefined
}

function loadRoots(): void {
  const set = (key: string, list: string[]) => (roots.value = { ...roots.value, [key]: list })
  createModelApi('loras').roots().then((list) => set('loras', list)).catch(() => undefined)
  createModelApi('embeddings').roots().then((list) => set('embeddings', list)).catch(() => undefined)
  systemApi.checkpointRoots().then((list) => set('checkpoints', list)).catch(() => undefined)
  systemApi.unetRoots().then((list) => set('unet', list)).catch(() => undefined)
  systemApi
    .otherRootsBySubtype()
    .then((map) => {
      for (const [sub, list] of Object.entries(map)) set(`other:${sub}`, list)
    })
    .catch(() => undefined)
}

async function copyThemesDir(): Promise<void> {
  toasts.push((await copyText(userThemesDir.value)) ? t('examples.pathCopied') : t('examples.pathIs', { path: userThemesDir.value }))
}

async function openSettingsFolder(): Promise<void> {
  try {
    const result = await systemApi.openSettingsFolder()
    if (result.mode === 'clipboard' && result.path) {
      const ok = await copyText(result.path)
      toasts.push(ok ? t('examples.pathCopied') : t('examples.pathIs', { path: result.path }))
    } else toasts.brief(t('examples.folderOpened'))
  } catch (err) {
    toasts.error(t('examples.openFailed', { error: (err as Error).message }))
  }
}

// --------------------------------------------------------------------------- search

const searching = computed(() => query.value.trim().length > 0)
const search = computed(() => searchSettings(tabs, query.value, { draft: draft.value }))
const firstResult = ref<HTMLButtonElement[]>([])

function hitKey(hit: SearchHit): string {
  return hit.field ? hit.field.key : `card:${hit.cardId}`
}

/** Opens the tab of a field or card, scrolls it into view, focuses its control and highlights it briefly. */
async function reveal(tabId: string, target: { fieldKey?: string | null; cardId?: string | null }): Promise<void> {
  query.value = ''
  if (tabId !== activeId.value) {
    if (scroller.value) scrollByTab.set(activeId.value, scroller.value.scrollTop)
    revealing = true
    try {
      await router.replace({ path: settingsTabPath(tabId) })
      await nextTick()
    } finally {
      revealing = false
    }
  }
  if (target.fieldKey) showTemplateType(target.fieldKey)
  await nextTick()
  const element = target.fieldKey ? document.getElementById(`${fieldDomId(target.fieldKey)}-row`) : target.cardId ? document.getElementById(cardDomId(target.cardId)) : null
  if (!element) return
  element.scrollIntoView({ block: target.fieldKey ? 'center' : 'start', behavior: reducedMotion.value ? 'auto' : 'smooth' })
  const focusable = target.fieldKey ? element.querySelector<HTMLElement>('input, select, textarea, button') : element.querySelector<HTMLElement>('h3')
  focusable?.focus({ preventScroll: true })
  highlight.value = target.fieldKey ?? `card:${target.cardId}`
  clearHighlightLater()
}

/** Each word of the query marked in a result text. */
function markWords(text: string): HighlightPart[] {
  let parts: HighlightPart[] = [{ text, match: false }]
  for (const word of query.value.trim().split(/\s+/).filter(Boolean)) parts = parts.flatMap((part) => (part.match ? [part] : splitHighlight(part.text, word)))
  return parts
}

/** A hidden field opens the field that shows it. */
function openHit(hit: SearchHit): void {
  void reveal(hit.tabId, { fieldKey: (hit.hiddenBy ?? hit.field)?.key ?? null, cardId: hit.cardId })
}

/** The tab of the phone select with its unsaved and search counts. */
function tabOptionLabel(tab: ResolvedTab): string {
  const extra = [changeCounts.value[tab.id] ? t('set.tabChanges', { count: changeCounts.value[tab.id] }) : '', searching.value && search.value.counts[tab.id] ? t('set.tabMatches', { count: search.value.counts[tab.id] }) : '']
  return [t(tab.title), ...extra.filter(Boolean)].join(' · ')
}

function onSearchKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && query.value) {
    event.preventDefault()
    query.value = ''
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const first = search.value.groups[0]?.hits[0]
    if (first) openHit(first)
  } else if (event.key === 'ArrowDown' && firstResult.value[0]) {
    event.preventDefault()
    firstResult.value[0].focus()
  }
}

// --------------------------------------------------------------------------- reset, save

const resetPlan = computed(() => (draft.value ? tabResetPlan(activeTab.value, draft.value) : []))
const tabHasDefaults = computed(() => activeTab.value.cards.some((card) => card.fields.some((field) => field.default !== undefined && field.type !== 'secret')))

async function resetTab(): Promise<void> {
  const plan = resetPlan.value
  if (!draft.value || !plan.length) return
  const lines = plan.map((item) => `• ${item.label}: ${item.from} → ${item.to}`)
  const ok = await confirm({
    title: t('set.resetTabTitle', { tab: t(activeTab.value.title) }),
    message: `${t('set.resetTabIntro')}\n${lines.join('\n')}`,
    confirmLabel: t('set.resetTabConfirm', { count: plan.length }),
  })
  if (!ok || !draft.value) return
  draft.value = applyReset(draft.value, plan, ALL_FIELDS)
  toasts.push(t('set.resetTabDone', { count: plan.length }))
}

/** Restart-effect settings saved while this server process ran; cleared once the server reports another start. */
const pendingRestart = useLocalStorage<{ started: number; keys: string[] }>('lm-ui.settings.pendingRestart', { started: 0, keys: [] }, { onError: () => undefined })
const serverStarted = computed(() => Number(server.value?.server_started ?? 0))
const restartLabels = computed(() =>
  pendingRestart.value.keys.length && pendingRestart.value.started === serverStarted.value ? pendingRestart.value.keys.map((key) => ALL_FIELDS.find((f) => f.key === key)).filter(Boolean).map((f) => t(f!.label)) : [],
)
watch(serverStarted, (started) => {
  if (started && pendingRestart.value.keys.length && pendingRestart.value.started !== started) pendingRestart.value = { started: 0, keys: [] }
})

async function save(): Promise<void> {
  const restartKeys = changed.value.filter((key) => ALL_FIELDS.find((f) => f.key === key)?.effect === 'restart')
  const started = serverStarted.value
  if (await form.save()) {
    // A saved extra folder or model type changes what the root fields offer.
    loadRoots()
    if (restartKeys.length && started) {
      const keys = pendingRestart.value.started === started ? pendingRestart.value.keys : []
      pendingRestart.value = { started, keys: [...new Set([...keys, ...restartKeys])] }
    }
  }
  if (saveError.value) await nextTick(() => document.getElementById('settings-save-error')?.focus())
  else if (showErrors.value && Object.keys(errors.value).length) {
    // Validation failed: open the tab of the first invalid field.
    const key = Object.keys(errors.value)[0]
    const tab = tabs.find((x) => x.cards.some((c) => c.fields.some((f) => f.key === key)))
    if (tab) await reveal(tab.id, { fieldKey: key })
  }
}

/** Discards every unsaved edit; the toast offers Undo (puts the edits back as unsaved changes). */
function discard(): void {
  const before = draft.value
  const count = changed.value.length
  form.discard()
  if (before && count) toasts.push(t('set.discarded', { count }), 'info', { action: { label: t('actions.undo'), run: () => (draft.value = before) } })
}

useEventListener(window, 'keydown', (event: KeyboardEvent) => {
  if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== 's') return
  event.preventDefault()
  if (dirty.value && !saving.value) void save()
})

const unsavedLabel = computed(() => (changed.value.length === 1 ? t('set.unsavedOne') : t('set.unsavedCount', { count: changed.value.length })))
const showBar = computed(() => dirty.value || saving.value || !!saveError.value)

onBeforeRouteLeave(() => confirmLeave(dirty.value))
useEventListener(window, 'beforeunload', (event: BeforeUnloadEvent) => {
  if (!dirty.value) return
  event.preventDefault()
  event.returnValue = ''
})

async function load(): Promise<void> {
  if (!(await form.load())) return
  // Deep link (#field-<key>, #card-<id>, legacy #set-<section>): open its tab and show it.
  const target = resolveSettingsLocation(tabs, SETTINGS_SECTIONS, { param: routeTab.value, hash: route.hash, stored: storedTab.value })
  if (target.fieldKey || target.cardId) await reveal(target.tab, target)
}

// A deep link while the page is already open (command palette): show its target too.
watch(
  () => route.hash,
  (hash) => {
    if (!hash || !draft.value) return
    const target = resolveSettingsLocation(tabs, SETTINGS_SECTIONS, { param: routeTab.value, hash, stored: storedTab.value })
    if (target.fieldKey || target.cardId) void reveal(target.tab, target)
  },
)

onMounted(() => {
  loadRoots()
  // Canonical URL right away (/settings -> /settings/<tab>), keeping a deep-link hash for load().
  const target = resolveSettingsLocation(tabs, SETTINGS_SECTIONS, { param: routeTab.value, hash: route.hash, stored: storedTab.value })
  if (routeTab.value !== target.tab) void router.replace({ path: settingsTabPath(target.tab), hash: route.hash })
  void load()
})

// Refresh: re-read the stored settings (changed elsewhere, e.g. in another tab) and the root lists;
// unsaved edits are kept on top. A failed read shows the existing load-error banner.
useRefreshHandler({
  run: async () => {
    if (saving.value) return
    loadRoots()
    await form.reloadKeeping(changed.value)
  },
})

const savedExamplePath = computed(() => String(server.value?.example_images_path ?? ''))
const savedOptimize = computed(() => server.value?.optimize_example_images !== false)
const savedArchiveUrl = computed(() => String(server.value?.metadata_archive_url ?? ''))
</script>

<template>
  <PageShell ref="shell" :title="t('settings.title')">
      <template #description>
        <!-- On a phone the card badges say it; the header stays short. -->
        <span class="phone:hidden">{{ t('settings.intro') }}</span>
      </template>
      <template #actions>
        <div class="relative w-[18.75rem] phone:w-auto phone:min-w-0 phone:flex-1">
          <label class="sr-only" for="settings-filter">{{ t('set.searchShortcut') }}</label>
          <AppIcon name="search" :size="16" class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
          <input
            id="settings-filter"
            ref="searchInput"
            v-model="query"
            class="lm-input pr-[2.5rem] pl-[calc(var(--lm-space-3)*2+16px)] [&::-webkit-search-cancel-button]:appearance-none"
            type="search"
            autocomplete="off"
            :placeholder="t('set.search')"
            aria-controls="settings-search-results"
            @keydown="onSearchKey"
          />
          <button v-if="query" type="button" class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm absolute top-1/2 right-1 -translate-y-1/2 text-muted" :aria-label="t('set.searchClear')" :title="t('set.searchClear')" @click="query = ''; searchInput?.focus()">
            <AppIcon name="close" :size="14" />
          </button>
        </div>
      </template>

      <div class="grid flex-1 grid-cols-[15rem_minmax(0,1fr)] content-start items-start gap-6 phone:grid-cols-1 phone:gap-4">
        <!-- Tabs: sticky vertical list; a select on a phone -->
        <div class="sticky top-0 z-10 self-start hairline-r border-border bg-page pr-3 phone:-mx-4 phone:border-r-0 phone:px-4 phone:py-2 phone:hairline-b">
          <template v-if="phone">
            <label class="sr-only" for="settings-tab-select">{{ t('set.tabs') }}</label>
            <select id="settings-tab-select" class="lm-select min-h-touch" :value="activeId" data-testid="settings-tab-select" @change="selectTab(($event.target as HTMLSelectElement).value)">
              <option v-for="tab in tabs" :key="tab.id" :value="tab.id">{{ tabOptionLabel(tab) }}</option>
            </select>
          </template>
          <SettingsTabList v-else :tabs="tabs" :active="activeId" :changes="changeCounts" :matches="searching ? search.counts : null" @select="selectTab" />
        </div>

        <div class="flex min-w-0 flex-col gap-4">
          <!-- Load error: banner with retry (also when a re-read after saving failed) -->
          <div v-if="loadError" class="flex flex-wrap items-center gap-3 rounded-md hairline border-danger bg-danger-soft px-4 py-3 text-sm" role="alert">
            <AppIcon name="alert" :size="18" class="flex-none text-danger" />
            <p class="min-w-0 flex-1 text-fg">{{ t('set.loadFailed', { error: loadError }) }}</p>
            <button type="button" class="lm-btn lm-btn--sm" @click="load()"><AppIcon name="refresh" :size="14" />{{ t('common.retry') }}</button>
          </div>

          <!-- Saved settings that wait for a restart (until the server reports a new start) -->
          <div v-if="restartLabels.length" class="flex flex-wrap items-center gap-3 rounded-md hairline border-warning bg-warning-soft px-4 py-3 text-sm" role="status" data-testid="restart-notice">
            <AppIcon name="alert" :size="18" class="flex-none text-warning" />
            <p class="min-w-0 flex-1 text-fg">{{ t('set.restartPending', { settings: restartLabels.join(', ') }) }}</p>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm" @click="pendingRestart = { started: 0, keys: [] }">{{ t('set.restartDismiss') }}</button>
          </div>

          <!-- Search results across all tabs -->
          <section v-if="searching" id="settings-search-results" class="flex flex-col gap-4" aria-live="polite" :aria-label="t('set.searchResults', { count: search.total, query: query.trim() })">
            <p v-if="search.total" class="text-sm text-muted">{{ t('set.searchResults', { count: search.total, query: query.trim() }) }}</p>
            <div v-if="!search.total" class="lm-panel flex flex-col items-center gap-2 px-6 py-10 text-center">
              <AppIcon name="search" :size="28" class="text-muted" />
              <p class="font-medium">{{ t('set.searchEmptyTitle', { query: query.trim() }) }}</p>
              <p class="max-w-[48ch] text-sm text-muted">{{ t('set.searchEmptyHint') }}</p>
              <button type="button" class="lm-btn lm-btn--sm mt-2" @click="query = ''; searchInput?.focus()">{{ t('set.searchClear') }}</button>
            </div>
            <section v-for="group in search.groups" :key="group.tab.id" class="lm-panel overflow-hidden" :aria-labelledby="`search-group-${group.tab.id}`">
              <h2 :id="`search-group-${group.tab.id}`" class="flex items-center gap-2 hairline-b border-border bg-sunken px-4 py-2 text-sm">
                <AppIcon :name="group.tab.icon" :size="16" class="text-muted" />{{ t(group.tab.title) }}
                <span class="lm-badge">{{ group.hits.length }}</span>
              </h2>
              <ul class="divide-y divide-border">
                <li v-for="hit in group.hits" :key="hitKey(hit)">
                  <button ref="firstResult" type="button" class="lm-row flex w-full cursor-pointer flex-col items-start gap-[2px] rounded-none px-4 py-3 text-left" @click="openHit(hit)">
                    <span class="text-sm font-medium text-fg"><template v-for="(part, i) in markWords(hit.field ? t(hit.field.label) : t(hit.cardTitle))" :key="i"><mark v-if="part.match" class="bg-transparent font-bold text-accent">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
                    <span class="text-xs text-muted">{{ t(group.tab.title) }} › {{ t(hit.cardTitle) }}</span>
                    <span v-if="hit.hiddenBy" class="flex items-center gap-1 text-xs text-muted" data-testid="search-hidden-by"><AppIcon name="eye" :size="12" class="flex-none" />{{ t('set.searchHiddenBy', { field: t(hit.hiddenBy.label) }) }}</span>
                    <span v-if="hit.field?.hint" class="line-clamp-1 text-xs text-muted"><template v-for="(part, i) in markWords(t(hit.field.hint))" :key="i"><mark v-if="part.match" class="bg-transparent font-bold text-accent">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></span>
                  </button>
                </li>
              </ul>
            </section>
          </section>

          <!-- Loading skeleton -->
          <div v-else-if="!draft && !loadError" class="flex flex-col gap-4" role="status" aria-busy="true">
            <span class="sr-only">{{ t('set.loadingSettings') }}</span>
            <div v-for="n in 2" :key="n" class="lm-panel flex flex-col gap-4 p-5" aria-hidden="true">
              <div class="lm-skeleton h-[18px] w-[11.25rem] rounded-sm"></div>
              <div v-for="row in 3" :key="row" class="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-6 tablet:grid-cols-1">
                <div class="lm-skeleton h-[14px] w-3/4 rounded-sm"></div>
                <div class="lm-skeleton h-control rounded-sm"></div>
              </div>
            </div>
          </div>

          <!-- The active tab -->
          <!-- Not a <form>: a browser submits a form with one text field on Enter, which saved without asking. Ctrl+S saves. -->
          <div
            v-else-if="draft"
            :id="`settings-panel-${activeTab.id}`"
            :role="phone ? 'region' : 'tabpanel'"
            :aria-labelledby="phone ? `settings-panel-${activeTab.id}-title` : `settings-tab-${activeTab.id}`"
            class="flex flex-col gap-6"
          >
            <div>
              <h2 :id="`settings-panel-${activeTab.id}-title`" class="text-xl">{{ t(activeTab.title) }}</h2>
              <p class="mt-1 text-sm text-muted">{{ t(activeTab.description) }}</p>
            </div>

            <section
              v-for="card in activeTab.cards"
              :id="cardDomId(card.id)"
              :key="card.id"
              class="scroll-mt-8 phone:scroll-mt-[calc(var(--lm-touch-target)+var(--lm-space-8)*2)] overflow-hidden rounded-md hairline border-border-strong transition-colors duration-(--lm-motion-normal)"
              :class="[card.tone === 'danger' ? 'border-l-[3px] border-l-danger' : '', highlight === `card:${card.id}` ? 'bg-accent-soft' : 'bg-surface']"
              :aria-labelledby="`${cardDomId(card.id)}-title`"
            >
              <header class="flex items-start gap-3 px-4 py-3">
                <AppIcon v-if="card.tone === 'danger'" name="alert" :size="18" class="mt-[2px] flex-none text-danger" />
                <div class="min-w-0">
                  <h3 :id="`${cardDomId(card.id)}-title`" class="flex flex-wrap items-center gap-x-2 gap-y-1 text-md outline-none" tabindex="-1">
                    {{ t(card.title) }}
                    <span v-if="card.badge" class="lm-badge font-normal" :class="CARD_BADGES[card.badge].tone" data-testid="card-badge">{{ t(CARD_BADGES[card.badge].label) }}</span>
                  </h3>
                  <p v-if="card.description" class="mt-1 text-sm text-muted">{{ t(card.description) }}</p>
                </div>
              </header>

              <TemplatesPanel v-if="card.layout === 'templates'" v-model:type="templateType" :fields="card.fields" :draft="draft" :changed="changedSet" @update="update">
                <template #field="{ field }">
                  <SettingsField v-bind="fieldProps(field)" @update="update(field, $event)" @reset="form.resetField(field)">
                    <PriorityTagsHelp v-if="field.key.startsWith('priority_tags.')" />
                  </SettingsField>
                </template>
              </TemplatesPanel>

              <div v-else-if="visibleFields(card).length" class="divide-y divide-border hairline-t border-border">
                <SettingsField v-for="field in visibleFields(card)" :key="field.key" v-bind="fieldProps(field, card)" @update="update(field, $event)" @add-root="addRoot(field, $event)" @reset="form.resetField(field)">
                  <template v-if="field.key === 'llm_model'">
                    <p v-if="llmModels.error.value" class="flex items-center gap-1 text-xs text-warning" role="status" data-testid="llm-models-error">
                      <AppIcon name="alert" :size="12" class="flex-none" />{{ llmModels.error.value }}
                    </p>
                    <button
                      type="button"
                      class="lm-btn lm-btn--sm self-start"
                      data-testid="llm-load-models"
                      :disabled="llmModels.loading.value || !!llmModels.blockedReason.value"
                      @click="llmModels.load"
                    >
                      {{ t('set.loadModels') }}
                    </button>
                    <p v-if="llmModels.blockedReason.value" class="text-xs text-muted" data-testid="llm-blocked">{{ llmModels.blockedReason.value }}</p>
                    <p v-else-if="llmModels.list.value.length && !llmModels.error.value" class="flex items-center gap-1 text-xs text-muted" role="status" data-testid="llm-models-ok">
                      <AppIcon name="check" :size="12" class="flex-none text-success" />{{ t('set.loadModels.ok', { count: llmModels.list.value.length }) }}
                    </p>
                  </template>
                  <template v-if="field.key === 'trash_retention_days'">
                    <p class="text-xs text-muted" data-testid="trash-now">
                      {{ Number(draft[field.key]) > 0 ? t('set.trash_retention_days.on', { count: Number(draft[field.key]) }) : t('set.trash_retention_days.off') }}
                    </p>
                    <button type="button" class="lm-btn lm-btn--sm self-start" @click="trashDialog.open.value = true">
                      {{ t('trash.open') }}
                    </button>
                  </template>
                </SettingsField>
              </div>

              <div v-for="panel in card.panels" :key="panel" class="flex flex-col gap-3 hairline-t border-border" :class="panel === 'appearance' ? '' : 'px-4 py-3'">
                <template v-if="panel === 'appearance'">
                  <ThemeOptions rows />
                  <div class="grid grid-cols-[minmax(0,1fr)_minmax(0,22rem)] items-start gap-x-6 gap-y-2 hairline-t border-border px-4 py-3 tablet:grid-cols-1">
                    <div>
                      <p class="text-sm font-medium">{{ t('settings.userThemes') }}</p>
                      <p class="mt-1 text-xs text-muted">{{ t('settings.userThemesHint') }}</p>
                    </div>
                    <div class="flex min-w-0 items-center gap-2">
                      <code class="min-w-0 flex-1 font-mono text-xs wrap-anywhere" data-testid="themes-dir">{{ userThemesDir || t('set.settingsFileUnknown') }}</code>
                      <button v-if="userThemesDir" type="button" class="lm-btn lm-btn--sm flex-none" @click="copyThemesDir"><AppIcon name="copy" :size="14" />{{ t('common.copy') }}</button>
                    </div>
                  </div>
                </template>
                <template v-else-if="panel === 'settingsFile'">
                  <div class="flex flex-wrap items-center gap-3">
                    <div class="min-w-0 flex-1">
                      <p class="text-xs text-muted">{{ t('set.settingsFilePath') }}</p>
                      <p class="font-mono text-xs wrap-anywhere">{{ server?.settings_file ? String(server.settings_file) : t('set.settingsFileUnknown') }}</p>
                    </div>
                    <button type="button" class="lm-btn lm-btn--sm" @click="openSettingsFolder"><AppIcon name="folder" :size="14" />{{ t('set.openSettingsFolder') }}</button>
                  </div>
                </template>
                <template v-else-if="panel === 'diagnostics'">
                  <div class="grid grid-cols-2 gap-3 phone:grid-cols-1">
                    <RouterLink to="/doctor" class="lm-row flex items-start gap-3 rounded-md hairline border-border p-3 text-fg no-underline">
                      <AppIcon name="pulse" :size="18" class="mt-[2px] flex-none text-accent" />
                      <span class="flex flex-col gap-1"><span class="text-sm font-medium">{{ t('set.diag.doctor') }}</span><span class="text-xs text-muted">{{ t('set.diag.doctorHint') }}</span></span>
                    </RouterLink>
                    <RouterLink to="/stats" class="lm-row flex items-start gap-3 rounded-md hairline border-border p-3 text-fg no-underline">
                      <AppIcon name="chart" :size="18" class="mt-[2px] flex-none text-accent" />
                      <span class="flex flex-col gap-1"><span class="text-sm font-medium">{{ t('set.diag.stats') }}</span><span class="text-xs text-muted">{{ t('set.diag.statsHint') }}</span></span>
                    </RouterLink>
                  </div>
                </template>
                <ExampleImagesPanel v-else-if="panel === 'exampleImagesDownload'" :saved-path="savedExamplePath" :optimize="savedOptimize" />
                <MetadataArchivePanel v-else-if="panel === 'metadataArchive'" :saved-url="savedArchiveUrl" @changed="form.reloadKeeping(changed)" />
                <McpServerPanel v-else-if="panel === 'mcpServer'" :enabled="server?.mcp_enabled === true" :has-token="server?.mcp_token_hash_set === true" @changed="form.reloadKeeping(changed)" />
                <BackupsPanel v-else-if="panel === 'backups'" @restored="form.reloadKeeping([])" />
                <SidecarStoragePanel v-else-if="panel === 'sidecarStorage'" />
                <AboutPanel v-else-if="panel === 'about'" />
              </div>
            </section>

            <!-- Tab footer: reset this tab -->
            <div v-if="tabHasDefaults" class="flex flex-wrap items-center justify-end gap-3 pt-1">
              <p v-if="!resetPlan.length" class="text-xs text-muted">{{ t('set.resetTabNone') }}</p>
              <button v-if="resetPlan.length" type="button" class="lm-btn lm-btn--sm phone:min-h-touch" @click="resetTab">
                <AppIcon name="refresh" :size="14" />{{ t('set.resetTab') }}
              </button>
            </div>
          </div>
        </div>
      </div>

    <!-- Sticky save bar: only with unsaved changes; in the flow at the end, so it never hides the last field -->
    <template v-if="showBar && draft" #footer>
    <div class="sticky bottom-0 z-20 mt-auto animate-fade-in px-6 pb-4 phone:px-2 phone:pb-2">
      <div class="mx-auto flex max-w-page flex-wrap items-center gap-3 rounded-md hairline border-accent bg-elevated px-4 py-3 shadow-lg phone:gap-2 phone:px-3 phone:py-2" role="region" :aria-label="t('settings.unsaved')">
        <span class="size-[8px] flex-none rounded-pill bg-accent phone:hidden" aria-hidden="true"></span>
        <span class="mr-auto text-sm font-medium phone:text-xs" aria-live="polite">{{ saving ? t('set.saving') : dirty ? unsavedLabel : t('settings.noChanges') }}</span>
        <p v-if="saveError" id="settings-save-error" class="basis-full text-xs text-danger" role="alert" tabindex="-1">{{ saveError }}</p>
        <button type="button" class="lm-btn phone:min-h-touch" :disabled="!dirty || saving" @click="discard">{{ t('settings.reset') }}</button>
        <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" :disabled="!dirty || saving" :aria-busy="saving" :aria-keyshortcuts="SHORTCUTS.saveSettings.aria" :title="SHORTCUTS.saveSettings.keys[0]" @click="save">
          <span v-if="saving" class="size-[14px] animate-spinner rounded-pill border-2 border-on-accent border-t-transparent" aria-hidden="true"></span>{{ t('settings.saveAll') }}
        </button>
      </div>
    </div>
    </template>
  </PageShell>
</template>
