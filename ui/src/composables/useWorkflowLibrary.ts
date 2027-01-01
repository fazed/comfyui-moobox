/**
 * Actions of the Workflows library: open a workflow in ComfyUI, copy its JSON, write ComfyUI edits back and
 * restore the downloaded state. Also holds what the menus need: standalone mode (read once from
 * `GET environment`) and the workflows open in ComfyUI tabs (read each time a menu opens).
 */

import { ref } from 'vue'
import { ApiError } from '@/api/http'
import { workflowLibraryApi } from '@/api/endpoints'
import { systemApi } from '@/api/maintenance'
import type { ModelItem, WorkflowComfyState } from '@/api/types'
import { copyText, useConfirm, useToasts } from './useFeedback'
import type { WorkflowMenuState } from '@/utils/menuItems'
import { normaliseEnvironment } from '@/utils/maintenance'
import { t, type MessageKey } from '@/i18n'

/** The failure kind of a workflow request: the `error` of the answer (`not_open`, `no_source`, ...), else the message. */
export function workflowFailureKind(error: unknown): string {
  const payload = error instanceof ApiError ? (error.payload as { error?: unknown } | undefined) : undefined
  return typeof payload?.error === 'string' ? payload.error : (error as Error).message
}

const UPDATE_FAILURES: Record<string, MessageKey> = {
  not_open: 'workflows.update.notOpen',
  timeout: 'workflows.update.timeout',
}
const OPEN_FAILURES: Record<string, MessageKey> = {
  'Standalone Mode Active': 'workflows.open.standalone',
  'Workflow management is disabled': 'workflows.open.disabled',
  not_a_workflow: 'workflows.open.notAWorkflow',
}
const RESTORE_FAILURES: Record<string, MessageKey> = {
  no_source: 'workflows.restore.noSource',
  download_failed: 'workflows.restore.downloadFailed',
}

export function useWorkflowLibrary(onChanged: () => void) {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const standalone = ref(false)
  const states = ref<WorkflowComfyState[]>([])

  async function loadEnvironment(): Promise<void> {
    try {
      standalone.value = normaliseEnvironment(await systemApi.environment()).standalone
    } catch {
      standalone.value = false
    }
  }

  /** Re-read the ComfyUI tabs; unavailable (older backend, no ComfyUI) leaves every workflow "not open". */
  async function refreshStates(): Promise<void> {
    try {
      states.value = await workflowLibraryApi.comfyState()
    } catch {
      states.value = []
    }
  }

  function menuState(item: ModelItem): WorkflowMenuState {
    const open = states.value.filter((entry) => entry.file_path === item.file_path)
    return { standalone: standalone.value, comfy: open.some((entry) => entry.dirty) ? 'dirty' : open.length ? 'clean' : 'notOpen' }
  }

  const failure = (messages: Record<string, MessageKey>, fallback: MessageKey, error: unknown) =>
    t(messages[workflowFailureKind(error)] ?? fallback, { message: (error as Error).message })

  async function open(item: ModelItem, discard = false): Promise<void> {
    try {
      await workflowLibraryApi.open(item.file_path, discard)
      toasts.success(t('workflows.open.done'))
    } catch (error) {
      if (!discard && workflowFailureKind(error) === 'unsaved_changes') {
        const agreed = await confirm({ title: t('workflows.open.discardTitle'), message: t('workflows.open.discardMessage', { name: item.model_name }), confirmLabel: t('workflows.open.discardConfirm'), danger: true })
        return agreed ? open(item, true) : undefined
      }
      toasts.error(failure(OPEN_FAILURES, 'workflows.open.failed', error))
    }
  }

  async function copy(item: ModelItem): Promise<void> {
    try {
      const workflow = await workflowLibraryApi.content(item.file_path)
      if (await copyText(JSON.stringify(workflow))) toasts.success(t('workflows.copy.done'))
      else toasts.error(t('common.copyFailed'))
    } catch (error) {
      toasts.error(t('workflows.copy.failed', { message: (error as Error).message }))
    }
  }

  async function update(item: ModelItem): Promise<void> {
    try {
      await workflowLibraryApi.updateFromComfy(item.file_path)
      toasts.success(t('workflows.update.done'))
      onChanged()
    } catch (error) {
      const kind = workflowFailureKind(error)
      if (kind === 'no_changes') toasts.push(t('workflows.update.noChanges'))
      else if (kind === 'cancelled') toasts.push(t('workflows.update.cancelled'))
      else toasts.error(failure(UPDATE_FAILURES, 'workflows.update.failed', error))
    }
  }

  async function restore(item: ModelItem): Promise<void> {
    if (!(await confirm({ title: t('workflows.restore.title'), message: t('workflows.restore.message'), confirmLabel: t('workflows.restore.confirm'), danger: true }))) return
    try {
      await workflowLibraryApi.restore(item.file_path)
      toasts.success(t('workflows.restore.done'))
      onChanged()
    } catch (error) {
      toasts.error(failure(RESTORE_FAILURES, 'workflows.restore.failed', error))
    }
  }

  return { standalone, loadEnvironment, refreshStates, menuState, open, copy, update, restore }
}
