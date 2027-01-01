<script setup lang="ts">
/**
 * Step 3 of the Studio: the sheets of the open design. A sheet is one set of views of the character: in its outfit, as
 * its base (nude or in a grey layer), or the base dressed in something else. Each view is a tile that is drawn by
 * itself; the views are put together to a reference sheet and a design sheet, a scene can be tried with them, and the
 * sheet is saved to a character. The state is the store's (composables/useStudio.ts); this step only shows it and
 * calls it. A picture of a nude base counts as mature: it is blurred as the library blurs mature images.
 */
import { computed, nextTick, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import AppIcon from '../AppIcon.vue'
import InputDialog from '../InputDialog.vue'
import StudioDressDialog from './StudioDressDialog.vue'
import StudioRecolourDialog from './StudioRecolourDialog.vue'
import StudioSheetPreview from './StudioSheetPreview.vue'
import StudioSheetSource from './StudioSheetSource.vue'
import StudioSheetViewer from './StudioSheetViewer.vue'
import StudioTryPanel from './StudioTryPanel.vue'
import StudioViewTile from './StudioViewTile.vue'
import { studioPictureUrl } from '@/api/studio'
import { useAppSettings } from '@/composables/useAppSettings'
import { useConfirm } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { rovingIndex } from '@/utils/settingsTabs'
import { LAYOUTS, type SheetLayout } from '@/utils/sheet'
import { nameError } from '@/utils/stacks'
import { drawingFor, jobAt, missingViews, needsSource, pictureOf, QUICK, savedPictures, sheetOf, SOURCE, sourceOf, viewIds, type StudioSheet } from '@/utils/studio'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore }>()

const { settings } = useAppSettings()
const { confirm } = useConfirm()

const state = computed(() => props.studio.state.value)
const look = computed(() => state.value.look)
const picked = computed(() => props.studio.picked.value)
const sheet = computed<StudioSheet>(() => sheetOf(state.value, state.value.open) ?? state.value.sheets[0])
const designId = computed(() => props.studio.design.value?.id ?? '')

function nameOf(entry: StudioSheet): string {
  if (entry.kind === 'base') return t(look.value.base === 'nude' ? 'studio.sheet.name.base.nude' : 'studio.sheet.name.base.layer')
  return (entry.kind === 'dress' ? entry.name : (look.value.outfit?.name ?? '')).trim() || t('studio.dress.unnamed')
}
const viewLabel = (view: string) => props.studio.engines.value?.views.find((entry) => entry.id === view)?.label ?? view

// ------------------------------------------------------------------ what can be drawn

/** ComfyUI answers (or it is not known yet that it does not). */
const comfyHere = computed(() => props.studio.comfy.value !== false)
const hasEngine = computed(() => props.studio.engine.value !== null)
const canDraw = computed(() => comfyHere.value && hasEngine.value)
const blockedAt = (place: string) => {
  const drawing = drawingFor(state.value, sheet.value, place, picked.value)
  return 'blocked' in drawing ? drawing.blocked : null
}
const views = computed(() => viewIds(sheet.value))
const viewsBlocked = computed(() => blockedAt(views.value[0]))
const ownSource = computed(() => sheet.value.kind !== 'outfit' && (needsSource(state.value, sheet.value, picked.value) || !!pictureOf(sheet.value, SOURCE) || !!jobAt(state.value, sheet.value.id, SOURCE)))
const pickedMissing = computed(() => viewsBlocked.value === 'picked' || (ownSource.value && blockedAt(SOURCE) === 'picked'))
const missing = computed(() => missingViews(state.value, sheet.value))
const hasViews = computed(() => views.value.some((view) => pictureOf(sheet.value, view) || jobAt(state.value, sheet.value.id, view)))
const showQuick = computed(() => !hasEngine.value || !!pictureOf(sheet.value, QUICK) || !!jobAt(state.value, sheet.value.id, QUICK))
const baseSheet = computed(() => sheetOf(state.value, 'base'))
const canDress = computed(() => !!baseSheet.value && !!sourceOf(state.value, baseSheet.value, picked.value))

// ------------------------------------------------------------------ mature pictures

const blurMature = computed(() => !!settings.value?.blur_mature_content || settings.value?.show_only_sfw === true)
const matureSheet = (entry: StudioSheet | undefined) => entry?.kind === 'base' && look.value.base === 'nude'
const blur = computed(() => blurMature.value && matureSheet(sheet.value))

// ------------------------------------------------------------------ tabs

const tabId = (id: string) => `studio-sheet-tab-${id}`

async function focusTab(id: string): Promise<void> {
  await nextTick()
  const tab = document.getElementById(tabId(id))
  tab?.focus()
  tab?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
}

function onTabKey(event: KeyboardEvent): void {
  const ids = state.value.sheets.map((entry) => entry.id)
  const next = rovingIndex(event.key, ids.indexOf(sheet.value.id), ids.length)
  if (next === null) return
  event.preventDefault()
  props.studio.openSheet(ids[next])
  void focusTab(ids[next])
}

async function removeSheet(): Promise<void> {
  const entry = sheet.value
  if (!(await confirm({ title: t('studio.sheet.remove.title', { name: nameOf(entry) }), message: t('studio.sheet.remove.message'), confirmLabel: t('studio.sheet.remove'), danger: true }))) return
  props.studio.removeSheet(entry.id)
  void focusTab(props.studio.state.value.open)
}

// ------------------------------------------------------------------ dialogs

const viewer = ref<{ picture: string; title: string; blur: boolean } | null>(null)
const recolour = ref<{ sheet: string; view: string } | null>(null)
const change = ref<{ sheet: string; view: string } | null>(null)
const dressing = ref(false)
const naming = ref<string | null>(null)
/** The character the last save of this visit went to. */
const savedTo = ref('')

const recolourSheet = computed(() => (recolour.value ? sheetOf(state.value, recolour.value.sheet) : undefined))
const open = (picture: string, title: string) => (viewer.value = { picture, title, blur: blur.value })

const changeError = (sentence: string) => (sentence.trim() ? null : t('studio.sheet.change.required'))
async function submitChange(sentence: string): Promise<string | null> {
  const target = change.value
  if (!target) return null
  return (await props.studio.alter(target.sheet, target.view, { kind: 'change', sentence: sentence.trim() })) ? null : t('studio.sheet.notQueued')
}

// ------------------------------------------------------------------ saving

const saving = computed(() => props.studio.busy.value === 'character')
const canSave = computed(() => savedPictures(sheet.value, false).length > 0)

async function saveAs(id: string, name: string): Promise<string | null> {
  const saved = await props.studio.saveCharacter(id, name.trim())
  if (!saved) return t('studio.sheet.save.failed')
  savedTo.value = saved.id
  return null
}

function save(): void {
  if (saving.value) return
  // A design without a character makes one: its name is asked first.
  if (props.studio.character.value === '') naming.value = sheet.value.id
  else void saveAs(sheet.value.id, '')
}

// The link belongs to the design it was saved from.
watch(designId, () => (savedTo.value = ''))
</script>

<template>
  <div class="flex min-w-0 flex-col gap-5" data-testid="studio-sheet-step">
    <div role="tablist" :aria-label="t('studio.sheet.tabs')" class="flex overflow-x-auto overflow-y-hidden hairline-b border-border" @keydown="onTabKey">
      <button
        v-for="entry in state.sheets"
        :id="tabId(entry.id)"
        :key="entry.id"
        type="button"
        role="tab"
        class="flex max-w-[14rem] flex-none cursor-pointer items-center gap-1 border-b-2 px-3 py-2 text-sm whitespace-nowrap -outline-offset-2 phone:min-h-touch"
        :class="entry.id === sheet.id ? 'border-accent font-medium text-fg' : 'border-transparent text-muted hover:text-fg'"
        :aria-selected="entry.id === sheet.id"
        aria-controls="studio-sheet-panel"
        :tabindex="entry.id === sheet.id ? 0 : -1"
        data-testid="studio-sheet-tab"
        @click="studio.openSheet(entry.id)"
      >
        <span class="truncate">{{ nameOf(entry) }}</span>
      </button>
    </div>

    <div id="studio-sheet-panel" role="tabpanel" :aria-labelledby="tabId(sheet.id)" class="flex min-w-0 flex-col gap-6">
      <div class="flex flex-wrap items-center gap-2">
        <h2 class="min-w-0 flex-1 truncate text-lg font-bold" data-testid="studio-sheet-name">{{ nameOf(sheet) }}</h2>
        <RouterLink v-if="savedTo" class="text-sm" :to="{ name: 'characters', query: { open: savedTo } }" data-testid="studio-sheet-character">{{ t('studio.sheet.save.open') }}</RouterLink>
        <button v-if="canDress" type="button" class="lm-btn phone:min-h-touch" :disabled="!canDraw" data-testid="studio-sheet-dress" @click="dressing = true"><AppIcon name="plus" :size="16" />{{ t('studio.sheet.dress') }}</button>
        <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" :disabled="saving || !canSave" :aria-busy="saving || undefined" data-testid="studio-sheet-save" @click="save">
          <AppIcon name="user" :size="16" />{{ saving ? t('studio.sheet.save.busy') : t(sheet.kind === 'dress' ? 'studio.sheet.save.outfit' : 'studio.sheet.save.character') }}
        </button>
        <button v-if="sheet.kind === 'dress'" type="button" class="lm-btn lm-btn--ghost text-danger phone:min-h-touch" data-testid="studio-sheet-remove" @click="removeSheet"><AppIcon name="trash" :size="16" />{{ t('studio.sheet.remove') }}</button>
      </div>

      <p v-if="pickedMissing" class="flex flex-wrap items-center gap-2 text-sm text-warning" role="status" data-testid="studio-sheet-unpicked">
        <AppIcon name="alert" :size="16" class="flex-none" /><span class="min-w-0 flex-1">{{ t('studio.sheet.picked.missing') }}</span>
        <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" data-testid="studio-sheet-to-drafts" @click="studio.setStep('drafts')"><AppIcon name="chevronLeft" :size="14" />{{ t('studio.sheet.picked.go') }}</button>
      </p>

      <section v-if="showQuick" class="flex min-w-0 flex-col gap-3 rounded-md bg-sunken p-3" aria-labelledby="studio-quick-title" data-testid="studio-sheet-quick">
        <h3 id="studio-quick-title" class="lm-overline">{{ t('studio.sheet.quick') }}</h3>
        <div class="flex min-w-0 items-start gap-4 phone:flex-col">
          <ul class="w-[11rem] flex-none phone:w-[min(100%,11rem)]" :aria-label="t('studio.sheet.quick')">
            <StudioViewTile :studio="studio" :sheet="sheet" :place="QUICK" :label="t('studio.sheet.quick')" :draw-label="t('studio.sheet.quick')" :can-draw="comfyHere" :blur="blur" @open="open" />
          </ul>
          <div class="flex min-w-0 flex-1 flex-col items-start gap-3">
            <p v-if="!hasEngine" class="text-sm" role="status" data-testid="studio-sheet-no-engine">{{ t('studio.sheet.noEngine') }}</p>
            <button v-if="!hasEngine" type="button" class="lm-btn phone:min-h-touch" data-testid="studio-sheet-setup" @click="studio.wanted.value = 'edit'"><AppIcon name="settings" :size="16" />{{ t('studio.sheet.noEngine.setup') }}</button>
            <p class="lm-hint mt-0">{{ t('studio.sheet.quick.hint') }}</p>
          </div>
        </div>
      </section>

      <StudioSheetSource v-if="ownSource" :key="sheet.id" :studio="studio" :sheet="sheet" :name="nameOf(sheet)" :can-draw="canDraw" :blur="blur" @open="open" />

      <section v-if="hasEngine || hasViews" class="flex min-w-0 flex-col gap-3" aria-labelledby="studio-views-title" data-testid="studio-views">
        <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
          <h3 id="studio-views-title" class="lm-overline">{{ t('studio.sheet.views') }}</h3>
          <fieldset>
            <legend class="sr-only">{{ t('studio.sheet.layout') }}</legend>
            <div class="lm-seg lm-seg--sm">
              <label v-for="layout in Object.keys(LAYOUTS) as SheetLayout[]" :key="layout" class="flex-none">
                <input type="radio" class="peer sr-only" name="studio-sheet-layout" :value="layout" :checked="sheet.layout === layout" :data-testid="`studio-layout-${layout}`" @change="studio.editSheet(sheet.id, { layout })" />
                <span class="lm-seg__opt whitespace-nowrap phone:min-h-touch">{{ t(`studio.sheet.layout.${layout}`) }}</span>
              </label>
            </div>
          </fieldset>
          <span class="flex-1" aria-hidden="true"></span>
          <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="!canDraw || !!viewsBlocked || !missing.length" data-testid="studio-draw-missing" @click="studio.drawMissing(sheet.id)">
            <AppIcon name="sparkle" :size="14" />{{ t('studio.sheet.drawMissing', { count: missing.length }) }}
          </button>
        </div>
        <ul class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,9.5rem),1fr))] gap-2" :aria-label="t('studio.sheet.views')">
          <StudioViewTile
            v-for="view in views"
            :key="`${sheet.id}-${view}`"
            :studio="studio"
            :sheet="sheet"
            :place="view"
            :label="viewLabel(view)"
            :can-draw="canDraw && !viewsBlocked"
            :blur="blur"
            @open="open"
            @recolour="recolour = { sheet: sheet.id, view }"
            @change="change = { sheet: sheet.id, view }"
          />
        </ul>
      </section>

      <StudioSheetPreview :studio="studio" :sheet="sheet" :name="nameOf(sheet)" :blur="blur" />
      <StudioTryPanel :studio="studio" :sheet="sheet" :can-draw="canDraw" :blur="blur" @open="open" />
    </div>

    <StudioSheetViewer v-if="viewer" :title="viewer.title" :src="studioPictureUrl(designId, viewer.picture)" :blur="viewer.blur" @close="viewer = null" />
    <StudioRecolourDialog v-if="recolour && recolourSheet" :studio="studio" :sheet="recolourSheet" :view="recolour.view" :label="viewLabel(recolour.view)" :blur="blurMature && matureSheet(recolourSheet)" @close="recolour = null" />
    <InputDialog
      v-if="change"
      :title="t('studio.sheet.change.title', { view: viewLabel(change.view) })"
      :label="t('studio.sheet.change.label')"
      :hint="t('studio.sheet.change.hint')"
      :confirm-label="t('studio.sheet.change.confirm')"
      :validate="changeError"
      :submit="submitChange"
      @close="change = null"
    />
    <StudioDressDialog v-if="dressing" :studio="studio" @close="dressing = false" />
    <InputDialog
      v-if="naming"
      :title="t('studio.sheet.save.nameTitle')"
      :label="t('studio.sheet.save.name')"
      :initial="studio.name.value"
      :confirm-label="t(sheetOf(state, naming)?.kind === 'dress' ? 'studio.sheet.save.outfit' : 'studio.sheet.save.character')"
      :validate="nameError"
      :submit="(name) => saveAs(naming!, name)"
      @close="naming = null"
    />
  </div>
</template>
