<script setup lang="ts">
/**
 * A textarea for tags that suggests them while typing (composables/useTagSuggestions.ts). Other attributes go to
 * the textarea. `leave` tells a dialog that the link to the Tags page was followed; with `quiet` the owner says itself that
 * there is no tag catalog.
 */
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import TagSuggestionList from './TagSuggestionList.vue'
import { useTagSuggestions } from '@/composables/useTagSuggestions'
import { t } from '@/i18n'

defineOptions({ inheritAttrs: false })

const props = defineProps<{ id: string; rows: number; maxlength: number; placeholder?: string; disabled?: boolean; quiet?: boolean }>()
const model = defineModel<string>({ required: true })
const emit = defineEmits<{ focus: []; blur: []; leave: [] }>()

const field = ref<HTMLTextAreaElement | null>(null)
const listId = computed(() => `${props.id}-suggestions`)
const { options, active, open, query, noCatalog, accept, stop, close, update, onFocus, onInput, onKeydown } = useTagSuggestions(field)

function onType(event: Event): void {
  model.value = field.value!.value
  onInput(event)
}

function focused(): void {
  onFocus()
  emit('focus')
}

function blurred(): void {
  stop()
  emit('blur')
}
</script>

<template>
  <textarea
    v-bind="$attrs"
    :id="id"
    ref="field"
    class="lm-textarea"
    :rows="rows"
    :maxlength="maxlength"
    :placeholder="placeholder"
    :disabled="disabled"
    :value="model"
    spellcheck="false"
    autocomplete="off"
    role="combobox"
    aria-autocomplete="list"
    :aria-controls="open ? listId : undefined"
    :aria-expanded="open"
    :aria-activedescendant="open ? `${listId}-${active}` : undefined"
    @input="onType"
    @compositionend="update"
    @keydown="onKeydown"
    @focus="focused"
    @blur="blurred"
    @pointerdown="stop"
  ></textarea>
  <TagSuggestionList v-if="open" :id="listId" :field="field!" :options="options" :active="active" :query="query" @accept="accept" @close="close" />
  <p v-if="!quiet && noCatalog()" class="lm-hint" role="status" data-testid="tag-suggestions-missing">
    {{ t('tagSuggest.noCatalog') }} <RouterLink to="/tags" class="underline" @click="emit('leave')">{{ t('tagPicker.openTags') }}</RouterLink>
  </p>
</template>
