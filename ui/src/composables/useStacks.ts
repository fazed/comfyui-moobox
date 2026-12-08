/**
 * Preset stacks: the state of the Preset Stacks page (`useStacks`) and the shared "Add to preset stack" picker
 * (`useStackPicker`, StackPickerDialog.vue mounted once in App.vue).
 *
 * The page edits a local copy of the open stack and saves every change at once with the stack's revision. Saves run
 * one at a time: a change made while one is in flight is sent right after it with the new revision. A 409
 * `revision_conflict` (changed in another tab) loads the stored stack again and says so.
 */

import { onScopeDispose, ref } from 'vue'
import { errorCode, stacksApi, type DeletedStack, type Stack, type StackEntry, type StackEntryDetail, type StackSummary, type StackWordGroup } from '@/api/stacks'
import { copyText, useConfirm, useToasts } from './useFeedback'
import { addResultText, changedSelection, storedEntry, syntaxSkippedText, wordGroups } from '@/utils/stacks'
import { t } from '@/i18n'

/** How long Undo stays offered after a delete. */
export const STACK_UNDO_MS = 30_000

function summaryOf(stack: Stack): StackSummary {
  const { id, name, revision, modified, pinned, tags, last_used, previews } = stack
  return { id, name, count: stack.entries.length, missing: stack.entries.filter((entry) => entry.missing).length, revision, modified, pinned, tags, last_used, previews }
}

/** Entries whose CLIP strength differs from the model strength start unlinked. */
function unlinkedOf(stack: Stack): Set<string> {
  return new Set(stack.entries.filter((entry) => entry.strength !== entry.clip_strength).map((entry) => entry.name))
}

export function useStacks() {
  const toasts = useToasts()
  const { confirm } = useConfirm()

  const stacks = ref<StackSummary[]>([])
  const loading = ref(true)
  const error = ref<string | null>(null)
  const current = ref<Stack | null>(null)
  const detailLoading = ref(false)
  const detailError = ref<string | null>(null)
  const saving = ref(false)
  /** Names of the entries whose CLIP strength is edited on its own (the link toggle is off). */
  const unlinked = ref(new Set<string>())

  let inflight: Promise<void> | null = null
  let pending = false
  /** What of the open stack changed since the last save; only that is sent, so a pin set in another tab is not undone by an edit here. */
  const dirty = new Set<'entries' | 'pinned' | 'tags'>()
  let undoToast: number | null = null

  function setCurrent(stack: Stack | null): void {
    current.value = stack
    unlinked.value = stack ? unlinkedOf(stack) : new Set()
    if (stack) stacks.value = stacks.value.map((entry) => (entry.id === stack.id ? summaryOf(stack) : entry))
  }

  async function loadList(): Promise<void> {
    try {
      stacks.value = await stacksApi.list()
      error.value = null
    } catch (err) {
      error.value = (err as Error).message
    } finally {
      loading.value = false
    }
  }

  async function select(id: string | null): Promise<void> {
    await inflight
    detailError.value = null
    if (!id) {
      setCurrent(null)
      return
    }
    detailLoading.value = true
    try {
      setCurrent(await stacksApi.get(id))
    } catch (err) {
      current.value = null
      detailError.value = errorCode(err) === 'not_found' ? t('stacks.notFound') : (err as Error).message
    } finally {
      detailLoading.value = false
    }
  }

  async function reload(): Promise<void> {
    const id = current.value?.id ?? null
    await Promise.all([loadList(), id ? select(id) : Promise.resolve()])
  }

  async function flush(): Promise<void> {
    saving.value = true
    try {
      while (pending && current.value) {
        pending = false
        const draft = current.value
        const changed = new Set(dirty)
        dirty.clear()
        try {
          const saved = await stacksApi.update(draft.id, {
            revision: draft.revision,
            ...(changed.has('entries') && { entries: draft.entries.map(storedEntry) }),
            ...(changed.has('pinned') && { pinned: draft.pinned }),
            ...(changed.has('tags') && { tags: draft.tags }),
          })
          // A change made meanwhile keeps the local copy; it goes out next with the new revision.
          if (pending && current.value?.id === saved.id) {
            current.value = { ...current.value, revision: saved.revision }
            stacks.value = stacks.value.map((entry) => (entry.id === saved.id ? summaryOf(saved) : entry))
          } else if (current.value?.id === saved.id) {
            current.value = saved
            stacks.value = stacks.value.map((entry) => (entry.id === saved.id ? summaryOf(saved) : entry))
          }
        } catch (err) {
          pending = false
          dirty.clear()
          if (errorCode(err) === 'revision_conflict') toasts.warning(t('stacks.conflict'))
          else toasts.error(t('stacks.saveFailed', { error: (err as Error).message }))
          await Promise.all([loadList(), stacksApi.get(draft.id).then(setCurrent, () => setCurrent(null))])
        }
      }
    } finally {
      saving.value = false
    }
  }

  /** Applies a change to the open stack's entries and saves it. */
  function edit(change: (entries: StackEntryDetail[]) => StackEntryDetail[]): Promise<void> {
    return current.value ? save({ entries: change(current.value.entries) }) : Promise.resolve()
  }

  /** Pins or unpins the open stack, or sets its tags; saved in the queue of the edits, but the manager keeps the revision for it. */
  function mark(change: { pinned?: boolean; tags?: string[] }): Promise<void> {
    return save(change)
  }

  /**
   * The pin of a stack in the list. The open one goes through its own save queue; another one is saved with the
   * revision of its list row, and a stale row (changed in another tab) loads the list again.
   */
  async function togglePin(id: string): Promise<void> {
    if (current.value?.id === id) return mark({ pinned: !current.value.pinned })
    const row = stacks.value.find((entry) => entry.id === id)
    if (!row) return
    try {
      const saved = summaryOf(await stacksApi.update(id, { revision: row.revision, pinned: !row.pinned }))
      stacks.value = stacks.value.map((entry) => (entry.id === id ? saved : entry))
    } catch (err) {
      if (errorCode(err) === 'revision_conflict') toasts.warning(t('stacks.conflict'))
      else toasts.error(t('stacks.saveFailed', { error: (err as Error).message }))
      await loadList()
    }
  }

  /** The stack was sent to ComfyUI just now: the list and the header show it without loading again. */
  function markUsed(id: string, time: number): void {
    if (current.value?.id === id) current.value = { ...current.value, last_used: time }
    stacks.value = stacks.value.map((entry) => (entry.id === id ? { ...entry, last_used: time } : entry))
  }

  function save(change: Partial<Pick<Stack, 'entries' | 'pinned' | 'tags'>>): Promise<void> {
    if (!current.value) return Promise.resolve()
    current.value = { ...current.value, ...change }
    for (const key of Object.keys(change) as (keyof typeof change)[]) dirty.add(key)
    pending = true
    // `saving` drops in the same tick the loop ends, so a change after that starts a new loop instead of being lost.
    if (!saving.value) {
      const run = flush()
      inflight = run
      void run.finally(() => {
        if (inflight === run) inflight = null
      })
    }
    return inflight ?? Promise.resolve()
  }

  function updateEntry(name: string, change: Partial<StackEntry>): Promise<void> {
    return edit((entries) => entries.map((entry) => (entry.name === name ? { ...entry, ...change } : entry)))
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
      const entry = current.value?.entries.find((item) => item.name === name)
      return entry && entry.clip_strength !== entry.strength ? updateEntry(name, { clip_strength: entry.strength }) : Promise.resolve()
    }
    next.add(name)
    unlinked.value = next
    return Promise.resolve()
  }

  /** Switches trigger words of an entry; the change is stored as the entry's `selection`. */
  function setWords(name: string, change: (groups: StackWordGroup[]) => void): Promise<void> {
    return edit((entries) => entries.map((entry) => (entry.name === name ? { ...entry, selection: changedSelection(entry, change) } : entry)))
  }

  /** Drops the saved choices of words the file no longer has. */
  function forgetAbsentWords(name: string): Promise<void> {
    return edit((entries) => entries.map((entry) => (entry.name === name ? { ...entry, selection: { groups: wordGroups(entry).groups } } : entry)))
  }

  /** A name change answers the message to show at the field (taken, invalid), or null when it was saved. */
  async function rename(name: string): Promise<string | null> {
    await inflight
    const stack = current.value
    if (!stack) return null
    try {
      setCurrent(await stacksApi.update(stack.id, { revision: stack.revision, name: name.trim() }))
      sortList()
      return null
    } catch (err) {
      const code = errorCode(err)
      if (code === 'name_taken') return t('stacks.err.nameTaken')
      if (code === 'revision_conflict') {
        toasts.warning(t('stacks.conflict'))
        await reload()
        return null
      }
      return (err as Error).message
    }
  }

  function sortList(): void {
    stacks.value = [...stacks.value].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.id.localeCompare(b.id))
  }

  /** Creates an empty stack and opens it; answers the field message like `rename`. */
  async function create(name: string): Promise<string | null> {
    try {
      const stack = await stacksApi.create({ name: name.trim() })
      stacks.value = [...stacks.value, summaryOf(stack)]
      sortList()
      setCurrent(stack)
      return null
    } catch (err) {
      return errorCode(err) === 'name_taken' ? t('stacks.err.nameTaken') : (err as Error).message
    }
  }

  async function duplicate(): Promise<Stack | null> {
    await inflight
    if (!current.value) return null
    try {
      const copy = await stacksApi.duplicate(current.value.id)
      stacks.value = [...stacks.value, summaryOf(copy)]
      sortList()
      setCurrent(copy)
      toasts.success(t('stacks.duplicated', { name: copy.name }))
      return copy
    } catch (err) {
      toasts.error(t('stacks.duplicateFailed', { error: (err as Error).message }))
      return null
    }
  }

  async function restore(deleted: DeletedStack): Promise<void> {
    if (undoToast !== null) toasts.dismiss(undoToast)
    undoToast = null
    try {
      const stack = await stacksApi.create(deleted)
      stacks.value = [...stacks.value.filter((entry) => entry.id !== stack.id), summaryOf(stack)]
      sortList()
      setCurrent(stack)
      toasts.success(t('stacks.restored', { name: stack.name }))
    } catch (err) {
      toasts.error(t('stacks.restoreFailed', { error: (err as Error).message }))
    }
  }

  /** Confirm, delete, then offer Undo for 30 seconds (the delete answer is posted back to create). */
  async function remove(): Promise<boolean> {
    await inflight
    const stack = current.value
    if (!stack) return false
    const ok = await confirm({ title: t('stacks.deleteTitle'), message: t('stacks.deleteMessage', { name: stack.name }), confirmLabel: t('stacks.delete'), danger: true })
    if (!ok) return false
    try {
      const deleted = await stacksApi.remove(stack.id)
      stacks.value = stacks.value.filter((entry) => entry.id !== stack.id)
      if (current.value?.id === stack.id) setCurrent(null)
      if (undoToast !== null) toasts.dismiss(undoToast)
      undoToast = toasts.push(t('stacks.deleted', { name: stack.name }), 'info', { action: { label: t('actions.undo'), run: () => void restore(deleted), until: Date.now() + STACK_UNDO_MS } })
      return true
    } catch (err) {
      toasts.error(t('stacks.deleteFailed', { error: (err as Error).message }))
      return false
    }
  }

  async function addPaths(filePaths: string[]): Promise<void> {
    await inflight
    const stack = current.value
    if (!stack || !filePaths.length) return
    try {
      const result = await stacksApi.add(stack.id, filePaths)
      if (current.value?.id === stack.id) setCurrent(result.stack)
      if (result.skipped.length) toasts.warning(addResultText(result.stack.name, result.added.length, result.skipped))
    } catch (err) {
      toasts.error(t('stacks.saveFailed', { error: (err as Error).message }))
    }
  }

  async function copySyntax(): Promise<void> {
    await inflight
    if (!current.value) return
    try {
      const syntax = await stacksApi.syntax(current.value.id)
      const skipped = syntaxSkippedText(syntax.skipped)
      if (!syntax.code) {
        toasts.warning(t('stacks.nothingToSend'))
        return
      }
      if (await copyText(syntax.code)) {
        if (skipped) toasts.warning(`${t('stacks.syntaxCopied')} ${skipped}`)
        else toasts.brief(t('stacks.syntaxCopied'))
      } else toasts.error(t('common.copyFailed'))
    } catch (err) {
      toasts.error(t('workflow.syntaxFailed', { error: (err as Error).message }))
    }
  }

  // The Undo toast belongs to this page: leaving it takes the offer (and its timer) away.
  onScopeDispose(() => {
    if (undoToast !== null) toasts.dismiss(undoToast)
  })

  return {
    stacks,
    loading,
    error,
    current,
    detailLoading,
    detailError,
    saving,
    unlinked,
    loadList,
    select,
    reload,
    edit,
    mark,
    togglePin,
    markUsed,
    updateEntry,
    setStrength,
    setClipStrength,
    toggleLink,
    setWords,
    forgetAbsentWords,
    rename,
    create,
    duplicate,
    remove,
    addPaths,
    copySyntax,
    /** Resolves once the running save (if any) finished. */
    settled: () => inflight ?? Promise.resolve(),
  }
}

/** What the picker adds: library paths for an existing stack (`/add`) and the same LoRAs as entries for a new one. */
export interface StackPickerRequest {
  filePaths: string[]
  entries: StackEntry[]
  /** Send tray: the dialog says "Save as preset stack" and keeps the tray's strengths in an existing stack too. */
  fromTray?: boolean
}

const pickerState = ref<StackPickerRequest | null>(null)

export function useStackPicker() {
  return {
    pickerState,
    open: (request: StackPickerRequest) => {
      if (request.entries.length) pickerState.value = request
    },
    close: () => (pickerState.value = null),
  }
}
