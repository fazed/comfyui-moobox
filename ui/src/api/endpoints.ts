/**
 * Typed wrappers around the backend endpoints: read-only endpoints, safe
 * mutations (metadata/notes/tags/favorite, download queue management, curated
 * settings) and the model management actions (delete with undo, rename, move,
 * exclude, add tags, auto-organize). The destructive ones are only called
 * from useModelActions / OrganizeDialog after an explicit confirm.
 */

import { ApiError, request, requestStream } from './http'
import type {
  CivitaiVersion,
  DeleteFolderResponse,
  DestinationParams,
  DownloadFileParams,
  DuplicateGroup,
  FacetName,
  FacetsResponse,
  FetchCivitaiResponse,
  FilenameConflict,
  FolderCandidate,
  PreviewResponse,
  VerifyDuplicatesResponse,
  BulkDeleteResponse,
  BulkMetadataUpdates,
  BulkSaveMetadataResponse,
  BulkMoveResponse,
  CountEntry,
  DeleteResponse,
  MoveResponse,
  OrganizeProgress,
  OrganizeResponse,
  RenameResponse,
  FolderTree,
  HealthFlag,
  HistoryResponse,
  ModelItem,
  ModelMetadata,
  LibraryPrefix,
  ModelPrefix,
  ModelUpdateRecord,
  OldVersionsResponse,
  WildcardBulkResponse,
  WildcardEntryValues,
  WildcardRuntimeConflict,
  WorkflowComfyState,
  OperationListResponse,
  OperationName,
  PagedResponse,
  PlanResponse,
  QueueItem,
  QueueResponse,
  SettingsMap,
  TagEntry,
  TrashKind,
  TrashListResponse,
  TrashPurgeResponse,
  TrashPurgeTarget,
  TrashRestoreItem,
  TrashRestoreResponse,
  UpdatesOverview,
  UpdateIgnoreResponse,
  UpdatesRefreshResponse,
  WorkflowRegistry,
} from './types'
import type { UpdateLoraCodeBody, UpdateNodeWidgetBody } from '@/utils/workflow'
import type { OpenFolderResult } from './maintenance'

/** Fields the model list's text search looks in (backend `search_<field>`); file and model name are on by default. */
export const SEARCH_FIELDS = ['filename', 'modelname', 'tags', 'creator', 'triggerWords'] as const
export type SearchField = (typeof SEARCH_FIELDS)[number]
export type SearchIn = Record<SearchField, boolean>
export const DEFAULT_SEARCH_IN: SearchIn = { filename: true, modelname: true, tags: false, creator: false, triggerWords: false }

/** Draft values of the template preview (POST {prefix}/template-preview); left out = the saved value. */
export interface TemplatePreviewBody {
  path_template?: string
  filename_template?: string
  priority_tags?: string
  base_model_path_mappings?: Record<string, string>
  unsorted_fallback_enabled?: boolean
  unsorted_fallback_folder?: string
  file_paths?: string[]
  limit?: number
}

export interface TemplatePreviewEntry {
  model_name: string
  file_path: string
  extension: string
  /** Placeholder values after cleaning (as the download uses them). */
  values: Record<string, string>
  /** Relative folder; "" = straight in the root; null = the template cannot be filled (the download goes to the root). */
  folder: string | null
  folder_unfilled: string[]
  /** File name without extension; null = no template or not fillable (the original name stays). */
  filename: string | null
  filename_unfilled: string[]
  cleaned: { placeholder: string; from: string; to: string }[]
}

export interface ModelListQuery {
  page: number
  pageSize: number
  sortBy?: string
  /** Order the list in sections (response `sections`); absent = flat list. */
  sectionBy?: 'base_model' | 'folder'
  search?: string
  folder?: string
  recursive?: boolean
  /** Fields the text search looks in; absent = the backend default (file and model name). */
  searchIn?: SearchIn
  baseModels?: string[]
  tags?: string[]
  /** Tags a model must not have (`-tag:` search tokens). */
  excludeTags?: string[]
  tagLogic?: 'any' | 'all'
  /** Sub-types (LoRA / LoCon / DoRA, checkpoint / diffusion model, ...), from `/model-types`. */
  modelTypes?: string[]
  /** Licence flags: null / absent = no filter. */
  creditRequired?: boolean | null
  allowSelling?: boolean | null
  favoritesOnly?: boolean
  updateAvailableOnly?: boolean
  /** Alphabet bucket of the display name (`first_letter`: A-Z, `#`, `@`, `漢`; every model library). */
  firstLetter?: string
  /** "View local versions": only the local versions of this Civitai model, newest version first (the backend ignores `sort_by`). */
  civitaiModelId?: number | null
  /** Library health flags, all must hold (`no:` tokens, the Library health group). */
  health?: HealthFlag[]
  /** File size in bytes and usage count, inclusive; null / absent = open (`size:` / `used:` tokens). */
  sizeMin?: number | null
  sizeMax?: number | null
  usedMin?: number | null
  usedMax?: number | null
}

/** Backend parameter names; a parameter is only sent when it differs from the backend default. */
export function modelListParams(query: ModelListQuery) {
  const search = query.search?.trim() || undefined
  const searchIn = search ? query.searchIn : undefined
  const field = (name: SearchField) => (searchIn && searchIn[name] !== DEFAULT_SEARCH_IN[name] ? String(searchIn[name]) : undefined)
  const flag = (value: boolean | null | undefined) => (value === null || value === undefined ? undefined : String(value))
  return {
    page: query.page,
    page_size: query.pageSize,
    sort_by: query.sortBy,
    section_by: query.sectionBy,
    search,
    search_filename: field('filename'),
    search_modelname: field('modelname'),
    search_tags: field('tags'),
    search_creator: field('creator'),
    search_trigger_words: field('triggerWords'),
    folder: query.folder || undefined,
    recursive: query.folder ? String(query.recursive ?? true) : undefined,
    base_model: query.baseModels ?? [],
    tag_include: query.tags ?? [],
    tag_exclude: query.excludeTags?.length ? query.excludeTags : undefined,
    tag_logic: query.tagLogic === 'all' && (query.tags?.length ?? 0) > 1 ? 'all' : undefined,
    model_type: query.modelTypes ?? [],
    credit_required: flag(query.creditRequired),
    allow_selling_generated_content: flag(query.allowSelling),
    favorites_only: query.favoritesOnly ? 'true' : undefined,
    update_available_only: query.updateAvailableOnly ? 'true' : undefined,
    first_letter: query.firstLetter || undefined,
    civitai_model_id: query.civitaiModelId ?? undefined,
    health: query.health?.length ? query.health : undefined,
    size_min: query.sizeMin ?? undefined,
    size_max: query.sizeMax ?? undefined,
    used_min: query.usedMin ?? undefined,
    used_max: query.usedMax ?? undefined,
  }
}

/** `GET /api/lm/{prefix}/scan` answer: counts for a quick reconcile (absent after a full rebuild). */
export interface LibraryScanResponse {
  status?: string
  message?: string
  added?: number
  removed?: number
}

/**
 * Part of the library a quick scan walks: one configured root (its path as
 * `/roots` lists it) and/or one library-relative folder (the unified tree's
 * path; without a root it is scanned in every root that has it).
 */
export interface ScanScope {
  root?: string
  folder?: string
}

/** Models an update check asks Civitai about: some Civitai model ids, or every model in a library-relative folder (and below). */
export interface UpdateCheckScope {
  modelIds?: number[]
  folderPath?: string
}

export function createModelApi(prefix: LibraryPrefix) {
  return {
    prefix,
    list: (query: ModelListQuery, signal?: AbortSignal) =>
      request<PagedResponse<ModelItem>>(`${prefix}/list`, { query: modelListParams(query), signal }),
    /** Counts per facet for the list query (paging left out; no facets named = every facet the backend counts). */
    facets: (query: Omit<ModelListQuery, 'page' | 'pageSize'>, facets: FacetName[] = [], signal?: AbortSignal) => {
      const { page: _page, page_size: _pageSize, section_by: _sectionBy, ...params } = modelListParams({ ...query, page: 1, pageSize: 1 })
      return request<FacetsResponse>(`${prefix}/facets`, { query: { ...params, facet: facets }, signal })
    },
    baseModels: (limit = 50) =>
      request<{ base_models: CountEntry[] }>(`${prefix}/base-models`, { query: { limit } }).then((r) => r.base_models ?? []),
    topTags: (limit = 40) =>
      request<{ tags: TagEntry[] }>(`${prefix}/top-tags`, { query: { limit } }).then((r) => r.tags ?? []),
    /** Sub-types present in the library with their counts (the Model type filter group). */
    modelTypes: (limit = 20) =>
      request<{ model_types: { type: string; count: number }[] }>(`${prefix}/model-types`, { query: { limit } }).then(
        (r) => r.model_types ?? [],
      ),
    /** Tag autocomplete: case-insensitive substring match, sorted by count. */
    searchTags: (q: string, limit = 8, signal?: AbortSignal) =>
      request<{ tags: TagEntry[] }>(`${prefix}/search-tags`, { query: { q, limit }, signal }).then((r) => r.tags ?? []),
    roots: () => request<{ roots: string[] }>(`${prefix}/roots`).then((r) => r.roots ?? []),
    /**
     * Quick library rescan (the former Refresh): reconciles the cache with
     * the files on disk (new files get a sidecar and a hash, missing ones leave
     * the cache; nothing is deleted on disk). A GET that changes server state;
     * never sent with `full_rebuild`. Answers the reconcile counts. With a
     * scope only that root and/or folder is walked (`roots=`, `folder=`; an
     * unknown root or an invalid folder answers 400).
     */
    scan: (scope: ScanScope = {}) =>
      request<LibraryScanResponse>(`${prefix}/scan`, { query: { roots: scope.root || undefined, folder: scope.folder || undefined } }),
    /** Full rebuild of the model cache (the former "Rebuild cache"): walks every root again; answers no counts. */
    rebuildCache: () => request<LibraryScanResponse>(`${prefix}/scan`, { query: { full_rebuild: 'true' } }),
    /**
     * Empty folders are included by default: a folder created in the panel must be visible to rename or delete it.
     * `includeEmpty = false` lists only folders that hold a model (the cache's folder list, no disk walk).
     */
    folderTree: (includeEmpty = true) =>
      request<{ tree: FolderTree }>(`${prefix}/unified-folder-tree`, { query: { include_empty: includeEmpty ? 'true' : undefined } }).then(
        (r) => r.tree ?? {},
      ),
    /** Folders of one root, including empty ones (move targets). */
    rootFolderTree: (modelRoot: string) =>
      request<{ tree: FolderTree }>(`${prefix}/folder-tree`, { query: { model_root: modelRoot, include_empty: 'true' } }).then(
        (r) => r.tree ?? {},
      ),
    metadata: (filePath: string, signal?: AbortSignal) =>
      request<{ metadata: ModelMetadata | null }>(`${prefix}/metadata`, { query: { file_path: filePath }, signal }).then(
        (r) => r.metadata ?? null,
      ),
    description: (filePath: string) =>
      request<{ description?: string }>(`${prefix}/model-description`, { query: { file_path: filePath } }).then(
        (r) => r.description ?? '',
      ),
    civitaiUrl: (fileName: string) =>
      request<{ civitai_url?: string }>(`${prefix}/civitai-url`, { query: { name: fileName } }).then(
        (r) => r.civitai_url ?? '',
      ),
    versions: (modelId: number, signal?: AbortSignal) =>
      request<{ record: ModelUpdateRecord | null }>(`${prefix}/updates/versions/${modelId}`, { signal }).then((r) => r.record ?? null),
    /** Paths (relative to their root, as ComfyUI's loaders list them) of the models matching a search; `send to ComfyUI` of a checkpoint resolves its value with it. */
    relativePaths: (search: string, limit = 10) =>
      request<{ relative_paths?: string[] }>(`${prefix}/relative-paths`, { query: { search, limit } }).then((r) => r.relative_paths ?? []),
    /** SHA256 of a model scanned without one (checkpoints hash lazily); may take a while for large files. */
    calculateHash: (filePath: string) =>
      request<{ sha256?: string }>(`${prefix}/calculate-hash`, { method: 'POST', body: { file_path: filePath } }),
    /** Shows the file in the file manager of the computer running MooBox LM (or hands back its path). */
    openLocation: (filePath: string) =>
      request<OpenFolderResult>('open-file-location', { method: 'POST', body: { file_path: filePath } }),
    /** Words and class token the training run recorded in a LoRA's .safetensors header: `[word, count]` pairs. */
    trainedWords: (filePath: string) =>
      request<{ trained_words?: [string, number][]; class_tokens?: string | null }>('trained-words', { query: { file_path: filePath } }),
    /** Shows the model's `.metadata.json` (or the sidecar folder) in the file manager; follows the storage mode. */
    openSidecarLocation: (filePath: string) =>
      request<OpenFolderResult>('models/open-sidecar-location', { method: 'POST', body: { file_path: filePath } }),
    /** Partial metadata update (notes, tags, favorite, ...); a `quantization` update answers the stored (normalised or detected) value. */
    saveMetadata: (filePath: string, updates: Record<string, unknown>) =>
      request<{ success: boolean; quantization?: string | null; quantization_source?: string | null }>(`${prefix}/save-metadata`, {
        method: 'POST',
        body: { file_path: filePath, ...updates },
      }),
    /** The same updates (and added tags) for many models in one request, at most BULK_MAX_PATHS (utils/bulk.ts) paths. */
    bulkSaveMetadata: (filePaths: string[], updates: BulkMetadataUpdates, addTags?: string[]) =>
      request<BulkSaveMetadataResponse>(`${prefix}/bulk-save-metadata`, {
        method: 'POST',
        body: { file_paths: filePaths, updates, ...(addTags?.length ? { add_tags: addTags } : {}) },
      }),

    // --- Model management (destructive: call only after a confirm) ---------
    /** Stages the model + sidecars into a pending-delete folder (undo window) or hard-deletes as a fallback. */
    deleteModel: (filePath: string) =>
      request<DeleteResponse>(`${prefix}/delete`, { method: 'POST', body: { file_path: filePath } }),
    bulkDelete: (filePaths: string[]) =>
      request<BulkDeleteResponse>(`${prefix}/bulk-delete`, { method: 'POST', body: { file_paths: filePaths } }),
    /** `newFileName` is the new stem; the extension is kept by the backend. */
    rename: (filePath: string, newFileName: string) =>
      request<RenameResponse>(`${prefix}/rename`, {
        method: 'POST',
        body: { file_path: filePath, new_file_name: newFileName },
      }),
    /**
     * `targetPath` is an absolute directory inside a library root (created when
     * missing). With `useDefaultPaths` it must be a root: the backend appends
     * the download path template of each model.
     */
    moveModel: (filePath: string, targetPath: string, useDefaultPaths = false) =>
      request<MoveResponse>(`${prefix}/move_model`, {
        method: 'POST',
        body: { file_path: filePath, target_path: targetPath, ...(useDefaultPaths ? { use_default_paths: true } : {}) },
      }),
    moveBulk: (filePaths: string[], targetPath: string, useDefaultPaths = false) =>
      request<BulkMoveResponse>(`${prefix}/move_models_bulk`, {
        method: 'POST',
        body: { file_paths: filePaths, target_path: targetPath, ...(useDefaultPaths ? { use_default_paths: true } : {}) },
      }),
    /**
     * Dry runs (nothing is touched, nothing broadcast): what a move, rename or
     * delete would do. One request, one plan item per file; see PlanItem.
     */
    planMove: (filePaths: string[], targetPath: string, useDefaultPaths = false) =>
      request<PlanResponse>(`${prefix}/move_models_bulk`, {
        method: 'POST',
        body: { file_paths: filePaths, target_path: targetPath, dry_run: true, ...(useDefaultPaths ? { use_default_paths: true } : {}) },
      }),
    planRename: (filePath: string, newFileName: string) =>
      request<PlanResponse>(`${prefix}/rename`, {
        method: 'POST',
        body: { file_path: filePath, new_file_name: newFileName, dry_run: true },
      }),
    /** One item per file that would be staged, each with its `disposal`. */
    planDelete: (filePaths: string[]) =>
      request<PlanResponse>(`${prefix}/bulk-delete`, { method: 'POST', body: { file_paths: filePaths, dry_run: true } }),
    planRenameFolder: (folderPath: string, newName: string) =>
      request<PlanResponse>(`${prefix}/rename-folder`, {
        method: 'POST',
        body: { folder_path: folderPath, new_name: newName, dry_run: true },
      }),
    exclude: (filePath: string) =>
      request<{ success: boolean; message?: string }>(`${prefix}/exclude`, { method: 'POST', body: { file_path: filePath } }),
    unexclude: (filePath: string) =>
      request<{ success: boolean; message?: string }>(`${prefix}/unexclude`, { method: 'POST', body: { file_path: filePath } }),
    /** Dry run: the plan only, nothing moves. Always sends dry_run=true. */
    autoOrganizePreview: () =>
      request<OrganizeResponse>(`${prefix}/auto-organize`, { query: { dry_run: 'true' } }),
    /** REAL run: moves files of the whole library type. Only after an explicit confirm. */
    autoOrganizeRun: () => request<OrganizeResponse>(`${prefix}/auto-organize`, { method: 'POST', body: {} }),
    /** Latest progress snapshot, or null when no run is in progress (404). */
    autoOrganizeProgress: async (): Promise<OrganizeProgress | null> => {
      try {
        const response = await request<{ progress?: OrganizeProgress }>(`${prefix}/auto-organize-progress`)
        return response.progress ?? null
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },

    // --- Phase B1: downloads (read-only lookups) ----------------------------
    /** Civitai versions of a model, with local state (existsLocally, downloadedFiles, ...). */
    civitaiVersions: (modelId: number, signal?: AbortSignal) =>
      request<CivitaiVersion[]>(`${prefix}/civitai/versions/${modelId}`, { signal }),
    /** Civitai version info (model id and model name of a version / download link). */
    civitaiVersionInfo: (versionId: number, signal?: AbortSignal) =>
      request<CivitaiVersion & { modelId?: number }>(`${prefix}/civitai/model/version/${versionId}`, { signal }),

    // --- Phase B1: model tools ----------------------------------------------
    /** Excluded models (paged). Note: the backend may create a missing default .metadata.json. */
    excluded: (page = 1, pageSize = 50, search = '') =>
      request<PagedResponse<ModelItem>>(`${prefix}/excluded`, {
        query: { page, page_size: pageSize, search: search.trim() || undefined },
      }),
    /** Read-only: groups of the in-memory hash index. */
    findDuplicates: () =>
      request<{ duplicates?: DuplicateGroup[] }>(`${prefix}/find-duplicates`).then((r) => r.duplicates ?? []),
    /** Re-hashes the files; a wrong stored sha256 is corrected in the sidecar. */
    verifyDuplicates: (filePaths: string[]) =>
      request<VerifyDuplicatesResponse>(`${prefix}/verify-duplicates`, { method: 'POST', body: { file_paths: filePaths } }),
    filenameConflicts: () =>
      request<{ conflicts?: FilenameConflict[] }>(`${prefix}/find-filename-conflicts`).then((r) => r.conflicts ?? []),
    /** Re-fetches the Civitai metadata by hash (overwrites model name and base model). */
    fetchCivitai: (filePath: string) =>
      request<FetchCivitaiResponse>(`${prefix}/fetch-civitai`, { method: 'POST', body: { file_path: filePath } }),
    relinkCivitai: (filePath: string, modelId: number, versionId: number | null) =>
      request<FetchCivitaiResponse>(`${prefix}/relink-civitai`, {
        method: 'POST',
        body: { file_path: filePath, model_id: modelId, ...(versionId ? { model_version_id: versionId } : {}) },
      }),
    /** Links the file to its page on an external model site (the route keeps its historical `set-hf-url` name). */
    linkSource: (filePath: string, sourceUrl: string) =>
      request<LinkSourceResponse>('set-hf-url', { method: 'POST', body: { file_path: filePath, source_url: sourceUrl } }),
    /** Whole library type, blocks until done. Only after a confirm. */
    fetchAllCivitai: () =>
      request<{ success: boolean; processed?: number; updated?: number; total?: number; failure_count?: number; skipped_count?: number; message?: string }>(
        `${prefix}/fetch-all-civitai`,
        { method: 'POST', body: {} },
      ),
    /**
     * Downloads the preview of the models without one whose Civitai version is known (the given files, or the whole library type), blocks until
     * done and writes only the preview fields. `dryRun` only counts them. `skipped_count`: the Civitai version has no image.
     */
    fetchMissingPreviews: (filePaths?: string[], dryRun = false) =>
      request<{ success: boolean; total?: number; processed?: number; updated?: number; skipped_count?: number; failure_count?: number; cancelled?: boolean; message?: string }>(
        `${prefix}/fetch-missing-previews`,
        { method: 'POST', body: { ...(filePaths ? { file_paths: filePaths } : {}), ...(dryRun ? { dry_run: true } : {}) } },
      ),
    /**
     * Refreshes the Civitai metadata of the models linked to a Civitai version (as "Refresh from Civitai" does for one): the given files, every
     * enabled model library (`allLibraries`), or else this library type. Blocks until the backend job ends; a second request joins it.
     * `dryRun` only counts them, per library in `counts`.
     */
    refreshCivitaiMetadata: (scope: { filePaths?: string[]; allLibraries?: boolean }, dryRun = false) =>
      request<{
        success: boolean
        total?: number
        counts?: Record<string, number>
        processed?: number
        updated?: number
        skipped_count?: number
        not_found_count?: number
        failure_count?: number
        cancelled?: boolean
        message?: string
      }>(`${prefix}/refresh-civitai-metadata`, {
        method: 'POST',
        body: {
          ...(scope.filePaths ? { file_paths: scope.filePaths } : {}),
          ...(scope.allLibraries ? { libraries: 'all' } : {}),
          ...(dryRun ? { dry_run: true } : {}),
        },
      }),
    /** The running (or last) metadata refresh; `retry_after` is set while Civitai's rate limit makes it wait. */
    refreshCivitaiProgress: () =>
      request<{ status: string; total: number; processed: number; current: string; retry_after: number | null }>('refresh-civitai-metadata/progress'),
    /** Stops a metadata refresh that covers this library type (`cancel-task` also stops a scan or update check of the type). */
    cancelRefresh: () => request<{ status?: string }>(`${prefix}/cancel-task`, { method: 'POST', body: {} }),
    /** Asks Civitai for the licence of every model of this library type that has none stored. */
    fetchMissingLicenses: () =>
      request<{ updated?: { modelId: number; filePath: string }[]; missingModelIds?: number[]; errors?: { filePath: string; error: string }[] }>(
        `${prefix}/updates/fetch-missing-license`,
        { method: 'POST', body: {} },
      ),
    /** Replaces every existing preview of the model (multipart; field order matters to the backend). */
    replacePreview: (filePath: string, file: Blob, nsfwLevel: number) => {
      const form = new FormData()
      form.append('preview_file', file, (file as File).name || 'preview')
      form.append('model_path', filePath)
      form.append('nsfw_level', String(nsfwLevel))
      return request<PreviewResponse>(`${prefix}/replace-preview`, { method: 'POST', body: form })
    },
    setPreviewFromUrl: (filePath: string, imageUrl: string, nsfwLevel: number) =>
      request<PreviewResponse>(`${prefix}/set-preview-from-url`, {
        method: 'POST',
        body: { model_path: filePath, image_url: imageUrl, nsfw_level: nsfwLevel },
      }),
    setNsfwLevel: (filePath: string, level: number) =>
      request<{ success: boolean }>(`${prefix}/save-metadata`, {
        method: 'POST',
        body: { file_path: filePath, preview_nsfw_level: level },
      }),
    /** Dry run of the filename template: always a POST with dry_run=true and an explicit scope. */
    filenameTemplatePreview: (scope: TemplateScope) =>
      request<OrganizeResponse>(`${prefix}/apply-filename-template`, {
        method: 'POST',
        body: { dry_run: true, ...templateScopeBody(scope) },
      }),
    /** REAL rename of the scoped files. Only after the preview and a danger confirm. */
    filenameTemplateApply: (scope: TemplateScope) =>
      request<OrganizeResponse>(`${prefix}/apply-filename-template`, {
        method: 'POST',
        body: { dry_run: false, ...templateScopeBody(scope) },
      }),
    /**
     * What the download templates make of a few library models, with draft values over the saved settings (no saving, no
     * file changes). Without file_paths the backend picks the newest models plus one the templates cannot fill.
     */
    templatePreview: (body: TemplatePreviewBody, signal?: AbortSignal) =>
      request<{ models: TemplatePreviewEntry[] }>(`${prefix}/template-preview`, { method: 'POST', body, signal }).then((r) => r.models ?? []),
    createFolder: (folderPath: string) =>
      request<{ success: boolean; folder?: string; created?: boolean }>(`${prefix}/create-folder`, {
        method: 'POST',
        body: { folder_path: folderPath },
      }),
    renameFolder: (folderPath: string, newName: string) =>
      request<{ success: boolean; renamed?: boolean; folder?: string }>(`${prefix}/rename-folder`, {
        method: 'POST',
        body: { folder_path: folderPath, new_name: newName },
      }),
    /** Dry run or real delete. A refusal (409/400 with `code`) is returned, not thrown. */
    deleteFolder: async (folderPath: string, dryRun = false): Promise<DeleteFolderResponse> => {
      try {
        return await request<DeleteFolderResponse>(`${prefix}/delete-folder`, {
          method: 'POST',
          body: dryRun ? { folder_path: folderPath, dry_run: true } : { folder_path: folderPath },
        })
      } catch (error) {
        if (error instanceof ApiError && error.payload && typeof error.payload === 'object' && error.status >= 400 && error.status < 500) {
          return { success: false, ...(error.payload as object), error: error.message } as DeleteFolderResponse
        }
        throw error
      }
    },
    /** Drops the records of a folder that exists under no root; answers 409 `code: 'exists'` while a root still holds it. */
    forgetFolder: (folder: string) => request<{ success: boolean; folder?: string }>(`${prefix}/forget-folder`, { method: 'POST', body: { folder } }),
    /** Absolute folder(s) behind a library-relative folder of the unified tree. */
    resolveFolder: (folder: string) =>
      request<{ candidates?: FolderCandidate[] }>(`${prefix}/resolve-folder`, { query: { folder } }).then(
        (r) => r.candidates ?? [],
      ),
  }
}

export interface TemplateScope {
  filePaths?: string[]
  folderPaths?: string[]
}

/** Refuses an empty scope: without one the backend renames the whole library type. */
function templateScopeBody(scope: TemplateScope): Record<string, string[]> {
  const body: Record<string, string[]> = {}
  if (scope.filePaths?.length) body.file_paths = scope.filePaths
  if (scope.folderPaths?.length) body.folder_paths = scope.folderPaths
  if (!Object.keys(body).length) throw new Error('A filename template run needs selected files or a folder')
  return body
}

/** Restores a staged delete batch of models, recipes or characters (POST /api/lm/undo-delete; 404 = unknown, expired or occupied). */
export interface LinkSourceResponse {
  success: boolean
  source_url: string
  source_platform: string
  hf_url?: string
}

/** One site of `GET model-sources` (the answer is a bare array, not `{ success }`). */
export interface ModelSourceInfo {
  platform: string
  label: string
  supports_download: boolean
  default_revision: string
  example_url: string
}

/** One weight file of a source repository (`GET model-source-files` answers a bare array, largest first). */
export interface ModelSourceFile {
  filename: string
  size: number
}

export interface SourceDownloadRequest {
  platform: string
  repo: string
  filename: string
  revision?: string
  model_root: string
  relative_path?: string
  use_default_paths?: boolean
  /** Key of the progress entry that `downloadProgress` reads. */
  download_id: string
}

/** `GET download-progress/{id}`: the entry the running transfer writes (404 until the first byte, and again shortly after the end). */
export interface SourceDownloadProgress {
  progress: number
  bytes_downloaded?: number | null
  total_bytes?: number | null
  bytes_per_second?: number
  /** Absent while bytes move; `metadata` once the file is down and the source metadata is being read. */
  status?: string
  /** Absent while bytes move; `resolving`, `verifying` or `metadata` otherwise. */
  stage?: string
}

export const modelSourcesApi = {
  list: () => request<ModelSourceInfo[]>('model-sources'),
  files: (platform: string, repo: string, revision = '', signal?: AbortSignal) =>
    request<ModelSourceFile[]>('model-source-files', { query: { platform, repo, revision: revision || undefined }, signal }),
  /** Blocks until the file is on disk (one request per file); progress comes from `downloadProgress`. */
  download: (body: SourceDownloadRequest) =>
    request<{ success: boolean; message?: string; path?: string }>('download-model-source', { method: 'POST', body }),
  downloadProgress: (downloadId: string) => request<SourceDownloadProgress>(`download-progress/${encodeURIComponent(downloadId)}`),
}

/** `GET agent/status`: the last progress of the agent run (a bare object). `status` is `idle` before any run. */
export interface AgentStatus {
  running: boolean
  skill: string
  status: 'idle' | 'started' | 'processing' | 'completed' | 'error'
  processed: number
  total: number
  success: number
  skipped: number
  current_path: string
  summary: string
  error: string
  errors: string[]
  /** Models the run changed (filled while it runs and complete at the end). */
  updated_paths: string[]
  llm_configured: boolean
}

export const agentApi = {
  status: () => request<AgentStatus>('agent/status'),
  /** Answers at once (`status: started`); the run goes on in the backend. 400 without an LLM, 409 while a run is active. */
  execute: (skill: string, modelPaths: string[]) =>
    request<{ status: string; skill: string; model_count: number }>(`agent/execute/${encodeURIComponent(skill)}`, {
      method: 'POST',
      body: { model_paths: modelPaths },
    }),
  /** Stops the run after the model in work. */
  cancel: () => request<Record<string, never>>('agent/cancel', { method: 'POST', body: {} }),
}

/** A write tool waiting for the user (`confirm` event). `title` and `lines` are built by the server, never by the model. */
export interface ChatConfirm {
  call_id: string
  name: string
  arguments: Record<string, unknown>
  title: string
  lines: string[]
  danger: boolean
}

export type ChatDoneReason = 'stop' | 'awaiting_confirmation' | 'stopped' | 'error' | 'max_steps'

/** The assistant. `chat` and `confirm` answer a `text/event-stream`. */
export const agentChatApi = {
  chat: (message: string, sessionId: string, signal?: AbortSignal) =>
    requestStream('agent/chat', sessionId ? { session_id: sessionId, message } : { message }, signal),
  confirm: (sessionId: string, callId: string, approve: boolean, signal?: AbortSignal) =>
    requestStream('agent/chat/confirm', { session_id: sessionId, call_id: callId, approve }, signal),
  stop: (sessionId: string) => request<Record<string, never>>('agent/chat/stop', { method: 'POST', body: { session_id: sessionId } }),
  reset: (sessionId: string) => request<Record<string, never>>('agent/chat/reset', { method: 'POST', body: { session_id: sessionId } }),
}

export function undoDelete(batchId: string) {
  return request<{ success: boolean; restored?: string[]; kind?: string }>('undo-delete', {
    method: 'POST',
    body: { batch_id: batchId },
  })
}

/**
 * "Recently deleted" (kept only when the `trash_retention_days` setting is
 * positive). Restore answers per item (200 with partial results, 404 when no
 * batch exists); purge deletes for good, by batch, everything, or the items
 * kept inside one library folder (before renaming or deleting it).
 */
export const trashApi = {
  list: (filter: { kind?: TrashKind; modelType?: LibraryPrefix } = {}, signal?: AbortSignal) =>
    request<TrashListResponse>('trash', { query: { kind: filter.kind, model_type: filter.modelType }, signal }),
  restore: (items: TrashRestoreItem[]) =>
    request<TrashRestoreResponse>('trash/restore', {
      method: 'POST',
      body: { items: items.map((item) => (item.paths ? { batch_id: item.batchId, paths: item.paths } : { batch_id: item.batchId })) },
    }),
  purge: (target: TrashPurgeTarget) =>
    request<TrashPurgeResponse>('trash/purge', {
      method: 'POST',
      body: 'batchIds' in target ? { batch_ids: target.batchIds } : 'all' in target ? { all: true } : { folder: target.folder },
    }),
}

/** The operation log: what finished moves, renames, deletes and bulk edits did (newest first). */
export const operationsApi = {
  list: (filter: { limit?: number; before?: string; op?: OperationName } = {}, signal?: AbortSignal) =>
    request<OperationListResponse>('operations', { query: { limit: filter.limit, before: filter.before, op: filter.op }, signal }),
  clear: () => request<{ success: boolean; removed: number }>('operations/clear', { method: 'POST', body: {} }),
}

export type ModelApi = ReturnType<typeof createModelApi>

export interface QueueAddTarget {
  modelId: number | null
  versionId: number | null
  fileParams?: DownloadFileParams | null
  destination?: DestinationParams | null
  modelName?: string
  versionName?: string
  thumbnailUrl?: string
  /**
   * Old files to replace once this download completed and was verified
   * (sent as repeated `replace_file_path`; the backend validates them and
   * answers 400 with a `code` when one is not allowed).
   */
  replaceFilePaths?: string[]
}

/** `queue/add` answer. `replace_attached` is false for a duplicate (the existing row is unchanged). */
export interface QueueAddResponse {
  queued: boolean
  duplicate: boolean
  reason?: string | null
  item: QueueItem | null
  replace_attached?: boolean
}

export const downloadsApi = {
  queue: (signal?: AbortSignal) => request<QueueResponse>('downloads/queue', { signal }),
  history: (limit = 50, offset = 0, status?: string) =>
    request<HistoryResponse>('downloads/history', { query: { limit, offset, status } }),
  // The queue endpoints are GET-only by design (browser-extension convention).
  moveToTop: (downloadId: string) => request('downloads/queue/move-to-top', { query: { download_id: downloadId } }),
  moveToEnd: (downloadId: string) => request('downloads/queue/move-to-end', { query: { download_id: downloadId } }),
  remove: (downloadId: string) => request('downloads/queue/remove', { query: { download_id: downloadId } }),
  pauseAll: () => request('downloads/queue/pause-all'),
  resumeAll: () => request('downloads/queue/resume-all'),
  retry: (downloadId: string) =>
    request('downloads/history/retry', { query: { download_id: downloadId, start: 'false' } }),
  retryAllFailed: () => request<{ retry_count?: number }>('downloads/history/retry-all'),
  clearHistory: (status?: string) => request<{ cleared?: number }>('downloads/history/clear', { query: { status } }),
  deleteHistoryItem: (downloadId: string) =>
    request('downloads/history/delete', { query: { download_id: downloadId } }),
  /**
   * Adds a row to the backend queue (the worker starts it). Optional file
   * selection and destination (root/folder); without a destination the
   * default root and path template are used.
   */
  add: (target: QueueAddTarget) =>
    request<QueueAddResponse>('downloads/queue/add', {
      query: {
        replace_file_path: target.replaceFilePaths?.length ? target.replaceFilePaths : undefined,
        model_id: target.modelId ?? undefined,
        model_version_id: target.versionId ?? undefined,
        source: 'civitai',
        file_params: target.fileParams ? JSON.stringify(target.fileParams) : undefined,
        ...(target.destination ?? {}),
        model_name: target.modelName || undefined,
        version_name: target.versionName || undefined,
        thumbnail_url: target.thumbnailUrl || undefined,
      },
    }),
}

export const updatesApi = {
  /**
   * Classified update candidates of one model type. Read-only on the backend:
   * persisted update records + scanner cache + download history, no Civitai
   * request and no write (manager/core/update_logic.py).
   */
  overview: (prefix: ModelPrefix, signal?: AbortSignal) =>
    request<UpdatesOverview>(`${prefix}/updates/overview`, { signal }),
  /**
   * Model lines with more than one owned version (version management).
   * Read-only: scanner cache + persisted records, no Civitai request.
   */
  oldVersions: (prefix: ModelPrefix, signal?: AbortSignal) =>
    request<OldVersionsResponse>(`${prefix}/updates/old-versions`, { signal }),
  /**
   * "Check now": asks Civitai for new versions of every model of the type
   * whose record is older than the backend TTL (24 h). A mutation with
   * Civitai requests (may take minutes, 429 when rate limited); only called
   * after a confirm. Never forced. A scope limits it to some Civitai model
   * ids (`modelIds`) or to the models in a library-relative folder and its
   * subfolders (`folder_path`, compared with each model's `folder`).
   */
  refresh: (prefix: LibraryPrefix, scope: UpdateCheckScope = {}) =>
    request<UpdatesRefreshResponse>(`${prefix}/updates/refresh`, {
      method: 'POST',
      body: {
        force: false,
        ...(scope.modelIds?.length ? { modelIds: scope.modelIds } : {}),
        ...(scope.folderPath ? { folder_path: scope.folderPath } : {}),
      },
    }),
  /**
   * Ignore (or restore with `ignore=false`) one version of a model: it stays
   * in the overview, hidden with the gate `ignored`. Local database only.
   */
  ignoreVersion: (prefix: LibraryPrefix, modelId: number, versionId: number, ignore: boolean) =>
    request<UpdateIgnoreResponse>(`${prefix}/updates/ignore-version`, {
      method: 'POST',
      body: { modelId, versionId, shouldIgnore: ignore },
    }),
  /** Ignore (or restore) every version of a model, now and after later checks. Local database only. */
  ignoreModel: (prefix: LibraryPrefix, modelId: number, ignore: boolean) =>
    request<UpdateIgnoreResponse>(`${prefix}/updates/ignore`, {
      method: 'POST',
      body: { modelId, shouldIgnore: ignore },
    }),
  /**
   * Stop a running "Check now" (`POST /{prefix}/cancel-task`, the former
   * cancel). The backend stops between models (the bulk Civitai request that
   * is already running finishes) and keeps what was checked. It is the type's
   * scanner cancel flag, so a library scan of the same type running at that
   * moment stops too. Only sent while a check runs.
   */
  cancelCheck: (prefix: LibraryPrefix) =>
    request<{ status?: string; message?: string }>(`${prefix}/cancel-task`, { method: 'POST', body: {} }),
}

export const settingsApi = {
  get: () => request<{ settings: SettingsMap }>('settings').then((r) => r.settings ?? {}),
  update: (changes: SettingsMap) => request<{ success: boolean }>('settings', { method: 'POST', body: changes }),
  /** The canonical priority tags per model type (aliases resolved), for tag suggestions. */
  priorityTags: () => request<{ tags: Record<string, string[]> }>('priority-tags').then((r) => r.tags ?? {}),
}

// Recipes live in ./recipes (phase B2a); re-exported for existing imports.
export { recipesApi, type RecipeListQuery } from './recipes'
export { stacksApi } from './stacks'

export const themesApi = {
  list: () => request<{ themes: unknown[]; directory?: string }>('ui/themes'),
}

/** ComfyUI workflow bridge (classic "send to workflow"). */
export const workflowApi = {
  registry: () => request<{ data: WorkflowRegistry }>('get-registry').then((r) => r.data ?? { nodes: {} }),
  updateLoraCode: (body: UpdateLoraCodeBody) =>
    request<{ success: boolean; results?: unknown[] }>('update-lora-code', { method: 'POST', body }),
  updateNodeWidget: (body: UpdateNodeWidgetBody) =>
    request<{ success: boolean; results?: { success: boolean; error?: string }[] }>('update-node-widget', { method: 'POST', body }),
}

/** Workflows library actions (the list and the common model routes go through `createModelApi('workflows')`). */
export const workflowLibraryApi = {
  /** Loads the workflow into the running ComfyUI; its tab with unsaved changes is replaced only with `discard` (else HTTP 409 `unsaved_changes`). */
  open: (filePath: string, discard = false) => request<{ sent: boolean }>('workflows/send-to-comfy', { method: 'POST', body: { file_path: filePath, discard } }),
  /** The workflow document (works in standalone mode too). */
  content: (filePath: string) => request<{ workflow: unknown }>('workflows/content', { query: { file_path: filePath } }).then((r) => r.workflow),
  /** Library workflows open in connected ComfyUI tabs. */
  comfyState: () => request<{ states?: WorkflowComfyState[] }>('workflows/comfyui-state').then((r) => r.states ?? []),
  /** Waits for the tab holding the workflow to write its graph back; failures carry their kind in the error payload. */
  updateFromComfy: (filePath: string) => request<{ sha256?: string }>('workflows/update-from-comfy', { method: 'POST', body: { file_path: filePath } }),
  /** Restores the downloaded state, discarding local edits. */
  restore: (filePath: string) => request<{ sha256?: string }>('workflows/restore', { method: 'POST', body: { file_path: filePath } }),
}

/** Wildcards library activation (the list and the common model routes go through `createModelApi('wildcards')`). */
export const wildcardApi = {
  /** Switches a resource on with defaults (no key prefix, no aliases); a key clash answers HTTP 409 with `conflicts` in the error payload. */
  activate: (filePath: string, settings: { namespace?: string; aliases?: Record<string, string> } = {}) =>
    request<{ resource?: ModelItem }>('wildcards/activate', { method: 'POST', body: { file_path: filePath, namespace: settings.namespace ?? '', aliases: settings.aliases ?? {} } }),
  /** One page of the values of a key (`limit` 1-500). */
  entries: (filePath: string, key: string, offset = 0, limit = 200, signal?: AbortSignal) =>
    request<WildcardEntryValues>('wildcards/entries', { query: { file_path: filePath, key, offset, limit }, signal }),
  /** The text of a TXT, YAML or JSON pack with the checksum to send back when saving. */
  readText: (filePath: string) => request<{ content: string; sha256: string }>('wildcards/file', { query: { file_path: filePath } }),
  /** Replaces the text of a pack; HTTP 409 when the file changed on disk since `baseSha256` was read. */
  saveText: (filePath: string, content: string, baseSha256: string) =>
    request<{ resource: ModelItem }>('wildcards/file', { method: 'POST', body: { file_path: filePath, content, base_sha256: baseSha256 } }),
  /** Creates an inactive TXT, YAML or JSON pack in the wildcard folder (a name without one of those extensions becomes `.txt`); HTTP 409 when the name is taken. */
  create: (name: string) => request<{ resource: ModelItem }>('wildcards/create', { method: 'POST', body: { name } }),
  /** The keys that run twice (the first one wins); the same answer carries the manual entries, which the page does not use. */
  runtimeConflicts: () => request<{ runtime_conflicts?: WildcardRuntimeConflict[] }>('wildcards/active').then((answer) => answer.runtime_conflicts ?? []),
  /** Uploads wildcard files (ZIP, TXT, YAML, JSON) into the library folder; one `file` part each, at most 256 MiB per file. */
  importFiles: (files: File[]) => {
    const form = new FormData()
    for (const file of files) form.append('file', file, file.name)
    return request<{ resources?: ModelItem[] }>('wildcards/import', { method: 'POST', body: form }).then((r) => r.resources ?? [])
  },
  deactivate: (filePath: string) => request<{ resource?: ModelItem }>('wildcards/deactivate', { method: 'POST', body: { file_path: filePath } }),
  bulkSet: (filePaths: string[], active: boolean) =>
    request<WildcardBulkResponse>(active ? 'wildcards/bulk-activate' : 'wildcards/bulk-deactivate', { method: 'POST', body: { file_paths: filePaths } }),
}
