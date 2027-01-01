/**
 * The state of the open design of the Studio.
 *
 * The manager keeps the design and its pictures; what the design means is `state` (utils/studio.ts), which is replaced
 * as a whole on every change and saved a moment later with the revision of the last answer, one request at a time.
 *
 * A picture is drawn by ComfyUI: the manager fills in a built-in workflow (POST studio/prompt), this page puts it in
 * the queue and writes the job down in the design, so it is found again after the page was closed. While jobs wait,
 * the page listens on ComfyUI's socket; it never asks on a timer. The picture of a finished job is fetched from
 * ComfyUI and added to the design. Only jobs in this list are ever cancelled. While the page is hidden, or parked off
 * screen inside ComfyUI, it does not listen; it asks for the state of its jobs when it is shown again.
 */

import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { charactersApi, type Character, type CharacterImageRole } from '@/api/characters'
import { comfyApi, comfySocket, type ComfyEvent, type ComfyImage } from '@/api/comfy'
import { plainFetch } from '@/api/http'
import { errorCode } from '@/api/stacks'
import { studioApi, studioPictureUrl, type StudioDesign, type StudioEngines, type StudioPicture, type StudioPromptBody, type StudioStyle, type StudioTaskBody, type StyleFields } from '@/api/studio'
import { useCharacterBuild } from './useCharacterBuild'
import { useToasts } from './useFeedback'
import { blockFonts } from '@/utils/designBlocks'
import { designBlock } from '@/utils/designSheet'
import { embedOnScreen, onEmbedScreenChange } from '@/utils/embed'
import { canvasBlob, cutFigure, drawDesignSheet, drawSheet, loadPixels, type SheetView } from '@/utils/sheet'
import {
  blankState, characterFields, drawingFor, drawnLoras, failedJob, jobAt, lookText, missingViews, newEntries, pictureKind, pictureOf, QUICK, randomSeed, savedPictures, sheetOf, sheetSubject, SOURCE, sourceOf,
  STUDIO_CLIENT_KEY, STUDIO_LAST_ENGINE_KEY, STUDIO_LAST_STYLE_KEY, studioState, unusedPictures, viewIds, withDress, withJob, withLook, withoutJob, withoutSheet, withResult, withSheet,
  withView, type StudioJob, type StudioJobKind, type StudioLook, type StudioLookWords, type StudioLora, type StudioSheet, type StudioState, type StudioStep,
} from '@/utils/studio'
import { storedEntry } from '@/utils/stacks'
import { t } from '@/i18n'

/** A change is saved this long after the last one. */
export const STUDIO_SAVE_DELAY_MS = 800
/** How often one save takes over a newer revision before it gives up. */
const MAX_CONFLICT_RETRIES = 3
/** The views a scene is tried with when the sheet cannot be put together. */
const TRY_VIEWS = ['front', 'face', 'back']

const message = (error: unknown) => (error as Error)?.message || t('common.error')

const stored = (key: string): string => {
  try {
    return localStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}
const remember = (key: string, value: string): void => {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* private mode: the choice is kept in the design only */
  }
}

/** The id ComfyUI knows this tab by. It is kept for the tab, so a reloaded page still hears about its jobs. */
function clientOf(): string {
  const fresh = () => (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`).replace(/[^a-z0-9]/gi, '')
  try {
    const known = sessionStorage.getItem(STUDIO_CLIENT_KEY)
    if (known) return known
    const made = fresh()
    sessionStorage.setItem(STUDIO_CLIENT_KEY, made)
    return made
  } catch {
    return fresh()
  }
}

export type StudioComposed = { reference: HTMLCanvasElement; design: HTMLCanvasElement | null; views: number }

export function useStudio() {
  const toasts = useToasts()
  const { catalog: build } = useCharacterBuild()

  const design = shallowRef<StudioDesign<unknown> | null>(null)
  const state = shallowRef<StudioState>(blankState())
  const name = ref('')
  const picked = ref('')
  /** The character the design belongs to, '' for none. */
  const character = ref('')
  const loading = ref(false)
  const error = ref<string | null>(null)
  const saving = ref(false)
  const saveError = ref<string | null>(null)
  /** The long work that runs: saving to a character, putting a sheet together. */
  const busy = ref<'character' | 'try' | 'clean' | null>(null)

  const engines = shallowRef<StudioEngines | null>(null)
  const styles = ref<StudioStyle[]>([])
  /** Whether ComfyUI answers here; null while that is not known. */
  const comfy = ref<boolean | null>(null)
  /** The model files of ComfyUI per folder, asked for when a style is edited. */
  const models = ref<Record<string, string[]>>({})
  /** The kind of style a picture was asked for without: the page opens the dialog for it. */
  const wanted = ref<'draft' | 'edit' | null>(null)
  /** How far the running job is, 0 to 1, by job id. */
  const progress = ref<Record<string, number>>({})

  const pictures = computed<StudioPicture[]>(() => design.value?.pictures ?? [])
  const taskOf = (family: string) => engines.value?.families.find((entry) => entry.id === family)?.task
  const stylesFor = (task: 'draft' | 'edit') => styles.value.filter((entry) => taskOf(entry.family) === task)
  const chosen = (task: 'draft' | 'edit', id: string, key: string) => {
    const list = stylesFor(task)
    return list.find((entry) => entry.id === id) ?? list.find((entry) => entry.id === stored(key)) ?? list[0] ?? null
  }
  /** The style of the drafts and the edit model: the one of the design, else the one used last, else the first. */
  const style = computed(() => chosen('draft', state.value.style, STUDIO_LAST_STYLE_KEY))
  const engine = computed(() => chosen('edit', state.value.engine, STUDIO_LAST_ENGINE_KEY))
  const unused = computed(() => unusedPictures(state.value, picked.value, pictures.value))

  // ------------------------------------------------------------------ saving the design

  let sent = { name: '', picked: '', character: '', state: state.value }
  let lane: Promise<unknown> = Promise.resolve()
  let timer: ReturnType<typeof setTimeout> | undefined

  function adopt(answer: StudioDesign<unknown>): void {
    const parsed = studioState(answer.state)
    design.value = answer
    state.value = parsed
    name.value = answer.name
    picked.value = answer.picked
    character.value = answer.character
    sent = { name: answer.name, picked: answer.picked, character: answer.character, state: parsed }
    saveError.value = null
  }

  /** What a save changed comes from its answer; the pictures come from the answers that add and remove them. */
  function took(answer: StudioDesign<unknown>, keys: (keyof StudioDesign<unknown>)[]): void {
    if (design.value?.id === answer.id) design.value = { ...design.value, ...Object.fromEntries(keys.map((key) => [key, answer[key]])) }
  }

  /** The name of the design and its character; while the field is empty it is the last one that was saved. */
  const named = () => name.value.trim() || sent.name

  async function save(): Promise<void> {
    const current = design.value
    if (!current) return
    const now = { name: named(), picked: picked.value, character: character.value, state: state.value }
    const body = Object.fromEntries((Object.keys(now) as (keyof typeof now)[]).filter((key) => now[key] !== sent[key]).map((key) => [key, now[key]]))
    if (!Object.keys(body).length) return
    saving.value = true
    try {
      let revision = current.revision
      for (let tries = 0; ; tries++) {
        try {
          const answer = await studioApi.update<unknown>(current.id, { revision, ...body })
          took(answer, ['revision', 'modified', 'name', 'picked', 'character'])
          if (design.value?.id === current.id) sent = now
          saveError.value = null
          return
        } catch (err) {
          // Another tab saved this design: its revision is taken over and this page's state goes on top.
          if (errorCode(err) !== 'revision_conflict' || tries === MAX_CONFLICT_RETRIES) throw err
          const newer = await studioApi.get<unknown>(current.id)
          took(newer, ['revision', 'pictures', 'size'])
          revision = newer.revision
        }
      }
    } catch (err) {
      saveError.value = message(err)
    } finally {
      saving.value = false
    }
  }

  /** Save what changed now; answers when the manager has it (or refused it: `saveError`). */
  function flush(): Promise<void> {
    clearTimeout(timer)
    timer = undefined
    const run = lane.then(save)
    lane = run
    return run
  }

  function later(now = false): void {
    clearTimeout(timer)
    if (now) void flush()
    else timer = setTimeout(() => void flush(), STUDIO_SAVE_DELAY_MS)
  }

  /** Replace the state; `now` for a change that is not typing. */
  function change(next: StudioState, now = false): void {
    state.value = next
    later(now)
  }

  const rename = (value: string) => ((name.value = value), later())
  const setStep = (step: StudioStep) => change({ ...state.value, step }, true)
  const setLook = (look: StudioLook) => change(withLook(state.value, look))
  const openSheet = (id: string) => change({ ...state.value, open: id }, true)
  const editSheet = (id: string, patch: Partial<Pick<StudioSheet, 'layout' | 'name' | 'wear'>>) => change(withSheet(state.value, id, (entry) => ({ ...entry, ...patch })), 'layout' in patch)
  const setFix = (id: string, slot: string, fix: string) => change(withView(state.value, id, slot, { fix }))
  const setBlocks = (blocks: StudioState['blocks']) => change({ ...state.value, blocks }, true)

  // ------------------------------------------------------------------ opening

  async function loadCatalog(): Promise<void> {
    const [known, list, answers] = await Promise.all([studioApi.engines().catch(() => null), studioApi.styles().catch(() => [] as StudioStyle[]), comfyApi.available()])
    engines.value = known
    styles.value = list
    comfy.value = answers
  }

  async function open(id: string): Promise<boolean> {
    await close()
    loading.value = true
    error.value = null
    try {
      adopt(await studioApi.get<unknown>(id))
    } catch (err) {
      error.value = message(err)
      return false
    } finally {
      loading.value = false
    }
    void sync()
    return true
  }

  /** A new design; with `image` of `from` it starts at the sheet, with a copy of that picture as the picked one. */
  async function create(title: string, first: StudioState, from?: { character: string; image?: string }): Promise<string | null> {
    await close()
    try {
      adopt(await studioApi.create<unknown>({ name: title, state: { ...first, style: first.style || style.value?.id || '', engine: first.engine || engine.value?.id || '' }, ...(from ?? {}) }))
      return design.value!.id
    } catch (err) {
      toasts.push(message(err), 'error')
      return null
    }
  }

  /** Leave the design: what was typed is saved, and the page stops listening. Its jobs go on in ComfyUI. */
  async function close(): Promise<void> {
    if (design.value) await flush()
    listen(false)
    design.value = null
    state.value = blankState()
    progress.value = {}
    cuts.clear()
  }

  // ------------------------------------------------------------------ styles

  function choose(task: 'draft' | 'edit', id: string): void {
    remember(task === 'draft' ? STUDIO_LAST_STYLE_KEY : STUDIO_LAST_ENGINE_KEY, id)
    change(task === 'draft' ? { ...state.value, style: id } : { ...state.value, engine: id }, true)
  }

  async function saveStyle(fields: StyleFields, id?: string): Promise<StudioStyle | null> {
    try {
      const saved = await studioApi.saveStyle(fields, id)
      styles.value = [...styles.value.filter((entry) => entry.id !== saved.id), saved].sort((a, b) => a.name.localeCompare(b.name))
      const task = taskOf(saved.family)
      if (task) choose(task, saved.id)
      if (wanted.value === task) wanted.value = null
      return saved
    } catch (err) {
      toasts.push(message(err), 'error')
      return null
    }
  }

  async function removeStyle(id: string): Promise<void> {
    try {
      await studioApi.removeStyle(id)
      styles.value = styles.value.filter((entry) => entry.id !== id)
    } catch (err) {
      toasts.push(message(err), 'error')
    }
  }

  /** The model files of these folders of ComfyUI, for the lists of the style dialog. */
  async function loadModels(folders: string[]): Promise<void> {
    const lists = await Promise.all(folders.map((folder) => comfyApi.models(folder).catch(() => [] as string[])))
    models.value = { ...models.value, ...Object.fromEntries(folders.map((folder, index) => [folder, lists[index]])) }
  }

  // ------------------------------------------------------------------ drawing

  const client = clientOf()
  /** The jobs this page is adding the pictures of, so a job is not taken twice. */
  const taking = new Set<string>()
  let stop: (() => void) | null = null
  let asking = false
  let again = false

  const waiting = computed(() => state.value.jobs.filter((job) => !job.failed))
  const shown = () => document.visibilityState !== 'hidden' && embedOnScreen()

  /** Listen to ComfyUI exactly while jobs wait and the page is on screen. */
  function listen(on = waiting.value.length > 0 && !!design.value && shown()): void {
    if (on === !!stop) return
    if (on) stop = comfySocket(client, heard)
    else {
      stop?.()
      stop = null
    }
  }

  function onShown(): void {
    listen()
    if (shown() && waiting.value.length) void sync()
  }
  watch(() => waiting.value.length, () => listen())
  document.addEventListener('visibilitychange', onShown)
  const unwatchScreen = onEmbedScreenChange(onShown)
  onScopeDispose(() => {
    document.removeEventListener('visibilitychange', onShown)
    unwatchScreen()
    clearTimeout(timer)
    listen(false)
    if (design.value) void flush()
  })

  const jobOf = (id: string) => state.value.jobs.find((job) => job.id === id)

  function heard(event: ComfyEvent): void {
    if (event.type === 'closed') {
      stop = null
      // ComfyUI went away or restarted: what became of the jobs is asked once, and the page listens again while any wait.
      void sync().then(() => listen())
      return
    }
    if (event.type === 'queue') return void sync()
    const job = jobOf(event.job)
    if (!job) return
    if (event.type === 'start') progress.value = { ...progress.value, [job.id]: 0 }
    else if (event.type === 'progress') progress.value = { ...progress.value, [job.id]: event.max ? event.value / event.max : 0 }
    else if (event.type === 'images') void take(job, event.images)
    else if (event.type === 'failed') change(failedJob(state.value, job.id, event.error || t('studio.job.failed')), true)
    else if (event.type === 'cancelled') change(withoutJob(state.value, job.id), true)
    // A job that ended without a picture for this page, as one that was answered from ComfyUI's cache, is asked about.
    else if (event.type === 'done' && !taking.has(job.id)) void sync()
  }

  /** Ask ComfyUI what became of the jobs of this design: the ones that ended while nobody listened. */
  async function sync(): Promise<void> {
    if (asking) return void (again = true)
    asking = true
    try {
      do {
        again = false
        const id = design.value?.id
        for (const job of waiting.value.filter((entry) => !taking.has(entry.id))) {
          let answer
          try {
            answer = await comfyApi.job(job.id)
          } catch {
            comfy.value = await comfyApi.available()
            return
          }
          if (design.value?.id !== id || !jobOf(job.id) || taking.has(job.id)) continue
          if (!answer) change(failedJob(state.value, job.id, t('studio.job.lost')), true)
          else if (answer.status === 'completed') await take(job, answer.images)
          else if (answer.status === 'failed') change(failedJob(state.value, job.id, answer.error || t('studio.job.failed')), true)
          else if (answer.status === 'cancelled') change(withoutJob(state.value, job.id), true)
          else if (answer.status === 'in_progress' && !(job.id in progress.value)) progress.value = { ...progress.value, [job.id]: 0 }
        }
      } while (again)
    } finally {
      asking = false
    }
  }

  /** Add the pictures of a finished job to the design and give them their place. A draft job brings several. */
  async function take(job: StudioJob, images: ComfyImage[]): Promise<void> {
    const current = design.value
    if (!current || taking.has(job.id)) return
    taking.add(job.id)
    try {
      if (!images.length) throw new Error(t('studio.job.empty'))
      let last = ''
      for (const image of job.kind === 'draft' ? images : images.slice(0, 1)) {
        const blob = await comfyApi.image(image)
        const answer = await studioApi.addPicture<unknown>(current.id, blob, pictureKind(job), { text: job.text, seed: job.seed, sheet: job.sheet, slot: job.slot, ...job.extra })
        took(answer.design, ['pictures', 'size'])
        last = answer.picture
      }
      if (design.value?.id === current.id && jobOf(job.id)) change(withResult(state.value, job, last), true)
    } catch (err) {
      if (design.value?.id === current.id && jobOf(job.id)) change(failedJob(state.value, job.id, message(err)), true)
    } finally {
      taking.delete(job.id)
      const { [job.id]: _, ...rest } = progress.value
      progress.value = rest
    }
  }

  function bodyOf(with_: StudioStyle, id: string, task: StudioTaskBody, look: StudioLookWords, references: string[], seed: number, batch?: number, loras: StudioLora[] = []): StudioPromptBody {
    const { id: _id, created: _created, modified: _modified, name: _name, ...fields } = with_
    return { style: { ...fields, loras: drawnLoras(fields.loras, loras) }, look: { ...look, name: named() }, task, seed, batch, references: references.map((picture) => ({ design: id, picture })) }
  }

  /**
   * Put one picture in the queue. Answers false when it was not queued; the reason was shown. `loras` are those of the
   * character, for a picture by the model of the drafts only: the edit model is of another family.
   */
  async function send(kind: StudioJobKind, sheetId: string, slot: string, task: StudioTaskBody, look: StudioLookWords, references: string[], extra: Record<string, unknown> = {}, batch?: number, loras: StudioLora[] = []): Promise<boolean> {
    const current = design.value
    const with_ = task.kind === 'draft' ? style.value : engine.value
    if (!current) return false
    if (!with_) {
      wanted.value = task.kind === 'draft' ? 'draft' : 'edit'
      return false
    }
    const seed = randomSeed()
    try {
      const prompt = await studioApi.prompt(bodyOf(with_, current.id, task, look, references, seed, batch, loras))
      // ComfyUI tells only who listens that a job started: the page listens before the job is in the queue.
      listen(true)
      const id = await comfyApi.queue(prompt.prompt, client)
      if (design.value?.id !== current.id) {
        void comfyApi.cancel(id)
        return false
      }
      const before = jobAt(state.value, sheetId, slot)
      if (before && !before.failed) void comfyApi.cancel(before.id)
      change(withJob(state.value, { id, kind, sheet: sheetId, slot, seed, text: prompt.text, created: Date.now(), failed: '', extra }), true)
      comfy.value = true
      return true
    } catch (err) {
      listen()
      toasts.push(message(err), 'error')
      return false
    }
  }

  const sizeOf = (slot: string) => engines.value?.views.find((view) => view.id === slot)?.size ?? 'body'

  /** Draw a place of a sheet: a view, or the picture its views are made from. What is written as wrong goes along. */
  async function draw(sheetId: string, slot: string): Promise<boolean> {
    const entry = sheetOf(state.value, sheetId)
    const active = jobAt(state.value, sheetId, slot)
    if (!entry || (active && !active.failed)) return false
    const drawing = drawingFor(state.value, entry, slot, picked.value)
    if ('blocked' in drawing) {
      toasts.push(t(`studio.blocked.${drawing.blocked}`), 'warning')
      return false
    }
    return send(slot === SOURCE ? 'source' : 'view', sheetId, slot, drawing.task, drawing.look, [drawing.reference])
  }

  /** Open the workflow of a place of a sheet in the ComfyUI tab, as a new workflow: nothing is queued. */
  async function openInComfy(sheetId: string, slot: string): Promise<boolean> {
    const entry = sheetOf(state.value, sheetId)
    const drawing = entry && drawingFor(state.value, entry, slot, picked.value)
    if (!design.value || !drawing || 'blocked' in drawing) return false
    if (!engine.value) {
      wanted.value = 'edit'
      return false
    }
    try {
      await studioApi.openWorkflow({ ...bodyOf(engine.value, design.value.id, drawing.task, drawing.look, [drawing.reference], randomSeed()), name: `${named()} - ${slot === SOURCE ? entry.kind : slot}` })
      toasts.push(t('studio.open.sent'), 'success')
      return true
    } catch (err) {
      toasts.push(message(err), 'error')
      return false
    }
  }

  /** Draw every view of a sheet that has no picture yet. */
  async function drawMissing(sheetId: string): Promise<void> {
    const entry = sheetOf(state.value, sheetId)
    for (const view of entry ? missingViews(state.value, entry) : []) if (!(await draw(sheetId, view))) return
  }

  /** Change the picture at a place of a sheet: another colour for a part, or a change in a sentence. The new picture takes the place. */
  async function alter(sheetId: string, slot: string, task: { kind: 'recolour'; part: string; colour: string } | { kind: 'change'; sentence: string }): Promise<boolean> {
    const entry = sheetOf(state.value, sheetId)
    const reference = slot === SOURCE && entry ? sourceOf(state.value, entry, picked.value) : pictureOf(entry, slot)
    if (!entry || !reference) return false
    const dressed = entry.kind !== 'base'
    return send(slot === SOURCE ? 'source' : 'view', sheetId, slot, { ...task, size: sizeOf(slot), dressed }, lookText(state.value.look, entry.kind === 'dress' ? entry.wear.trim() : undefined), [reference])
  }

  /** The whole sheet in one picture from the tags, by the model of the drafts: for a system without an edit model. */
  function quickSheet(sheetId: string): Promise<boolean> {
    const entry = sheetOf(state.value, sheetId)
    const active = jobAt(state.value, sheetId, QUICK)
    if (!entry || (active && !active.failed)) return Promise.resolve(false)
    const look = entry.kind === 'base' ? { ...state.value.look, outfit: null } : state.value.look
    return send('source', sheetId, QUICK, { kind: 'draft', sheet: true }, lookText(look, entry.kind === 'dress' ? entry.wear.trim() : undefined), [], {}, undefined, look.loras)
  }

  /** Drafts of a look: `count` pictures in one job. The look goes along with each, so its tags can be taken again. */
  const drawDrafts = (look: StudioLook = state.value.look, count = 4) => send('draft', '', `draft:${Date.now()}`, { kind: 'draft' }, lookText(look), [], { look }, count, look.loras)

  /** A draft with one thing changed, made by the edit model from that draft. */
  const alterDraft = (picture: string, sentence: string) =>
    send('draft', '', `draft:${Date.now()}`, { kind: 'change', sentence, dressed: !!state.value.look.outfit }, lookText(state.value.look), [picture], { look: state.value.look, from: picture })

  async function cancel(id: string): Promise<void> {
    const job = jobOf(id)
    if (!job) return
    change(withoutJob(state.value, id), true)
    if (!job.failed) await comfyApi.cancel(id).catch(() => undefined)
  }

  // ------------------------------------------------------------------ the design

  /** Make the sheet from this picture. */
  function pick(picture: string): void {
    picked.value = picture
    change({ ...state.value, step: 'sheet' }, true)
  }

  /** Take the look a draft was drawn with. */
  const useLook = (picture: StudioPicture): void => setLook(studioState({ look: picture.note.look }).look)

  /** A sheet of the base dressed in something else; its first picture is drawn at once. */
  async function dress(title: string, wear: string): Promise<void> {
    const id = `dress-${Date.now().toString(36)}`
    change(withDress(state.value, id, title, wear), true)
    await draw(id, SOURCE)
  }

  function removeSheet(id: string): void {
    for (const job of state.value.jobs.filter((entry) => entry.sheet === id && !entry.failed)) void comfyApi.cancel(job.id).catch(() => undefined)
    change(withoutSheet(state.value, id), true)
  }

  async function removePictures(ids: string[]): Promise<void> {
    const current = design.value
    if (!current || !ids.length) return
    busy.value = 'clean'
    try {
      await flush()
      took((await studioApi.removePictures<unknown>(current.id, { ids })).design, ['pictures', 'size', 'picked'])
      if (ids.includes(picked.value)) sent.picked = picked.value = ''
    } catch (err) {
      toasts.push(message(err), 'error')
    } finally {
      busy.value = null
    }
  }

  /** Add a picture of the user's own to the drafts. */
  async function addOwn(picture: Blob): Promise<string | null> {
    if (!design.value) return null
    try {
      const answer = await studioApi.addPicture<unknown>(design.value.id, picture, 'draft', { own: true, look: state.value.look })
      took(answer.design, ['pictures', 'size'])
      return answer.picture
    } catch (err) {
      toasts.push(message(err), 'error')
      return null
    }
  }
  const removeUnused = () => removePictures(unused.value.map((picture) => picture.id))

  // ------------------------------------------------------------------ sheets as pictures

  /** The cut-out figure per picture: finding it takes a moment, and a sheet is put together again on every change. */
  const cuts = new Map<string, Promise<Omit<SheetView, 'view'>>>()

  function cutOf(picture: string): Promise<Omit<SheetView, 'view'>> {
    const id = design.value!.id
    let cut = cuts.get(picture)
    if (!cut) {
      cut = loadPixels(studioPictureUrl(id, picture)).then((pixels) => ({ pixels, cut: cutFigure(pixels) }))
      cut.catch(() => cuts.delete(picture))
      cuts.set(picture, cut)
    }
    return cut
  }

  /** Both sheets of a sheet as it is now: the reference sheet, and the design sheet when a block says something. */
  async function compose(entry: StudioSheet): Promise<StudioComposed> {
    const views: SheetView[] = []
    for (const view of viewIds(entry)) if (pictureOf(entry, view)) views.push({ view, ...(await cutOf(pictureOf(entry, view))) })
    const reference = drawSheet(entry.layout, views)
    const show = state.value.blocks
    const block = build.value && (show.proportions || show.colours) ? designBlock(build.value, sheetSubject(state.value.look, entry), show) : null
    if (block) await blockFonts()
    return { reference, design: block ? drawDesignSheet(reference, block) : null, views: views.length }
  }

  /** Put a sheet in the design as a picture; answers its id. */
  async function keep(canvas: HTMLCanvasElement, entry: StudioSheet, which: 'reference' | 'design'): Promise<{ id: string; blob: Blob }> {
    const blob = await canvasBlob(canvas)
    const answer = await studioApi.addPicture<unknown>(design.value!.id, blob, 'sheet', { sheet: entry.id, which })
    took(answer.design, ['pictures', 'size'])
    return { id: answer.picture, blob }
  }

  /** Try the sheet: one scene, drawn with the reference sheet as the only thing the edit model sees of the character. */
  async function tryScene(sheetId: string, scene: string): Promise<boolean> {
    const entry = sheetOf(state.value, sheetId)
    if (!entry || !design.value) return false
    busy.value = 'try'
    try {
      const composed = await compose(entry)
      const reference = composed.views ? [(await keep(composed.reference, entry, 'reference')).id] : TRY_VIEWS.map((view) => pictureOf(entry, view)).filter(Boolean)
      if (!reference.length) {
        toasts.push(t('studio.try.empty'), 'warning')
        return false
      }
      return await send('try', sheetId, `try:${Date.now()}`, { kind: 'try', scene, dressed: entry.kind !== 'base' }, lookText(state.value.look, entry.kind === 'dress' ? entry.wear.trim() : undefined), reference, { scene })
    } catch (err) {
      toasts.push(message(err), 'error')
      return false
    } finally {
      busy.value = null
    }
  }

  // ------------------------------------------------------------------ saving to a character

  const file = (blob: Blob, title: string) => new File([blob], `${title}.${blob.type === 'image/jpeg' ? 'jpg' : blob.type === 'image/webp' ? 'webp' : 'png'}`, { type: blob.type || 'image/png' })

  /**
   * Save a sheet to the character of the design, which is made first when there is none (**Save character**), or as a
   * new outfit of it for a dress sheet (**Save as outfit**). The reference sheet goes first with the role Sheet, so
   * Character Image gives it to a workflow; the views follow, and the design sheet when it has blocks. The base sheet
   * goes in without an outfit: that is what "No outfit" gives. A new character has the name of the design: a `title`
   * that differs renames the design with it. The LoRAs of the look the character does not have yet are added last, so a
   * refused one costs no picture.
   */
  async function saveCharacter(sheetId: string, title = ''): Promise<Character | null> {
    const current = design.value
    const entry = sheetOf(state.value, sheetId)
    if (!current || !entry) return null
    const composed = await compose(entry).catch((err) => void toasts.push(message(err), 'error'))
    if (!composed) return null
    const plan = savedPictures(entry, !!composed.design)
    if (!plan.length) {
      toasts.push(t('studio.save.empty'), 'warning')
      return null
    }
    busy.value = 'character'
    try {
      const look = state.value.look
      let target = character.value ? await charactersApi.get(character.value).catch(() => null) : null
      let outfit = entry.kind === 'base' ? '' : entry.saved
      if (!target) {
        target = await charactersApi.create(characterFields(look, title.trim() || named()))
        if (title.trim() && title.trim() !== named()) rename(title.trim())
        if (entry.kind === 'outfit') outfit = target.outfits[0]?.id ?? ''
        else outfit = ''
      }
      if (entry.kind !== 'base' && !target.outfits.some((known) => known.id === outfit)) {
        const before = new Set(target.outfits.map((known) => known.id))
        const added = entry.kind === 'dress' ? { name: entry.name.trim() || t('studio.dress.unnamed'), tags: entry.wear, description: '' } : { name: look.outfit?.name.trim() || t('studio.dress.unnamed'), tags: look.outfit?.tags ?? '', description: look.outfit?.description ?? '', palette: look.outfit?.palette }
        target = await charactersApi.update(target.id, { revision: target.revision, outfits: [...target.outfits, added] })
        outfit = target.outfits.find((known) => !before.has(known.id))?.id ?? ''
      }
      const placed: { id: string; role: CharacterImageRole }[] = []
      const problems: string[] = []
      for (const item of plan) {
        const source = item.source
        const made = 'picture' in source ? { id: source.picture, blob: await (await plainFetch(studioPictureUrl(current.id, source.picture))).blob() } : await keep(source.sheet === 'design' ? composed.design! : composed.reference, entry, source.sheet)
        if (!target.images.some((image) => image.id === made.id)) {
          const answer = await charactersApi.addImage(target.id, target.revision, file(made.blob, 'picture' in source ? 'view' : `${source.sheet}-sheet`), outfit)
          target = answer.character
          problems.push(...answer.errors)
        }
        if (target.images.some((image) => image.id === made.id)) placed.push({ id: made.id, role: item.role })
      }
      // The new pictures go first in their order, and an older sheet of the same outfit keeps its role behind them.
      const first = placed.map(({ id, role }) => ({ id, role, outfit, nsfw_level: target!.images.find((image) => image.id === id)?.nsfw_level ?? 0 }))
      const rest = target.images.filter((image) => !placed.some((entry) => entry.id === image.id)).map(({ id, role, outfit: worn, nsfw_level }) => ({ id, role, outfit: worn, nsfw_level }))
      target = await charactersApi.update(target.id, { revision: target.revision, images: [...first, ...rest], design: current.id })
      const loras = newEntries(look.loras, target.loras)
      if (loras.length) {
        try {
          target = await charactersApi.update(target.id, { revision: target.revision, loras: [...target.loras.map(storedEntry), ...loras] })
        } catch (err) {
          problems.push(t('studio.save.lorasFailed', { error: message(err) }))
        }
      }
      character.value = target.id
      change(withSheet(state.value, sheetId, (known) => ({ ...known, saved: outfit })), true)
      await flush()
      if (problems.length) toasts.push(problems.join(' '), 'warning')
      else toasts.push(t('studio.save.done', { name: target.name }), 'success')
      return target
    } catch (err) {
      toasts.push(message(err), 'error')
      return null
    } finally {
      busy.value = null
    }
  }

  return {
    design, state, name, picked, character, pictures, loading, error, saving, saveError, busy,
    engines, styles, style, engine, comfy, models, wanted, progress, unused, build,
    loadCatalog, open, create, close, flush, rename, setStep, setLook, openSheet, editSheet, setFix, setBlocks,
    stylesFor, choose, saveStyle, removeStyle, loadModels,
    draw, drawMissing, quickSheet, openInComfy, alter, drawDrafts, alterDraft, cancel, sync,
    pick, useLook, dress, removeSheet, removePictures, removeUnused, addOwn, compose, tryScene, saveCharacter,
  }
}

export type StudioStore = ReturnType<typeof useStudio>
