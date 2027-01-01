/**
 * Diagnostics: runs the read-only checks, the fixes that change
 * the server (each asks first; renaming is a danger confirm with the counts)
 * and the support bundle download.
 */

import { ref, shallowRef } from 'vue'
import { doctorApi, saveBlob, systemApi } from '@/api/maintenance'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { filenameFromDisposition, normaliseDoctor, type DoctorReport } from '@/utils/maintenance'
import { t } from '@/i18n'

/**
 * The ui_version check compares the page's version with the server's, so a
 * page kept open across an update of the pack is caught. The page reports the
 * version the server gave when it was first asked.
 */
let clientVersion: string | null = null
async function pageVersion(): Promise<string> {
  if (clientVersion === null) {
    try {
      clientVersion = (await systemApi.versionInfo()).version || ''
    } catch {
      clientVersion = ''
    }
  }
  return clientVersion
}

export function useDoctor() {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const report = shallowRef<DoctorReport | null>(null)
  const raw = shallowRef<Record<string, unknown> | null>(null)
  const loading = ref(false)
  const busy = ref<string | null>(null)
  const error = ref<string | null>(null)

  async function run(): Promise<void> {
    loading.value = true
    error.value = null
    try {
      raw.value = await doctorApi.diagnostics(await pageVersion())
      report.value = normaliseDoctor(raw.value)
    } catch (err) {
      error.value = (err as Error).message
    } finally {
      loading.value = false
    }
  }

  async function repairCache(): Promise<boolean> {
    const ok = await confirm({ title: t('doctor.repairTitle'), message: t('doctor.repairMessage'), confirmLabel: t('doctor.repairConfirm') })
    if (!ok) return false
    busy.value = 'repair-cache'
    try {
      const result = await doctorApi.repairCache()
      toasts.success(t('doctor.repaired', { count: result.repaired?.length ?? 0 }))
      await run()
      return true
    } catch (err) {
      toasts.error(t('doctor.repairFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  async function resolveConflicts(): Promise<boolean> {
    const conflicts = report.value?.conflicts ?? { groups: 0, files: 0 }
    if (!conflicts.groups) {
      toasts.push(t('doctor.noConflicts'))
      return false
    }
    const ok = await confirm({
      title: t('doctor.resolveTitle'),
      message: t('doctor.resolveMessage', { files: conflicts.files, groups: conflicts.groups }),
      confirmLabel: t('doctor.resolveConfirm'),
      danger: true,
    })
    if (!ok) return false
    busy.value = 'resolve-filename-conflicts'
    try {
      const result = await doctorApi.resolveConflicts()
      toasts.success(t('doctor.resolved', { count: result.count ?? 0 }))
      await run()
      return true
    } catch (err) {
      toasts.error(t('doctor.resolveFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  async function moveMisplaced(): Promise<boolean> {
    const { movable } = report.value?.misplaced ?? { movable: 0 }
    if (!movable) return false
    const ok = await confirm({ title: t('doctor.moveTitle'), message: t('doctor.moveMessage', { count: movable }), confirmLabel: t('doctor.moveConfirm') })
    if (!ok) return false
    busy.value = 'move-misplaced-models'
    try {
      const result = await doctorApi.moveMisplaced()
      if (result.count) toasts.success(t('doctor.moved', { count: result.count }))
      const failed = result.skipped ?? []
      if (failed.length) toasts.error(t('doctor.moveSkipped', { count: failed.length, path: failed[0].path, reason: failed[0].reason }))
      await run()
      return true
    } catch (err) {
      toasts.error(t('doctor.moveFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  async function exportBundle(): Promise<boolean> {
    busy.value = 'export'
    try {
      const { blob, disposition } = await doctorApi.exportBundle({
        summary: raw.value?.summary ?? {},
        diagnostics: raw.value?.diagnostics ?? [],
        frontend_logs: [],
        client_context: { url: location.href, user_agent: navigator.userAgent, language: navigator.language, app_version: await pageVersion() },
      })
      saveBlob(blob, filenameFromDisposition(disposition, 'moobox-lm-doctor.zip'))
      return true
    } catch (err) {
      toasts.error(t('doctor.exportFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  return { report, loading, busy, error, run, repairCache, resolveConflicts, moveMisplaced, exportBundle }
}
