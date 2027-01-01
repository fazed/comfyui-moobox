<script setup lang="ts">
/**
 * The tags of one field of a look as chips: each can be removed, and a small field adds tags on Enter or a comma. The
 * text of the look stays what it is, tags with commas between them. While a tag catalog is built (`suggest`) the field
 * suggests tags for what is typed, from the manager's tag search; without one, or after a failed answer, it is a plain
 * field with chips.
 */
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useTimeoutFn } from '@vueuse/core'
import AppIcon from '../AppIcon.vue'
import { TAG_MIN_POSTS_DEFAULT, TAG_SEARCH_DEBOUNCE_MS, tagsApi, type TagCategory, type TagFormatOptions } from '@/api/tags'
import { splitWords } from '@/utils/stacks'
import { formatTag } from '@/utils/tagFormat'
import { t } from '@/i18n'

const props = withDefaults(
  defineProps<{ id: string; label: string; hint?: string; value: string; max: number; suggest?: boolean; category?: TagCategory; group?: string; format?: TagFormatOptions }>(),
  { hint: '', suggest: false, category: 'general', group: '', format: () => ({ spaces: true, escape: true }) },
)
const emit = defineEmits<{ update: [value: string] }>()

/** How many suggestions the list shows. */
const SHOWN = 12

const text = ref('')
const input = ref<HTMLInputElement | null>(null)
const offered = ref<string[]>([])
/** The search answered with an error: this field stops asking. */
const failed = ref(false)
let asking: AbortController | null = null

const tags = computed(() => splitWords(props.value))
const has = (tag: string, list: readonly string[] = tags.value) => list.some((own) => own.toLowerCase() === tag.toLowerCase())
const shown = computed(() => offered.value.filter((tag) => !has(tag)))

function add(): void {
  stop()
  const next = splitWords(text.value).reduce((list, tag) => (has(tag, list) ? list : [...list, tag]), tags.value)
  text.value = ''
  offered.value = []
  const joined = next.join(', ')
  if (next.length !== tags.value.length && joined.length <= props.max) emit('update', joined)
}

async function remove(index: number): Promise<void> {
  emit('update', tags.value.filter((_, at) => at !== index).join(', '))
  await nextTick()
  input.value?.focus()
}

async function search(): Promise<void> {
  const q = text.value.trim()
  asking?.abort()
  if (!q) return void (offered.value = [])
  const own = (asking = new AbortController())
  try {
    const { items } = await tagsApi.search({ q, category: props.category, sort: 'relevance', favorites: false, min_posts: TAG_MIN_POSTS_DEFAULT, offset: 0, slot: props.group }, own.signal)
    if (asking === own) offered.value = items.slice(0, SHOWN).map((item) => formatTag(item.name, props.format))
  } catch {
    if (asking !== own) return
    // No catalog after all, or the manager is gone: the field goes on without suggestions.
    failed.value = true
    offered.value = []
  }
}
const { start, stop } = useTimeoutFn(() => void search(), TAG_SEARCH_DEBOUNCE_MS, { immediate: false })

function onInput(event: Event): void {
  // A comma ends a tag; a suggestion picked from the list (the browser reports a replacement) is added at once.
  if (text.value.includes(',') || (event as InputEvent).inputType === 'insertReplacementText') return add()
  if (props.suggest && !failed.value) start()
}

onBeforeUnmount(() => asking?.abort())
</script>

<template>
  <div class="flex min-w-0 flex-col" role="group" :aria-labelledby="`${id}-label`" :data-testid="id">
    <span :id="`${id}-label`" class="lm-label">{{ label }}</span>
    <div class="flex flex-wrap items-center gap-1">
      <span v-for="(tag, index) in tags" :key="`${index}-${tag}`" class="lm-chip max-w-full gap-0 pr-0 phone:min-h-[2rem]" data-testid="studio-look-chip">
        <span class="truncate">{{ tag }}</span>
        <button type="button" class="lm-icon-btn size-[1.375rem] flex-none rounded-pill phone:size-[2rem]" :aria-label="t('studio.look.tags.remove', { tag })" :title="t('studio.look.tags.remove', { tag })" @click="remove(index)">
          <AppIcon name="close" :size="12" />
        </button>
      </span>
      <input
        :id="`${id}-input`"
        ref="input"
        v-model="text"
        type="text"
        class="lm-input min-h-control-sm w-[11rem] max-w-full px-2 text-xs phone:min-h-touch"
        autocomplete="off"
        spellcheck="false"
        :list="`${id}-suggestions`"
        :aria-label="t('studio.look.tags.add', { field: label })"
        :aria-describedby="hint ? `${id}-hint` : undefined"
        :placeholder="t('studio.look.tags.placeholder')"
        :data-testid="`${id}-input`"
        @input="onInput"
        @keydown.enter.prevent="add"
        @blur="add"
      />
      <datalist :id="`${id}-suggestions`">
        <option v-for="tag in shown" :key="tag" :value="tag" />
      </datalist>
    </div>
    <p v-if="hint" :id="`${id}-hint`" class="lm-hint">{{ hint }}</p>
  </div>
</template>
