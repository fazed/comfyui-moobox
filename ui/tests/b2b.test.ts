/**
 * Phase B2b: settings model (validation, dirty tracking, secrets, patch
 * order), example images (local/remote matching, request bodies, flows),
 * statistics chart transforms, environment facts, doctor, backups. Written
 * before the UI components; every backend call is mocked.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, watch } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import MetadataArchivePanel from '@/components/settings/MetadataArchivePanel.vue'
import { setFetch } from '@/api/http'
import { backupApi, exampleImagesApi, statsApi } from '@/api/maintenance'
import { ALL_FIELDS, SETTINGS_SECTIONS } from '@/config/settingsSchema'
import { useActivity } from '@/composables/useActivity'
import { useBackups } from '@/composables/useBackups'
import { ARCHIVE_POLL_MS, useMetadataArchive } from '@/composables/useMetadataArchive'
import { useDoctor } from '@/composables/useDoctor'
import { useConfirm } from '@/composables/useFeedback'
import { useExampleDownload, useExampleImages } from '@/composables/useExampleImages'
import { useSettingsForm } from '@/composables/useSettingsForm'
import { setBasePathsForTesting } from '@/utils/basePath'
import {
  buildExampleMedia,
  buildImportForm,
  findLocalFile,
  normaliseDownloadStatus,
  nsfwBody,
  nsfwLabel,
  unmatchedFiles,
  type ExampleFile,
} from '@/utils/exampleImages'
import {
  archiveHost,
  describeDetail,
  environmentMarkdown,
  filenameFromDisposition,
  normaliseArchiveStatus,
  normaliseBackupStatus,
  normaliseDoctor,
  normaliseEnvironment,
  restoreConfirmed,
  validateBackupFile,
} from '@/utils/maintenance'
import {
  DELETE_MARKER,
  buildPatch,
  changedFields,
  draftFromSettings,
  isDirty,
  orderPatch,
  parseMap,
  patchEffects,
  redactPatch,
  resetToDefault,
  sanitizeSettings,
  splitList,
  validateDraft,
  validateFilenameTemplate,
  validatePathTemplate,
  type FieldDef,
} from '@/utils/settingsModel'
import {
  arcPath,
  donutSlices,
  linePaths,
  niceTicks,
  normaliseInsights,
  normaliseOverview,
  normaliseStorage,
  normaliseTimeline,
  scatterPoints,
  seriesClass,
  stackedRows,
  tagCloud,
  topUsedAcross,
  usageRate,
  largest,
  barPercent,
} from '@/utils/stats'

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

interface Call {
  url: string
  method: string | undefined
  body: unknown
  form: FormData | null
}

function calls(fetchMock: ReturnType<typeof vi.fn>): Call[] {
  return (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => ({
    url,
    method: init?.method,
    form: init?.body instanceof FormData ? init.body : null,
    body: init?.body && !(init.body instanceof FormData) ? JSON.parse(String(init.body)) : undefined,
  }))
}

function autoConfirm(answer: boolean) {
  const { confirmState } = useConfirm()
  const seen: { title: string; message: string; danger: boolean }[] = []
  const stop = watch(confirmState, (state) => {
    if (!state) return
    seen.push({ title: state.title, message: state.message, danger: state.danger })
    state.resolve(answer)
  })
  return { seen, stop }
}

const fetchMock = vi.fn()
beforeEach(() => {
  setBasePathsForTesting({ appBase: 'http://host/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
  fetchMock.mockReset()
  setFetch(fetchMock)
})
afterEach(() => {
  setFetch(null)
  setBasePathsForTesting(null)
})

// =========================================================================== settings model

const field = (key: string) => ALL_FIELDS.find((f) => f.key === key)!

const SERVER = {
  civitai_api_key_set: true,
  huggingface_api_key_set: false,
  llm_api_key_set: false,
  proxy_enabled: true,
  proxy_host: 'proxy.lan',
  proxy_port: '8080',
  proxy_username: 'me',
  proxy_password: 'pw-in-clear',
  download_queue_max_concurrent: 4,
  download_path_templates: { lora: '{base_model}', checkpoint: '{base_model}' },
  download_filename_templates: { lora: '{model_name}' },
  send_to_workflow_exclusions: { node_classes: ['A'], title_patterns: [] },
  extra_folder_paths: { loras: [], checkpoints: [], unet: [], embeddings: [] },
  example_images_path: '',
  base_model_path_mappings: { 'SDXL 1.0': 'sdxl' },
  priority_tags: { lora: 'character, style', checkpoint: 'x', embedding: 'y' },
  enable_other_models: true,
  enabled_other_sub_types: ['vae'],
  default_other_roots: { vae: 'G:/vae', upscaler: 'G:/up' },
  show_only_sfw: false,
}

describe('settings model', () => {
  it('the schema covers every classic section and has unique keys with labels', () => {
    expect(SETTINGS_SECTIONS.map((s) => s.id)).toEqual(['general', 'downloads', 'ai', 'mcp', 'proxy', 'interface', 'library', 'organization', 'example-images', 'metadata', 'backups', 'about'])
    const keys = ALL_FIELDS.map((f) => f.key)
    expect(new Set(keys).size).toBe(keys.length)
    for (const f of ALL_FIELDS) expect(f.label).toMatch(/^set\./)
  })

  it('sanitizes secrets that GET returns in clear and keeps a configured flag', () => {
    const clean = sanitizeSettings(SERVER)
    expect(clean.proxy_password).toBeUndefined()
    expect(clean.proxy_password_set).toBe(true)
    expect(JSON.stringify(clean)).not.toContain('pw-in-clear')
    expect(sanitizeSettings({ proxy_password: '' }).proxy_password_set).toBe(false)
  })

  it('an untouched draft is clean and secrets start in keep mode', () => {
    const settings = sanitizeSettings(SERVER)
    const draft = draftFromSettings(settings, ALL_FIELDS)
    expect(buildPatch(settings, draft, ALL_FIELDS)).toEqual({})
    expect(isDirty(settings, draft, ALL_FIELDS)).toBe(false)
    expect(draft.civitai_api_key).toEqual({ mode: 'keep', value: '' })
    expect(draft.proxy_password).toEqual({ mode: 'keep', value: '' })
    // Values shown with their backend defaults when missing.
    expect(draft['download_path_templates.embedding']).toBe('{base_model}/{first_tag}')
    expect(draft.download_queue_max_concurrent).toBe('4')
  })

  it('builds a patch with only the changed keys, merging dotted keys into the whole object', () => {
    const settings = sanitizeSettings(SERVER)
    const draft = draftFromSettings(settings, ALL_FIELDS)
    draft['download_path_templates.lora'] = ''
    draft['send_to_workflow_exclusions.title_patterns'] = 'Preview*\nDebug;Debug'
    draft.show_only_sfw = true
    draft['default_other_roots.vae'] = 'G:/vae2'
    const patch = buildPatch(settings, draft, ALL_FIELDS)
    expect(patch).toEqual({
      show_only_sfw: true,
      download_path_templates: { lora: '', checkpoint: '{base_model}' },
      send_to_workflow_exclusions: { node_classes: ['A'], title_patterns: ['Preview*', 'Debug'] },
      default_other_roots: { vae: 'G:/vae2', upscaler: 'G:/up' },
    })
    expect(changedFields(settings, draft, ALL_FIELDS).sort()).toEqual(
      ['default_other_roots.vae', 'download_path_templates.lora', 'send_to_workflow_exclusions.title_patterns', 'show_only_sfw'].sort(),
    )
  })

  it('numbers and lists are normalised before comparing', () => {
    const settings = { download_queue_max_concurrent: 3, metadata_refresh_skip_paths: [] }
    const fields = [field('download_queue_max_concurrent'), field('metadata_refresh_skip_paths')]
    const draft = draftFromSettings(settings, fields)
    draft.download_queue_max_concurrent = ' 3 '
    draft.metadata_refresh_skip_paths = '  \n , '
    expect(buildPatch(settings, draft, fields)).toEqual({})
    draft.download_queue_max_concurrent = '5'
    expect(buildPatch(settings, draft, fields)).toEqual({ download_queue_max_concurrent: 5 })
  })

  it('validates numbers, ranges, steps, templates, ports, urls and folder overlap', () => {
    const settings = sanitizeSettings(SERVER)
    const draft = draftFromSettings(settings, ALL_FIELDS)
    draft.download_queue_max_concurrent = '6'
    draft['download_path_templates.lora'] = '/abs/{bad}'
    draft['download_filename_templates.lora'] = 'a/b'
    draft.proxy_port = '70000'
    draft.llm_api_base = 'ftp://x'
    draft['extra_folder_paths.checkpoints'] = 'D:\\Models\\Shared'
    draft['extra_folder_paths.unet'] = 'd:/models/shared'
    draft['priority_tags.lora'] = 'character(alias'
    const errors = validateDraft(ALL_FIELDS, draft)
    expect(errors.download_queue_max_concurrent?.key).toBe('set.err.range')
    expect(errors['download_path_templates.lora']?.key).toBe('set.err.templateSlashes')
    expect(errors['download_filename_templates.lora']?.key).toBe('set.err.filenameChars')
    expect(errors.proxy_port?.key).toBe('set.err.port')
    expect(errors.llm_api_base?.key).toBe('set.err.url')
    expect(errors['extra_folder_paths.unet']?.key).toBe('set.err.overlap')
    expect(errors['priority_tags.lora']?.key).toBe('set.err.parens')
    // Hidden fields are not validated (proxy off hides the port).
    draft.proxy_enabled = false
    expect(validateDraft(ALL_FIELDS, draft).proxy_port).toBeUndefined()
  })

  it('template validators', () => {
    expect(validatePathTemplate('{base_model}/{first_tag}')).toBeNull()
    expect(validatePathTemplate('')).toBeNull()
    expect(validatePathTemplate('a//b')?.key).toBe('set.err.templateSlashes')
    expect(validatePathTemplate('{nope}')).toEqual({ key: 'set.err.placeholder', params: { placeholder: '{nope}' } })
    expect(validatePathTemplate('a:b')?.key).toBe('set.err.templateChars')
    // Every problem is reported, not only the first one.
    expect(validatePathTemplate('{base_model}/{foo}/')).toEqual({ key: 'set.err.templateSlashes', also: [{ key: 'set.err.placeholder', params: { placeholder: '{foo}' } }] })
    expect(validateFilenameTemplate('a/{x}{y}')?.also).toHaveLength(2)
    expect(validateFilenameTemplate('{model_name}-{hash_short}')).toBeNull()
    expect(validateFilenameTemplate('{original_name}')).toBeNull()
  })

  it('secrets: set sends the value, clear sends "" or the delete marker, keep sends nothing', () => {
    const settings = sanitizeSettings(SERVER)
    const draft = draftFromSettings(settings, ALL_FIELDS)
    draft.civitai_api_key = { mode: 'set', value: '  new-key  ' }
    draft.proxy_password = { mode: 'clear', value: '' }
    draft.llm_api_key = { mode: 'clear', value: '' }
    expect(buildPatch(settings, draft, ALL_FIELDS)).toEqual({ civitai_api_key: 'new-key', proxy_password: DELETE_MARKER, llm_api_key: '' })
    draft.huggingface_api_key = { mode: 'set', value: '   ' }
    expect(validateDraft(ALL_FIELDS, draft).huggingface_api_key?.key).toBe('set.err.secretEmpty')
  })

  it('redacts secrets for display and orders validated keys first', () => {
    expect(redactPatch({ civitai_api_key: 'abc', proxy_password: DELETE_MARKER, x: 1 })).toEqual({ civitai_api_key: '••••••', proxy_password: DELETE_MARKER, x: 1 })
    const ordered = orderPatch({ show_only_sfw: true, download_queue_max_concurrent: 3, recipes_path: 'R', example_images_path: 'E' })
    expect(Object.keys(ordered)).toEqual(['example_images_path', 'download_queue_max_concurrent', 'recipes_path', 'show_only_sfw'])
  })

  it('reports side effects that need a confirm and resets to defaults', () => {
    const effects = patchEffects(['recipes_path', 'show_only_sfw', 'extra_folder_paths.loras', 'example_images_path', 'use_portable_settings'], ALL_FIELDS)
    expect(effects.map((f) => f.key)).toEqual(['use_portable_settings', 'recipes_path', 'example_images_path'])
    expect(resetToDefault(field('download_queue_max_concurrent'))).toBe('2')
    expect(resetToDefault(field('blur_mature_content'))).toBe(true)
    expect(resetToDefault(field('metadata_refresh_skip_paths'))).toBe('')
  })

  it('list and map helpers', () => {
    expect(splitList('a, b;\nb\r\nc ')).toEqual(['a', 'b', 'c'])
    expect(parseMap('SDXL 1.0 = sdxl\nbroken line\nPony= pony ')).toEqual({ 'SDXL 1.0': 'sdxl', Pony: 'pony' })
  })
})

describe('settings form flow', () => {
  const fields: FieldDef[] = [field('show_only_sfw'), field('download_queue_max_concurrent'), field('civitai_api_key'), field('recipes_path'), field('proxy_password'), field('proxy_enabled')]

  it('loads, saves only the changes (validated keys first) and re-reads', async () => {
    let stored: Record<string, unknown> = { ...SERVER }
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        stored = { ...stored, ...JSON.parse(String(init.body)) }
        return json({ success: true })
      }
      return json({ success: true, settings: stored })
    })
    const form = useSettingsForm(fields)
    await form.load()
    expect(form.draft.value?.proxy_password).toEqual({ mode: 'keep', value: '' })
    form.draft.value!.show_only_sfw = true
    form.draft.value!.download_queue_max_concurrent = '3'
    form.draft.value!.civitai_api_key = { mode: 'set', value: 'k' }
    await nextTick()
    expect(form.dirty.value).toBe(true)
    expect(await form.save()).toBe(true)
    const post = calls(fetchMock).find((c) => c.method === 'POST')!
    expect(post.url).toBe('/api/lm/settings')
    expect(Object.keys(post.body as object)).toEqual(['download_queue_max_concurrent', 'show_only_sfw', 'civitai_api_key'])
    // The secret never goes into a URL.
    expect(calls(fetchMock).every((c) => !c.url.includes('k=') && !c.url.includes('api_key'))).toBe(true)
    expect(form.dirty.value).toBe(false)
  })

  it('a rejected save shows the error, re-reads the server and keeps the unsaved edits', async () => {
    let stored: Record<string, unknown> = { ...SERVER }
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') return json({ success: false, error: 'download_queue_max_concurrent must be an integer from 1 to 5' })
      return json({ success: true, settings: stored })
    })
    const form = useSettingsForm(fields)
    await form.load()
    form.draft.value!.show_only_sfw = true
    expect(await form.save()).toBe(false)
    expect(form.saveError.value).toContain('must be an integer')
    expect(form.draft.value!.show_only_sfw).toBe(true)
    expect(calls(fetchMock).filter((c) => c.method !== 'POST').length).toBe(2)
    stored = stored
  })

  it('invalid drafts never reach the server', async () => {
    fetchMock.mockImplementation(async () => json({ success: true, settings: { ...SERVER } }))
    const form = useSettingsForm(fields)
    await form.load()
    form.draft.value!.download_queue_max_concurrent = '9'
    expect(await form.save()).toBe(false)
    expect(calls(fetchMock).some((c) => c.method === 'POST')).toBe(false)
  })

  it('side effects ask first; cancel sends nothing', async () => {
    fetchMock.mockImplementation(async () => json({ success: true, settings: { ...SERVER } }))
    const form = useSettingsForm(fields)
    await form.load()
    form.draft.value!.recipes_path = 'D:/new-recipes'
    const confirm = autoConfirm(false)
    expect(await form.save()).toBe(false)
    confirm.stop()
    expect(confirm.seen[0].message).toContain('moved')
    expect(confirm.seen[0].danger).toBe(true)
    expect(calls(fetchMock).some((c) => c.method === 'POST')).toBe(false)
  })

  it('discard restores the server values', async () => {
    fetchMock.mockImplementation(async () => json({ success: true, settings: { ...SERVER } }))
    const form = useSettingsForm(fields)
    await form.load()
    form.draft.value!.show_only_sfw = true
    form.discard()
    expect(form.dirty.value).toBe(false)
  })
})

// =========================================================================== example images

const FILES: ExampleFile[] = [
  { name: 'image_0.jpeg', path: '/example_images_static/h/image_0.jpeg', is_video: false },
  { name: 'image_2.mp4', path: '/example_images_static/h/image_2.mp4', is_video: true },
  { name: 'custom_abc12345.png', path: '/example_images_static/h/custom_abc12345.png', is_video: false },
  { name: 'image_10.jpeg', path: '/example_images_static/h/image_10.jpeg' },
]

describe('example images: local matching', () => {
  const images = [
    { url: 'https://image.civitai.com/a.jpeg', nsfwLevel: 1 },
    { url: 'https://image.civitai.com/b.jpeg', nsfwLevel: 4 },
    { url: 'https://image.civitai.com/c.mp4', type: 'video' },
  ]
  const custom = [{ id: 'abc12345', url: '', nsfwLevel: 0 }, { id: 'gone', url: '' }]

  it('matches regular images by source index and custom images by id', () => {
    expect(findLocalFile(images[0], 0, 'civitai', FILES)?.name).toBe('image_0.jpeg')
    expect(findLocalFile(images[1], 1, 'civitai', FILES)).toBeNull()
    expect(findLocalFile(images[0], 1, 'civitai', [{ name: 'image_10.jpeg', path: 'x' }])).toBeNull()
    expect(findLocalFile(custom[0], 0, 'custom', FILES)?.name).toBe('custom_abc12345.png')
  })

  it('local files win, remote is the fallback, custom without a file is dropped', () => {
    const media = buildExampleMedia(images, custom, FILES)
    expect(media.map((m) => [m.key, m.local, m.url])).toEqual([
      ['civitai:0', true, '/example_images_static/h/image_0.jpeg'],
      ['civitai:1', false, 'https://image.civitai.com/b.jpeg'],
      ['civitai:2', true, '/example_images_static/h/image_2.mp4'],
      ['custom:abc12345', true, '/example_images_static/h/custom_abc12345.png'],
    ])
    expect(media[2].isVideo).toBe(true)
    expect(media[1].nsfwLevel).toBe(4)
    expect(unmatchedFiles(media, FILES).map((f) => f.name)).toEqual(['image_10.jpeg'])
  })

  it('request bodies', () => {
    const media = buildExampleMedia(images, custom, FILES)
    expect(nsfwBody('h', media[1], 8)).toEqual({ model_hash: 'h', nsfw_level: 8, source: 'civitai', index: 1 })
    expect(nsfwBody('h', media[3], 2)).toEqual({ model_hash: 'h', nsfw_level: 2, source: 'custom', id: 'abc12345' })
    const form = buildImportForm('h', 'D:/m.safetensors', [new File(['x'], 'a.png'), new File(['y'], 'b.mp4')])
    expect([...form.keys()]).toEqual(['model_hash', 'model_path', 'files', 'files'])
    expect(nsfwLabel(0)).toBe('Unrated')
    expect(nsfwLabel(8)).toBe('X')
    expect(nsfwLabel(12)).toBe('X')
  })

  it('normalises the download status (compact and full)', () => {
    const status = normaliseDownloadStatus({
      is_downloading: true,
      status: { status: 'paused', total: 10, completed: 4, current_model: 'Style (abcd1234)', errors: ['a', 'b', 'c', 'd'], elapsed_seconds: 65.4, failed_count: 2, retryable_models: ['x'] },
    })
    expect(status).toMatchObject({ downloading: true, state: 'paused', percent: 40, errors: ['b', 'c', 'd'], elapsedSeconds: 65, failed: 2, retryable: 1 })
    expect(normaliseDownloadStatus({ status: { status: 'weird' } }).state).toBe('idle')
  })
})

describe('example images: flows', () => {
  const model = { sha256: 'ABCD', file_path: 'D:/loras/style.safetensors', model_name: 'Style' }
  const regular = [{ url: 'https://image.civitai.com/a.jpeg' }]

  it('loads files with the lower-case hash and reports a missing path as "not configured"', async () => {
    fetchMock.mockImplementationOnce(async () => json({ success: false, error: 'No example images path configured' }, 400))
    const ex = useExampleImages(() => model, { modelType: () => 'lora' })
    await ex.loadFiles()
    expect(calls(fetchMock)[0].url).toBe('/api/lm/example-image-files?model_hash=abcd')
    expect(ex.configured.value).toBe(false)
    expect(ex.error.value).toBeNull()
  })

  it('imports as multipart and adopts the returned metadata', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('import-example-images')
        ? json({ success: true, files: [{ name: 'custom_x.png', path: '/p' }], regular_images: regular, custom_images: [{ id: 'x', url: '' }] })
        : json({ success: true, files: [{ name: 'custom_x.png', path: '/example_images_static/abcd/custom_x.png' }] }),
    )
    const ex = useExampleImages(() => model, { modelType: () => 'lora' })
    ex.setMetadata(regular, [])
    expect(await ex.importFiles([new File(['x'], 'a.png'), new File(['y'], 'notes.txt')])).toBe(true)
    const post = calls(fetchMock).find((c) => c.method === 'POST')!
    expect(post.url).toBe('/api/lm/import-example-images')
    expect(post.form!.getAll('files')).toHaveLength(1)
    expect(post.form!.get('model_hash')).toBe('abcd')
    expect(ex.media.value.map((m) => m.key)).toEqual(['civitai:0', 'custom:x'])
  })

  it('delete asks first (danger) and only then posts', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('delete-example-image') ? json({ success: true, regular_images: regular, custom_images: [] }) : json({ success: true, files: [] }),
    )
    const ex = useExampleImages(() => model, { modelType: () => 'lora' })
    ex.setMetadata(regular, [{ id: 'x', url: '' }])
    const files: ExampleFile[] = [{ name: 'custom_x.png', path: '/p' }]
    ex.files.value = files
    const item = ex.media.value.find((m) => m.source === 'custom')!

    let confirm = autoConfirm(false)
    expect(await ex.remove(item)).toBe(false)
    confirm.stop()
    expect(confirm.seen[0].danger).toBe(true)
    expect(confirm.seen[0].message).toContain('permanently')
    expect(calls(fetchMock)).toHaveLength(0)

    confirm = autoConfirm(true)
    expect(await ex.remove(item)).toBe(true)
    confirm.stop()
    expect(calls(fetchMock)[0]).toMatchObject({ url: '/api/lm/delete-example-image', method: 'POST', body: { model_hash: 'abcd', short_id: 'x' } })
  })

  it('regular (downloaded) images cannot be deleted', async () => {
    const ex = useExampleImages(() => model, { modelType: () => 'lora' })
    ex.setMetadata(regular, [])
    expect(await ex.remove(ex.media.value[0])).toBe(false)
    expect(calls(fetchMock)).toHaveLength(0)
  })

  it('sets the NSFW level and downloads one model synchronously', async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.includes('set-nsfw-level')) return json({ success: true, regular_images: [{ url: 'https://image.civitai.com/a.jpeg', nsfwLevel: 8 }], custom_images: [] })
      if (url.includes('force-download')) return json({ success: true, result: { total: 1, processed: 1, successful: 1, errors: [] } })
      return json({ success: true, files: [] })
    })
    const ex = useExampleImages(() => model, { modelType: () => 'checkpoint', optimize: () => false })
    ex.setMetadata(regular, [])
    expect(await ex.setNsfw(ex.media.value[0], 8)).toBe(true)
    expect(ex.media.value[0].nsfwLevel).toBe(8)
    expect(await ex.downloadThis()).toBe(true)
    const download = calls(fetchMock).find((c) => c.url.includes('force-download'))!
    expect(download.body).toEqual({ model_hashes: ['abcd'], optimize: false, model_types: ['checkpoint'] })
  })

  it('library-wide download asks first, then starts and polls the status', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('download-example-images')
        ? json({ success: true, status: { status: 'running', total: 5, completed: 0 } })
        : json({ success: true, is_downloading: false, status: { status: 'completed', total: 5, completed: 5 } }),
    )
    const dl = useExampleDownload()
    let confirm = autoConfirm(false)
    expect(await dl.start(true)).toBe(false)
    confirm.stop()
    expect(calls(fetchMock)).toHaveLength(0)
    confirm = autoConfirm(true)
    expect(await dl.start(true)).toBe(true)
    confirm.stop()
    expect(calls(fetchMock)[0]).toMatchObject({ url: '/api/lm/download-example-images', body: { optimize: true, model_types: ['lora', 'checkpoint', 'embedding'] } })
    expect(dl.status.value.state).toBe('running')
    await dl.refresh()
    expect(dl.status.value.state).toBe('completed')
    dl.dispose()
  })

  it('api helpers build the documented URLs', async () => {
    fetchMock.mockImplementation(async () => json({ success: true, data: { items: [], total: 0 } }))
    await exampleImagesApi.status()
    await statsApi.usageList('checkpoint', 50)
    expect(calls(fetchMock).map((c) => c.url)).toEqual([
      '/api/lm/example-images-status?compact=1',
      '/api/lm/stats/model-usage-list?type=checkpoint&sort=desc&limit=50&offset=50',
    ])
  })
})

// =========================================================================== statistics

describe('statistics transforms', () => {
  it('overview and usage rate (classic formula)', () => {
    const overview = normaliseOverview({ total_models: 10, lora_count: 6, unused_loras: 3, unused_checkpoints: 1, unused_embeddings: 0, total_generations: 25, model_types_distribution: { lora: 5, locon: 1 } })
    expect(usageRate(overview)).toBe(60)
    expect(overview.modelTypes).toEqual({ lora: 5, locon: 1 })
    expect(usageRate(normaliseOverview({}))).toBe(0)
  })

  it('donut slices: percentages, series cycle, "Other" merge, empty data', () => {
    const slices = donutSlices([['a', 3], ['b', 1], ['zero', 0]])
    expect(slices.map((s) => [s.label, s.percent, s.series])).toEqual([['a', 75], ['b', 25]].map(([l, p], i) => [l, p, seriesClass(i)]))
    expect(slices[0].path.startsWith('M')).toBe(true)
    const many = donutSlices(Array.from({ length: 9 }, (_, i) => [`m${i}`, 9 - i] as [string, number]), { maxSlices: 4 })
    expect(many).toHaveLength(4)
    expect(many[3]).toMatchObject({ label: 'Other', value: 6 + 5 + 4 + 3 + 2 + 1 })
    expect(donutSlices([])).toEqual([])
    expect(seriesClass(6)).toBe('series-1')
    expect(arcPath(80, 80, 80, 50, 0, 360)).toContain('A80 80 0 1 1')
  })

  it('stacked base-model rows are sorted by total and scaled to the largest row', () => {
    const rows = stackedRows({ loras: { SDXL: 6, Pony: 2 }, checkpoints: { SDXL: 2, Flux: 5 }, embeddings: {} }, { loras: 'LoRAs', checkpoints: 'Checkpoints', embeddings: 'Embeddings' })
    expect(rows.map((r) => [r.label, r.total])).toEqual([['SDXL', 8], ['Flux', 5], ['Pony', 2]])
    expect(rows[0].segments.map((s) => s.widthPercent)).toEqual([75, 25, 0])
  })

  it('timeline line paths and nice ticks', () => {
    const points = normaliseTimeline([
      { date: '2026-11-01', lora_usage: 0, checkpoint_usage: 2, embedding_usage: 0, total_usage: 2 },
      { date: '2026-11-02', lora_usage: 7, checkpoint_usage: 1, embedding_usage: 0, total_usage: 8 },
    ])
    const { series, ticks } = linePaths(points, [{ key: 'lora', name: 'LoRAs' }], 100, 50)
    expect(ticks).toEqual([0, 2, 4, 6, 8])
    expect(series[0].path).toBe('M0 50 L100 6.25')
    expect(niceTicks(0)).toEqual([0, 1])
    expect(niceTicks(95)).toEqual([0, 25, 50, 75, 100])
  })

  it('top used, tags, storage, scatter and insights', () => {
    const top = topUsedAcross({ loras: [{ name: 'a', usageCount: 3, baseModel: '', previewUrl: '', folder: '' }], checkpoints: [{ name: 'b', usageCount: 9, baseModel: '', previewUrl: '', folder: '' }, { name: 'c', usageCount: 0, baseModel: '', previewUrl: '', folder: '' }] })
    expect(top.map((t) => [t.name, t.type])).toEqual([['b', 'checkpoints'], ['a', 'loras']])
    expect(barPercent(5, 10)).toBe(50)
    expect(barPercent(5, 0)).toBe(0)
    expect(tagCloud([{ tag: 'style', count: 10 }, { tag: 'anime', count: 1 }]).map((t) => t.weight)).toEqual([5, 1])
    const storage = normaliseStorage({ loras: [{ name: 'l', size: 1e8, usage_count: 4 }], checkpoints: [{ name: 'c', size: 7e9, usage_count: 0 }] })
    expect(largest(storage, 1)[0].name).toBe('c')
    const scatter = scatterPoints(storage, 100, 50)
    expect(scatter.xMin).toBe(8)
    // log10(1e8) = 8 -> 0; log10(7e9) = 9.845 on an 8..10 axis -> 92.25
    expect(scatter.points.map((p) => p.x)).toEqual([0, 92.25])
    const insights = normaliseInsights({ insights: [{ type: 'warning', key: 'insights.unusedLoras.high', params: { percent: '60.0', count: 6, total: 10 } }, { type: 'odd', key: 'x.y' }] })
    expect(insights[0].description).toBe('60.0% of your LoRAs (6 of 10) have never been used.')
    expect(insights[1].type).toBe('info')
  })
})

// =========================================================================== environment

describe('environment', () => {
  it('normalises the facts and copies them as Markdown', () => {
    const env = normaliseEnvironment({ environment: { app_version: '1.3.0', comfyui_version: null, python_version: '3.13', platform: 'Windows', standalone: false } })
    expect(env.comfyui).toBe('Unavailable')
    expect(environmentMarkdown(env, 'Firefox')).toContain('- Browser: Firefox')
  })
})

// =========================================================================== doctor

const DIAGNOSTICS = {
  success: true,
  app_version: '1.3.0-abc',
  summary: { status: 'warning', issue_count: 2, checked_at: '2026-11-21T10:00:00Z' },
  diagnostics: [
    { id: 'civitai_api_key', title: 'Civitai API Key', status: 'warning', summary: 'No key', details: [], actions: [{ id: 'open-settings', label: 'Open Settings' }] },
    { id: 'cache_health', title: 'Cache', status: 'ok', summary: 'ok', details: [{ model_type: 'lora', label: 'LoRAs', status: 'ok', message: 'Healthy', corruption_rate: '0.0%' }], actions: [] },
    { id: 'filename_conflicts', title: 'Duplicates', status: 'warning', summary: '1 filename shared by 2 files', details: [{ conflict_groups: 1, total_conflict_files: 2 }, "'style' found in 2 locations"], actions: [{ id: 'resolve-filename-conflicts', label: 'Resolve' }] },
    { id: 'ui_version', title: 'UI', status: 'ok', summary: 'ok', details: [{ client_version: 'lm-ui', server_version: '1.3.0' }], actions: [] },
  ],
}

describe('doctor', () => {
  it('normalises the report and describes object details', () => {
    const report = normaliseDoctor(DIAGNOSTICS)
    expect(report).toMatchObject({ status: 'warning', issueCount: 2, conflicts: { groups: 1, files: 2 }, appVersion: '1.3.0-abc' })
    expect(report.checks[2].details.map((d) => d.kind)).toEqual(['conflicts', 'text'])
    expect(describeDetail({ model_type: 'lora', label: 'LoRAs', status: 'warning', message: 'Degraded', corruption_rate: '12%' })).toEqual({ kind: 'cache', text: 'LoRAs - Degraded - 12% invalid', status: 'warning' })
    expect(describeDetail({ client_version: 'a', server_version: 'b' }).text).toBe('Page: a / Server: b')
    expect(describeDetail({ odd: 1 })).toEqual({ kind: 'other', text: '{"odd":1}' })
  })

  it('moves misplaced models only after a confirm that names the count', async () => {
    const path = '/m/checkpoints/a.safetensors'
    const report = {
      ...DIAGNOSTICS,
      diagnostics: [{ id: 'misplaced_models', title: 'Wrong folder', status: 'warning', summary: '2 models', details: [{ misplaced_models: 2, movable_models: 1 }, `${path} is a text encoder`], actions: [{ id: 'move-misplaced-models', label: 'Move' }] }],
    }
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('move-misplaced-models') ? json({ success: true, count: 1, moved: [], skipped: [{ path, reason: 'no_root' }] }) : url.includes('version-info') ? json({ success: true, version: '1.3.0-abc' }) : json(report),
    )
    const doctor = useDoctor()
    await doctor.run()
    expect(doctor.report.value?.checks[0].details.map((d) => d.text)).toEqual(['Wrong folder: 2 models, 1 can be moved', `${path} is a text encoder`])
    let confirm = autoConfirm(false)
    expect(await doctor.moveMisplaced()).toBe(false)
    confirm.stop()
    expect(confirm.seen[0].message).toContain('Moves 1 models on disk')
    expect(calls(fetchMock).some((c) => c.method === 'POST')).toBe(false)
    confirm = autoConfirm(true)
    expect(await doctor.moveMisplaced()).toBe(true)
    confirm.stop()
    expect(calls(fetchMock).filter((c) => c.method === 'POST').map((c) => c.url)).toEqual(['/api/lm/doctor/move-misplaced-models'])
  })

  it('runs read-only, and the rename fix needs a danger confirm with the counts', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('resolve-filename-conflicts')
        ? json({ success: true, count: 1, renamed: [], skipped: [] })
        : url.includes('version-info')
          ? json({ success: true, version: '1.3.0-abc' })
          : json(DIAGNOSTICS),
    )
    const doctor = useDoctor()
    await doctor.run()
    // The page reports the version of the server it was loaded from (ui_version check).
    expect(calls(fetchMock).find((c) => c.url.includes('diagnostics'))).toMatchObject({ url: '/api/lm/doctor/diagnostics?clientVersion=1.3.0-abc', method: 'GET' })

    let confirm = autoConfirm(false)
    expect(await doctor.resolveConflicts()).toBe(false)
    confirm.stop()
    expect(confirm.seen[0]).toMatchObject({ danger: true })
    expect(confirm.seen[0].message).toContain('Renames duplicate LoRA files on disk (2 files in 1 groups); checkpoints, embeddings and other models are left alone.')
    expect(confirm.seen[0].message).toContain('.civitai.info keep their names')
    expect(calls(fetchMock).some((c) => c.method === 'POST')).toBe(false)

    confirm = autoConfirm(true)
    expect(await doctor.resolveConflicts()).toBe(true)
    confirm.stop()
    expect(calls(fetchMock).filter((c) => c.method === 'POST').map((c) => c.url)).toEqual(['/api/lm/doctor/resolve-filename-conflicts'])
  })

  it('repair cache asks first', async () => {
    fetchMock.mockImplementation(async (url: string) => (url.includes('repair-cache') ? json({ success: true, repaired: [{ label: 'LoRAs' }], failures: [] }) : json(DIAGNOSTICS)))
    const doctor = useDoctor()
    const confirm = autoConfirm(true)
    expect(await doctor.repairCache()).toBe(true)
    confirm.stop()
    expect(confirm.seen[0].message).toContain('not changed')
    expect(calls(fetchMock)[0]).toMatchObject({ url: '/api/lm/doctor/repair-cache', method: 'POST' })
  })

  it('no conflicts: the rename fix does nothing', async () => {
    fetchMock.mockImplementation(async () => json({ ...DIAGNOSTICS, diagnostics: [] }))
    const doctor = useDoctor()
    await doctor.run()
    expect(await doctor.resolveConflicts()).toBe(false)
    expect(calls(fetchMock).some((c) => c.method === 'POST')).toBe(false)
  })

  it('the support bundle posts the report and the page context and saves the zip', async () => {
    const created: string[] = []
    const origCreate = URL.createObjectURL
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      created.push(this.download)
    })
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('export-bundle')
        ? new Response(new Blob(['PK']), { status: 200, headers: { 'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="moobox-lm-doctor-20261201-100000.zip"' } })
        : json(DIAGNOSTICS),
    )
    const doctor = useDoctor()
    await doctor.run()
    expect(await doctor.exportBundle()).toBe(true)
    expect(created).toEqual(['moobox-lm-doctor-20261201-100000.zip'])
    const post = calls(fetchMock).find((c) => c.url.includes('export-bundle'))!
    expect(post).toMatchObject({ url: '/api/lm/doctor/export-bundle', method: 'POST' })
    const body = post.body as { client_context: object; diagnostics: unknown[] }
    expect(Object.keys(body)).toEqual(['summary', 'diagnostics', 'frontend_logs', 'client_context'])
    expect(Object.keys(body.client_context)).toEqual(['url', 'user_agent', 'language', 'app_version'])
    expect(body.diagnostics).toHaveLength(4)
    click.mockRestore()
    URL.createObjectURL = origCreate
  })
})

describe('backups', () => {
  it('normalises the status (newest first) and parses the download name', () => {
    const status = normaliseBackupStatus({
      status: { backupDir: 'C:/s/backups', enabled: true, retentionCount: 5, snapshotCount: 2, latestAutoSnapshot: { name: 'a-auto.zip', size: 3, mtime: 1, is_auto: true } },
      snapshots: [{ name: 'a-auto.zip', size: 3, mtime: 1, is_auto: true }, { name: 'b-manual.zip', size: 4, mtime: 2, is_auto: false }],
    })
    expect(status.snapshots.map((s) => s.name)).toEqual(['b-manual.zip', 'a-auto.zip'])
    expect(status.latestAuto?.auto).toBe(true)
    expect(filenameFromDisposition('attachment; filename="moobox-lm-backup-20261201-100000-manual.zip"', 'x.zip')).toBe('moobox-lm-backup-20261201-100000-manual.zip')
    expect(filenameFromDisposition('attachment; filename="../../evil.zip"', 'x.zip')).toBe('evil.zip')
    expect(filenameFromDisposition(`attachment; filename="_ 5%.zip"; filename*=UTF-8''%C3%A9%205%25.zip`, 'x.zip')).toBe('é 5%.zip')
    expect(filenameFromDisposition(null, 'x.zip')).toBe('x.zip')
  })

  it('restore needs a .zip file and the typed confirm word before anything is sent', async () => {
    expect(validateBackupFile(null)).not.toBeNull()
    expect(validateBackupFile({ name: 'a.json', size: 3 })).not.toBeNull()
    expect(validateBackupFile({ name: 'a.zip', size: 0 })).not.toBeNull()
    expect(validateBackupFile({ name: 'a.ZIP', size: 3 })).toBeNull()
    expect(restoreConfirmed('restore')).toBe(false)
    expect(restoreConfirmed(' RESTORE ')).toBe(true)

    fetchMock.mockImplementation(async (url: string) =>
      url.includes('import')
        ? json({ success: true, restored_files: 3, snapshot_type: 'manual', safety_snapshot: 'moobox-lm-backup-20261201-100000-pre-restore.zip', restart_required: false })
        : json({ success: true, status: {}, snapshots: [] }),
    )
    const backups = useBackups()
    const file = new File(['zip'], 'b.zip')
    expect(await backups.restore(file, 'yes')).toBe(false)
    expect(calls(fetchMock)).toHaveLength(0)
    expect(await backups.restore(file, 'RESTORE')).toBe(true)
    const post = calls(fetchMock)[0]
    expect(post).toMatchObject({ url: '/api/lm/backup/import', method: 'POST' })
    expect([...post.form!.keys()]).toEqual(['archive'])
    expect(calls(fetchMock)[1].url).toBe('/api/lm/backup/status')
  })

  it('export POSTs and downloads the zip under the name the server sends; a JSON error becomes a message', async () => {
    const created: string[] = []
    const origCreate = URL.createObjectURL
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      created.push(this.download)
    })
    fetchMock.mockImplementationOnce(
      async () => new Response(new Blob(['PK']), { status: 200, headers: { 'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="moobox-lm-backup-20261201-100000-manual.zip"' } }),
    )
    const backups = useBackups()
    expect(await backups.exportNow()).toBe(true)
    expect(calls(fetchMock)[0]).toMatchObject({ url: '/api/lm/backup/export', method: 'POST' })
    expect(created).toEqual(['moobox-lm-backup-20261201-100000-manual.zip'])
    fetchMock.mockImplementationOnce(async () => new Response(new Blob(['PK']), { status: 200, headers: { 'Content-Type': 'application/zip' } }))
    expect(await backups.exportNow()).toBe(true)
    expect(created[1]).toBe('moobox-lm-backup.zip')
    fetchMock.mockImplementationOnce(async () => json({ success: false, error: 'No backupable files were found' }, 500))
    await expect(backupApi.export()).rejects.toThrow('No backupable files were found')
    click.mockRestore()
    URL.createObjectURL = origCreate
  })

  it('opens the backup folder with an empty POST', async () => {
    fetchMock.mockImplementation(async () => json({ success: true, mode: 'clipboard', path: 'C:/s/backups' }))
    await useBackups().openFolder()
    expect(calls(fetchMock)[0]).toMatchObject({ url: '/api/lm/backup/open-location', method: 'POST' })
  })
})

// =========================================================================== metadata archive

describe('metadata archive', () => {
  const STATUS = { success: true, isAvailable: true, isEnabled: true, databaseSize: 10, databasePath: 'C:/u/moobox/archive/civitai.sqlite', downloadConfigured: true, problem: null }

  it('normalises the status and checks the address field', () => {
    expect(normaliseArchiveStatus({ ...STATUS, problem: 'The archive has no table models.' })).toEqual({
      available: true,
      enabled: true,
      size: 10,
      path: 'C:/u/moobox/archive/civitai.sqlite',
      downloadConfigured: true,
      problem: 'The archive has no table models.',
    })
    expect(normaliseArchiveStatus({})).toMatchObject({ available: false, downloadConfigured: false, problem: null })
    expect(archiveHost('https://mirror.example:8443/civitai.sqlite?sig=x')).toBe('mirror.example:8443')
    const url = field('metadata_archive_url')
    expect(url.validate!('ftp://x', {})).toEqual({ key: 'set.err.url' })
    expect(url.validate!('', {})).toBeNull()
    expect(url.validate!('http://192.168.1.10:8000/civitai.sqlite', {})).toBeNull()
    expect(field('metadata_provider_order').options!.map((o) => o.value)).toEqual(['civitai_archive_sqlite', 'civitai_sqlite_archive'])
  })

  it('download and removal ask first', async () => {
    fetchMock.mockImplementation(async () => json(STATUS))
    const archive = useMetadataArchive()
    await archive.load()
    let confirm = autoConfirm(false)
    expect(await archive.download('https://mirror.example/civitai.sqlite')).toBe(false)
    expect(await archive.remove()).toBe(false)
    confirm.stop()
    expect(confirm.seen.map((s) => s.danger)).toEqual([false, true])
    expect(confirm.seen[0].message).toBe('Downloads the archive from mirror.example (several GB) into C:/u/moobox/archive/civitai.sqlite, replacing an existing copy, and switches the setting on. Lookups do not use it yet.')
    expect(confirm.seen[0].message).not.toMatch(/GitHub|Hugging Face/)
    expect(calls(fetchMock)).toHaveLength(1)
    confirm = autoConfirm(true)
    expect(await archive.remove()).toBe(true)
    confirm.stop()
    expect(calls(fetchMock)[1]).toMatchObject({ url: '/api/lm/remove-metadata-archive', method: 'POST' })
    expect(archive.status.value?.available).toBe(true)
  })

  it('the panel shows the path and the problem, and disables Download without an address', async () => {
    fetchMock.mockImplementation(async () => json({ ...STATUS, isAvailable: false, isEnabled: false, downloadConfigured: false, problem: 'The file is not an SQLite database.' }))
    const wrapper = mount(MetadataArchivePanel, { props: { savedUrl: '' } })
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('C:/u/moobox/archive/civitai.sqlite')
    expect(text).toContain('The file is not an SQLite database.')
    const download = wrapper.findAll('button').find((button) => button.text().startsWith('Download'))!
    expect(download.attributes('disabled')).toBeDefined()
    // The reason is a visible hint, not a mouse-only title.
    expect(wrapper.get('[data-testid="archive-no-address"]').text()).toContain('Set the archive address')
    wrapper.unmount()
  })

  it('polls the download progress into an activity job while the request is open', async () => {
    vi.useFakeTimers()
    try {
      let release: () => void = () => undefined
      fetchMock.mockImplementation((url: string) => {
        if (url.includes('download-progress')) return Promise.resolve(json({ success: true, status: 'downloading', progress: 40, bytes_downloaded: 400, total_bytes: 1000 }))
        if (url.includes('download-metadata-archive')) return new Promise<Response>((resolve) => (release = () => resolve(json({ success: true, message: 'Metadata archive downloaded and enabled' }))))
        return Promise.resolve(json(STATUS))
      })
      const archive = useMetadataArchive()
      const confirm = autoConfirm(true)
      const run = archive.download('https://mirror.example/civitai.sqlite')
      await vi.advanceTimersByTimeAsync(ARCHIVE_POLL_MS)
      const post = calls(fetchMock).find((call) => call.url.includes('download-metadata-archive'))!
      expect(post).toMatchObject({ method: 'POST', body: {} })
      const id = new URL(post.url, 'http://host').searchParams.get('download_id')!
      expect(id).toMatch(/^metadata_archive_\d+$/)
      expect(calls(fetchMock).some((call) => call.url === `/api/lm/download-progress/${id}`)).toBe(true)
      const job = () => useActivity().entries.value.find((entry) => entry.id.startsWith('job-'))!
      expect(job().detail).toBe('40%')
      expect(archive.busy.value).toBe('download')
      release()
      await expect(run).resolves.toBe(true)
      confirm.stop()
      expect(job()).toMatchObject({ status: 'done', detail: 'Metadata archive downloaded' })
      const polls = calls(fetchMock).filter((call) => call.url.includes('download-progress')).length
      await vi.advanceTimersByTimeAsync(ARCHIVE_POLL_MS * 3)
      expect(calls(fetchMock).filter((call) => call.url.includes('download-progress')).length).toBe(polls)
    } finally {
      vi.useRealTimers()
    }
  })
})
