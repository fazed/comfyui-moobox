<script setup lang="ts">
/**
 * App-wide toasts, all of one width (30rem, narrower on small screens), centred at the bottom of the page area (`<main>`, so on
 * phones they sit above the bottom navigation), drawn inverted (text colour on the page
 * colour) so they stand out in both themes without a colour of their own; the
 * kind shows as the icon. Errors and warnings stay until they are closed and
 * sit in an assertive live region of their own, below the other messages.
 * Running work (a job of startActivity) is a toast with a progress bar and
 * Cancel between the two; its updates are not announced, its result is.
 * Hovering the stack or moving focus into it (Tab to an Undo button) pauses
 * every auto-dismiss timer until the pointer / focus leaves again (useToasts().hold / release). Alt+T moves the focus to the
 * newest message (its Undo button first); acting on it or closing it returns
 * the focus to where it was.
 *
 * The stack stays clear of what else floats at that edge: the selection bar
 * publishes the room it takes as --lm-toast-lift (LibrarySelectionBar.vue), and
 * on phones, where a toast is nearly as wide as the page, it starts above the
 * grid's back-to-top button.
 */
import { computed, nextTick, ref } from 'vue'
import { useEventListener } from '@vueuse/core'
import AppIcon, { type IconName } from './AppIcon.vue'
import { useToasts, type ToastKind } from '@/composables/useFeedback'
import { SHORTCUTS } from '@/config/shortcuts'
import { t } from '@/i18n'

const { toasts, dismiss, act, hold, release } = useToasts()
const host = ref<HTMLElement | null>(null)
/** Focus before Alt+T, restored after the toast it reached is acted on or closed. */
let returnFocus: HTMLElement | null = null

useEventListener(document, 'keydown', (event: KeyboardEvent) => {
  // `code`: Alt+T types a symbol in `key` on macOS.
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.code !== 'KeyT' || !toasts.value.length) return
  const newest = toasts.value[toasts.value.length - 1]
  const target = host.value?.querySelector(`[data-toast="${newest.id}"] button`) as HTMLElement | null
  if (!target) return
  event.preventDefault()
  if (!host.value?.contains(document.activeElement)) returnFocus = document.activeElement as HTMLElement | null
  target.focus()
})

async function close(id: number, run = dismiss): Promise<void> {
  const hadFocus = !!host.value?.contains(document.activeElement)
  run(id)
  if (!hadFocus) return
  await nextTick()
  returnFocus?.focus()
  returnFocus = null
}

const ICON: Record<ToastKind, IconName> = { info: 'sparkle', success: 'check', warning: 'alert', error: 'ban' }

const isProblem = (kind: ToastKind) => kind === 'error' || kind === 'warning'
/** The live regions are always in the page: a screen reader only announces what is added to an existing one. */
const regions = computed(() => [
  { role: 'status', live: 'polite' as const, items: toasts.value.filter((toast) => !toast.progress && !isProblem(toast.kind)) },
  { role: 'group', live: 'off' as const, items: toasts.value.filter((toast) => toast.progress) },
  { role: 'alert', live: 'assertive' as const, items: toasts.value.filter((toast) => isProblem(toast.kind)) },
])

function onFocusOut(event: FocusEvent): void {
  const host = event.currentTarget as HTMLElement
  if (!host.contains(event.relatedTarget as Node | null)) release()
}
</script>

<template>
  <!-- pointer-events-auto: toast actions (Undo) stay clickable while a modal Reka layer disables the page. -->
  <div
    ref="host"
    class="pointer-events-auto absolute inset-x-0 bottom-[max(var(--lm-space-4),calc(var(--lm-toast-lift,0px)+var(--lm-space-2)))] z-90 mx-auto flex w-[min(30rem,calc(100%-var(--lm-space-8)))] flex-col items-center phone:bottom-[max(3.25rem,calc(var(--lm-toast-lift,0px)+var(--lm-space-2)))]"
    data-toast-host
    @pointerenter="hold"
    @pointerleave="release"
    @focusin="hold"
    @focusout="onFocusOut"
  >
    <div v-for="region in regions" :key="region.role" class="flex w-full flex-col items-center" :role="region.role" :aria-live="region.live">
      <TransitionGroup
        enter-active-class="transition-[opacity,translate] duration-(--lm-motion-normal)"
        leave-active-class="transition-[opacity,translate] duration-(--lm-motion-normal)"
        enter-from-class="translate-y-[8px] opacity-0"
        leave-to-class="translate-y-[8px] opacity-0"
      >
        <div
          v-for="toast in region.items"
          :key="toast.id"
          class="mt-2 flex w-full items-center gap-3 rounded-lg bg-fg py-2 pr-2 pl-3 text-sm text-page shadow-lg"
          :data-kind="toast.kind"
          :data-toast="toast.id"
        >
          <AppIcon :name="toast.progress ? 'refresh' : ICON[toast.kind]" class="flex-none" />
          <span v-if="toast.progress" class="grid min-w-0 flex-1 gap-1" data-toast-progress>
            <span>{{ toast.message }}</span>
            <span v-if="toast.progress.detail" class="text-xs whitespace-pre-line wrap-anywhere">{{ toast.progress.detail }}</span>
            <span
              class="h-[4px] overflow-hidden rounded-pill bg-page/25"
              role="progressbar"
              aria-valuemin="0"
              aria-valuemax="100"
              :aria-valuenow="toast.progress.percent ?? undefined"
              :aria-label="toast.message"
            >
              <span v-if="toast.progress.percent === null" class="block h-full animate-skeleton bg-page motion-reduce:animate-none"></span>
              <span v-else class="block h-full bg-page transition-[width]" :style="{ width: `${toast.progress.percent}%` }"></span>
            </span>
          </span>
          <span v-else class="min-w-0 flex-1 whitespace-pre-line">{{ toast.message }}</span>
          <span v-if="toast.count > 1" class="flex-none font-mono text-xs tabular-nums" data-toast-count>{{ t('toast.times', { count: toast.count }) }}</span>
          <button
            v-if="toast.progress?.cancel"
            type="button"
            class="min-h-control-sm flex-none cursor-pointer rounded-sm px-2 font-bold underline underline-offset-2 focus-visible:outline-page"
            @click="toast.progress.cancel()"
          >
            {{ t('common.cancel') }}
          </button>
          <button
            v-if="toast.action"
            type="button"
            class="min-h-control-sm flex-none cursor-pointer rounded-sm px-2 font-bold underline underline-offset-2 focus-visible:outline-page"
            :aria-keyshortcuts="SHORTCUTS.toasts.aria"
            @click="close(toast.id, act)"
          >
            {{ toast.action.label }}
          </button>
          <button
            type="button"
            class="inline-grid size-control-sm flex-none cursor-pointer place-items-center rounded-sm focus-visible:outline-page"
            :aria-label="t('common.close')"
            @click="close(toast.id)"
          >
            <AppIcon name="close" :size="14" />
          </button>
        </div>
      </TransitionGroup>
    </div>
  </div>
</template>
