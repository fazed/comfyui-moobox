<script setup lang="ts">
/**
 * A list of folders, one row each (Settings: extra folder paths, metadata
 * refresh skip paths): a text box, Browse (the server folder picker), a check
 * on blur whether the folder exists (never blocks saving) and Remove, plus
 * "Add folder". Empty rows are kept while editing and dropped on save by the
 * list parser.
 */
import { nextTick, ref, watch } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import { directoriesApi, type PathCheck } from '@/api/directories'
import { useDirectoryPicker } from '@/composables/useDirectoryPicker'
import { checkMessage } from '@/utils/directories'
import { t } from '@/i18n'

const props = defineProps<{ values: string[]; inputId: string; label: string; describedBy?: string; placeholder?: string }>()
const emit = defineEmits<{ 'update:values': [values: string[]] }>()
const { pickDirectory } = useDirectoryPicker()
const checks = ref<Record<string, PathCheck>>({})
// Kept here so a new empty row survives the draft text, which cannot hold one on its own.
const rows = ref([...props.values])
watch(
  () => props.values,
  (values) => {
    if (values.join('\n') !== rows.value.join('\n')) rows.value = [...values]
  },
)

function commit(next: string[]): void {
  rows.value = next
  emit('update:values', next)
}

function set(index: number, value: string): void {
  const next = [...rows.value]
  next[index] = value
  commit(next)
}

async function check(value: string): Promise<void> {
  const path = value.trim()
  if (!path || checks.value[path]) return
  try {
    const result = await directoriesApi.validate(path, 'directory')
    checks.value = { ...checks.value, [path]: result }
  } catch {
    // No check shown: saving does not depend on it.
  }
}

async function browse(index: number): Promise<void> {
  const chosen = await pickDirectory(rows.value[index]?.trim() ?? '')
  if (chosen === null) return
  set(index, chosen)
  await check(chosen)
}

async function add(): Promise<void> {
  const index = rows.value.length
  commit([...rows.value, ''])
  await nextTick()
  document.getElementById(index ? `${props.inputId}-${index}` : props.inputId)?.focus()
}

function remove(index: number): void {
  commit(rows.value.filter((_, i) => i !== index))
}
</script>

<template>
  <div class="flex flex-col gap-2" role="group" :aria-label="label">
    <div v-for="(value, index) in rows" :key="index" class="flex flex-col gap-1">
      <div class="flex min-w-0 gap-2">
        <input
          :id="index === 0 ? inputId : `${inputId}-${index}`"
          class="lm-input min-w-0 flex-1 font-mono text-xs"
          type="text"
          spellcheck="false"
          :value="value"
          :placeholder="placeholder"
          :aria-label="`${label} ${index + 1}`"
          :aria-describedby="describedBy"
          @input="set(index, ($event.target as HTMLInputElement).value)"
          @blur="check(value)"
        />
        <button type="button" class="lm-btn flex-none" :aria-label="`${t('picker.browse')} ${label} ${index + 1}`" @click="browse(index)">
          <AppIcon name="folder" :size="16" /><span class="phone:sr-only">{{ t('picker.browse') }}</span>
        </button>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon flex-none text-muted" :aria-label="t('paths.remove', { path: value || `${index + 1}` })" :title="t('paths.remove', { path: value })" @click="remove(index)">
          <AppIcon name="trash" :size="16" />
        </button>
      </div>
      <p v-if="checks[value.trim()]" class="flex items-center gap-1 text-xs" :class="checks[value.trim()].error_code ? 'text-warning' : 'text-muted'" role="status" data-testid="path-check">
        <AppIcon :name="checks[value.trim()].error_code ? 'alert' : 'check'" :size="12" class="flex-none" />{{ t(checkMessage(checks[value.trim()], false)) }}
      </p>
    </div>
    <button :id="rows.length ? undefined : inputId" type="button" class="lm-btn lm-btn--sm self-start" data-testid="path-add" @click="add">
      <AppIcon name="plus" :size="14" />{{ t('paths.add') }}
    </button>
  </div>
</template>
