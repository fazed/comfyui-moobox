<script setup lang="ts">
/** The lock of one part of the look: a locked part is left alone by Roll. The locks are not stored. */
import AppIcon from '../AppIcon.vue'
import { t } from '@/i18n'

defineProps<{ part: string; locked: boolean }>()
defineEmits<{ toggle: [] }>()
</script>

<template>
  <button
    type="button"
    class="lm-btn lm-btn--ghost lm-btn--sm phone:min-h-touch"
    :class="locked ? 'text-accent' : ''"
    :aria-pressed="locked"
    :aria-label="t('studio.look.lock.label', { part })"
    :title="t(locked ? 'studio.look.lock.onHint' : 'studio.look.lock.offHint')"
    @click="$emit('toggle')"
  >
    <AppIcon :name="locked ? 'lock' : 'unlock'" :size="14" />{{ t(locked ? 'studio.look.lock.on' : 'studio.look.lock.off') }}
  </button>
</template>
