/**
 * Rescan step of the browse pages' manual Refresh: reports the `scanning`
 * phase, runs the library scan (utils/libraryScan.ts) and shows its toast
 * (changes found, scan skipped, scan failed). A failed scan does not stop the
 * refresh: the page still reloads what the server has.
 *
 * `scanScope` is the folder panel's "Scan this folder" / "Scan <root>": the
 * same flow (scanner state first, 409 = busy) for one folder or root, shown
 * as a job in the activity centre and always answered with a toast. It does
 * not start while a refresh or another scoped scan runs.
 */

import { useRefresh, type RefreshContext } from './useRefresh'
import { startActivity } from './useActivity'
import { useToasts } from './useFeedback'
import { runLibraryScan, scanNotice, type ScanDeps, type ScanOutcome } from '@/utils/libraryScan'
import { t } from '@/i18n'

const countParts = {
  added: (count: number) => t('refresh.added', { count: count.toLocaleString() }),
  removed: (count: number) => t('refresh.removed', { count: count.toLocaleString() }),
}

export async function scanBeforeRefresh(context: RefreshContext, deps: ScanDeps): Promise<void> {
  if (context.silent) return
  context.setPhase('scanning')
  try {
    const outcome = await runLibraryScan(deps)
    const notice = scanNotice(outcome, countParts)
    if (notice) useToasts().push(t(notice.key, notice.params), notice.kind)
  } finally {
    context.setPhase('loading')
  }
}

let scopedScanRunning = false

/** Scans one folder or root (`name` labels the job and the toast). Resolves the outcome; `busy` when it did not start. */
export async function scanScope(name: string, deps: ScanDeps): Promise<ScanOutcome> {
  const toasts = useToasts()
  if (scopedScanRunning || useRefresh().busy.value) {
    toasts.push(t('refresh.scanBusy'))
    return { kind: 'busy' }
  }
  scopedScanRunning = true
  const job = startActivity(t('folders.scanJob', { name }))
  try {
    const outcome = await runLibraryScan(deps).catch((error: Error): ScanOutcome => ({ kind: 'failed', message: error?.message || 'Request failed' }))
    let text: string
    if (outcome.kind === 'scanned') {
      const changes = scanNotice(outcome, countParts)?.params?.changes
      text = changes ? t('folders.scanChanges', { name, changes }) : t('folders.scanNoChanges', { name })
    } else {
      const notice = scanNotice(outcome, countParts)!
      text = t(notice.key, notice.params)
    }
    job.finish(text, outcome.kind === 'failed', outcome.kind === 'failed' ? 'error' : outcome.kind === 'scanned' ? 'success' : 'info')
    return outcome
  } finally {
    scopedScanRunning = false
  }
}
