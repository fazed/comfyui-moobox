/** How a tag is written into a prompt: the tag autocomplete options of ComfyUI, both on until they are read. */

import { ref } from 'vue'
import { tagsApi, type TagFormatOptions } from '@/api/tags'

export function useTagFormat() {
  const format = ref<TagFormatOptions>({ spaces: true, escape: true })

  async function load(): Promise<void> {
    try {
      const { spaces, escape } = await tagsApi.format()
      format.value = { spaces, escape }
    } catch {
      /* the defaults stay */
    }
  }

  return { format, load }
}
