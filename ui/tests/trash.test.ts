/**
 * "Recently deleted" (Phase 9 item 3, part A): the typed trash client and the
 * `trash_retention_days` setting. The Trash view (part B) is in trashView.test.ts.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, setFetch } from '@/api/http'
import { trashApi } from '@/api/endpoints'
import { ALL_FIELDS } from '@/config/settingsSchema'
import { SETTINGS_TABS } from '@/config/settingsTabs'
import { t } from '@/i18n'
import { setBasePathsForTesting } from '@/utils/basePath'
import { buildPatch, draftFromSettings, validateDraft } from '@/utils/settingsModel'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function lastCall(fetchMock: ReturnType<typeof vi.fn>) {
  const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
  return { url, method: init.method, body: init.body ? JSON.parse(String(init.body)) : undefined }
}

const BATCH = '0123456789abcdef0123456789abcdef'

describe('trash client', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    setBasePathsForTesting({ appBase: 'http://host/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
    fetchMock.mockReset()
    fetchMock.mockImplementation(async () => json({ success: true, retention_days: 30, total_bytes: 0, items: [], results: [], purged: 0 }))
    setFetch(fetchMock)
  })
  afterEach(() => {
    setFetch(null)
    setBasePathsForTesting(null)
  })

  it('list is a GET with optional kind and model_type filters', async () => {
    await trashApi.list()
    expect(lastCall(fetchMock)).toEqual({ url: '/api/lm/trash', method: 'GET', body: undefined })
    await trashApi.list({ kind: 'model', modelType: 'checkpoints' })
    expect(lastCall(fetchMock)).toEqual({ url: '/api/lm/trash?kind=model&model_type=checkpoints', method: 'GET', body: undefined })
  })

  it('list returns the typed rows', async () => {
    const item = {
      batch_id: BATCH, kind: 'model', model_type: 'loras', original_path: 'D:/loras/a.safetensors', name: 'A',
      file_name: 'a', base_model: 'SDXL 1.0', folder: '', size: 10, deleted_at: 1, expires_at: 2, restorable: true,
    }
    fetchMock.mockResolvedValueOnce(json({ success: true, retention_days: 30, total_bytes: 10, items: [item] }))
    const response = await trashApi.list()
    expect(response.items[0].original_path).toBe('D:/loras/a.safetensors')
    expect(response.total_bytes).toBe(10)
  })

  it('restore posts snake_case items and omits paths for a whole batch', async () => {
    await trashApi.restore([{ batchId: BATCH }, { batchId: 'f'.repeat(32), paths: ['D:/loras/b.safetensors'] }])
    expect(lastCall(fetchMock)).toEqual({
      url: '/api/lm/trash/restore',
      method: 'POST',
      body: { items: [{ batch_id: BATCH }, { batch_id: 'f'.repeat(32), paths: ['D:/loras/b.safetensors'] }] },
    })
  })

  it('restore keeps per-item failures in a 200 answer', async () => {
    fetchMock.mockResolvedValueOnce(
      json({ success: true, results: [{ batch_id: BATCH, path: 'D:/x.safetensors', restored: false, error: 'target_occupied' }] }),
    )
    const response = await trashApi.restore([{ batchId: BATCH }])
    expect(response.results[0].error).toBe('target_occupied')
    fetchMock.mockResolvedValueOnce(json({ success: false, results: [] }, 404))
    await expect(trashApi.restore([{ batchId: BATCH }])).rejects.toBeInstanceOf(ApiError)
  })

  it('purge sends batch ids, all, or a folder', async () => {
    await trashApi.purge({ batchIds: [BATCH] })
    expect(lastCall(fetchMock)).toEqual({ url: '/api/lm/trash/purge', method: 'POST', body: { batch_ids: [BATCH] } })
    await trashApi.purge({ all: true })
    expect(lastCall(fetchMock).body).toEqual({ all: true })
    await trashApi.purge({ folder: 'D:/loras/chars' })
    expect(lastCall(fetchMock).body).toEqual({ folder: 'D:/loras/chars' })
  })
})

describe('trash_retention_days setting', () => {
  const field = ALL_FIELDS.find((f) => f.key === 'trash_retention_days')!

  it('is an integer from 0 to 3650, off by default', () => {
    expect(field).toMatchObject({ type: 'number', integer: true, min: 0, max: 3650, default: 0 })
  })

  it('lives in Backups & maintenance under "Recently deleted"; the line under it explains 0 and the current value', () => {
    const maintenance = SETTINGS_TABS.find((tab) => tab.id === 'maintenance')!
    const card = maintenance.cards.find((c) => c.fields.includes('trash_retention_days'))!
    expect(t(card.title)).toBe('Recently deleted')
    expect(t(field.label)).toContain('days')
    expect(t('set.trash_retention_days.off')).toContain('20 seconds')
    expect(t('set.trash_retention_days.on', { count: 7 })).toContain('7 days in "Recently deleted"')
  })

  it('validates the range and saves a number', () => {
    const settings = { trash_retention_days: 0 }
    const draft = draftFromSettings(settings, [field])
    expect(draft.trash_retention_days).toBe('0')
    draft.trash_retention_days = '-1'
    expect(validateDraft([field], draft).trash_retention_days?.key).toBe('set.err.range')
    draft.trash_retention_days = '1.5'
    expect(validateDraft([field], draft).trash_retention_days).toBeTruthy()
    draft.trash_retention_days = '30'
    expect(validateDraft([field], draft).trash_retention_days).toBeFalsy()
    expect(buildPatch(settings, draft, [field])).toEqual({ trash_retention_days: 30 })
  })
})
