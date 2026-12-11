<script setup lang="ts">
/**
 * One schema-driven settings row: label, effect chip, a small Reset icon
 * button (only when the value differs from the default) and help text, then
 * the control with its inline error. Short controls (switch, number, select,
 * root, checkboxes, secret) sit on the right; long values (paths, templates,
 * lists, maps, text areas, fields marked `wide`) take the full row below the
 * label. A switch stays on the label's line on every width. A changed
 * (unsaved) row gets a thin accent bar on its left edge.
 *
 * Secrets are never pre-filled: they show "Configured" and take a new value
 * in a password input (with a show/hide toggle), or are removed explicitly.
 */
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import ListFieldEditor from '@/components/settings/ListFieldEditor.vue'
import { directoriesApi, type PathCheck } from '@/api/directories'
import { useDirectoryPicker } from '@/composables/useDirectoryPicker'
import { checkMessage } from '@/utils/directories'
import { canResetField, fieldDomId, formatDraftValue } from '@/utils/settingsTabs'
import { resetToDefault, samePath, type DraftValue, type FieldDef, type SecretDraft, type ValidationError } from '@/utils/settingsModel'
import { t } from '@/i18n'

const props = defineProps<{
  field: FieldDef
  value: DraftValue
  error?: ValidationError | null
  changed?: boolean
  /** Briefly emphasised after a search jump / deep link. */
  highlighted?: boolean
  /** root fields */
  rootOptions?: string[]
  /** root fields: the extra folders of this model type in the draft. */
  extraRoots?: string[]
  /** secret fields */
  configured?: boolean
  /** text fields: suggestions (datalist) */
  suggestions?: string[]
  /** Overrides the schema placeholder (one that depends on other values). */
  placeholder?: string
  /** The card header already shows the effect chip. */
  hideChip?: boolean
}>()
const emit = defineEmits<{ update: [value: DraftValue]; reset: []; addRoot: [path: string] }>()

const id = computed(() => fieldDomId(props.field.key))
const labelId = computed(() => `${id.value}-label`)
const hintId = computed(() => `${id.value}-hint`)
const errorId = computed(() => `${id.value}-error`)
const describedBy = computed(() => [props.field.hint ? hintId.value : '', props.error ? errorId.value : ''].filter(Boolean).join(' ') || undefined)
const errorText = computed(() => (props.error ? [props.error, ...(props.error.also ?? [])].map((item) => t(item.key, item.params)).join(' ') : ''))
const text = computed(() => (typeof props.value === 'string' ? props.value : ''))
const secret = computed(() => (props.field.type === 'secret' ? (props.value as SecretDraft) : { mode: 'keep' as const, value: '' }))
const reveal = ref(false)
const secretInput = ref<HTMLInputElement | null>(null)
// "Set up…/Change…" replaces the button with the input: move focus into it.
watch(
  () => secret.value.mode,
  async (mode, previous) => {
    if (mode === 'set' && previous !== 'set') {
      await nextTick()
      secretInput.value?.focus()
    }
    if (mode !== 'set') reveal.value = false
  },
)
// Path fields: does the typed path exist on the server (checked on blur, never blocks saving)?
const { pickDirectory } = useDirectoryPicker()
const checked = ref<{ text: string; result: PathCheck } | null>(null)
// Only while the field still holds the text that was checked (Reset or a reload change it).
const pathCheck = computed(() => (checked.value && checked.value.text === text.value.trim() ? checked.value.result : null))
let checkRequest = 0
const isPath = computed(() => props.field.type === 'path')

async function runPathCheck(): Promise<void> {
  const mine = ++checkRequest
  const path = text.value.trim()
  if (!path) {
    checked.value = null
    return
  }
  try {
    const result = await directoriesApi.validate(path, props.field.file ? 'file' : 'directory')
    if (mine === checkRequest) checked.value = { text: path, result }
  } catch {
    if (mine === checkRequest) checked.value = null
  }
}

function onPathInput(value: string): void {
  checkRequest++
  emit('update', value)
}

async function browse(): Promise<void> {
  const chosen = await pickDirectory(text.value.trim())
  if (chosen === null) return
  emit('update', chosen)
  await nextTick()
  await runPathCheck()
}

const showReset = computed(() => canResetField(props.field, props.value))
const defaultText = computed(() => (props.field.default !== undefined && props.field.type !== 'secret' ? formatDraftValue(props.field, resetToDefault(props.field)) : ''))
const options = computed(() => {
  const list = props.field.options ?? []
  // Keep an unknown stored value selectable instead of silently showing another one.
  return text.value && props.field.type === 'select' && !list.some((o) => o.value === text.value) ? [{ value: text.value, label: text.value }, ...list] : list
})
const roots = computed(() => {
  const list = props.rootOptions ?? []
  return text.value && !list.includes(text.value) ? [text.value, ...list] : list
})
const ADD_ROOT = '\0add'
/** What the full path under a root select says about an extra folder. */
const rootNote = computed(() => {
  if (!text.value || !(props.extraRoots ?? []).some((path) => samePath(path, text.value))) return null
  return (props.rootOptions ?? []).includes(text.value) ? 'set.root.extra' : 'set.root.pending'
})

async function onRootChange(select: HTMLSelectElement): Promise<void> {
  if (select.value !== ADD_ROOT) return emit('update', select.value)
  select.value = text.value
  const chosen = await pickDirectory(text.value)
  if (chosen !== null) emit('addRoot', chosen)
}
/** Long values: the control takes the full row below the label and hint. */
const WIDE_TYPES: FieldDef['type'][] = ['path', 'pathTemplate', 'filenameTemplate', 'list', 'map', 'textarea']
const columns = computed(() => {
  if (props.field.type === 'toggle') return 'grid-cols-[minmax(0,1fr)_auto]'
  if (WIDE_TYPES.includes(props.field.type) || props.field.wide || props.field.display === 'radios') return 'grid-cols-1'
  return 'grid-cols-[minmax(0,1fr)_minmax(0,22rem)] tablet:grid-cols-1'
})
const multiline = computed(() => ['list', 'map', 'textarea'].includes(props.field.type))
/** Controls that are a group (no single input to point a <label for> at). */
const grouped = computed(() => props.field.type === 'checkboxes' || props.field.type === 'secret' || (props.field.type === 'select' && !!props.field.display))

const CHIPS: Partial<Record<NonNullable<FieldDef['effect']>, { label: Parameters<typeof t>[0]; tone: string }>> = {
  restart: { label: 'set.restartBadge', tone: 'lm-badge--warning' },
  'moves-files': { label: 'set.chip.movesFiles', tone: 'lm-badge--danger' },
  'relocates-settings': { label: 'set.chip.relocates', tone: 'lm-badge--danger' },
  'rebuilds-roots': { label: 'set.chip.rescan', tone: '' },
}
const chip = computed(() => (props.field.effect && !props.hideChip ? CHIPS[props.field.effect] : undefined))

/** Each root as its shortest trailing part that no other root shares (the full path shows under the select). */
const rootLabels = computed(() => {
  const split = roots.value.map((path) => path.split(/[\/]/).filter(Boolean))
  return new Map(
    roots.value.map((path, index) => {
      const parts = split[index]
      for (let count = Math.min(2, parts.length); count < parts.length; count++) {
        const tail = parts.slice(-count).join('/')
        if (split.every((other, i) => i === index || other.slice(-count).join('/') !== tail)) return [path, `…/${tail}`]
      }
      return [path, path]
    }),
  )
})

function setSecret(next: SecretDraft): void {
  emit('update', next)
}

function toggleCheck(value: string, checked: boolean): void {
  const list = new Set(Array.isArray(props.value) ? props.value : [])
  if (checked) list.add(value)
  else list.delete(value)
  emit('update', [...list])
}
</script>

<template>
  <div
    :id="id + '-row'"
    class="relative grid scroll-mt-8 tablet:scroll-mt-[calc(var(--lm-control-height)+var(--lm-space-8)*2)] items-start gap-x-6 gap-y-2 px-4 py-3 transition-colors duration-(--lm-motion-normal)"
    :class="[columns, highlighted ? 'bg-accent-soft' : '']"
    :data-key="field.key"
  >
    <span v-if="changed" class="absolute inset-y-3 left-0 w-[3px] rounded-pill bg-accent" aria-hidden="true"></span>

    <!-- Label, chip, Reset, help text -->
    <div class="flex min-w-0 flex-col gap-1">
      <div class="flex min-h-control-sm items-center gap-x-2">
        <component :is="grouped ? 'span' : 'label'" :id="labelId" :for="grouped ? undefined : id" class="min-w-0 text-sm text-fg" :class="grouped ? '' : 'cursor-pointer'">
          {{ t(field.label) }}<span v-if="changed" class="sr-only"> ({{ t('set.changedDot') }})</span>
        </component>
        <span v-if="chip" class="lm-badge flex-none" :class="chip.tone">{{ t(chip.label) }}</span>
        <button
          v-if="showReset"
          type="button"
          class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none text-muted hover:text-fg phone:min-h-touch phone:min-w-touch"
          :title="`${t('set.resetDefault')}: ${defaultText}`"
          :aria-label="t('set.resetDefaultOf', { label: t(field.label) })"
          data-testid="field-reset"
          @click="emit('reset')"
        >
          <AppIcon name="refresh" :size="14" />
        </button>
      </div>
      <p v-if="field.hint" :id="hintId" class="text-xs text-muted">{{ t(field.hint) }}</p>
    </div>

    <!-- Control with its error -->
    <div class="flex min-w-0 items-start gap-2">
      <div class="flex min-w-0 flex-1 flex-col gap-1">
        <!-- toggle -->
        <div v-if="field.type === 'toggle'" class="flex min-h-control items-center justify-end">
          <input
            :id="id"
            type="checkbox"
            role="switch"
            class="lm-switch"
            :checked="value === true"
            :aria-checked="value === true"
            :aria-describedby="describedBy"
            @change="emit('update', ($event.target as HTMLInputElement).checked)"
          />
        </div>

        <!-- select as a segmented strip or a list of radio buttons -->
        <div v-else-if="field.type === 'select' && field.display" role="radiogroup" :aria-labelledby="labelId" :aria-describedby="describedBy" :class="field.display === 'segmented' ? 'lm-seg' : 'flex flex-col gap-2'">
          <label v-for="option in options" :key="option.value" :class="field.display === 'radios' ? 'lm-check items-start text-sm' : ''">
            <input
              type="radio"
              :name="id"
              :value="option.value"
              :checked="option.value === text"
              :class="field.display === 'segmented' ? 'peer sr-only' : 'mt-[3px] size-[16px] flex-none accent-accent'"
              @change="emit('update', option.value)"
            />
            <span :class="field.display === 'segmented' ? 'lm-seg__opt min-h-control phone:min-h-touch' : ''">{{ option.label }}</span>
          </label>
        </div>

        <!-- select -->
        <select v-else-if="field.type === 'select'" :id="id" class="lm-select" :value="text" :aria-describedby="describedBy" @change="emit('update', ($event.target as HTMLSelectElement).value)">
          <option v-for="option in options" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>

        <!-- root -->
        <template v-else-if="field.type === 'root'">
          <select :id="id" class="lm-select" :value="text" :aria-describedby="describedBy" @change="onRootChange($event.target as HTMLSelectElement)">
            <option value="">{{ t('set.noRoot') }}</option>
            <option v-for="option in roots" :key="option" :value="option" :title="option">{{ rootLabels.get(option) }}</option>
            <option v-if="field.extraKey" :value="ADD_ROOT">{{ t('set.root.add') }}</option>
          </select>
          <p v-if="text" class="font-mono text-xs text-muted wrap-anywhere" data-testid="root-full-path">{{ text }}</p>
          <p v-if="rootNote" class="text-xs text-muted" data-testid="root-note">{{ t(rootNote) }}</p>
        </template>

        <!-- number -->
        <input
          v-else-if="field.type === 'number'"
          :id="id"
          class="lm-input max-w-[12.5rem] tabular-nums"
          type="number"
          inputmode="decimal"
          :min="field.min"
          :max="field.max"
          :step="field.step ?? (field.integer ? 1 : 'any')"
          :value="text"
          :aria-invalid="!!error"
          :aria-describedby="describedBy"
          @input="emit('update', ($event.target as HTMLInputElement).value)"
        />

        <!-- chips, folder rows, base model table -->
        <ListFieldEditor v-else-if="field.editor" :field="field" :text="text" :input-id="id" :label="t(field.label)" :described-by="describedBy" :invalid="!!error" @update="emit('update', $event)" />

        <!-- multi-line -->
        <textarea
          v-else-if="multiline"
          :id="id"
          class="lm-textarea min-h-[6rem] font-mono text-xs"
          :rows="field.type === 'textarea' ? 3 : 4"
          spellcheck="false"
          :placeholder="placeholder ?? field.placeholder"
          :value="text"
          :aria-invalid="!!error"
          :aria-describedby="describedBy"
          @input="emit('update', ($event.target as HTMLTextAreaElement).value)"
        ></textarea>

        <!-- checkboxes -->
        <div v-else-if="field.type === 'checkboxes'" role="group" :aria-labelledby="labelId" class="flex min-h-control flex-wrap items-center gap-x-5 gap-y-2">
          <label v-for="option in field.options" :key="option.value" class="lm-check text-sm">
            <input type="checkbox" class="size-[16px]" :checked="Array.isArray(value) && value.includes(option.value)" @change="toggleCheck(option.value, ($event.target as HTMLInputElement).checked)" />
            {{ option.label }}
          </label>
        </div>

        <!-- secret: never shown; Configured / Not configured, Change… / Remove -->
        <div v-else-if="field.type === 'secret'" role="group" :aria-labelledby="labelId" class="flex flex-col gap-2">
          <div class="flex min-h-control flex-wrap items-center gap-2">
            <!-- Status as plain text with an icon, so it does not look like the button next to it. -->
            <span class="inline-flex items-center gap-1 text-xs" :class="configured ? 'text-success' : 'text-muted'">
              <AppIcon :name="configured ? 'check' : 'close'" :size="12" />{{ configured ? t('set.secret.configured') : t('set.secret.notConfigured') }}
            </span>
            <template v-if="secret.mode === 'keep'">
              <button type="button" class="lm-btn lm-btn--sm" @click="setSecret({ mode: 'set', value: '' })">{{ configured ? t('set.secret.change') : t('set.secret.setUp') }}</button>
              <button v-if="configured" type="button" class="lm-btn lm-btn--sm lm-btn--ghost text-danger" @click="setSecret({ mode: 'clear', value: '' })">{{ t('set.secret.clear') }}</button>
            </template>
            <template v-else>
              <span class="text-xs text-muted">{{ secret.mode === 'clear' ? t('set.secret.willClear') : t('set.secret.willSet') }}</span>
              <button type="button" class="lm-btn lm-btn--sm lm-btn--ghost" @click="setSecret({ mode: 'keep', value: '' })">{{ t('set.secret.cancel') }}</button>
            </template>
          </div>
          <div v-if="secret.mode === 'set'" class="relative flex max-w-[30rem] items-center">
            <input
              :id="id"
              ref="secretInput"
              class="lm-input min-w-0 flex-1 pr-[2.75rem] font-mono text-xs"
              :type="reveal ? 'text' : 'password'"
              autocomplete="new-password"
              spellcheck="false"
              :placeholder="t('set.secret.placeholder')"
              :value="secret.value"
              :aria-invalid="!!error"
              :aria-describedby="describedBy"
              :aria-label="t(field.label)"
              @input="setSecret({ mode: 'set', value: ($event.target as HTMLInputElement).value })"
            />
            <button
              type="button"
              class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm absolute right-1 text-muted"
              :aria-pressed="reveal"
              :aria-label="reveal ? t('set.secret.hide') : t('set.secret.show')"
              :title="reveal ? t('set.secret.hide') : t('set.secret.show')"
              @click="reveal = !reveal"
            >
              <AppIcon :name="reveal ? 'eyeOff' : 'eye'" :size="16" />
            </button>
          </div>
        </div>

        <!-- text, path, templates -->
        <template v-else>
          <div class="flex min-w-0 gap-2">
            <input
              :id="id"
              class="lm-input min-w-0 flex-1"
              :class="field.type === 'text' ? '' : 'font-mono text-xs'"
              type="text"
              spellcheck="false"
              :placeholder="placeholder ?? field.placeholder"
              :list="suggestions?.length ? `${id}-list` : undefined"
              :value="text"
              :aria-invalid="!!error"
              :aria-describedby="describedBy"
              @input="isPath ? onPathInput(($event.target as HTMLInputElement).value) : emit('update', ($event.target as HTMLInputElement).value)"
              @blur="isPath && runPathCheck()"
            />
            <button v-if="isPath && !field.file" type="button" class="lm-btn flex-none" :aria-label="`${t('picker.browse')} ${t(field.label)}`" @click="browse">
              <AppIcon name="folder" :size="16" />{{ t('picker.browse') }}
            </button>
          </div>
          <p v-if="pathCheck" class="flex items-center gap-1 text-xs" :class="pathCheck.error_code ? 'text-warning' : 'text-muted'" role="status" data-testid="path-check">
            <AppIcon :name="pathCheck.error_code ? 'alert' : 'check'" :size="12" class="flex-none" />{{ t(checkMessage(pathCheck, !!field.file)) }}
          </p>
          <datalist v-if="suggestions?.length" :id="`${id}-list`">
            <option v-for="item in suggestions" :key="item" :value="item"></option>
          </datalist>
        </template>

        <p v-if="error" :id="errorId" class="flex items-center gap-1 text-xs text-danger" role="alert">
          <AppIcon name="alert" :size="12" class="flex-none" />{{ errorText }}
        </p>
        <slot />
      </div>
    </div>
  </div>
</template>
