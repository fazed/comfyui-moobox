<script setup lang="ts">
/**
 * The base of a character: how the body shows without an outfit, nude or in a plain grey base layer. It is what "No
 * outfit" gives in a workflow. The manager refuses a nude base for a character whose texts name someone who is no adult.
 *
 * With `character` and `state` it saves the choice of that character of the library. With `base` alone it reports the
 * choice as `update`, as the Look step of the Studio uses it; `options` then names the bases that can be chosen.
 */
import { computed, ref } from 'vue'
import type { Character, CharacterBase, CharacterBuild } from '@/api/characters'
import type { CharactersState } from '@/composables/useCharacters'
import { t } from '@/i18n'

const props = defineProps<{ build: CharacterBuild; character?: Character; state?: CharactersState; base?: CharacterBase; options?: CharacterBase[]; hint?: string }>()
const emit = defineEmits<{ update: [base: CharacterBase] }>()

const value = computed<CharacterBase>(() => props.base ?? props.character?.base ?? '')
const choices = computed(() => [{ id: '' as const, label: t('characters.base.none') }, ...props.build.bases].filter((option) => !props.options || props.options.includes(option.id)))

// A refused choice leaves the radio the browser checked; drawing the group again shows the stored one.
const drawn = ref(0)

async function choose(base: CharacterBase): Promise<void> {
  if (!props.state) emit('update', base)
  else if (!(await props.state.setBase(base))) drawn.value++
}
</script>

<template>
  <section class="flex min-w-0 flex-col gap-2" aria-labelledby="character-base-title" data-testid="character-base">
    <div class="flex flex-wrap items-center gap-2">
      <h3 id="character-base-title" class="lm-overline">{{ t('characters.base.title') }}</h3>
      <span class="flex-1" aria-hidden="true"></span>
      <slot name="actions" />
    </div>
    <div :key="drawn" class="flex flex-wrap gap-x-4 gap-y-1" role="radiogroup" aria-labelledby="character-base-title">
      <label v-for="option in choices" :key="option.id" class="lm-check text-sm phone:min-h-touch">
        <input type="radio" name="character-base" :value="option.id" :checked="value === option.id" :data-testid="`character-base-${option.id || 'none'}`" @change="choose(option.id)" />
        {{ option.label }}
      </label>
    </div>
    <p class="lm-hint">{{ hint || t(value === 'nude' ? 'characters.base.nudeHint' : value ? 'characters.base.layerHint' : 'characters.base.hint') }}</p>
  </section>
</template>
