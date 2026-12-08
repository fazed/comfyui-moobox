/**
 * Recipe re-match runs (global, bulk, single; strict or relaxed) and their summary.
 *
 * - Global: `POST recipes/rematch` starts a background run; the UI has no WebSocket, so
 *   `recipes/rematch-progress` is polled into an activity job with a Cancel button (a 404 means finished or
 *   never started). A 409 on start means a run is already going: the job attaches to it.
 * - Bulk: one blocking request (`recipes/rematch-bulk`); the returned recipes replace their rows.
 * - Single: `recipe/{id}/rematch`.
 * A run that did something opens the summary dialog (hosted in App.vue); a no-op only gets a toast.
 * `rematchVersion` goes up when a run changed recipes, so the Recipes page reloads.
 */

import { ref, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { recipesApi, type RematchProgress } from '@/api/recipes'
import type { RecipeItem } from '@/api/types'
import { startActivity } from './useActivity'
import { useToasts } from './useFeedback'
import { createPoller } from './usePolling'
import { isNoop, toSummary, type RematchSummary } from '@/utils/rematch'
import { t } from '@/i18n'

/** Pause between the progress reads of a global run. */
export const REMATCH_POLL_MS = 1000
/** Reads that may answer 404 (the run's first progress is not stored yet) before the run counts as finished. */
const MISSES_BEFORE_START = 3
const MAX_READ_FAILURES = 5

export const rematchSummary = shallowRef<RematchSummary | null>(null)
export const rematchVersion = ref(0)
export const globalRunning = ref(false)
/** A blocking request (bulk or single) is open. */
const busy = ref(false)

const message = (error: unknown) => (error as Error)?.message || t('common.error')
const conflict = (error: unknown) => error instanceof ApiError && error.status === 409

function announce(summary: RematchSummary): void {
  const toasts = useToasts()
  if (summary.matchedEntries || summary.matchedRecipes) rematchVersion.value += 1
  if (isNoop(summary)) toasts.success(t('rematch.noop', { recipes: summary.total }))
  else rematchSummary.value = summary
}

/** Follows the running global run to its end. */
function follow(): void {
  if (globalRunning.value) return
  globalRunning.value = true
  const job = startActivity(t('rematch.job'), null, () => void cancelGlobal())
  let seen = false
  let misses = 0
  let failures = 0
  const finish = (text: string, failed = false) => {
    poller.stop()
    globalRunning.value = false
    job.finish(text, failed)
  }
  const poller = createPoller(async () => {
    let progress: RematchProgress | null
    try {
      progress = await recipesApi.rematchProgress()
    } catch (error) {
      if (++failures >= MAX_READ_FAILURES) {
        finish(t('rematch.failed', { error: message(error) }), true)
      }
      return
    }
    failures = 0
    if (!progress) {
      if (!seen && ++misses < MISSES_BEFORE_START) return
      finish(t('rematch.finishedUnknown'))
      rematchVersion.value += 1
      return
    }
    seen = true
    if (progress.status === 'started' || progress.status === 'processing') {
      const total = progress.total ?? 0
      const current = progress.current ?? 0
      job.progress(current, { total, detail: total ? t('rematch.progress', { current, total, name: progress.recipe_name ?? '' }).trim() : '' })
    } else if (progress.status === 'error') {
      finish(t('rematch.failed', { error: progress.error ?? t('common.error') }), true)
    } else {
      const summary = toSummary('global', progress, { cancelled: progress.status === 'cancelled' })
      finish(t(summary.cancelled ? 'rematch.jobCancelled' : 'rematch.jobDone', { entries: summary.matchedEntries, recipes: summary.matchedRecipes }))
      announce(summary)
    }
  }, REMATCH_POLL_MS)
  poller.start()
}

async function cancelGlobal(): Promise<void> {
  try {
    await recipesApi.cancelRematch()
  } catch (error) {
    useToasts().error(t('rematch.cancelFailed', { error: message(error) }))
  }
}

export function useRematch() {
  const toasts = useToasts()

  async function runGlobal(relaxed: boolean): Promise<void> {
    try {
      await recipesApi.rematchAll(relaxed)
    } catch (error) {
      if (!conflict(error)) {
        toasts.error(t('rematch.failed', { error: message(error) }))
        return
      }
      toasts.push(t('rematch.running'))
    }
    follow()
  }

  /** The recipes of the answer replace their rows through `patched`. Resolves false when the request failed. */
  async function runBulk(recipes: RecipeItem[], relaxed: boolean, patched: (recipes: RecipeItem[]) => void): Promise<boolean> {
    busy.value = true
    try {
      const result = await recipesApi.rematchBulk(
        recipes.map((recipe) => recipe.id),
        relaxed,
      )
      const changed = result.recipes ?? []
      if (changed.length) patched(changed)
      announce(toSummary('bulk', result, { total: result.total ?? recipes.length, recipes: changed }))
      return true
    } catch (error) {
      toasts.error(conflict(error) ? t('rematch.running') : t('rematch.failed', { error: message(error) }))
      return false
    } finally {
      busy.value = false
    }
  }

  /** One recipe: the short toast as before, the summary only when there is something to review. Resolves true on success. */
  async function runSingle(recipe: RecipeItem, relaxed: boolean): Promise<boolean> {
    busy.value = true
    try {
      const result = await recipesApi.rematch(recipe.id, relaxed)
      const summary = toSummary('single', result, { total: 1, recipes: result.recipe ? [result.recipe] : [recipe] })
      if (summary.l4Matches.length || summary.errors) announce(summary)
      else toasts.success(t('recipes.rematch.done', { matched: summary.matchedEntries, unresolved: summary.unresolvedEntries }))
      return true
    } catch (error) {
      toasts.error(conflict(error) ? t('rematch.running') : t('recipes.rematch.failed', { error: message(error) }))
      return false
    } finally {
      busy.value = false
    }
  }

  return { busy, globalRunning, runGlobal, runBulk, runSingle }
}
