/**
 * Backups: the stored snapshots, "Download a backup now" and the
 * restore, which needs the typed confirm word (checked again here, not only in
 * the dialog). The server stores a pre-restore snapshot before it changes
 * anything and applies the settings without a restart.
 */

import { ref, shallowRef } from 'vue'
import { backupApi, saveBlob } from '@/api/maintenance'
import { useToasts } from '@/composables/useFeedback'
import { filenameFromDisposition, normaliseBackupStatus, restoreConfirmed, validateBackupFile, type BackupStatus } from '@/utils/maintenance'
import { formatBytes } from '@/utils/format'
import { t } from '@/i18n'

export function useBackups() {
  const toasts = useToasts()
  const status = shallowRef<BackupStatus | null>(null)
  const loading = ref(false)
  const busy = ref<string | null>(null)
  const error = ref<string | null>(null)

  async function load(): Promise<void> {
    loading.value = true
    error.value = null
    try {
      status.value = normaliseBackupStatus(await backupApi.status())
    } catch (err) {
      error.value = (err as Error).message
    } finally {
      loading.value = false
    }
  }

  /** Builds a fresh snapshot and downloads it; nothing is kept on the server. */
  async function exportNow(): Promise<boolean> {
    busy.value = 'export'
    try {
      const { blob, disposition } = await backupApi.export()
      const name = filenameFromDisposition(disposition, 'moobox-lm-backup.zip')
      saveBlob(blob, name)
      toasts.success(t('backups.exported', { name, size: formatBytes(blob.size) }))
      return true
    } catch (err) {
      toasts.error(t('backups.exportFailed', { error: (err as Error).message }))
      return false
    } finally {
      busy.value = null
    }
  }

  /** Replaces the live user state; only after the typed confirm. */
  async function restore(file: File | null, typed: string): Promise<boolean> {
    const invalid = validateBackupFile(file)
    if (invalid) {
      error.value = invalid
      return false
    }
    if (!restoreConfirmed(typed)) {
      error.value = t('backups.typeToConfirm')
      return false
    }
    busy.value = 'restore'
    error.value = null
    try {
      const result = await backupApi.restore(file!)
      const lines = [t('backups.restored', { count: result.restored_files ?? 0 })]
      if (result.recipes || result.characters || result.designs || result.styles) lines.push(t('backups.restoredLibrary', { recipes: result.recipes ?? 0, characters: result.characters ?? 0, designs: result.designs ?? 0, styles: result.styles ?? 0 }))
      if (result.skipped_files) lines.push(t('backups.restoredSkipped', { count: result.skipped_files }))
      toasts[result.skipped_files ? 'warning' : 'success'](lines.join('\n'))
      await load()
      return true
    } catch (err) {
      error.value = t('backups.restoreFailed', { error: (err as Error).message })
      return false
    } finally {
      busy.value = null
    }
  }

  async function openFolder(): Promise<void> {
    try {
      const result = await backupApi.openFolder()
      if (result.mode === 'clipboard' && result.path) toasts.push(t('examples.pathIs', { path: result.path }))
      else toasts.brief(t('examples.folderOpened'))
    } catch (err) {
      toasts.error(t('examples.openFailed', { error: (err as Error).message }))
    }
  }

  return { status, loading, busy, error, load, exportNow, restore, openFolder }
}
