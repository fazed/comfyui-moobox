<script setup lang="ts">
/**
 * "Browse tags" at a field of tags: opens the tag picker for its text. `change` gives the new text at every choice;
 * `add` and `remove` say which tag it was, for an owner that keeps more than text. `close` comes when the picker closes, and
 * `leave` also when the link to the Tags page was followed.
 */
import { ref } from 'vue'
import AppIcon from './AppIcon.vue'
import TagPickerDialog from './TagPickerDialog.vue'
import { addTag, removeTag } from '@/utils/tagText'
import { t } from '@/i18n'

/** `field` is the label of the field, `slotFilter` the group or slot the list starts with. */
const props = defineProps<{ field: string; text: string; max: number; slotFilter?: string; disabled?: boolean }>()
const emit = defineEmits<{ change: [text: string]; add: [tag: string]; remove: [key: string]; close: []; leave: [] }>()

const open = ref(false)

function add(tag: string): void {
  emit('add', tag)
  emit('change', addTag(props.text, tag))
}

function remove(key: string): void {
  emit('remove', key)
  emit('change', removeTag(props.text, key))
}

function close(): void {
  open.value = false
  emit('close')
}

function leave(): void {
  close()
  emit('leave')
}
</script>

<template>
  <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm mb-1 flex-none phone:min-h-touch" :disabled="disabled" :aria-label="t('tagPicker.openFor', { field })" aria-haspopup="dialog" data-testid="tag-picker-open" @click="open = true">
    <AppIcon name="tag" :size="14" />{{ t('tagPicker.open') }}
  </button>
  <TagPickerDialog v-if="open" :field="field" :text="text" :max="max" :slot-filter="slotFilter" @add="add" @remove="remove" @close="close" @leave="leave" />
</template>
