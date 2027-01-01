<script setup lang="ts">
/**
 * The outfits of a character as tabs, after a tab for the character without one. The chosen outfit belongs to the page
 * (`v-model:outfit`, '' = none): the text bar, the sends and new images use it too.
 */
import { nextTick, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import CharacterPalette from './CharacterPalette.vue'
import CharacterTextField from './CharacterTextField.vue'
import InputDialog from './InputDialog.vue'
import type { Character, CharacterOutfit, NewOutfit } from '@/api/characters'
import type { CharactersState } from '@/composables/useCharacters'
import { useConfirm } from '@/composables/useFeedback'
import { outfitSwatches, withColour } from '@/utils/characterColours'
import { CHARACTER_MAX_OUTFITS, CHARACTER_MAX_TEXT, TAG_START } from '@/utils/characters'
import { rovingIndex } from '@/utils/settingsTabs'
import { nameError } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{ character: Character; state: CharactersState }>()
const emit = defineEmits<{ commit: [] }>()
const chosen = defineModel<string>('outfit', { required: true })

const { confirm } = useConfirm()
const dialog = ref<'add' | 'rename' | null>(null)

const tabId = (id: string) => `character-outfit-tab-${id || 'none'}`
const ids = () => ['', ...props.character.outfits.map((outfit) => outfit.id)]
const current = () => props.character.outfits.find((outfit) => outfit.id === chosen.value)

async function focusTab(id: string): Promise<void> {
  await nextTick()
  const tab = document.getElementById(tabId(id))
  tab?.focus()
  tab?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
}

function onKey(event: KeyboardEvent): void {
  const list = ids()
  const next = rovingIndex(event.key, list.indexOf(chosen.value), list.length)
  if (next === null) return
  event.preventDefault()
  chosen.value = list[next]
  void focusTab(list[next])
}

/** Adds an outfit and opens it; null = done, else the message for the dialog. */
async function add(outfit: NewOutfit): Promise<string | null> {
  const id = await props.state.addOutfit(outfit)
  if (!id) return t('characters.saveFirst')
  chosen.value = id
  void focusTab(id)
  return null
}

const create = (name: string) => add({ name: name.trim(), tags: '', description: '' })

async function rename(name: string): Promise<string | null> {
  await props.state.editOutfit(chosen.value, 'name', name.trim())
  return null
}

function duplicate(outfit: CharacterOutfit): void {
  void add({ name: t('characters.outfit.copyName', { name: outfit.name }).slice(0, 100), tags: outfit.tags, description: outfit.description, palette: outfit.palette })
}

const setColour = (outfit: CharacterOutfit, part: string, colour: string | null, typing: boolean) => void props.state.editOutfitPalette(outfit.id, withColour(outfit.palette, part, colour), typing)

async function remove(outfit: CharacterOutfit): Promise<void> {
  const ok = await confirm({ title: t('characters.outfit.deleteTitle', { name: outfit.name }), message: t('characters.outfit.deleteMessage'), confirmLabel: t('characters.outfit.delete'), danger: true })
  if (!ok) return
  const at = ids().indexOf(outfit.id)
  if (!(await props.state.removeOutfit(outfit.id))) return
  const next = ids()[Math.min(at, ids().length - 1)]
  chosen.value = next
  void focusTab(next)
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-3" aria-labelledby="character-outfits-title" data-testid="character-outfits">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="character-outfits-title" class="lm-overline">{{ t('characters.outfits') }}</h3>
      <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="character.outfits.length >= CHARACTER_MAX_OUTFITS" data-testid="character-outfit-add" @click="dialog = 'add'">
        <AppIcon name="plus" :size="14" />{{ t('characters.outfit.add') }}
      </button>
    </div>
    <p v-if="character.outfits.length >= CHARACTER_MAX_OUTFITS" class="lm-hint">{{ t('characters.outfit.full', { max: CHARACTER_MAX_OUTFITS }) }}</p>
    <div role="tablist" :aria-label="t('characters.outfits')" class="flex overflow-x-auto overflow-y-hidden hairline-b border-border" @keydown="onKey">
      <button
        v-for="id in ids()"
        :id="tabId(id)"
        :key="id"
        type="button"
        role="tab"
        class="flex max-w-[14rem] flex-none cursor-pointer items-center gap-1 border-b-2 px-3 py-2 text-sm whitespace-nowrap -outline-offset-2 phone:min-h-touch"
        :class="id === chosen ? 'border-accent font-medium text-fg' : 'border-transparent text-muted hover:text-fg'"
        :aria-selected="id === chosen"
        aria-controls="character-outfit-panel"
        :tabindex="id === chosen ? 0 : -1"
        data-testid="character-outfit-tab"
        @click="chosen = id"
      >
        <span class="truncate">{{ character.outfits.find((outfit) => outfit.id === id)?.name ?? t('characters.outfit.none') }}</span>
        <template v-if="id === character.default_outfit && id"><AppIcon name="check" :size="12" class="flex-none" /><span class="sr-only">({{ t('characters.outfit.isDefault') }})</span></template>
      </button>
    </div>
    <div id="character-outfit-panel" role="tabpanel" :aria-labelledby="tabId(chosen)" class="flex flex-col gap-3">
      <p v-if="!current()" class="text-sm text-muted">{{ t('characters.outfit.noneHint') }}</p>
      <template v-for="outfit in character.outfits" :key="outfit.id">
        <template v-if="outfit.id === chosen">
          <CharacterTextField
            id="character-outfit-tags"
            :label="t('characters.outfit.tags')"
            :value="outfit.tags"
            :max="CHARACTER_MAX_TEXT"
            tags
            :slot-filter="TAG_START.outfit"
            @input="state.editOutfit(outfit.id, 'tags', $event, true)"
            @commit="emit('commit')"
          />
          <CharacterPalette
            v-if="outfitSwatches(outfit.tags, outfit.palette).length"
            id="character-outfit-colours"
            :label="t('characters.colours.outfit')"
            :swatches="outfitSwatches(outfit.tags, outfit.palette)"
            @update="(part, colour, typing) => setColour(outfit, part, colour, typing)"
          />
          <CharacterTextField
            id="character-outfit-description"
            :label="t('characters.outfit.description')"
            :hint="t('characters.outfit.description.hint')"
            :value="outfit.description"
            :max="CHARACTER_MAX_TEXT"
            :rows="2"
            @input="state.editOutfit(outfit.id, 'description', $event, true)"
            @commit="emit('commit')"
          />
          <div class="flex flex-wrap items-center gap-2">
            <label class="lm-check mr-auto text-sm phone:min-h-touch">
              <input
                type="checkbox"
                role="switch"
                class="lm-switch"
                :checked="outfit.id === character.default_outfit"
                :aria-checked="outfit.id === character.default_outfit"
                data-testid="character-outfit-default"
                @change="state.edit({ default_outfit: ($event.target as HTMLInputElement).checked ? outfit.id : '' })"
              />
              {{ t('characters.outfit.default') }}
            </label>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="character-outfit-rename" @click="dialog = 'rename'"><AppIcon name="pencil" :size="14" />{{ t('characters.outfit.rename') }}</button>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" :disabled="character.outfits.length >= CHARACTER_MAX_OUTFITS" data-testid="character-outfit-duplicate" @click="duplicate(outfit)">
              <AppIcon name="files" :size="14" />{{ t('characters.outfit.duplicate') }}
            </button>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm text-danger phone:min-h-touch" data-testid="character-outfit-delete" @click="remove(outfit)"><AppIcon name="trash" :size="14" />{{ t('characters.outfit.delete') }}</button>
          </div>
        </template>
      </template>
    </div>

    <InputDialog
      v-if="dialog"
      :title="t(dialog === 'add' ? 'characters.outfit.addTitle' : 'characters.outfit.renameTitle')"
      :label="t('characters.outfit.name')"
      :initial="dialog === 'rename' ? current()?.name : ''"
      :confirm-label="t(dialog === 'add' ? 'characters.outfit.create' : 'characters.outfit.rename')"
      :validate="nameError"
      :submit="dialog === 'add' ? create : rename"
      @close="dialog = null"
    />
  </section>
</template>
