<script setup lang="ts">
/**
 * App navigation: a vertical icon rail on the left (brand, the four
 * libraries, Preset Stacks, Updates with the likely-update badge, Downloads with the queue
 * badge (the queue details are in the status bar); at the bottom Search, Appearance, Settings,
 * Activity (with the running-work count) and a More menu with Statistics, Assistant, Diagnostics and Help),
 * plus the send tray (count badge; the button is hidden while the tray is empty). Every entry is an icon button with an accessible
 * name, a tooltip on hover and focus, and `aria-current="page"` when active.
 * `?` opens Help (outside text fields, menus and dialogs).
 *
 * Phones get a bottom bar with the four libraries and a "More" button that
 * opens the remaining entries (and the appearance options) in a bottom sheet.
 *
 * Inside ComfyUI's MooBox LM panel (embed mode) the sheet ends with a link that opens the current page in a browser
 * tab of its own; wider layouts have that link in the status bar.
 */
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useEventListener, useMediaQuery } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import AppearancePopover from './AppearancePopover.vue'
import BottomSheet from './BottomSheet.vue'
import BrandMark from './BrandMark.vue'
import ThemeOptions from './ThemeOptions.vue'
import type { IconName } from './icons'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { useActivity } from '@/composables/useActivity'
import { useAppSettings } from '@/composables/useAppSettings'
import { useDownloadQueue } from '@/composables/useDownloadQueue'
import { useHelpDialog } from '@/composables/useHelpDialog'
import { useSendTray } from '@/composables/useSendTray'
import { useTrashDialog } from '@/composables/useTrashDialog'
import { useLikelyCountsTriggers, useUpdateNotifications, useUpdatesSummary } from '@/composables/useUpdates'
import MenuButton, { type MenuEntry } from './MenuButton.vue'
import { NAV_TABS, RAIL_MORE, RAIL_PAGES, RAIL_TOOLS, enabledFeatureTabs, isNavActive } from '@/config/navigation'
import { SHORTCUTS } from '@/config/shortcuts'
import { shouldHandleShortcut } from '@/utils/browse'
import { isEmbedded } from '@/utils/embed'
import { rekaLayerOpen } from '@/utils/dismiss'
import { likelySplitText } from '@/utils/updates'
import { t, type MessageKey } from '@/i18n'

// The dialogs load on first use (out of the entry chunk); each renders nothing until its code arrived.
const GlobalSearchDialog = defineAsyncComponent(() => import('./GlobalSearchDialog.vue'))
const HelpDialog = defineAsyncComponent(() => import('./HelpDialog.vue'))
const NotificationsDialog = defineAsyncComponent(() => import('./NotificationsDialog.vue'))
const SendTraySheet = defineAsyncComponent(() => import('./SendTraySheet.vue'))
const TrashDialog = defineAsyncComponent(() => import('./TrashDialog.vue'))

interface RailEntry {
  to: string
  label: string
  icon: IconName
  badge?: string
  /** Paused download queue: the entry stays muted-warning while not active. */
  warn?: boolean
  testid?: string
}

const route = useRoute()
// Embed mode: the address of the current page without the embed flag, for the "open in a browser tab" link.
const embedded = isEmbedded()
const router = useRouter()
const standaloneHref = computed(() => router.resolve(route.fullPath).href)
const isPhone = useMediaQuery('(max-width: 720px)')
const searchOpen = ref(false)
// The palette mounts on its first open and stays mounted (keeps its text and close animation).
const searchUsed = ref(false)
watch(searchOpen, (open) => (searchUsed.value ||= open))
const moreOpen = ref(false)
/** The rail dialog that is open (Help, Notifications), mounted while open. */
const dialog = ref<'help' | 'notifications' | null>(null)
// Help can also be requested from elsewhere (the welcome toast's "Take the tour").
const helpRequest = useHelpDialog()
watch(helpRequest.requested, (tab) => tab && openDialog('help'))
// Help sits in the rail's More menu (desktop) and in the More sheet (phone); the Activity dialog keeps its rail button.
const DIALOGS: { id: 'help' | 'notifications'; label: MessageKey; icon: IconName }[] = [
  { id: 'help', label: 'rail.help', icon: 'help' },
  { id: 'notifications', label: 'rail.notifications', icon: 'bell' },
]
const RAIL_DIALOGS = DIALOGS.filter((entry) => entry.id === 'notifications')

const { active, waiting, paused, worker } = useDownloadQueue(5000)
const queueBusy = computed(() => active.value.length + waiting.value.length > 0)

// Likely-update count for the badge, with the split per type in its name and
// tooltip. Read-only overview endpoint, never a scan or a Civitai request:
// after the shell is up, after each Updates page load and when the tab
// becomes visible again (throttled). No polling.
// "Show update notifications" off (Activity dialog) hides only this badge and the count in the name.
const updatesSummary = useUpdatesSummary()
const showUpdateNotifications = useUpdateNotifications()
const likelyUpdates = computed(() => (showUpdateNotifications.value ? updatesSummary.total.value : 0))
const updatesLabel = computed(() =>
  likelyUpdates.value
    ? t('topbar.updatesCount', {
        count: likelyUpdates.value,
        updates: likelyUpdates.value === 1 ? t('updates.update') : t('updates.updatesWord'),
        split: likelySplitText(updatesSummary.byPrefix),
      })
    : t('topbar.updates'),
)
useLikelyCountsTriggers()

const libraries = computed<RailEntry[]>(() => NAV_TABS.map((tab) => ({ ...tab, label: t(tab.label) })))
// Opt-in libraries (Other models, ...) get a rail entry only while their feature is on; the phone bar keeps the four
// main libraries and lists them first in the More sheet. Settings are loaded once and cached app-wide.
const { settings, load: loadSettings } = useAppSettings()
void loadSettings()
const featureLibraries = computed<RailEntry[]>(() => enabledFeatureTabs(settings.value).map((tab) => ({ ...tab, label: t(tab.label) })))
const railLibraries = computed<RailEntry[]>(() => {
  const recipes = libraries.value.findIndex((entry) => entry.to === '/recipes')
  return [...libraries.value.slice(0, recipes), ...featureLibraries.value, ...libraries.value.slice(recipes)]
})
const pages = computed<RailEntry[]>(() =>
  RAIL_PAGES.map((page) => {
    if (page.to === '/updates') {
      return { ...page, label: updatesLabel.value, badge: likelyUpdates.value ? String(likelyUpdates.value) : '', testid: 'rail-updates' }
    }
    if (page.to === '/downloads') {
      const badge = worker.value?.rate_limited ? '!' : queueBusy.value ? `${active.value.length}/${active.value.length + waiting.value.length}` : ''
      // The queue details are in the status bar; the name only says the queue is paused (the icon changes too).
      return { ...page, label: t(paused.value ? 'rail.downloadsPaused' : page.label), icon: paused.value ? 'pause' : page.icon, badge, warn: paused.value }
    }
    return { ...page, label: t(page.label) }
  }),
)
const tools = computed<RailEntry[]>(() => RAIL_TOOLS.map((tool) => ({ ...tool, label: t(tool.label) })))

// The Activity button counts the work in progress (scan, downloads, example images, bulk jobs) and shows a dot for
// errors and warnings that came in since the dialog was last open.
const activity = useActivity()
function dialogLabel(id: 'help' | 'notifications', label: MessageKey): string {
  if (id !== 'notifications') return t(label)
  if (activity.unread.value) return t('rail.notificationsUnread', { count: activity.unread.value })
  return activity.running.value ? t('rail.notificationsRunning', { count: activity.running.value }) : t(label)
}
const moreEntries = computed<RailEntry[]>(() => RAIL_MORE.map((entry) => ({ ...entry, label: t(entry.label) })))
const morePages = computed(() => [...featureLibraries.value, ...pages.value, ...moreEntries.value, ...tools.value])
// The desktop More menu: its pages, then Help. The button is filled while one of its pages is open.
const moreMenu = computed<MenuEntry[]>(() => [
  ...moreEntries.value.map((entry) => ({ id: entry.to, label: entry.label, icon: entry.icon })),
  { id: 'help', label: t('rail.help'), icon: 'help' },
])
const moreMenuActive = computed(() => moreEntries.value.some((entry) => isNavActive(entry.to, route.path)))

function selectMore(id: string): void {
  if (id === 'help') openDialog('help')
  else void router.push(id)
}

// The send tray (useSendTray.ts): its `open` is shared, so a toast's "Open tray" opens it too.
const tray = useSendTray()
// "Recently deleted" opens from the library Tools menu, the palette and Settings (useTrashDialog.ts).
const trash = useTrashDialog()
const trayLabel = computed(() => (tray.count.value ? t('tray.railCount', { count: tray.count.value }) : t('tray.railEmpty')))

function openTray(): void {
  moreOpen.value = false
  tray.open.value = true
}

const isActive = (to: string) => isNavActive(to, route.path)

const railButton =
  'relative inline-grid size-[2.75rem] flex-none cursor-pointer place-items-center rounded-md text-muted no-underline transition-colors hover:bg-sunken hover:text-fg aria-[current=page]:bg-accent aria-[current=page]:text-on-accent'
// Rows of the phone "More" sheet (concept menu items): text in the text colour, icons muted, the current page filled.
const moreRow =
  'lm-row flex min-h-touch cursor-pointer items-center gap-3 px-2 text-left text-fg no-underline [&>svg]:text-muted [&.is-selected>svg]:text-on-accent'
// Phone bottom bar: the current page's icon gets the highlight pill (the rail's current-page fill).
const phoneItem =
  'group flex min-h-touch min-w-0 flex-1 flex-col items-center justify-center gap-[0.125rem] px-1 pt-1 pb-[0.125rem] text-[0.75rem] text-muted no-underline aria-[current=page]:font-medium aria-[current=page]:text-fg'
const phoneIcon =
  'inline-grid h-[1.625rem] w-[3rem] place-items-center rounded-pill transition-colors group-aria-[current=page]:bg-accent group-aria-[current=page]:text-on-accent group-aria-expanded:bg-sunken group-aria-expanded:text-fg'
const badgeClass =
  'pointer-events-none absolute -top-[0.125rem] -right-[0.125rem] min-w-[1.125rem] rounded-pill bg-accent px-1 text-center font-mono text-xs leading-[1.125rem] font-bold text-on-accent tabular-nums ring-2 ring-rail'

function openSearch(): void {
  moreOpen.value = false
  searchOpen.value = true
}

function closeHelp(): void {
  helpRequest.close()
  dialog.value = null
}

function openDialog(id: 'help' | 'notifications'): void {
  moreOpen.value = false
  dialog.value = id
}

useEventListener(document, 'keydown', (event: KeyboardEvent) => {
  if (!shouldHandleShortcut(event, '?', rekaLayerOpen())) return
  event.preventDefault()
  openDialog('help')
})

function isEditable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))
}

/** "/" (outside text fields) or Ctrl/Cmd+K opens the palette (handled here: the palette itself loads on first open). */
useEventListener(document, 'keydown', (event: KeyboardEvent) => {
  if (event.defaultPrevented || searchOpen.value) return
  const ctrlK = (event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k'
  const slash = event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !isEditable(event.target)
  if (!ctrlK && !slash) return
  if (rekaLayerOpen()) return
  event.preventDefault()
  searchOpen.value = true
})
</script>

<template>
  <!-- Phone: bottom bar with the libraries and "More". -->
  <nav
    v-if="isPhone"
    class="flex flex-none items-stretch justify-around hairline-t border-border bg-rail px-1 pb-[env(safe-area-inset-bottom)]"
    :aria-label="t('nav.main')"
  >
    <RouterLink
      v-for="entry in libraries"
      :key="entry.to"
      :to="entry.to"
      :class="phoneItem"
      :aria-current="isActive(entry.to) ? 'page' : undefined"
    >
      <span :class="phoneIcon"><AppIcon :name="entry.icon" :size="18" /></span>
      <span class="max-w-full truncate">{{ entry.label }}</span>
    </RouterLink>
    <button type="button" :class="[phoneItem, 'cursor-pointer']" aria-haspopup="dialog" :aria-expanded="moreOpen" @click="moreOpen = true">
      <span :class="phoneIcon"><AppIcon name="more" :size="18" /></span>
      <span class="max-w-full truncate">{{ t('rail.more') }}</span>
    </button>
  </nav>

  <!-- Desktop and tablet: the icon rail. -->
  <TooltipProvider v-else>
    <nav
      class="flex w-rail flex-none flex-col items-center gap-1 overflow-y-auto hairline-r border-border bg-rail py-3"
      :aria-label="t('nav.main')"
    >
      <Tooltip>
        <TooltipTrigger as-child>
          <RouterLink to="/loras" class="mb-3 inline-grid size-[2.75rem] place-items-center rounded-md text-fg no-underline" :aria-label="t('nav.home')">
            <BrandMark :size="32" />
          </RouterLink>
        </TooltipTrigger>
        <TooltipContent side="right">{{ t('app.title') }}</TooltipContent>
      </Tooltip>

      <Tooltip v-for="entry in [...railLibraries, ...pages]" :key="entry.to">
        <TooltipTrigger as-child>
          <RouterLink
            :to="entry.to"
            :class="[railButton, entry.warn && 'text-warning']"
            :aria-label="entry.label"
            :aria-current="isActive(entry.to) ? 'page' : undefined"
            :data-testid="entry.testid"
          >
            <AppIcon :name="entry.icon" :size="20" />
            <span v-if="entry.badge" :class="badgeClass" aria-hidden="true">{{ entry.badge }}</span>
          </RouterLink>
        </TooltipTrigger>
        <TooltipContent side="right">{{ entry.label }}</TooltipContent>
      </Tooltip>

      <span class="flex-1" aria-hidden="true"></span>

      <Tooltip v-if="tray.count.value">
        <TooltipTrigger as-child>
          <button type="button" :class="railButton" :aria-label="trayLabel" aria-haspopup="dialog" data-testid="rail-tray" @click="openTray">
            <AppIcon name="inbox" :size="20" />
            <span :class="badgeClass" aria-hidden="true">{{ tray.count.value }}</span>
          </button>
        </TooltipTrigger>
        <TooltipContent side="right">{{ trayLabel }}</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger as-child>
          <button type="button" :class="railButton" :aria-label="t('topbar.searchGlobalLabel')" :aria-keyshortcuts="SHORTCUTS.search.aria" aria-haspopup="dialog" @click="openSearch">
            <AppIcon name="search" :size="20" />
          </button>
        </TooltipTrigger>
        <TooltipContent side="right">{{ t('rail.searchHint') }}</TooltipContent>
      </Tooltip>
      <AppearancePopover :button-class="railButton" />
      <Tooltip v-for="entry in tools" :key="entry.to">
        <TooltipTrigger as-child>
          <RouterLink :to="entry.to" :class="railButton" :aria-label="entry.label" :aria-current="isActive(entry.to) ? 'page' : undefined">
            <AppIcon :name="entry.icon" :size="20" />
          </RouterLink>
        </TooltipTrigger>
        <TooltipContent side="right">{{ entry.label }}</TooltipContent>
      </Tooltip>
      <Tooltip v-for="entry in RAIL_DIALOGS" :key="entry.id">
        <TooltipTrigger as-child>
          <button
            type="button"
            :class="railButton"
            :aria-label="dialogLabel(entry.id, entry.label)"
            aria-haspopup="dialog"
            @click="openDialog(entry.id)"
          >
            <AppIcon :name="entry.icon" :size="20" />
            <span v-if="entry.id === 'notifications' && activity.running.value" :class="badgeClass" aria-hidden="true">{{ activity.running.value }}</span>
            <span
              v-if="entry.id === 'notifications' && activity.unread.value"
              class="pointer-events-none absolute -right-[0.125rem] -bottom-[0.125rem] size-[0.625rem] rounded-pill bg-danger ring-2 ring-rail"
              aria-hidden="true"
              data-testid="rail-unread"
            ></span>
          </button>
        </TooltipTrigger>
        <TooltipContent side="right">{{ dialogLabel(entry.id, entry.label) }}</TooltipContent>
      </Tooltip>
      <MenuButton
        :label="t('rail.more')"
        compact
        side="right"
        :icon-size="20"
        :button-class="[railButton, moreMenuActive && 'bg-accent text-on-accent'].filter(Boolean).join(' ')"
        :items="moreMenu"
        data-testid="rail-more"
        @select="selectMore"
      />
    </nav>
  </TooltipProvider>

  <GlobalSearchDialog v-if="searchUsed" v-model:open="searchOpen" @dialog="openDialog" />
  <HelpDialog v-if="dialog === 'help'" :tab="helpRequest.requested.value ?? 'shortcuts'" @close="closeHelp" />
  <NotificationsDialog v-if="dialog === 'notifications'" @close="dialog = null" />
  <SendTraySheet v-if="tray.open.value" @close="tray.open.value = false" />
  <TrashDialog v-if="trash.open.value" @close="trash.open.value = false" />

  <BottomSheet v-if="moreOpen" :title="t('rail.more')" title-id="rail-more-title" @close="moreOpen = false">
    <div class="grid gap-1 pb-2">
      <button type="button" :class="moreRow" @click="openSearch">
        <AppIcon name="search" :size="18" />{{ t('topbar.searchGlobalLabel') }}
      </button>
      <button type="button" :class="moreRow" @click="openTray">
        <AppIcon name="inbox" :size="18" /><span class="min-w-0 flex-1">{{ t('tray.title') }}</span>
        <span v-if="tray.count.value" class="lm-badge lm-badge--accent" aria-hidden="true">{{ tray.count.value }}</span>
      </button>
      <RouterLink
        v-for="entry in morePages"
        :key="entry.to"
        :to="entry.to"
        :class="[moreRow, isActive(entry.to) && 'is-selected']"
        :aria-current="isActive(entry.to) ? 'page' : undefined"
        @click="moreOpen = false"
      >
        <AppIcon :name="entry.icon" :size="18" />
        <span class="min-w-0 flex-1">{{ entry.label }}</span>
        <span v-if="entry.badge" class="lm-badge lm-badge--accent" aria-hidden="true">{{ entry.badge }}</span>
      </RouterLink>
      <button
        v-for="entry in DIALOGS"
        :key="entry.id"
        type="button"
        :class="moreRow"
        @click="openDialog(entry.id)"
      >
        <AppIcon :name="entry.icon" :size="18" />{{ dialogLabel(entry.id, entry.label) }}
      </button>
      <a v-if="embedded" :href="standaloneHref" target="_blank" rel="noopener" :class="moreRow" data-testid="more-open-tab" @click="moreOpen = false">
        <AppIcon name="external" :size="18" />{{ t('embed.openInTab') }}
      </a>
    </div>
    <div class="hairline-t border-border pt-4 pb-2">
      <h3 class="lm-overline mb-3">{{ t('rail.appearance') }}</h3>
      <ThemeOptions />
    </div>
  </BottomSheet>
</template>
