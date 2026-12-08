/**
 * The metadata archive database: its status, the download from the
 * address set in Settings and the removal. Both actions ask first. The download
 * request blocks until the file is checked and in place; meanwhile its progress
 * is read from `download-progress/{id}` into an activity job.
 */

import { ref, shallowRef } from 'vue'
import { modelSourcesApi } from '@/api/endpoints'
import { archiveApi } from '@/api/maintenance'
import { startActivity } from '@/composables/useActivity'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { createPoller } from '@/composables/usePolling'
import { archiveHost, normaliseArchiveStatus, type ArchiveStatus } from '@/utils/maintenance'
import { formatSpeed } from '@/utils/format'
import { t } from '@/i18n'

/** Pause between the progress reads of a running download. */
export const ARCHIVE_POLL_MS = 1500

export function useMetadataArchive() {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const status = shallowRef<ArchiveStatus | null>(null)
  const busy = ref<'download' | 'remove' | null>(null)
  const error = ref<string | null>(null)

  async function load(): Promise<void> {
    try {
      status.value = normaliseArchiveStatus(await archiveApi.status())
      error.value = null
    } catch (err) {
      error.value = (err as Error).message
    }
  }

  /** `url` is the saved archive address; its host is named in the confirm. */
  async function download(url: string): Promise<boolean> {
    const message = t('archive.downloadMessage', { host: archiveHost(url), path: status.value?.path ?? '' })
    if (!(await confirm({ title: t('archive.downloadTitle'), message, confirmLabel: t('archive.downloadConfirm') }))) return false
    busy.value = 'download'
    const downloadId = `metadata_archive_${Date.now()}`
    const job = startActivity(t('archive.job'))
    const poller = createPoller(async () => {
      try {
        const progress = await modelSourcesApi.downloadProgress(downloadId)
        const detail =
          progress.stage === 'verifying'
            ? t('archive.jobVerifying')
            : [`${Math.round(progress.progress ?? 0)}%`, progress.bytes_per_second ? formatSpeed(progress.bytes_per_second) : ''].filter(Boolean).join(' · ')
        job.progress(0, { detail })
      } catch {
        /* 404 before the transfer starts and after it ended: keep the last line */
      }
    }, ARCHIVE_POLL_MS)
    poller.start()
    try {
      await archiveApi.download(downloadId)
      job.finish(t('archive.downloaded'))
      await load()
      return true
    } catch (err) {
      job.finish(t('archive.downloadFailed', { error: (err as Error).message }), true)
      await load()
      return false
    } finally {
      poller.stop()
      busy.value = null
    }
  }

  async function remove(): Promise<boolean> {
    if (!(await confirm({ title: t('archive.removeTitle'), message: t('archive.removeMessage'), confirmLabel: t('archive.removeConfirm'), danger: true }))) return false
    busy.value = 'remove'
    try {
      await archiveApi.remove()
      toasts.success(t('archive.removed'))
      await load()
      return true
    } catch (err) {
      toasts.error(t('archive.removeFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  return { status, busy, error, load, download, remove }
}
