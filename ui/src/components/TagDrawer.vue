<script setup lang="ts">
/**
 * Details of one tag: the full description, aliases, other names and slot from the catalog, and the user's own
 * favourite mark, note and search words. The note and the search words are saved together with Save; the star
 * saves at once. `saved` hands the stored notes to the page, which updates its row.
 */
import { computed, onMounted, ref, shallowRef } from 'vue'
import AppIcon from './AppIcon.vue'
import StateBlock from './StateBlock.vue'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { tagsApi, type TagDetail, type TagFormatOptions, type TagNotes } from '@/api/tags'
import { copyText, useToasts } from '@/composables/useFeedback'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { formatTag } from '@/utils/tagFormat'
import { t } from '@/i18n'

const props = defineProps<{ name: string; format: TagFormatOptions }>()
const emit = defineEmits<{ close: []; saved: [notes: TagNotes] }>()

const toasts = useToasts()
const tag = shallowRef<TagDetail | null>(null)
const error = ref<string | null>(null)
const note = ref('')
const userAliases = ref('')
const saving = ref(false)

const dirty = computed(() => !!tag.value && (note.value !== tag.value.note || userAliases.value !== tag.value.userAliases))

async function load(): Promise<void> {
  error.value = null
  try {
    tag.value = await tagsApi.detail(props.name)
    note.value = tag.value.note
    userAliases.value = tag.value.userAliases
  } catch (err) {
    error.value = t('tags.detail.loadFailed', { error: (err as Error).message })
  }
}

async function store(body: { favorite?: boolean; note?: string; aliases?: string }): Promise<boolean> {
  if (!tag.value) return false
  saving.value = true
  try {
    const notes = await tagsApi.notes({ name: props.name, ...body })
    tag.value = { ...tag.value, favorite: notes.favorite, note: notes.note, userAliases: notes.aliases }
    emit('saved', notes)
    return true
  } catch (err) {
    toasts.error(t('common.saveFailed', { error: (err as Error).message }))
    return false
  } finally {
    saving.value = false
  }
}

async function save(): Promise<void> {
  if (!(await store({ note: note.value, aliases: userAliases.value })) || !tag.value) return
  // The server may tidy the search words: show what it stored.
  note.value = tag.value.note
  userAliases.value = tag.value.userAliases
  toasts.brief(t('common.saved'))
}

async function copyName(): Promise<void> {
  const text = formatTag(props.name, props.format)
  if (await copyText(text)) toasts.brief(t('tags.copiedOne', { text }))
  else toasts.error(t('common.copyFailed'))
}

const { sendTags } = useSendToWorkflow()
const sendName = () => sendTags(formatTag(props.name, props.format), props.name)

onMounted(load)
</script>

<template>
  <Sheet :open="true" @update:open="(open) => open || emit('close')">
    <SheetContent side="right" class="w-[min(var(--lm-inspector-width),100vw)]" aria-labelledby="tag-drawer-title" :aria-describedby="undefined" data-testid="tag-drawer">
      <header class="flex items-start gap-2 hairline-b border-border px-4 py-3">
        <div class="min-w-0 flex-1">
          <SheetTitle as-child class="font-mono text-lg wrap-anywhere">
            <h2 id="tag-drawer-title">{{ name }}</h2>
          </SheetTitle>
          <p v-if="tag" class="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
            <span class="lm-badge">{{ tag.category }}</span>
            <span :title="t('tags.postsHint', { count: tag.postCount.toLocaleString() })">{{ t('tags.posts', { count: tag.postCount.toLocaleString() }) }}</span>
          </p>
        </div>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon flex-none phone:min-h-touch phone:min-w-touch" :aria-label="t('common.close')" @click="emit('close')">
          <AppIcon name="close" :size="18" />
        </button>
      </header>

      <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto overscroll-contain px-4 py-3">
        <StateBlock v-if="error" kind="error" :message="error" compact @retry="load" />
        <StateBlock v-else-if="!tag" kind="loading" compact />
        <template v-else>
          <div class="flex flex-wrap gap-2">
            <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="tag-send-name" @click="sendName"><AppIcon name="send" :size="14" />{{ t('tags.send') }}</button>
            <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="tag-copy-name" @click="copyName"><AppIcon name="copy" :size="14" />{{ t('tags.detail.copyName') }}</button>
            <button
              type="button"
              class="lm-btn lm-btn--sm phone:min-h-touch"
              :class="tag.favorite ? 'text-accent' : ''"
              :aria-pressed="tag.favorite"
              :disabled="saving"
              data-testid="tag-drawer-favorite"
              @click="store({ favorite: !tag.favorite })"
            >
              <AppIcon name="star" :size="14" :filled="tag.favorite" />{{ t('tags.detail.favorite') }}
            </button>
          </div>

          <p class="text-sm whitespace-pre-line wrap-anywhere" data-testid="tag-description">{{ tag.description || tag.summary || t('tags.detail.noDescription') }}</p>

          <dl class="flex flex-col gap-2 text-sm">
            <div v-if="tag.aliases.length">
              <dt class="lm-overline">{{ t('tags.detail.aliases') }}</dt>
              <dd class="font-mono text-xs wrap-anywhere">{{ tag.aliases.join(', ') }}</dd>
            </div>
            <div v-if="tag.otherNames.length">
              <dt class="lm-overline">{{ t('tags.detail.otherNames') }}</dt>
              <dd class="wrap-anywhere">{{ tag.otherNames.join(', ') }}</dd>
            </div>
            <div v-if="tag.slotLabel">
              <dt class="lm-overline">{{ t('tags.detail.slot') }}</dt>
              <dd>{{ tag.slotLabel }}</dd>
            </div>
          </dl>

          <form class="flex flex-col gap-3" @submit.prevent="save">
            <div>
              <label class="lm-label" for="tag-note">{{ t('tags.detail.note') }}</label>
              <textarea id="tag-note" v-model="note" class="lm-textarea" data-testid="tag-note"></textarea>
            </div>
            <div>
              <label class="lm-label" for="tag-user-aliases">{{ t('tags.detail.userAliases') }}</label>
              <input id="tag-user-aliases" v-model="userAliases" class="lm-input" type="text" autocomplete="off" aria-describedby="tag-user-aliases-hint" data-testid="tag-user-aliases" />
              <p id="tag-user-aliases-hint" class="lm-hint">{{ t('tags.detail.userAliasesHint') }}</p>
            </div>
            <button type="submit" class="lm-btn lm-btn--primary self-start phone:min-h-touch" :disabled="!dirty || saving" data-testid="tag-save">{{ t('common.save') }}</button>
          </form>
        </template>
      </div>
    </SheetContent>
  </Sheet>
</template>
