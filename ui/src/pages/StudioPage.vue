<script setup lang="ts">
/**
 * The Studio (under Characters): without an id the designs that were kept, with one the design in its three steps
 * (Look, Drafts, Sheet; components/studio). `?character=<id>` starts from a character: its design when it has one,
 * else a new design with its look, at the sheet when a picture to make it from was named (`&image=`, or the
 * character's full body picture) and at the drafts otherwise. The pictures are drawn by the ComfyUI this page was
 * opened from (composables/useStudio.ts); the manager's own test server has none, and the page says so.
 */
import { computed, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useEventListener } from '@vueuse/core'
import AppIcon from '@/components/AppIcon.vue'
import InputDialog from '@/components/InputDialog.vue'
import LazyMedia from '@/components/LazyMedia.vue'
import PageShell from '@/components/PageShell.vue'
import StateBlock from '@/components/StateBlock.vue'
import StudioDraftsStep from '@/components/studio/StudioDraftsStep.vue'
import StudioLookStep from '@/components/studio/StudioLookStep.vue'
import StudioSheetStep from '@/components/studio/StudioSheetStep.vue'
import StudioStyleDialog from '@/components/studio/StudioStyleDialog.vue'
import { charactersApi } from '@/api/characters'
import { studioApi, studioPictureUrl, type StudioSummary } from '@/api/studio'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { useRefreshHandler } from '@/composables/useRefresh'
import { useStudio } from '@/composables/useStudio'
import { queryParam } from '@/config/navigation'
import { CHARACTER_MAX_NAME } from '@/utils/characters'
import { formatBytes, formatDate } from '@/utils/format'
import { blankState, lookOfCharacter, STUDIO_STEPS } from '@/utils/studio'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const studio = useStudio()
const toasts = useToasts()
const { confirm } = useConfirm()
const { design, state, name, character, loading, error, saving, saveError, comfy, style, engine, wanted } = studio

const designs = ref<StudioSummary[]>([])
const unreadable = ref<string[]>([])
const listLoading = ref(true)
const listError = ref<string | null>(null)
const creating = ref(false)
const starting = ref(false)

const designId = computed(() => (typeof route.params.id === 'string' ? route.params.id : ''))
const fromCharacter = computed(() => queryParam(route.query.character))
const waiting = computed(() => state.value.jobs.filter((job) => !job.failed).length)
const message = (err: unknown) => (err as Error)?.message || t('common.error')

async function loadList(): Promise<void> {
  try {
    const answer = await studioApi.list()
    designs.value = [...answer.designs].sort((a, b) => b.modified - a.modified)
    unreadable.value = answer.unreadable
    listError.value = null
  } catch (err) {
    listError.value = message(err)
  } finally {
    listLoading.value = false
  }
}

const go = (id: string) => router.replace({ name: 'studio', params: id ? { id } : {} })

/** A design for a character: the one it has, or a new one with its look. */
async function startFrom(id: string): Promise<void> {
  starting.value = true
  try {
    const from = await charactersApi.get(id)
    const asked = queryParam(route.query.image)
    if (from.design && !asked && (await studioApi.get(from.design).catch(() => null))) return void (await go(from.design))
    const outfit = from.outfits.some((entry) => entry.id === queryParam(route.query.outfit)) ? queryParam(route.query.outfit) : ''
    const image = asked || from.images.find((entry) => entry.role === 'full_body' && entry.outfit === outfit)?.id || ''
    // The LoRAs of the character by the names ComfyUI has for them.
    if (from.loras.length && comfy.value) await studio.loadModels(['loras'])
    const made = await studio.create(from.name, blankState(lookOfCharacter(from, outfit, studio.models.value.loras), image ? 'sheet' : 'drafts', outfit), { character: from.id, ...(image ? { image } : {}) })
    if (!made) return void (await go(''))
    // The character remembers its design, for Continue in the Studio.
    await charactersApi.update(from.id, { revision: from.revision, design: made }).catch(() => undefined)
    await go(made)
  } catch (err) {
    toasts.push(message(err), 'error')
    await go('')
  } finally {
    starting.value = false
  }
}

async function show(): Promise<void> {
  if (fromCharacter.value && !designId.value) return startFrom(fromCharacter.value)
  if (!designId.value) {
    await studio.close()
    return loadList()
  }
  if (design.value?.id !== designId.value) await studio.open(designId.value)
}

onMounted(async () => {
  await studio.loadCatalog()
  await show()
})
watch([designId, fromCharacter], () => void show())

useRefreshHandler({
  run: async () => {
    await studio.loadCatalog()
    if (designId.value) await studio.sync()
    else await loadList()
  },
})

onBeforeRouteLeave(() => studio.close().then(() => true))
useEventListener(window, 'beforeunload', () => void studio.flush())

const nameProblem = (value: string) => (!value.trim() ? t('studio.name.required') : value.trim().length > CHARACTER_MAX_NAME ? t('studio.name.long', { max: CHARACTER_MAX_NAME }) : null)

async function create(title: string): Promise<string | null> {
  const made = await studio.create(title.trim(), blankState())
  if (!made) return t('studio.createFailed')
  creating.value = false
  await go(made)
  return null
}

async function remove(entry: StudioSummary): Promise<void> {
  if (!(await confirm({ title: t('studio.remove.title', { name: entry.name }), message: t('studio.remove.message', { count: entry.pictures }), confirmLabel: t('studio.remove.confirm'), danger: true }))) return
  try {
    await studioApi.remove(entry.id)
    designs.value = designs.value.filter((other) => other.id !== entry.id)
  } catch (err) {
    toasts.push(message(err), 'error')
  }
}

async function clean(entry: StudioSummary): Promise<void> {
  if (!(await confirm({ title: t('studio.clean.title'), message: t('studio.clean.message', { name: entry.name, size: formatBytes(entry.unused) }), confirmLabel: t('studio.clean.confirm'), danger: true }))) return
  try {
    await studioApi.removePictures(entry.id, { unused: true })
    await loadList()
  } catch (err) {
    toasts.push(message(err), 'error')
  }
}
</script>

<template>
  <PageShell :title="t('studio.title')">
    <template #description>{{ t('studio.description') }}</template>
    <template #actions>
      <RouterLink :to="{ name: 'characters' }" class="lm-btn" data-testid="studio-characters"><AppIcon name="user" :size="16" />{{ t('nav.characters') }}</RouterLink>
      <button v-if="!designId" type="button" class="lm-btn lm-btn--primary" data-testid="studio-new" @click="creating = true"><AppIcon name="plus" :size="16" />{{ t('studio.new') }}</button>
    </template>

    <p v-if="comfy === false" class="flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning" role="status" data-testid="studio-no-comfy">
      <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="min-w-0">{{ t('studio.noComfy') }}</span>
    </p>

    <!-- The designs -->
    <template v-if="!designId">
      <StateBlock v-if="listLoading || starting" kind="loading" />
      <StateBlock v-else-if="listError" kind="error" :message="listError" @retry="loadList" />
      <StateBlock v-else-if="!designs.length" kind="empty" icon="wand" :title="t('studio.emptyTitle')" :message="t('studio.emptyMessage')">
        <button type="button" class="lm-btn lm-btn--primary" @click="creating = true"><AppIcon name="plus" :size="16" />{{ t('studio.new') }}</button>
      </StateBlock>
      <template v-else>
        <p v-if="unreadable.length" class="flex items-start gap-2 text-sm text-warning" role="status">
          <AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="min-w-0 wrap-anywhere">{{ t('studio.unreadable', { count: unreadable.length, files: unreadable.join(', ') }) }}</span>
        </p>
        <ul class="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-4" data-testid="studio-designs">
          <li v-for="entry in designs" :key="entry.id" class="lm-panel flex min-w-0 flex-col overflow-hidden" data-testid="studio-design">
            <RouterLink :to="{ name: 'studio', params: { id: entry.id } }" class="block aspect-[4/5] bg-sunken" :aria-label="t('studio.continue', { name: entry.name })">
              <LazyMedia v-if="entry.cover" :src="studioPictureUrl(entry.id, entry.cover, true)" alt="" media-class="size-full object-contain" />
              <span v-else class="grid size-full place-items-center text-muted"><AppIcon name="image" :size="32" /></span>
            </RouterLink>
            <div class="flex min-w-0 flex-col gap-1 p-3">
              <h2 class="truncate text-base font-medium">{{ entry.name }}</h2>
              <p class="text-xs text-muted tabular-nums">{{ t('studio.designFacts', { count: entry.pictures, size: formatBytes(entry.size), date: formatDate(entry.modified) }) }}</p>
              <div class="mt-1 flex flex-wrap items-center gap-2">
                <RouterLink :to="{ name: 'studio', params: { id: entry.id } }" class="lm-btn lm-btn--sm phone:min-h-touch">{{ t('studio.open') }}</RouterLink>
                <button v-if="entry.unused" type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="studio-clean" @click="clean(entry)">{{ t('studio.clean', { size: formatBytes(entry.unused) }) }}</button>
                <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm ml-auto phone:min-h-touch" :aria-label="t('studio.remove.label', { name: entry.name })" data-testid="studio-remove" @click="remove(entry)">
                  <AppIcon name="trash" :size="14" />
                </button>
              </div>
            </div>
          </li>
        </ul>
      </template>
    </template>

    <!-- One design -->
    <template v-else>
      <StateBlock v-if="loading || (!design && !error)" kind="loading" />
      <StateBlock v-else-if="error || !design" kind="missing" :message="t('studio.missing', { error: error ?? '' })">
        <RouterLink :to="{ name: 'studio' }" class="lm-btn">{{ t('studio.all') }}</RouterLink>
      </StateBlock>
      <template v-else>
        <div class="flex flex-wrap items-center gap-2">
          <RouterLink :to="{ name: 'studio' }" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="studio-all"><AppIcon name="chevronLeft" :size="14" />{{ t('studio.all') }}</RouterLink>
          <div class="flex min-w-[14rem] flex-1 items-center gap-2 phone:basis-full">
            <label class="flex-none text-sm text-muted" for="studio-name">{{ t('studio.name') }}</label>
            <input id="studio-name" class="lm-input min-w-0 flex-1 text-base font-medium phone:min-h-touch" autocomplete="off" spellcheck="false" :title="t('studio.nameHint')" :placeholder="design.name" :value="name" :maxlength="CHARACTER_MAX_NAME" data-testid="studio-name" @input="studio.rename(($event.target as HTMLInputElement).value)" />
          </div>
          <span class="text-xs text-muted tabular-nums" role="status" aria-live="polite" data-testid="studio-status">
            {{ saving ? t('characters.saving') : waiting ? t('studio.waiting', { count: waiting }) : t('studio.size', { count: design.pictures.length, size: formatBytes(design.size) }) }}
          </span>
          <RouterLink v-if="character" :to="{ name: 'characters', query: { open: character } }" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="studio-character">
            <AppIcon name="user" :size="14" />{{ t('studio.character') }}
          </RouterLink>
        </div>

        <div v-if="saveError" class="flex flex-wrap items-center gap-2 rounded-md bg-sunken px-3 py-2 text-sm" role="alert" data-testid="studio-save-error">
          <AppIcon name="alert" :size="16" class="flex-none text-danger" />
          <p class="min-w-[12rem] flex-1">{{ t('characters.saveFailedKept', { error: saveError }) }}</p>
          <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="saving" @click="studio.flush()">{{ t('characters.saveAgain') }}</button>
        </div>

        <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
          <nav class="flex flex-wrap gap-1" :aria-label="t('studio.steps')">
            <button
              v-for="(step, index) in STUDIO_STEPS"
              :key="step"
              type="button"
              class="lm-chip phone:min-h-touch"
              :class="{ 'lm-chip--active': state.step === step }"
              :aria-current="state.step === step ? 'step' : undefined"
              :data-testid="`studio-step-${step}`"
              @click="studio.setStep(step)"
            >
              {{ index + 1 }}. {{ t(`studio.step.${step}`) }}
            </button>
          </nav>
          <span class="flex-1" aria-hidden="true"></span>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="studio-style" @click="wanted = 'draft'">
            <AppIcon name="palette" :size="14" />{{ style ? t('studio.styleIs', { name: style.name }) : t('studio.styleNone') }}
          </button>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch" data-testid="studio-engine" @click="wanted = 'edit'">
            <AppIcon name="wand" :size="14" />{{ engine ? t('studio.engineIs', { name: engine.name }) : t('studio.engineNone') }}
          </button>
        </div>

        <StudioLookStep v-if="state.step === 'look'" :studio="studio" />
        <StudioDraftsStep v-else-if="state.step === 'drafts'" :studio="studio" />
        <StudioSheetStep v-else :studio="studio" />
      </template>
    </template>

    <InputDialog v-if="creating" :title="t('studio.new')" :label="t('studio.name')" :hint="t('studio.nameHint')" :confirm-label="t('studio.create')" :validate="nameProblem" :submit="create" @close="creating = false" />
    <StudioStyleDialog v-if="wanted && design" :studio="studio" :task="wanted" @close="wanted = null" />
  </PageShell>
</template>
