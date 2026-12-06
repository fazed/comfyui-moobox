/**
 * Phase 6f accessibility pass: modal semantics of the overlay primitives,
 * the keyboard route to a toast's Undo and the note when the highlight
 * colour was adjusted for contrast.
 */
import { afterEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { AlertDialog, AlertDialogContent, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import ThemeOptions from '@/components/ThemeOptions.vue'
import ToastHost from '@/components/ToastHost.vue'
import { useAppearance } from '@/composables/useAppearance'
import { useToasts } from '@/composables/useFeedback'
import { SHORTCUTS } from '@/config/shortcuts'

afterEach(() => {
  document.body.innerHTML = ''
})

describe('overlay primitives', () => {
  it.each([
    ['Dialog', Dialog, DialogContent, DialogTitle],
    ['AlertDialog', AlertDialog, AlertDialogContent, AlertDialogTitle],
    ['Sheet', Sheet, SheetContent, SheetTitle],
  ] as const)('%s content is an aria-modal dialog', async (_name, Root, Content, Title) => {
    const wrapper = mount(
      defineComponent({ setup: () => () => h(Root, { open: true }, { default: () => h(Content, null, { default: () => [h(Title, null, { default: () => 'Title' }), h('button', 'OK')] }) }) }),
      { attachTo: document.body },
    )
    await flushPromises()
    const dialog = document.body.querySelector('[role="dialog"], [role="alertdialog"]')!
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    wrapper.unmount()
  })
})

describe('toast keyboard route', () => {
  it('Alt+T moves focus to the newest Undo; acting on it returns focus', async () => {
    const toasts = useToasts()
    toasts.toasts.value.forEach((toast) => toasts.dismiss(toast.id))
    const wrapper = mount(ToastHost, { attachTo: document.body })
    const origin = document.createElement('button')
    document.body.appendChild(origin)
    origin.focus()
    let undone = 0
    toasts.push('Moved 3 models', 'success', 30000, { label: 'Undo', run: () => undone++ })
    await nextTick()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: '†', code: 'KeyT', altKey: true, bubbles: true, cancelable: true }))
    const undo = document.activeElement as HTMLButtonElement
    expect(undo.textContent?.trim()).toBe('Undo')
    expect(undo.getAttribute('aria-keyshortcuts')).toBe(SHORTCUTS.toasts.aria)

    undo.click()
    await flushPromises()
    expect(undone).toBe(1)
    expect(toasts.toasts.value).toHaveLength(0)
    expect(document.activeElement).toBe(origin)
    wrapper.unmount()
  })
})


describe('highlight picker', () => {
  it('says when a custom colour was adjusted for contrast', async () => {
    const appearance = useAppearance()
    const wrapper = mount(ThemeOptions)
    appearance.setHighlight('#ffffff')
    await nextTick()
    const note = wrapper.get('[data-testid="highlight-adjusted"]')
    expect(note.attributes('role')).toBe('status')
    expect(note.text()).toMatch(/Adjusted to #[0-9a-f]{6}/)

    appearance.setHighlight('#1d5fa8')
    await nextTick()
    expect(wrapper.find('[data-testid="highlight-adjusted"]').exists()).toBe(false)
    appearance.setHighlight('mono')
    wrapper.unmount()
  })
})

describe('appearance options (concept popover)', () => {
  it('shows theme, density and text size as segmented radio strips and names every swatch', async () => {
    const appearance = useAppearance()
    const wrapper = mount(ThemeOptions)
    const strips = wrapper.findAll('.lm-seg')
    expect(strips).toHaveLength(3)
    for (const strip of strips) {
      const radios = strip.findAll('input[type="radio"]')
      expect(radios.length).toBeGreaterThan(1)
      expect(new Set(radios.map((radio) => radio.attributes('name'))).size).toBe(1)
    }
    expect(strips[0]!.text()).toContain('System')
    // Each swatch keeps an accessible name and shows it as a caption.
    const swatches = wrapper.findAll('input[type="radio"][aria-label]').filter((radio) => radio.attributes('name')?.endsWith('-highlight'))
    expect(swatches.length).toBeGreaterThan(4)
    expect(wrapper.text()).toContain('Mono')
    appearance.setScale('l')
    await nextTick()
    expect(wrapper.text()).toContain('Base text 18 px')
    appearance.setScale('m')
    wrapper.unmount()
  })
})
