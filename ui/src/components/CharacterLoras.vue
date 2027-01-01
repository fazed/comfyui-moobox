<script setup lang="ts">
/** The LoRAs of a character: the rows of a preset stack (StackEntryList.vue), the same search, and Copy from Preset Stack. */
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import CharacterStackDialog from './CharacterStackDialog.vue'
import SearchCombobox from './SearchCombobox.vue'
import StackEntryList from './StackEntryList.vue'
import type { Character } from '@/api/characters'
import { stacksApi, type StackSummary } from '@/api/stacks'
import type { CharactersState } from '@/composables/useCharacters'
import { useToasts } from '@/composables/useFeedback'
import { missingEntries } from '@/utils/characters'
import { STACK_MAX_ENTRIES } from '@/utils/stacks'
import type { SuggestOption } from '@/utils/suggest'
import { t } from '@/i18n'

const props = defineProps<{ character: Character; state: CharactersState }>()

const toasts = useToasts()
const query = ref('')
const copying = ref(false)
const full = computed(() => props.character.loras.length >= STACK_MAX_ENTRIES)

function onAdd(option: SuggestOption): void {
  query.value = ''
  if ((option.kind === 'item' || option.kind === 'recent') && !full.value) void props.state.addLoras([option.item.key])
}

async function copyFrom(stack: StackSummary): Promise<void> {
  copying.value = false
  const { id } = props.character
  try {
    const { entries } = await stacksApi.get(stack.id)
    // Another character was opened meanwhile: the LoRAs are not for that one.
    if (props.character.id !== id) return
    const added = missingEntries(props.character.loras, entries)
    if (added.length) await props.state.addEntries(added)
    toasts.brief(added.length ? t('characters.loras.copied', { count: added.length, name: stack.name }) : t('characters.loras.nothingNew', { name: stack.name }))
  } catch (err) {
    toasts.error(t('characters.loras.copyFailed', { error: (err as Error).message }))
  }
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-2" aria-labelledby="character-loras-title" data-testid="character-loras">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="character-loras-title" class="lm-overline">{{ t('characters.loras') }}</h3>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="full" data-testid="character-copy-stack" @click="copying = true"><AppIcon name="stack" :size="14" />{{ t('characters.loras.copyStack') }}</button>
    </div>
    <SearchCombobox id="character-add-lora" v-model="query" scope="loras" :label="t('stacks.addLabel')" :placeholder="t('stacks.addPlaceholder')" :max-tags="0" @choose="onAdd" />
    <p v-if="full" class="lm-hint">{{ t('characters.loras.full', { max: STACK_MAX_ENTRIES }) }}</p>
    <p v-if="!character.loras.length" class="lm-hint">{{ t('characters.loras.none') }}</p>
    <StackEntryList v-else :entries="character.loras" :editor="state.entryEditor" :label="t('characters.loras.of', { name: character.name })" add-id="character-add-lora" />
    <CharacterStackDialog v-if="copying" @close="copying = false" @pick="copyFrom" />
  </section>
</template>
