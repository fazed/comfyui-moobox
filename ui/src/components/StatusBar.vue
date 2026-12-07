<script setup lang="ts">
/**
 * Bottom status bar of the app shell: refresh / scan state, the browse page's
 * result count (polite live region) and selection size, and the download
 * queue (active count with overall progress and speed; queued, paused, failed
 * and rate limited only when they apply, a quiet idle text otherwise), a link
 * to the Downloads page. The NSFW switch before it saves `show_only_sfw`, the
 * setting of Settings > Content; the open library or recipes page reloads.
 * Hidden on phones, where the bottom navigation takes the edge (the phone
 * toolbar keeps its own screen-reader count).
 * Inside ComfyUI's MooBox LM panel (embed mode) it ends with a link that opens
 * the current page in a browser tab of its own.
 */
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import { useAppSettings } from '@/composables/useAppSettings'
import { useDownloadQueue } from '@/composables/useDownloadQueue'
import { useToasts } from '@/composables/useFeedback'
import { pageStatus } from '@/composables/usePageStatus'
import { useRefresh } from '@/composables/useRefresh'
import { isEmbedded } from '@/utils/embed'
import { formatSpeed, progressPercent } from '@/utils/format'
import { t } from '@/i18n'

const refresh = useRefresh()
// Embed mode: the address of the current page, which the frame's own address never shows.
const embedded = isEmbedded()
const route = useRoute()
const router = useRouter()
const standaloneHref = computed(() => router.resolve(route.fullPath).href)
const { queue, stats, worker, active, paused } = useDownloadQueue(5000)
const { settings, load: loadSettings, save: saveSettings } = useAppSettings()
const toasts = useToasts()
void loadSettings()

const sfwOnly = computed(() => settings.value?.show_only_sfw === true)
const savingSfw = ref(false)

async function toggleSfw(): Promise<void> {
  if (savingSfw.value) return
  savingSfw.value = true
  try {
    await saveSettings({ show_only_sfw: !sfwOnly.value })
  } catch (error) {
    toasts.error(t('status.nsfwFailed', { message: (error as Error).message }))
  } finally {
    savingSfw.value = false
  }
}

const scanText = computed(() => {
  if (!refresh.busy.value) return ''
  return refresh.phase.value === 'scanning' ? t('refresh.scanning') : t('refresh.busy')
})

const downloadText = computed(() => {
  const parts: string[] = []
  const running = active.value
  if (paused.value) parts.push(t('status.downloadsPaused'))
  if (running.length) {
    const percent = running.reduce((sum, item) => sum + progressPercent(item.progress, item.bytes_downloaded, item.total_bytes), 0) / running.length
    parts.push(t('status.downloading', { count: running.length, percent: Math.floor(percent) }))
    const speed = formatSpeed(running.reduce((sum, item) => sum + (item.bytes_per_second ?? 0), 0))
    if (speed) parts.push(speed)
  }
  const queued = queue.value.filter((item) => item.status === 'queued').length
  const held = queue.value.filter((item) => item.status === 'paused').length
  if (queued) parts.push(t('status.queued', { count: queued }))
  if (held) parts.push(t('status.pausedItems', { count: held }))
  if (stats.value.failed) parts.push(t('status.failed', { count: stats.value.failed }))
  if (worker.value?.rate_limited) parts.push(t('status.rateLimited'))
  return parts.length ? parts.join(' · ') : t('status.downloadsIdle')
})
</script>

<template>
  <footer
    class="flex min-h-[1.75rem] min-w-0 flex-none items-center gap-5 hairline-t border-border bg-rail px-4 text-xs text-muted tabular-nums phone:hidden"
    :aria-label="t('status.label')"
  >
    <span v-if="scanText" class="flex-none">{{ scanText }}</span>
    <span class="flex-none" aria-live="polite">{{ pageStatus.count }}</span>
    <span v-if="pageStatus.selected" class="flex-none">{{ t('library.selected', { count: pageStatus.selected }) }}</span>
    <button
      v-if="settings"
      type="button"
      role="switch"
      class="ml-auto flex-none cursor-pointer border-0 bg-transparent p-0 text-xs text-muted hover:text-fg"
      :aria-checked="sfwOnly"
      :title="t('status.nsfwSwitch')"
      :aria-busy="savingSfw"
      data-testid="status-nsfw"
      @click="toggleSfw"
    >{{ sfwOnly ? t('status.nsfwHidden') : t('status.nsfwShown') }}</button>
    <!-- Shrinks with an ellipsis on narrow windows; the full text is its tooltip. -->
    <RouterLink
      to="/downloads"
      class="min-w-0 truncate text-muted no-underline hover:text-fg"
      :class="{ 'ml-auto': !settings }"
      :title="downloadText"
      data-testid="status-downloads"
    >{{ downloadText }}</RouterLink>
    <!-- Inside ComfyUI's MooBox LM panel: the current page in a browser tab of its own (phones have it in the More sheet). -->
    <a
      v-if="embedded"
      :href="standaloneHref"
      target="_blank"
      rel="noopener"
      class="flex flex-none items-center gap-1 text-muted no-underline hover:text-fg"
      :title="t('embed.openInTabHint')"
      data-testid="status-open-tab"
    ><AppIcon name="external" :size="12" />{{ t('embed.openInTab') }}</a>
  </footer>
</template>
