<script setup lang="ts">
/**
 * Key browser of a wildcard pack (drawer): the keys with a filter, the values of the chosen key (paged) and Copy
 * reference. Two columns when there is room; on a narrow screen choosing a key slides to its values with a back button.
 * Keys show as they run (`effective_key`: key prefix and alias applied); the values are read by the source key.
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { wildcardApi } from '@/api/endpoints'
import type { ModelItem, WildcardEntry } from '@/api/types'
import { copyText, useToasts } from '@/composables/useFeedback'
import { wildcardReference } from '@/utils/wildcards'
import { t } from '@/i18n'

const PAGE = 200
const KEY_LIMIT = 300

const props = defineProps<{ item: ModelItem; open?: boolean }>()

const toasts = useToasts()
const expanded = ref(!!props.open)
const root = ref<HTMLElement | null>(null)
const filter = ref('')
const selected = ref<WildcardEntry | null>(null)
const values = ref<string[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
let controller: AbortController | null = null

const runKey = (entry: WildcardEntry) => entry.effective_key || entry.key
const entries = computed(() => props.item.entries ?? [])
const matches = computed(() => {
  const needle = filter.value.trim().toLowerCase()
  return needle ? entries.value.filter((entry) => runKey(entry).toLowerCase().includes(needle)) : entries.value
})
const shown = computed(() => matches.value.slice(0, KEY_LIMIT))

async function load(entry: WildcardEntry, offset: number): Promise<void> {
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const page = await wildcardApi.entries(props.item.file_path, entry.key, offset, PAGE, controller.signal)
    values.value = offset ? [...values.value, ...page.values] : page.values
    total.value = page.total
  } catch (failure) {
    if ((failure as Error).name === 'AbortError') return
    error.value = t('wildcards.keys.failed', { message: (failure as Error).message })
  } finally {
    loading.value = false
  }
}

function choose(entry: WildcardEntry): void {
  selected.value = entry
  values.value = []
  total.value = 0
  void load(entry, 0)
}

async function copyReference(): Promise<void> {
  if (selected.value && (await copyText(wildcardReference(runKey(selected.value))))) toasts.brief(t('common.copied'))
}

// Another pack (drawer prev / next) starts from a clean browser.
watch(
  () => props.item.file_path,
  () => {
    controller?.abort()
    selected.value = null
    values.value = []
    filter.value = ''
    error.value = ''
  },
)

// The deep link `&keys=1` opens the section and brings it into view.
onMounted(async () => {
  if (!props.open) return
  await nextTick()
  root.value?.scrollIntoView?.({ block: 'start' })
})
</script>

<template>
  <section ref="root" data-testid="wildcard-keys">
    <h3 class="mb-2 flex items-center gap-2 text-sm font-bold">
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm gap-1" :aria-expanded="expanded" data-testid="keys-toggle" @click="expanded = !expanded">
        <AppIcon name="chevronDown" :size="14" :class="expanded ? '' : '-rotate-90'" />{{ t('wildcards.keys.title') }}
        <span class="text-muted font-normal">{{ entries.length }}</span>
      </button>
    </h3>
    <div v-if="expanded" class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
      <div :class="selected ? 'max-sm:hidden' : ''" class="flex min-w-0 flex-col gap-2" data-testid="keys-list">
        <input v-model="filter" class="lm-input" type="search" :placeholder="t('wildcards.keys.filter')" :aria-label="t('wildcards.keys.filter')" autocomplete="off" spellcheck="false" data-testid="keys-filter" />
        <p v-if="!shown.length" class="text-sm text-muted">{{ t('wildcards.keys.none') }}</p>
        <ul v-else class="max-h-72 overflow-y-auto hairline border-border rounded-md">
          <li v-for="entry in shown" :key="entry.key">
            <button
              type="button"
              class="flex w-full items-center gap-2 px-2 py-1 text-left font-mono text-sm hover:bg-sunken"
              :class="selected?.key === entry.key ? 'bg-sunken font-bold' : ''"
              :aria-pressed="selected?.key === entry.key"
              data-testid="keys-item"
              @click="choose(entry)"
            >
              <span class="min-w-0 flex-1 truncate" :title="entry.reference_problem ? t('wildcards.keys.problem', { reason: entry.reference_problem }) : runKey(entry)">{{ runKey(entry) }}</span>
              <AppIcon v-if="entry.reference_problem" name="alert" :size="14" class="flex-none text-muted" />
              <span v-if="entry.values_count !== undefined" class="flex-none text-xs text-muted">{{ entry.values_count }}</span>
            </button>
          </li>
        </ul>
        <p v-if="matches.length > KEY_LIMIT" class="lm-hint">{{ t('wildcards.keys.more', { count: KEY_LIMIT }) }}</p>
      </div>
      <div v-if="selected || entries.length" :class="selected ? '' : 'max-sm:hidden'" class="flex min-w-0 flex-col gap-2" data-testid="keys-values">
        <p v-if="!selected" class="text-sm text-muted">{{ t('wildcards.keys.pick') }}</p>
        <template v-else>
          <div class="flex items-center gap-2">
            <button type="button" class="lm-btn lm-btn--sm sm:hidden" data-testid="keys-back" @click="selected = null">
              <AppIcon name="chevronDown" :size="14" class="rotate-90" />{{ t('wildcards.keys.back') }}
            </button>
            <span class="min-w-0 flex-1 truncate font-mono text-sm font-bold" :title="wildcardReference(runKey(selected))">{{ wildcardReference(runKey(selected)) }}</span>
            <button type="button" class="lm-btn lm-btn--sm" data-testid="keys-copy" @click="copyReference">
              <AppIcon name="copy" :size="14" />{{ t('wildcards.keys.copy') }}
            </button>
          </div>
          <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
          <p v-else-if="!loading && !values.length" class="text-sm text-muted">{{ t('wildcards.keys.empty') }}</p>
          <ul v-else class="max-h-72 overflow-y-auto hairline border-border rounded-md" :aria-label="t('wildcards.keys.valuesOf', { key: runKey(selected) })" data-testid="keys-value-list">
            <li v-for="(value, index) in values" :key="index" class="hairline-b border-border px-2 py-1 font-mono text-sm wrap-anywhere last:border-b-0">{{ value }}</li>
          </ul>
          <button v-if="values.length < total" type="button" class="lm-btn lm-btn--sm self-start" :disabled="loading" data-testid="keys-more" @click="load(selected, values.length)">
            {{ t('wildcards.keys.loadMore', { shown: values.length, total }) }}
          </button>
        </template>
      </div>
    </div>
  </section>
</template>
