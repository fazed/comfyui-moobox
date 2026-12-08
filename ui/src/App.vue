<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppRail from '@/components/AppRail.vue'
import ConnectionBanner from '@/components/ConnectionBanner.vue'
import StatusBar from '@/components/StatusBar.vue'
import ToastHost from '@/components/ToastHost.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import DirectoryPickerDialog from '@/components/DirectoryPickerDialog.vue'
import { useTheme } from '@/composables/useTheme'
import { useAppearance } from '@/composables/useAppearance'
import { useAppearanceSync } from '@/composables/useAppearanceSync'
import { useDirectoryPicker } from '@/composables/useDirectoryPicker'
import { useFirstRun } from '@/composables/useFirstRun'
import { useRefreshHost } from '@/composables/useRefresh'
import { rematchSummary } from '@/composables/useRematch'
import { useReplaceChoice } from '@/composables/useReplaceChoice'
import { useNodePicker } from '@/composables/useSendToWorkflow'
import { useStackPicker } from '@/composables/useStacks'
import { t } from '@/i18n'

useTheme()
useAppearance()
useAppearanceSync().start()
// `r` refreshes the current page; opted-in pages refresh silently after the tab was hidden for a while.
useRefreshHost()
const route = useRoute()

// A fresh install: the library pages show the welcome panel until the first scan was started or postponed.
const firstRun = useFirstRun()
onMounted(() => void firstRun.check())
const WelcomePanel = defineAsyncComponent(() => import('@/components/WelcomePanel.vue'))

// Dialogs that load on first use (out of the entry chunk); each renders nothing until its code arrived.
const ReplaceChoiceDialog = defineAsyncComponent(() => import('@/components/ReplaceChoiceDialog.vue'))
const NodePickerDialog = defineAsyncComponent(() => import('@/components/NodePickerDialog.vue'))
const RematchSummaryDialog = defineAsyncComponent(() => import('@/components/RematchSummaryDialog.vue'))
const StackPickerDialog = defineAsyncComponent(() => import('@/components/StackPickerDialog.vue'))
const stackRequest = useStackPicker().pickerState
const replaceRequest = useReplaceChoice().pending
const directoryRequest = useDirectoryPicker().pickerState
// The node picker stays mounted after its first use, so its close animation still plays.
const { pickerState } = useNodePicker()
const nodePickerUsed = ref(false)
watch(pickerState, (state) => (nodePickerUsed.value ||= !!state))

// Route change (not a tab/query change inside a page): move focus to <main> when it was on
// the rail or nowhere, so the skip link / keyboard users start at the new page.
watch(
  () => route.name,
  async (_name, previous) => {
    if (previous === undefined) return
    await nextTick()
    const active = document.activeElement
    if (!active || active === document.body || active.closest('nav')) document.getElementById('main-content')?.focus({ preventScroll: true })
  },
)

const pageTitle = computed(() => (route.meta.title ? t(route.meta.title) : t('app.title')))

watch(
  pageTitle,
  (title) => {
    document.title = `${title} - ${t('app.title')}`
  },
  { immediate: true },
)
</script>

<template>
  <a
    class="absolute -top-[100px] left-2 z-100 rounded-sm bg-accent px-3 py-2 text-on-accent focus:top-2"
    href="#main-content"
  >
    {{ t('app.skipToContent') }}
  </a>
  <!-- Icon rail | page, status bar along the bottom. On phones the rail is a bottom bar (column-reverse). -->
  <div class="flex h-full min-w-0 flex-col">
    <div class="flex min-h-0 flex-1 phone:flex-col-reverse">
      <AppRail />
      <main id="main-content" :data-layout="route.meta.layout" class="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden focus:outline-none" tabindex="-1">
        <ConnectionBanner />
        <WelcomePanel v-if="firstRun.gated.value && route.meta.layout === 'grid'" />
        <!-- Keyed by route name: the library page component is shared by several routes. -->
        <RouterView v-else v-slot="{ Component, route: current }">
          <component :is="Component" :key="String(current.name)" />
        </RouterView>
        <ToastHost />
      </main>
    </div>
    <StatusBar />
  </div>
  <ConfirmDialog />
  <DirectoryPickerDialog v-if="directoryRequest" />
  <ReplaceChoiceDialog v-if="replaceRequest" />
  <NodePickerDialog v-if="nodePickerUsed" />
  <StackPickerDialog v-if="stackRequest" />
  <RematchSummaryDialog v-if="rematchSummary" :summary="rematchSummary" />
</template>
