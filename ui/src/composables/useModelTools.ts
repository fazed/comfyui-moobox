/**
 * Phase B1 model tool flows: content rating, Civitai refresh / re-link,
 * replace preview, filename template (preview -> danger confirm -> apply),
 * folder create / rename / delete (dry-run probe -> confirm with its plan -> delete; a rename the
 * dry run refuses is shown in its dialog; a
 * folder that holds "Recently deleted" items is refused with
 * `trash_not_empty`, and after a confirm its trash is purged and the rename
 * or delete runs again),
 * forgetting a folder that is gone from disk, unexclude, "fetch all from Civitai",
 * "fetch missing previews", "refresh metadata from Civitai", "fetch missing licences" and the update check of one model or folder.
 *
 * Hooks: `updated(item)` patches one card/drawer in place, `changed()`
 * reloads the grid and folder tree (paths changed).
 */

import { trashApi, updatesApi, type ModelApi, type TemplateScope, type UpdateCheckScope } from '@/api/endpoints'
import { ApiError } from '@/api/http'
import type { DeleteFolderResponse, ModelItem } from '@/api/types'
import { startActivity } from './useActivity'
import { useConfirm, useToasts } from './useFeedback'
import { CHECK_COOLDOWN_MS, useUpdatesSummary, type CheckOutcome } from './useUpdates'
import { parseCivitaiInput } from '@/utils/civitai'
import { parseModelSourceUrl } from '@/utils/modelSources'
import { formatBytes } from '@/utils/format'
import { classifyFolderProbe, nsfwLabel, summarizeTemplatePlan, validateFolderName, type TemplatePlan } from '@/utils/modelTools'
import { joinTargetPath } from '@/utils/modelActions'
import { planProblem } from '@/utils/plan'
import { itemsWord } from '@/utils/trash'
import { t } from '@/i18n'

export interface ModelToolHooks {
  changed: () => void
  updated: (item: ModelItem) => void
}

const displayName = (item: ModelItem) => item.model_name || item.file_name
const message = (error: unknown) => (error as Error)?.message || t('common.error')
/** A refreshed entry carries no usage stats (only list pages do); keep the card's count. */
const withMetadata = (item: ModelItem, metadata: Partial<ModelItem> | null | undefined) =>
  ({ ...item, ...(metadata ?? {}), usage_count: item.usage_count }) as ModelItem

const REFRESH_POLL_MS = 1000

/** The activity line of a metadata refresh: the count and the model at hand, or the wait Civitai's rate limit asked for. */
function refreshDetail(progress: { processed: number; total: number; current: string; retry_after: number | null }): string {
  if (progress.retry_after) return t('tools.refreshMeta.waiting', { seconds: progress.retry_after })
  const count = t('activity.count', { done: progress.processed, total: progress.total })
  return progress.current ? `${count} · ${progress.current}` : count
}

/** Scoped update checks (all libraries share it): one at a time, and the rest after a 429. */
const scopedCheck = { running: false, restUntil: 0 }

/** Test hook: forget a running check and the rate-limit rest. */
export function resetScopedCheckForTesting(): void {
  scopedCheck.running = false
  scopedCheck.restUntil = 0
}

/** Busts the browser cache of a replaced preview (same URL, new bytes). */
export function cacheBusted(url: string): string {
  if (!url) return url
  return `${url}${url.includes('?') ? '&' : '?'}v=${Date.now()}`
}

export function useModelTools(api: ModelApi, hooks: ModelToolHooks) {
  const toasts = useToasts()
  const { confirm } = useConfirm()

  async function setNsfwLevel(item: ModelItem, level: number): Promise<boolean> {
    try {
      await api.setNsfwLevel(item.file_path, level)
    } catch (error) {
      toasts.error(t('tools.nsfw.failed', { error: message(error) }))
      return false
    }
    hooks.updated({ ...item, preview_nsfw_level: level })
    toasts.success(t('tools.nsfw.done', { name: displayName(item), level: nsfwLabel(level) }))
    return true
  }

  async function refreshFromCivitai(item: ModelItem): Promise<boolean> {
    const ok = await confirm({
      title: t('tools.refresh.title', { name: displayName(item) }),
      message: t('tools.refresh.message'),
      confirmLabel: t('tools.refresh.confirm'),
    })
    if (!ok) return false
    try {
      const response = await api.fetchCivitai(item.file_path)
      hooks.updated(withMetadata(item, response.metadata))
      toasts.success(t('tools.refresh.done', { name: displayName(item) }))
      return true
    } catch (error) {
      // A failed sync still returns the refreshed entry (HTTP 200, success: false).
      const metadata = error instanceof ApiError ? (error.payload as { metadata?: Partial<ModelItem> } | null)?.metadata : null
      if (metadata) hooks.updated(withMetadata(item, metadata))
      toasts.error(t('tools.refresh.failed', { error: message(error) }))
      return false
    }
  }

  /** Returns null on success, otherwise the message for the dialog. */
  async function relink(item: ModelItem, input: string): Promise<string | null> {
    const target = parseCivitaiInput(input)
    if (!target?.modelId) return t('tools.relink.invalid')
    try {
      const response = await api.relinkCivitai(item.file_path, target.modelId, target.versionId)
      hooks.updated(withMetadata(item, response.metadata))
    } catch (error) {
      return message(error)
    }
    toasts.success(t('tools.relink.done', { name: displayName(item) }))
    return null
  }

  /** Links the model to its page on an external site; null on success, otherwise the message for the dialog. */
  async function linkSource(item: ModelItem, input: string): Promise<string | null> {
    const source = parseModelSourceUrl(input)
    if (!source) return t('tools.source.invalid')
    try {
      const response = await api.linkSource(item.file_path, source.url)
      hooks.updated({ ...item, source_url: response.source_url, source_platform: response.source_platform, hf_url: response.hf_url ?? '' })
    } catch (error) {
      return message(error)
    }
    toasts.success(t('tools.source.done', { name: displayName(item), site: source.label }))
    return null
  }

  /** Returns null on success, otherwise the message for the dialog. */
  async function replacePreview(item: ModelItem, source: { file?: File | null; url?: string }, level: number): Promise<string | null> {
    try {
      const response = source.file
        ? await api.replacePreview(item.file_path, source.file, level)
        : await api.setPreviewFromUrl(item.file_path, (source.url ?? '').trim(), level)
      hooks.updated({
        ...item,
        preview_url: cacheBusted(response.preview_url || item.preview_url),
        preview_nsfw_level: response.preview_nsfw_level ?? level,
      })
    } catch (error) {
      return message(error)
    }
    toasts.success(t('tools.preview.done', { name: displayName(item) }))
    return null
  }

  async function previewTemplate(scope: TemplateScope): Promise<TemplatePlan | null> {
    try {
      return summarizeTemplatePlan(await api.filenameTemplatePreview(scope))
    } catch (error) {
      toasts.error(t('tools.template.previewFailed', { error: message(error) }))
      return null
    }
  }

  async function applyTemplate(scope: TemplateScope, plan: TemplatePlan): Promise<boolean> {
    const count = plan.renames.length
    if (!count) {
      toasts.push(t('tools.template.nothing'), 'info')
      return false
    }
    const ok = await confirm({
      title: t('tools.template.confirmTitle'),
      message: t('tools.template.confirmMessage', { count, files: count === 1 ? 'file' : 'files', template: plan.template ?? '' }),
      confirmLabel: t('tools.template.confirmLabel', { count }),
      danger: true,
    })
    if (!ok) return false
    try {
      const response = await api.filenameTemplateApply(scope)
      const summary = response.summary ?? {}
      const failed = summary.failures ?? 0
      const text = t('tools.template.done', { renamed: summary.success ?? 0, skipped: summary.skipped ?? 0, failed })
      if (failed) toasts.warning(text)
      else toasts.success(text)
      return true
    } catch (error) {
      toasts.error(t('tools.template.failed', { error: message(error) }))
      return false
    } finally {
      hooks.changed()
    }
  }

  /** Returns null on success, otherwise the message for the dialog. */
  async function createFolder(parentPath: string, name: string): Promise<string | null> {
    const invalid = validateFolderName(name)
    if (invalid) return t(invalid)
    try {
      const response = await api.createFolder(joinTargetPath(parentPath, name.trim()))
      if (response.created === false) toasts.push(t('folders.createExists', { name: name.trim() }), 'info')
      else toasts.success(t('folders.created', { name: name.trim() }))
    } catch (error) {
      return message(error)
    }
    hooks.changed()
    return null
  }

  /**
   * The folder holds kept "Recently deleted" items: explain, and after a
   * danger confirm purge them (`trash/purge {folder}`). True when the caller
   * may retry its rename or delete.
   */
  async function emptyFolderTrash(folderPath: string, label: string, action: 'rename' | 'delete', count: number, bytes = 0): Promise<boolean> {
    const ok = await confirm({
      title: t('folders.trash.title', { name: label }),
      message:
        action === 'rename'
          ? t('folders.trash.messageRename', { count, items: itemsWord(count) })
          : t('folders.trash.messageDelete', { count, items: itemsWord(count), size: formatBytes(bytes) }),
      confirmLabel: t('folders.trash.confirm'),
      danger: true,
    })
    if (!ok) return false
    try {
      await trashApi.purge({ folder: folderPath })
    } catch (error) {
      toasts.error(t('folders.trash.purgeFailed', { error: message(error) }))
      return false
    }
    return true
  }

  async function renameFolder(folderPath: string, name: string): Promise<string | null> {
    const invalid = validateFolderName(name)
    if (invalid) return t(invalid)
    // The dry run answers a refusal as a plan item; show it in the dialog. `trash_not_empty` goes on to the real
    // request, whose 409 carries the count for the purge confirm below. A failed preview does not block the rename.
    const problem = planProblem((await api.planRenameFolder(folderPath, name.trim()).catch(() => null))?.plan ?? [])
    if (problem && problem.item.reason !== 'trash_not_empty') return problem.text
    try {
      await api.renameFolder(folderPath, name.trim())
    } catch (error) {
      const refusal = error instanceof ApiError ? (error.payload as DeleteFolderResponse | null) : null
      if (refusal?.code !== 'trash_not_empty') return message(error)
      const label = folderPath.split(/[\\/]/).filter(Boolean).pop() ?? folderPath
      if (!(await emptyFolderTrash(folderPath, label, 'rename', refusal.trash_count ?? 0))) return message(error)
      try {
        await api.renameFolder(folderPath, name.trim())
      } catch (retryError) {
        return message(retryError)
      }
    }
    toasts.success(t('folders.renamed', { name: name.trim() }))
    hooks.changed()
    return null
  }

  async function probeFolder(folderPath: string): Promise<DeleteFolderResponse | null> {
    try {
      return await api.deleteFolder(folderPath, true)
    } catch (error) {
      toasts.error(t('folders.deleteFailed', { error: message(error) }))
      return null
    }
  }

  async function deleteFolder(folderPath: string, label: string): Promise<boolean> {
    let probe = await probeFolder(folderPath)
    if (!probe) return false
    let kind = classifyFolderProbe(probe)
    if (kind === 'trash') {
      const count = probe.trash_count ?? probe.manifest?.trash_count ?? 0
      if (!(await emptyFolderTrash(folderPath, label, 'delete', count, probe.manifest?.trash_bytes ?? 0))) return false
      probe = await probeFolder(folderPath)
      if (!probe) return false
      kind = classifyFolderProbe(probe)
    }
    if (kind === 'notEmpty') {
      const count = probe.manifest?.model_count ?? probe.model_count ?? 0
      toasts.error(t('folders.notEmpty', { name: label, count }))
      return false
    }
    if (kind !== 'empty' && kind !== 'leftovers') {
      toasts.error(t(`folders.refused.${kind}`, { name: label, error: probe.error ?? '' }))
      return false
    }
    const files = probe.file_count ?? 0
    const plan = probe.plan?.length ? { items: probe.plan, roots: await api.roots().catch(() => [] as string[]) } : undefined
    const ok = await confirm({
      title: t('folders.deleteTitle', { name: label }),
      message:
        kind === 'empty'
          ? t('folders.deleteEmpty', { path: folderPath })
          : t('folders.deleteLeftovers', {
              path: folderPath,
              count: files,
              files: files === 1 ? 'file' : 'files',
              size: formatBytes(probe.total_bytes ?? 0),
            }),
      confirmLabel: t('folders.deleteConfirm'),
      danger: true,
      plan,
    })
    if (!ok) return false
    try {
      const result = await api.deleteFolder(folderPath)
      if (!result.success) throw new Error(result.error || t('common.error'))
    } catch (error) {
      toasts.error(t('folders.deleteFailed', { error: message(error) }))
      return false
    }
    toasts.success(t('folders.deleted', { name: label }))
    hooks.changed()
    return true
  }

  /** Drops the records of a folder that no longer exists on disk; nothing on disk is touched (a folder that is still there is refused by the backend). */
  async function forgetFolder(folderPath: string, label: string): Promise<boolean> {
    const ok = await confirm({
      title: t('folders.forgetTitle', { name: label }),
      message: t('folders.forgetMessage', { name: label }),
      confirmLabel: t('folders.forgetConfirm'),
    })
    if (!ok) return false
    try {
      await api.forgetFolder(folderPath)
    } catch (error) {
      const code = error instanceof ApiError ? (error.payload as { code?: string } | null)?.code : undefined
      toasts.error(code === 'exists' ? t('folders.forgetExists', { name: label }) : t('folders.forgetFailed', { error: message(error) }))
      return false
    }
    toasts.success(t('folders.forgotten', { name: label }))
    hooks.changed()
    return true
  }

  async function unexclude(item: ModelItem): Promise<boolean> {
    try {
      await api.unexclude(item.file_path)
    } catch (error) {
      toasts.error(t('tools.excluded.failed', { error: message(error) }))
      return false
    }
    toasts.success(t('actions.exclude.restored', { name: displayName(item) }))
    hooks.changed()
    return true
  }

  async function fetchAll(typeLabel: string): Promise<boolean> {
    const ok = await confirm({
      title: t('tools.fetchAll.title', { type: typeLabel }),
      message: t('tools.fetchAll.message', { type: typeLabel }),
      confirmLabel: t('tools.fetchAll.confirm'),
    })
    if (!ok) return false
    const job = startActivity(t('tools.fetchAll.running', { type: typeLabel }))
    try {
      const result = await api.fetchAllCivitai()
      job.finish(t('tools.fetchAll.done', { updated: result.updated ?? 0, processed: result.processed ?? 0, failed: result.failure_count ?? 0 }))
      return true
    } catch (error) {
      job.finish(t('tools.fetchAll.failed', { error: message(error) }), true)
      return false
    } finally {
      hooks.changed()
    }
  }

  /**
   * Only the thumbnails of models without one: the selected `items`, or the whole library type. A dry run counts them for the confirm;
   * names and other metadata are not touched. Progress and the counts are a job in the activity centre, with its toast.
   */
  async function fetchMissingPreviews(typeLabel: string, items?: ModelItem[]): Promise<boolean> {
    const paths = items?.map((item) => item.file_path)
    let count: number
    try {
      count = (await api.fetchMissingPreviews(paths, true)).total ?? 0
    } catch (error) {
      toasts.error(t('tools.previews.failed', { error: message(error) }))
      return false
    }
    if (!count) {
      toasts.push(t('tools.previews.none'), 'info')
      return false
    }
    const ok = await confirm({
      title: t('tools.previews.title', { type: typeLabel }),
      message: t('tools.previews.message', { count, models: count === 1 ? 'model' : 'models' }),
      confirmLabel: t('tools.previews.confirm'),
    })
    if (!ok) return false
    const job = startActivity(t('tools.previews.running', { type: typeLabel }))
    try {
      const result = await api.fetchMissingPreviews(paths)
      const failed = result.failure_count ?? 0
      const counts = t('tools.previews.done', { updated: result.updated ?? 0, none: result.skipped_count ?? 0, failed })
      const summary = result.message ? `${counts} ${result.message}` : counts
      const partial = failed > 0 || !!result.message
      job.finish(summary, partial, partial ? 'warning' : 'success')
      return true
    } catch (error) {
      job.finish(t('tools.previews.failed', { error: message(error) }), true)
      return false
    } finally {
      hooks.changed()
    }
  }

  /**
   * "Refresh metadata from Civitai" of the models linked to a Civitai version: the selected `items`, or (no selection) this library or all
   * model libraries, picked in the confirm next to the dry-run counts. The backend runs one paced job; its progress is polled into the
   * activity centre and its toast (with Cancel), which end in the counts.
   */
  async function refreshMetadata(typeLabel: string, items?: ModelItem[]): Promise<boolean> {
    const paths = items?.map((item) => item.file_path)
    let here: number
    let everywhere: number
    try {
      const dry = await api.refreshCivitaiMetadata(paths ? { filePaths: paths } : { allLibraries: true }, true)
      everywhere = dry.total ?? 0
      here = paths ? everywhere : (dry.counts?.[api.prefix] ?? 0)
    } catch (error) {
      toasts.error(t('tools.refreshMeta.failed', { error: message(error) }))
      return false
    }
    if (!everywhere) {
      toasts.push(t('tools.refreshMeta.none'), 'info')
      return false
    }
    const choice = paths
      ? undefined
      : {
          label: t('tools.refreshMeta.scope'),
          options: [
            { value: 'library', label: t('tools.refreshMeta.library', { count: here }) },
            { value: 'all', label: t('tools.refreshMeta.all', { count: everywhere }) },
          ],
          value: here ? 'library' : 'all',
        }
    const ok = await confirm({
      title: t('tools.refreshMeta.title'),
      message: paths ? t('tools.refreshMeta.message', { count: here, models: here === 1 ? 'model' : 'models' }) : t('tools.refreshMeta.messageScope'),
      confirmLabel: t('tools.refreshMeta.confirm'),
      choice,
    })
    if (!ok) return false
    const all = choice?.value === 'all'
    const total = all ? everywhere : here
    if (!total) {
      toasts.push(t('tools.refreshMeta.none'), 'info')
      return false
    }
    const running = t('tools.refreshMeta.running', { scope: all ? t('tools.refreshMeta.allLibraries') : typeLabel })
    const job = startActivity(running, total, () => void api.cancelRefresh().catch(() => undefined))
    const poll = setInterval(() => {
      api.refreshCivitaiProgress().then(
        (progress) => job.progress(progress.processed, { total: progress.total || total, detail: refreshDetail(progress) }),
        () => undefined,
      )
    }, REFRESH_POLL_MS)
    try {
      const result = await api.refreshCivitaiMetadata(paths ? { filePaths: paths } : { allLibraries: all })
      const failed = result.failure_count ?? 0
      const counts = t('tools.refreshMeta.done', {
        updated: result.updated ?? 0,
        skipped: (result.skipped_count ?? 0) + (result.not_found_count ?? 0),
        failed,
      })
      const summary = result.message ? `${counts} ${result.message}` : counts
      const partial = failed > 0 || !!result.message
      job.finish(summary, partial, partial ? 'warning' : 'success')
      return true
    } catch (error) {
      job.finish(t('tools.refreshMeta.failed', { error: message(error) }), true)
      return false
    } finally {
      clearInterval(poll)
      hooks.changed()
    }
  }

  /** Licence data of the models that have none, from Civitai (one request for the library type). No confirm, like the classic menu entry. */
  async function fetchMissingLicenses(typeLabel: string): Promise<boolean> {
    const job = startActivity(t('tools.licenses.running', { type: typeLabel }))
    try {
      const result = await api.fetchMissingLicenses()
      const count = result.updated?.length ?? 0
      const failed = result.errors?.length ?? 0
      const summary = count ? t('tools.licenses.done', { count }) : t('tools.licenses.none', { type: typeLabel })
      if (failed) job.finish(`${summary} ${t('tools.licenses.failedFiles', { count: failed })}`, true, 'warning')
      else job.finish(summary)
      if (count) hooks.changed()
      return true
    } catch (error) {
      job.finish(t('tools.licenses.failed', { error: message(error) }), true)
      return false
    }
  }

  /**
   * Update check of one model (`modelIds`) or one folder (`folderPath`):
   * `POST updates/refresh {force: false, ...scope}`, the same Civitai request
   * as the Updates page's Check now, limited to the scope. No confirm (the
   * user picked one model or folder). One check at a time; after a 429 it
   * rests `CHECK_COOLDOWN_MS` like Check now. Progress and the result are a job
   * in the activity centre, with its toast; `checked` runs after a finished check.
   */
  async function checkUpdates(scope: UpdateCheckScope, name: string, checked?: () => void): Promise<CheckOutcome> {
    if (scopedCheck.running) {
      toasts.push(t('updates.scoped.busy'))
      return 'cooldown'
    }
    if (Date.now() < scopedCheck.restUntil) {
      toasts.warning(t('updates.scoped.rateLimited'))
      return 'cooldown'
    }
    scopedCheck.running = true
    const job = startActivity(t('updates.scoped.job', { name }))
    const finish = (outcome: CheckOutcome, text: string, kind: 'success' | 'info' | 'warning' | 'error'): CheckOutcome => {
      job.finish(text, kind === 'error' || kind === 'warning', kind)
      return outcome
    }
    try {
      const response = await updatesApi.refresh(api.prefix, scope)
      const count = response.records?.length ?? 0
      void useUpdatesSummary().refreshLikelyCounts({ force: true })
      checked?.()
      return finish('done', count ? t('updates.scoped.found', { name, count }) : t('updates.scoped.none', { name }), 'success')
    } catch (error) {
      const status = error instanceof ApiError ? error.status : null
      const payload = error instanceof ApiError ? (error.payload as { status?: string } | null) : null
      if (payload && typeof payload === 'object' && payload.status === 'cancelled') return finish('stopped', t('updates.checkStopped'), 'info')
      if (status === 429) {
        scopedCheck.restUntil = Date.now() + CHECK_COOLDOWN_MS
        return finish('rate_limited', t('updates.scoped.rateLimited'), 'warning')
      }
      if (status === 503 || status === 0) return finish('offline', t('updates.backendOffline'), 'warning')
      return finish('error', t('updates.checkFailed', { message: message(error) }), 'error')
    } finally {
      scopedCheck.running = false
    }
  }

  return {
    checkUpdates,
    setNsfwLevel,
    refreshFromCivitai,
    relink,
    linkSource,
    replacePreview,
    previewTemplate,
    applyTemplate,
    createFolder,
    renameFolder,
    deleteFolder,
    forgetFolder,
    unexclude,
    fetchAll,
    fetchMissingPreviews,
    refreshMetadata,
    fetchMissingLicenses,
  }
}

export type ModelTools = ReturnType<typeof useModelTools>
