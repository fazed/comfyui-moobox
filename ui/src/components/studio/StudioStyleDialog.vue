<script setup lang="ts">
/**
 * The styles of the Studio for one task: the style of the drafts, or the edit model. A style names a model family, the
 * model file of each part of it, LoRAs, words for quality and the numbers of the sampler. The list chooses, edits and
 * removes styles; the form makes one by hand or, for drafts, from a recipe of the library: its model, LoRAs and
 * numbers, not the words of its prompt, which describe a picture and not a style. A model file that ComfyUI does not
 * list is named with its folder.
 */
import { computed, defineAsyncComponent, nextTick, onMounted, ref, watch } from 'vue'
import { useTimeoutFn } from '@vueuse/core'
import AppIcon from '../AppIcon.vue'
import ModalShell from '../ModalShell.vue'
import StateBlock from '../StateBlock.vue'
import { recipesApi } from '@/api/recipes'
import type { StudioFamily, StudioStyle, StyleFields } from '@/api/studio'
import type { ModelPrefix, RecipeItem } from '@/api/types'
import { useConfirm } from '@/composables/useFeedback'
import { recipeTitle } from '@/composables/useRecipeActions'
import type { StudioStore } from '@/composables/useStudio'
import { toGenerationView } from '@/utils/generation'
import { nameError } from '@/utils/stacks'
import { t, type MessageKey } from '@/i18n'

// Loads on first use; renders nothing until its code arrived.
const DownloadDialog = defineAsyncComponent(() => import('../DownloadDialog.vue'))

const props = defineProps<{ studio: StudioStore; task: 'draft' | 'edit' }>()
const emit = defineEmits<{ close: [] }>()

const { confirm } = useConfirm()

/** The folder of ComfyUI the LoRAs of a style come from. */
const LORAS = 'loras'
/** The samplers and schedulers ComfyUI ships with, as suggestions: the fields take any name. */
const SAMPLERS = ['euler', 'euler_ancestral', 'heun', 'dpm_2', 'dpm_2_ancestral', 'lms', 'dpmpp_2s_ancestral', 'dpmpp_sde', 'dpmpp_2m', 'dpmpp_2m_sde', 'dpmpp_3m_sde', 'ddim', 'uni_pc', 'lcm', 'res_multistep']
const SCHEDULERS = ['normal', 'simple', 'karras', 'exponential', 'sgm_uniform', 'ddim_uniform', 'beta', 'linear_quadratic', 'kl_optimal']
/** The names other programs write in a recipe for the same samplers. */
const SAMPLER_NAMES: Record<string, string> = {
  'euler a': 'euler_ancestral', 'dpm++ 2m': 'dpmpp_2m', 'dpm++ 2m sde': 'dpmpp_2m_sde', 'dpm++ sde': 'dpmpp_sde', 'dpm++ 2s a': 'dpmpp_2s_ancestral', 'dpm++ 3m sde': 'dpmpp_3m_sde', 'dpm2': 'dpm_2', 'dpm2 a': 'dpm_2_ancestral', unipc: 'uni_pc',
}
const NUMBERS = ['steps', 'cfg', 'shift', 'width', 'height'] as const
type NumberKey = (typeof NUMBERS)[number]
const LIMITS: Record<NumberKey, { min: number; max: number; step: number }> = {
  steps: { min: 1, max: 200, step: 1 }, cfg: { min: 0, max: 30, step: 0.1 }, shift: { min: 0, max: 20, step: 0.1 }, width: { min: 256, max: 4096, step: 8 }, height: { min: 256, max: 4096, step: 8 },
}

const families = computed(() => props.studio.engines.value?.families.filter((family) => family.task === props.task) ?? [])
const styles = computed(() => props.studio.stylesFor(props.task))
const chosen = computed(() => (props.task === 'draft' ? props.studio.style.value : props.studio.engine.value)?.id ?? '')
const maxLoras = computed(() => props.studio.engines.value?.limits.loras ?? 0)
const familyOf = (id: string): StudioFamily | undefined => families.value.find((family) => family.id === id)

// --- The model files of ComfyUI ----------------------------------------------

/** The lists were asked for: only then a file can be called missing. */
const loaded = ref(false)
const filesOf = (folder: string): string[] => props.studio.models.value[folder] ?? []

async function loadModels(): Promise<void> {
  await props.studio.loadModels([...new Set([...families.value.flatMap((family) => Object.values(family.models)), LORAS])])
  loaded.value = true
}

interface Missing {
  key: string
  folder: string
  /** The file a style names that is not in its folder, '' when the folder is empty and nothing is named. */
  file: string
  /** The file the family was tested with and the page to get it from. */
  download?: { file: string; url: string }
}

/** What a style needs that ComfyUI does not list: a named file that is gone, or a part whose folder is empty. */
function missingOf(fields: Pick<StyleFields, 'family' | 'models' | 'loras'>): Missing[] {
  const family = familyOf(fields.family)
  if (!loaded.value || !family) return []
  const parts = Object.entries(family.models).flatMap(([part, folder]): Missing[] => {
    const file = fields.models[part] ?? ''
    const gone = file ? !filesOf(folder).includes(file) : !filesOf(folder).length
    return gone ? [{ key: part, folder, file, download: family.downloads?.[part] }] : []
  })
  const loras = fields.loras.filter((lora) => lora.name && !filesOf(LORAS).includes(lora.name)).map((lora): Missing => ({ key: `lora:${lora.name}`, folder: LORAS, file: lora.name }))
  return [...parts, ...loras]
}
const missingText = (entry: Missing) => (entry.file ? t('studio.style.missing.file', { file: entry.file, folder: entry.folder }) : t('studio.style.missing.folder', { folder: entry.folder }))

// --- The download dialog of the app ------------------------------------------

const download = ref<{ url: string; prefix: ModelPrefix } | null>(null)
const prefixOf = (folder: string): ModelPrefix => (folder === LORAS ? 'loras' : 'checkpoints')
/** The download dialog puts a file with the LoRAs or with the checkpoints and diffusion models; a text encoder or a VAE is fetched from its page. */
const inLibrary = (folder: string) => [LORAS, 'checkpoints', 'diffusion_models'].includes(folder)

/** A download may have brought the file: the lists are asked for again. */
function onDownloadClosed(): void {
  download.value = null
  void loadModels()
}

// --- The list ----------------------------------------------------------------

async function remove(style: StudioStyle): Promise<void> {
  const ok = await confirm({ title: t('studio.style.removeTitle', { name: style.name }), message: t('studio.style.removeMessage'), confirmLabel: t('studio.style.remove'), danger: true })
  if (ok) await props.studio.removeStyle(style.id)
}

const modelOf = (style: StyleFields) => style.models.model ?? Object.values(style.models)[0] ?? ''

// --- The form ----------------------------------------------------------------

const form = ref<StyleFields | null>(null)
/** The id of the style the form edits; undefined for a new one. */
const editing = ref<string>()
const touched = ref(false)
const saving = ref(false)
/** The title of the recipe the form was filled from. */
const filledFrom = ref('')
const nameField = ref<HTMLInputElement | null>(null)

const family = computed(() => (form.value ? familyOf(form.value.family) : undefined))
const parts = computed(() => Object.entries(family.value?.models ?? {}).map(([part, folder]) => ({ part, folder })))
const numbers = computed(() => NUMBERS.filter((key) => key !== 'shift' || (family.value && 'shift' in family.value.settings)))
const missing = computed(() => (form.value ? missingOf(form.value) : []))
const invalidName = computed(() => (form.value ? nameError(form.value.name) : null))
const unchosen = computed(() => parts.value.filter(({ part }) => !form.value?.models[part]).map(({ part }) => partLabel(part)))
const problem = computed(() => invalidName.value ?? (unchosen.value.length ? t('studio.style.form.modelRequired', { parts: unchosen.value.join(', ') }) : null))

function partLabel(part: string): string {
  const key = `studio.style.part.${part}`
  const label = t(key as MessageKey)
  return label === key ? part.replace(/_/g, ' ') : label
}

const numberOf = (value: unknown, fallback: number) => (typeof value === 'number' && Number.isFinite(value) ? value : fallback)

/** The model file a new style starts with: the one the family was tested with, or the only one there is. */
function firstFile(of: StudioFamily, part: string): string {
  const files = filesOf(of.models[part])
  const tested = of.downloads?.[part]?.file ?? ''
  return files.includes(tested) ? tested : files.length === 1 ? files[0] : ''
}

function defaults(of: StudioFamily): Omit<StyleFields, 'name' | 'loras'> {
  const { settings } = of
  return {
    family: of.id,
    models: Object.fromEntries(Object.keys(of.models).map((part) => [part, firstFile(of, part)])),
    positive: of.positive,
    negative: of.negative,
    steps: numberOf(settings.steps, 20),
    cfg: numberOf(settings.cfg, 5),
    ...('shift' in settings ? { shift: numberOf(settings.shift, 3) } : {}),
    sampler: String(settings.sampler ?? 'euler'),
    scheduler: String(settings.scheduler ?? 'normal'),
    width: numberOf(settings.width, 832),
    height: numberOf(settings.height, 1216),
  }
}

async function show(fields: StyleFields, id?: string, from = ''): Promise<void> {
  form.value = fields
  editing.value = id
  filledFrom.value = from
  touched.value = false
  picking.value = false
  await nextTick()
  nameField.value?.focus()
}

const startNew = () => families.value[0] && show({ name: '', loras: [], ...defaults(families.value[0]) })

function edit(style: StudioStyle): void {
  const { id, created: _created, modified: _modified, ...fields } = style
  void show({ ...fields, models: { ...fields.models }, loras: fields.loras.map((lora) => ({ ...lora })) }, id)
}

/** Another family: its model files, words and numbers replace the ones of the form; the name and the LoRAs stay. */
function setFamily(id: string): void {
  const next = familyOf(id)
  if (form.value && next) form.value = { name: form.value.name, loras: form.value.loras, ...defaults(next) }
}

const setNumber = (key: NumberKey, event: Event) => {
  const value = Number((event.target as HTMLInputElement).value)
  if (form.value && Number.isFinite(value)) form.value = { ...form.value, [key]: value }
}

const addLora = () => form.value && form.value.loras.length < maxLoras.value && (form.value = { ...form.value, loras: [...form.value.loras, { name: '', strength: 1 }] })
const removeLora = (index: number) => form.value && (form.value = { ...form.value, loras: form.value.loras.filter((_, at) => at !== index) })

async function save(): Promise<void> {
  touched.value = true
  if (!form.value || problem.value || saving.value) return
  saving.value = true
  try {
    const { shift, ...rest } = form.value
    const fields: StyleFields = { ...rest, name: rest.name.trim(), loras: rest.loras.filter((lora) => lora.name), ...(numbers.value.includes('shift') && shift !== undefined ? { shift } : {}) }
    // A refused style (a taken name) was shown by the store; the form stays for another try.
    if (await props.studio.saveStyle(fields, editing.value)) form.value = null
  } finally {
    saving.value = false
  }
}

// --- From recipe -------------------------------------------------------------

const picking = ref(false)
const query = ref('')
const recipes = ref<RecipeItem[] | null>(null)
const recipeError = ref<string | null>(null)
let search = 0

async function findRecipes(): Promise<void> {
  const ticket = ++search
  try {
    const { items } = await recipesApi.list({ page: 1, pageSize: 20, search: query.value })
    if (ticket !== search) return
    recipes.value = items
    recipeError.value = null
  } catch (err) {
    if (ticket === search) recipeError.value = t('characters.create.recipeFailed', { error: (err as Error).message })
  }
}
const { start: findLater } = useTimeoutFn(() => void findRecipes(), 300, { immediate: false })
watch(query, () => findLater())

/** The family of the form From recipe was pressed in: the new style keeps it. */
let recipeFamily = ''

function pickRecipe(): void {
  recipeFamily = form.value?.family ?? ''
  picking.value = true
  form.value = null
  if (!recipes.value) void findRecipes()
}

const stem = (file: string) => file.replace(/\\/g, '/').split('/').pop()!.replace(/\.(safetensors|ckpt|pt|pth|sft|gguf|bin)$/i, '').toLowerCase()
/** The file of a folder with this name, whatever its subfolder and ending; else the name as it is, which then shows as missing. */
const fileIn = (folder: string, name: string) => filesOf(folder).find((file) => stem(file) === stem(name)) ?? name

/** A new style with the model, the LoRAs and the numbers of a recipe. The words stay those of the family. */
function fromRecipe(recipe: RecipeItem): void {
  const of = familyOf(recipeFamily) ?? families.value[0]
  if (!of) return
  const base = defaults(of)
  const part = 'model' in of.models ? 'model' : Object.keys(of.models)[0]
  const checkpoint = recipe.checkpoint?.file_name || recipe.checkpoint?.name || ''
  const params = Object.fromEntries((toGenerationView(recipe.gen_params)?.params ?? []).map((param) => [param.key, param.value]))
  const sampler = (params.sampler ?? '').trim().toLowerCase()
  const scheduler = (params.scheduler ?? '').trim().toLowerCase().replace(/ /g, '_')
  const [width, height] = (params.size ?? '').split('×').map(Number)
  const number = (value: string | undefined, fallback: number) => (value && Number.isFinite(Number(value)) ? Number(value) : fallback)
  void show(
    {
      ...base,
      name: recipeTitle(recipe).slice(0, 100),
      models: { ...base.models, ...(checkpoint && part ? { [part]: fileIn(of.models[part], checkpoint) } : {}) },
      loras: (recipe.loras ?? [])
        .filter((lora) => lora.file_name && !lora.exclude && !lora.isDeleted)
        .slice(0, maxLoras.value)
        .map((lora) => ({ name: fileIn(LORAS, lora.file_name!), strength: numberOf(lora.strength, 1) })),
      steps: number(params.steps, base.steps),
      cfg: number(params.cfg, base.cfg),
      sampler: SAMPLERS.includes(SAMPLER_NAMES[sampler] ?? sampler.replace(/ /g, '_')) ? (SAMPLER_NAMES[sampler] ?? sampler.replace(/ /g, '_')) : base.sampler,
      scheduler: SCHEDULERS.includes(scheduler) ? scheduler : base.scheduler,
      width: width > 0 && height > 0 ? width : base.width,
      height: width > 0 && height > 0 ? height : base.height,
    },
    undefined,
    recipeTitle(recipe),
  )
}

const title = computed(() => {
  if (picking.value) return t('studio.style.recipe.title')
  if (form.value) return t(editing.value ? 'studio.style.form.editTitle' : 'studio.style.form.newTitle')
  return t(props.task === 'draft' ? 'studio.style.title.draft' : 'studio.style.title.edit')
})

onMounted(loadModels)
</script>

<template>
  <ModalShell :title="title" title-id="studio-style-title" :busy="saving" wide @close="emit('close')">
    <!-- The recipes to fill the form from -->
    <div v-if="picking" class="flex min-h-0 flex-1 flex-col" data-testid="studio-style-recipes">
      <div class="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pb-4">
        <p class="lm-hint mt-0">{{ t('studio.style.recipe.hint') }}</p>
        <div>
          <label class="lm-label" for="studio-style-recipe-search">{{ t('characters.create.recipeSearch') }}</label>
          <input id="studio-style-recipe-search" v-model="query" type="text" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" @keydown.enter.prevent="findRecipes" />
        </div>
        <p v-if="recipeError" class="lm-error-text" role="alert">{{ recipeError }}</p>
        <p v-else-if="recipes && !recipes.length" class="lm-hint" role="status">{{ t('characters.create.recipeNone') }}</p>
        <ul v-else-if="recipes" class="flex flex-col gap-1" :aria-label="t('characters.create.recipe')">
          <li v-for="item in recipes" :key="item.id">
            <button type="button" class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center gap-2 px-3 py-1 text-left text-sm -outline-offset-2 phone:min-h-touch" :data-testid="`studio-style-recipe-${item.id}`" @click="fromRecipe(item)">
              <span class="min-w-0 flex-1 truncate">{{ recipeTitle(item) }}</span>
              <span v-if="item.base_model" class="flex-none text-xs text-muted">{{ item.base_model }}</span>
            </button>
          </li>
        </ul>
        <p v-else class="lm-hint" role="status">{{ t('common.loading') }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn" @click="picking = false">{{ t('studio.style.form.back') }}</button>
      </div>
    </div>

    <!-- The form of one style -->
    <form v-else-if="form && family" class="flex min-h-0 flex-1 flex-col" novalidate data-testid="studio-style-form" @submit.prevent="save">
      <div class="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-4">
        <p v-if="filledFrom" class="flex items-start gap-2 text-sm text-muted" role="status" data-testid="studio-style-filled">
          <AppIcon name="book" :size="16" class="mt-[2px] flex-none" /><span>{{ t('studio.style.recipe.filled', { name: filledFrom }) }}</span>
        </p>
        <div class="grid grid-cols-2 gap-4 phone:grid-cols-1">
          <div class="flex flex-col">
            <label class="lm-label" for="studio-style-name">{{ t('characters.nameLabel') }}</label>
            <input id="studio-style-name" ref="nameField" v-model="form.name" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" maxlength="100" :aria-invalid="touched && !!invalidName" aria-describedby="studio-style-error" data-testid="studio-style-name" />
          </div>
          <div class="flex flex-col">
            <label class="lm-label" for="studio-style-family">{{ t('studio.style.form.family') }}</label>
            <select id="studio-style-family" class="lm-select phone:min-h-touch" :value="form.family" data-testid="studio-style-family" @change="setFamily(($event.target as HTMLSelectElement).value)">
              <option v-for="entry in families" :key="entry.id" :value="entry.id">{{ entry.label }}</option>
            </select>
          </div>
        </div>

        <fieldset class="flex flex-col gap-3">
          <legend class="lm-overline mb-2">{{ t('studio.style.form.models') }}</legend>
          <div v-for="{ part, folder } in parts" :key="part" class="flex flex-col">
            <label class="lm-label" :for="`studio-style-model-${part}`">{{ partLabel(part) }} <span class="font-normal text-muted">({{ folder }})</span></label>
            <select :id="`studio-style-model-${part}`" v-model="form.models[part]" class="lm-select phone:min-h-touch" :data-testid="`studio-style-model-${part}`">
              <option value="">{{ t('studio.style.form.chooseFile') }}</option>
              <option v-if="form.models[part] && !filesOf(folder).includes(form.models[part])" :value="form.models[part]">{{ t('studio.style.form.missingOption', { file: form.models[part] }) }}</option>
              <option v-for="file in filesOf(folder)" :key="file" :value="file">{{ file }}</option>
            </select>
          </div>
        </fieldset>

        <ul v-if="missing.length" class="flex flex-col gap-2 rounded-md bg-sunken p-3 text-sm hairline border-border" role="status" data-testid="studio-style-missing">
          <li v-for="entry in missing" :key="entry.key" class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span class="flex min-w-0 flex-1 items-start gap-2 text-warning"><AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="wrap-anywhere">{{ missingText(entry) }}</span></span>
            <template v-if="entry.download">
              <span v-if="entry.download.file" class="text-xs text-muted wrap-anywhere">{{ t('studio.style.missing.tested', { file: entry.download.file }) }}</span>
              <button v-if="inLibrary(entry.folder)" type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :data-testid="`studio-style-download-${entry.key}`" @click="download = { url: entry.download.url, prefix: prefixOf(entry.folder) }">
                <AppIcon name="download" :size="14" />{{ t('studio.style.missing.download') }}
              </button>
              <a v-else class="lm-btn lm-btn--sm phone:min-h-touch" :href="entry.download.url" target="_blank" rel="noopener noreferrer" :data-testid="`studio-style-page-${entry.key}`">
                <AppIcon name="external" :size="14" />{{ t('studio.style.missing.page') }}
              </a>
            </template>
          </li>
        </ul>

        <fieldset class="flex flex-col gap-2">
          <legend class="lm-overline mb-2">{{ t('studio.style.form.loras') }}</legend>
          <div v-for="(lora, index) in form.loras" :key="index" class="grid grid-cols-[minmax(0,1fr)_6rem_auto] items-end gap-2 phone:grid-cols-[minmax(0,1fr)_5rem_auto]" data-testid="studio-style-lora">
            <div class="flex min-w-0 flex-col">
              <label class="lm-label" :for="`studio-style-lora-${index}`">{{ t('studio.style.form.lora', { index: index + 1 }) }}</label>
              <select :id="`studio-style-lora-${index}`" v-model="lora.name" class="lm-select phone:min-h-touch" :data-testid="`studio-style-lora-${index}`">
                <option value="">{{ t('studio.style.form.chooseFile') }}</option>
                <option v-if="lora.name && !filesOf(LORAS).includes(lora.name)" :value="lora.name">{{ t('studio.style.form.missingOption', { file: lora.name }) }}</option>
                <option v-for="file in filesOf(LORAS)" :key="file" :value="file">{{ file }}</option>
              </select>
            </div>
            <div class="flex flex-col">
              <label class="lm-label" :for="`studio-style-lora-${index}-strength`">{{ t('studio.style.form.strength') }}</label>
              <input :id="`studio-style-lora-${index}-strength`" v-model.number="lora.strength" type="number" class="lm-input phone:min-h-touch" min="-10" max="10" step="0.05" :data-testid="`studio-style-lora-${index}-strength`" />
            </div>
            <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon text-danger phone:min-h-touch phone:min-w-touch" :aria-label="t('studio.style.form.removeLora', { index: index + 1 })" :title="t('studio.style.form.removeLora', { index: index + 1 })" @click="removeLora(index)">
              <AppIcon name="trash" :size="14" />
            </button>
          </div>
          <div class="flex flex-wrap items-center gap-3">
            <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="form.loras.length >= maxLoras" data-testid="studio-style-lora-add" @click="addLora"><AppIcon name="plus" :size="14" />{{ t('studio.style.form.addLora') }}</button>
            <span class="text-xs text-muted">{{ t('studio.style.form.lorasMax', { max: maxLoras }) }}</span>
          </div>
        </fieldset>

        <div class="flex flex-col">
          <label class="lm-label" for="studio-style-positive">{{ t('studio.style.form.positive') }}</label>
          <textarea id="studio-style-positive" v-model="form.positive" class="lm-textarea" rows="2" maxlength="4000" spellcheck="false" aria-describedby="studio-style-words-hint" data-testid="studio-style-positive"></textarea>
        </div>
        <div class="flex flex-col">
          <label class="lm-label" for="studio-style-negative">{{ t('studio.style.form.negative') }}</label>
          <textarea id="studio-style-negative" v-model="form.negative" class="lm-textarea" rows="2" maxlength="4000" spellcheck="false" data-testid="studio-style-negative"></textarea>
          <p id="studio-style-words-hint" class="lm-hint">{{ t('studio.style.form.wordsHint') }}</p>
        </div>

        <fieldset>
          <legend class="lm-overline mb-2">{{ t('studio.style.form.sampling') }}</legend>
          <div class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,9rem),1fr))] gap-3">
            <div v-for="key in numbers" :key="key" class="flex flex-col">
              <label class="lm-label" :for="`studio-style-${key}`">{{ t(`studio.style.form.${key}`) }}</label>
              <input :id="`studio-style-${key}`" type="number" class="lm-input phone:min-h-touch" :min="LIMITS[key].min" :max="LIMITS[key].max" :step="LIMITS[key].step" :value="form[key]" :data-testid="`studio-style-${key}`" @input="setNumber(key, $event)" />
            </div>
            <div class="flex flex-col">
              <label class="lm-label" for="studio-style-sampler">{{ t('studio.style.form.sampler') }}</label>
              <input id="studio-style-sampler" v-model.trim="form.sampler" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" maxlength="60" list="studio-style-samplers" data-testid="studio-style-sampler" />
              <datalist id="studio-style-samplers"><option v-for="name in SAMPLERS" :key="name" :value="name" /></datalist>
            </div>
            <div class="flex flex-col">
              <label class="lm-label" for="studio-style-scheduler">{{ t('studio.style.form.scheduler') }}</label>
              <input id="studio-style-scheduler" v-model.trim="form.scheduler" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" maxlength="60" list="studio-style-schedulers" data-testid="studio-style-scheduler" />
              <datalist id="studio-style-schedulers"><option v-for="name in SCHEDULERS" :key="name" :value="name" /></datalist>
            </div>
          </div>
          <p v-if="family.note" class="lm-hint" data-testid="studio-style-note">{{ family.note }}</p>
        </fieldset>
        <p id="studio-style-error" class="lm-error-text min-h-[1.2em]" role="alert">{{ touched ? (problem ?? '') : '' }}</p>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn mr-auto" :disabled="saving" data-testid="studio-style-back" @click="form = null">{{ t('studio.style.form.back') }}</button>
        <button v-if="task === 'draft'" type="button" class="lm-btn" :disabled="saving" data-testid="studio-style-from-recipe" @click="pickRecipe"><AppIcon name="book" :size="16" />{{ t('studio.style.recipe.open') }}</button>
        <button type="submit" class="lm-btn lm-btn--primary" :disabled="saving" data-testid="studio-style-save">{{ saving ? t('common.loading') : t('common.save') }}</button>
      </div>
    </form>

    <!-- The styles of this task -->
    <div v-else class="flex min-h-0 flex-1 flex-col" data-testid="studio-style-list">
      <div class="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-5 pb-4">
        <p class="lm-hint mt-0">{{ t(task === 'draft' ? 'studio.style.hint.draft' : 'studio.style.hint.edit') }}</p>
        <StateBlock v-if="!families.length" kind="missing" :title="t('studio.style.noFamilies')" :message="t('studio.style.noFamiliesMessage')" compact />
        <StateBlock v-else-if="!styles.length" kind="empty" icon="sliders" :title="t('studio.style.emptyTitle')" :message="t(task === 'draft' ? 'studio.style.emptyMessage.draft' : 'studio.style.emptyMessage.edit')" compact />
        <ul v-else class="flex flex-col gap-2" :aria-label="title">
          <li v-for="style in styles" :key="style.id" class="flex flex-col gap-2 rounded-md p-3 hairline" :class="style.id === chosen ? 'border-accent bg-accent-soft' : 'border-border'" :data-testid="`studio-style-${style.id}`" :data-chosen="style.id === chosen || undefined">
            <div class="flex flex-wrap items-center gap-2">
              <p class="flex min-w-0 flex-1 flex-col phone:basis-full">
                <span class="flex flex-wrap items-center gap-2 font-medium wrap-anywhere">{{ style.name }}<span v-if="style.id === chosen" class="lm-badge"><AppIcon name="check" :size="12" />{{ t('studio.style.chosen') }}</span></span>
                <span class="text-xs text-muted wrap-anywhere">{{ familyOf(style.family)?.label ?? style.family }} · {{ modelOf(style) }} · {{ t('studio.style.size', { width: style.width, height: style.height }) }}</span>
              </p>
              <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :class="style.id === chosen ? '' : 'lm-btn--primary'" :disabled="style.id === chosen" :aria-label="t('studio.style.useName', { name: style.name })" :data-testid="`studio-style-${style.id}-use`" @click="studio.choose(task, style.id)">{{ t('studio.style.use') }}</button>
              <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :aria-label="t('studio.style.editName', { name: style.name })" :data-testid="`studio-style-${style.id}-edit`" @click="edit(style)"><AppIcon name="pencil" :size="14" />{{ t('studio.style.edit') }}</button>
              <button type="button" class="lm-btn lm-btn--ghost lm-btn--sm text-danger phone:min-h-touch" :aria-label="t('studio.style.removeName', { name: style.name })" :data-testid="`studio-style-${style.id}-remove`" @click="remove(style)"><AppIcon name="trash" :size="14" />{{ t('studio.style.remove') }}</button>
            </div>
            <ul v-if="missingOf(style).length" class="flex flex-col gap-1 text-sm text-warning" role="status" :data-testid="`studio-style-${style.id}-missing`">
              <li v-for="entry in missingOf(style)" :key="entry.key" class="flex items-start gap-2"><AppIcon name="alert" :size="16" class="mt-[2px] flex-none" /><span class="wrap-anywhere">{{ missingText(entry) }}</span></li>
            </ul>
          </li>
        </ul>
      </div>
      <div class="lm-dialog-footer">
        <button type="button" class="lm-btn mr-auto" @click="emit('close')">{{ t('common.close') }}</button>
        <button v-if="task === 'draft'" type="button" class="lm-btn" :disabled="!families.length" data-testid="studio-style-from-recipe" @click="pickRecipe"><AppIcon name="book" :size="16" />{{ t('studio.style.recipe.open') }}</button>
        <button type="button" class="lm-btn lm-btn--primary" :disabled="!families.length" data-testid="studio-style-new" @click="startNew"><AppIcon name="plus" :size="16" />{{ t('studio.style.new') }}</button>
      </div>
    </div>

    <DownloadDialog v-if="download" :prefix="download.prefix" :initial-input="download.url" @close="onDownloadClosed" />
  </ModalShell>
</template>
