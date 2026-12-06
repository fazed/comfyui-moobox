/**
 * The base model names of the LoRA, checkpoint and embedding libraries
 * (local `base-models` routes), merged and sorted by how many models use
 * them. Fetched once per component that asks; a failed library is left out.
 */

import { onMounted, shallowRef } from 'vue'
import { createModelApi } from '@/api/endpoints'
import type { CountEntry } from '@/api/types'

export function useLibraryBaseModels() {
  const names = shallowRef<CountEntry[]>([])
  onMounted(async () => {
    const lists = await Promise.allSettled((['loras', 'checkpoints', 'embeddings'] as const).map((prefix) => createModelApi(prefix).baseModels(100)))
    const counts = new Map<string, CountEntry>()
    for (const list of lists) {
      if (list.status !== 'fulfilled') continue
      for (const entry of list.value) {
        if (!entry.name) continue
        const known = counts.get(entry.name.toLowerCase())
        counts.set(entry.name.toLowerCase(), { name: known?.name ?? entry.name, count: (known?.count ?? 0) + entry.count })
      }
    }
    names.value = [...counts.values()].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
  })
  return names
}
