<script setup lang="ts">
/**
 * The richer editors of list-like settings (FieldDef.editor), all on top of
 * the unchanged draft text, so saving, Reset and change tracking stay the
 * same and no stored value changes meaning:
 * - priorityTags: chips with the library's tags as suggestions (the most used
 *   ones on an empty box), aliases per chip, a "0 models" note for a tag no
 *   model has, and "Edit as text" for pasting a whole list;
 * - baseModels: chips with the base models of the libraries;
 * - paths: one row per folder with Browse and an exists check;
 * - baseModelMap: a base model / folder table.
 */
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import BaseModelMapInput from '@/components/settings/BaseModelMapInput.vue'
import ChipListInput from '@/components/settings/ChipListInput.vue'
import PathListInput from '@/components/settings/PathListInput.vue'
import { createModelApi } from '@/api/endpoints'
import type { CountEntry, ModelPrefix } from '@/api/types'
import { useLibraryBaseModels } from '@/composables/useLibraryBaseModels'
import type { ValueSuggestion } from '@/composables/useValueSuggestions'
import { splitList, type FieldDef } from '@/utils/settingsModel'
import { matchRank } from '@/utils/suggest'
import { formatPriorityTags, parsePriorityTags, formatPriorityTag } from '@/utils/tags'
import { t } from '@/i18n'

const props = defineProps<{ field: FieldDef; text: string; inputId: string; label: string; describedBy?: string; invalid?: boolean }>()
const emit = defineEmits<{ update: [text: string] }>()
const editor = props.field.editor!

// ------------------------------------------------------------------ priority tags
const LIBRARY: Record<string, ModelPrefix> = { lora: 'loras', checkpoint: 'checkpoints', embedding: 'embeddings' }
const library = editor === 'priorityTags' ? LIBRARY[props.field.key.split('.')[1]] : null
const asText = ref(false)
const knownTags = shallowRef<Set<string>>(new Set())
const absent = ref<Set<string>>(new Set())
const checked = new Set<string>()
const priorityValues = computed(() => parsePriorityTags(props.text).map(formatPriorityTag))

async function tagLookup(query: string, signal: AbortSignal): Promise<ValueSuggestion[]> {
  const api = createModelApi(library!)
  const tags = query.trim() ? await api.searchTags(query.trim(), 12, signal) : await api.topTags(40)
  return tags.map((entry) => ({ value: entry.tag, detail: String(entry.count) }))
}

/** Tags of the list that no model has: not among the most used ones and no exact hit when searched. */
async function findAbsent(): Promise<void> {
  if (!library) return
  const api = createModelApi(library)
  for (const { tag } of parsePriorityTags(props.text)) {
    const key = tag.toLowerCase()
    if (knownTags.value.has(key) || checked.has(key)) continue
    checked.add(key)
    try {
      const hits = await api.searchTags(tag, 20)
      if (!hits.some((hit) => hit.tag.toLowerCase() === key)) absent.value = new Set([...absent.value, key])
    } catch {
      // Unknown stays unmarked when the library cannot answer.
    }
  }
}

onMounted(async () => {
  if (!library) return
  try {
    knownTags.value = new Set((await createModelApi(library).topTags(1000)).map((entry) => entry.tag.toLowerCase()))
  } catch {
    return
  }
  void findAbsent()
})
watch(() => props.text, () => void findAbsent())

// ------------------------------------------------------------------ base models
const baseModels = editor === 'baseModels' || editor === 'baseModelMap' ? useLibraryBaseModels() : shallowRef<CountEntry[]>([])
async function baseLookup(query: string): Promise<ValueSuggestion[]> {
  return baseModels.value
    .filter((entry) => matchRank(entry.name, query) < 3 || !query.trim())
    .sort((a, b) => matchRank(a.name, query) - matchRank(b.name, query))
    .slice(0, 12)
    .map((entry) => ({ value: entry.name, detail: String(entry.count) }))
}
const unknownBases = computed(() => {
  if (!baseModels.value.length) return new Set<string>()
  const known = new Set(baseModels.value.map((entry) => entry.name.toLowerCase()))
  return new Set(splitList(props.text).map((name) => name.toLowerCase()).filter((name) => !known.has(name)))
})

// ------------------------------------------------------------------ paths and the map (rows kept while editing)
const lines = computed(() => (props.text ? props.text.split(/\r?\n/) : []))
const mapRows = computed(() => lines.value.filter((line) => line.includes('=')).map((line): [string, string] => [line.slice(0, line.indexOf('=')).trim(), line.slice(line.indexOf('=') + 1).trim()]))
</script>

<template>
  <div v-if="editor === 'priorityTags'" class="flex flex-col gap-2">
    <textarea
      v-if="asText"
      :id="inputId"
      class="lm-textarea min-h-[6rem] font-mono text-xs"
      rows="3"
      spellcheck="false"
      :value="text"
      :aria-invalid="invalid"
      :aria-describedby="describedBy"
      @input="emit('update', ($event.target as HTMLTextAreaElement).value)"
    ></textarea>
    <ChipListInput
      v-else
      :values="priorityValues"
      :lookup="tagLookup"
      :input-id="inputId"
      :described-by="describedBy"
      aliases
      :unknown="absent"
      :placeholder="t('chips.tagPlaceholder')"
      @update:values="emit('update', formatPriorityTags(parsePriorityTags($event.join(', '))))"
    />
    <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm self-start" :aria-pressed="asText" data-testid="priority-as-text" @click="asText = !asText">
      {{ asText ? t('chips.asChips') : t('chips.asText') }}
    </button>
  </div>

  <ChipListInput
    v-else-if="editor === 'baseModels'"
    :values="splitList(text)"
    :lookup="baseLookup"
    :input-id="inputId"
    :described-by="describedBy"
    :unknown="unknownBases"
    :placeholder="t('chips.basePlaceholder')"
    @update:values="emit('update', $event.join('\n'))"
  />

  <PathListInput v-else-if="editor === 'paths'" :values="lines" :input-id="inputId" :label="label" :described-by="describedBy" :placeholder="field.placeholder" @update:values="emit('update', $event.join('\n'))" />

  <BaseModelMapInput
    v-else-if="editor === 'baseModelMap'"
    :rows="mapRows"
    :input-id="inputId"
    :known="baseModels.map((entry) => entry.name)"
    :described-by="describedBy"
    @update:rows="emit('update', $event.map(([base, folder]) => `${base} = ${folder}`).join('\n'))"
  />
</template>
