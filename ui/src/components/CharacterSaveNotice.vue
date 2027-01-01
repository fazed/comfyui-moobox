<script setup lang="ts">
/** Above the editor: text that was changed elsewhere while it was edited here (pick one), and a failed save (try again). */
import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import type { CharactersState } from '@/composables/useCharacters'
import { fieldLabel } from '@/utils/characters'
import { t } from '@/i18n'

const props = defineProps<{ state: CharactersState }>()

const fields = computed(() => {
  const character = props.state.current.value
  return character ? props.state.conflicts.value.map((key) => fieldLabel(character, key)).join(', ') : ''
})
const box = 'flex flex-wrap items-center gap-2 rounded-md bg-sunken px-3 py-2 text-sm'
</script>

<template>
  <div v-if="fields" :class="box" role="alert" data-testid="character-conflict">
    <AppIcon name="alert" :size="16" class="flex-none text-warning" />
    <p class="min-w-[12rem] flex-1">{{ t('characters.conflict', { fields }) }}</p>
    <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="character-conflict-mine" @click="state.resolve('mine')">{{ t('characters.conflictMine') }}</button>
    <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="character-conflict-stored" @click="state.resolve('stored')">{{ t('characters.conflictStored') }}</button>
  </div>
  <div v-if="state.saveError.value" :class="box" role="alert" data-testid="character-save-error">
    <AppIcon name="alert" :size="16" class="flex-none text-danger" />
    <p class="min-w-[12rem] flex-1">{{ t('characters.saveFailedKept', { error: state.saveError.value }) }}</p>
    <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="state.saving.value" data-testid="character-save-again" @click="state.flush()">{{ t('characters.saveAgain') }}</button>
  </div>
</template>
