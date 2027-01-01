/**
 * Presentation of the Settings page: which tab and which card each field of
 * config/settingsSchema.ts lives in. The schema (keys, types, defaults,
 * validation, save order) is untouched; this file only groups it. Every
 * schema field appears in exactly one card (tests/settingsTabs.test.ts).
 */

/** Icons of AppIcon.vue used by the tabs (.ts files cannot import types from .vue). */
export type SettingsTabIcon = 'settings' | 'palette' | 'folder' | 'download' | 'image' | 'book' | 'link' | 'archive' | 'sparkle'
import type { PanelId } from '@/config/settingsSchema'
import type { MessageKey } from '@/i18n'

/** Non-form blocks rendered inside a card (after its fields). */
export type SettingsPanelId = PanelId | 'settingsFile' | 'diagnostics'

export interface CardDef {
  id: string
  title: MessageKey
  description?: MessageKey
  /** Schema keys, in display order. */
  fields: string[]
  panels?: SettingsPanelId[]
  /** 'danger': settings with side effects on disk (moves files, relocates settings). */
  tone?: 'danger'
  /** Extra English search words for panels (they have no field labels to match). */
  keywords?: string
  /** 'templates': the fields are shown per model type by TemplatesPanel instead of one row each. */
  layout?: 'templates'
  /**
   * A badge in the card head: 'immediate' for cards that act without Save,
   * 'restart' when every field of the card needs a restart (the fields then
   * leave out their own chip), 'experimental' for a feature still being verified.
   */
  badge?: 'immediate' | 'restart' | 'experimental'
}

export interface TabDef {
  id: string
  title: MessageKey
  description: MessageKey
  icon: SettingsTabIcon
  cards: CardDef[]
}

const OTHER_SUB_TYPES = ['vae', 'upscaler', 'text_encoder', 'clip_vision', 'controlnet']
const OTHER = OTHER_SUB_TYPES.map((sub) => `default_other_roots.${sub}`)
const OTHER_EXTRA = OTHER_SUB_TYPES.map((sub) => `extra_folder_paths.${sub}`)

/** The model types of the "Where files go" card, in picker order (workflows only have a folder template). */
export const TEMPLATE_TYPES = ['lora', 'checkpoint', 'embedding', 'workflow'] as const
export type TemplateType = (typeof TEMPLATE_TYPES)[number]

export const SETTINGS_TABS: TabDef[] = [
  {
    id: 'general',
    title: 'setTab.general',
    description: 'setTab.general.desc',
    icon: 'settings',
    cards: [
      { id: 'content', title: 'setCard.content', description: 'setCard.content.desc', fields: ['blur_mature_content', 'show_only_sfw'] },
      { id: 'civitai', title: 'setCard.civitai', description: 'setCard.civitai.desc', fields: ['civitai_api_key', 'huggingface_api_key', 'civitai_host'] },
      {
        id: 'settings-file',
        title: 'setCard.settingsFile',
        description: 'setCard.settingsFile.desc',
        tone: 'danger',
        fields: ['use_portable_settings'],
        panels: ['settingsFile'],
        keywords: 'settings.json location folder portable',
      },
    ],
  },
  {
    id: 'interface',
    title: 'setTab.interface',
    description: 'setTab.interface.desc',
    icon: 'palette',
    cards: [
      { id: 'appearance', title: 'setCard.appearance', description: 'setCard.appearance.desc', fields: [], panels: ['appearance'], badge: 'immediate', keywords: 'theme dark light density compact custom highlight colour color text size scale' },
      {
        id: 'prompts',
        title: 'setCard.prompts',
        description: 'setCard.prompts.desc',
        fields: ['lora_syntax_format', 'include_trigger_words', 'send_to_workflow_exclusions.node_classes', 'send_to_workflow_exclusions.title_patterns'],
      },
    ],
  },
  {
    id: 'library',
    title: 'setTab.library',
    description: 'setTab.library.desc',
    icon: 'folder',
    cards: [
      { id: 'roots', title: 'setCard.roots', description: 'setCard.roots.desc', fields: ['default_lora_root', 'default_checkpoint_root', 'default_unet_root', 'default_embedding_root'] },
      { id: 'other-models', title: 'setCard.otherModels', fields: ['enable_other_models', 'enabled_other_sub_types', ...OTHER] },
      { id: 'workflows', title: 'setCard.workflows', fields: ['enable_workflows', 'workflow_path', 'enable_wildcards', 'wildcard_path'] },
      {
        id: 'extra-paths',
        title: 'setCard.extraPaths',
        description: 'setCard.extraPaths.desc',
        fields: ['extra_folder_paths.loras', 'extra_folder_paths.checkpoints', 'extra_folder_paths.unet', 'extra_folder_paths.embeddings', ...OTHER_EXTRA],
      },
      { id: 'sidecar', title: 'sidecar.card', description: 'sidecar.card.desc', fields: [], panels: ['sidecarStorage'], badge: 'immediate', keywords: 'sidecar metadata json preview storage central alongside migrate move folder' },
      { id: 'recipes', title: 'setCard.recipes', description: 'setCard.recipes.desc', tone: 'danger', fields: ['recipes_path'] },
      { id: 'characters', title: 'setCard.characters', description: 'setCard.characters.desc', fields: ['characters_path'] },
      { id: 'auto-organize', title: 'setCard.autoOrganize', description: 'setCard.autoOrganize.desc', fields: ['auto_organize_exclusions'] },
    ],
  },
  {
    id: 'downloads',
    title: 'setTab.downloads',
    description: 'setTab.downloads.desc',
    icon: 'download',
    cards: [
      { id: 'queue', title: 'setCard.queue', fields: ['download_queue_max_concurrent', 'download_backend', 'aria2c_path'], keywords: 'aria2 aria2c engine backend parallel' },
      { id: 'skip-route', title: 'setCard.skipRoute', fields: ['skip_previously_downloaded_model_versions', 'download_skip_base_models', 'unknown_base_model_routing'] },
      {
        id: 'where-files-go',
        title: 'setCard.whereFilesGo',
        description: 'setCard.whereFilesGo.desc',
        layout: 'templates',
        fields: [
          ...TEMPLATE_TYPES.flatMap((type) => [`download_path_templates.${type}`, ...(type === 'workflow' ? [] : [`download_filename_templates.${type}`, `priority_tags.${type}`])]),
        ],
        keywords: 'template folder file name placeholder priority tags',
      },
      { id: 'naming', title: 'setCard.naming', description: 'setCard.naming.desc', fields: ['base_model_path_mappings', 'unsorted_fallback_enabled', 'unsorted_fallback_folder'] },
    ],
  },
  {
    id: 'example-images',
    title: 'setTab.exampleImages',
    description: 'setTab.exampleImages.desc',
    icon: 'image',
    cards: [
      { id: 'example-storage', title: 'setCard.exampleStorage', fields: ['example_images_path', 'auto_download_example_images', 'optimize_example_images'] },
      { id: 'example-open', title: 'setCard.exampleOpen', fields: ['example_images_open_mode', 'example_images_local_root', 'example_images_open_uri_template'] },
      { id: 'example-download', title: 'setCard.exampleDownload', description: 'setCard.exampleDownload.desc', fields: [], panels: ['exampleImagesDownload'], badge: 'immediate', keywords: 'download all pause resume stop progress' },
    ],
  },
  {
    id: 'metadata',
    title: 'setTab.metadata',
    description: 'setTab.metadata.desc',
    icon: 'book',
    cards: [
      { id: 'metadata-sources', title: 'setCard.metadataSources', fields: ['enable_civarchive_api', 'enable_openmodeldb_api', 'metadata_refresh_skip_paths'] },
      {
        id: 'model-updates',
        title: 'setCard.modelUpdates',
        fields: ['version_grouping', 'hide_early_access_updates', 'hide_paid_updates', 'price_tracking_enabled', 'price_check_ttl_hours'],
      },
      {
        id: 'metadata-archive',
        title: 'archive.title',
        description: 'archive.hint',
        badge: 'experimental',
        fields: ['enable_metadata_archive_db', 'metadata_provider_order', 'metadata_archive_url'],
        panels: ['metadataArchive'],
        keywords: 'archive database sqlite download remove offline',
      },
    ],
  },
  {
    id: 'integrations',
    title: 'setTab.integrations',
    description: 'setTab.integrations.desc',
    icon: 'link',
    cards: [
      { id: 'ai', title: 'set.section.ai', description: 'set.section.ai.desc', fields: ['llm_provider', 'llm_api_base', 'llm_api_key', 'llm_model'], keywords: 'ai llm assistant chat enrich openai ollama model' },
      { id: 'mcp', title: 'set.section.mcp', description: 'set.section.mcp.desc', fields: ['mcp_enabled', 'mcp_canvas'], panels: ['mcpServer'], keywords: 'mcp agent token claude code codex connect' },
      {
        id: 'proxy',
        title: 'set.section.proxy',
        description: 'set.section.proxy.desc',
        fields: ['proxy_enabled', 'proxy_type', 'proxy_host', 'proxy_port', 'proxy_username', 'proxy_password'],
      },
    ],
  },
  {
    id: 'maintenance',
    title: 'setTab.maintenance',
    description: 'setTab.maintenance.desc',
    icon: 'archive',
    cards: [
      {
        id: 'backups',
        title: 'set.section.backups',
        description: 'set.section.backups.desc',
        fields: ['backup_auto_enabled', 'backup_retention_count'],
        panels: ['backups'],
        keywords: 'backup restore export snapshot zip',
      },
      { id: 'trash', title: 'setCard.trash', description: 'setCard.trash.desc', fields: ['trash_retention_days'], keywords: 'trash bin recycle undo delete restore' },
      { id: 'diagnostics', title: 'setCard.diagnostics', description: 'setCard.diagnostics.desc', fields: [], panels: ['diagnostics'], keywords: 'doctor diagnostics statistics stats' },
    ],
  },
  {
    id: 'about',
    title: 'setTab.about',
    description: 'setTab.about.desc',
    icon: 'sparkle',
    cards: [{ id: 'about', title: 'setCard.about', fields: [], panels: ['about'], keywords: 'version environment credits license' }],
  },
]

export const DEFAULT_SETTINGS_TAB = 'general'
export const SETTINGS_TAB_STORAGE_KEY = 'lm-ui.settings.tab'
