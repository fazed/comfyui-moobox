/**
 * The state of the Characters page.
 *
 * `current` is the last server answer with the unsaved edits laid over it (utils/characters.ts), so an answer never
 * replaces what is being typed. Edits are saved in a queue of one request at a time with the revision of the last
 * answer: at once, or a second after the last keystroke for text (`typing`). An edit stays until the manager took it:
 * after a failed save it waits for the next try (`saveError`), and text that was changed elsewhere at the same time
 * waits for the user's choice (`conflicts`).
 */

import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { charactersApi, type Character, type CharacterBase, type CharacterImage, type CharacterPalette, type CharacterSummary, type NewOutfit } from '@/api/characters'
import { undoDelete } from '@/api/endpoints'
import { errorCode, type StackEntryDetail } from '@/api/stacks'
import { useAppSettings } from './useAppSettings'
import { copyText, useConfirm, useToasts } from './useFeedback'
import { kept, UNDO_WINDOW_SECONDS } from './useModelActions'
import { useStackEntries } from './useStackEntries'
import { applyEdits, checkImages, editsBody, imageKey, outfitKey, rebaseEdits, summaryOf, type CharacterEdits } from '@/utils/characters'
import { addResultText, syntaxSkippedText } from '@/utils/stacks'
import { daysText, keptDays } from '@/utils/trash'
import { t } from '@/i18n'

/** Text is saved this long after the last keystroke, or when its field loses the focus. */
export const SAVE_DELAY_MS = 1000
/** How often one save takes over a newer revision before it gives up. */
const MAX_CONFLICT_RETRIES = 3

const message = (error: unknown) => (error as Error)?.message || t('common.error')

export function useCharacters() {
  const toasts = useToasts()
  const { confirm } = useConfirm()
  const { settings } = useAppSettings()

  const characters = ref<CharacterSummary[]>([])
  const unreadable = ref<string[]>([])
  const loading = ref(true)
  const error = ref<string | null>(null)
  const detailLoading = ref(false)
  const detailError = ref<string | null>(null)

  const base = shallowRef<Character | null>(null)
  const edits = shallowRef<CharacterEdits>({})
  const current = computed(() => base.value && applyEdits(base.value, edits.value))
  const dirty = computed(() => Object.keys(edits.value).length > 0)
  const saving = ref(false)
  const saveError = ref<string | null>(null)
  /** Text fields that were changed elsewhere while they were edited here; they wait for `resolve`. */
  const conflicts = ref<string[]>([])
  /** Images on their way: `done` of `total`. */
  const upload = ref<{ done: number; total: number } | null>(null)

  let lane: Promise<unknown> = Promise.resolve()
  let timer: ReturnType<typeof setTimeout> | undefined
  /** Counts the characters asked for: the answer for an older one is ignored. */
  let asked = 0
  let undoToast: number | null = null

  // ------------------------------------------------------------------ list

  async function loadList(): Promise<void> {
    try {
      const answer = await charactersApi.list()
      characters.value = answer.characters
      unreadable.value = answer.unreadable
      error.value = null
    } catch (err) {
      error.value = message(err)
    } finally {
      loading.value = false
    }
  }

  function listed(character: Character): void {
    const summary = summaryOf(character)
    characters.value = characters.value.some((entry) => entry.id === summary.id) ? characters.value.map((entry) => (entry.id === summary.id ? summary : entry)) : [...characters.value, summary]
  }

  // ------------------------------------------------------------------ saving

  /** Runs the requests that change the open character one after the other. */
  function queued<T>(task: () => Promise<T>): Promise<T> {
    const run = lane.then(task)
    lane = run.catch(() => undefined)
    return run
  }

  function accept(answer: Character, sent: CharacterEdits = {}): void {
    listed(answer)
    if (!base.value || base.value.id !== answer.id) return
    const next = rebaseEdits(base.value, answer, edits.value, sent)
    base.value = next.base
    edits.value = next.edits
    conflicts.value = [...new Set([...conflicts.value, ...next.conflicts])].filter((key) => key in next.edits)
  }

  /** Runs `task`, which reads the revision from `base`; a stale revision loads the stored character and tries again. */
  async function withRevision(task: (character: Character) => Promise<void>): Promise<void> {
    saving.value = true
    try {
      for (let attempt = 0; ; attempt++) {
        const character = base.value
        if (!character) return
        try {
          return await task(character)
        } catch (err) {
          if (errorCode(err) !== 'revision_conflict' || attempt >= MAX_CONFLICT_RETRIES) throw err
          accept(await charactersApi.get(character.id))
        }
      }
    } finally {
      saving.value = false
    }
  }

  /** The edits that may be saved: all but the text that waits for a choice. */
  const savable = (): CharacterEdits => Object.fromEntries(Object.entries(edits.value).filter(([key]) => !conflicts.value.includes(key)))

  async function saveEdits(): Promise<void> {
    clearTimeout(timer)
    try {
      while (base.value && Object.keys(savable()).length) {
        await withRevision(async (character) => {
          const sent = savable()
          if (Object.keys(sent).length) accept(await charactersApi.update(character.id, { revision: character.revision, ...editsBody(character, sent) }), sent)
        })
      }
      saveError.value = null
    } catch (err) {
      saveError.value = errorCode(err) === 'not_found' ? t('characters.notFound') : message(err)
    }
  }

  /** Saves what is waiting; resolves when the queue is empty. The result says whether everything was saved. */
  async function flush(): Promise<boolean> {
    clearTimeout(timer)
    await queued(saveEdits)
    return !dirty.value
  }

  /** Changes fields of the open character; `typing` waits for a pause in the typing. */
  function edit(change: CharacterEdits, typing = false): Promise<void> {
    if (!base.value) return Promise.resolve()
    edits.value = { ...edits.value, ...change }
    clearTimeout(timer)
    if (!typing) return flush().then(() => undefined)
    timer = setTimeout(() => void flush(), SAVE_DELAY_MS)
    return Promise.resolve()
  }

  /** Ends a conflict: saves the text that is typed here, or takes the stored text. */
  function resolve(keep: 'mine' | 'stored'): Promise<boolean> {
    if (keep === 'stored') edits.value = savable()
    conflicts.value = []
    return flush()
  }

  /** Runs a change that is not a plain edit after the waiting edits; a failure becomes a toast with `failed`. */
  async function change(task: (character: Character) => Promise<void>, failed: (error: string) => string = (text) => t('characters.saveFailed', { error: text })): Promise<boolean> {
    return queued(async () => {
      await saveEdits()
      try {
        await withRevision(task)
        return true
      } catch (err) {
        toasts.error(failed(message(err)))
        return false
      }
    })
  }

  /** Saves what is waiting before the stored character is used; says so when that is not possible. */
  async function allSaved(): Promise<boolean> {
    const saved = await flush()
    if (!saved) toasts.warning(t('characters.saveFirst'))
    return saved
  }

  // ------------------------------------------------------------------ open, leave, reload

  function show(character: Character | null): void {
    clearTimeout(timer)
    base.value = character
    edits.value = {}
    conflicts.value = []
    saveError.value = null
    entryEditor.resetLinks()
  }

  /** Saves before the open character goes away; asks when that failed. False = stay. */
  async function leave(): Promise<boolean> {
    if (await flush()) return true
    const ok = await confirm({ title: t('characters.leaveTitle'), message: t('characters.leaveMessage'), confirmLabel: t('characters.leaveConfirm'), danger: true })
    if (ok) show(null)
    return ok
  }

  /** Opens a character (null = none); false when the user stays with unsaved text. */
  async function select(id: string | null): Promise<boolean> {
    const ticket = ++asked
    if (!(await leave())) return false
    if (ticket !== asked) return true
    show(null)
    detailError.value = null
    detailLoading.value = !!id
    if (!id) return true
    try {
      const character = await charactersApi.get(id)
      if (ticket === asked) show(character)
    } catch (err) {
      if (ticket === asked) detailError.value = errorCode(err) === 'not_found' ? t('characters.notFound') : message(err)
    } finally {
      if (ticket === asked) detailLoading.value = false
    }
    return true
  }

  /** Reads the list and the open character again; unsaved edits stay. */
  async function reload(): Promise<void> {
    const id = base.value?.id
    await Promise.all([
      loadList(),
      id &&
        queued(() => charactersApi.get(id)).then(accept, (err) => {
          if (errorCode(err) !== 'not_found' || dirty.value) return
          show(null)
          detailError.value = t('characters.notFound')
        }),
    ])
  }

  // ------------------------------------------------------------------ the character as a whole

  /** A name change answers the message to show at the field (taken, invalid), or null when it was saved. */
  function rename(name: string): Promise<string | null> {
    return queued(async () => {
      await saveEdits()
      try {
        await withRevision(async (character) => accept(await charactersApi.update(character.id, { revision: character.revision, name: name.trim() })))
        return null
      } catch (err) {
        return errorCode(err) === 'name_taken' ? t('characters.nameTaken') : message(err)
      }
    })
  }

  /**
   * The pin of a character in the list. The open one goes through its own queue; another one is saved with the
   * revision of its list row, and a stale row (changed elsewhere) loads the list again.
   */
  async function togglePin(id: string): Promise<void> {
    if (current.value?.id === id) return edit({ pinned: !current.value.pinned })
    const row = characters.value.find((entry) => entry.id === id)
    if (!row) return
    try {
      listed(await charactersApi.update(id, { revision: row.revision, pinned: !row.pinned }))
    } catch (err) {
      toasts.error(t('characters.saveFailed', { error: message(err) }))
      await loadList()
    }
  }

  /** Shows a character the page just made. */
  function added(character: Character): void {
    asked++
    listed(character)
    detailError.value = null
    detailLoading.value = false
    show(character)
  }

  async function duplicate(): Promise<void> {
    if (!(await allSaved()) || !base.value) return
    try {
      const copy = await charactersApi.duplicate(base.value.id)
      added(copy)
      toasts.success(t('characters.duplicated', { name: copy.name }))
    } catch (err) {
      toasts.error(t('characters.duplicateFailed', { error: message(err) }))
    }
  }

  /** Makes a new character of an exported file and names what was left out. */
  async function importFile(file: File): Promise<Character | null> {
    try {
      const { character, errors } = await charactersApi.import(file)
      const done = t('characters.import.done', { name: character.name })
      if (errors.length) toasts.warning(`${done}\n${t('characters.images.notAdded', { errors: errors.join('\n') })}`)
      else toasts.success(done)
      return character
    } catch (err) {
      toasts.error(t('characters.import.failed', { error: message(err) }))
      return null
    }
  }

  async function undo(batchId: string, character: Character): Promise<void> {
    undoToast = null
    try {
      await undoDelete(batchId)
      toasts.success(t('characters.restored', { name: character.name }))
      await loadList()
      await select(character.id)
    } catch (err) {
      toasts.error(t('characters.restoreFailed', { error: message(err) }))
    }
  }

  /** Confirm, delete, then offer Undo as long as the delete can be undone. */
  async function remove(): Promise<boolean> {
    const character = current.value
    if (!character) return false
    const days = keptDays(settings.value)
    const ok = await confirm({
      title: t('characters.deleteTitle', { name: character.name }),
      message: days ? t('characters.deleteMessageKept', { days: daysText(days) }) : t('characters.deleteMessage', { seconds: UNDO_WINDOW_SECONDS }),
      confirmLabel: t('characters.delete'),
      danger: true,
    })
    if (!ok) return false
    // Saved first, so Undo brings the last text back.
    await flush()
    try {
      const { batch_id: batchId } = await queued(() => charactersApi.remove(character.id))
      characters.value = characters.value.filter((entry) => entry.id !== character.id)
      if (base.value?.id === character.id) show(null)
      if (undoToast !== null) toasts.dismiss(undoToast)
      const action = batchId ? { label: t('actions.undo'), run: () => void undo(batchId, character), until: Date.now() + UNDO_WINDOW_SECONDS * 1000 } : undefined
      undoToast = toasts.push(kept(t('characters.deleted', { name: character.name }), days, batchId ? [batchId] : []), 'info', { action })
      return true
    } catch (err) {
      toasts.error(t('characters.deleteFailed', { error: message(err) }))
      return false
    }
  }

  // ------------------------------------------------------------------ outfits

  /** Adds an outfit and answers its id (the manager gives it one). */
  async function addOutfit(outfit: NewOutfit): Promise<string | null> {
    let id: string | null = null
    await change(async (character) => {
      const before = new Set(character.outfits.map((entry) => entry.id))
      const answer = await charactersApi.update(character.id, { revision: character.revision, outfits: [...character.outfits, outfit] })
      accept(answer)
      id = answer.outfits.find((entry) => !before.has(entry.id))?.id ?? null
    })
    return id
  }

  function removeOutfit(id: string): Promise<boolean> {
    return change(async (character) => {
      const answer = await charactersApi.update(character.id, { revision: character.revision, outfits: character.outfits.filter((entry) => entry.id !== id) })
      // Nothing that waits may still name the outfit.
      edits.value = Object.fromEntries(Object.entries(edits.value).filter(([key, value]) => !key.startsWith(`outfits.${id}.`) && value !== id))
      accept(answer)
    })
  }

  const editOutfit = (id: string, field: 'name' | 'tags' | 'description', value: string, typing = false) => edit({ [outfitKey(id, field)]: value }, typing)

  const editOutfitPalette = (id: string, palette: CharacterPalette, typing = false) => edit({ [outfitKey(id, 'palette')]: palette }, typing)

  /** The base is saved alone: the manager may refuse a nude one, and then the choice goes back with its reason. */
  const setBase = (value: CharacterBase) =>
    change(
      async (character) => accept(await charactersApi.update(character.id, { revision: character.revision, base: value })),
      (text) => t('characters.base.refused', { error: text }),
    )

  // ------------------------------------------------------------------ images

  const editImage = <K extends 'role' | 'outfit' | 'nsfw_level'>(id: string, field: K, value: CharacterImage[K]) => edit({ [imageKey(id, field)]: value })

  /** Adds images one by one; what could not be added is named in one message. */
  async function addImages(list: File[], outfit = ''): Promise<void> {
    const { files, errors } = checkImages(list)
    if (base.value && files.length) {
      upload.value = { done: upload.value?.done ?? 0, total: (upload.value?.total ?? 0) + files.length }
      await Promise.all(
        files.map((file) =>
          queued(async () => {
            try {
              await withRevision(async (character) => {
                const answer = await charactersApi.addImage(character.id, character.revision, file, character.outfits.some((entry) => entry.id === outfit) ? outfit : '')
                accept(answer.character)
                errors.push(...answer.errors)
              })
            } catch (err) {
              errors.push(`${file.name}: ${message(err)}`)
            }
            const { done, total } = upload.value!
            upload.value = done + 1 < total ? { done: done + 1, total } : null
          }),
        ),
      )
    }
    if (errors.length) toasts.warning(t('characters.images.notAdded', { errors: errors.join('\n') }))
  }

  /** Deletes an image for good, after a confirm. */
  async function removeImage(image: string): Promise<boolean> {
    const ok = await confirm({ title: t('characters.images.deleteTitle'), message: t('characters.images.deleteMessage'), confirmLabel: t('characters.images.delete'), danger: true })
    if (!ok) return false
    return change(async (character) => accept(await charactersApi.removeImage(character.id, image, character.revision)), (text) => t('characters.images.deleteFailed', { error: text }))
  }

  // ------------------------------------------------------------------ LoRAs

  const entryEditor = useStackEntries(
    () => current.value?.loras ?? [],
    (update) => edit({ loras: update(current.value?.loras ?? []) }),
  )

  async function addLoras(filePaths: string[]): Promise<void> {
    await change(async (character) => {
      const answer = await charactersApi.add(character.id, filePaths)
      accept(answer.character)
      if (answer.skipped.length) toasts.warning(addResultText(answer.character.name, answer.added.length, answer.skipped))
    })
  }

  /** Adds ready entries (of a preset stack) at the end of the list. */
  const addEntries = (entries: StackEntryDetail[]) => edit({ loras: [...(current.value?.loras ?? []), ...entries] })

  async function copySyntax(): Promise<void> {
    if (!(await allSaved()) || !base.value) return
    try {
      const syntax = await charactersApi.syntax(base.value.id)
      if (!syntax.code) toasts.warning(t('characters.send.noLoras'))
      else if (!(await copyText(syntax.code))) toasts.error(t('common.copyFailed'))
      else if (syntax.skipped.length) toasts.warning(`${t('workflow.syntaxCopied')}. ${syntaxSkippedText(syntax.skipped)}`)
      else toasts.brief(t('workflow.syntaxCopied'))
    } catch (err) {
      toasts.error(t('workflow.syntaxFailed', { error: message(err) }))
    }
  }

  // The Undo toast belongs to this page; text that still waits for its pause is sent on the way out.
  onScopeDispose(() => {
    if (undoToast !== null) toasts.dismiss(undoToast)
    clearTimeout(timer)
    if (Object.keys(savable()).length) void flush()
  })

  return {
    characters, unreadable, loading, error, current, detailLoading, detailError,
    dirty, saving, saveError, conflicts, upload, entryEditor,
    loadList, select, reload, leave, flush, edit, resolve,
    allSaved, rename, togglePin, added, duplicate, importFile, remove,
    addOutfit, removeOutfit, editOutfit, editOutfitPalette, setBase, addImages, editImage, removeImage,
    addLoras, addEntries, copySyntax,
  }
}

export type CharactersState = ReturnType<typeof useCharacters>
