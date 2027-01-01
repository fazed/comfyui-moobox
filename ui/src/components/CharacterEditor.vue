<script setup lang="ts">
/**
 * The editor of the open character (CharactersPage.vue keys it by the character id): header, sends, images, text
 * fields, outfits and LoRAs, with the text it gives in a bar at the bottom. Images can be dropped and pasted anywhere on
 * it; they get the chosen outfit. Sending and copying save first, since the manager builds the text and the syntax.
 */
import { computed, ref, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import CharacterBase from './CharacterBase.vue'
import CharacterBuild from './CharacterBuild.vue'
import CharacterExportDialog from './CharacterExportDialog.vue'
import CharacterImages from './CharacterImages.vue'
import CharacterLoras from './CharacterLoras.vue'
import CharacterOutfits from './CharacterOutfits.vue'
import CharacterOutput from './CharacterOutput.vue'
import CharacterPalette from './CharacterPalette.vue'
import CharacterSaveNotice from './CharacterSaveNotice.vue'
import CharacterTextField from './CharacterTextField.vue'
import InputDialog from './InputDialog.vue'
import StackTagsEditor from './StackTagsEditor.vue'
import type { Character, CharacterText } from '@/api/characters'
import { useCharacterBuild } from '@/composables/useCharacterBuild'
import type { CharactersState } from '@/composables/useCharacters'
import { copyText, useToasts } from '@/composables/useFeedback'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { bodySwatches, withColour } from '@/utils/characterColours'
import { CHARACTER_MAX_NOTES, CHARACTER_MAX_TEXT, TAG_START } from '@/utils/characters'
import { rekaLayerOpen } from '@/utils/dismiss'
import { formatDateTime } from '@/utils/format'
import { nameError, stackTags } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{ character: Character; state: CharactersState }>()
defineEmits<{ back: []; delete: [] }>()

const toasts = useToasts()
const workflow = useSendToWorkflow()
const { saving, dirty } = props.state
const { catalog: build } = useCharacterBuild()

const renaming = ref(false)
const exporting = ref(false)
const dropping = ref(false)
const savedOnce = ref(false)
const outfit = ref(props.character.default_outfit || props.character.outfits[0]?.id || '')

const outfitName = computed(() => props.character.outfits.find((entry) => entry.id === outfit.value)?.name ?? '')
const text = computed(() => props.character.text[outfit.value])
const swatches = computed(() => bodySwatches(props.character.face, props.character.body, props.character.palette))
const knownTags = computed(() => stackTags(props.state.characters.value).map((entry) => entry.tag))
const status = computed(() => (saving.value ? t('characters.saving') : dirty.value ? t('characters.waiting') : savedOnce.value ? t('characters.saved') : ''))

watch(saving, (value) => (savedOnce.value ||= value))
// The chosen outfit can be removed elsewhere.
watch(
  () => props.character.outfits.some((entry) => entry.id === outfit.value),
  (present) => present || (outfit.value = ''),
)

const commit = () => void (dirty.value && props.state.flush())
const setColour = (part: string, colour: string | null, typing: boolean) => void props.state.edit({ palette: withColour(props.character.palette, part, colour) }, typing)

// --- Images: drop and paste ---------------------------------------------------

const addImages = (files: File[]) => void props.state.addImages(files, outfit.value)
const hasFiles = (event: DragEvent) => !!event.dataTransfer?.types.includes('Files')

function onDragOver(event: DragEvent): void {
  if (!hasFiles(event)) return
  event.preventDefault()
  dropping.value = true
}

function onDragLeave(event: DragEvent): void {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) dropping.value = false
}

function onDrop(event: DragEvent): void {
  if (!hasFiles(event)) return
  event.preventDefault()
  dropping.value = false
  addImages([...event.dataTransfer!.files])
}

useEventListener(document, 'paste', (event: ClipboardEvent) => {
  const files = [...(event.clipboardData?.files ?? [])].filter((file) => file.type.startsWith('image/'))
  // Text copied from a document can carry a picture of itself; in a text field the text is meant.
  const typing = (event.target as HTMLElement | null)?.closest?.('input, textarea') && event.clipboardData?.types.includes('text/plain')
  if (!files.length || typing || rekaLayerOpen()) return
  event.preventDefault()
  addImages(files)
})

// --- Sending and copying ------------------------------------------------------

async function copy(field: keyof CharacterText): Promise<void> {
  if (!(await props.state.allSaved())) return
  const value = text.value?.[field]
  if (!value) return
  if (await copyText(value)) toasts.brief(t('common.copied'))
  else toasts.error(t('common.copyFailed'))
}

async function sendTags(): Promise<void> {
  if (!(await props.state.allSaved())) return
  if (text.value?.tags) await workflow.sendTags(text.value.tags, props.character.name)
  else toasts.warning(t('characters.output.empty'))
}

async function sendLoras(): Promise<void> {
  if (await props.state.allSaved()) await workflow.sendCharacterLoras(props.character.id, props.character.name)
}

async function startExport(): Promise<void> {
  exporting.value = await props.state.allSaved()
}
</script>

<template>
  <section
    class="lm-panel relative flex min-w-0 flex-col gap-5 p-4 pb-0 phone:p-3 phone:pb-0"
    aria-labelledby="character-title"
    data-testid="character-editor"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <div v-if="dropping" class="pointer-events-none absolute inset-0 z-20 grid place-items-center rounded-lg border-2 border-dashed border-accent bg-overlay" aria-hidden="true">
      <span class="rounded-pill bg-elevated px-4 py-2 font-medium">{{ t('characters.images.drop') }}</span>
    </div>
    <header class="flex flex-col gap-1">
      <div class="flex flex-wrap items-center gap-2">
        <button type="button" class="lm-btn lm-btn--sm hidden tablet:inline-flex phone:mr-auto phone:min-h-touch" data-testid="character-back" @click="$emit('back')">
          <AppIcon name="chevronLeft" :size="14" />{{ t('characters.back') }}
        </button>
        <h2 id="character-title" class="min-w-0 flex-1 text-xl wrap-anywhere phone:order-last phone:basis-full">{{ character.name }}</h2>
        <span class="text-xs text-muted" role="status" aria-live="polite" data-testid="character-status">{{ status }}</span>
        <button
          type="button"
          class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch"
          :class="character.pinned ? 'text-accent' : ''"
          :aria-pressed="character.pinned"
          :aria-label="t('stacks.pin', { name: character.name })"
          data-testid="character-pin"
          @click="state.togglePin(character.id)"
        >
          <AppIcon name="star" :size="14" :filled="character.pinned" />{{ character.pinned ? t('stacks.pinnedShort') : t('stacks.pinShort') }}
        </button>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="character-rename" @click="renaming = true"><AppIcon name="pencil" :size="14" />{{ t('characters.rename') }}</button>
      </div>
      <p class="text-xs text-muted tabular-nums">{{ t('characters.edited', { date: formatDateTime(character.modified) }) }}</p>
      <StackTagsEditor class="mt-1" :tags="character.tags" :suggestions="knownTags" :label="t('characters.tags')" @update="state.edit({ tags: $event })" />
    </header>

    <CharacterSaveNotice :state="state" />

    <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="t('characters.send')">
      <button type="button" class="lm-btn lm-btn--primary" :title="t('characters.send.tagsHint')" data-testid="character-send-tags" @click="sendTags"><AppIcon name="send" :size="16" />{{ t('characters.send.tags') }}</button>
      <button type="button" class="lm-btn lm-btn--primary" :disabled="!character.loras.length" :title="t('characters.send.lorasHint')" data-testid="character-send-loras" @click="sendLoras">
        <AppIcon name="send" :size="16" />{{ t('characters.send.loras') }}
      </button>
      <button type="button" class="lm-btn" :disabled="!character.loras.length" data-testid="character-copy-syntax" @click="state.copySyntax()"><AppIcon name="copy" :size="16" />{{ t('stacks.copySyntax') }}</button>
      <RouterLink class="lm-btn" :to="{ name: 'studio', query: { character: character.id, ...(outfit ? { outfit } : {}) } }" :title="t('studio.drawSheetHint')" data-testid="character-studio">
        <AppIcon name="wand" :size="16" />{{ character.design ? t('studio.continueStudio') : t('studio.drawSheet') }}
      </RouterLink>
      <span class="flex-1" aria-hidden="true"></span>
      <button type="button" class="lm-btn lm-btn--ghost" data-testid="character-duplicate" @click="state.duplicate()"><AppIcon name="files" :size="16" />{{ t('characters.duplicate') }}</button>
      <button type="button" class="lm-btn lm-btn--ghost" data-testid="character-export" @click="startExport"><AppIcon name="download" :size="16" />{{ t('characters.export') }}</button>
      <button type="button" class="lm-btn lm-btn--ghost text-danger" data-testid="character-delete" @click="$emit('delete')"><AppIcon name="trash" :size="16" />{{ t('characters.delete') }}</button>
    </div>

    <CharacterImages :character="character" :state="state" @add="addImages" />

    <div class="grid grid-cols-2 gap-4 phone:grid-cols-1">
      <CharacterTextField
        v-for="field in (['face', 'body', 'figure_words'] as const)"
        :id="`character-${field}`"
        :key="field"
        :label="t(`characters.field.${field}`)"
        :hint="t(`characters.field.${field}.hint`)"
        :value="character[field]"
        :max="CHARACTER_MAX_TEXT"
        :tags="field !== 'figure_words'"
        :slot-filter="TAG_START[field as 'face' | 'body']"
        @input="state.edit({ [field]: $event }, true)"
        @commit="commit"
      />
    </div>

    <CharacterPalette id="character-colours" :label="t('characters.colours.body')" :swatches="swatches" :hint="t('characters.colours.hint')" @update="setColour" />

    <template v-if="build">
      <CharacterBuild :character="character" :state="state" :build="build" :outfit="outfit" />
      <CharacterBase :character="character" :state="state" :build="build" />
    </template>

    <CharacterOutfits v-model:outfit="outfit" :character="character" :state="state" @commit="commit" />

    <div class="flex flex-col gap-4">
      <CharacterTextField
        v-for="field in (['description', 'negative', 'notes'] as const)"
        :id="`character-${field}`"
        :key="field"
        :label="t(`characters.field.${field}`)"
        :hint="t(`characters.field.${field}.hint`)"
        :value="character[field]"
        :rows="field === 'negative' ? 2 : 3"
        :tags="field === 'negative'"
        :max="field === 'notes' ? CHARACTER_MAX_NOTES : CHARACTER_MAX_TEXT"
        @input="state.edit({ [field]: $event }, true)"
        @commit="commit"
      />
    </div>

    <CharacterLoras :character="character" :state="state" />

    <CharacterOutput class="sticky bottom-0 z-10 -mx-4 mt-auto rounded-b-md px-4 py-3 phone:-mx-3 phone:px-3" :text="text" :outfit="outfitName" :pending="dirty || saving" @copy="copy" />

    <InputDialog
      v-if="renaming"
      :title="t('characters.renameTitle')"
      :label="t('characters.nameLabel')"
      :initial="character.name"
      :confirm-label="t('characters.rename')"
      :validate="nameError"
      :submit="state.rename"
      @close="renaming = false"
    />
    <CharacterExportDialog v-if="exporting" :character="character" @close="exporting = false" />
  </section>
</template>
