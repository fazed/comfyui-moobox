<script setup lang="ts">
/** In the details of a LoRA: the characters that use it. Not there while there is none. */
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useTimeoutFn } from '@vueuse/core'
import CharacterCover from './CharacterCover.vue'
import { charactersApi, type CharacterSummary } from '@/api/characters'
import { createRequestGuard } from '@/utils/drawerNav'
import { t } from '@/i18n'

const props = defineProps<{ filePath: string }>()
const emit = defineEmits<{ open: [id: string] }>()

const router = useRouter()
const characters = ref<CharacterSummary[]>([])
const error = ref<string | null>(null)
const guard = createRequestGuard()

async function load(): Promise<void> {
  const request = guard.begin()
  try {
    const found = await charactersApi.byLora(props.filePath, request.signal)
    if (!request.isCurrent()) return
    characters.value = found
    error.value = null
  } catch (err) {
    if (request.isCurrent()) error.value = t('characters.loadFailed', { error: (err as Error).message })
  }
}

// Stepping through the models quickly asks only for the one the user stops at.
const { start: loadSoon } = useTimeoutFn(() => void load(), 150, { immediate: false })
watch(
  () => props.filePath,
  () => {
    guard.cancel()
    characters.value = []
    error.value = null
    loadSoon()
  },
)
onBeforeUnmount(() => guard.cancel())

void load()
defineExpose({ reload: load })
</script>

<template>
  <section v-if="characters.length || error" aria-labelledby="drawer-characters-title" data-testid="drawer-characters">
    <h3 id="drawer-characters-title" class="mb-2 text-sm font-medium text-muted">{{ t('nav.characters') }}</h3>
    <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
    <ul v-else class="flex max-h-[16rem] flex-col gap-px overflow-y-auto">
      <li v-for="character in characters" :key="character.id">
        <a
          class="lm-row lm-row--nav flex min-h-control items-center gap-3 rounded-md px-2 py-1 text-sm text-fg no-underline -outline-offset-2 hover:no-underline phone:min-h-touch touch:min-h-touch"
          :href="router.resolve({ path: '/characters', query: { open: character.id } }).href"
          data-testid="drawer-character"
          @click.exact.prevent="emit('open', character.id)"
        >
          <CharacterCover class="h-[2.5rem] w-[2rem]" :character="character" />
          <span class="min-w-0 truncate" :title="character.name">{{ character.name }}</span>
        </a>
      </li>
    </ul>
  </section>
</template>
