<script setup lang="ts">
/**
 * Chooses one file of a model folder of ComfyUI: a combobox (StudioCombobox) whose rows show the preview of the file,
 * its name and, under it, its folder. The field shows the preview of the choice, and a file the library knows has a link
 * that opens it there in a new tab. The value is the name as a loader node takes it, '' for nothing. A value that is
 * not in `files` stays and is marked as missing. The caller draws the label (`<label :for="id">`).
 */
import { computed, watch } from 'vue'
import SearchThumb from '../SearchThumb.vue'
import StudioCombobox, { type ComboOption } from './StudioCombobox.vue'
import type { ModelThumbs } from '@/composables/useModelThumbs'
import { t } from '@/i18n'

const props = withDefaults(
  defineProps<{
    id: string
    modelValue: string
    /** The names ComfyUI lists for the folder. */
    files: string[]
    /** The folder of ComfyUI: `checkpoints`, `diffusion_models`, `text_encoders`, `vae` or `loras`. */
    folder: string
    placeholder?: string
    /** The previews and links, from one `useModelThumbs()` of the component that shows the pickers; without it every file has the empty tile. */
    thumbs?: ModelThumbs
    /** False while ComfyUI has not listed its files yet: nothing is called missing then. */
    ready?: boolean
    /** ComfyUI does not answer: there is no list, and nothing is called missing. */
    offline?: boolean
  }>(),
  { placeholder: undefined, thumbs: undefined, ready: true, offline: false },
)
const emit = defineEmits<{ 'update:modelValue': [value: string] }>()

const options = computed(() =>
  props.files.map((value): ComboOption => {
    const parts = value.split(/[\\/]/)
    return { value, label: parts.pop()!, detail: parts.join('/') }
  }),
)
const known = (value: string) => props.thumbs?.of(props.folder, value) ?? {}
// The field shows the preview of its choice without the list ever being opened.
watch(
  () => (props.modelValue ? props.folder : ''),
  (folder) => folder && props.thumbs?.load(folder),
  { immediate: true },
)
const missing = computed(() => props.ready && !props.offline && !!props.modelValue && !props.files.includes(props.modelValue))
</script>

<template>
  <StudioCombobox
    :id="id"
    :model-value="modelValue"
    :options="options"
    :placeholder="placeholder ?? t('studio.style.form.chooseFile')"
    :empty-text="offline ? t('studio.picker.offline') : files.length ? t('studio.picker.noMatch') : t('studio.picker.noFiles', { folder })"
    :missing="missing"
    :ready="ready || offline"
    clearable
    wide
    :link-of="(value) => known(value).href ?? ''"
    @update:model-value="(value) => emit('update:modelValue', value)"
    @open="thumbs?.load(folder)"
  >
    <template #thumb="{ value, size }"><SearchThumb :item="known(value)" :size="size" /></template>
  </StudioCombobox>
</template>
