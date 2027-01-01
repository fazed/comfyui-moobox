<script setup lang="ts">
/** "Copy from Preset Stack": pick a stack; its LoRAs that the character does not have yet are added (`pick`). */
import { computed, onMounted, ref } from 'vue'
import ModalShell from './ModalShell.vue'
import { stacksApi, type StackSummary } from '@/api/stacks'
import { listStacks } from '@/utils/stacks'
import { t } from '@/i18n'

const emit = defineEmits<{ close: []; pick: [stack: StackSummary] }>()

const stacks = ref<StackSummary[] | null>(null)
const error = ref<string | null>(null)
const query = ref('')
const shown = computed(() => listStacks(stacks.value ?? [], 'name', { query: query.value }))

onMounted(async () => {
  try {
    stacks.value = await stacksApi.list()
  } catch (err) {
    error.value = t('stacks.loadFailed', { error: (err as Error).message })
  }
})
</script>

<template>
  <ModalShell :title="t('characters.loras.copyTitle')" title-id="character-stack-title" @close="emit('close')">
    <div class="flex min-h-0 flex-1 flex-col gap-3 px-5 pb-5" data-testid="character-stack-dialog">
      <p class="text-sm text-muted">{{ t('characters.loras.copyHint') }}</p>
      <input v-model="query" type="text" class="lm-input phone:min-h-touch" autocomplete="off" :aria-label="t('characters.loras.copyFilter')" :placeholder="t('stacks.filterPlaceholder')" />
      <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
      <p v-else-if="!stacks" class="lm-hint" role="status">{{ t('stacks.picker.loading') }}</p>
      <p v-else-if="!shown.length" class="lm-hint" role="status">{{ t('characters.loras.copyNone') }}</p>
      <ul v-else class="flex max-h-[20rem] min-h-0 flex-col gap-1 overflow-y-auto" :aria-label="t('stacks.list')">
        <li v-for="stack in shown" :key="stack.id">
          <button type="button" class="lm-row lm-row--nav flex min-h-control w-full cursor-pointer items-center gap-2 px-3 py-1 text-left text-sm -outline-offset-2 phone:min-h-touch" :disabled="!stack.count" @click="emit('pick', stack)">
            <span class="min-w-0 flex-1 truncate">{{ stack.name }}</span>
            <span class="flex-none text-xs text-muted tabular-nums">{{ t('stacks.count', { count: stack.count }) }}</span>
          </button>
        </li>
      </ul>
    </div>
  </ModalShell>
</template>
