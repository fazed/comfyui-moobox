/**
 * Living logo eyes: the one shared pointermove listener, prefers-reduced-motion
 * and the idle timers stopped on unmount.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import BrandMark from '@/components/BrandMark.vue'

function mockReducedMotion(reduced: boolean): void {
  window.matchMedia = ((query: string) => ({
    matches: reduced && query.includes('prefers-reduced-motion'),
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as typeof window.matchMedia
}

function pointerCalls(spy: { mock: { calls: unknown[][] } }): number {
  return spy.mock.calls.filter(([type]) => type === 'pointermove').length
}

describe('useLogoEyes in BrandMark', () => {
  const originalMatchMedia = window.matchMedia

  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    window.matchMedia = originalMatchMedia
  })

  // The mark sits at 0,0 with a 26px box, so its centre is 13,13.
  function placeMark(): void {
    vi.spyOn(SVGElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 26, 26))
  }

  function movePointer(x: number, y: number): void {
    window.dispatchEvent(new PointerEvent('pointermove', { clientX: x, clientY: y }))
    vi.advanceTimersByTime(20)
  }

  const eyeStyles = (wrapper: ReturnType<typeof mount>) => wrapper.findAll('path').slice(1).map((eye) => eye.attributes('style') ?? '')

  it('shares one passive pointermove listener between logos and removes it with the last one', () => {
    mockReducedMotion(false)
    const add = vi.spyOn(window, 'addEventListener')
    const remove = vi.spyOn(window, 'removeEventListener')
    const first = mount(BrandMark)
    const second = mount(BrandMark)
    expect(pointerCalls(add)).toBe(1)
    expect(add.mock.calls.find(([type]) => type === 'pointermove')![2]).toEqual({ passive: true })
    first.unmount()
    expect(pointerCalls(remove)).toBe(0)
    second.unmount()
    expect(pointerCalls(remove)).toBe(1)
  })

  it('stays static under prefers-reduced-motion: no listener, no idle timers', async () => {
    mockReducedMotion(true)
    placeMark()
    const add = vi.spyOn(window, 'addEventListener')
    const wrapper = mount(BrandMark)
    expect(pointerCalls(add)).toBe(0)
    expect(vi.getTimerCount()).toBe(0)
    movePointer(40, 13)
    vi.advanceTimersByTime(30000)
    await wrapper.vm.$nextTick()
    for (const style of eyeStyles(wrapper)) expect(style).not.toContain('transform')
    wrapper.unmount()
  })

  it('cancels its idle timers on unmount', () => {
    mockReducedMotion(false)
    const wrapper = mount(BrandMark)
    expect(vi.getTimerCount()).toBeGreaterThan(0)
    wrapper.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
