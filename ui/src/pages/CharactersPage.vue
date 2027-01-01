<script setup lang="ts">
/**
 * Characters: the list on the left (CharacterList), the open character on the right (CharacterEditor). At tablet width
 * and below the list shows until a character is open, and the editor has an "All characters" button back to it.
 * Every edit is saved by itself (composables/useCharacters.ts); leaving the page or opening another character saves
 * first and asks when that failed. `?open=<id>` opens a character and the URL follows the selection; without it a wide
 * screen opens the one that was open last (remembered in this browser).
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useEventListener } from '@vueuse/core'
import AppIcon from '@/components/AppIcon.vue'
import CharacterCreateDialog from '@/components/CharacterCreateDialog.vue'
import CharacterEditor from '@/components/CharacterEditor.vue'
import CharacterList from '@/components/CharacterList.vue'
import PageShell from '@/components/PageShell.vue'
import StateBlock from '@/components/StateBlock.vue'
import type { Character } from '@/api/characters'
import { useCharacters } from '@/composables/useCharacters'
import { useRefreshHandler } from '@/composables/useRefresh'
import { queryParam } from '@/config/navigation'
import { CHARACTER_LAST_KEY } from '@/utils/characters'
import { readStorage, writeStorage } from '@/utils/storage'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const state = useCharacters()
const { characters, unreadable, loading, error, current, detailLoading, detailError } = state

const creating = ref(false)
const importing = ref(false)
const importInput = ref<HTMLInputElement | null>(null)
const openId = computed(() => queryParam(route.query.open))

/** The character that was open last, when it still exists and the list and the editor fit side by side. */
function lastOpened(): string | null {
  const id = readStorage(CHARACTER_LAST_KEY)
  const narrow = window.matchMedia?.('(max-width: 900px)').matches
  return id && !narrow && characters.value.some((character) => character.id === id) ? id : null
}

onMounted(async () => {
  await state.loadList()
  await state.select(openId.value || lastOpened())
})

watch(openId, async (id) => {
  const from = current.value?.id ?? ''
  // The user stays with text that could not be saved: the URL goes back too.
  if (id !== from && !(await state.select(id || null))) void open(from)
})

// A character opened by the page itself (created, duplicated, restored by Undo) goes into the URL too.
watch(
  () => current.value?.id,
  (id) => {
    if (id) writeStorage(CHARACTER_LAST_KEY, id)
    if (id && id !== openId.value) void open(id)
  },
)

useRefreshHandler({
  run: async () => {
    await state.reload()
    if (error.value) throw new Error(error.value)
  },
})

onBeforeRouteLeave(() => state.leave())
useEventListener(window, 'beforeunload', (event: BeforeUnloadEvent) => {
  if (!state.dirty.value) return
  void state.flush()
  event.preventDefault()
  event.returnValue = ''
})

async function open(id: string | null): Promise<void> {
  await router.replace({ query: id ? { ...route.query, open: id } : {} })
}

/** Back to the list (tablet and phone): the character is closed, so it is not opened again by itself. */
async function close(): Promise<void> {
  writeStorage(CHARACTER_LAST_KEY, null)
  await open(null)
}

async function onDelete(): Promise<void> {
  if (!(await state.remove())) return
  await close()
  await nextTick()
  document.getElementById(characters.value.length ? 'character-filter' : 'character-new')?.focus()
}

async function onImport(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  const character = await state.importFile(file)
  importing.value = false
  if (character) await onCreated(character)
}

/** The open character is saved before the new one takes its place. */
async function onCreated(character: Character): Promise<void> {
  creating.value = false
  if (await state.leave()) state.added(character)
  else await state.loadList()
}
</script>

<template>
  <PageShell :title="t('nav.characters')">
    <template #description>{{ t('characters.description') }}</template>
    <template #actions>
      <button type="button" class="lm-btn" :aria-busy="importing" :title="t('characters.import.hint')" data-testid="character-import" @click="importing || importInput?.click()">
        <AppIcon name="upload" :size="16" />{{ importing ? t('characters.import.busy') : t('characters.import') }}
      </button>
      <input ref="importInput" type="file" class="hidden" accept=".zip,application/zip" :aria-label="t('characters.import')" data-testid="character-import-input" @change="onImport" />
      <RouterLink :to="{ name: 'studio' }" class="lm-btn" data-testid="character-design"><AppIcon name="wand" :size="16" />{{ t('studio.design') }}</RouterLink>
      <button id="character-new" type="button" class="lm-btn lm-btn--primary" data-testid="character-new" @click="creating = true">
        <AppIcon name="plus" :size="16" />{{ t('characters.new') }}
      </button>
    </template>

    <p v-if="unreadable.length" class="mb-4 flex items-start gap-2 text-sm text-warning" role="status" data-testid="character-unreadable">
      <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="min-w-0 wrap-anywhere">{{ t('characters.unreadable', { count: unreadable.length, files: unreadable.join(', ') }) }}</span>
    </p>

    <StateBlock v-if="loading" kind="loading" />
    <StateBlock v-else-if="error && !current" kind="error" :message="t('characters.loadFailed', { error })" @retry="state.reload()" />
    <StateBlock v-else-if="!characters.length && !current" kind="empty" icon="user" :title="t('characters.emptyTitle')" :message="t('characters.emptyMessage')">
      <button type="button" class="lm-btn lm-btn--primary" @click="creating = true"><AppIcon name="plus" :size="16" />{{ t('characters.new') }}</button>
    </StateBlock>

    <div v-else class="grid grid-cols-[minmax(13rem,18rem)_minmax(0,1fr)] items-start gap-5 narrow:gap-4 tablet:grid-cols-1">
      <CharacterList
        class="sticky top-0 max-h-[calc(100dvh-11rem)] tablet:static tablet:max-h-none"
        :class="{ 'tablet:hidden': openId }"
        :characters="characters"
        :current-id="current?.id ?? null"
        @open="open"
        @pin="state.togglePin"
      />
      <div v-if="!current" class="flex min-w-0 flex-col items-start gap-3" :class="{ 'tablet:hidden': !openId }">
        <button v-if="openId" type="button" class="lm-btn lm-btn--sm hidden tablet:inline-flex phone:min-h-touch" @click="close"><AppIcon name="chevronLeft" :size="14" />{{ t('characters.back') }}</button>
        <StateBlock v-if="detailLoading" class="self-stretch" kind="loading" compact />
        <StateBlock v-else-if="detailError" class="self-stretch" kind="missing" :message="detailError" compact />
        <p v-else class="lm-hint self-stretch py-6 text-center">{{ t('characters.selectHint') }}</p>
      </div>
      <CharacterEditor v-else :key="current.id" :character="current" :state="state" @back="close" @delete="onDelete" />
    </div>

    <CharacterCreateDialog v-if="creating" @close="creating = false" @created="onCreated" />
  </PageShell>
</template>
