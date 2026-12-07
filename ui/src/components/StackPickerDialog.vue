<script setup lang="ts">
/**
 * "Add to preset stack" (LoRA menu, selection menu) and "Save as preset stack" (send tray): one dialog, opened through
 * useStackPicker and mounted once in App.vue. One field filters the stacks (a scrolling list, so many stacks stay
 * usable) and doubles as the name of a new stack. Picking a stack adds the LoRAs through `/add` (from the tray the
 * tray's strengths are then written onto the new entries); a name that matches no stack creates one with the entries.
 * A toast offers to open the stack on the Preset Stacks page.
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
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
const query = ref('')
const touched = ref(false)
const busy = ref(false)
const submitError = ref<string | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)

// The request of this opening; it stays readable while the dialog closes.
const request = pickerState.value!
const title = t(request.fromTray ? 'stacks.picker.saveTitle' : 'stacks.picker.addTitle')
const localError = computed(() => (choice.value === NEW ? nameError(query.value) : null))
const wanted = computed(() => query.value.trim())
const matches = computed(() => (stacks.value ?? []).filter((stack) => stack.name.toLowerCase().includes(wanted.value.toLowerCase())))
const exact = computed(() => (stacks.value ?? []).find((stack) => stack.name.toLowerCase() === wanted.value.toLowerCase()))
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

function onQuery(): void {
  touched.value = true
  submitError.value = null
  choice.value = exact.value?.id ?? NEW
}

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
    const trayEntries = new Map(entries.map((entry) => [entry.name.toLowerCase(), entry]))
    const added = new Set(result.added.map((added) => added.toLowerCase()))
    const next = stack.entries.map((entry) => {
      const source = added.has(entry.name.toLowerCase()) ? trayEntries.get(entry.name.toLowerCase()) : undefined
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
      const stack = await stacksApi.create({ name: wanted.value, entries: request.entries })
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
        <div class="flex flex-col gap-2">
          <label class="lm-label" for="stack-picker-name">{{ t('stacks.picker.search') }}</label>
          <input
            id="stack-picker-name"
            ref="nameInput"
            v-model="query"
            class="lm-input"
            autocomplete="off"
            :maxlength="100"
            :placeholder="t('stacks.picker.placeholder')"
            :disabled="busy"
            :aria-invalid="!!shownError"
            aria-describedby="stack-picker-error"
            @input="onQuery"
          />
          <p v-if="stacks === null" class="lm-hint" role="status">{{ t('stacks.picker.loading') }}</p>
          <p v-if="loadError" class="lm-error-text" role="alert">{{ loadError }}</p>
          <ul class="flex max-h-[14rem] flex-col gap-1 overflow-y-auto" :aria-label="t('stacks.list')" data-testid="stack-picker-list">
            <li v-if="wanted && !exact">
              <button
                type="button"
                class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center gap-2 px-3 py-1 text-left text-sm"
                :class="{ 'is-selected': choice === NEW }"
                :aria-pressed="choice === NEW"
                data-testid="stack-picker-new"
                @click="choice = NEW"
              >
                <AppIcon name="plus" :size="14" />
                <span class="min-w-0 flex-1 truncate">{{ t('stacks.picker.create', { name: wanted }) }}</span>
              </button>
            </li>
            <li v-for="stack in matches" :key="stack.id">
              <button
                type="button"
                class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center gap-2 px-3 py-1 text-left text-sm"
                :class="{ 'is-selected': choice === stack.id }"
                :aria-pressed="choice === stack.id"
                :data-testid="`stack-picker-option-${stack.id}`"
                @click="choice = stack.id; submitError = null"
              >
                <span class="min-w-0 flex-1 truncate">{{ stack.name }}</span>
                <span class="flex-none text-xs tabular-nums" :class="choice === stack.id ? '' : 'text-muted'">{{ t('stacks.count', { count: stack.count }) }}</span>
              </button>
            </li>
          </ul>
          <p v-if="stacks && !matches.length && !wanted" class="lm-hint">{{ t('stacks.picker.empty') }}</p>
        </div>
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
