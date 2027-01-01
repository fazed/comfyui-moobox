/**
 * Phase B2b endpoints: local example images, statistics, the first run,
 * diagnostics, backups, the metadata storage migration, the environment and version facts
 * the root lists of the Settings page and the LLM model lists.
 * Semantics (what touches the disk) are in ui/README.md, "Phase B2b discovery".
 */

import { request, requestBlob } from './http'
import type { CivitaiImage } from './types'
import type { ExampleFile } from '@/utils/exampleImages'

/** `GET llm/provider-models`: one key, the saved provider; `error` and `code` when the provider could not be asked. */
export interface ProviderModels {
  models: Record<string, string[]>
  error?: string
  code?: string
}

export interface ExampleImagesResult {
  success: boolean
  files?: ExampleFile[]
  errors?: string[]
  regular_images?: CivitaiImage[]
  custom_images?: CivitaiImage[]
  model_file_path?: string
  message?: string
}

export interface OpenFolderResult {
  success: boolean
  mode?: 'clipboard' | 'uri'
  path?: string
  uri?: string
  message?: string
}

export interface ExampleCleanupResult {
  success?: boolean
  partial_success?: boolean
  checked_folders: number
  moved_empty_folders: number
  moved_orphaned_folders: number
  skipped_non_hash: number
  move_failures: number
  errors?: string[]
  deleted_root?: string
  moved_total: number
}

export const exampleImagesApi = {
  /** Moves empty and model-less folders into `_deleted` inside the example images folder (deletes nothing). */
  cleanupFolders: () => request<ExampleCleanupResult>('cleanup-example-image-folders', { method: 'POST', body: {} }),
  files: (hash: string) => request<{ files: ExampleFile[] }>('example-image-files', { query: { model_hash: hash } }).then((r) => r.files ?? []),
  status: () => request<Record<string, unknown>>('example-images-status', { query: { compact: 1 } }),
  /** Background job over the whole library (skips models already done). */
  startAll: (body: { optimize: boolean; model_types: string[] }) =>
    request<Record<string, unknown>>('download-example-images', { method: 'POST', body }),
  pause: () => request('pause-example-images', { method: 'POST', body: {} }),
  resume: () => request('resume-example-images', { method: 'POST', body: {} }),
  stop: () => request('stop-example-images', { method: 'POST', body: {} }),
  /** Synchronous: resolves when the model's images are downloaded. */
  downloadModel: (body: { model_hashes: string[]; optimize: boolean; model_types: string[] }) =>
    request<{ result?: { total?: number; processed?: number; successful?: number; errors?: string[] }; message?: string }>(
      'force-download-example-images',
      { method: 'POST', body },
    ),
  import: (form: FormData) => request<ExampleImagesResult>('import-example-images', { method: 'POST', body: form }),
  /** Imported (custom) images only; removes the file permanently. */
  remove: (hash: string, shortId: string) =>
    request<ExampleImagesResult>('delete-example-image', { method: 'POST', body: { model_hash: hash, short_id: shortId } }),
  setNsfw: (body: { model_hash: string; nsfw_level: number; source: 'civitai' | 'custom'; index?: number; id?: string }) =>
    request<ExampleImagesResult>('example-images/set-nsfw-level', { method: 'POST', body }),
  openFolder: (hash: string) => request<OpenFolderResult>('open-example-images-folder', { method: 'POST', body: { model_hash: hash } }),
}

const stat = <T>(path: string, query?: Record<string, string | number>) =>
  request<{ data: T }>(`stats/${path}`, { query }).then((r) => r.data)

export const statsApi = {
  overview: () => stat<Record<string, unknown>>('collection-overview'),
  usage: () => stat<Record<string, unknown>>('usage-analytics'),
  usageList: (type: 'lora' | 'checkpoint' | 'embedding', offset: number, limit = 50, sort: 'desc' | 'asc' = 'desc') =>
    stat<{ items: unknown[]; total: number }>('model-usage-list', { type, sort, limit, offset }),
  baseModels: () => stat<Record<string, Record<string, number>>>('base-model-distribution'),
  tags: () => stat<{ top_tags: unknown[]; total_unique_tags: number }>('tag-analytics'),
  storage: () => stat<Record<string, unknown>>('storage-analytics'),
  insights: () => stat<Record<string, unknown>>('insights'),
}

export interface VersionInfo {
  /** "<version>-<short commit>" (the string the rest of the UI compares). */
  version: string
  app_version?: string
  commit?: string
  branch?: string
  commit_date?: string
  has_git: boolean
}

export const doctorApi = {
  /** Read-only; with a Civitai API key set the server makes one request to Civitai (kept 5 minutes). */
  diagnostics: (clientVersion: string) => request<Record<string, unknown>>('doctor/diagnostics', { query: { clientVersion: clientVersion || undefined } }),
  /** Full rescan of every library into the cache; no model or sidecar file is touched. */
  repairCache: () =>
    request<{ success: boolean; repaired: { label: string }[]; failures: { label: string; error: string }[] }>('doctor/repair-cache', {
      method: 'POST',
      body: {},
    }),
  /** Renames files on disk (no undo). */
  resolveConflicts: () =>
    request<{ success: boolean; count: number; renamed: { old_path: string; new_path: string; new_filename: string }[]; skipped: { path: string; reason: string }[] }>(
      'doctor/resolve-filename-conflicts',
      { method: 'POST', body: {} },
    ),
  /** Moves models whose content is of another type to the folder of that type, with their metadata and previews. */
  moveMisplaced: () =>
    request<{ success: boolean; count: number; moved: { old_path: string; new_path: string }[]; skipped: { path: string; reason: string }[] }>('doctor/move-misplaced-models', {
      method: 'POST',
      body: {},
    }),
  /** An in-memory zip; nothing is written on the server. */
  exportBundle: (body: unknown) => requestBlob('doctor/export-bundle', { body }),
}

export const backupApi = {
  status: () => request<Record<string, unknown>>('backup/status'),
  /** Download of a fresh snapshot; nothing is kept on the server. */
  export: () => requestBlob('backup/export'),
  /** Replaces the settings, the state of the database and the custom themes, and adds or replaces recipes, characters and the designs and styles of the Studio, after storing a pre-restore snapshot. */
  restore: (file: File) => {
    const form = new FormData()
    form.append('archive', file, file.name)
    return request<{ success: boolean; restored_files: number; recipes?: number; characters?: number; designs?: number; styles?: number; skipped_files?: number; snapshot_type?: string; safety_snapshot?: string }>('backup/import', { method: 'POST', body: form })
  },
  openFolder: () => request<OpenFolderResult>('backup/open-location', { method: 'POST', body: {} }),
}

export const archiveApi = {
  status: () => request<Record<string, unknown>>('metadata-archive-status'),
  /** Blocks until the file is downloaded, checked and in place; progress comes from `download-progress/{id}`. */
  download: (downloadId: string) =>
    request<{ success: boolean; message?: string }>('download-metadata-archive', { method: 'POST', query: { download_id: downloadId }, body: {} }),
  remove: () => request<{ success: boolean; message?: string }>('remove-metadata-archive', { method: 'POST', body: {} }),
}

/** Saves a blob through a temporary link. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export type SidecarDirection = 'to_centralized' | 'to_alongside' | 'relocate_root'

/** Answer of `sidecars/migrate`; with `dry_run` the counts are what would happen and nothing is touched. */
export interface SidecarMigrationResult {
  success?: boolean
  dry_run?: boolean
  direction: SidecarDirection
  /** Models whose files were looked at (files, for `relocate_root`). */
  models_total: number
  models_moved: number
  moved: number
  skipped: number
  conflicts: number
  errors: { model: string; error: string }[]
  error_count: number
  sidecar_root: string
}

export interface SidecarMigrationProgress {
  status?: 'started' | 'processing' | 'completed' | 'error'
  total?: number
  processed?: number
  moved?: number
  current?: string
}

export const sidecarApi = {
  /** Blocking: answers when every file is moved. Refusals and failures are HTTP 400 and come back as an error. */
  migrate: (body: { direction: SidecarDirection; force?: boolean; old_root?: string; dry_run?: boolean }) =>
    request<SidecarMigrationResult>('sidecars/migrate', { method: 'POST', body }),
  /** Progress of the running migration (the UI polls it while `migrate` is open). Read-only. */
  status: () => request<{ running: boolean; progress: SidecarMigrationProgress }>('sidecars/migrate/status'),
  openLocation: () => request<OpenFolderResult>('sidecars/open-location', { method: 'POST', body: {} }),
}

export interface FirstRunLibrary {
  roots: { path: string; exists: boolean }[]
  file_count: number
  total_bytes: number
}

export type FirstRunLibraryKey = 'loras' | 'checkpoints' | 'embeddings' | 'other' | 'workflows' | 'wildcards'

/** `first-run-info`: each enabled library is a top-level key; a library that is switched off is absent. */
export type FirstRunInfo = {
  status: 'completed' | 'awaiting_first_scan'
  file_count?: number
  total_bytes?: number
  estimated_seconds?: number
  sidecar_storage_mode?: string
  sidecar_storage_path?: string
  standalone?: boolean
} & Partial<Record<FirstRunLibraryKey, FirstRunLibrary>>

export const firstRunApi = {
  /** Read-only. Walks the model folders to count files, so it can take a moment on a big library. */
  info: () => request<FirstRunInfo>('first-run-info'),
  /** Persists the storage choice, then scans (`scanning`), postpones (`deferred`) or reports `already_running` / `completed`. */
  start: (body: { sidecar_storage_mode: string; sidecar_storage_path: string; defer: boolean }) =>
    request<{ success: boolean; status: 'scanning' | 'deferred' | 'already_running' | 'completed' }>('first-scan/start', { method: 'POST', body }),
  /** Eligible models per page type for a bulk metadata fetch (read-only, never scans). */
  fetchCandidates: () => request<{ counts: Record<string, number> }>('metadata-fetch-candidates').then((r) => r.counts ?? {}),
}

export const systemApi = {
  /**
   * Scanner state of one page (`loras`, `checkpoints`, `embeddings`, `recipes`):
   * `complete`, `initializing` (a scan is running or the cache is not built),
   * `awaiting_first_scan` or `error`. Read-only.
   */
  initStatus: (page: string) => request<{ status?: string; details?: string }>('init-status', { query: { page } }),
  /** Starts the gated first scan (the classic welcome page's "Start scan"); idempotent. */
  startFirstScan: () => request<{ success: boolean; status?: string }>('first-scan/start', { method: 'POST', body: {} }),
  /** Local facts only (pyproject version, git commit and branch of the plugin folder); no network. */
  versionInfo: () => request<VersionInfo>('version-info'),
  /** Versions of MooBox LM, ComfyUI, the frontend, Python and the OS (read-only). */
  environment: () => request<Record<string, unknown>>('environment'),
  openSettingsFolder: () => request<OpenFolderResult>('settings/open-location', { method: 'POST', body: {} }),
  /** Network: the models of the saved provider, asked when the user presses "Load models". A refusal is `error` with an empty list. */
  providerModels: () => request<ProviderModels>('llm/provider-models').then((r) => ({ models: r.models ?? {}, error: r.error, code: r.code })),
  /** Network: the models of an Ollama or custom server whose address is typed (the saved key only goes to the saved address). */
  serverModels: (provider: 'ollama' | 'custom', apiBase: string) =>
    request<{ models: string[] }>('llm/models', { query: { provider, api_base: apiBase || undefined } }).then((r) => r.models ?? []),
  checkpointRoots: () => request<{ roots: string[] }>('checkpoints/checkpoints_roots').then((r) => r.roots ?? []),
  unetRoots: () => request<{ roots: string[] }>('checkpoints/unet_roots').then((r) => r.roots ?? []),
  otherRootsBySubtype: () =>
    request<{ roots_by_subtype: Record<string, string[]> }>('other/roots_by_subtype').then((r) => r.roots_by_subtype ?? {}),
}

export const mcpApi = {
  /** Makes a new token and drops the previous one. The answer is the only place it is ever shown. */
  createToken: () => request<{ token: string }>('mcp/token', { method: 'POST', body: {} }),
  revokeToken: () => request('mcp/token/delete', { method: 'POST', body: {} }),
}
