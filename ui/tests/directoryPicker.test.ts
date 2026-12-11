/**
 * Directory picker (Phase 10 item 1): the promise dialog (start path, server
 * default, up / open / create, create error codes, a failed listing keeps the
 * previous one) and the Settings path field (browse button, path check line).
 * Mocked fetch only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount as vueMount, type VueWrapper } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import DirectoryPickerDialog from '@/components/DirectoryPickerDialog.vue'
import SettingsField from '@/components/settings/SettingsField.vue'
import { useDirectoryPicker } from '@/composables/useDirectoryPicker'
import { ALL_FIELDS } from '@/config/settingsSchema'
import { setBasePathsForTesting } from '@/utils/basePath'
import { checkMessage } from '@/utils/directories'
import { t } from '@/i18n'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const listing = (current: string, parent: string | null, names: string[]) => ({
  success: true,
  current_path: current,
  parent_path: parent,
  directories: names.map((name) => ({ name, path: `${current}/${name}`, is_parent: false })),
})

const fetchMock = vi.fn()
const mounted: VueWrapper[] = []
const mount = ((...args: Parameters<typeof vueMount>) => {
  const wrapper = vueMount(...args)
  mounted.push(wrapper as VueWrapper)
  return wrapper
}) as typeof vueMount
const body = () => new DOMWrapper(document.body)
const sent = () =>
  fetchMock.mock.calls.map(([url, init]) => ({
    url: new URL(String(url), 'http://x').pathname,
    method: (init as RequestInit | undefined)?.method,
    body: (init as RequestInit | undefined)?.body ? JSON.parse(String((init as RequestInit).body)) : undefined,
  }))

beforeEach(() => {
  setBasePathsForTesting({ appBase: 'http://host/lm-ui/', appPath: '/lm-ui/', mountPrefix: '' })
  fetchMock.mockReset()
  setFetch(fetchMock)
})
afterEach(() => {
  useDirectoryPicker().pickerState.value?.resolve(null)
  while (mounted.length) mounted.pop()!.unmount()
  setFetch(null)
  setBasePathsForTesting(null)
})

async function openPicker(initial: string) {
  const result = useDirectoryPicker().pickDirectory(initial)
  mount(DirectoryPickerDialog, { attachTo: document.body })
  await flushPromises()
  return { result }
}

describe('directory picker dialog', () => {
  it('opens on the given path and resolves with the chosen folder', async () => {
    fetchMock.mockResolvedValue(json(listing('/data/loras', '/data', ['a', 'b'])))
    const { result } = await openPicker('/data/loras')
    expect(sent()[0]).toEqual({ url: '/api/lm/browse-directory', method: 'POST', body: { path: '/data/loras' } })
    expect(body().findAll('[role="option"]').map((o) => o.text())).toEqual(['a', 'b'])
    await body().get('[data-testid="picker-select"]').trigger('click')
    expect(await result).toBe('/data/loras')
  })

  it('an empty path lets the server choose, and Cancel resolves null', async () => {
    fetchMock.mockResolvedValue(json(listing('/home/me', '/home', [])))
    const { result } = await openPicker('')
    expect(sent()[0].body).toEqual({ path: '' })
    expect(body().text()).toContain(t('picker.noFolders'))
    await body().findAll('button').find((b) => b.text() === t('common.cancel'))!.trigger('click')
    expect(await result).toBeNull()
  })

  it('a start path that is gone falls back to the server default', async () => {
    fetchMock.mockResolvedValueOnce(json({ success: false, error: 'Directory does not exist' }, 404)).mockResolvedValueOnce(json(listing('/home/me', '/home', ['x'])))
    await openPicker('/gone')
    expect(sent().map((c) => c.body)).toEqual([{ path: '/gone' }, { path: '' }])
    expect(body().get('[data-testid="picker-current"]').text()).toBe('/home/me')
  })

  it('opens a folder with Enter and goes up with Backspace', async () => {
    fetchMock
      .mockResolvedValueOnce(json(listing('/data', '/', ['a', 'b'])))
      .mockResolvedValueOnce(json(listing('/data/b', '/data', [])))
      .mockResolvedValueOnce(json(listing('/data', '/', ['a', 'b'])))
    await openPicker('/data')
    const list = body().get('[role="listbox"]')
    await list.trigger('keydown', { key: 'ArrowDown' })
    expect(list.attributes('aria-activedescendant')).toBe('dir-picker-option-1')
    await list.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(sent()[1].body).toEqual({ path: '/data/b' })
    await body().get('[role="listbox"]').trigger('keydown', { key: 'Backspace' })
    await flushPromises()
    expect(sent()[2].body).toEqual({ path: '/data' })
  })

  it('goes to a typed path; without a parent the Up button is disabled', async () => {
    fetchMock.mockResolvedValueOnce(json(listing('/', null, ['data']))).mockResolvedValueOnce(json(listing('/data', '/', [])))
    await openPicker('/')
    expect(body().get(`button[aria-label="${t('picker.up')}"]`).attributes('disabled')).toBeDefined()
    await body().get(`input[aria-label="${t('picker.pathLabel')}"]`).setValue('/data')
    await body().get('form').trigger('submit')
    await flushPromises()
    expect(sent()[1].body).toEqual({ path: '/data' })
    expect(body().get(`button[aria-label="${t('picker.up')}"]`).attributes('disabled')).toBeUndefined()
  })

  it('a failed listing keeps the previous one and shows the error', async () => {
    fetchMock.mockResolvedValueOnce(json(listing('/data', '/', ['a']))).mockResolvedValueOnce(json({ success: false, error: 'Permission denied' }, 403))
    await openPicker('/data')
    await body().get('[role="option"] button').trigger('click')
    await flushPromises()
    expect(body().get('[data-testid="picker-error"]').text()).toContain('Permission denied')
    expect(body().get('[data-testid="picker-current"]').text()).toBe('/data')
    expect(body().findAll('[role="option"]')).toHaveLength(1)
  })

  it('creates a folder and enters it; each error code shows its own text', async () => {
    fetchMock.mockResolvedValue(json(listing('/data', '/', [])))
    const { result } = await openPicker('/data')
    await body().findAll('button').find((b) => b.text() === t('picker.newFolder'))!.trigger('click')
    const submit = async (name: string) => {
      await body().get('#dir-picker-new').setValue(name)
      await body().get('#dir-picker-new').element.closest('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
      await flushPromises()
    }
    const codes: [string, number, Parameters<typeof t>[0]][] = [
      ['name_required', 400, 'picker.err.nameRequired'],
      ['name_invalid', 400, 'picker.err.nameInvalid'],
      ['already_exists', 409, 'picker.err.alreadyExists'],
      ['permission_denied', 403, 'picker.err.permissionDenied'],
    ]
    for (const [code, status, key] of codes) {
      fetchMock.mockResolvedValueOnce(json({ success: false, error: 'english', error_code: code }, status))
      await submit('x')
      expect(body().get('[data-testid="picker-create-error"]').text()).toBe(t(key))
    }
    fetchMock.mockResolvedValueOnce(json({ success: false, error: 'Failed to create folder: disk', error_code: 'create_failed' }, 500))
    await submit('x')
    expect(body().get('[data-testid="picker-create-error"]').text()).toBe('Failed to create folder: disk')

    fetchMock.mockResolvedValueOnce(json({ success: true, path: '/data/new', name: 'new' })).mockResolvedValueOnce(json(listing('/data/new', '/data', [])))
    await submit('new')
    expect(sent().find((c) => c.url.endsWith('/create-directory'))?.body).toEqual({ path: '/data', name: 'x' })
    expect(body().find('#dir-picker-new').exists()).toBe(false)
    await body().get('[data-testid="picker-select"]').trigger('click')
    expect(await result).toBe('/data/new')
  })

  it('the drive list (no current path) cannot be selected', async () => {
    fetchMock.mockResolvedValue(json({ success: true, current_path: '', parent_path: null, directories: [{ name: 'C:\\', path: 'C:\\' }] }))
    await openPicker('__drives__')
    expect(body().get('[data-testid="picker-select"]').attributes('disabled')).toBeDefined()
    expect(body().get('[data-testid="picker-current"]').text()).toBe(t('picker.drives'))
  })
})

describe('path field', () => {
  const field = (key: string) => ALL_FIELDS.find((f) => f.key === key)!
  const mountField = (key: string, value = '') => mount(SettingsField, { props: { field: field(key), value }, attachTo: document.body })
  const browse = 'button[aria-label^="Browse"]'

  it('shows a browse button on folder path fields only', () => {
    expect(mountField('recipes_path').find(browse).exists()).toBe(true)
    expect(mountField('example_images_path').find(browse).exists()).toBe(true)
    expect(mountField('aria2c_path').find(browse).exists()).toBe(false)
    const plain = ALL_FIELDS.find((f) => f.type === 'text')!
    expect(mount(SettingsField, { props: { field: plain, value: '' } }).find(browse).exists()).toBe(false)
  })

  it('labels the root options with the shortest part that tells them apart', () => {
    const rootOptions = ['G:/ComfyUI/models/unet', 'G:/ComfyUI/models/diffusion_models', 'H:/other/models/unet', 'G:/ComfyUI/output/loras']
    const wrapper = mount(SettingsField, { props: { field: field('default_unet_root'), value: '', rootOptions } })
    expect(wrapper.findAll('option').map((option) => option.text())).toEqual([
      expect.any(String),
      '…/ComfyUI/models/unet',
      '…/models/diffusion_models',
      '…/other/models/unet',
      '…/output/loras',
      t('set.root.add'),
    ])
  })

  it('checks the path on blur and shows its state', async () => {
    const wrapper = mountField('recipes_path', 'D:/recipes')
    fetchMock.mockResolvedValueOnce(json({ success: true, path: 'D:/recipes', exists: false, is_directory: false, readable: false, writable: false, error_code: 'path_not_found' }))
    await wrapper.get('input').trigger('blur')
    await flushPromises()
    expect(sent()[0]).toEqual({ url: '/api/lm/validate-path', method: 'POST', body: { path: 'D:/recipes', expect: 'directory' } })
    expect(wrapper.get('[data-testid="path-check"]').text()).toBe(t('picker.check.notFound'))
    await wrapper.setProps({ value: 'D:/other' })
    expect(wrapper.find('[data-testid="path-check"]').exists()).toBe(false)
  })

  it('an empty path is not checked; a found folder says so', async () => {
    const wrapper = mountField('workflow_path', '')
    await wrapper.get('input').trigger('blur')
    expect(fetchMock).not.toHaveBeenCalled()
    await wrapper.setProps({ value: 'D:/workflows' })
    fetchMock.mockResolvedValueOnce(json({ success: true, path: 'D:/workflows', exists: true, is_directory: true, readable: true, writable: true, error_code: null }))
    await wrapper.get('input').trigger('blur')
    await flushPromises()
    expect(sent()[0].body).toEqual({ path: 'D:/workflows', expect: 'directory' })
    expect(wrapper.get('[data-testid="path-check"]').text()).toBe(t('picker.check.ok'))
  })

  it('a file field is checked as a file', async () => {
    const wrapper = mountField('aria2c_path', 'C:/aria2c.exe')
    fetchMock.mockResolvedValueOnce(json({ success: true, path: 'C:/aria2c.exe', exists: true, is_directory: false, readable: true, writable: true, error_code: null }))
    await wrapper.get('input').trigger('blur')
    await flushPromises()
    expect(sent()[0].body).toEqual({ path: 'C:/aria2c.exe', expect: 'file' })
    expect(wrapper.get('[data-testid="path-check"]').text()).toBe(t('picker.check.okFile'))
  })

  it('Browse opens the picker on the typed path and fills the field with the choice', async () => {
    const wrapper = mountField('wildcard_path', 'D:/w')
    await wrapper.get(browse).trigger('click')
    const request = useDirectoryPicker().pickerState.value
    expect(request?.initial).toBe('D:/w')
    fetchMock.mockResolvedValueOnce(json({ success: true, path: 'D:/picked', exists: true, is_directory: true, readable: true, writable: true, error_code: null }))
    request?.resolve('D:/picked')
    await flushPromises()
    expect(wrapper.emitted('update')?.[0]).toEqual(['D:/picked'])
  })

  it('maps check codes to messages', () => {
    const base = { path: 'p', exists: true, is_directory: true, readable: true, writable: true }
    expect(checkMessage({ ...base, error_code: null }, false)).toBe('picker.check.ok')
    expect(checkMessage({ ...base, error_code: null }, true)).toBe('picker.check.okFile')
    expect(checkMessage({ ...base, error_code: 'not_writable' }, false)).toBe('picker.check.notWritable')
    expect(checkMessage({ ...base, error_code: 'not_a_directory' }, false)).toBe('picker.check.notDirectory')
    expect(checkMessage({ ...base, error_code: 'not_a_file' }, true)).toBe('picker.check.notFile')
  })
})
