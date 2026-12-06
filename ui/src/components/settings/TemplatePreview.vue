<script setup lang="ts">
/**
 * Live preview of the download templates of one model type: where a few of
 * your models would land with the values typed so far (not saved yet). The
 * manager computes it with the same code as a download (POST
 * {prefix}/template-preview, local only, read-only), 250 ms after the last
 * edit, aborting the previous request. It picks the newest models plus one
 * the templates cannot fill; "Choose another model" previews a model you
 * search for. An empty library gets one fixed, marked example.
 */
import { computed, ref } from 'vue'
import { watchDebounced } from '@vueuse/core'
import AppIcon from '@/components/AppIcon.vue'
import { createModelApi, type TemplatePreviewEntry } from '@/api/endpoints'
import type { TemplateType } from '@/config/settingsTabs'
import { useValueSuggestions, type ValueSuggestion } from '@/composables/useValueSuggestions'
import { parseMap, type Draft } from '@/utils/settingsModel'
import { exampleEntry, templateParts, unknownPlaceholders } from '@/utils/templatePreview'
import { t, type MessageKey } from '@/i18n'

const props = defineProps<{ type: Exclude<TemplateType, 'workflow'>; draft: Draft }>()
const PREFIX = { lora: 'loras', checkpoint: 'checkpoints', embedding: 'embeddings' } as const
const api = computed(() => createModelApi(PREFIX[props.type]))

const picked = ref<{ path: string; name: string } | null>(null)
const entries = ref<TemplatePreviewEntry[] | null>(null)
const failed = ref(false)
let controller: AbortController | null = null

const pathTemplate = computed(() => String(props.draft[`download_path_templates.${props.type}`] ?? '').trim())
const filenameTemplate = computed(() => String(props.draft[`download_filename_templates.${props.type}`] ?? '').trim())
const body = computed(() => ({
  path_template: pathTemplate.value,
  filename_template: filenameTemplate.value,
  priority_tags: String(props.draft[`priority_tags.${props.type}`] ?? ''),
  base_model_path_mappings: parseMap(String(props.draft.base_model_path_mappings ?? '')),
  unsorted_fallback_enabled: props.draft.unsorted_fallback_enabled === true,
  unsorted_fallback_folder: String(props.draft.unsorted_fallback_folder ?? ''),
  ...(picked.value ? { file_paths: [picked.value.path] } : {}),
}))

async function refresh(): Promise<void> {
  controller?.abort()
  const current = new AbortController()
  controller = current
  try {
    const list = await api.value.templatePreview(body.value, current.signal)
    if (current.signal.aborted) return
    entries.value = list
    failed.value = false
  } catch {
    if (!current.signal.aborted) failed.value = true
  }
}

watchDebounced(() => JSON.stringify([props.type, body.value]), () => void refresh(), { debounce: 250, immediate: true })
const example = computed(() => entries.value !== null && entries.value.length === 0)
const shown = computed(() => (example.value ? [exampleEntry(pathTemplate.value, filenameTemplate.value)] : (entries.value ?? [])))
const root = computed(() => PREFIX[props.type])

// "Choose another model": search the library by name.
const search = ref('')
const choosing = ref(false)
const suggestions = useValueSuggestions(async (query, signal) => {
  const page = await api.value.list({ page: 1, pageSize: 8, search: query }, signal)
  return page.items.map((item) => ({ value: item.file_path, label: item.model_name || item.file_name, detail: item.folder }))
})
function pick(option: ValueSuggestion): void {
  picked.value = { path: option.value, name: option.label ?? option.value }
  choosing.value = false
  search.value = ''
  suggestions.close()
}
function onSearchKey(event: KeyboardEvent): void {
  if (suggestions.onKeydown(event, pick)) return
  if (event.key === 'Escape') choosing.value = false
}

const folderParts = (entry: TemplatePreviewEntry) => (entry.folder ? templateParts(pathTemplate.value, entry.values, entry.folder) : null)
const nameParts = (entry: TemplatePreviewEntry) => (entry.filename ? templateParts(filenameTemplate.value, entry.values, entry.filename) : null)
const unknownFolder = computed(() => unknownPlaceholders(pathTemplate.value, false))
const unknownName = computed(() => unknownPlaceholders(filenameTemplate.value, true))
const emptyIn = (list: string[], unknown: string[]) => list.filter((name) => !unknown.includes(name))
const braces = (list: string[]) => list.map((name) => `{${name}}`).join(', ')
const typeLabel = computed(() => t(`tpl.type.${props.type}` as MessageKey))
</script>

<template>
  <div class="flex flex-col gap-2 px-4 py-3" data-testid="template-preview">
    <div class="flex flex-wrap items-center gap-2">
      <h4 class="mr-auto text-sm font-medium">{{ t('tpl.preview') }}</h4>
      <span v-if="picked" class="text-xs text-muted">{{ picked.name }}</span>
      <button v-if="picked" type="button" class="lm-btn lm-btn--ghost lm-btn--sm" @click="picked = null">{{ t('tpl.previewAuto') }}</button>
      <button v-if="!example" type="button" class="lm-btn lm-btn--sm" :aria-expanded="choosing" data-testid="template-preview-choose" @click="choosing = !choosing">{{ t('tpl.previewChoose') }}</button>
    </div>
    <div v-if="choosing" class="relative max-w-[28rem]">
      <label class="sr-only" for="template-preview-search">{{ t('tpl.previewSearch', { type: typeLabel }) }}</label>
      <input
        id="template-preview-search"
        v-model="search"
        class="lm-input"
        type="search"
        autocomplete="off"
        role="combobox"
        aria-autocomplete="list"
        aria-controls="template-preview-options"
        :aria-expanded="suggestions.open.value"
        :aria-activedescendant="suggestions.active.value >= 0 ? `template-preview-opt-${suggestions.active.value}` : undefined"
        :placeholder="t('tpl.previewSearch', { type: typeLabel })"
        @input="suggestions.suggest(search)"
        @keydown="onSearchKey"
      />
      <ul v-if="suggestions.open.value" id="template-preview-options" role="listbox" class="absolute inset-x-0 top-full z-30 mt-1 max-h-[16rem] overflow-y-auto rounded-md hairline border-border-strong bg-elevated py-1 shadow-lg">
        <li
          v-for="(option, index) in suggestions.options.value"
          :id="`template-preview-opt-${index}`"
          :key="option.value"
          role="option"
          :aria-selected="index === suggestions.active.value"
          class="flex cursor-pointer items-center gap-2 px-3 py-2 text-sm"
          :class="index === suggestions.active.value ? 'bg-accent-soft' : 'hover:bg-sunken'"
          @mousedown.prevent="pick(option)"
        >
          <span class="min-w-0 flex-1 truncate">{{ option.label }}</span>
          <span class="truncate text-xs text-muted">{{ option.detail }}</span>
        </li>
      </ul>
    </div>

    <p v-if="example" class="text-xs text-muted">{{ t('tpl.previewExample', { type: typeLabel }) }}</p>
    <p v-if="failed" class="flex items-center gap-1 text-xs text-warning" role="status"><AppIcon name="alert" :size="12" />{{ t('tpl.previewFailed') }}</p>

    <ul class="flex flex-col gap-3" aria-live="polite">
      <li v-for="entry in shown" :key="entry.file_path || 'example'" class="flex flex-col gap-1" data-testid="template-preview-entry">
        <p class="text-sm">{{ entry.model_name }}<span v-if="entry.values.version_name" class="text-muted"> ({{ entry.values.version_name }})</span></p>
        <p class="font-mono text-xs wrap-anywhere" data-testid="template-preview-path">
          <span class="text-muted">{{ root }}/</span>
          <template v-if="entry.folder">
            <template v-if="folderParts(entry)">
              <span v-for="(part, i) in folderParts(entry)" :key="i" :class="part.placeholder ? 'rounded-sm bg-accent-soft px-[2px]' : ''" :title="part.placeholder ? `{${part.placeholder}}` : undefined">{{ part.text }}</span>
            </template>
            <span v-else>{{ entry.folder }}</span><span class="text-muted">/</span>
          </template>
          <template v-if="entry.filename && nameParts(entry)">
            <span v-for="(part, i) in nameParts(entry)" :key="`n${i}`" :class="part.placeholder ? 'rounded-sm bg-accent-soft px-[2px]' : ''" :title="part.placeholder ? `{${part.placeholder}}` : undefined">{{ part.text }}</span>
          </template>
          <span v-else>{{ entry.filename ?? entry.values.original_name }}</span><span class="text-muted">{{ entry.extension }}</span>
        </p>
        <!-- Why a line looks the way it does: text with an icon, not colour alone. -->
        <p v-if="!pathTemplate" class="text-xs text-muted">{{ t('tpl.previewFlat') }}</p>
        <p v-else-if="entry.folder === null && unknownFolder.length" class="flex items-start gap-1 text-xs text-danger"><AppIcon name="alert" :size="12" class="mt-[2px] flex-none" />{{ t('tpl.previewUnknown', { placeholders: braces(unknownFolder) }) }}</p>
        <p v-else-if="entry.folder === null && emptyIn(entry.folder_unfilled, unknownFolder).length" class="flex items-start gap-1 text-xs text-warning" data-testid="template-preview-warning">
          <AppIcon name="alert" :size="12" class="mt-[2px] flex-none" />{{ t('tpl.previewEmpty', { placeholders: braces(emptyIn(entry.folder_unfilled, unknownFolder)) }) }}
        </p>
        <p v-else-if="entry.folder === null" class="flex items-start gap-1 text-xs text-warning"><AppIcon name="alert" :size="12" class="mt-[2px] flex-none" />{{ t('tpl.previewInvalid') }}</p>
        <p v-if="!filenameTemplate" class="text-xs text-muted">{{ t('tpl.previewOriginal') }}</p>
        <p v-else-if="entry.filename === null && unknownName.length" class="flex items-start gap-1 text-xs text-danger"><AppIcon name="alert" :size="12" class="mt-[2px] flex-none" />{{ t('tpl.previewUnknown', { placeholders: braces(unknownName) }) }}</p>
        <p v-else-if="entry.filename === null" class="flex items-start gap-1 text-xs text-warning">
          <AppIcon name="alert" :size="12" class="mt-[2px] flex-none" />{{ t('tpl.previewNameEmpty', { placeholders: braces(emptyIn(entry.filename_unfilled, unknownName)) }) }}
        </p>
        <p v-for="item in entry.cleaned" :key="item.placeholder" class="text-xs text-muted">{{ t('tpl.previewCleaned', { from: item.from, to: item.to }) }}</p>
      </li>
    </ul>
  </div>
</template>
