/**
 * The edits of a list of LoRA entries (StackEntryList.vue), shared by the preset stacks and the characters: strengths
 * with the CLIP link, on / off and the trigger word choices. The owner holds the list and saves every change.
 */

import { ref } from 'vue'
import type { StackEntry, StackEntryDetail, StackWordGroup } from '@/api/stacks'
import { changedSelection, wordGroups } from '@/utils/stacks'

export type EntriesChange = (entries: StackEntryDetail[]) => StackEntryDetail[]

export function useStackEntries(entries: () => readonly StackEntryDetail[], edit: (change: EntriesChange) => Promise<void>) {
  /** Names of the entries whose CLIP strength is edited on its own (the link toggle is off). */
  const unlinked = ref(new Set<string>())

  /** Another list was opened: entries whose CLIP strength differs from the model strength start unlinked. */
  function resetLinks(): void {
    unlinked.value = new Set(entries().filter((entry) => entry.strength !== entry.clip_strength).map((entry) => entry.name))
  }

  function updateEntry(name: string, change: Partial<StackEntry>): Promise<void> {
    return edit((list) => list.map((entry) => (entry.name === name ? { ...entry, ...change } : entry)))
  }

  /** Model strength; a linked entry's CLIP strength follows. */
  function setStrength(name: string, value: number): Promise<void> {
    if (!Number.isFinite(value)) return Promise.resolve()
    return updateEntry(name, unlinked.value.has(name) ? { strength: value } : { strength: value, clip_strength: value })
  }

  function setClipStrength(name: string, value: number): Promise<void> {
    if (!Number.isFinite(value)) return Promise.resolve()
    return updateEntry(name, { clip_strength: value })
  }

  /** Linking again sets the CLIP strength to the model strength. */
  function toggleLink(name: string): Promise<void> {
    const next = new Set(unlinked.value)
    if (next.delete(name)) {
      unlinked.value = next
      const entry = entries().find((item) => item.name === name)
      return entry && entry.clip_strength !== entry.strength ? updateEntry(name, { clip_strength: entry.strength }) : Promise.resolve()
    }
    next.add(name)
    unlinked.value = next
    return Promise.resolve()
  }

  /** Switches trigger words of an entry; the change is stored as the entry's `selection`. */
  function setWords(name: string, change: (groups: StackWordGroup[]) => void): Promise<void> {
    return edit((list) => list.map((entry) => (entry.name === name ? { ...entry, selection: changedSelection(entry, change) } : entry)))
  }

  /** Drops the saved choices of words the file no longer has. */
  function forgetAbsentWords(name: string): Promise<void> {
    return edit((list) => list.map((entry) => (entry.name === name ? { ...entry, selection: { groups: wordGroups(entry).groups } } : entry)))
  }

  return { unlinked, resetLinks, edit, updateEntry, setStrength, setClipStrength, toggleLink, setWords, forgetAbsentWords }
}

export type StackEntriesEditor = ReturnType<typeof useStackEntries>
