/**
 * Downloads page and aria2c: the aria2c fallback notice from `worker.engine_fallback` and the aria2 label of rows moved by aria2c.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { setFetch } from '@/api/http'
import type { QueueItem, QueueWorkerState } from '@/api/types'
import { useDownloadQueue } from '@/composables/useDownloadQueue'
import DownloadsPage from '@/pages/DownloadsPage.vue'
import { routes } from '@/router'
import { t } from '@/i18n'

const FALLBACK = 'aria2c was not found on the PATH; using the built-in downloader.'

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

let servedWorker: QueueWorkerState

function backend(worker: QueueWorkerState, queue: QueueItem[] = [], history: QueueItem[] = []) {
  servedWorker = worker
  const fetchMock = vi.fn(async (input: string) => {
    const path = input.split('?')[0]
    if (path === '/api/lm/downloads/queue') return jsonResponse({ success: true, queue, stats: {}, worker, queue_worker: true })
    if (path === '/api/lm/downloads/history') return jsonResponse({ success: true, items: history, total: history.length })
    return jsonResponse({ success: true })
  })
  setFetch(fetchMock as unknown as (input: string, init?: RequestInit) => Promise<Response>)
}

let wrapper: VueWrapper | null = null

async function mountPage() {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push('/downloads')
  await router.isReady()
  wrapper = mount(DownloadsPage, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  // The queue store outlives a test, so wait until it holds the worker state this test served.
  const { worker } = useDownloadQueue()
  await vi.waitFor(() => expect(worker.value).toEqual(servedWorker))
  await flushPromises()
  return { wrapper, router }
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('download engine', () => {
  it('shows the fallback reason with a link to the setting', async () => {
    backend({ loop_running: true, engine: 'python', engine_fallback: FALLBACK })
    const { wrapper } = await mountPage()
    const notice = wrapper.get('[data-testid="engine-fallback"]')
    expect(notice.text()).toContain(FALLBACK)
    expect(notice.get('a').attributes('href')).toBe('/settings#field-download_backend')
  })

  it('shows no notice while aria2c is usable or not chosen', async () => {
    backend({ loop_running: true, engine: 'aria2', engine_fallback: null })
    const { wrapper } = await mountPage()
    expect(wrapper.find('[data-testid="engine-fallback"]').exists()).toBe(false)
  })

  it('labels rows moved by aria2c, in the queue and in the history', async () => {
    backend(
      { loop_running: true, engine: 'aria2', engine_fallback: null },
      [
        { download_id: 'a', model_name: 'Fennec', status: 'downloading', engine: 'aria2', bytes_downloaded: 524288, total_bytes: 1048576 },
        { download_id: 'b', model_name: 'Tail', status: 'downloading', engine: 'python', bytes_downloaded: 1, total_bytes: 2 },
      ],
      [{ download_id: 'h', model_name: 'Ears', status: 'completed', engine: 'aria2' }],
    )
    const { wrapper } = await mountPage()
    const title = `[title="${t('downloads.engineAria2Title')}"]`
    await vi.waitFor(() => expect(wrapper.findAll(title)).toHaveLength(2))
    expect(wrapper.findAll(title).every((label) => label.text() === 'aria2')).toBe(true)
  })
})
