/**
 * First run (a fresh install): while the backend answers `awaiting_first_scan` the library pages show the welcome
 * panel instead of the grid. Start posts the storage choice and the scan starts; Not now posts `defer` and the
 * libraries show their empty state with "Scan". The scan is followed by polling `init-status` (it carries a state,
 * not a percentage), as a job in the activity centre; a second browser sees the same state through the same polling.
 * After the scan this client watched: one prompt to fetch metadata (once, through the backend's
 * `bulk_fetch_prompt_pending` flag, only when models are eligible), then one toast offering the Help tour.
 */

import { computed, ref, shallowRef } from 'vue'
import { createModelApi, settingsApi } from '@/api/endpoints'
import { firstRunApi, systemApi, type FirstRunInfo } from '@/api/maintenance'
import { startActivity } from '@/composables/useActivity'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useHelpDialog } from '@/composables/useHelpDialog'
import { createPoller } from '@/composables/usePolling'
import { FIRST_SCAN_POLL_MS } from '@/utils/libraryScan'
import { readStorage, writeStorage } from '@/utils/storage'
import { t } from '@/i18n'

export type FirstRunPhase = 'unknown' | 'welcome' | 'scanning' | 'failed' | 'done'
export interface StorageChoice {
  mode: 'alongside' | 'centralized'
  path: string
}

export const TOUR_OFFERED_KEY = 'lm-ui.tour-offered'
/** Page types of `metadata-fetch-candidates` that have a fetch-all (models with a Civitai identity). */
const FETCH_TYPES = ['loras', 'checkpoints', 'embeddings'] as const

const phase = ref<FirstRunPhase>('unknown')
const info = shallowRef<FirstRunInfo | null>(null)
const details = ref('')
let scanJob: ReturnType<typeof startActivity> | null = null
/** True once this client saw the scan run: only then the follow-ups are offered. */
let watchedScan = false

const poller = createPoller(async () => {
  const state = await systemApi.initStatus('')
  if (state.status === 'initializing') {
    if (phase.value === 'welcome') beginScan()
    details.value = state.details ?? ''
  } else if (state.status === 'error') {
    scanJob?.finish(state.details ?? '', true)
    scanJob = null
    details.value = state.details ?? ''
    phase.value = 'failed'
    poller.stop()
  } else if (state.status === 'complete') {
    poller.stop()
    await endScan()
  }
}, FIRST_SCAN_POLL_MS)

function beginScan(): void {
  watchedScan = true
  phase.value = 'scanning'
  scanJob ??= startActivity(t('welcome.job'))
}

async function endScan(): Promise<void> {
  const watched = watchedScan
  scanJob?.finish(t('welcome.jobDone'))
  scanJob = null
  watchedScan = false
  phase.value = 'done'
  if (watched) await followUps()
}

/** Offers the one-shot metadata fetch, then the tour. Neither may break the page. */
async function followUps(): Promise<void> {
  try {
    const settings = await settingsApi.get()
    if (settings.bulk_fetch_prompt_pending === true) {
      const counts = await firstRunApi.fetchCandidates()
      const types = FETCH_TYPES.filter((type) => (counts[type] ?? 0) > 0)
      const total = types.reduce((sum, type) => sum + counts[type], 0)
      if (total > 0) {
        await settingsApi.update({ bulk_fetch_prompt_pending: false })
        const ok = await useConfirm().confirm({
          title: t('welcome.fetch.title'),
          message: t('welcome.fetch.message', { count: total }),
          confirmLabel: t('welcome.fetch.confirm'),
          cancelLabel: t('welcome.fetch.later'),
        })
        if (ok) await fetchMetadata(types)
      }
    }
  } catch {
    /* the prompt is an extra: a failing read just skips it */
  }
  if (readStorage(TOUR_OFFERED_KEY) === null) {
    writeStorage(TOUR_OFFERED_KEY, '1')
    useToasts().push(t('welcome.tour.toast'), 'info', { action: { label: t('welcome.tour.action'), run: () => useHelpDialog().open('tour') } })
  }
}

async function fetchMetadata(types: readonly (typeof FETCH_TYPES)[number][]): Promise<void> {
  const job = startActivity(t('welcome.fetch.job'))
  let updated = 0
  let processed = 0
  try {
    for (const type of types) {
      const result = await createModelApi(type).fetchAllCivitai()
      updated += result.updated ?? 0
      processed += result.processed ?? 0
    }
    const summary = t('tools.fetchAll.done', { updated, processed, failed: 0 })
    job.finish(summary)
  } catch (error) {
    job.finish(t('tools.fetchAll.failed', { error: (error as Error).message }), true)
  }
}

/** Test hook: back to the state before the first check. */
export function resetFirstRunForTesting(): void {
  poller.stop()
  phase.value = 'unknown'
  info.value = null
  details.value = ''
  scanJob = null
  watchedScan = false
}

export function useFirstRun() {
  /** Asks the backend once; a failing request leaves the app usable (the connection banner reports it). */
  async function check(): Promise<void> {
    try {
      const answer = await firstRunApi.info()
      if (answer.status === 'awaiting_first_scan') {
        info.value = answer
        phase.value = 'welcome'
        poller.start()
      } else phase.value = 'done'
    } catch {
      phase.value = 'done'
    }
  }

  /** Sends the choice and starts (or defers) the scan. Resolves an error text for the form, or null. */
  async function submit(choice: StorageChoice, defer: boolean): Promise<string | null> {
    try {
      const result = await firstRunApi.start({
        sidecar_storage_mode: choice.mode,
        sidecar_storage_path: choice.mode === 'centralized' ? choice.path.trim() : '',
        defer,
      })
      if (result.status === 'scanning' || result.status === 'already_running') {
        beginScan()
        poller.start()
      } else {
        poller.stop()
        phase.value = 'done'
      }
      return null
    } catch (err) {
      return (err as Error).message
    }
  }

  return {
    phase,
    info,
    details,
    /** The welcome panel replaces the library pages in this phase. */
    gated: computed(() => phase.value === 'welcome' || phase.value === 'scanning' || phase.value === 'failed'),
    check,
    start: (choice: StorageChoice) => submit(choice, false),
    defer: (choice: StorageChoice) => submit(choice, true),
  }
}
