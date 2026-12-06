<script setup lang="ts">
/**
 * Theme, density, text size and highlight colour, used by the rail popover, the phone "More" sheet and Settings.
 * Sections follow the concept's appearance popover: a heading, an optional one-line explanation, then the control;
 * hairlines between sections. With `rows` (Settings) each section is a settings row: text left, control right.
 */
import { computed } from 'vue'
import { useTheme, type Density } from '@/composables/useTheme'
import { TEXT_SCALES, useAppearance, type TextScale } from '@/composables/useAppearance'
import { useAppearanceSync } from '@/composables/useAppearanceSync'
import { BUILTIN_SURFACES, DEFAULT_HIGHLIGHT, HIGHLIGHT_PRESETS, resolveHighlight } from '@/themes/highlight'
import { DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME, SYSTEM_THEME } from '@/themes/registry'
import { t } from '@/i18n'

const props = defineProps<{ rows?: boolean }>()
const { choice, density, available, activeTheme, setTheme, setDensity } = useTheme()
const { highlight, scale, setHighlight, setScale } = useAppearance()
const { enabled: syncEnabled, setEnabled: setSync } = useAppearanceSync()
const densities: Density[] = ['comfortable', 'compact']
// Built-in themes and System share one segmented strip; user themes follow as a list.
const builtinChoices = computed(() => [
  ...[DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME].flatMap((id) => available.value.filter((theme) => theme.id === id)),
  { id: SYSTEM_THEME, label: t('theme.system'), description: undefined },
])
const userThemes = computed(() => available.value.filter((theme) => theme.source === 'user'))
const SCALE_PX: Record<TextScale, number> = { s: 14, m: 16, l: 18, xl: 20 }
// Swatches show the colour as it applies to the active scheme (after the contrast clamp).
const resolved = (id: string) => resolveHighlight(id, activeTheme.value.scheme, BUILTIN_SURFACES[activeTheme.value.scheme]).accent
const swatches = computed(() => HIGHLIGHT_PRESETS.map((preset) => ({ id: preset.id, color: resolved(preset.id) })))
const isCustom = computed(() => highlight.value.startsWith('#'))
const customValue = computed(() => (isCustom.value ? highlight.value : resolved(highlight.value)))
// A custom colour the contrast clamp changed: say what it became.
const adjusted = computed(() => (isCustom.value && resolved(highlight.value) !== highlight.value.toLowerCase() ? resolved(highlight.value) : ''))
const name = `theme-${Math.random().toString(36).slice(2, 8)}`
const sectionClass = computed(() =>
  props.rows
    ? 'grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,22rem)] items-start gap-x-6 gap-y-2 hairline-t border-border px-4 py-3 first:border-t-0 tablet:grid-cols-1'
    : 'min-w-0 hairline-t border-border pt-4 first:border-t-0 first:pt-0',
)
const syncClass = computed(() =>
  props.rows ? 'grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-6 hairline-t border-border px-4 py-3' : 'flex min-w-0 items-start gap-3 hairline-t border-border pt-4',
)
const headingClass = computed(() => (props.rows ? 'text-sm font-medium' : 'mb-2 font-bold'))
const descClass = computed(() => (props.rows ? 'mt-1 text-xs text-muted' : '-mt-1 mb-3 text-sm leading-tight text-muted'))
</script>

<template>
  <div class="flex flex-col" :class="rows ? '' : 'gap-4'">
    <div role="group" :aria-labelledby="`${name}-theme`" :class="sectionClass">
      <p :id="`${name}-theme`" :class="headingClass">{{ t('theme.label') }}</p>
      <div class="min-w-0">
        <div class="lm-seg">
          <label v-for="theme in builtinChoices" :key="theme.id" :title="theme.description">
            <input type="radio" class="peer sr-only" :name="name" :checked="choice === theme.id" @change="setTheme(theme.id)" />
            <span class="lm-seg__opt">{{ theme.label }}</span>
          </label>
        </div>
        <label v-for="theme in userThemes" :key="theme.id" class="lm-row mt-1 flex cursor-pointer items-center gap-2 px-2 py-1" :title="theme.description">
          <input type="radio" class="m-0 accent-accent" :name="name" :checked="choice === theme.id" @change="setTheme(theme.id)" />
          <!-- The swatch carries data-theme itself, so it renders with that theme's tokens. -->
          <span class="inline-grid size-[18px] place-items-center rounded-pill hairline border-border-strong bg-page" :data-theme="theme.id" aria-hidden="true">
            <span class="size-[8px] rounded-pill bg-accent"></span>
          </span>
          <span class="min-w-0 flex-1 truncate">{{ theme.label }}</span>
          <span class="lm-badge">{{ t('theme.user') }}</span>
        </label>
      </div>
    </div>
    <div role="group" :aria-labelledby="`${name}-density`" :class="sectionClass">
      <p :id="`${name}-density`" :class="headingClass">{{ t('theme.density') }}</p>
      <div class="lm-seg">
        <label v-for="value in densities" :key="value">
          <input type="radio" :name="`${name}-density`" :checked="density === value" class="peer sr-only" @change="setDensity(value)" />
          <span class="lm-seg__opt">{{ t(value === 'compact' ? 'theme.compact' : 'theme.comfortable') }}</span>
        </label>
      </div>
    </div>
    <div role="group" :aria-labelledby="`${name}-scale`" :class="sectionClass">
      <div>
        <p :id="`${name}-scale`" :class="headingClass">{{ t('appearance.textSize') }}</p>
        <p :class="descClass">{{ t('appearance.textSize.desc') }}</p>
      </div>
      <div class="min-w-0">
        <div class="lm-seg">
          <label v-for="value in TEXT_SCALES" :key="value" :title="t(`appearance.scale.${value}Label`)">
            <input
              type="radio"
              :name="`${name}-scale`"
              :checked="scale === value"
              :aria-label="t(`appearance.scale.${value}Label`)"
              class="peer sr-only"
              @change="setScale(value)"
            />
            <span class="lm-seg__opt" aria-hidden="true">{{ t(`appearance.scale.${value}`) }}</span>
          </label>
        </div>
        <p class="lm-hint mt-2">{{ t('appearance.textSize.hint', { px: SCALE_PX[scale] }) }}</p>
      </div>
    </div>
    <div role="group" :aria-labelledby="`${name}-highlight`" :class="sectionClass">
      <div>
        <p :id="`${name}-highlight`" :class="headingClass">{{ t('appearance.highlight') }}</p>
        <p :class="descClass">{{ t('appearance.highlight.desc') }}</p>
      </div>
      <div class="min-w-0">
        <div class="mb-3 grid grid-cols-4 gap-3">
          <label v-for="swatch in swatches" :key="swatch.id" class="grid cursor-pointer justify-items-center gap-1" :title="t(`appearance.highlight.${swatch.id}`)">
            <input
              type="radio"
              :name="`${name}-highlight`"
              :checked="highlight === swatch.id"
              :aria-label="t(`appearance.highlight.${swatch.id}`)"
              class="peer sr-only"
              @change="setHighlight(swatch.id)"
            />
            <span
              class="block size-[2.25rem] rounded-pill hairline border-border-strong outline-offset-2 peer-checked:outline-2 peer-checked:outline-fg peer-focus-visible:focus-ring"
              :style="{ backgroundColor: swatch.color }"
              aria-hidden="true"
            ></span>
            <span class="text-xs text-muted peer-checked:text-fg" aria-hidden="true">{{ t(`appearance.highlight.${swatch.id}`) }}</span>
          </label>
        </div>
        <div class="flex items-center gap-2">
          <label :for="`${name}-custom`" class="min-w-0 flex-1 cursor-pointer text-sm text-muted">{{ t('appearance.highlight.custom') }}</label>
          <input
            :id="`${name}-custom`"
            type="color"
            class="h-[1.75rem] w-[2.25rem] flex-none cursor-pointer rounded-md hairline border-border-strong bg-transparent p-0"
            :value="customValue"
            @input="setHighlight(($event.target as HTMLInputElement).value)"
          />
          <button type="button" class="lm-btn lm-btn--sm lm-btn--ghost text-muted" :disabled="highlight === DEFAULT_HIGHLIGHT" @click="setHighlight(DEFAULT_HIGHLIGHT)">
            {{ t('appearance.highlight.reset') }}
          </button>
        </div>
        <p v-if="adjusted" class="lm-hint flex items-center gap-2" role="status" data-testid="highlight-adjusted">
          <span class="size-[12px] flex-none rounded-pill hairline border-border-strong" :style="{ backgroundColor: adjusted }" aria-hidden="true"></span>
          {{ t('appearance.highlight.adjusted', { color: adjusted }) }}
        </p>
        <p class="lm-hint">{{ t('appearance.highlight.note') }}</p>
      </div>
    </div>
    <div :class="syncClass">
      <label :for="`${name}-sync`" class="min-w-0 flex-1 cursor-pointer">
        <span class="block" :class="headingClass">{{ t('appearance.sync') }}</span>
        <span class="block" :class="descClass">{{ t('appearance.sync.desc') }}</span>
      </label>
      <input :id="`${name}-sync`" type="checkbox" role="switch" class="lm-switch mt-[2px]" :checked="syncEnabled" data-testid="appearance-sync" @change="setSync(($event.target as HTMLInputElement).checked)" />
    </div>
  </div>
</template>
