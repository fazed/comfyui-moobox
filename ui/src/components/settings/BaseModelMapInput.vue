<script setup lang="ts">
/**
 * "Base model folder names" as a table: per row the base model (with the
 * base models of your library as suggestions, since the name must match
 * exactly) and the folder name {base_model} becomes. "Add the base models of
 * my library" adds a row for each one not listed yet. Stored as the same
 * object as before (the draft keeps its `Base = folder` text).
 */
import { computed, nextTick } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import { t } from '@/i18n'

const props = defineProps<{ rows: [string, string][]; inputId: string; known: string[]; describedBy?: string }>()
const emit = defineEmits<{ 'update:rows': [rows: [string, string][]] }>()
const missing = computed(() => {
  const listed = new Set(props.rows.map(([base]) => base.trim().toLowerCase()))
  return props.known.filter((name) => !listed.has(name.toLowerCase()))
})

function set(index: number, column: 0 | 1, value: string): void {
  const next = props.rows.map((row) => [...row] as [string, string])
  next[index][column] = value
  emit('update:rows', next)
}

async function add(): Promise<void> {
  const index = props.rows.length
  emit('update:rows', [...props.rows, ['', '']])
  await nextTick()
  document.getElementById(index ? `${props.inputId}-base-${index}` : props.inputId)?.focus()
}

function addKnown(): void {
  emit('update:rows', [...props.rows, ...missing.value.map((name): [string, string] => [name, name])])
}
</script>

<template>
  <div class="flex flex-col gap-2" role="group" :aria-describedby="describedBy">
    <datalist :id="`${inputId}-known`">
      <option v-for="name in known" :key="name" :value="name"></option>
    </datalist>
    <div v-if="rows.length" class="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2" role="table" :aria-label="t('basemap.table')">
      <div role="row" class="contents">
        <span role="columnheader" class="text-xs text-muted">{{ t('basemap.base') }}</span>
        <span role="columnheader" class="text-xs text-muted">{{ t('basemap.folder') }}</span>
        <span role="columnheader"><span class="sr-only">{{ t('basemap.remove') }}</span></span>
      </div>
      <div v-for="([base, folder], index) in rows" :key="index" role="row" class="contents">
        <input
          :id="index === 0 ? inputId : `${inputId}-base-${index}`"
          role="cell"
          class="lm-input min-w-0 text-xs"
          :list="`${inputId}-known`"
          spellcheck="false"
          :value="base"
          :aria-label="`${t('basemap.base')} ${index + 1}`"
          @input="set(index, 0, ($event.target as HTMLInputElement).value)"
        />
        <input role="cell" class="lm-input min-w-0 font-mono text-xs" spellcheck="false" :value="folder" :aria-label="`${t('basemap.folder')} ${index + 1}`" @input="set(index, 1, ($event.target as HTMLInputElement).value)" />
        <button role="cell" type="button" class="lm-btn lm-btn--ghost lm-btn--icon text-muted" :aria-label="t('basemap.removeRow', { base: base || `${index + 1}` })" @click="emit('update:rows', rows.filter((_, i) => i !== index))">
          <AppIcon name="trash" :size="16" />
        </button>
      </div>
    </div>
    <div class="flex flex-wrap gap-2">
      <button :id="rows.length ? undefined : inputId" type="button" class="lm-btn lm-btn--sm" @click="add"><AppIcon name="plus" :size="14" />{{ t('basemap.add') }}</button>
      <button type="button" class="lm-btn lm-btn--sm" :disabled="!missing.length" data-testid="basemap-add-known" @click="addKnown">{{ t('basemap.addKnown', { count: missing.length }) }}</button>
    </div>
  </div>
</template>
