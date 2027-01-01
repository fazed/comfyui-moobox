<script setup lang="ts">
/**
 * The tags of the open preset stack or character: one chip per tag with a remove button, and a small field that adds a tag on Enter
 * or a comma and suggests the tags the others use. A repeated tag (whatever the case) is not added twice; the limits
 * are those of the manager. Every change is one `update` with the whole list for the page to save.
 */
import { computed, nextTick, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { addTag, STACK_MAX_TAG, STACK_MAX_TAGS } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{ tags: string[]; suggestions: string[]; label?: string }>()
const emit = defineEmits<{ update: [tags: string[]] }>()

const text = ref('')
const input = ref<HTMLInputElement | null>(null)
const full = computed(() => props.tags.length >= STACK_MAX_TAGS)
const offered = computed(() => props.suggestions.filter((tag) => !props.tags.some((own) => own.toLowerCase() === tag.toLowerCase())))

function add(): void {
  const next = text.value.split(',').reduce(addTag, props.tags)
  text.value = ''
  if (next.length !== props.tags.length) emit('update', next)
}

function onInput(event: Event): void {
  // A comma ends a tag; a suggestion picked from the list (the browser reports a replacement) is added at once.
  if (text.value.includes(',') || (event as InputEvent).inputType === 'insertReplacementText') add()
}

async function remove(index: number): Promise<void> {
  emit('update', props.tags.filter((_, at) => at !== index))
  await nextTick()
  input.value?.focus()
}
</script>

<template>
  <div class="flex flex-wrap items-center gap-1" role="group" :aria-label="label ?? t('stacks.tags')" data-testid="stack-tags">
    <AppIcon name="tag" :size="14" class="flex-none text-muted" />
    <span v-for="(tag, index) in tags" :key="tag" class="lm-chip gap-0 pr-0 phone:min-h-[2rem]">
      <span class="truncate">{{ tag }}</span>
      <button type="button" class="lm-icon-btn size-[1.375rem] rounded-pill phone:size-[2rem]" :aria-label="t('stacks.tagRemove', { tag })" :title="t('stacks.tagRemove', { tag })" @click="remove(index)">
        <AppIcon name="close" :size="12" />
      </button>
    </span>
    <input
      v-if="!full"
      ref="input"
      v-model="text"
      type="text"
      class="lm-input min-h-control-sm w-[9rem] px-2 text-xs phone:min-h-touch"
      autocomplete="off"
      list="stack-tag-suggestions"
      :maxlength="STACK_MAX_TAG"
      :aria-label="t('stacks.tagAdd')"
      :placeholder="t('stacks.tagAddPlaceholder')"
      data-testid="stack-tag-input"
      @input="onInput"
      @keydown.enter.prevent="add"
      @blur="add"
    />
    <span v-else class="text-xs text-muted">{{ t('stacks.tagsFull', { max: STACK_MAX_TAGS }) }}</span>
    <datalist id="stack-tag-suggestions">
      <option v-for="tag in offered" :key="tag" :value="tag" />
    </datalist>
  </div>
</template>
