/**
 * Suggestions under a text box (settings tag, base model and model pickers):
 * a debounced lookup that aborts the previous one, the option list, the
 * highlighted option and the listbox keys (Up/Down wrap, Enter picks the
 * highlighted option, Escape closes). The lookup is passed in, so the same
 * logic serves local filtering and the manager's search routes. `first` is
 * the option a new list highlights; none by default. Nothing runs after the
 * owning component unmounts.
 */

import { onScopeDispose, ref, shallowRef } from 'vue'
import { moveActive, SUGGEST_DEBOUNCE_MS } from '@/utils/suggest'

export interface ValueSuggestion {
  value: string
  /** Shown instead of the value (a model name for a file path). */
  label?: string
  /** Secondary text on the right (a folder, a number of models). */
  detail?: string
}

export type SuggestionLookup<T = ValueSuggestion> = (query: string, signal: AbortSignal) => Promise<T[]>

export function useValueSuggestions<T = ValueSuggestion>(lookup: SuggestionLookup<T>, { debounceMs = SUGGEST_DEBOUNCE_MS, first = -1 } = {}) {
  const options = shallowRef<T[]>([])
  const active = ref(-1)
  const open = ref(false)
  let controller: AbortController | null = null
  let timer: ReturnType<typeof setTimeout> | undefined

  function cancel(): void {
    clearTimeout(timer)
    controller?.abort()
    controller = null
  }

  async function run(query: string): Promise<void> {
    controller?.abort()
    const current = new AbortController()
    controller = current
    try {
      const list = await lookup(query, current.signal)
      if (current.signal.aborted) return
      options.value = list
      active.value = first
      open.value = list.length > 0
    } catch {
      if (!current.signal.aborted) close()
    }
  }

  /** Looks up suggestions for the text after a short pause; a newer call replaces an older one. */
  function suggest(query: string, immediate = false): void {
    clearTimeout(timer)
    if (immediate) void run(query)
    else timer = setTimeout(() => void run(query), debounceMs)
  }

  function close(): void {
    open.value = false
    active.value = -1
  }

  /** Listbox keys; returns true when the key was handled (the caller then does nothing else with it). */
  function onKeydown(event: KeyboardEvent, pick: (option: T) => void): boolean {
    if (!open.value || !options.value.length) return false
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      active.value = moveActive(active.value, options.value.length, event.key === 'ArrowDown' ? 1 : -1)
      return true
    }
    if (event.key === 'Enter' && active.value >= 0) {
      event.preventDefault()
      pick(options.value[active.value])
      close()
      return true
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      close()
      return true
    }
    return false
  }

  onScopeDispose(cancel)

  return { options, active, open, suggest, close, cancel, onKeydown }
}
