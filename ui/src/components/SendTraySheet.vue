<script setup lang="ts">
/**
 * The send tray (rail button, see useSendTray.ts) on the Reka Sheet: focus
 * trap, inert background and focus return come from the primitive. Each staged
 * LoRA has a strength field, its trigger words as toggles and a remove button;
 * the live preview shows the exact code that Append / Replace send in one
 * `sendCode` call (Copy copies it). "Save as preset stack" opens the shared
 * stack picker with the tray's LoRAs and strengths. A side sheet, a bottom
 * sheet on phones.
 */
import { computed } from 'vue'
import { useMediaQuery } from '@vueuse/core'
import AppIcon from './AppIcon.vue'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { useAppSettings } from '@/composables/useAppSettings'
import { copyText, useToasts } from '@/composables/useFeedback'
import { buildTrayCode, useSendTray } from '@/composables/useSendTray'
import { useSendToWorkflow } from '@/composables/useSendToWorkflow'
import { useStackPicker } from '@/composables/useStacks'
import { stackEntryOf } from '@/utils/stacks'
import { loraStrengths, type SendMode } from '@/utils/workflow'
import { t } from '@/i18n'

const emit = defineEmits<{ close: [] }>()

const isPhone = useMediaQuery('(max-width: 720px)')
const tray = useSendTray()
const toasts = useToasts()
const workflow = useSendToWorkflow()
// The syntax format setting (legacy name or relative path) shapes the preview.
void useAppSettings().load()

const code = computed(() => buildTrayCode(tray.entries.value, (item, strength) => workflow.syntaxFor(item, strength)))

async function copyCode(): Promise<void> {
  if (await copyText(code.value)) toasts.success(t('workflow.syntaxCopied'))
  else toasts.error(t('common.copyFailed'))
}

function send(mode: SendMode): void {
  void workflow.sendCode(code.value, mode, () => void copyCode())
}

/** The tray's LoRAs at their tray strength; the CLIP strength comes from the usage tips when there is one, as the syntax sends it. */
function saveAsStack(): void {
  const entries = tray.entries.value
  useStackPicker().open({
    filePaths: entries.map((entry) => entry.item.file_path),
    entries: entries.map((entry) => stackEntryOf(entry.item, entry.strength, loraStrengths(entry.item.usage_tips).clipStrength ?? entry.strength)),
    fromTray: true,
  })
}

function onStrength(path: string, event: Event): void {
  tray.setStrength(path, (event.target as HTMLInputElement).valueAsNumber)
}
</script>

<template>
  <Sheet :open="true" @update:open="(open) => open || emit('close')">
    <SheetContent
      :side="isPhone ? 'bottom' : 'right'"
      :class="isPhone ? '' : 'w-[min(var(--lm-inspector-width),100vw)]'"
      aria-labelledby="send-tray-title"
      :aria-describedby="undefined"
      data-testid="send-tray"
    >
      <header class="flex items-center gap-2 hairline-b border-border px-4 py-3">
        <SheetTitle as-child>
          <h2 id="send-tray-title" class="min-w-0 flex-1 text-lg font-bold">
            {{ t('tray.title') }} <span class="text-muted tabular-nums">{{ tray.count.value }}</span>
          </h2>
        </SheetTitle>
        <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon flex-none phone:min-h-touch phone:min-w-touch" :aria-label="t('common.close')" @click="emit('close')">
          <AppIcon name="close" :size="18" />
        </button>
      </header>

      <div class="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">
        <p v-if="!tray.count.value" class="lm-hint" data-testid="send-tray-empty">{{ t('tray.empty') }}</p>
        <ul v-else class="flex flex-col gap-3">
          <li v-for="entry in tray.entries.value" :key="entry.item.file_path" class="flex flex-col gap-2 rounded-md hairline border-border p-3">
            <div class="flex items-center gap-2">
              <span class="min-w-0 flex-1 truncate font-medium" :title="entry.item.file_name">{{ entry.item.model_name || entry.item.file_name }}</span>
              <label class="flex flex-none items-center gap-2 text-sm text-muted">
                {{ t('detail.strength') }}
                <input
                  class="lm-input w-[5.25rem] tabular-nums"
                  type="number"
                  step="0.05"
                  min="-10"
                  max="10"
                  :value="entry.strength"
                  @input="onStrength(entry.item.file_path, $event)"
                />
              </label>
              <button
                type="button"
                class="lm-btn lm-btn--ghost lm-btn--icon lm-btn--sm flex-none"
                :aria-label="t('tray.remove', { name: entry.item.model_name || entry.item.file_name })"
                @click="tray.remove(entry.item.file_path)"
              >
                <AppIcon name="close" :size="14" />
              </button>
            </div>
            <div v-if="entry.words.length" class="flex flex-wrap gap-1" role="group" :aria-label="t('tray.words')">
              <button
                v-for="word in entry.words"
                :key="word"
                type="button"
                class="lm-chip"
                :class="{ 'lm-chip--active': entry.enabled.includes(word) }"
                :aria-pressed="entry.enabled.includes(word)"
                @click="tray.toggleWord(entry.item.file_path, word)"
              >
                {{ word }}
              </button>
            </div>
          </li>
        </ul>
      </div>

      <footer v-if="tray.count.value" class="flex flex-col gap-3 hairline-t border-border px-4 py-3">
        <div class="flex flex-col gap-1">
          <span id="send-tray-preview-label" class="lm-label">{{ t('tray.preview') }}</span>
          <output
            class="block max-h-[8rem] overflow-y-auto rounded-sm bg-sunken px-2 py-1 font-mono text-xs break-all"
            aria-labelledby="send-tray-preview-label"
            data-testid="send-tray-code"
          >{{ code }}</output>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" data-testid="send-tray-append" @click="send('append')">
            <AppIcon name="send" :size="16" />{{ t('tray.append') }}
          </button>
          <button type="button" class="lm-btn phone:min-h-touch" @click="send('replace')">
            <AppIcon name="layers" :size="16" />{{ t('tray.replace') }}
          </button>
          <span class="flex-1" aria-hidden="true"></span>
          <button type="button" class="lm-btn lm-btn--ghost lm-btn--icon phone:min-h-touch phone:min-w-touch" :aria-label="t('workflow.copySyntax')" :title="t('workflow.copySyntax')" @click="copyCode">
            <AppIcon name="copy" :size="16" />
          </button>
          <button type="button" class="lm-btn lm-btn--ghost phone:min-h-touch" data-testid="send-tray-stack" @click="saveAsStack">
            <AppIcon name="stack" :size="16" />{{ t('stacks.traySave') }}
          </button>
          <button type="button" class="lm-btn lm-btn--ghost phone:min-h-touch" @click="tray.clear()">{{ t('tray.clear') }}</button>
        </div>
      </footer>
    </SheetContent>
  </Sheet>
</template>
