/**
 * Activity centre: one list of what is running, built from state the UI
 * already has (no extra polling of its own):
 *   - the library scan of a manual refresh (useRefresh),
 *   - the download queue (useDownloadQueue, kept fresh by the rail),
 *   - the library-wide example-image download (useExampleDownload),
 *   - client-side jobs registered with `startActivity` (bulk loops, fetch all),
 * plus this session's messages (the toast history). Finished jobs stay listed
 * with their summary (the last JOB_HISTORY); memory only.
 *
 * A job of `startActivity` also is one toast: it shows the progress (and
 * Cancel) while the job runs and is replaced by the summary when it ends, so
 * callers send no "running" or result toast of their own.
 */
import { computed, ref } from 'vue'
import type { IconName } from '@/components/icons'
import { useDownloadQueue } from './useDownloadQueue'
import { useExampleDownload } from './useExampleImages'
import { useToasts, type ToastKind } from './useFeedback'
import { useRefresh } from './useRefresh'
import { t } from '@/i18n'

export type ActivityStatus = 'running' | 'paused' | 'done' | 'failed'

export interface ActivityEntry {
  id: string
  icon: IconName
  label: string
  detail: string
  status: ActivityStatus
  /** 0-100, or null while the amount of work is unknown. */
  percent: number | null
  /** Page that shows more (the Downloads page). */
  to?: string
  /** Stops the work (jobs that can be cancelled); the panel shows a Cancel button while it runs. */
  cancel?: () => void
}

interface Job {
  id: number
  label: string
  done: number
  total: number | null
  status: ActivityStatus
  summary: string
  detail: string
  cancel?: () => void
}

export const JOB_HISTORY = 10
const jobs = ref<Job[]>([])
let nextJob = 1

/** Registers a running job; `total` null = no progress count (a single long request); `cancel` adds a Cancel button. */
export function startActivity(label: string, total: number | null = null, cancel?: () => void) {
  const id = nextJob++
  const toasts = useToasts()
  const toast = toasts.track(label, cancel)
  jobs.value = [{ id, label, done: 0, total, status: 'running' as const, summary: '', detail: '', cancel }, ...jobs.value].slice(0, JOB_HISTORY)
  const update = (patch: Partial<Job>) => (jobs.value = jobs.value.map((job) => (job.id === id ? { ...job, ...patch } : job)))
  return {
    /** `extra.total` fills in a count that was unknown at the start; `extra.detail` replaces the count line. */
    progress: (done: number, extra: { total?: number; detail?: string } = {}) => {
      update({ done, ...extra })
      const job = jobs.value.find((entry) => entry.id === id)
      if (job) toasts.progress(toast, jobEntry(job).percent, jobEntry(job).detail)
    },
    /** Ends the job; the summary replaces the progress toast (`kind` when it is neither a plain success nor an error). */
    finish: (summary: string, failed = false, kind: ToastKind = failed ? 'error' : 'success') => {
      update({ status: failed ? 'failed' : 'done', summary })
      toasts.dismiss(toast)
      if (summary) toasts.push(summary, kind)
    },
  }
}

function jobEntry(job: Job): ActivityEntry {
  const counted = job.total !== null && job.total > 0
  return {
    id: `job-${job.id}`,
    icon: job.status === 'failed' ? 'alert' : job.status === 'done' ? 'check' : 'refresh',
    label: job.label,
    detail: job.summary || job.detail || (counted ? t('activity.count', { done: job.done, total: job.total ?? 0 }) : ''),
    status: job.status,
    percent: job.status === 'running' ? (counted ? Math.round((job.done / (job.total ?? 1)) * 100) : null) : 100,
    cancel: job.status === 'running' ? job.cancel : undefined,
  }
}

export function useActivity() {
  const refresh = useRefresh()
  const { active, waiting, paused } = useDownloadQueue()
  const examples = useExampleDownload()
  const { history, unread, markRead, act, clearHistory } = useToasts()

  const entries = computed<ActivityEntry[]>(() => {
    const out: ActivityEntry[] = []
    if (refresh.phase.value === 'scanning') {
      out.push({ id: 'scan', icon: 'reload', label: t('activity.scan'), detail: '', status: 'running', percent: null })
    }
    const queued = active.value.length + waiting.value.length
    if (queued) {
      const progress = active.value.map((item) => (typeof item.progress === 'number' ? item.progress : 0))
      out.push({
        id: 'downloads',
        icon: paused.value ? 'pause' : 'download',
        label: t('activity.downloads'),
        detail: paused.value ? t('topbar.queuePaused') : t('topbar.queue', { active: active.value.length, queued: waiting.value.length }),
        status: paused.value ? 'paused' : 'running',
        percent: progress.length ? Math.round(progress.reduce((sum, value) => sum + value, 0) / progress.length) : null,
        to: '/downloads',
      })
    }
    const example = examples.status.value
    if (example.downloading) {
      out.push({
        id: 'examples',
        icon: 'image',
        label: t('activity.examples'),
        detail: t('examples.progress', { completed: example.completed, total: example.total }),
        status: example.state === 'paused' ? 'paused' : 'running',
        percent: example.total ? example.percent : null,
      })
    }
    return [...out, ...jobs.value.map(jobEntry)]
  })

  /** Work in progress (the rail shows the count on its Activity button). */
  const running = computed(() => entries.value.filter((entry) => entry.status === 'running' || entry.status === 'paused').length)

  /** Finished jobs can be cleared; running ones stay. */
  const finished = computed(() => jobs.value.some((job) => job.status === 'done' || job.status === 'failed'))
  const clearFinished = () => (jobs.value = jobs.value.filter((job) => job.status === 'running'))

  return { entries, running, finished, clearFinished, history, unread, markRead, act, clearHistory, loadExamples: examples.init }
}
