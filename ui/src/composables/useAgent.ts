/**
 * Agent skills (AI metadata enrichment). One skill exists: `enrich_hf_metadata` reads the model-source page of
 * each linked model and fills in description, base model, tags and trigger words with the configured LLM.
 *
 * `POST agent/execute/{skill}` answers at once and the run goes on in the backend; the UI has no
 * WebSocket, so `GET agent/status` (the last progress of the current or most recent run, plus whether an LLM is
 * configured) is polled into an activity job. Its Cancel button asks the backend to stop after the model in work
 * (`POST agent/cancel`); one run at a time (409). `agentVersion` goes up when a run changed models, so the open library reloads.
 * Module-level state: a run survives the page that started it, and the next page attaches to it.
 */

import { ref } from 'vue'
import { agentApi, type AgentStatus } from '@/api/endpoints'
import { ApiError } from '@/api/http'
import type { ModelItem } from '@/api/types'
import { startActivity } from './useActivity'
import { useToasts, type ToastKind } from './useFeedback'
import { createPoller } from './usePolling'
import { t } from '@/i18n'

export const ENRICH_SKILL = 'enrich_hf_metadata'
export const AGENT_POLL_MS = 1500
const MAX_READ_FAILURES = 5

/** null until the status was read once. */
export const llmConfigured = ref<boolean | null>(null)
export const agentRunning = ref(false)
export const agentVersion = ref(0)

const message = (error: unknown) => (error as Error)?.message || t('common.error')
const baseName = (path: string) => path.replace(/\\/g, '/').split('/').pop() ?? path

/** Reads the status once; a run that is going on (started elsewhere or before a page change) is attached to. */
export async function loadAgentStatus(): Promise<AgentStatus | null> {
  try {
    const status = await agentApi.status()
    llmConfigured.value = !!status.llm_configured
    if (status.running) follow(status.total)
    return status
  } catch {
    return null
  }
}

/** Follows the running run to its end in one activity job. */
function follow(total: number): void {
  if (agentRunning.value) return
  agentRunning.value = true
  const toasts = useToasts()
  const job = startActivity(t('agent.job'), total || null, () => {
    agentApi.cancel().catch((error) => toasts.error(t('agent.cancelFailed', { error: message(error) })))
  })
  let failures = 0
  const finish = (text: string, failed = false, kind?: ToastKind) => {
    poller.stop()
    agentRunning.value = false
    job.finish(text, failed, kind)
  }
  const poller = createPoller(async () => {
    let status: AgentStatus
    try {
      status = await agentApi.status()
    } catch (error) {
      if (++failures >= MAX_READ_FAILURES) {
        finish(t('agent.failed', { error: message(error) }), true)
      }
      return
    }
    failures = 0
    if (status.running) {
      const name = status.current_path ? baseName(status.current_path) : ''
      job.progress(status.processed, { total: status.total, detail: t('agent.progress', { processed: status.processed, total: status.total, name }).trim() })
    } else if (status.status === 'completed') {
      const summary = t('agent.done', { updated: status.updated_paths.length, skipped: status.skipped, failed: status.errors.length })
      if (status.errors.length) finish(`${summary} ${status.errors[0]}`, status.success === 0, 'warning')
      else finish(summary)
      if (status.updated_paths.length) agentVersion.value += 1
    } else {
      const text = t('agent.failed', { error: status.error || t('common.error') })
      finish(text, true)
    }
  }, AGENT_POLL_MS)
  poller.start()
}

export function useAgent() {
  const toasts = useToasts()

  /** Starts the skill on the models (the caller already confirmed). Resolves true when a run is going on. */
  async function enrich(items: ModelItem[]): Promise<boolean> {
    try {
      await agentApi.execute(
        ENRICH_SKILL,
        items.map((item) => item.file_path),
      )
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) toasts.push(t('agent.running'))
      else {
        if (error instanceof ApiError && error.status === 400) llmConfigured.value = false
        toasts.error(t('agent.startFailed', { error: message(error) }))
        return false
      }
    }
    follow(items.length)
    return true
  }

  return { llmConfigured, agentRunning, enrich, load: loadAgentStatus }
}
