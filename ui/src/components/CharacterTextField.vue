<script setup lang="ts">
/**
 * A text field of a character. It reports every keystroke (`typing`: saved after a pause) and the loss of the focus
 * (saved at once). While it has the focus it keeps what is typed: the stored text, which the manager may have tidied
 * (spaces at the end), only comes back in after the focus left.
 */
import { nextTick, ref, watch } from 'vue'

const props = withDefaults(defineProps<{ id: string; label: string; hint?: string; value: string; rows?: number; max: number; hiddenLabel?: boolean }>(), { hint: '', rows: 3, hiddenLabel: false })
const emit = defineEmits<{ input: [value: string]; commit: [] }>()

const field = ref<HTMLTextAreaElement | null>(null)
const text = ref(props.value)
const focused = ref(false)

watch(
  () => props.value,
  (value) => {
    if (!focused.value) text.value = value
  },
)

function onInput(): void {
  text.value = field.value!.value
  emit('input', text.value)
}

async function onBlur(): Promise<void> {
  focused.value = false
  emit('commit')
  await nextTick()
  if (!focused.value) text.value = props.value
}
</script>

<template>
  <div class="flex min-w-0 flex-col">
    <label class="lm-label" :class="{ 'sr-only': hiddenLabel }" :for="id">{{ label }}</label>
    <textarea
      :id="id"
      ref="field"
      class="lm-textarea min-h-[4.5rem]"
      :rows="rows"
      :maxlength="max"
      :value="text"
      :aria-describedby="hint ? `${id}-hint` : undefined"
      spellcheck="false"
      @focus="focused = true"
      @input="onInput"
      @blur="onBlur"
    ></textarea>
    <p v-if="hint" :id="`${id}-hint`" class="lm-hint">{{ hint }}</p>
  </div>
</template>
