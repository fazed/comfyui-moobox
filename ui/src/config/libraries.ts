/** Per-model-type configuration for the generic library page. */

import type { LibraryPrefix, ModelItem, ModelPrefix, SettingsMap } from '@/api/types'
import type { MessageKey } from '@/i18n'

export interface SortOption {
  value: string
  label: MessageKey
}

export interface LibraryConfig {
  prefix: LibraryPrefix
  title: MessageKey
  defaultSort: string
  sortOptions: SortOption[]
  supportsUpdates: boolean
  /** Base-model chip row under the toolbar (0 disables it; N = chips before "More"). */
  quickBaseModels: number
  /** "Send to ComfyUI" / "Copy LoRA syntax" on cards and in the drawer. */
  sendToComfy: boolean
  /** Checkpoints, embeddings and Other models: "Send to ComfyUI" writes the file into a loader widget or prompt node (no strength, tray or syntax). */
  sendModel?: boolean
  /** Settings key that switches an opt-in library on (absent = always on); the page shows a LibraryGate while it is off. */
  feature?: 'enable_other_models' | 'enable_workflows' | 'enable_wildcards'
  /** "No folder" check of the gate: roots come grouped by sub-type (`other/roots_by_subtype`) instead of `<prefix>/roots`. */
  rootsBySubType?: boolean
  /** Key of this type in the `download_path_templates` / `download_filename_templates` maps; null = no template tools. */
  templates: 'lora' | 'checkpoint' | 'embedding' | null
  /** Download dialog, Organize and the shortcut on the page (the model types of `ModelPrefix`). */
  download: boolean
  /** ComfyUI workflow files: "Open in ComfyUI" / "Copy workflow" on cards, workflow menu entries and the drawer's Workflow section. */
  workflow?: boolean
  /** Wildcard packs: activation toggle on cards, Activate / Deactivate in the menus and the selection bar, the Wildcards drawer section. */
  wildcard?: boolean
  /** Plain `sub_type` text on cards and rows. */
  subTypeBadge: boolean
  /** A tab row above the toolbar: All plus one tab per sub-type enabled in `enabled_other_sub_types` (`?type=`). */
  subTypeTabs?: boolean
  /** Default root of the Move dialog from the settings (`item` is the first item being moved). */
  defaultRoot: (settings: SettingsMap | null, item?: ModelItem) => string
}

// Sort keys the backend's listing accepts.
// `random` is a seeded shuffle (seed "random" when none is given), stable across pages.
const COMMON_SORTS: SortOption[] = [
  { value: 'name:asc', label: 'library.sort.nameAsc' },
  { value: 'name:desc', label: 'library.sort.nameDesc' },
  { value: 'date:desc', label: 'library.sort.dateDesc' },
  { value: 'date:asc', label: 'library.sort.dateAsc' },
  { value: 'published:desc', label: 'library.sort.publishedDesc' },
  { value: 'published:asc', label: 'library.sort.publishedAsc' },
  { value: 'size:desc', label: 'library.sort.sizeDesc' },
  { value: 'size:asc', label: 'library.sort.sizeAsc' },
  { value: 'usage:desc', label: 'library.sort.usageDesc' },
  { value: 'usage:asc', label: 'library.sort.usageAsc' },
  { value: 'last_used:desc', label: 'library.sort.lastUsedDesc' },
  { value: 'last_used:asc', label: 'library.sort.lastUsedAsc' },
  { value: 'random', label: 'library.sort.random' },
]

// Only models that can be sent to ComfyUI record a last-sent time.
const SENT_SORTS: SortOption[] = [
  { value: 'last_sent:desc', label: 'library.sort.lastSentDesc' },
  { value: 'last_sent:asc', label: 'library.sort.lastSentAsc' },
]
const LORA_SORTS: SortOption[] = COMMON_SORTS.flatMap((option) => (option.value === 'random' ? [...SENT_SORTS, option] : [option]))

/** The Other models tabs in display order: the sub-type, the tab name and the title of its empty state. */
export const SUB_TYPE_TABS: { value: string; label: MessageKey; empty: MessageKey }[] = [
  { value: 'text_encoder', label: 'other.tab.text_encoder', empty: 'other.empty.text_encoder' },
  { value: 'vae', label: 'other.tab.vae', empty: 'other.empty.vae' },
  { value: 'upscaler', label: 'other.tab.upscaler', empty: 'other.empty.upscaler' },
  { value: 'clip_vision', label: 'other.tab.clip_vision', empty: 'other.empty.clip_vision' },
  { value: 'controlnet', label: 'other.tab.controlnet', empty: 'other.empty.controlnet' },
]

const modelRoot = (key: string) => (settings: SettingsMap | null) => String(settings?.[key] ?? '')

export const LIBRARIES: Record<LibraryPrefix, LibraryConfig> = {
  loras: {
    prefix: 'loras',
    templates: 'lora',
    download: true,
    subTypeBadge: false,
    defaultRoot: modelRoot('default_lora_root'),
    title: 'nav.loras',
    defaultSort: 'name:asc',
    sortOptions: LORA_SORTS,
    supportsUpdates: true,
    quickBaseModels: 8,
    sendToComfy: true,
  },
  checkpoints: {
    prefix: 'checkpoints',
    templates: 'checkpoint',
    download: true,
    subTypeBadge: false,
    defaultRoot: modelRoot('default_checkpoint_root'),
    title: 'nav.checkpoints',
    defaultSort: 'name:asc',
    sortOptions: COMMON_SORTS,
    supportsUpdates: true,
    quickBaseModels: 8,
    sendToComfy: false,
    sendModel: true,
  },
  embeddings: {
    prefix: 'embeddings',
    templates: 'embedding',
    download: true,
    subTypeBadge: false,
    defaultRoot: modelRoot('default_embedding_root'),
    title: 'nav.embeddings',
    defaultSort: 'name:asc',
    sortOptions: COMMON_SORTS,
    supportsUpdates: true,
    quickBaseModels: 8,
    sendToComfy: false,
    sendModel: true,
  },
  other: {
    prefix: 'other',
    title: 'nav.other',
    defaultSort: 'name:asc',
    sortOptions: COMMON_SORTS,
    supportsUpdates: false,
    quickBaseModels: 8,
    sendToComfy: false,
    sendModel: true,
    feature: 'enable_other_models',
    rootsBySubType: true,
    templates: null,
    download: false,
    subTypeBadge: true,
    subTypeTabs: true,
    defaultRoot: (settings, item) => {
      const roots = settings?.default_other_roots
      return roots && typeof roots === 'object' && item?.sub_type ? String((roots as Record<string, unknown>)[item.sub_type] ?? '') : ''
    },
  },
  workflows: {
    prefix: 'workflows',
    title: 'nav.workflows',
    defaultSort: 'name:asc',
    sortOptions: COMMON_SORTS,
    supportsUpdates: false,
    quickBaseModels: 0,
    sendToComfy: false,
    feature: 'enable_workflows',
    templates: null,
    download: false,
    workflow: true,
    subTypeBadge: false,
    defaultRoot: modelRoot('workflow_path'),
  },
  wildcards: {
    prefix: 'wildcards',
    title: 'nav.wildcards',
    defaultSort: 'name:asc',
    sortOptions: COMMON_SORTS,
    supportsUpdates: false,
    quickBaseModels: 0,
    sendToComfy: false,
    feature: 'enable_wildcards',
    templates: null,
    download: false,
    wildcard: true,
    subTypeBadge: false,
    defaultRoot: modelRoot('wildcard_path'),
  },
}

/** The three downloadable model types, in rail order. */
export const MODEL_PREFIXES: ModelPrefix[] = ['loras', 'checkpoints', 'embeddings']

/** Opt-in libraries are on when their settings key is true. */
export function isLibraryEnabled(config: LibraryConfig, settings: SettingsMap | null): boolean {
  return !config.feature || settings?.[config.feature] === true
}
