/**
 * App-wide toasts and a promise-based confirm dialog.
 *
 * A toast is one of three levels, which set how long it stays and whether the
 * Activity dialog lists it; callers do not pick a duration:
 *   - a brief confirmation (`brief`: Copied, Saved): BRIEF_MS, not listed;
 *   - a result (info, success): PLAIN_MS, or ACTION_MS with an action; an
 *     action with a window (`until`, an Undo) ends the toast with that window;
 *   - a problem (warning, error): stays until it is closed.
 */

import { ref } from 'vue'
import type { PlanItem } from '@/api/types'
import { t } from '@/i18n'

export type ToastKind = 'info' | 'success' | 'warning' | 'error'

export interface ToastAction {
  label: string
  run: () => void
  /** Time (ms) after which the action no longer works (the undo window): the toast goes then and the Activity dialog hides it. */
  until?: number
}

export interface ToastOptions {
  action?: ToastAction
  /** A short confirmation of what the user just did (Copied, Saved): shown briefly and left out of the Activity dialog. */
  brief?: boolean
}

const BRIEF_MS = 3000
const PLAIN_MS = 4000
const ACTION_MS = 10000

export interface Toast {
  id: number
  kind: ToastKind
  message: string
  /** How often this message was shown; a repeat counts up instead of adding a toast. */
  count: number
  action?: ToastAction
  /** Running work (startActivity): the toast stays and shows this until the job ends. `percent` null = amount unknown. */
  progress?: { percent: number | null; detail: string; cancel?: () => void }
}

const toasts = ref<Toast[]>([])
let toastId = 1

export interface ToastRecord {
  id: number
  kind: ToastKind
  message: string
  count: number
  at: number
  action?: ToastAction
}

/** This session's toasts, newest first (the Activity dialog lists them; memory only). */
const history = ref<ToastRecord[]>([])
const HISTORY_SIZE = 50
/** Errors and warnings since the Activity dialog was last open (the dot on its rail button). */
const unread = ref(0)

/**
 * Auto-dismiss timers. While the toast host is hovered or holds focus
 * (`hold`), every timer stops and keeps its remaining time; `release` restarts
 * them, so an Undo toast always gets its full time while the user is not on it.
 * Errors and warnings have no timer, unless their action has a window.
 */
const timers = new Map<number, { remaining: number; started: number; handle?: ReturnType<typeof setTimeout> }>()
let held = false

export interface ConfirmRequest {
  title: string
  message: string
  confirmLabel: string
  /** Label of the dismiss button (default: Cancel). */
  cancelLabel?: string
  danger: boolean
  /** A dry-run plan listed below the message (see PlanList), with the library roots it is shown relative to. */
  plan?: { items: PlanItem[]; roots: string[] }
  choice?: ConfirmChoice
  resolve: (value: boolean) => void
}

/** Options shown as one radio group below the message; the dialog writes the picked option into `value`, which the caller reads after the confirm. */
export interface ConfirmChoice {
  label: string
  options: { value: string; label: string }[]
  value: string
}

const confirmState = ref<ConfirmRequest | null>(null)

export function useToasts() {
  function dismiss(id: number): void {
    clearTimeout(timers.get(id)?.handle)
    timers.delete(id)
    toasts.value = toasts.value.filter((toast) => toast.id !== id)
  }
  function arm(id: number): void {
    const timer = timers.get(id)
    if (!timer) return
    timer.started = Date.now()
    timer.handle = setTimeout(() => dismiss(id), timer.remaining)
  }
  function push(message: string, kind: ToastKind = 'info', { action, brief }: ToastOptions = {}): number {
    const problem = kind === 'error' || kind === 'warning'
    const duration = action?.until ? action.until - Date.now() : problem ? null : action ? ACTION_MS : brief ? BRIEF_MS : PLAIN_MS
    // A repeat (a loop that fails the same way each time) counts up on the toast that is already there. One with an action
    // stays apart: every Undo belongs to its own change.
    const same = action ? undefined : toasts.value.find((toast) => toast.kind === kind && toast.message === message && !toast.action && !toast.progress)
    if (same) {
      const id = same.id
      toasts.value = toasts.value.map((toast) => (toast.id === id ? { ...toast, count: toast.count + 1 } : toast))
      history.value = history.value.map((record) => (record.id === id ? { ...record, count: record.count + 1, at: Date.now() } : record))
      const timer = timers.get(id)
      if (timer) {
        clearTimeout(timer.handle)
        timer.remaining = duration ?? 0
        if (!held) arm(id)
      }
      return id
    }
    const id = toastId++
    // Five are kept: when a sixth arrives the oldest plain one goes, so messages do not push out an Undo or running work.
    if (toasts.value.length >= 5) dismiss((toasts.value.find((toast) => !toast.action && !toast.progress) ?? toasts.value[0]).id)
    toasts.value = [...toasts.value, { id, kind, message, count: 1, action }]
    if (!brief) history.value = [{ id, kind, message, count: 1, at: Date.now(), action }, ...history.value.slice(0, HISTORY_SIZE - 1)]
    if (problem) unread.value += 1
    if (duration === null) return id
    timers.set(id, { remaining: duration, started: 0 })
    if (!held) arm(id)
    return id
  }
  /** The toast of running work; `progress` updates it and the caller dismisses it when the work ends. Not in the history: the job is. */
  function track(message: string, cancel?: () => void): number {
    const id = toastId++
    toasts.value = [...toasts.value, { id, kind: 'info', message, count: 1, progress: { percent: null, detail: '', cancel } }]
    return id
  }
  function progress(id: number, percent: number | null, detail: string): void {
    toasts.value = toasts.value.map((toast) => (toast.id === id && toast.progress ? { ...toast, progress: { ...toast.progress, percent, detail } } : toast))
  }
  /** Runs the action of a message once, from its toast or from the Activity dialog; it is gone from both afterwards. */
  function act(id: number): void {
    const action = history.value.find((record) => record.id === id)?.action
    if (!action) return
    history.value = history.value.map((record) => (record.id === id ? { ...record, action: undefined } : record))
    dismiss(id)
    action.run()
  }
  function hold(): void {
    if (held) return
    held = true
    const now = Date.now()
    for (const timer of timers.values()) {
      clearTimeout(timer.handle)
      timer.handle = undefined
      timer.remaining = Math.max(0, timer.remaining - (now - timer.started))
    }
  }
  function release(): void {
    if (!held) return
    held = false
    for (const id of timers.keys()) arm(id)
  }
  return {
    toasts,
    history,
    unread,
    markRead: () => (unread.value = 0),
    clearHistory: () => {
      history.value = []
      unread.value = 0
    },
    dismiss,
    act,
    push,
    track,
    progress,
    hold,
    release,
    brief: (message: string) => push(message, 'success', { brief: true }),
    success: (message: string, options?: ToastOptions) => push(message, 'success', options),
    warning: (message: string, options?: ToastOptions) => push(message, 'warning', options),
    error: (message: string, options?: ToastOptions) => push(message, 'error', options),
  }
}

export function useConfirm() {
  function confirm(options: { message: string; title?: string; confirmLabel?: string; cancelLabel?: string; danger?: boolean; plan?: { items: PlanItem[]; roots: string[] }; choice?: ConfirmChoice }): Promise<boolean> {
    confirmState.value?.resolve(false)
    return new Promise((resolve) => {
      confirmState.value = {
        title: options.title ?? t('confirm.title'),
        message: options.message,
        confirmLabel: options.confirmLabel ?? t('common.confirm'),
        cancelLabel: options.cancelLabel,
        danger: options.danger ?? false,
        plan: options.plan,
        choice: options.choice,
        resolve: (value) => {
          confirmState.value = null
          resolve(value)
        },
      }
    })
  }
  return { confirm, confirmState }
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // Fallback for non-secure contexts (plain http on a LAN address).
    try {
      const area = document.createElement('textarea')
      area.value = text
      area.setAttribute('readonly', '')
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      const ok = document.execCommand('copy')
      area.remove()
      return ok
    } catch {
      return false
    }
  }
}
