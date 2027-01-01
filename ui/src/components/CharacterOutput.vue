<script setup lang="ts">
/**
 * The text a character gives with the chosen outfit (built by the manager), kept in view at the bottom of the editor.
 * It shows two lines of tags until it is opened; then the description and the negative text show too.
 * The page saves before it copies, so the copy always has the last edit (`copy` asks for the field to copy).
 */
import { ref } from 'vue'
import AppIcon from './AppIcon.vue'
import type { CharacterText } from '@/api/characters'
import { t } from '@/i18n'

defineProps<{ text: CharacterText | undefined; outfit: string; pending: boolean }>()
const emit = defineEmits<{ copy: [field: 'tags' | 'description' | 'negative'] }>()

const expanded = ref(false)
</script>

<template>
  <section class="flex flex-col gap-1 hairline-t border-border bg-surface" aria-labelledby="character-output-title" data-testid="character-output">
    <div class="flex items-center gap-2">
      <AppIcon name="text" :size="14" class="flex-none text-muted" />
      <h3 id="character-output-title" class="min-w-0 flex-1 truncate text-sm font-medium">
        {{ t('characters.output.title') }} <span class="font-regular text-muted">{{ outfit ? t('characters.output.with', { outfit }) : t('characters.output.without') }}</span>
      </h3>
      <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm flex-none phone:min-h-touch" :aria-expanded="expanded" aria-controls="character-output-text" data-testid="character-output-more" @click="expanded = !expanded">
        {{ expanded ? t('characters.output.less') : t('characters.output.more') }}
      </button>
      <button type="button" class="lm-btn lm-btn--sm flex-none phone:min-h-touch" :disabled="!text?.tags && !pending" data-testid="character-output-copy" @click="emit('copy', 'tags')">
        <AppIcon name="copy" :size="14" />{{ t('characters.output.copy') }}
      </button>
    </div>
    <div id="character-output-text" :class="expanded ? 'flex max-h-[40vh] flex-col gap-2 overflow-y-auto' : ''" :aria-busy="pending || undefined">
      <p class="text-sm wrap-anywhere" :class="[text?.tags ? '' : 'text-muted', expanded ? '' : 'line-clamp-2']" data-testid="character-output-tags">{{ text?.tags || t('characters.output.empty') }}</p>
      <template v-if="expanded && text">
        <div v-for="field in (['description', 'negative'] as const).filter((name) => text![name])" :key="field" class="flex items-start gap-2 hairline-t border-border pt-2">
          <p class="min-w-0 flex-1 text-sm whitespace-pre-line wrap-anywhere"><span class="block text-xs text-muted">{{ t(`characters.field.${field}`) }}</span>{{ text[field] }}</p>
          <button
            type="button"
            class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch"
            :aria-label="t(field === 'description' ? 'characters.output.copyDescription' : 'characters.output.copyNegative')"
            :title="t(field === 'description' ? 'characters.output.copyDescription' : 'characters.output.copyNegative')"
            @click="emit('copy', field)"
          >
            <AppIcon name="copy" :size="14" />
          </button>
        </div>
      </template>
    </div>
  </section>
</template>
