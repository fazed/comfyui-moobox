/**
 * What the library knows of the model files a picker lists, by the name ComfyUI gives a file
 * (`characters/holo.safetensors`): the preview, and the address of the file in the library. It comes from the library
 * lists of the manager. Text encoders and VAE are there only while the library "Other models" is switched on; a file
 * the library does not know and a failed request have neither, and the picker works without them.
 *
 * Call it once in the component that shows the pickers and hand the result to each of them: a library is asked for when
 * the first picker of its folder opens or has a file chosen, and not again. What still runs is aborted when that
 * component goes away.
 */
import { onScopeDispose, shallowRef } from 'vue'
import { createModelApi } from '@/api/endpoints'
import type { LibraryPrefix } from '@/api/types'
import { appUrl } from '@/utils/basePath'
import type { SuggestItem } from '@/utils/suggest'
import { libraryLink } from '@/utils/updates'
import { useAppSettings } from './useAppSettings'

export interface ModelThumb extends Pick<SuggestItem, 'thumb' | 'nsfwLevel'> {
  /** The page of the library with this file open; '' or absent when the library does not know the file. */
  href?: string
}
export interface ModelThumbs {
  /** Ask for the library of a folder of ComfyUI, unless that was done. */
  load: (folder: string) => void
  /** What the library knows of a file of a folder; empty when that is nothing (yet). */
  of: (folder: string, name: string) => ModelThumb
}

/**
 * The library and the kind of model in it per folder of ComfyUI. Checkpoints and diffusion models share one library, a
 * folder that is both counts as checkpoints there, so `shared` takes a file of the other kind too.
 */
const LIBRARIES: Record<string, { prefix: LibraryPrefix; kind?: string; shared: boolean }> = {
  loras: { prefix: 'loras', shared: true },
  checkpoints: { prefix: 'checkpoints', kind: 'checkpoint', shared: true },
  diffusion_models: { prefix: 'checkpoints', kind: 'diffusion_model', shared: true },
  text_encoders: { prefix: 'other', kind: 'text_encoder', shared: false },
  vae: { prefix: 'other', kind: 'vae', shared: false },
}
/** The largest page the manager answers. */
const PAGE_SIZE = 500
const NONE: ModelThumb = {}

const slashed = (path: string) => path.replace(/\\/g, '/')
const fileOf = (path: string) => slashed(path).split('/').pop()!

interface Index {
  /** By `<kind>:<path in the folder>`, and by `:<path>` for every kind. */
  paths: Map<string, ModelThumb>
  /** By file name in the same way; null when several files have it, as a guess would show the wrong picture. */
  files: Map<string, ModelThumb | null>
}

export function useModelThumbs(): ModelThumbs {
  const { load: loadSettings } = useAppSettings()
  const indexes = shallowRef<Partial<Record<LibraryPrefix, Index>>>({})
  const asked = new Set<LibraryPrefix>()
  const controller = new AbortController()
  onScopeDispose(() => controller.abort())

  async function fetchLibrary(prefix: LibraryPrefix): Promise<void> {
    const index: Index = { paths: new Map(), files: new Map() }
    try {
      // The setting that blurs mature previews has to be known before the first one shows.
      await loadSettings()
      for (let page = 1, pages = 1; page <= pages && !controller.signal.aborted; page++) {
        const answer = await createModelApi(prefix).list({ page, pageSize: PAGE_SIZE, sortBy: 'name:asc' }, controller.signal)
        if (controller.signal.aborted) return
        for (const item of answer.items ?? []) {
          const link = libraryLink(prefix, item.file_path)
          const thumb: ModelThumb = { thumb: item.preview_url || undefined, nsfwLevel: item.preview_nsfw_level, href: appUrl(`.${link.path}?${new URLSearchParams(link.query)}`) }
          const file = fileOf(item.file_path)
          const path = item.folder ? `${slashed(item.folder)}/${file}` : file
          for (const kind of [item.sub_type ?? '', '']) {
            index.paths.set(`${kind}:${path}`, thumb)
            const known = index.files.get(`${kind}:${file}`)
            index.files.set(`${kind}:${file}`, known === undefined || known === thumb ? thumb : null)
          }
        }
        pages = answer.total_pages ?? 0
        indexes.value = { ...indexes.value, [prefix]: index }
      }
    } catch {
      // Nothing known; the next picker that opens tries again.
      asked.delete(prefix)
    }
  }

  return {
    load(folder) {
      const prefix = LIBRARIES[folder]?.prefix
      if (!prefix || asked.has(prefix) || controller.signal.aborted) return
      asked.add(prefix)
      void fetchLibrary(prefix)
    },
    of(folder, name) {
      const library = LIBRARIES[folder]
      const index = library && indexes.value[library.prefix]
      if (!index) return NONE
      const path = slashed(name)
      const any = library.shared ? '' : library.kind
      return index.paths.get(`${library.kind}:${path}`) ?? index.paths.get(`${any}:${path}`) ?? index.files.get(`${any}:${fileOf(path)}`) ?? NONE
    },
  }
}
