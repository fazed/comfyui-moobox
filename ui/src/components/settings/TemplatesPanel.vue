<script setup lang="ts">
/**
 * "Where files go" (Settings > Downloads): a model type picker, then the
 * folder template, file name template and priority tags of that type. One
 * row of placeholder chips serves both template fields and inserts at the
 * cursor of the one used last; folder presets replace the native datalist
 * (which hid them once the field had a value). "Copy to the other types"
 * copies the three values of this type to the other model types. The rows
 * themselves are the page's SettingsField (slot `field`), so validation,
 * Reset and the unsaved bar work as everywhere else. The live preview
 * (TemplatePreview) sits under the two template fields.
 */
import { computed, nextTick, ref, watch } from 'vue'
import TemplatePreview from '@/components/settings/TemplatePreview.vue'
import { PATH_TEMPLATE_PRESETS } from '@/config/settingsSchema'
import { TEMPLATE_TYPES, type TemplateType } from '@/config/settingsTabs'
import { useToasts } from '@/composables/useFeedback'
import { fieldDomId } from '@/utils/settingsTabs'
import { FILENAME_TEMPLATE_PLACEHOLDERS, PATH_TEMPLATE_PLACEHOLDERS, type Draft, type DraftValue, type FieldDef } from '@/utils/settingsModel'
import { t, type MessageKey } from '@/i18n'

const props = defineProps<{ fields: FieldDef[]; draft: Draft; changed: Set<string> }>()
const type = defineModel<TemplateType>('type', { required: true })
const emit = defineEmits<{ update: [field: FieldDef, value: DraftValue] }>()
const toasts = useToasts()

const MODEL_TYPES = ['lora', 'checkpoint', 'embedding'] as const
const PREFIXES = ['download_path_templates', 'download_filename_templates', 'priority_tags'] as const
const types = computed(() => TEMPLATE_TYPES.filter((item) => item !== 'workflow' || props.draft.enable_workflows === true))
// Workflows switched off while their type was picked: back to LoRAs.
watch(types, (list) => {
  if (!list.includes(type.value)) type.value = 'lora'
})
const typeFields = computed(() => props.fields.filter((field) => field.key.endsWith(`.${type.value}`)))
const typeChanged = (item: TemplateType) => props.fields.some((field) => field.key.endsWith(`.${item}`) && props.changed.has(field.key))
const fieldOf = (key: string) => props.fields.find((field) => field.key === key)

const FILENAME_ONLY = FILENAME_TEMPLATE_PLACEHOLDERS.filter((name) => !PATH_TEMPLATE_PLACEHOLDERS.includes(name))
const token = (name: string) => `{${name}}`
const lastTemplate = ref<string | null>(null)

function onFocus(event: FocusEvent): void {
  const key = (event.target as HTMLElement).closest('[data-key]')?.getAttribute('data-key')
  if (key && /^download_(path|filename)_templates\./.test(key)) lastTemplate.value = key
}

/** The template field a chip writes to: the one used last (of this type), the file name field for file-name-only placeholders. */
function targetKey(name: string): string | null {
  const pathKey = `download_path_templates.${type.value}`
  const nameKey = `download_filename_templates.${type.value}`
  if (FILENAME_ONLY.includes(name)) return fieldOf(nameKey) ? nameKey : null
  return lastTemplate.value?.endsWith(`.${type.value}`) ? lastTemplate.value : pathKey
}

async function insert(name: string): Promise<void> {
  const key = targetKey(name)
  const field = key ? fieldOf(key) : undefined
  if (!key || !field) return
  const input = document.getElementById(fieldDomId(key)) as HTMLInputElement | null
  const value = String(props.draft[key] ?? '')
  const start = input?.selectionStart ?? value.length
  const end = input?.selectionEnd ?? value.length
  const text = token(name)
  emit('update', field, value.slice(0, start) + text + value.slice(end))
  await nextTick()
  input?.focus()
  input?.setSelectionRange(start + text.length, start + text.length)
}

function applyPreset(event: Event): void {
  const select = event.target as HTMLSelectElement
  const field = fieldOf(`download_path_templates.${type.value}`)
  if (field && select.value !== 'pick') emit('update', field, select.value)
  select.value = 'pick'
}

function copyToOthers(): void {
  const others = MODEL_TYPES.filter((item) => item !== type.value)
  for (const other of others) {
    for (const prefix of PREFIXES) {
      const field = fieldOf(`${prefix}.${other}`)
      if (field) emit('update', field, props.draft[`${prefix}.${type.value}`])
    }
  }
  toasts.push(t('tpl.copied', { types: others.map((item) => t(`tpl.type.${item}` as MessageKey)).join(', ') }))
}
</script>

<template>
  <div class="flex flex-col gap-3 hairline-t border-border px-4 py-3">
    <div class="lm-seg max-w-[32rem]" role="radiogroup" :aria-label="t('tpl.types')" data-testid="template-types">
      <label v-for="item in types" :key="item">
        <input v-model="type" type="radio" class="peer sr-only" name="template-type" :value="item" />
        <span class="lm-seg__opt min-h-control phone:min-h-touch">
          {{ t(`tpl.type.${item}` as MessageKey) }}
          <span v-if="typeChanged(item)" class="size-[6px] flex-none rounded-pill bg-current" :title="t('tpl.typeChanged')" data-testid="template-type-changed"></span>
          <span v-if="typeChanged(item)" class="sr-only">({{ t('tpl.typeChanged') }})</span>
        </span>
      </label>
    </div>
    <div class="flex flex-col gap-1">
      <p id="template-insert-label" class="text-xs text-muted">{{ t('tpl.insert') }}: {{ t('tpl.insertHint') }}</p>
      <div class="flex flex-wrap gap-1" role="group" aria-labelledby="template-insert-label">
        <button
          v-for="name in FILENAME_TEMPLATE_PLACEHOLDERS"
          :key="name"
          type="button"
          class="lm-btn lm-btn--sm font-mono phone:min-h-touch"
          :disabled="!targetKey(name)"
          :title="FILENAME_ONLY.includes(name) ? t('tpl.filenameOnly') : undefined"
          :data-placeholder="name"
          @mousedown.prevent
          @click="insert(name)"
        >
          {{ token(name) }}<span v-if="FILENAME_ONLY.includes(name)" class="text-muted">*</span>
        </button>
      </div>
      <p class="text-xs text-muted">* {{ t('tpl.filenameOnly') }}</p>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <label class="text-xs text-muted" for="template-preset">{{ t('tpl.presets') }}</label>
      <select id="template-preset" class="lm-select w-auto min-w-[14rem] font-mono text-xs" value="pick" @change="applyPreset">
        <option value="pick" disabled>{{ t('tpl.presetPick') }}</option>
        <option v-for="preset in PATH_TEMPLATE_PRESETS" :key="preset" :value="preset">{{ preset || t('tpl.presetFlat') }}</option>
      </select>
    </div>
  </div>
  <div class="divide-y divide-border hairline-t border-border" @focusin="onFocus">
    <template v-for="field in typeFields" :key="field.key">
      <slot name="field" :field="field" />
      <TemplatePreview v-if="field.key.startsWith('download_filename_templates.') && type !== 'workflow'" :type="type" :draft="draft" />
    </template>
  </div>
  <div v-if="type !== 'workflow'" class="flex flex-wrap items-center gap-2 hairline-t border-border px-4 py-3">
    <button type="button" class="lm-btn lm-btn--sm" data-testid="template-copy" @click="copyToOthers">{{ t('tpl.copy') }}</button>
  </div>
</template>
