<script setup lang="ts">
/**
 * New character: empty, or from a pasted prompt, an image, a recipe or a LoRA. All but the first are divided by the
 * manager (`characters/draft`) and shown for review first: name, tags per section (CharacterDraftTags.vue), description,
 * negative and LoRAs. Nothing is stored before Create. With `recipe` or `lora` the dialog starts at the review of it.
 * The image, or the preview picture of the LoRA, is added after Create; when that fails the character stays.
 */
import { computed, nextTick, onMounted, ref, shallowRef, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { useObjectUrl, useTimeoutFn } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import CharacterDraftTags from './CharacterDraftTags.vue'
import CharacterImagePicker from './CharacterImagePicker.vue'
import LazyMedia from './LazyMedia.vue'
import ModalShell from './ModalShell.vue'
import TagPickerButton from './TagPickerButton.vue'
import TagTextarea from './TagTextarea.vue'
import { charactersApi, type Character, type CharacterDraftAnswer } from '@/api/characters'
import { requestBlob } from '@/api/http'
import { recipesApi } from '@/api/recipes'
import { errorCode } from '@/api/stacks'
import type { ModelItem, RecipeItem } from '@/api/types'
import { useAppSettings } from '@/composables/useAppSettings'
import { useToasts } from '@/composables/useFeedback'
import { recipeTitle } from '@/composables/useRecipeActions'
import { withMountPrefix } from '@/utils/basePath'
import { CHARACTER_MAX_NAME, CHARACTER_MAX_TEXT, checkImages, draftTags, sectionText, type DraftTag } from '@/utils/characters'
import { isVideoUrl } from '@/utils/format'
import { isBlurred } from '@/utils/mature'
import { entryLabel, nameError, storedEntry } from '@/utils/stacks'
import { t } from '@/i18n'

const props = defineProps<{ recipe?: RecipeItem; lora?: ModelItem }>()
const emit = defineEmits<{ close: []; created: [character: Character] }>()

const SOURCES = ['empty', 'prompt', 'image', 'recipe'] as const
/** Limit of the manager for a pasted prompt. */
const MAX_PROMPT = 50_000
const source = ref<(typeof SOURCES)[number]>(props.recipe ? 'recipe' : 'empty')
const name = ref('')
const touched = ref(false)
const prompt = ref('')
const busy = ref(false)
const error = ref<string | null>(null)

const draft = ref<CharacterDraftAnswer | null>(null)
const catalog = ref(true)
const found = ref(true)
const tags = ref<DraftTag[]>([])
const description = ref('')
const negative = ref('')
const nameField = ref<HTMLInputElement | null>(null)

const invalidName = computed(() => nameError(name.value))
const title = computed(() => {
  const from = props.recipe ? recipeTitle(props.recipe) : props.lora && (props.lora.model_name || props.lora.file_name)
  return from ? t('characters.create.titleFrom', { name: from }) : t('characters.create.title')
})

// --- The picture that is added after Create ------------------------------------

const toasts = useToasts()
const { settings } = useAppSettings()
const image = shallowRef<File>()
const imageUrl = useObjectUrl(image)
/** The preview of the LoRA, unless it is a video or a GIF: a character takes neither. */
const preview = computed(() => {
  const url = props.lora?.preview_url ?? ''
  return isVideoUrl(url) || /\.gif(?=[?#&]|$)/i.test(url) ? '' : url
})
const pictureUrl = computed(() => imageUrl.value || (preview.value && withMountPrefix(preview.value)))
const level = computed(() => props.lora?.preview_nsfw_level ?? 0)
const blurred = computed(() => isBlurred(level.value, !!settings.value?.blur_mature_content || settings.value?.show_only_sfw === true))

/** Adds the picture to the new character; the character as it is then. */
async function addPicture(character: Character): Promise<Character> {
  let added = character
  try {
    const file = image.value ?? new File([(await requestBlob(preview.value.replace(/^\/api\/lm\//, ''), { method: 'GET' })).blob], props.lora!.file_name)
    const answer = await charactersApi.addImage(character.id, character.revision, file)
    if (answer.errors.length) throw new Error(answer.errors.join('\n'))
    added = answer.character
  } catch (err) {
    toasts.warning(t('characters.create.pictureFailed', { name: character.name, error: (err as Error).message }))
    return character
  }
  if (!level.value) return added
  try {
    return await charactersApi.update(added.id, { revision: added.revision, images: added.images.map(({ id, role, outfit }) => ({ id, role, outfit, nsfw_level: level.value })) })
  } catch (err) {
    toasts.warning(t('characters.create.ratingFailed', { name: character.name, error: (err as Error).message }))
    return added
  }
}

// --- Recipe search -----------------------------------------------------------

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

// --- Divide and create -------------------------------------------------------

async function divide(from: Parameters<typeof charactersApi.draft>[0] | File): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    const answer = await (from instanceof File ? charactersApi.draftImage(from) : charactersApi.draft(from))
    image.value = from instanceof File ? from : undefined
    draft.value = answer.draft
    catalog.value = answer.catalog
    found.value = answer.found
    tags.value = draftTags(answer.draft)
    name.value = answer.draft.name || name.value
    description.value = answer.draft.description
    negative.value = answer.draft.negative
  } catch (err) {
    const failed = from instanceof File ? 'characters.create.imageFailed' : 'file_path' in from ? 'characters.create.loraFailed' : 'characters.create.draftFailed'
    error.value = t(failed, { error: (err as Error).message })
  } finally {
    busy.value = false
  }
  if (!draft.value) {
    if (props.recipe) void findRecipes()
    return
  }
  await nextTick()
  nameField.value?.focus()
  nameField.value?.select()
}

function onImage(file: File): void {
  const { files, errors } = checkImages([file])
  if (files.length) void divide(files[0])
  else error.value = errors[0]
}

function back(): void {
  draft.value = null
  error.value = null
  if (source.value === 'recipe' && !recipes.value) void findRecipes()
}

async function create(): Promise<void> {
  touched.value = true
  if (invalidName.value) return nameField.value?.focus()
  if (busy.value) return
  busy.value = true
  error.value = null
  const outfit = sectionText(tags.value, 'outfit')
  try {
    const character = await charactersApi.create({
      name: name.value.trim(),
      ...(draft.value && {
        face: sectionText(tags.value, 'face'),
        body: sectionText(tags.value, 'body'),
        description: description.value.trim(),
        negative: negative.value.trim(),
        outfits: outfit ? [{ name: t('characters.outfit.draftName'), tags: outfit, description: '' }] : [],
        loras: draft.value.loras.map(storedEntry),
      }),
    })
    emit('created', draft.value && pictureUrl.value ? await addPicture(character) : character)
  } catch (err) {
    error.value = errorCode(err) === 'name_taken' ? t('characters.nameTaken') : (err as Error).message
  } finally {
    busy.value = false
  }
}

function onSubmit(): void {
  if (props.lora && !draft.value) void divide({ file_path: props.lora.file_path })
  else if (draft.value || source.value === 'empty') void create()
  else if (source.value === 'prompt' && prompt.value.trim()) void divide({ text: prompt.value })
}

onMounted(async () => {
  if (props.lora) return divide({ file_path: props.lora.file_path })
  if (props.recipe) return divide({ recipe_id: props.recipe.id })
  await nextTick()
  nameField.value?.focus()
})
</script>

<template>
  <ModalShell :title="title" title-id="character-create-title" :busy="busy" :wide="!!draft" @close="emit('close')">
    <form class="flex min-h-0 flex-1 flex-col" novalidate data-testid="character-create" @submit.prevent="onSubmit">
      <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-4">
        <p v-if="lora && !draft && busy" class="lm-hint" role="status">{{ t('common.loading') }}</p>
        <fieldset v-if="!draft && !lora" class="flex flex-col">
          <legend class="lm-label">{{ t('characters.create.start') }}</legend>
          <div class="lm-seg">
            <label v-for="option in SOURCES" :key="option">
              <input v-model="source" type="radio" class="peer sr-only" name="character-source" :value="option" :disabled="busy" />
              <span class="lm-seg__opt phone:min-h-touch">{{ t(`characters.create.${option}`) }}</span>
            </label>
          </div>
        </fieldset>

        <div v-if="draft || (source === 'empty' && !lora)" class="flex flex-col">
          <label class="lm-label" for="character-create-name">{{ t('characters.nameLabel') }}</label>
          <input
            id="character-create-name"
            ref="nameField"
            v-model="name"
            class="lm-input phone:min-h-touch"
            autocomplete="off"
            spellcheck="false"
            :maxlength="CHARACTER_MAX_NAME"
            :aria-invalid="touched && !!invalidName"
            aria-describedby="character-create-name-error"
            @input="touched = true"
          />
          <p id="character-create-name-error" class="lm-error-text min-h-[1.2em]" role="alert">{{ touched ? invalidName : '' }}</p>
        </div>

        <div v-if="!draft && source === 'prompt'" class="flex flex-col">
          <label class="lm-label" for="character-create-prompt">{{ t('characters.create.promptLabel') }}</label>
          <TagTextarea id="character-create-prompt" v-model="prompt" :rows="8" :maxlength="MAX_PROMPT" :placeholder="t('characters.create.promptPlaceholder')" @leave="emit('close')" />
        </div>

        <CharacterImagePicker v-if="!draft && source === 'image'" :busy="busy" @pick="onImage" />

        <div v-if="!draft && source === 'recipe'" class="flex min-h-0 flex-col gap-2">
          <p v-if="recipe && busy" class="lm-hint" role="status">{{ t('common.loading') }}</p>
          <template v-else>
            <div>
              <label class="lm-label" for="character-create-search">{{ t('characters.create.recipeSearch') }}</label>
              <input id="character-create-search" v-model="query" type="text" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" @keydown.enter.prevent="findRecipes" />
            </div>
            <p v-if="recipes && !recipes.length" class="lm-hint" role="status">{{ t('characters.create.recipeNone') }}</p>
            <ul v-else-if="recipes" class="flex max-h-[18rem] flex-col gap-1 overflow-y-auto" :aria-label="t('characters.create.recipe')" data-testid="character-create-recipes">
              <li v-for="item in recipes" :key="item.id">
                <button type="button" class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center px-3 py-1 text-left text-sm -outline-offset-2 phone:min-h-touch" :disabled="busy" @click="divide({ recipe_id: item.id })">
                  <span class="truncate">{{ recipeTitle(item) }}</span>
                </button>
              </li>
            </ul>
            <p v-else-if="!error" class="lm-hint" role="status">{{ t('common.loading') }}</p>
          </template>
        </div>

        <template v-if="draft">
          <div v-if="pictureUrl" class="flex items-center gap-3" data-testid="character-create-picture">
            <LazyMedia class="h-[6rem] w-[4.5rem] flex-none rounded-sm bg-sunken" :media-class="['size-full object-contain', blurred && 'scale-110 blur-[18px]']" :src="pictureUrl" kind="image" aria-hidden="true" />
            <p class="min-w-0 text-sm text-muted" role="status">{{ found ? t('characters.create.picture') : t('characters.create.noPrompt') }}</p>
          </div>
          <p v-if="!catalog && tags.length" class="flex items-start gap-2 text-sm text-warning" role="status" data-testid="character-no-catalog">
            <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" />
            <span>{{ t('characters.create.noCatalog') }} <RouterLink to="/tags" class="underline" @click="emit('close')">{{ t('characters.create.openTags') }}</RouterLink></span>
          </p>
          <p v-if="tags.length" class="text-sm text-muted">{{ t('characters.create.draftHint') }}</p>
          <CharacterDraftTags v-model="tags" @leave="emit('close')" />
          <div>
            <label class="lm-label" for="character-create-description">{{ t('characters.field.description') }}</label>
            <textarea id="character-create-description" v-model="description" class="lm-textarea" rows="3" :maxlength="CHARACTER_MAX_TEXT"></textarea>
          </div>
          <div>
            <div class="flex items-end justify-between gap-2">
              <label class="lm-label" for="character-create-negative">{{ t('characters.field.negative') }}</label>
              <TagPickerButton :field="t('characters.field.negative')" :text="negative" :max="CHARACTER_MAX_TEXT" @change="negative = $event" @leave="emit('close')" />
            </div>
            <TagTextarea id="character-create-negative" v-model="negative" :rows="2" :maxlength="CHARACTER_MAX_TEXT" @leave="emit('close')" />
          </div>
          <div v-if="draft.loras.length">
            <h3 class="lm-label">{{ t('characters.create.loras') }}</h3>
            <ul class="flex flex-col gap-1 text-sm" data-testid="character-create-loras">
              <li v-for="entry in draft.loras" :key="entry.name" class="flex items-center gap-2">
                <span class="min-w-0 truncate">{{ entryLabel(entry) }}</span>
                <span v-if="entry.missing" class="lm-badge lm-badge--warning flex-none">{{ t('stacks.missing') }}</span>
              </li>
            </ul>
          </div>
        </template>
        <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button v-if="draft && !lora" type="button" class="lm-btn mr-auto" :disabled="busy" @click="back">{{ t('characters.create.back') }}</button>
        <button type="button" class="lm-btn" :disabled="busy" @click="emit('close')">{{ t('common.cancel') }}</button>
        <button v-if="lora && !draft" type="submit" class="lm-btn lm-btn--primary" :disabled="busy">{{ t('common.retry') }}</button>
        <button v-else-if="draft || source === 'empty'" type="submit" class="lm-btn lm-btn--primary" :disabled="busy || !name.trim()" data-testid="character-create-submit">{{ t('characters.create.submit') }}</button>
        <button v-else-if="source === 'prompt'" type="submit" class="lm-btn lm-btn--primary" :disabled="busy || !prompt.trim()" data-testid="character-create-divide">{{ t('characters.create.divide') }}</button>
      </div>
    </form>
  </ModalShell>
</template>
