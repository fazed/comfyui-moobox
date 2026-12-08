/**
 * Model source download (Phase 10 item 10b): the URL table for repository and file forms, the requests (bare-array
 * file list, one blocking download per file, progress polling), the run as an activity job and the dialog flow
 * from the download dialog. Every backend call goes to a mocked fetch: nothing is downloaded.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { modelSourcesApi } from '@/api/endpoints'
import { setFetch } from '@/api/http'
import DownloadDialog from '@/components/DownloadDialog.vue'
import SourceDownloadDialog from '@/components/SourceDownloadDialog.vue'
import { useActivity } from '@/composables/useActivity'
import { useToasts } from '@/composables/useFeedback'
import { runSourceDownloads, SOURCE_POLL_MS } from '@/composables/useSourceDownload'
import { parseSourceDownload } from '@/utils/modelSources'

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const jobs = () => useActivity().entries.value.filter((entry) => entry.id.startsWith('job-'))

describe('source download URLs', () => {
  it.each([
    ['https://huggingface.co/user/repo', { platform: 'huggingface', repo: 'user/repo' }],
    ['user/repo', { platform: 'huggingface', repo: 'user/repo' }],
    ['https://huggingface.co/user/repo/tree/main', { platform: 'huggingface', repo: 'user/repo' }],
    ['https://huggingface.co/user/repo/blob/main/sub/model.safetensors', { platform: 'huggingface', repo: 'user/repo', revision: 'main', filename: 'sub/model.safetensors' }],
    ['https://huggingface.co/user/repo/resolve/abc123/m%20x.safetensors?download=true', { platform: 'huggingface', repo: 'user/repo', revision: 'abc123', filename: 'm x.safetensors' }],
    ['https://modelscope.cn/models/user/repo', { platform: 'modelscope', repo: 'user/repo' }],
    ['https://modelscope.cn/models/user/repo/resolve/master/a.safetensors', { platform: 'modelscope', repo: 'user/repo', revision: 'master', filename: 'a.safetensors' }],
    ['https://openmodeldb.info/models/4x-UltraSharp', { platform: 'openmodeldb', repo: '4x-UltraSharp' }],
  ])('%s', (input, expected) => {
    expect(parseSourceDownload(input)).toMatchObject(expected)
  })

  it('leaves Civitai input, TensorArt and ModelScope International (no download), several entries and other sites to the Civitai flow', () => {
    for (const input of ['123', 'https://civitai.com/models/10', 'https://tensor.art/models/123', 'https://www.modelscope.ai/models/user/repo', 'user/repo user/other', 'https://example.com/a/b', '']) {
      expect(parseSourceDownload(input)).toBeNull()
    }
  })
})

describe('source download requests', () => {
  const fetchMock = vi.fn()
  beforeEach(() => {
    fetchMock.mockReset()
    setFetch(fetchMock)
  })
  afterEach(() => setFetch(null))
  const last = () => {
    const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
    return { url, method: init.method, body: init.body ? JSON.parse(String(init.body)) : undefined }
  }

  it('files: a bare array, the revision only when given', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json([{ filename: 'a.safetensors', size: 5 }])))
    await expect(modelSourcesApi.files('huggingface', 'user/repo')).resolves.toEqual([{ filename: 'a.safetensors', size: 5 }])
    expect(last().url).toBe('/api/lm/model-source-files?platform=huggingface&repo=user%2Frepo')
    await modelSourcesApi.files('modelscope', 'user/repo', 'master')
    expect(last().url).toContain('revision=master')
  })

  it('an {error} answer without success throws with the message', async () => {
    fetchMock.mockResolvedValue(json({ error: 'Repository not found' }, 404))
    await expect(modelSourcesApi.files('huggingface', 'user/none')).rejects.toThrow('Repository not found')
  })

  it('download is a POST; progress is a GET of the id', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json({ success: true })))
    await modelSourcesApi.download({ platform: 'huggingface', repo: 'u/r', filename: 'a.safetensors', model_root: 'D:/loras', download_id: 'x1' })
    expect(last()).toMatchObject({ url: '/api/lm/download-model-source', method: 'POST', body: { download_id: 'x1', model_root: 'D:/loras' } })
    await modelSourcesApi.downloadProgress('x 1')
    expect(last()).toMatchObject({ url: '/api/lm/download-progress/x%201', method: 'GET' })
  })
})

describe('source download run', () => {
  const fetchMock = vi.fn()
  const toasts = useToasts()
  const target = { platform: 'huggingface', label: 'Hugging Face', repo: 'user/repo', revision: 'main' }
  const posts = () => (fetchMock.mock.calls as [string, RequestInit][]).filter(([url]) => url.endsWith('download-model-source')).map(([, init]) => JSON.parse(String(init.body)))

  beforeEach(() => {
    vi.useFakeTimers()
    fetchMock.mockReset()
    toasts.toasts.value = []
    setFetch(fetchMock)
  })
  afterEach(() => {
    vi.useRealTimers()
    setFetch(null)
  })

  it('one request per file, in order, each with its own id; the job counts them and ends done', async () => {
    let release: () => void = () => undefined
    fetchMock.mockImplementation((url: string) => {
      if (url.includes('download-progress')) return Promise.resolve(json({ success: true, progress: 42, bytes_per_second: 1048576 }))
      return new Promise<Response>((resolve) => {
        release = () => resolve(json({ success: true, path: 'x' }))
      })
    })
    const run = runSourceDownloads({ target, filenames: ['a.safetensors', 'sub/b.safetensors'], root: 'D:/loras', folder: 'x/y', repoFolder: false })
    await vi.advanceTimersByTimeAsync(SOURCE_POLL_MS)
    expect(posts()).toHaveLength(1)
    expect(posts()[0]).toMatchObject({ platform: 'huggingface', repo: 'user/repo', filename: 'a.safetensors', revision: 'main', model_root: 'D:/loras', relative_path: 'x/y', use_default_paths: false })
    expect(jobs()[0].detail).toContain('42%')
    expect(jobs()[0].detail).toContain('(1/2)')
    release()
    await vi.advanceTimersByTimeAsync(0)
    expect(posts()).toHaveLength(2)
    expect(posts()[1].filename).toBe('sub/b.safetensors')
    expect(posts()[1].download_id).not.toBe(posts()[0].download_id)
    release()
    await expect(run).resolves.toBe(2)
    expect(jobs()[0]).toMatchObject({ status: 'done', percent: 100 })
    expect(toasts.toasts.value.at(-1)!.message).toContain('2 downloaded')
  })

  it('the site layout sends use_default_paths and no folder', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json({ success: true })))
    const run = runSourceDownloads({ target, filenames: ['a.safetensors'], root: 'D:/loras', folder: 'ignored', repoFolder: true })
    await vi.advanceTimersByTimeAsync(0)
    await run
    expect(posts()[0]).toMatchObject({ use_default_paths: true })
    expect(posts()[0].relative_path).toBeUndefined()
  })

  it('a failed file is counted and reported, the others still run', async () => {
    fetchMock.mockImplementation((url: string, init: RequestInit) => {
      if (url.includes('download-progress')) return Promise.resolve(json({ success: false, error: 'Download ID not found' }, 404))
      return Promise.resolve(JSON.parse(String(init.body)).filename === 'a.safetensors' ? json({ success: false, error: 'Gated repository' }, 500) : json({ success: true }))
    })
    const run = runSourceDownloads({ target, filenames: ['a.safetensors', 'b.safetensors'], root: 'D:/loras', folder: '', repoFolder: false })
    await vi.advanceTimersByTimeAsync(0)
    await expect(run).resolves.toBe(1)
    expect(posts()).toHaveLength(2)
    expect(jobs()[0].status).toBe('done')
    expect(jobs()[0].detail).toBe('1 downloaded, 1 failed. a.safetensors: Gated repository')
    expect(toasts.toasts.value.at(-1)!.message).toContain('Gated repository')
  })

  it('every file failing marks the job failed', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(json({ success: false, error: 'boom' }, 500)))
    const run = runSourceDownloads({ target, filenames: ['a.safetensors'], root: 'D:/loras', folder: '', repoFolder: false })
    await vi.advanceTimersByTimeAsync(0)
    await expect(run).resolves.toBe(0)
    expect(jobs()[0].status).toBe('failed')
  })
})

describe('source download dialog', () => {
  const fetchMock = vi.fn()
  const files = [
    { filename: 'big.safetensors', size: 4_000_000_000 },
    { filename: 'small.safetensors', size: 1_000_000 },
  ]
  beforeEach(() => {
    fetchMock.mockReset()
    fetchMock.mockImplementation((url: string) => {
      if (url.includes('model-source-files')) return Promise.resolve(json(files))
      if (url.endsWith('/loras/roots')) return Promise.resolve(json({ success: true, roots: ['D:/loras', 'E:/loras'] }))
      if (url.includes('/loras/folder-tree')) return Promise.resolve(json({ success: true, tree: {} }))
      if (url.endsWith('/settings')) return Promise.resolve(json({ success: true, settings: { default_lora_root: 'E:/loras' } }))
      if (url.endsWith('download-model-source')) return Promise.resolve(json({ success: true }))
      return Promise.resolve(json({ success: true }))
    })
    setFetch(fetchMock)
  })
  afterEach(() => setFetch(null))
  const body = () => document.body

  it('a file URL preselects its file; Download starts one request and closes the dialog', async () => {
    const wrapper = mount(SourceDownloadDialog, {
      props: { prefix: 'loras', target: { platform: 'huggingface', label: 'Hugging Face', repo: 'user/repo', revision: 'main', filename: 'small.safetensors' } },
      attachTo: document.body,
    })
    await flushPromises()
    expect(body().querySelector('[data-testid="source-counts"]')!.textContent).toContain('1 selected')
    const boxes = [...body().querySelectorAll<HTMLInputElement>('[data-testid="source-files"] input')]
    expect(boxes.map((box) => box.checked)).toEqual([false, true])
    expect((body().querySelector('#source-root') as HTMLSelectElement).value).toBe('E:/loras')
    ;(body().querySelector('form') as HTMLFormElement).dispatchEvent(new Event('submit', { cancelable: true }))
    await flushPromises()
    const posted = (fetchMock.mock.calls as [string, RequestInit][]).filter(([url]) => url.endsWith('download-model-source')).map(([, init]) => JSON.parse(String(init.body)))
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ filename: 'small.safetensors', model_root: 'E:/loras', revision: 'main' })
    expect(wrapper.emitted('close')).toBeTruthy()
    wrapper.unmount()
  })

  it('a repository starts with nothing selected: no request until a file is ticked', async () => {
    const wrapper = mount(SourceDownloadDialog, { props: { prefix: 'loras', target: { platform: 'huggingface', label: 'Hugging Face', repo: 'user/repo' } }, attachTo: document.body })
    await flushPromises()
    const submit = body().querySelector('button[type="submit"]') as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    ;(body().querySelectorAll<HTMLInputElement>('[data-testid="source-files"] input')[0]).click()
    await flushPromises()
    expect(submit.disabled).toBe(false)
    expect(body().querySelector('[data-testid="source-counts"]')!.textContent).toContain('1 selected')
    wrapper.unmount()
  })

  it('the download dialog hands a repository URL to the source dialog and Back returns to the input', async () => {
    const wrapper = mount(DownloadDialog, { props: { prefix: 'loras', initialInput: 'https://huggingface.co/user/repo' }, attachTo: document.body })
    await flushPromises()
    expect(body().querySelector('[data-testid="source-repo"]')!.textContent).toContain('user/repo')
    expect((fetchMock.mock.calls as [string][]).some(([url]) => url.includes('civitai'))).toBe(false)
    const back = [...body().querySelectorAll('button')].find((button) => button.textContent?.includes('Edit list')) as HTMLButtonElement
    back.click()
    await flushPromises()
    expect(body().querySelector('#download-input')).not.toBeNull()
    wrapper.unmount()
  })

  it('a listing error is shown and nothing can be downloaded', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.includes('model-source-files') ? Promise.resolve(json({ error: 'Repository not found' }, 404)) : Promise.resolve(json({ success: true, roots: ['D:/loras'], tree: {}, settings: {} })),
    )
    const wrapper = mount(SourceDownloadDialog, { props: { prefix: 'loras', target: { platform: 'huggingface', label: 'Hugging Face', repo: 'user/none' } }, attachTo: document.body })
    await flushPromises()
    expect(body().textContent).toContain('Repository not found')
    expect((body().querySelector('button[type="submit"]') as HTMLButtonElement).disabled).toBe(true)
    wrapper.unmount()
  })
})
