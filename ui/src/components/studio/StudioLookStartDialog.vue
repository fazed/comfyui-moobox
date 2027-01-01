<script setup lang="ts">
/**
 * Start the look from something that exists: a character of the library in one of its outfits, or a prompt, an image
 * or a recipe, which the manager divides over face, body and outfit (`characters/draft`) as it does for a new
 * character. The dialog only answers the look (`use`); the Look step asks before it replaces what is there.
 * `loras` are the files ComfyUI lists, to name the LoRAs of a character by.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useTimeoutFn } from '@vueuse/core'
import CharacterImagePicker from '../CharacterImagePicker.vue'
import ModalShell from '../ModalShell.vue'
import TagTextarea from '../TagTextarea.vue'
import { charactersApi, type Character, type CharacterDraftResult, type CharacterSummary } from '@/api/characters'
import { recipesApi } from '@/api/recipes'
import type { RecipeItem } from '@/api/types'
import { recipeTitle } from '@/composables/useRecipeActions'
import { checkImages } from '@/utils/characters'
import { blankLook, lookOfCharacter, type StudioLook } from '@/utils/studio'
import { t } from '@/i18n'

const props = withDefaults(defineProps<{ loras?: string[] }>(), { loras: () => [] })
const emit = defineEmits<{ close: []; use: [look: StudioLook, catalog: boolean] }>()

const SOURCES = ['character', 'prompt', 'image', 'recipe'] as const
/** Limit of the manager for a pasted prompt. */
const MAX_PROMPT = 50_000

const source = ref<(typeof SOURCES)[number]>('character')
const busy = ref(false)
const error = ref<string | null>(null)

// --- An existing character ---------------------------------------------------

const characters = ref<CharacterSummary[] | null>(null)
const characterId = ref('')
const character = ref<Character | null>(null)
const outfit = ref('')
let opening = 0

async function loadCharacters(): Promise<void> {
  try {
    characters.value = [...(await charactersApi.list()).characters].sort((a, b) => a.name.localeCompare(b.name))
  } catch (err) {
    error.value = t('studio.look.start.charactersFailed', { error: (err as Error).message })
  }
}

watch(characterId, async (id) => {
  const ticket = ++opening
  character.value = null
  error.value = null
  if (!id) return
  try {
    const answer = await charactersApi.get(id)
    if (ticket !== opening) return
    character.value = answer
    outfit.value = answer.outfits.some((entry) => entry.id === answer.default_outfit) ? answer.default_outfit : (answer.outfits[0]?.id ?? '')
  } catch (err) {
    if (ticket === opening) error.value = t('studio.look.start.charactersFailed', { error: (err as Error).message })
  }
})

// --- A prompt, an image or a recipe ------------------------------------------

const prompt = ref('')
const query = ref('')
const recipes = ref<RecipeItem[] | null>(null)
let search = 0

async function findRecipes(): Promise<void> {
  const ticket = ++search
  try {
    const { items } = await recipesApi.list({ page: 1, pageSize: 20, search: query.value })
    if (ticket !== search) return
    recipes.value = items
    error.value = null
  } catch (err) {
    if (ticket === search) error.value = t('characters.create.recipeFailed', { error: (err as Error).message })
  }
}
const { start: findLater } = useTimeoutFn(() => void findRecipes(), 300, { immediate: false })
watch(query, () => findLater())

watch(source, (value) => {
  error.value = null
  if (value === 'recipe' && !recipes.value) void findRecipes()
})

/** The look a divided prompt gives: its sections, and an outfit only when it names clothes. */
function lookOfDraft({ draft }: CharacterDraftResult): StudioLook {
  const blank = blankLook()
  return { ...blank, face: draft.face, body: draft.body, description: draft.description, negative: draft.negative, outfit: { ...blank.outfit!, tags: draft.outfit } }
}

async function divide(from: Parameters<typeof charactersApi.draft>[0] | File): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    const answer = await (from instanceof File ? charactersApi.draftImage(from) : charactersApi.draft(from))
    if (!answer.found) error.value = t('studio.look.start.noPrompt')
    else emit('use', lookOfDraft(answer), answer.catalog)
  } catch (err) {
    error.value = t(from instanceof File ? 'characters.create.imageFailed' : 'characters.create.draftFailed', { error: (err as Error).message })
  } finally {
    busy.value = false
  }
}

function onImage(file: File): void {
  const { files, errors } = checkImages([file])
  if (files.length) void divide(files[0])
  else error.value = errors[0]
}

const ready = computed(() => (source.value === 'character' ? !!character.value : source.value === 'prompt' ? !!prompt.value.trim() : false))

function onSubmit(): void {
  if (source.value === 'character' && character.value) emit('use', lookOfCharacter(character.value, outfit.value, props.loras), true)
  else if (source.value === 'prompt' && prompt.value.trim()) void divide({ text: prompt.value })
}

onMounted(loadCharacters)
</script>

<template>
  <ModalShell :title="t('studio.look.start.title')" title-id="studio-look-start-title" :busy="busy" @close="emit('close')">
    <form class="flex min-h-0 flex-1 flex-col" novalidate data-testid="studio-look-start" @submit.prevent="onSubmit">
      <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-4">
        <fieldset class="flex flex-col">
          <legend class="lm-label">{{ t('studio.look.start.from') }}</legend>
          <div class="lm-seg">
            <label v-for="option in SOURCES" :key="option">
              <input v-model="source" type="radio" class="peer sr-only" name="studio-look-source" :value="option" :disabled="busy" :data-testid="`studio-look-start-${option}`" />
              <span class="lm-seg__opt phone:min-h-touch">{{ t(`studio.look.start.${option}`) }}</span>
            </label>
          </div>
        </fieldset>

        <template v-if="source === 'character'">
          <p v-if="characters && !characters.length" class="lm-hint" role="status">{{ t('studio.look.start.noCharacters') }}</p>
          <template v-else-if="characters">
            <div class="flex flex-col">
              <label class="lm-label" for="studio-look-start-character">{{ t('studio.look.start.character') }}</label>
              <select id="studio-look-start-character" v-model="characterId" class="lm-select phone:min-h-touch" data-testid="studio-look-start-pick">
                <option value="">{{ t('studio.look.start.choose') }}</option>
                <option v-for="entry in characters" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
              </select>
            </div>
            <div v-if="character" class="flex flex-col">
              <label class="lm-label" for="studio-look-start-outfit">{{ t('studio.look.start.outfit') }}</label>
              <select id="studio-look-start-outfit" v-model="outfit" class="lm-select phone:min-h-touch" data-testid="studio-look-start-outfit">
                <option value="">{{ t('studio.look.outfit.none') }}</option>
                <option v-for="entry in character.outfits" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
              </select>
            </div>
          </template>
          <p v-else-if="!error" class="lm-hint" role="status">{{ t('common.loading') }}</p>
        </template>

        <div v-if="source === 'prompt'" class="flex flex-col">
          <label class="lm-label" for="studio-look-start-prompt">{{ t('characters.create.promptLabel') }}</label>
          <TagTextarea id="studio-look-start-prompt" v-model="prompt" :rows="8" :maxlength="MAX_PROMPT" :placeholder="t('characters.create.promptPlaceholder')" data-testid="studio-look-start-text" @leave="emit('close')" />
        </div>

        <CharacterImagePicker v-if="source === 'image'" :busy="busy" @pick="onImage" />

        <div v-if="source === 'recipe'" class="flex min-h-0 flex-col gap-2">
          <div>
            <label class="lm-label" for="studio-look-start-search">{{ t('characters.create.recipeSearch') }}</label>
            <input id="studio-look-start-search" v-model="query" type="text" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" @keydown.enter.prevent="findRecipes" />
          </div>
          <p v-if="recipes && !recipes.length" class="lm-hint" role="status">{{ t('characters.create.recipeNone') }}</p>
          <ul v-else-if="recipes" class="flex max-h-[18rem] flex-col gap-1 overflow-y-auto" :aria-label="t('characters.create.recipe')" data-testid="studio-look-start-recipes">
            <li v-for="item in recipes" :key="item.id">
              <button type="button" class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center px-3 py-1 text-left text-sm -outline-offset-2 phone:min-h-touch" :disabled="busy" @click="divide({ recipe_id: item.id })">
                <span class="truncate">{{ recipeTitle(item) }}</span>
              </button>
            </li>
          </ul>
          <p v-else-if="!error" class="lm-hint" role="status">{{ t('common.loading') }}</p>
        </div>

        <p class="lm-hint">{{ t(source === 'character' ? 'studio.look.start.characterHint' : 'studio.look.start.draftHint') }}</p>
        <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
        <button v-if="source === 'character' || source === 'prompt'" type="submit" class="lm-btn lm-btn--primary" :disabled="busy || !ready" data-testid="studio-look-start-use">
          {{ t(source === 'prompt' ? 'characters.create.divide' : 'studio.look.start.use') }}
        </button>
      </div>
    </form>
  </ModalShell>
</template>
