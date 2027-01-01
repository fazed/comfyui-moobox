<script setup lang="ts">
/**
 * The colour swatches of a character's body or of one outfit (utils/characterColours.ts). The tags decide which
 * swatches there are; a swatch shows the standard shade of its colour word until the user sets a colour of their own,
 * which then stays whatever the tags say. Setting a colour changes no tag.
 */
import AppIcon from './AppIcon.vue'
import type { Swatch } from '@/utils/characterColours'
import { t } from '@/i18n'

defineProps<{ id: string; label: string; swatches: Swatch[]; hint?: string }>()
const emit = defineEmits<{ update: [part: string, colour: string | null, typing: boolean] }>()

const picked = (event: Event) => (event.target as HTMLInputElement).value
</script>

<template>
  <div class="flex min-w-0 flex-col gap-2" role="group" :aria-labelledby="`${id}-label`" data-testid="character-palette">
    <span :id="`${id}-label`" class="lm-label mb-0">{{ label }}</span>
    <ul class="flex flex-wrap gap-2">
      <li v-for="swatch in swatches" :key="swatch.part" class="flex items-center gap-2 rounded-md bg-sunken py-1 pr-2 pl-1 hairline border-border" data-testid="character-swatch">
        <label class="relative block size-8 flex-none cursor-pointer overflow-hidden rounded-sm hairline border-border-strong phone:size-touch" :title="t('characters.colours.pick', { part: swatch.part })">
          <span class="sr-only">{{ t('characters.colours.pick', { part: swatch.part }) }}</span>
          <span v-if="swatch.colour" class="block size-full" :style="{ backgroundColor: swatch.colour }" aria-hidden="true"></span>
          <span v-else class="grid size-full place-items-center text-muted" aria-hidden="true"><AppIcon name="plus" :size="14" /></span>
          <input
            type="color"
            class="absolute inset-0 size-full cursor-pointer opacity-0"
            :value="swatch.colour || '#808080'"
            :data-testid="`character-swatch-${swatch.part}`"
            @input="emit('update', swatch.part, picked($event), true)"
            @change="emit('update', swatch.part, picked($event), false)"
          />
        </label>
        <span class="flex min-w-0 flex-col text-xs leading-tight">
          <span class="truncate font-medium">{{ swatch.part }}</span>
          <span class="truncate text-muted tabular-nums">{{ swatch.colour ? (swatch.set ? swatch.colour : t('characters.colours.fromWord', { word: swatch.word })) : t('characters.colours.unset') }}</span>
        </span>
        <button
          v-if="swatch.set"
          type="button"
          class="lm-btn lm-btn--ghost lm-btn--sm -mr-1 px-1 phone:min-h-touch"
          :aria-label="t('characters.colours.forget', { part: swatch.part })"
          :title="t('characters.colours.forget', { part: swatch.part })"
          @click="emit('update', swatch.part, null, false)"
        >
          <AppIcon name="close" :size="12" />
        </button>
      </li>
    </ul>
    <p v-if="hint" class="lm-hint">{{ hint }}</p>
  </div>
</template>
