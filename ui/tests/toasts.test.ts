/**
 * Toasts: five kept, auto-dismiss timers that pause while the host is hovered
 * or focused and resume with the time that was left (review A9); errors and
 * warnings stay until closed and are announced assertively.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { useToasts } from '@/composables/useFeedback'
import ToastHost from '@/components/ToastHost.vue'
import LibrarySelectionBar from '@/components/LibrarySelectionBar.vue'
import { startActivity } from '@/composables/useActivity'

const toasts = useToasts()

beforeEach(() => {
  vi.useFakeTimers()
  toasts.release()
  toasts.toasts.value.forEach((toast) => toasts.dismiss(toast.id))
})
afterEach(() => vi.useRealTimers())

describe('useToasts', () => {
  it('keeps the five newest toasts', () => {
    for (let i = 1; i <= 7; i++) toasts.push(`toast ${i}`)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['toast 3', 'toast 4', 'toast 5', 'toast 6', 'toast 7'])
  })

  it('drops the oldest toast without an action first', () => {
    toasts.success('Deleted', { action: { label: 'Undo', run: () => undefined } })
    for (let i = 1; i <= 5; i++) toasts.push(`toast ${i}`)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['Deleted', 'toast 2', 'toast 3', 'toast 4', 'toast 5'])
  })

  it('keeps an error and a warning until they are closed', () => {
    const error = toasts.error('Could not move the file')
    toasts.warning('2 files were skipped')
    toasts.success('Saved')
    vi.advanceTimersByTime(600000)
    expect(toasts.toasts.value.map((toast) => toast.kind)).toEqual(['error', 'warning'])
    toasts.dismiss(error)
    expect(toasts.toasts.value.map((toast) => toast.kind)).toEqual(['warning'])
  })

  it('counts a repeated message on one toast and restarts its timer', () => {
    const first = toasts.brief('Copied')
    vi.advanceTimersByTime(2900)
    expect(toasts.brief('Copied')).toBe(first)
    toasts.error('Could not read a.safetensors')
    toasts.error('Could not read a.safetensors')
    toasts.error('Could not read a.safetensors')
    expect(toasts.toasts.value.map((toast) => [toast.message, toast.count])).toEqual([['Copied', 2], ['Could not read a.safetensors', 3]])
    expect(toasts.history.value[0]).toMatchObject({ message: 'Could not read a.safetensors', count: 3 })
    vi.advanceTimersByTime(2999)
    expect(toasts.toasts.value).toHaveLength(2)
    vi.advanceTimersByTime(1)
    expect(toasts.toasts.value).toHaveLength(1)
  })

  it('keeps toasts with an action apart, also with the same text', () => {
    const action = { label: 'Undo', run: () => undefined }
    toasts.success('Deleted 1 model', { action })
    toasts.success('Deleted 1 model', { action })
    toasts.success('Deleted 1 model')
    expect(toasts.toasts.value.map((toast) => toast.count)).toEqual([1, 1, 1])
  })

  it('pauses every timer while held and resumes with the remaining time', () => {
    toasts.success('undo me')
    vi.advanceTimersByTime(3600)
    toasts.hold()
    vi.advanceTimersByTime(60000)
    expect(toasts.toasts.value).toHaveLength(1)
    toasts.release()
    vi.advanceTimersByTime(399)
    expect(toasts.toasts.value).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(toasts.toasts.value).toHaveLength(0)
  })

  it('starts a toast pushed while held only on release', () => {
    toasts.hold()
    toasts.push('later')
    vi.advanceTimersByTime(60000)
    expect(toasts.toasts.value).toHaveLength(1)
    toasts.release()
    vi.advanceTimersByTime(4000)
    expect(toasts.toasts.value).toHaveLength(0)
  })
})

describe('toast levels', () => {
  it('a brief confirmation goes first and is not listed in the Activity dialog', () => {
    const before = toasts.history.value.length
    toasts.brief('Copied')
    toasts.success('Renamed to a.safetensors')
    expect(toasts.history.value).toHaveLength(before + 1)
    expect(toasts.history.value[0].message).toBe('Renamed to a.safetensors')
    vi.advanceTimersByTime(3000)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['Renamed to a.safetensors'])
    vi.advanceTimersByTime(1000)
    expect(toasts.toasts.value).toHaveLength(0)
  })

  it('a result with an action stays longer; an action with a window ends the toast with it, also for a warning', () => {
    toasts.success('Added to the tray', { action: { label: 'Open', run: () => undefined } })
    toasts.warning('Deleted 2 of 3 models', { action: { label: 'Undo', run: () => undefined, until: Date.now() + 18000 } })
    toasts.warning('1 model was skipped')
    vi.advanceTimersByTime(9999)
    expect(toasts.toasts.value).toHaveLength(3)
    vi.advanceTimersByTime(1)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['Deleted 2 of 3 models', '1 model was skipped'])
    vi.advanceTimersByTime(8000)
    expect(toasts.toasts.value.map((toast) => toast.message)).toEqual(['1 model was skipped'])
  })
})

describe('ToastHost', () => {
  it('announces problems in an assertive region and the rest politely', async () => {
    const wrapper = mount(ToastHost, { attachTo: document.body })
    expect(wrapper.find('[role="alert"]').exists()).toBe(true)
    toasts.success('Saved')
    toasts.error('Could not save')
    toasts.warning('Saved with 1 problem')
    await nextTick()
    const alert = wrapper.get('[role="alert"][aria-live="assertive"]')
    expect(alert.findAll('[data-toast]').map((toast) => toast.attributes('data-kind'))).toEqual(['error', 'warning'])
    expect(wrapper.get('[role="status"][aria-live="polite"]').text()).toBe('Saved')
    toasts.error('Could not save')
    await nextTick()
    expect(alert.get('[data-toast-count]').text()).toBe('x2')
    wrapper.unmount()
  })

  it('holds the timers on hover and on focus, and runs the action once', async () => {
    const run = vi.fn()
    const wrapper = mount(ToastHost, { attachTo: document.body })
    toasts.success('Deleted', { action: { label: 'Undo', run } })
    await nextTick()
    const host = wrapper.get('[data-toast-host]')
    await host.trigger('pointerenter')
    vi.advanceTimersByTime(30000)
    expect(toasts.toasts.value).toHaveLength(1)
    await host.trigger('pointerleave')
    await host.trigger('focusin')
    vi.advanceTimersByTime(30000)
    expect(toasts.toasts.value).toHaveLength(1)
    const undo = wrapper.findAll('button').find((button) => button.text() === 'Undo')!
    await undo.trigger('click')
    expect(run).toHaveBeenCalledTimes(1)
    expect(toasts.toasts.value).toHaveLength(0)
    wrapper.unmount()
  })
})

describe('toast position', () => {
  it('the selection bar publishes its room as --lm-toast-lift and removes it when it goes', async () => {
    const observed: (() => void)[] = []
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private callback: () => void) {}
        observe() {
          observed.push(this.callback)
        }
        disconnect() {}
      },
    )
    const section = document.createElement('section')
    document.body.appendChild(section)
    const wrapper = mount(LibrarySelectionBar, { props: { count: 1, hidden: 0, hasItems: true, hint: '' }, attachTo: section })
    await nextTick()
    const bar = wrapper.element as HTMLElement
    Object.defineProperty(bar, 'offsetParent', { value: section })
    section.getBoundingClientRect = () => ({ bottom: 600 }) as DOMRect
    bar.getBoundingClientRect = () => ({ top: 510 }) as DOMRect
    observed.forEach((callback) => callback())
    expect(document.documentElement.style.getPropertyValue('--lm-toast-lift')).toBe('90px')
    wrapper.unmount()
    expect(document.documentElement.style.getPropertyValue('--lm-toast-lift')).toBe('')
    section.remove()
    vi.unstubAllGlobals()
  })

  it('reads the lift in its bottom offset and is centred in its parent', () => {
    const wrapper = mount(ToastHost)
    const classes = wrapper.get('[data-toast-host]').classes().join(' ')
    expect(classes).toContain('var(--lm-toast-lift,0px)')
    expect(classes).toContain('absolute inset-x-0')
    expect(classes).toContain('mx-auto')
    wrapper.unmount()
  })
})

describe('progress toast of a job', () => {
  it('shows the progress with Cancel, is not counted as a message and becomes the result', async () => {
    const cancel = vi.fn()
    const wrapper = mount(ToastHost, { attachTo: document.body })
    const before = toasts.history.value.length
    const job = startActivity('Refreshing metadata', 4, cancel)
    job.progress(1)
    await nextTick()
    const toast = wrapper.get('[role="group"] [data-toast]')
    expect(toast.text()).toContain('Refreshing metadata')
    expect(toast.text()).toContain('1 of 4')
    expect(toast.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('25')
    expect(toasts.history.value).toHaveLength(before)
    vi.advanceTimersByTime(600000)
    expect(toasts.toasts.value).toHaveLength(1)
    await toast.findAll('button').find((button) => button.text() === 'Cancel')!.trigger('click')
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(toasts.toasts.value).toHaveLength(1)
    job.finish('3 updated, 1 failed.', true, 'warning')
    await nextTick()
    expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
    expect(toasts.toasts.value.map((entry) => [entry.kind, entry.message])).toEqual([['warning', '3 updated, 1 failed.']])
    expect(toasts.history.value[0].message).toBe('3 updated, 1 failed.')
    wrapper.unmount()
  })

  it('still reports the result after its toast was closed, and nothing for an empty summary', () => {
    const job = startActivity('Scanning the library')
    toasts.dismiss(toasts.toasts.value[0].id)
    job.progress(1)
    job.finish('Scan finished.')
    expect(toasts.toasts.value.map((entry) => entry.message)).toEqual(['Scan finished.'])
    toasts.dismiss(toasts.toasts.value[0].id)
    startActivity('Scanning the library').finish('', true)
    expect(toasts.toasts.value).toHaveLength(0)
  })

  it('is not pushed out by plain messages', () => {
    startActivity('Scanning the library')
    for (let i = 1; i <= 6; i++) toasts.push(`toast ${i}`)
    expect(toasts.toasts.value.map((entry) => entry.message)).toEqual(['Scanning the library', 'toast 3', 'toast 4', 'toast 5', 'toast 6'])
  })
})
