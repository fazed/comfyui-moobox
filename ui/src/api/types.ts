/** Response shapes of the backend endpoints used by this UI (subset). */

/** A downloadable, updatable model type (Download, Organize and Updates are limited to these). */
export type ModelPrefix = 'loras' | 'checkpoints' | 'embeddings'

/** Every library the generic page shows: the model types plus the opt-in ones (see config/libraries.ts). */
export type LibraryPrefix = ModelPrefix | 'other' | 'workflows' | 'wildcards'

export interface CivitaiCreator {
  username?: string
  image?: string
}

export interface ModelCivitaiSummary {
  id?: number
  modelId?: number
  name?: string
  creator?: CivitaiCreator
  trainedWords?: string[]
}

export interface ModelItem {
  model_name: string
  file_name: string
  file_path: string
  folder: string
  preview_url: string
  preview_nsfw_level?: number
  base_model: string
  sha256?: string
  file_size?: number
  modified?: number
  tags?: string[]
  auto_tags?: string[]
  from_civitai?: boolean
  usage_count?: number
  /** Latest day with a counted use ("YYYY-MM-DD"), null when never used. */
  last_used_at?: string | null
  /** Epoch seconds of the last send to ComfyUI, null when never sent. */
  last_sent_at?: number | null
  notes?: string
  /** JSON string such as '{"strength": 0.8}' (LoRAs). */
  usage_tips?: string
  favorite?: boolean
  update_available?: boolean
  /** False when the file sits under a model root that is not reachable (drive off); absent = available. */
  available?: boolean
  /** Excluded from the library (the default list leaves these out). */
  exclude?: boolean
  /** Skipped by the bulk metadata refresh. */
  skip_metadata_refresh?: boolean
  /** Detected quantization ("FP8", "Q4_K_M", ...); '' or null = none. */
  quantization?: string | null
  /** `manual` = set by the user (rescans and relinks leave it alone); absent on most list items. */
  quantization_source?: string | null
  sub_type?: string
  civitai?: ModelCivitaiSummary | null
  /** External model page the model is linked to (Hugging Face, ModelScope, ...); `hf_url` is the legacy field. */
  source_url?: string
  source_platform?: string
  hf_url?: string
  version_count?: number | null
  /** Workflows library: `ui` or `api`, the node count and the lists read from the file. */
  workflow_format?: string
  node_count?: number
  node_classes?: string[]
  model_refs?: string[]
  civitai_refs?: string[]
  /** Wildcards library: pack format, counts, activation state and what the scan could not read. */
  wildcard_format?: string
  entry_count?: number
  value_count?: number
  active?: boolean
  activation_namespace?: string
  activation_aliases?: Record<string, string>
  errors?: string[]
  unsupported_files?: unknown[]
  /** The keys of a wildcard pack (the key browser). */
  entries?: WildcardEntry[]
}

/** One key of a wildcard pack as the list reports it (`effective_key` = with the activation prefix and alias applied). */
export interface WildcardEntry {
  key: string
  source_path?: string
  values_count?: number
  reference_problem?: string | null
  effective_key?: string
}

/** One key clash of a wildcard activation (HTTP 409 `conflicts`, `preview_activation`): the key and every owner of it (`resource_id` = file path, or `manual`). */
export interface WildcardConflict {
  key: string
  owners: { resource_id: string; source: string }[]
}

/** One key defined twice at runtime (`wildcards/active` -> `runtime_conflicts`): `owners` are file paths or `manual` / `managed`, `kept` says which one runs. */
export interface WildcardRuntimeConflict {
  key: string
  owners: string[]
  kept: string
}

/** `wildcards/entries`: one page of the values of a key. */
export interface WildcardEntryValues {
  key: string
  source_key: string
  source_path: string
  values: string[]
  total: number
  offset: number
}

/** One file of a bulk activation (`wildcards/bulk-activate` / `bulk-deactivate`). */
export interface WildcardBulkResult {
  file_path: string
  success: boolean
  active?: boolean
  error?: string
  conflicts?: WildcardConflict[]
}

export interface WildcardBulkResponse {
  total: number
  success_count: number
  failure_count: number
  results: WildcardBulkResult[]
}

/** One ComfyUI tab that has a library workflow open (`GET workflows/comfyui-state`). */
export interface WorkflowComfyState {
  client_id: string
  file_path: string
  sha256?: string
  dirty: boolean
}

export interface PagedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
  /** `section_by` requests only: the sections in order, counted over the whole filtered set (not the page). */
  sections?: { key: string; count: number }[]
}

export interface CountEntry {
  name: string
  count: number
}

export interface TagEntry {
  tag: string
  count: number
}

/** Nested folder tree: every key is a folder name, value its children. */
export interface FolderTree {
  [name: string]: FolderTree
}

/** Facets `GET /api/lm/{prefix}/facets` counts (more follow: base model, model type, licence, tag). */
export type FacetName = 'folder' | 'letter' | 'health'

/** Library health flags (`health` list parameter, AND-combined); `no_trigger_words` is LoRA-only. */
export type HealthFlag = 'no_preview' | 'no_hash' | 'no_metadata' | 'no_trigger_words' | 'never_used'

/** Health flag -> models it holds for (every other filter applied, `health` left out). */
export type HealthCounts = Partial<Record<HealthFlag, number>>

/** Models of one folder under the current filter: in the folder itself and including its subfolders. */
export interface FolderCount {
  direct: number
  total: number
}

/** Folder path -> count (`''` is the root; folders without a match are absent). */
export type FolderCounts = Record<string, FolderCount>

/** Alphabet bucket -> count; every bucket is present. */
export type LetterCounts = Record<string, number>

/**
 * `GET /api/lm/{prefix}/facets`: each facet is counted with every other filter
 * applied and its own dimension left out; `total` equals the list total.
 */
export interface FacetsResponse {
  total: number
  facets: { folder?: FolderCounts; letter?: LetterCounts; health?: HealthCounts }
}

export interface CivitaiImage {
  url: string
  id?: number | string
  type?: string
  nsfwLevel?: number
  width?: number
  height?: number
  /** Free-form generation data (prompt, sampler, resources, ...); see utils/generation.ts. */
  meta?: Record<string, unknown> | null
}

export interface ModelMetadata {
  id?: number
  modelId?: number
  name?: string
  baseModel?: string
  trainedWords?: string[]
  description?: string | null
  publishedAt?: string
  model?: {
    name?: string
    type?: string
    description?: string
    tags?: string[]
    /** Civitai licence fields (present once fetched from Civitai). */
    allowNoCredit?: boolean
    allowCommercialUse?: string[] | string
  }
  images?: CivitaiImage[]
  /** Imported example images (`custom_<id>` files in the example folder). */
  customImages?: CivitaiImage[]
}

export interface ModelVersionInfo {
  versionId: number
  name: string
  baseModel?: string
  releasedAt?: string
  sizeBytes?: number
  previewUrl?: string
  isInLibrary?: boolean
  hasBeenDownloaded?: boolean
  shouldIgnore?: boolean
  isEarlyAccess?: boolean
  earlyAccessEndsAt?: string | null
  isPaid?: boolean
  /** Civitai paidAccess DTO (`{permanent, endsAt}`), null when not gated. */
  paidAccess?: { permanent?: boolean; endsAt?: string | null } | null
  /** "Download", "Generation", "InternalGeneration"; null when unknown. */
  usageControl?: string | null
  /** Number of downloadable weight files (null when unknown). */
  fileCount?: number | null
  fileName?: string | null
  /** Local file of an in-library version (from the scanner at read time). */
  filePath?: string | null
  /**
   * Every local file of this version, read from the scanner at request time
   *. Absent on older backends; [] = not owned.
   */
  localFiles?: VersionLocalFile[]
}

export interface VersionLocalFile {
  filePath: string
  fileName: string
  folder: string
  baseModel?: string | null
  sizeBytes?: number | null
  /** File modification time (Unix seconds). */
  modified?: number | null
}

// --- Old versions (GET /api/lm/{prefix}/updates/old-versions) --------------

export interface OldVersionFile {
  filePath: string
  fileName: string
  folder: string
  sizeBytes: number | null
  modified: number | null
  previewUrl: string | null
  previewNsfwLevel: number
}

export interface OldVersionEntry {
  versionId: number
  name: string | null
  releasedAt: string | null
  sizeBytes: number | null
  files: OldVersionFile[]
}

export interface OldVersionGroup {
  /** `<modelId>:<lowercased base>`. */
  key: string
  modelId: number
  modelName: string | null
  baseModel: string | null
  /** Kept: the newest owned version of the line. */
  newest: OldVersionEntry
  /** Older owned versions, newest first. */
  older: OldVersionEntry[]
}

export interface OldVersionsResponse {
  success: boolean
  modelType: string
  totals: { groups: number; olderVersions: number; olderFiles: number; olderBytes: number }
  groups: OldVersionGroup[]
}

export interface ModelUpdateRecord {
  modelId: number
  hasUpdate: boolean
  shouldIgnore?: boolean
  lastCheckedAt?: number
  versions: ModelVersionInfo[]
}

// --- Updates overview (GET /api/lm/{prefix}/updates/overview) --------------

/** How sure the classifier is that a candidate is a real successor. */
export type UpdateConfidence = 'likely' | 'possible' | 'variant'
/** Which filter a model line appears under (its best visible candidate). */
export type UpdateTier = 'likely' | 'possible' | 'hidden'
/** Classification reason codes of the backend's update classification (manager/core/update_logic.py). */
export type UpdateReason =
  | 'next_version_same_base'
  | 'looks_like_format_variant'
  | 'same_release_variant'
  | 'sibling_variant'
  | 'same_day_as_owned'
  | 'parallel_line'
  | 'lower_version_number'
  | 'same_version_number'
  | 'new_label'
  | 'variant_tokens'
  | 'unknown_release_date'
  | 'unknown_base'
  | 'other_base'
/** Gates that keep a candidate out of the default view (HIDDEN_CODES). */
export type UpdateHiddenReason =
  | 'ignored'
  | 'other_base'
  | 'not_downloadable'
  | 'no_files'
  | 'early_access'
  | 'paid'
  | 'already_downloaded'

export interface UpdateCandidate {
  versionId: number
  name: string | null
  baseModel: string | null
  releasedAt: string | null
  sizeBytes: number | null
  fileCount: number | null
  usageControl: string | null
  isEarlyAccess: boolean
  earlyAccessEndsAt: string | null
  isPaid: boolean
  previewUrl: string | null
  hasBeenDownloaded: boolean
  isIgnored: boolean
  confidence: UpdateConfidence
  reason: UpdateReason
  hiddenBecause: UpdateHiddenReason[]
  /** Changelog as plain text (capped by the backend); null until the next Check now. Phase 2. */
  description?: string | null
  /** Format / precision of the primary weight file ("SafeTensor", "fp16"); null when unknown. */
  fileFormat?: string | null
  precision?: string | null
  /** Weight files of the version (primary first); [] when unknown. */
  files?: UpdateFileInfo[]
}

export interface UpdateFileInfo {
  type: string | null
  format: string | null
  precision: string | null
  /** Civitai's size label ("full" / "pruned"). */
  size: string | null
  sizeBytes: number | null
  primary: boolean
}

/** `POST /api/lm/{prefix}/updates/ignore(-version)` answer (only the parts the UI reads). */
export interface UpdateIgnoreResponse {
  success: boolean
  record?: unknown
}

export interface UpdateLocalCard {
  filePath: string
  fileName: string | null
  folder: string
  baseModel: string | null
  versionId: number
  versionName: string | null
  releasedAt: string | null
  sizeBytes: number | null
  previewUrl: string | null
  previewNsfwLevel: number
}

export interface UpdateGroup {
  /** `<modelId>:<lowercased base>` - stable row key. */
  key: string
  modelId: number
  modelName: string | null
  baseModel: string | null
  tier: UpdateTier
  isIgnored: boolean
  /** ISO time of the last Civitai check of this model, null = never. */
  lastCheckedAt: string | null
  /** Versions of this line owned right now (scanner, not the persisted flag). */
  ownedVersionIds: number[]
  newestOwned: { versionId: number; name: string | null; releasedAt: string | null; sizeBytes: number | null }
  previewNsfwLevel: number
  localCards: UpdateLocalCard[]
  /** Best first: visible before hidden, likely before possible before variant, newest first. */
  candidates: UpdateCandidate[]
}

export interface UpdatesOverview {
  success: boolean
  modelType: string
  settings: { hideEarlyAccessUpdates: boolean; hidePaidUpdates: boolean }
  totals: { likely: number; possible: number; hidden: number; groups: number; upToDate: number }
  models: { local: number; tracked: number; checked: number; untracked: number; neverChecked: number }
  /** Local models with a Civitai id that were never checked (no record, or never refreshed). */
  unchecked: number
  oldestCheckedAt: string | null
  newestCheckedAt: string | null
  groups: UpdateGroup[]
}

/** `POST /api/lm/{prefix}/updates/refresh` answer (only the parts the UI reads). */
export interface UpdatesRefreshResponse {
  success: boolean
  records?: unknown[]
  status?: string
  message?: string
}

export type QueueStatus = 'queued' | 'downloading' | 'paused' | 'completed' | 'failed' | 'canceled' | string

export interface QueueItem {
  id?: number
  download_id: string
  model_id?: number | null
  model_version_id?: number | null
  model_name?: string
  version_name?: string
  thumbnail_url?: string
  status: QueueStatus
  progress?: number | null
  error?: string | null
  bytes_downloaded?: number | null
  total_bytes?: number | null
  bytes_per_second?: number | null
  priority?: number
  added_at?: number
  started_at?: number | null
  completed_at?: number | null
  /** JSON `{model_root, relative_path, use_default_paths}`; null = default root + template. */
  destination?: string | null
  /**
   * JSON list of old files to replace after this download (version
   * management): `[{path, file_name, version_name, size, status, note, batch_id, undo_until}]`.
   * Null = keep everything.
   */
  replace_targets?: string | null
  /** pending / running / done / interrupted; null without a replace request. */
  replace_status?: string | null
  /** The engine of the last transfer; null until a transfer started. */
  engine?: 'python' | 'aria2' | null
}

export interface QueueStats {
  queued?: number
  downloading?: number
  paused?: number
  completed?: number
  failed?: number
  canceled?: number
}

export interface QueueWorkerState {
  loop_running?: boolean
  paused?: boolean
  max_concurrent?: number
  active?: number
  rate_limited?: boolean
  rate_limited_until?: number | null
  retry_after?: number
  rate_limit_error?: string | null
  /** What new transfers use now. */
  engine?: 'python' | 'aria2'
  /** Why aria2c is not used although the setting chose it; null otherwise. */
  engine_fallback?: string | null
}

export interface QueueResponse {
  success: boolean
  queue: QueueItem[]
  stats: QueueStats
  queue_worker?: boolean
  worker?: QueueWorkerState
}

export interface HistoryResponse {
  success: boolean
  items: QueueItem[]
  total: number
  limit: number
  offset: number
}

export type SettingsMap = Record<string, unknown>

/** One LoRA of a stored recipe (`<id>.recipe.json`), enriched on read with inLibrary/localPath/preview_url. */
export interface RecipeLora {
  file_name?: string
  hash?: string
  strength?: number
  modelVersionId?: number | null
  modelName?: string
  modelVersionName?: string
  isDeleted?: boolean
  hashInvalid?: boolean
  exclude?: boolean
  inLibrary?: boolean
  localPath?: string | null
  /** Not matched by hash or version: the one library file with the same file name. */
  possiblePath?: string | null
  preview_url?: string
  folder?: string
  reconnectSnapshot?: Record<string, unknown> | null
}

export interface RecipeCheckpoint {
  type?: string
  name?: string
  file_name?: string
  hash?: string
  id?: number | null
  modelId?: number | null
  modelVersionId?: number | null
  modelName?: string
  modelVersionName?: string
  version?: string
  baseModel?: string
  inLibrary?: boolean
  existsLocally?: boolean
  isDeleted?: boolean
  hashInvalid?: boolean
  localPath?: string | null
  /** Not matched by hash or version: the one library file with the same file name. */
  possiblePath?: string | null
  preview_url?: string
  thumbnailUrl?: string
  reconnectSnapshot?: Record<string, unknown> | null
}

export interface RecipeItem {
  id: string
  title?: string
  file_url?: string
  file_path?: string
  folder?: string
  base_model?: string
  tags?: string[]
  favorite?: boolean
  loras?: RecipeLora[]
  checkpoint?: RecipeCheckpoint | null
  gen_params?: Record<string, unknown>
  source_path?: string
  fingerprint?: string
  has_workflow?: boolean
  preview_nsfw_level?: number
  width?: number
  height?: number
  recipe_json_path?: string
  created_date?: number
  modified?: number
}

/** A LoRA detected by the analyze endpoints (parser output). */
export interface AnalysisLora {
  name?: string
  version?: string
  file_name?: string
  hash?: string
  weight?: number
  strength?: number
  id?: number | null
  modelId?: number | null
  existsLocally?: boolean
  inLibrary?: boolean
  localPath?: string | null
  thumbnailUrl?: string
  baseModel?: string
  isDeleted?: boolean
  hashInvalid?: boolean
  isEarlyAccess?: boolean
  size?: number
  type?: string
}

export interface MatchingRecipe {
  id: string
  title?: string
  file_url?: string
  modified?: number
  created_date?: number
  lora_count?: number
}

/** POST /recipes/analyze-image | analyze-local-image. `error` with HTTP 200 = no usable metadata. */
export interface RecipeAnalysis {
  error?: string
  loras?: AnalysisLora[]
  checkpoint?: RecipeCheckpoint | null
  model?: RecipeCheckpoint | null
  gen_params?: Record<string, unknown>
  base_model?: string
  raw_metadata?: Record<string, unknown>
  image_base64?: string
  extension?: string
  is_video?: boolean
  fingerprint?: string
  matching_recipes?: MatchingRecipe[]
  diagnostics?: Record<string, unknown>
  workflow?: unknown
  preview_nsfw_level?: number
  parser?: string
}

export interface ReconnectSuggestion {
  file_name: string
  file_path?: string
  model_name?: string
  base_model?: string
  preview_url?: string
  hash?: string
  score?: number
  match_reason?: string
  target_name: string
}

export interface RecipeDuplicateGroup {
  type?: string
  key: string
  fingerprint?: string
  count?: number
  recipes: MatchingRecipe[]
}

export interface BatchImportItemProgress {
  id?: string
  source: string
  item_type?: string
  status: string
  error_message?: string | null
  recipe_name?: string | null
  recipe_id?: string | null
}

export interface BatchImportProgress {
  operation_id?: string
  total: number
  completed: number
  success: number
  failed: number
  skipped: number
  current_item?: string
  status: string
  progress_percent?: number
  items?: BatchImportItemProgress[]
}

/** Undo handles of a staged (pending) delete: one merged batch, or several on a merge failure. */
export interface UndoHandle {
  batch_id?: string | null
  batch_ids?: string[] | null
}

/** POST /{prefix}/delete. `batch_id` is null when the backend fell back to a hard delete (no undo). */
export interface DeleteResponse extends UndoHandle {
  success: boolean
  deleted_files?: string[]
}

export interface BulkDeleteEntry {
  file_path: string
  success: boolean
  error?: string
  already_missing?: boolean
}

/** POST /{prefix}/bulk-delete (success is false only when nothing was deleted). */
export interface BulkDeleteResponse extends UndoHandle {
  success: boolean
  status?: string
  total_deleted?: number
  total_attempted?: number
  results?: BulkDeleteEntry[]
  error?: string
}

/** The keys POST /{prefix}/bulk-save-metadata accepts in `updates` (anything else is a 400). */
export interface BulkMetadataUpdates {
  favorite?: boolean
  base_model?: string
  preview_nsfw_level?: number
  skip_metadata_refresh?: boolean
}

/**
 * POST /{prefix}/bulk-save-metadata: HTTP 200 also on partial failure. `results` lists the failed paths
 * only; a cancelled request processed the first `updated + failed` paths in order.
 */
export interface BulkSaveMetadataResponse {
  success: boolean
  updated: number
  failed: number
  cancelled: boolean
  results: { file_path: string; success: boolean; error?: string }[]
}

export interface RenameResponse {
  success: boolean
  new_file_path: string
  new_preview_path?: string | null
}

/** POST /{prefix}/move_model. The backend auto-renames on a name conflict, so read `new_file_path`. */
export interface MoveResponse {
  success: boolean
  original_file_path?: string
  new_file_path?: string | null
  message?: string
  error?: string
}

export interface BulkMoveEntry {
  original_file_path: string
  new_file_path: string | null
  success: boolean
  message?: string
}

export interface BulkMoveResponse {
  success: boolean
  message?: string
  results?: BulkMoveEntry[]
  success_count?: number
  failure_count?: number
}

export type PlanStatus = 'ok' | 'skip' | 'conflict' | 'error'

/**
 * One line of a dry-run plan. `conflict` on a move means the target name is
 * taken and the file is saved under the `target` name instead (reason
 * `renamed_on_conflict`); on a rename or folder operation it means the real
 * run would fail. `error` would fail.
 */
export interface PlanItem {
  op: string
  source: string | null
  target: string | null
  status: PlanStatus
  reason: string | null
  message?: string
  model?: string
  /** Delete: `trash` (kept in Recently deleted) or `permanent` (purged after the undo window). */
  disposal?: 'trash' | 'permanent'
}

export interface PlanSummary {
  total: number
  ok: number
  skipped: number
  conflicts: number
  errors: number
}

/** The answer of every `dry_run` request (move, rename, delete, folder operations, bulk metadata). */
export interface PlanResponse {
  success: boolean
  dry_run: true
  summary: PlanSummary
  plan: PlanItem[]
  /** Delete only. */
  models?: number
  disposal?: 'trash' | 'permanent'
  retention_days?: number
}

export type OperationName =
  | 'move'
  | 'rename'
  | 'rename_folder'
  | 'delete'
  | 'delete_folder'
  | 'organize'
  | 'template'
  | 'bulk_metadata'
  | 'sidecar_migration'
  | 'restore_backup'
  | 'restore'
  | 'purge'

export interface OperationItem {
  source: string | null
  target: string | null
  status: 'ok' | 'failed' | 'skipped'
  error: string | null
}

/** One line of GET /api/lm/operations. */
export interface OperationRecord {
  id: string
  /** Unix seconds. */
  ts: number
  op: OperationName
  model_type: LibraryPrefix | null
  summary: { total: number; ok: number; failed: number; skipped: number }
  items: OperationItem[]
  items_truncated: boolean
  /** The delete can be undone while this batch is still in "Recently deleted". */
  undo?: { batch_id: string }
}

export interface OperationListResponse {
  success: boolean
  /** False when `operation_log_max_entries` is 0. */
  enabled: boolean
  entries: OperationRecord[]
  has_more: boolean
}

export interface OrganizePlannedMove {
  model: string
  from: string
  to: string
  status?: string
  reason?: string
}

export interface OrganizeResultEntry {
  model: string
  success: boolean
  status?: 'skipped' | 'issue' | string
  reason?: string | null
  message?: string
  from?: string
  to?: string
}

export interface OrganizeSummary {
  total?: number
  success?: number
  skipped?: number
  failures?: number
  organization_type?: string
  path_template?: string | null
  cleaned_dirs?: Record<string, number>
  operation_type?: string
}

/** GET/POST /{prefix}/auto-organize (dry run or real run). */
export interface OrganizeResponse {
  success: boolean
  status?: string
  message?: string
  dry_run?: boolean
  summary?: OrganizeSummary
  planned_moves?: OrganizePlannedMove[]
  /** Dry run only: the same plan every dry run answers with. */
  plan?: PlanItem[]
  results?: OrganizeResultEntry[]
  results_truncated?: boolean
  sample_results?: OrganizeResultEntry[]
}

/** Snapshot of a running auto-organize (GET /{prefix}/auto-organize-progress). */
export interface OrganizeProgress {
  status?: string
  total?: number
  processed?: number
  success?: number
  failures?: number
  skipped?: number
  message?: string
  error?: string
  operation_type?: string
}

// --- Phase B1: downloads ------------------------------------------------------

export interface CivitaiFile {
  id: number
  name?: string
  type?: string
  sizeKB?: number
  primary?: boolean
  metadata?: { format?: string; size?: string; fp?: string } | null
}

export interface CivitaiDownloadedFile {
  fileId?: number | null
  fileName?: string
  filePath?: string
}

/** One entry of GET /{prefix}/civitai/versions/{model_id} (Civitai modelVersions[] + local state). */
export interface CivitaiVersion {
  id: number
  modelId?: number
  name?: string
  baseModel?: string
  createdAt?: string
  availability?: string
  images?: { url: string; type?: string; nsfwLevel?: number }[]
  files?: CivitaiFile[]
  existsLocally?: boolean
  localPath?: string
  hasBeenDownloaded?: boolean
  downloadedFiles?: CivitaiDownloadedFile[]
  modelSizeKB?: number
  modelTags?: string[]
  model?: { name?: string; type?: string } | null
}

/** file_params of queue/add (classic DownloadManager shape). */
export interface DownloadFileParams {
  id: number
  name?: string
  type?: string
  format?: string
  size?: string
  fp?: string
}

/** Destination params of queue/add (empty = default root + path template). */
export interface DestinationParams {
  model_root?: string
  relative_path?: string
  use_default_paths?: 'true' | 'false'
}

// --- Phase B1: model tools ----------------------------------------------------

export interface PreviewResponse {
  success: boolean
  preview_url?: string
  preview_nsfw_level?: number
}

export interface DuplicateGroup {
  hash: string
  models: ModelItem[]
}

export interface FilenameConflict {
  filename: string
  models: ModelItem[]
}

export interface VerifyDuplicatesResponse {
  success: boolean
  verified_as_duplicates: boolean
  mismatched_files: string[]
  new_hash_map: Record<string, string>
}

/** POST /{prefix}/delete-folder (dry run or real); refusals come back with `code`. */
export interface DeleteFolderResponse {
  success: boolean
  dry_run?: boolean
  folder?: string
  folder_path?: string
  code?: string
  error?: string
  already_missing?: boolean
  model_count?: number
  excluded_model_count?: number
  file_count?: number
  dir_count?: number
  total_bytes?: number
  restorable?: boolean
  /** Dry run: what the delete would remove (one item for the folder). */
  plan?: PlanItem[]
  /** `code: 'trash_not_empty'` (409): "Recently deleted" items kept inside the folder. */
  trash_count?: number
  manifest?: { model_count?: number; excluded_model_count?: number; file_count?: number; trash_count?: number; trash_bytes?: number } | null
}

export type TrashKind = 'model' | 'recipe' | 'character'

/** One deleted model, recipe or character of GET /api/lm/trash (a merged bulk delete is flattened). */
export interface TrashItem {
  batch_id: string
  kind: TrashKind
  /** Library prefix of a model (`loras`, `checkpoints`, ...); null for a recipe or character. */
  model_type: LibraryPrefix | null
  /** Business path the item is restored to (model file, recipe or character JSON). */
  original_path: string
  name: string
  file_name: string
  base_model: string
  folder: string
  /** Bytes of its staged files (what a purge frees). */
  size: number
  /** Unix seconds. */
  deleted_at: number
  expires_at: number
  /** False when a file now occupies the original path. */
  restorable: boolean
}

export interface TrashListResponse {
  success: boolean
  /** The `trash_retention_days` setting (0 = off). */
  retention_days: number
  total_bytes: number
  items: TrashItem[]
}

/** Restores the whole batch, or only the items whose original paths are listed. */
export interface TrashRestoreItem {
  batchId: string
  paths?: string[]
}

export interface TrashRestoreResult {
  batch_id: string
  path: string | null
  restored: boolean
  /** not_found, not_restorable, not_in_batch, target_occupied, staged_missing, unsafe_target, restore_failed */
  error: string | null
  message?: string
}

export interface TrashRestoreResponse {
  success: boolean
  results: TrashRestoreResult[]
}

export type TrashPurgeTarget = { batchIds: string[] } | { all: true } | { folder: string }

export interface TrashPurgeResponse {
  success: boolean
  purged: number
  results: { batch_id: string; purged: number; error: string | null }[]
  error?: string
}

export interface FolderCandidate {
  folder_path: string
  root: string
  is_symlink?: boolean
}

export interface FetchCivitaiResponse {
  success: boolean
  metadata?: Partial<ModelItem> | null
  error?: string
}

export interface WorkflowRegistry {
  nodes: Record<string, import('@/utils/workflow').RegistryNode>
  node_count?: number
  tab_count?: number
  /** The tab the nodes come from (the last focused one); sent back with a stack so another tab is not written to. */
  client_id?: string
  workflow_name?: string
}
