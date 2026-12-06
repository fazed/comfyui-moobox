<script setup lang="ts">
/**
 * WAI-ARIA tab list of the Settings page: roving tabindex (only the selected
 * tab is in the Tab order), arrow keys / Home / End move and select
 * (automatic activation), aria-selected + aria-controls on the selected tab.
 * A vertical list; on a phone the page shows a select instead. Each tab
 * shows an unsaved-changes count and, while searching, its number of
 * matches. The selected tab is filled with the highlight colour (like the
 * rail), toned down while searching because the results cover every tab.
 */
import { nextTick, ref } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import { rovingIndex, type ResolvedTab } from '@/utils/settingsTabs'
import { t } from '@/i18n'

const props = defineProps<{
  tabs: ResolvedTab[]
  active: string
  /** Unsaved changes per tab. */
  changes: Record<string, number>
  /** Search matches per tab; null when not searching. */
  matches: Record<string, number> | null
}>()
const emit = defineEmits<{ select: [id: string] }>()
const buttons = ref<HTMLButtonElement[]>([])

function onKey(event: KeyboardEvent, index: number): void {
  const next = rovingIndex(event.key, index, props.tabs.length)
  if (next === null) return
  event.preventDefault()
  emit('select', props.tabs[next].id)
  void nextTick(() => buttons.value[next]?.focus())
}
</script>

<template>
  <div
    role="tablist"
    :aria-label="t('set.tabs')"
    aria-orientation="vertical"
    class="flex flex-col gap-1"
  >
    <button
      v-for="(tab, index) in tabs"
      :id="`settings-tab-${tab.id}`"
      :key="tab.id"
      ref="buttons"
      type="button"
      role="tab"
      :aria-selected="tab.id === active"
      :aria-controls="tab.id === active ? `settings-panel-${tab.id}` : undefined"
      :tabindex="tab.id === active ? 0 : -1"
      class="lm-row lm-row--nav flex min-h-control w-full flex-none cursor-pointer items-center gap-2 px-3 text-left text-sm"
      :class="tab.id !== active ? 'text-muted hover:text-fg' : matches ? 'bg-sunken font-medium text-fg' : 'bg-accent font-medium text-on-accent hover:bg-accent-hover'"
      @click="emit('select', tab.id)"
      @keydown="onKey($event, index)"
    >
      <AppIcon :name="tab.icon" :size="16" class="flex-none" />
      <span class="min-w-0 flex-1 truncate">{{ t(tab.title) }}</span>
      <span v-if="matches && matches[tab.id]" class="lm-badge tabular-nums">
        {{ matches[tab.id] }}<span class="sr-only"> {{ t('set.tabMatches', { count: matches[tab.id] }) }}</span>
      </span>
      <span v-if="changes[tab.id]" class="lm-badge lm-badge--accent tabular-nums" :class="{ 'bg-on-accent text-accent': tab.id === active && !matches }" :title="t('set.tabChanges', { count: changes[tab.id] })">
        <span class="size-[6px] rounded-pill bg-accent" aria-hidden="true"></span>{{ changes[tab.id] }}<span class="sr-only"> {{ t('set.tabChanges', { count: changes[tab.id] }) }}</span>
      </span>
    </button>
  </div>
</template>
