<script setup lang="ts">
/**
 * "Add to preset stack" (LoRA menu, selection menu) and "Save as preset stack" (send tray): one dialog, opened through
 * useStackPicker and mounted once in App.vue. The user picks an existing stack (its LoRAs are added through `/add`;
 * from the tray the tray's strengths are then written onto the new entries) or names a new one, which is created
 * with the entries. A toast offers to open the stack on the Preset Stacks page.
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import ModalShell from './ModalShell.vue'
import { errorCode, stacksApi, type StackSummary } from '@/api/stacks'
import { useToasts } from '@/composables/useFeedback'
import { useStackPicker } from '@/composables/useStacks'
import { addResultText, nameError, storedEntry } from '@/utils/stacks'
import { t } from '@/i18n'

const NEW = ''

const { pickerState, close } = useStackPicker()
const toasts = useToasts()
const router = useRouter()

const stacks = ref<StackSummary[] | null>(null)
const loadError = ref<string | null>(null)
const choice = ref(NEW)
const name = ref('')
const touched = ref(false)
const busy = ref(false)
const submitError = ref<string | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)

// The request of this opening; it stays readable while the dialog closes.
const request = pickerState.value!
const title = t(request.fromTray ? 'stacks.picker.saveTitle' : 'stacks.picker.addTitle')
const localError = computed(() => (choice.value === NEW ? nameError(name.value) : null))
const shownError = computed(() => submitError.value ?? (touched.value ? localError.value : null))

onMounted(async () => {
  try {
    stacks.value = await stacksApi.list()
  } catch (error) {
    stacks.value = []
    loadError.value = (error as Error).message
  }
  await nextTick()
  nameInput.value?.focus()
})

watch(choice, async (value) => {
  submitError.value = null
  if (value !== NEW) return
  await nextTick()
  nameInput.value?.focus()
})

function done(id: string, message: string, warn: boolean): void {
  const open = { label: t('stacks.open'), run: () => void router.push({ path: '/stacks', query: { open: id } }) }
  toasts.push(message, warn ? 'warning' : 'success', warn ? 10000 : 6000, open)
  close()
}

async function addToExisting(id: string): Promise<void> {
  const { filePaths, entries, fromTray } = request
  const result = await stacksApi.add(id, filePaths)
  let stack = result.stack
  if (fromTray && result.added.length) {
    // `/add` stores 1/1; the tray's own strengths win for the entries it just added.
    const wanted = new Map(entries.map((entry) => [entry.name.toLowerCase(), entry]))
    const added = new Set(result.added.map((added) => added.toLowerCase()))
    const next = stack.entries.map((entry) => {
      const source = added.has(entry.name.toLowerCase()) ? wanted.get(entry.name.toLowerCase()) : undefined
      return source ? { ...storedEntry(entry), strength: source.strength, clip_strength: source.clip_strength } : storedEntry(entry)
    })
    stack = await stacksApi.update(id, { revision: stack.revision, entries: next })
  }
  done(id, addResultText(stack.name, result.added.length, result.skipped), result.skipped.length > 0)
}

async function onSubmit(): Promise<void> {
  touched.value = true
  if (localError.value || busy.value) return
  busy.value = true
  submitError.value = null
  try {
    if (choice.value === NEW) {
      const stack = await stacksApi.create({ name: name.value.trim(), entries: request.entries })
      done(stack.id, t('stacks.added', { count: stack.entries.length, name: stack.name }), false)
    } else await addToExisting(choice.value)
  } catch (error) {
    submitError.value = errorCode(error) === 'name_taken' ? t('stacks.err.nameTaken') : (error as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalShell :title="title" title-id="stack-picker-title" :busy="busy" @close="close">
    <form class="flex min-h-0 flex-1 flex-col" novalidate @submit.prevent="onSubmit">
      <div class="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pb-4">
        <p class="text-sm text-muted">{{ t('stacks.picker.summary', { count: request.entries.length }) }}</p>
        <fieldset class="flex flex-col gap-1">
          <legend class="lm-label mb-1">{{ t('stacks.picker.legend') }}</legend>
          <p v-if="stacks === null" class="lm-hint" role="status">{{ t('stacks.picker.loading') }}</p>
          <p v-if="loadError" class="lm-error-text" role="alert">{{ loadError }}</p>
          <label class="lm-check lm-row px-2 py-1 text-sm">
            <input v-model="choice" type="radio" name="stack-picker" :value="NEW" />
            <span>{{ t('stacks.picker.newOption') }}</span>
          </label>
          <div v-if="choice === NEW" class="flex flex-col gap-1 pb-1 pl-8">
            <label class="sr-only" for="stack-picker-name">{{ t('stacks.nameLabel') }}</label>
            <input
              id="stack-picker-name"
              ref="nameInput"
              v-model="name"
              class="lm-input"
              autocomplete="off"
              :maxlength="100"
              :placeholder="t('stacks.nameLabel')"
              :disabled="busy"
              :aria-invalid="!!shownError"
              aria-describedby="stack-picker-error"
              @input="touched = true; submitError = null"
            />
          </div>
          <label v-for="stack in stacks ?? []" :key="stack.id" class="lm-check lm-row px-2 py-1 text-sm">
            <input v-model="choice" type="radio" name="stack-picker" :value="stack.id" />
            <span class="min-w-0 flex-1 truncate">{{ stack.name }}</span>
            <span class="flex-none text-xs text-muted tabular-nums">{{ t('stacks.count', { count: stack.count }) }}</span>
          </label>
        </fieldset>
        <p id="stack-picker-error" class="lm-error-text min-h-[1.2em]" role="alert">{{ shownError ?? '' }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" :disabled="busy" @click="close">{{ t('common.cancel') }}</button>
        <button type="submit" class="lm-btn lm-btn--primary" :disabled="busy || !!localError" data-testid="stack-picker-submit">
          {{ busy ? t('common.loading') : t(request.fromTray ? 'stacks.picker.save' : 'stacks.picker.add') }}
        </button>
      </div>
    </form>
  </ModalShell>
</template>
