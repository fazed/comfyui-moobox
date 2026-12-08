/**
 * Metadata storage card (Settings > Library): the mode and central folder as one small save-then-migrate flow, so
 * a saved change and the move of the existing files stay together.
 *
 * 1. Save the changed keys (`POST settings`) and re-read the derived fields (resolved folder, default, in-repo).
 * 2. Dry run of the migration (`sidecars/migrate` with `dry_run`): how many files would move and clash.
 * 3. Confirm ("Move now" / "Later"). "Later" leaves the files and shows a note; "Move existing files now" repeats 2-3.
 * 4. The real run is one blocking request; while it is open the progress route is polled (the UI has no
 *    WebSocket) into an activity job, then the result dialog shows the counts and problems.
 *
 * Switching the mode saves first and migrates with `force` (the guard in the use case would otherwise refuse, the new
 * mode already matches). Changing the folder while centralized relocates from the previously resolved folder.
 */

import { computed, ref, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { settingsApi } from '@/api/endpoints'
import { sidecarApi, type SidecarDirection, type SidecarMigrationProgress, type SidecarMigrationResult } from '@/api/maintenance'
import type { SettingsMap } from '@/api/types'
import { startActivity } from '@/composables/useActivity'
import { copyText, useConfirm, useToasts } from '@/composables/useFeedback'
import { createPoller } from '@/composables/usePolling'
import { t, type MessageKey } from '@/i18n'

export type SidecarMode = 'alongside' | 'centralized'

/** Pause between the progress reads while a migration runs. */
export const SIDECAR_POLL_MS = 1000

export interface SidecarInfo {
  mode: SidecarMode
  /** The saved `sidecar_storage_path` (empty = the default folder). */
  path: string
  /** Where the central folder resolves to. */
  root: string
  isDefault: boolean
  inRepo: boolean
}

export function sidecarInfo(settings: SettingsMap): SidecarInfo {
  return {
    mode: settings.sidecar_storage_mode === 'centralized' ? 'centralized' : 'alongside',
    path: typeof settings.sidecar_storage_path === 'string' ? settings.sidecar_storage_path : '',
    root: typeof settings.sidecar_storage_root === 'string' ? settings.sidecar_storage_root : '',
    isDefault: settings.sidecar_storage_root_is_default === true,
    inRepo: settings.sidecar_storage_root_in_repo === true,
  }
}

/** A finished run that had problems comes back as HTTP 400 with the full result and no top-level `error`. */
function resultFromError(err: unknown): SidecarMigrationResult | null {
  if (!(err instanceof ApiError) || !err.payload || typeof err.payload !== 'object') return null
  const payload = err.payload as Partial<SidecarMigrationResult> & { error?: string }
  return typeof payload.direction === 'string' && !payload.error && Array.isArray(payload.errors) ? (payload as SidecarMigrationResult) : null
}

export function useSidecarStorage() {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const info = shallowRef<SidecarInfo | null>(null)
  const mode = ref<SidecarMode>('alongside')
  const path = ref('')
  const busy = ref<'saving' | 'planning' | 'migrating' | null>(null)
  const progress = ref<SidecarMigrationProgress | null>(null)
  const result = ref<SidecarMigrationResult | null>(null)
  const deferred = ref(false)
  const loadError = ref<string | null>(null)

  const dirty = computed(() => !!info.value && (mode.value !== info.value.mode || (mode.value === 'centralized' && path.value.trim() !== info.value.path)))

  function reset(): void {
    if (!info.value) return
    mode.value = info.value.mode
    path.value = info.value.path
  }

  async function load(): Promise<void> {
    loadError.value = null
    try {
      info.value = sidecarInfo(await settingsApi.get())
      reset()
    } catch (err) {
      loadError.value = (err as Error).message
    }
  }

  async function runMigration(direction: SidecarDirection, oldRoot: string, total: number): Promise<void> {
    busy.value = 'migrating'
    progress.value = null
    const job = startActivity(t('sidecar.job'), total > 0 ? total : null)
    const poller = createPoller(async () => {
      const state = await sidecarApi.status()
      progress.value = state.progress
      if (state.progress.processed !== undefined) job.progress(state.progress.processed)
    }, SIDECAR_POLL_MS)
    poller.start()
    let done: SidecarMigrationResult | null = null
    try {
      done = await sidecarApi.migrate({ direction, force: true, old_root: oldRoot || undefined })
    } catch (err) {
      done = resultFromError(err)
      if (!done) {
        job.finish(t('sidecar.migrateFailed', { error: (err as Error).message }), true)
      }
    } finally {
      poller.stop()
      busy.value = null
      progress.value = null
    }
    if (done) {
      job.finish(t(done.errors.length ? 'sidecar.jobErrors' : 'sidecar.jobDone', { moved: done.moved, errors: done.errors.length }), done.errors.length > 0)
      result.value = done
      await load()
    }
  }

  /** Dry run, confirm, run. Declining ("Later") leaves the files where they are. */
  async function offerMigration(direction: SidecarDirection, oldRoot = ''): Promise<void> {
    busy.value = 'planning'
    let plan: SidecarMigrationResult
    try {
      plan = await sidecarApi.migrate({ direction, force: true, old_root: oldRoot || undefined, dry_run: true })
    } catch (err) {
      toasts.error(t('sidecar.planFailed', { error: (err as Error).message }))
      return
    } finally {
      busy.value = null
    }
    if (!plan.moved && !plan.conflicts) {
      toasts.push(t('sidecar.nothing'))
      return
    }
    const message = `${t(`sidecar.confirm.${direction}` as MessageKey)}\n\n${t('sidecar.confirmCounts', { files: plan.moved + plan.conflicts, conflicts: plan.conflicts })}`
    const ok = await confirm({ title: t('sidecar.confirmTitle'), message, confirmLabel: t('sidecar.moveNow'), cancelLabel: t('sidecar.later') })
    if (!ok) {
      deferred.value = true
      return
    }
    deferred.value = false
    await runMigration(direction, oldRoot, plan.models_total)
  }

  /** Saves the changed keys, then offers the matching migration. */
  async function apply(): Promise<void> {
    const before = info.value
    if (!before || !dirty.value || busy.value) return
    const modeChanged = mode.value !== before.mode
    const pathChanged = mode.value === 'centralized' && path.value.trim() !== before.path
    const body: SettingsMap = {}
    if (modeChanged) body.sidecar_storage_mode = mode.value
    if (pathChanged) body.sidecar_storage_path = path.value.trim()
    busy.value = 'saving'
    try {
      await settingsApi.update(body)
    } catch (err) {
      toasts.error(t('sidecar.saveFailed', { error: (err as Error).message }))
      busy.value = null
      return
    }
    busy.value = null
    await load()
    toasts.success(t('sidecar.saved'))
    deferred.value = false
    if (modeChanged) await offerMigration(mode.value === 'centralized' ? 'to_centralized' : 'to_alongside')
    else await offerMigration('relocate_root', before.root)
  }

  /** The "Move existing files now" button: the direction follows the saved mode. */
  async function migrateNow(): Promise<void> {
    if (!info.value || busy.value) return
    await offerMigration(info.value.mode === 'centralized' ? 'to_centralized' : 'to_alongside')
  }

  async function openFolder(): Promise<void> {
    try {
      const opened = await sidecarApi.openLocation()
      if (opened.mode === 'clipboard' && opened.path) {
        const copied = await copyText(opened.path)
        toasts.push(copied ? t('sidecar.result.pathCopied') : t('sidecar.result.pathIs', { path: opened.path }))
      } else toasts.push(t('sidecar.result.folderOpened'))
    } catch (err) {
      toasts.error(t('sidecar.openFailed', { error: (err as Error).message }))
    }
  }

  return { info, mode, path, busy, progress, result, deferred, loadError, dirty, load, reset, apply, migrateNow, openFolder }
}
