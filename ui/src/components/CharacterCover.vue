<script setup lang="ts">
/** The cover of a character as a small thumbnail: the SFW switch hides a mature one, the blur setting blurs it. */
import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import LazyMedia from './LazyMedia.vue'
import { characterImageUrl, type CharacterSummary } from '@/api/characters'
import { useAppSettings } from '@/composables/useAppSettings'
import { isBlurred, MATURE_LEVEL } from '@/utils/mature'

const props = defineProps<{ character: CharacterSummary }>()

const { settings } = useAppSettings()
const src = computed(() => {
  const { id, cover } = props.character
  return cover && !(settings.value?.show_only_sfw === true && cover.nsfw_level >= MATURE_LEVEL) ? characterImageUrl(id, cover.id, true) : ''
})
const blurred = computed(() => isBlurred(props.character.cover?.nsfw_level, !!settings.value?.blur_mature_content))
</script>

<template>
  <LazyMedia class="flex-none rounded-sm bg-sunken" :media-class="['size-full object-cover object-top', blurred && 'blur-[6px]']" :src="src" kind="image" aria-hidden="true">
    <template #fallback><AppIcon name="user" :size="22" /></template>
  </LazyMedia>
</template>
