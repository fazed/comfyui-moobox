<script setup lang="ts">
/**
 * A text field of a character. It reports every keystroke (`typing`: saved after a pause) and the loss of the focus
 * (saved at once). While it has the focus it keeps what is typed: the stored text, which the manager may have tidied
 * (spaces at the end), only comes back in after the focus left. With `tags` it is a field of tags: it suggests them
 * while typing and has a button that browses them, starting at the group `slotFilter`;
 * with `quiet` the page says itself that there is no tag catalog.
 */
import { computed, nextTick, ref, watch } from 'vue'
import TagPickerButton from './TagPickerButton.vue'
import TagTextarea from './TagTextarea.vue'

const props = withDefaults(defineProps<{ id: string; label: string; hint?: string; value: string; rows?: number; max: number; tags?: boolean; slotFilter?: string; quiet?: boolean }>(), { hint: '', rows: 3, tags: false, slotFilter: '', quiet: false })
const emit = defineEmits<{ input: [value: string]; commit: [] }>()

const text = ref(props.value)
const focused = ref(false)

watch(
  () => props.value,
  (value) => {
    if (!focused.value) text.value = value
  },
)

const control = computed(() => ({
  id: props.id,
  class: 'lm-textarea min-h-[4.5rem]',
  rows: props.rows,
  maxlength: props.max,
  'aria-describedby': props.hint ? `${props.id}-hint` : undefined,
  spellcheck: false,
}))

function onInput(value: string): void {
  text.value = value
  emit('input', value)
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
    <div v-if="tags" class="flex items-end justify-between gap-2">
      <label class="lm-label" :for="id">{{ label }}</label>
      <TagPickerButton :field="label" :text="text" :max="max" :slot-filter="slotFilter" @change="onInput" @close="emit('commit')" />
    </div>
    <label v-else class="lm-label" :for="id">{{ label }}</label>
    <TagTextarea v-if="tags" v-bind="control" :quiet="quiet" :model-value="text" @update:model-value="onInput" @focus="focused = true" @blur="onBlur" />
    <textarea v-else v-bind="control" :value="text" @focus="focused = true" @input="onInput(($event.target as HTMLTextAreaElement).value)" @blur="onBlur"></textarea>
    <p v-if="hint" :id="`${id}-hint`" class="lm-hint">{{ hint }}</p>
  </div>
</template>
