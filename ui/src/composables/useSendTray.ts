/**
 * Send tray: LoRAs staged from the library (Alt+click on Send, T on a focused
 * card, "Add to send tray" in the item menu and the selection bar), each with
 * its own strength and trigger-word choice, sent to ComfyUI in one
 * `sendCode` call from the tray sheet (SendTraySheet.vue, opened from the
 * rail). Session memory only: nothing is persisted.
 */

import { computed, ref } from 'vue'
import type { ModelItem } from '@/api/types'
import { useAppSettings } from './useAppSettings'
import { useToasts } from './useFeedback'
import { loraStrengths } from '@/utils/workflow'
import { t } from '@/i18n'

export type TrayItem = Pick<ModelItem, 'file_path' | 'file_name' | 'model_name' | 'folder' | 'usage_tips' | 'civitai' | 'sha256'>

export interface TrayEntry {
  item: TrayItem
  /** Model strength; starts at the usage-tip strength like the strength-aware send. */
  strength: number
  /** Trigger words of the model, one per entry (the groups split on commas). */
  words: string[]
  /** The words added after the LoRA's syntax. */
  enabled: string[]
}

/** Every trigger word once, in order (`trainedWords` entries may hold comma-separated groups). */
export function trayWords(item: Pick<ModelItem, 'civitai'>): string[] {
  const words = (item.civitai?.trainedWords ?? []).flatMap((group) => group.split(','))
  return [...new Set(words.map((word) => word.trim()).filter(Boolean))]
}

/** The LoRA code of the tray: each syntax followed by its chosen words, joined with ", " like the bulk send. */
export function buildTrayCode(entries: readonly TrayEntry[], syntaxFor: (item: TrayItem, strength: number) => string): string {
  return entries.map((entry) => [syntaxFor(entry.item, entry.strength), ...entry.enabled].join(', ')).join(', ')
}

const entries = ref<TrayEntry[]>([])
const open = ref(false)

export function useSendTray() {
  const toasts = useToasts()
  const { settings } = useAppSettings()

  /** Adds the LoRAs that are not staged yet; returns how many were added. */
  function add(items: readonly TrayItem[]): number {
    const staged = new Set(entries.value.map((entry) => entry.item.file_path))
    // The include_trigger_words setting (also used by Copy) decides whether the words start switched on.
    const withWords = !!settings.value?.include_trigger_words
    const fresh = items
      .filter((item) => !staged.has(item.file_path) && (staged.add(item.file_path), true))
      .map((item) => {
        const words = trayWords(item)
        return { item, strength: loraStrengths(item.usage_tips).strength, words, enabled: withWords ? [...words] : [] }
      })
    entries.value = [...entries.value, ...fresh]
    const message = fresh.length ? t('tray.added', { count: fresh.length, total: entries.value.length }) : t('tray.alreadyAdded')
    toasts.push(message, fresh.length ? 'success' : 'info', { action: { label: t('tray.open'), run: () => (open.value = true) } })
    return fresh.length
  }

  function update(path: string, change: (entry: TrayEntry) => TrayEntry): void {
    entries.value = entries.value.map((entry) => (entry.item.file_path === path ? change(entry) : entry))
  }

  function setStrength(path: string, strength: number): void {
    if (Number.isFinite(strength)) update(path, (entry) => ({ ...entry, strength }))
  }

  function toggleWord(path: string, word: string): void {
    update(path, (entry) => ({
      ...entry,
      // Kept in the model's word order.
      enabled: entry.enabled.includes(word) ? entry.enabled.filter((w) => w !== word) : entry.words.filter((w) => w === word || entry.enabled.includes(w)),
    }))
  }

  function remove(path: string): void {
    entries.value = entries.value.filter((entry) => entry.item.file_path !== path)
  }

  function clear(): void {
    entries.value = []
  }

  return { entries, open, count: computed(() => entries.value.length), add, setStrength, toggleWord, remove, clear }
}
