<script setup lang="ts">
/**
 * Step 1 of the Studio: the look of the character. Every field edits the look of the design through `setLook`, which
 * the store saves by itself. The tags are chips with suggestions from the tag catalog, when one is built. Roll fills
 * the parts that are not locked with a random choice, for ideas; the locks live here and are not stored.
 * The name of the character is the name of the design, above the steps.
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import AppIcon from '../AppIcon.vue'
import CharacterBase from '../CharacterBase.vue'
import CharacterBuild from '../CharacterBuild.vue'
import CharacterPalette from '../CharacterPalette.vue'
import CharacterTextField from '../CharacterTextField.vue'
import StudioLookLock from './StudioLookLock.vue'
import StudioLookLoras from './StudioLookLoras.vue'
import StudioLookStartDialog from './StudioLookStartDialog.vue'
import StudioLookTags from './StudioLookTags.vue'
import { CHARACTER_FIGURES, type CharacterBase as Base, type CharacterProportions } from '@/api/characters'
import { TAG_MIN_POSTS_DEFAULT, tagsApi, type TagFormatOptions } from '@/api/tags'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import type { StudioStore } from '@/composables/useStudio'
import { bodySwatches, COLOUR_WORDS, outfitSwatches, shadeOf, SKIN_WORDS, withColour, withColourWord } from '@/utils/characterColours'
import { CHARACTER_MAX_NAME, CHARACTER_MAX_TEXT } from '@/utils/characters'
import { BASE_LAYERS, blankLook, type StudioLook, type StudioOutfit } from '@/utils/studio'
import { formatTag } from '@/utils/tagFormat'
import { t } from '@/i18n'

const props = defineProps<{ studio: StudioStore }>()

const { confirm } = useConfirm()
const toasts = useToasts()

const look = computed(() => props.studio.state.value.look)
const build = computed(() => props.studio.build.value)
const style = computed(() => props.studio.style.value)
const set = (patch: Partial<StudioLook>) => props.studio.setLook({ ...look.value, ...patch })
const setOutfit = (patch: Partial<StudioOutfit>) => look.value.outfit && set({ outfit: { ...look.value.outfit, ...patch } })

// --- The tag catalog ---------------------------------------------------------

/** Whether a tag catalog is built: the tag fields suggest, and Roll knows clothing tags. */
const catalog = ref(false)
const format = ref<TagFormatOptions>({ spaces: true, escape: true })
let mounted = true

onMounted(async () => {
  const [status, options] = await Promise.all([tagsApi.status().catch(() => null), tagsApi.format().catch(() => null)])
  if (!mounted) return
  catalog.value = status?.state === 'ready' || status?.state === 'outdated'
  if (options) format.value = options
})
onBeforeUnmount(() => (mounted = false))

// --- The LoRA files of ComfyUI -------------------------------------------------

/** ComfyUI was asked for its LoRA files: only then one can be called missing. */
const lorasListed = ref(false)
watch(
  () => props.studio.comfy.value,
  async (answers) => {
    if (!answers || lorasListed.value) return
    await props.studio.loadModels(['loras'])
    lorasListed.value = true
  },
  { immediate: true },
)

/** How long a tag field may become: the body and the other tags go to the manager as one text. */
const room = (other: string) => CHARACTER_MAX_TEXT - (other ? other.length + 2 : 0)

// --- Colours, proportions, base and outfit -----------------------------------

const BASES: Base[] = ['nude', ...BASE_LAYERS]
const bodyColours = computed(() => bodySwatches(look.value.face, look.value.body, look.value.palette))
const outfitColours = computed(() => (look.value.outfit ? outfitSwatches(look.value.outfit.tags, look.value.outfit.palette) : []))

const setColour = (part: string, colour: string | null) => set({ palette: withColour(look.value.palette, part, colour) })
const setOutfitColour = (part: string, colour: string | null) => setOutfit({ palette: withColour(look.value.outfit!.palette, part, colour) })

/** The outfit that was typed before "No outfit" was chosen, so the choice can be taken back. */
let kept: StudioOutfit | null = null

function wear(on: boolean): void {
  if (on === !!look.value.outfit) return
  if (!on) kept = look.value.outfit
  set({ outfit: on ? (kept ?? blankLook().outfit) : null })
}

// --- Start from --------------------------------------------------------------

const starting = ref(false)

const filled = (value: StudioLook) =>
  [value.face, value.body, value.extra, ...value.loras.map((lora) => lora.name), value.description, value.negative, value.outfit?.tags, value.outfit?.description].some((text) => text?.trim()) || Object.keys(value.proportions.measures).length > 0

async function startFrom(next: StudioLook, sorted: boolean): Promise<void> {
  starting.value = false
  if (filled(look.value) && !(await confirm({ title: t('studio.look.start.replaceTitle'), message: t('studio.look.start.replaceMessage'), confirmLabel: t('studio.look.start.replace') }))) return
  kept = null
  props.studio.setLook(next)
  if (!sorted) toasts.warning(t('characters.create.noCatalog'))
}

// --- Roll --------------------------------------------------------------------

const PARTS = ['colours', 'proportions', 'base', 'outfit'] as const
type Part = (typeof PARTS)[number]
const locks = reactive<Record<Part, boolean>>({ colours: false, proportions: false, base: false, outfit: false })
const rolling = ref(false)

/** How many clothing tags a rolled outfit gets, out of the most used ones of the catalog. */
const ROLLED_CLOTHES = 3

const oneOf = <T,>(list: readonly T[]): T => list[Math.floor(Math.random() * list.length)]
const shadeWord = () => oneOf(COLOUR_WORDS)
const skinShade = (word: string) => bodySwatches('', `${word} skin`, {}).find((swatch) => swatch.part === 'skin')?.colour ?? ''

function rolledProportions(current: CharacterProportions): CharacterProportions {
  const figure = current.figure || oneOf(CHARACTER_FIGURES)
  const part = build.value!.figures[figure]
  const steps = part.groups.flat().map((measure) => [measure, oneOf(part.measures[measure].steps).id] as const)
  return { figure, measures: Object.fromEntries(steps.filter(([measure, step]) => step !== part.measures[measure].average)) }
}

/** Another colour word for every part the tags name with one, and a colour for hair, eyes and skin when they name none. */
function rolledBody(value: StudioLook): Pick<StudioLook, 'face' | 'body' | 'palette'> {
  let { face, body, palette } = value
  for (const swatch of bodySwatches(face, body, palette)) {
    const skin = swatch.part === 'skin'
    const word = skin ? oneOf(SKIN_WORDS) : shadeWord()
    if (!swatch.word) {
      palette = withColour(palette, swatch.part, skin ? skinShade(word) : shadeOf(word))
      continue
    }
    const next = { face: withColourWord(face, swatch.part, word), body: withColourWord(body, swatch.part, word) }
    // A tag that is a colour word alone, as `tan`, would stop naming its part with another word: it stays.
    if (bodySwatches(next.face, next.body, {}).find((entry) => entry.part === swatch.part)?.word !== word) continue
    ;({ face, body } = next)
    palette = withColour(palette, swatch.part, null)
  }
  return { face, body, palette }
}

function rolledOutfitColours(outfit: StudioOutfit): StudioOutfit {
  let { tags, palette } = outfit
  for (const swatch of outfitSwatches(tags, palette)) {
    tags = withColourWord(tags, swatch.part, shadeWord())
    palette = withColour(palette, swatch.part, null)
  }
  return { ...outfit, tags, palette }
}

/** Clothing tags out of the most used ones of the tag catalog; null when it does not answer. */
async function rolledClothes(): Promise<string | null> {
  try {
    const { items } = await tagsApi.search({ q: '', category: 'general', sort: 'popular', favorites: false, min_posts: TAG_MIN_POSTS_DEFAULT, offset: 0, slot: 'clothing' })
    const left = items.map((item) => formatTag(item.name, format.value))
    const taken: string[] = []
    while (left.length && taken.length < ROLLED_CLOTHES) taken.push(...left.splice(Math.floor(Math.random() * left.length), 1))
    return taken.length ? taken.join(', ') : null
  } catch {
    return null
  }
}

async function roll(): Promise<void> {
  if (rolling.value) return
  rolling.value = true
  try {
    const clothes = catalog.value && !locks.outfit && look.value.outfit ? await rolledClothes() : null
    let next = look.value
    if (!locks.proportions && build.value) next = { ...next, proportions: rolledProportions(next.proportions) }
    if (!locks.base) next = { ...next, base: oneOf(BASE_LAYERS.filter((layer) => !build.value || build.value.bases.some((base) => base.id === layer))) ?? next.base }
    if (!locks.outfit && next.outfit && clothes) next = { ...next, outfit: { ...next.outfit, tags: clothes, palette: {} } }
    if (!locks.colours) {
      next = { ...next, ...rolledBody(next) }
      if (!locks.outfit && next.outfit) next = { ...next, outfit: rolledOutfitColours(next.outfit) }
    }
    props.studio.setLook(next)
  } finally {
    rolling.value = false
  }
}

const lockOf = (part: Part) => ({ part: t(`studio.look.part.${part}`), locked: locks[part] })
const styleModel = computed(() => (style.value ? (style.value.models.model ?? Object.values(style.value.models)[0] ?? '') : ''))
</script>

<template>
  <section class="lm-panel flex min-w-0 flex-col gap-5 p-4 phone:p-3" aria-labelledby="studio-look-title" data-testid="studio-look">
    <header class="flex flex-col gap-1">
      <div class="flex flex-wrap items-center gap-2">
        <h2 id="studio-look-title" class="min-w-0 flex-1 text-xl phone:basis-full">{{ t('studio.look.title') }}</h2>
        <button type="button" class="lm-btn phone:min-h-touch" data-testid="studio-look-start-open" @click="starting = true"><AppIcon name="user" :size="16" />{{ t('studio.look.start.open') }}</button>
        <button type="button" class="lm-btn phone:min-h-touch" :disabled="rolling" :title="t('studio.look.roll.hint')" data-testid="studio-look-roll" @click="roll"><AppIcon name="dice" :size="16" />{{ t('studio.look.roll') }}</button>
        <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" data-testid="studio-look-next" @click="studio.setStep('drafts')">{{ t('studio.look.next') }}<AppIcon name="chevronRight" :size="16" /></button>
      </div>
      <p class="lm-hint mt-0">{{ t('studio.look.roll.hint') }}</p>
    </header>

    <div class="grid grid-cols-2 gap-4 phone:grid-cols-1">
      <StudioLookTags id="studio-look-face" :label="t('characters.field.face')" :hint="t('characters.field.face.hint')" :value="look.face" :max="CHARACTER_MAX_TEXT" :suggest="catalog" category="all" :format="format" @update="set({ face: $event })" />
      <StudioLookTags id="studio-look-body" :label="t('characters.field.body')" :hint="t('characters.field.body.hint')" :value="look.body" :max="room(look.extra)" :suggest="catalog" group="appearance" :format="format" @update="set({ body: $event })" />
      <StudioLookTags id="studio-look-extra" class="col-span-full" :label="t('studio.look.extra')" :hint="t('studio.look.extra.hint')" :value="look.extra" :max="room(look.body)" :suggest="catalog" category="all" :format="format" @update="set({ extra: $event })" />
    </div>
    <p class="lm-hint -mt-3" data-testid="studio-look-weight-hint">{{ t('studio.look.tags.weightUse') }}</p>
    <p v-if="!catalog" class="lm-hint -mt-3" data-testid="studio-look-no-catalog">{{ t('studio.look.tags.noCatalog') }}</p>

    <div class="flex flex-col gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <h3 class="lm-overline">{{ t('characters.colours.title') }}</h3>
        <span class="flex-1" aria-hidden="true"></span>
        <StudioLookLock v-bind="lockOf('colours')" data-testid="studio-look-lock-colours" @toggle="locks.colours = !locks.colours" />
      </div>
      <CharacterPalette id="studio-look-colours" :label="t('characters.colours.body')" :swatches="bodyColours" :hint="t('characters.colours.hint')" @update="setColour" />
    </div>

    <template v-if="build">
      <CharacterBuild :build="build" :proportions="look.proportions" @update="set({ proportions: $event })">
        <template #actions><StudioLookLock v-bind="lockOf('proportions')" data-testid="studio-look-lock-proportions" @toggle="locks.proportions = !locks.proportions" /></template>
      </CharacterBuild>
      <CharacterBase :build="build" :base="look.base" :options="BASES" :hint="t(look.base === 'nude' ? 'studio.look.base.nudeHint' : 'studio.look.base.layerHint')" @update="set({ base: $event })">
        <template #actions><StudioLookLock v-bind="lockOf('base')" data-testid="studio-look-lock-base" @toggle="locks.base = !locks.base" /></template>
      </CharacterBase>
    </template>

    <section class="flex min-w-0 flex-col gap-3" aria-labelledby="studio-look-outfit-title" data-testid="studio-look-outfit">
      <div class="flex flex-wrap items-center gap-2">
        <h3 id="studio-look-outfit-title" class="lm-overline">{{ t('studio.look.outfit') }}</h3>
        <span class="flex-1" aria-hidden="true"></span>
        <StudioLookLock v-if="look.outfit" v-bind="lockOf('outfit')" data-testid="studio-look-lock-outfit" @toggle="locks.outfit = !locks.outfit" />
      </div>
      <div class="lm-seg max-w-[28rem]" role="radiogroup" aria-labelledby="studio-look-outfit-title">
        <label>
          <input type="radio" class="peer sr-only" name="studio-look-wear" :checked="!!look.outfit" data-testid="studio-look-outfit-on" @change="wear(true)" />
          <span class="lm-seg__opt whitespace-nowrap phone:min-h-touch">{{ t('studio.look.outfit.some') }}</span>
        </label>
        <label>
          <input type="radio" class="peer sr-only" name="studio-look-wear" :checked="!look.outfit" data-testid="studio-look-outfit-none" @change="wear(false)" />
          <span class="lm-seg__opt whitespace-nowrap phone:min-h-touch">{{ t('studio.look.outfit.none') }}</span>
        </label>
      </div>
      <template v-if="look.outfit">
        <div class="flex max-w-[24rem] flex-col">
          <label class="lm-label" for="studio-look-outfit-name">{{ t('studio.look.outfit.name') }}</label>
          <input id="studio-look-outfit-name" class="lm-input phone:min-h-touch" autocomplete="off" spellcheck="false" :maxlength="CHARACTER_MAX_NAME" :value="look.outfit.name" data-testid="studio-look-outfit-name" @input="setOutfit({ name: ($event.target as HTMLInputElement).value })" />
        </div>
        <StudioLookTags id="studio-look-outfit-tags" :label="t('characters.outfit.tags')" :value="look.outfit.tags" :max="CHARACTER_MAX_TEXT" :suggest="catalog" group="clothing" :format="format" @update="setOutfit({ tags: $event })" />
        <CharacterPalette v-if="outfitColours.length" id="studio-look-outfit-colours" :label="t('characters.colours.outfit')" :swatches="outfitColours" @update="setOutfitColour" />
        <CharacterTextField id="studio-look-outfit-description" :label="t('characters.outfit.description')" :hint="t('characters.outfit.description.hint')" :value="look.outfit.description" :rows="2" :max="CHARACTER_MAX_TEXT" @input="setOutfit({ description: $event })" />
      </template>
      <p v-else class="lm-hint" data-testid="studio-look-outfit-hint">{{ t('studio.look.outfit.noneHint') }}</p>
    </section>

    <div class="flex flex-col gap-4">
      <CharacterTextField id="studio-look-description" :label="t('characters.field.description')" :hint="t('characters.field.description.hint')" :value="look.description" :max="CHARACTER_MAX_TEXT" @input="set({ description: $event })" />
      <CharacterTextField id="studio-look-negative" :label="t('characters.field.negative')" :hint="t('characters.field.negative.hint')" :value="look.negative" :rows="2" :max="CHARACTER_MAX_TEXT" @input="set({ negative: $event })" />
    </div>

    <StudioLookLoras
      :loras="look.loras"
      :of-style="style?.loras ?? []"
      :max="studio.engines.value?.limits.loras ?? 0"
      :files="studio.models.value.loras ?? []"
      :ready="lorasListed"
      :offline="studio.comfy.value === false"
      @update="set({ loras: $event })"
    />

    <section class="flex min-w-0 flex-col gap-2" aria-labelledby="studio-look-style-title" data-testid="studio-look-style">
      <h3 id="studio-look-style-title" class="lm-overline">{{ t('studio.look.style') }}</h3>
      <div class="flex flex-wrap items-center gap-3 rounded-md bg-sunken p-3 hairline border-border">
        <p v-if="style" class="flex min-w-0 flex-1 flex-col text-sm">
          <span class="font-medium wrap-anywhere">{{ style.name }}</span>
          <span class="text-xs text-muted wrap-anywhere">{{ styleModel }} · {{ t('studio.style.size', { width: style.width, height: style.height }) }}</span>
        </p>
        <p v-else class="min-w-0 flex-1 text-sm text-muted">{{ t('studio.look.style.none') }}</p>
        <button type="button" class="lm-btn phone:min-h-touch" data-testid="studio-look-style-open" @click="studio.wanted.value = 'draft'"><AppIcon name="sliders" :size="16" />{{ t('studio.look.style.open') }}</button>
      </div>
      <p class="lm-hint">{{ t('studio.look.style.hint') }}</p>
    </section>

    <div class="flex justify-end">
      <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" @click="studio.setStep('drafts')">{{ t('studio.look.next') }}<AppIcon name="chevronRight" :size="16" /></button>
    </div>

    <StudioLookStartDialog v-if="starting" :loras="studio.models.value.loras" @close="starting = false" @use="startFrom" />
  </section>
</template>
