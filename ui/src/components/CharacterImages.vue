<script setup lang="ts">
/**
 * The images of a character: thumbnails with their kind, outfit, rating, cover button and delete, and a file picker.
 * Dropping and pasting work on the whole editor (CharactersPage.vue). A click opens the image large
 * (CharacterImageViewer.vue). A mature image is blurred as in the library, and by the SFW switch too.
 */
import { computed, nextTick, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import CharacterImageViewer from './CharacterImageViewer.vue'
import LazyMedia from './LazyMedia.vue'
import { CHARACTER_IMAGE_ROLES, characterImageUrl, type Character, type CharacterImage, type CharacterImageRole } from '@/api/characters'
import { useAppSettings } from '@/composables/useAppSettings'
import type { CharactersState } from '@/composables/useCharacters'
import { CHARACTER_IMAGE_ACCEPT, CHARACTER_MAX_IMAGES } from '@/utils/characters'
import { NSFW_LEVELS } from '@/utils/exampleImages'
import { isBlurred } from '@/utils/mature'
import { t } from '@/i18n'

const props = defineProps<{ character: Character; state: CharactersState }>()
const emit = defineEmits<{ add: [files: File[]] }>()

const { settings } = useAppSettings()
const blurMature = computed(() => !!settings.value?.blur_mature_content || settings.value?.show_only_sfw === true)
const picker = ref<HTMLInputElement | null>(null)
const addButton = ref<HTMLButtonElement | null>(null)
const opened = ref<number | null>(null)
const full = computed(() => props.character.images.length >= CHARACTER_MAX_IMAGES)

const levels = (image: CharacterImage) => [
  { value: 0, label: t('characters.images.unrated') },
  ...NSFW_LEVELS,
  ...(image.nsfw_level > 16 ? [{ value: image.nsfw_level, label: t('characters.images.blocked') }] : []),
]

function onPick(event: Event): void {
  const input = event.target as HTMLInputElement
  const files = [...(input.files ?? [])]
  input.value = ''
  if (files.length) emit('add', files)
}

async function remove(image: CharacterImage, index: number): Promise<void> {
  if (!(await props.state.removeImage(image.id))) return
  await nextTick()
  const next = document.getElementById(`character-image-${Math.min(index, props.character.images.length - 1)}-delete`)
  ;(next ?? addButton.value)?.focus()
}

const select = 'lm-select min-h-control-sm px-2 py-0 text-xs phone:min-h-touch'
</script>

<template>
  <section class="flex flex-col gap-2" aria-labelledby="character-images-title" data-testid="character-images">
    <div class="flex flex-wrap items-center gap-2">
      <h3 id="character-images-title" class="lm-overline">{{ t('characters.images') }}</h3>
      <span v-if="state.upload.value" class="text-xs text-muted" role="status">{{ t('characters.images.adding', { index: state.upload.value.done + 1, total: state.upload.value.total }) }}</span>
      <span class="flex-1" aria-hidden="true"></span>
      <button ref="addButton" type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="full" data-testid="character-image-add" @click="picker?.click()">
        <AppIcon name="image" :size="14" />{{ t('characters.images.add') }}
      </button>
      <input ref="picker" type="file" multiple class="hidden" :accept="CHARACTER_IMAGE_ACCEPT" :aria-label="t('characters.images.add')" data-testid="character-image-input" @change="onPick" />
    </div>
    <ul v-if="character.images.length" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,8rem),1fr))] gap-2" :aria-label="t('characters.images')">
      <li v-for="(image, index) in character.images" :key="image.id" class="flex min-w-0 flex-col gap-1 rounded-md hairline border-border p-1" :data-testid="`character-image-${index}`">
        <button
          type="button"
          class="block aspect-card w-full cursor-pointer overflow-hidden rounded-sm bg-sunken"
          :aria-label="t('characters.images.open', { index: index + 1, count: character.images.length })"
          :data-testid="`character-image-${index}-open`"
          @click="opened = index"
        >
          <LazyMedia
            class="size-full"
            :media-class="['size-full object-contain', isBlurred(image.nsfw_level, blurMature) && 'scale-110 blur-[18px]']"
            :src="characterImageUrl(character.id, image.id, true)"
            kind="image"
          />
        </button>
        <select
          :class="select"
          :value="image.role"
          :aria-label="t('characters.images.role', { index: index + 1 })"
          :data-testid="`character-image-${index}-role`"
          @change="state.editImage(image.id, 'role', ($event.target as HTMLSelectElement).value as CharacterImageRole)"
        >
          <option v-for="role in CHARACTER_IMAGE_ROLES" :key="role" :value="role">{{ t(`characters.images.role.${role}`) }}</option>
        </select>
        <select
          v-if="character.outfits.length"
          :class="select"
          :value="image.outfit"
          :aria-label="t('characters.images.outfit', { index: index + 1 })"
          :data-testid="`character-image-${index}-outfit`"
          @change="state.editImage(image.id, 'outfit', ($event.target as HTMLSelectElement).value)"
        >
          <option value="">{{ t('characters.images.noOutfit') }}</option>
          <option v-for="outfit in character.outfits" :key="outfit.id" :value="outfit.id">{{ outfit.name }}</option>
        </select>
        <select
          :class="select"
          :value="image.nsfw_level"
          :aria-label="t('characters.images.level', { index: index + 1 })"
          :data-testid="`character-image-${index}-level`"
          @change="state.editImage(image.id, 'nsfw_level', Number(($event.target as HTMLSelectElement).value))"
        >
          <option v-for="level in levels(image)" :key="level.value" :value="level.value">{{ level.label }}</option>
        </select>
        <div class="flex items-center gap-1">
          <button
            type="button"
            class="lm-btn lm-btn--sm min-w-0 flex-1 phone:min-h-touch"
            :class="image.id === character.cover ? 'border-accent bg-accent-soft text-accent' : ''"
            :aria-pressed="image.id === character.cover"
            :aria-label="t('characters.images.setCover', { index: index + 1 })"
            :title="t('characters.images.setCover', { index: index + 1 })"
            :data-testid="`character-image-${index}-cover`"
            @click="image.id !== character.cover && state.edit({ cover: image.id })"
          >
            <AppIcon v-if="image.id === character.cover" name="check" :size="12" />{{ t('characters.images.cover') }}
          </button>
          <RouterLink
            class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none phone:min-h-touch phone:min-w-touch"
            :to="{ name: 'studio', query: { character: character.id, image: image.id, ...(image.outfit ? { outfit: image.outfit } : {}) } }"
            :aria-label="t('studio.fromImageIndex', { index: index + 1 })"
            :title="t('studio.fromImage')"
            :data-testid="`character-image-${index}-studio`"
          >
            <AppIcon name="wand" :size="14" />
          </RouterLink>
          <button
            :id="`character-image-${index}-delete`"
            type="button"
            class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none text-danger phone:min-h-touch phone:min-w-touch"
            :aria-label="t('characters.images.deleteIndex', { index: index + 1 })"
            :title="t('characters.images.delete')"
            @click="remove(image, index)"
          >
            <AppIcon name="trash" :size="14" />
          </button>
        </div>
      </li>
    </ul>
    <p class="lm-hint">{{ full ? t('characters.images.full', { max: CHARACTER_MAX_IMAGES }) : t('characters.images.hint') }}</p>
    <CharacterImageViewer v-if="opened !== null && character.images[opened]" v-model:index="opened" :character="character" :blur-mature="blurMature" @close="opened = null" />
  </section>
</template>
