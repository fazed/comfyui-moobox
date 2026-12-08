/**
 * Downloads from a model source repository (Hugging Face, ModelScope, OpenModelDB).
 *
 * `useSourceDownload` is the dialog state: the repository's weight files (`model-source-files`, a bare array),
 * the selection and the destination. `runSourceDownloads` is the run itself: `download-model-source` blocks until
 * the file is on disk and is not part of the download queue, so there is one request per file, one after the
 * other, and the transfer is followed by polling `download-progress/{id}` (the store the classic WebSocket
 * reads) into one activity job. The run lives outside the dialog, so closing the dialog does not stop it.
 */

import { computed, ref } from 'vue'
import { createModelApi, modelSourcesApi, type ModelSourceFile } from '@/api/endpoints'
import type { FolderTree, ModelPrefix, SettingsMap } from '@/api/types'
import { startActivity } from './useActivity'
import { createPoller } from './usePolling'
import { MODEL_SOURCE_SITES, type SourceDownloadTarget } from '@/utils/modelSources'
import { cleanFolder, singularOf } from '@/utils/downloads'
import { formatSpeed } from '@/utils/format'
import { flattenFolderTree, validateNewFolder } from '@/utils/modelActions'
import { t } from '@/i18n'

/** Pause between the progress reads of the running file. */
export const SOURCE_POLL_MS = 1000

const message = (error: unknown) => (error as Error)?.message || t('common.error')
const baseName = (path: string) => path.replace(/\\/g, '/').split('/').pop() ?? path

export interface SourceDownloadPlan {
  target: SourceDownloadTarget
  filenames: string[]
  root: string
  /** Folder below the root; ignored with `repoFolder`. */
  folder: string
  /** The site's own layout `<site>/<owner>/<repo>` (the backend's `use_default_paths`). */
  repoFolder: boolean
}

/** Runs the plan as one activity job. Resolves with the number of files that are on disk. */
export async function runSourceDownloads(plan: SourceDownloadPlan): Promise<number> {
  const { target, filenames } = plan
  const job = startActivity(t('source.job', { repo: target.repo }), filenames.length)
  let done = 0
  const failures: string[] = []
  for (const [index, filename] of filenames.entries()) {
    const downloadId = `lm-ui-source-${Date.now().toString(36)}-${index}`
    const name = baseName(filename)
    const counts = { name, current: index + 1, total: filenames.length }
    job.progress(done, { detail: t('source.jobFile', counts) })
    const poller = createPoller(async () => {
      try {
        const progress = await modelSourcesApi.downloadProgress(downloadId)
        const state =
          progress.status === 'metadata'
            ? t('source.jobMetadata')
            : [`${Math.round(progress.progress ?? 0)}%`, progress.bytes_per_second ? formatSpeed(progress.bytes_per_second) : ''].filter(Boolean).join(' · ')
        job.progress(done, { detail: t('source.jobFileState', { ...counts, state }) })
      } catch {
        /* 404 before the first byte and after the end: keep the last line */
      }
    }, SOURCE_POLL_MS)
    poller.start()
    try {
      await modelSourcesApi.download({
        platform: target.platform,
        repo: target.repo,
        filename,
        revision: target.revision,
        model_root: plan.root,
        ...(plan.repoFolder ? { use_default_paths: true } : { relative_path: cleanFolder(plan.folder), use_default_paths: false }),
        download_id: downloadId,
      })
      done += 1
    } catch (error) {
      failures.push(`${name}: ${message(error)}`)
    } finally {
      poller.stop()
    }
  }
  const failed = failures.length
  if (failed) job.finish(`${t('source.jobSummaryFailed', { done, failed })} ${failures[0]}`, done === 0, 'error')
  else job.finish(t('source.done', { count: done }))
  return done
}

export function useSourceDownload(target: SourceDownloadTarget, prefix: ModelPrefix, settings: () => SettingsMap | null | undefined) {
  const api = createModelApi(prefix)
  const loading = ref(true)
  const error = ref<string | null>(null)
  const files = ref<ModelSourceFile[]>([])
  const selected = ref<Set<string>>(new Set())
  const roots = ref<string[]>([])
  const root = ref('')
  const tree = ref<FolderTree>({})
  const folder = ref('')
  const repoFolder = ref(false)

  const site = MODEL_SOURCE_SITES.find((entry) => entry.platform === target.platform)
  const folders = computed(() => flattenFolderTree(tree.value))
  const folderError = computed(() => {
    if (repoFolder.value) return null
    const key = validateNewFolder(folder.value)
    return key ? t(key) : null
  })
  const selectedCount = computed(() => selected.value.size)
  const selectedBytes = computed(() => files.value.filter((file) => selected.value.has(file.filename)).reduce((sum, file) => sum + file.size, 0))
  /** The folder the files land in, as shown in the dialog (OpenModelDB has no owner/repo level). */
  const preview = computed(() => {
    if (!root.value) return ''
    const base = root.value.replace(/\\/g, '/').replace(/\/+$/, '')
    const own = target.repo.includes('/') ? target.repo : ''
    const rest = repoFolder.value ? [site?.platform ?? '', own].filter(Boolean).join('/') : cleanFolder(folder.value)
    return rest ? `${base}/${rest}` : base
  })

  async function loadTree(): Promise<void> {
    try {
      tree.value = root.value ? await api.rootFolderTree(root.value) : {}
    } catch {
      tree.value = {}
    }
  }

  async function load(): Promise<void> {
    loading.value = true
    error.value = null
    const [list, location] = await Promise.allSettled([modelSourcesApi.files(target.platform, target.repo, target.revision), api.roots()])
    if (location.status === 'fulfilled') {
      roots.value = location.value
      const preferred = String(settings()?.[`default_${singularOf(prefix)}_root`] ?? '')
      root.value = roots.value.includes(preferred) ? preferred : (roots.value[0] ?? '')
      await loadTree()
    } else error.value = message(location.reason)
    if (list.status === 'fulfilled') {
      let entries = Array.isArray(list.value) ? list.value : []
      // A file URL always names its file, even when the listing left it out.
      if (target.filename && !entries.some((file) => file.filename === target.filename)) entries = [{ filename: target.filename, size: 0 }, ...entries]
      files.value = entries
      selected.value = new Set(target.filename ? [target.filename] : [])
      if (!entries.length) error.value = t('source.noFiles')
    } else error.value = message(list.reason)
    loading.value = false
  }

  async function setRoot(value: string): Promise<void> {
    root.value = value
    folder.value = ''
    await loadTree()
  }

  function toggle(filename: string, on: boolean): void {
    const next = new Set(selected.value)
    if (on) next.add(filename)
    else next.delete(filename)
    selected.value = next
  }

  function selectAll(on: boolean): void {
    selected.value = on ? new Set(files.value.map((file) => file.filename)) : new Set()
  }

  /** Starts the run in the activity centre; returns its plan, or null when nothing can start. */
  function start(): SourceDownloadPlan | null {
    if (!root.value || folderError.value || !selected.value.size) return null
    const plan: SourceDownloadPlan = {
      target,
      filenames: files.value.filter((file) => selected.value.has(file.filename)).map((file) => file.filename),
      root: root.value,
      folder: folder.value,
      repoFolder: repoFolder.value,
    }
    void runSourceDownloads(plan)
    return plan
  }

  return { loading, error, files, selected, roots, root, folder, folders, repoFolder, folderError, selectedCount, selectedBytes, preview, load, setRoot, toggle, selectAll, start }
}
