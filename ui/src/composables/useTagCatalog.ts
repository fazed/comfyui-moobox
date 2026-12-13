/**
 * The tag catalog of the Tag Explorer: its status, the download and build, and the removal. Both actions ask
 * first. The build request blocks until the catalog is in place; meanwhile its progress is read from
 * `download-progress/{id}` into an activity job. A build that this page did not start (another tab, or a reload
 * while it ran) is followed through the status route until it ends.
 */

import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { modelSourcesApi } from '@/api/endpoints'
import { tagsApi, type TagBuildStage, type TagCatalogStatus } from '@/api/tags'
import { startActivity } from '@/composables/useActivity'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { createPoller } from '@/composables/usePolling'
import { formatSpeed } from '@/utils/format'
import { t } from '@/i18n'

/** Pause between the progress reads of a running build. */
export const TAG_CATALOG_POLL_MS = 1500

export interface TagBuildProgress {
  stage: TagBuildStage | null
  /** Null while the stage has no percentage (a build this page only watches). */
  percent: number | null
}

export function stageLabel(stage: string | null | undefined): string {
  return stage === 'wiki' || stage === 'taxonomy' || stage === 'building' ? t(`tagCatalog.stage.${stage}`) : t('tagCatalog.stage.starting')
}

export function useTagCatalog() {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const status = shallowRef<TagCatalogStatus | null>(null)
  const busy = ref<'build' | 'remove' | null>(null)
  const progress = ref<TagBuildProgress>({ stage: null, percent: null })
  const error = ref<string | null>(null)

  const watcher = createPoller(() => load(), TAG_CATALOG_POLL_MS)
  onBeforeUnmount(watcher.stop)

  async function load(): Promise<void> {
    try {
      status.value = await tagsApi.status()
      error.value = null
    } catch (err) {
      error.value = (err as Error).message
    }
    if (busy.value === 'build') return
    if (status.value?.state === 'building') {
      progress.value = { stage: status.value.stage, percent: null }
      watcher.start()
    } else {
      watcher.stop()
    }
  }

  /** The search answered `no_catalog`: the catalog went away since the status was read. */
  function markMissing(): void {
    if (status.value) status.value = { ...status.value, state: 'missing' }
  }

  async function build(): Promise<boolean> {
    const message = t('tagCatalog.buildMessage', { path: status.value?.path ?? '' })
    if (!(await confirm({ title: t('tagCatalog.buildTitle'), message, confirmLabel: t('tagCatalog.buildConfirm') }))) return false
    busy.value = 'build'
    progress.value = { stage: null, percent: null }
    const downloadId = `tag_catalog_${Date.now()}`
    const job = startActivity(t('tagCatalog.job'))
    const poller = createPoller(async () => {
      try {
        const read = await modelSourcesApi.downloadProgress(downloadId)
        const percent = Math.round(read.progress ?? 0)
        progress.value = { stage: (read.stage as TagBuildStage | undefined) ?? null, percent }
        job.progress(0, { detail: [stageLabel(read.stage), `${percent}%`, read.bytes_per_second ? formatSpeed(read.bytes_per_second) : ''].filter(Boolean).join(' · ') })
      } catch {
        /* 404 before the build starts and after it ended: keep the last line */
      }
    }, TAG_CATALOG_POLL_MS)
    poller.start()
    try {
      await tagsApi.build(downloadId)
      job.finish(t('tagCatalog.built'))
      return true
    } catch (err) {
      job.finish(t('tagCatalog.buildFailed', { error: (err as Error).message }), true)
      return false
    } finally {
      poller.stop()
      busy.value = null
      await load()
    }
  }

  async function remove(): Promise<boolean> {
    if (!(await confirm({ title: t('tagCatalog.removeTitle'), message: t('tagCatalog.removeMessage'), confirmLabel: t('tagCatalog.removeConfirm'), danger: true }))) return false
    busy.value = 'remove'
    try {
      await tagsApi.remove()
      toasts.success(t('tagCatalog.removed'))
      await load()
      return true
    } catch (err) {
      toasts.error(t('tagCatalog.removeFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  return { status, busy, progress, error, load, markMissing, build, remove }
}
