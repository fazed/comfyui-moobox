<script setup lang="ts">
/**
 * Quick view: a right-hand panel beside the grid that shows the focused model
 * (a single click on a card or row while it is open). Everything comes from
 * the list item itself (trigger words are `civitai.trainedWords` of the list
 * payload), so moving the focus never sends a request. Send / Copy syntax /
 * Open details reuse the page's handlers; Send and Copy syntax use the
 * strength stepper, which starts at the model's usage-tip strength. A
 * trigger-word chip copies that word, a tag filters the library by it.
 */
import { computed, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import LazyMedia from './LazyMedia.vue'
import type { ModelItem } from '@/api/types'
import { copyText, useToasts } from '@/composables/useFeedback'
import { withMountPrefix } from '@/utils/basePath'
import { formatBytes, formatDate, formatDateTime } from '@/utils/format'
import { isBlurred } from '@/utils/mature'
import { formatStrength, loraStrengths } from '@/utils/workflow'
import { t } from '@/i18n'

const props = defineProps<{ item: ModelItem | null; canSend: boolean; sendModel?: boolean; blurMature: boolean; revealed: boolean }>()
const emit = defineEmits<{
  open: [item: ModelItem]
  /** strength: the stepper value (the usage-tip strength unless changed); absent for the file send of other model types. */
  send: [item: ModelItem, replace: boolean, strength?: number]
  copy: [item: ModelItem, strength: number]
  reveal: [item: ModelItem]
  'filter-tag': [tag: string]
  close: []
}>()

const toasts = useToasts()
const previewUrl = computed(() => (props.item?.preview_url ? withMountPrefix(props.item.preview_url) : ''))
const blurred = computed(() => !!props.item && isBlurred(props.item.preview_nsfw_level, props.blurMature) && !props.revealed)
const tipStrength = () => loraStrengths(props.item?.usage_tips).strength
const strength = ref(tipStrength())
// Back to the model's usage-tip strength whenever another model is shown.
watch(() => props.item?.file_path, () => (strength.value = tipStrength()))
/** The stepper value, or the usage-tip strength while the field is empty or invalid. */
const effectiveStrength = computed(() => (Number.isFinite(strength.value) ? strength.value : tipStrength()))
const strengthText = computed(() => formatStrength(effectiveStrength.value))
const words = computed(() => [...new Set((props.item?.civitai?.trainedWords ?? []).map((word) => word.trim()).filter(Boolean))])
const facts = computed(() => {
  const item = props.item
  if (!item) return []
  const rows = [
    { label: t('inspector.baseModel'), value: item.base_model || '-' },
    { label: t('inspector.folder'), value: item.folder || t('row.rootFolder') },
    { label: t('inspector.size'), value: item.file_size ? formatBytes(item.file_size) : '-' },
    { label: t('inspector.used'), value: t('inspector.usedCount', { count: item.usage_count ?? 0 }) },
    { label: t('inspector.version'), value: item.update_available ? t('inspector.updateAvailable') : t('inspector.latest') },
  ]
  // Both stay out of the list until there is something to show.
  if (item.last_used_at) rows.splice(4, 0, { label: t('inspector.lastUsed'), value: formatDate(item.last_used_at) })
  if (item.last_sent_at) rows.splice(rows.length - 1, 0, { label: t('inspector.lastSent'), value: formatDateTime(item.last_sent_at) })
  return rows
})

async function copyWord(word: string): Promise<void> {
  if (await copyText(word)) toasts.brief(t('common.copied'))
  else toasts.error(t('common.copyFailed'))
}
</script>

<template>
  <aside class="flex h-full w-(--lm-inspector-width) max-w-full flex-none flex-col hairline-l border-border bg-rail" :aria-label="t('inspector.label')" data-testid="inspector">
    <div class="flex flex-none items-center gap-2 hairline-b border-border px-3 py-2">
      <h2 class="flex-1 text-sm font-medium text-muted">{{ t('inspector.label') }}</h2>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon" :aria-label="t('inspector.close')" :title="t('inspector.close')" @click="emit('close')">
        <AppIcon name="close" :size="16" />
      </button>
    </div>
    <p v-if="!item" class="p-4 text-sm text-muted">{{ t('inspector.empty') }}</p>
    <div v-else class="min-h-0 flex-1 overflow-y-auto">
      <div class="relative grid h-[22rem] place-items-center overflow-hidden hairline-b border-border bg-page">
        <LazyMedia
          :key="item.file_path"
          class="absolute! inset-0"
          :src="previewUrl"
          :media-class="['size-full object-contain', blurred && 'scale-110 blur-[18px]']"
          :data-blurred="blurred || undefined"
          loop
          autoplay
        >
          <template #fallback><AppIcon name="image" :size="32" /></template>
        </LazyMedia>
        <button v-if="blurred" type="button" class="lm-btn lm-btn--sm relative z-1" @click="emit('reveal', item)">
          <AppIcon name="eye" :size="14" />{{ t('card.show') }}
        </button>
      </div>
      <div class="grid gap-5 p-4">
        <div class="min-w-0">
          <h3 class="text-lg font-bold break-words" data-testid="inspector-name">{{ item.model_name || item.file_name }}</h3>
          <p class="mt-1 font-mono text-xs break-all text-muted">{{ item.file_name }}</p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button v-if="sendModel" type="button" class="lm-btn lm-btn--primary" :disabled="item.available === false" :title="t('send.model.hint')" data-testid="inspector-send-model" @click="emit('send', item, false)">
            <AppIcon name="send" :size="16" />{{ t('card.sendToComfy') }}
          </button>
          <template v-if="canSend">
            <!-- Strength field and Send joined as one control; the label wraps above it on a narrow panel. -->
            <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <label class="text-sm text-muted" for="inspector-strength">{{ t('detail.strength') }}</label>
              <div class="flex" data-testid="inspector-send-group">
                <input
                  id="inspector-strength"
                  v-model.number="strength"
                  class="lm-input relative w-[5.25rem] rounded-r-none tabular-nums focus:z-1"
                  type="number"
                  step="0.05"
                  min="-10"
                  max="10"
                />
                <button
                  type="button"
                  class="lm-btn lm-btn--primary -ml-px rounded-l-none"
                  :aria-label="t('send.withStrength', { strength: strengthText })"
                  :title="t('card.sendHint')"
                  @click="emit('send', item, $event.shiftKey, effectiveStrength)"
                >
                  <AppIcon name="send" :size="16" />{{ t('card.sendToComfy') }}
                </button>
              </div>
            </div>
            <button type="button" class="lm-btn lm-btn--icon" :aria-label="t('detail.copySyntax')" :title="t('detail.copySyntax')" @click="emit('copy', item, effectiveStrength)">
              <AppIcon name="copy" :size="16" />
            </button>
          </template>
          <button type="button" class="lm-btn" @click="emit('open', item)">
            <AppIcon name="external" :size="16" />{{ t('inspector.openDetails') }}
          </button>
        </div>
        <dl class="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
          <template v-for="fact in facts" :key="fact.label">
            <dt class="text-muted">{{ fact.label }}</dt>
            <dd class="[overflow-wrap:anywhere]">{{ fact.value }}</dd>
          </template>
        </dl>
        <section>
          <h3 class="mb-2 text-sm font-medium text-muted">{{ t('inspector.triggerWords') }}</h3>
          <div v-if="words.length" class="flex flex-wrap gap-2">
            <button
              v-for="word in words"
              :key="word"
              type="button"
              class="inline-flex max-w-full cursor-pointer items-center gap-2 rounded-sm hairline border-border-strong px-2 py-[2px] text-sm hover:bg-sunken"
              :aria-label="t('inspector.copyWord', { word })"
              :title="t('inspector.copyWord', { word })"
              @click="copyWord(word)"
            >
              {{ word }}<AppIcon name="copy" :size="13" class="text-muted" />
            </button>
          </div>
          <p v-else class="text-sm text-muted">{{ t('inspector.noTriggerWords') }}</p>
        </section>
        <section v-if="item.tags?.length">
          <h3 class="mb-2 text-sm font-medium text-muted">{{ t('inspector.tags') }}</h3>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="tag in item.tags"
              :key="tag"
              type="button"
              class="inline-flex max-w-full cursor-pointer items-center gap-2 rounded-sm hairline border-border-strong px-2 py-[2px] text-sm hover:bg-sunken"
              :aria-label="t('inspector.filterTag', { tag })"
              @click="emit('filter-tag', tag)"
            >
              {{ tag }}
            </button>
          </div>
        </section>
      </div>
    </div>
  </aside>
</template>
