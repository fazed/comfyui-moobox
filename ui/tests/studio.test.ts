/**
 * The Studio without its screens: what a design means (utils/studio.ts), what ComfyUI's answers say (api/comfy.ts), and
 * the store that draws through ComfyUI's queue and saves a sheet to a character (composables/useStudio.ts).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, type EffectScope } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { comfyError, comfyEvent, outputImages } from '@/api/comfy'
import { setFetch } from '@/api/http'
import { resetCharacterBuild } from '@/composables/useCharacterBuild'
import { useToasts } from '@/composables/useFeedback'
import { STUDIO_SAVE_DELAY_MS, useStudio, type StudioStore } from '@/composables/useStudio'
import { shadeOf, withColourWord, wordFor } from '@/utils/characterColours'
import {
  blankLook, blankState, characterFields, drawingFor, drawnLoras, lookOfCharacter, lookText, missingViews, newEntries, pictureKind, QUICK, savedPictures, sheetOf, SOURCE, sourceOf, studioState, unusedPictures, withDress, withJob,
  withLook, withResult, withView, type StudioJob, type StudioLook, type StudioState,
} from '@/utils/studio'
import { character, lora, OUTFIT } from './characterBackend'
import { DESIGN, FakeSocket, installStudio, picture, sha, style, textOf, type StudioBackend } from './studioBackend'

vi.mock('@/utils/sheet', async (original) => ({
  ...(await original<typeof import('@/utils/sheet')>()),
  // A sheet is told apart by the pictures it was put together from.
  loadPixels: async (source: string) => ({ width: 1, height: 1, data: new Uint8ClampedArray(4), source: source.split('/').pop()!.replace(/^0+/, '') }),
  cutFigure: () => ({ box: null, background: '#ffffff', alpha: new Uint8ClampedArray(1), touches: [], share: 0 }),
  drawSheet: (_layout: string, views: { pixels: { source: string } }[]) => ({ sheet: `reference sheet of ${views.map((view) => view.pixels.source).join(' and ')}` }),
  drawDesignSheet: () => ({ sheet: 'design sheet' }),
  canvasBlob: async (canvas: { sheet: string }) => new Blob([canvas.sheet], { type: 'image/png' }),
}))

const LOOK: StudioLook = { ...blankLook(), face: 'red hair, green eyes', body: 'tall', outfit: { name: 'Coat', tags: 'red coat, boots', description: '', palette: {} } }
const OWN = [{ name: 'people\\mira.safetensors', strength: 0.7 }]
const job = (id: string, slot: string, overrides: Partial<StudioJob> = {}): StudioJob => ({ id, kind: 'view', sheet: 'outfit', slot, seed: 1, text: '', created: 1, failed: '', extra: {}, ...overrides })
const state = (overrides: Partial<StudioState> = {}): StudioState => ({ ...blankState(LOOK, 'sheet'), ...overrides })

describe('a design', () => {
  it('starts with a sheet of the outfit and one of the base, or the base alone', () => {
    expect(blankState(LOOK).sheets.map((entry) => [entry.id, entry.kind, entry.layout])).toEqual([['outfit', 'outfit', 'turnaround'], ['base', 'base', 'turnaround']])
    expect(blankState({ ...LOOK, outfit: null }).sheets.map((entry) => entry.id)).toEqual(['base'])
    expect(blankState(LOOK, 'sheet', OUTFIT).sheets[0].saved).toBe(OUTFIT)
  })

  it('opens what another version stored, and leaves out what it cannot read', () => {
    const opened = studioState({ step: 'later', look: { name: 'Mira', outfit: null, extra: 1 }, sheets: [{ id: 'base', kind: 'base', layout: 'cube', views: { front: { picture: 'p' }, side: 4 } }, { id: 'x', kind: 'poster' }], open: 'gone', jobs: [{ id: 'j' }, { kind: 'view' }] })
    expect(opened.step).toBe('look')
    expect(opened.look.outfit).toBeNull()
    expect(opened.look.base).toBe('tshirt_leggings')
    expect(opened.sheets).toEqual([{ id: 'base', kind: 'base', name: '', wear: '', layout: 'turnaround', saved: '', views: { front: { picture: 'p', fix: '' }, side: { picture: '', fix: '' } } }])
    expect(opened.open).toBe('base')
    expect(opened.jobs).toEqual([job('j', '', { sheet: '', seed: 0, created: 0 })])
    expect(studioState(null)).toEqual(blankState())
  })

  it('takes the look of a character in one outfit, and gives it back as the fields of a new one', () => {
    const from = character({ base: 'nude', proportions: { figure: 'female', measures: { waist: 'narrow' } } })
    expect(lookOfCharacter(from, OUTFIT)).toMatchObject({ face: 'red hair', extra: '', base: 'nude', outfit: { name: 'Armor', tags: 'silver armor' }, proportions: { figure: 'female' } })
    expect(lookOfCharacter(from, '').outfit).toBeNull()
    expect(lookOfCharacter(character(), '').base).toBe('tshirt_leggings')
    expect(characterFields(LOOK, 'Mira')).toMatchObject({ name: 'Mira', face: 'red hair, green eyes', outfits: [{ name: 'Coat', tags: 'red coat, boots' }] })
    expect(characterFields({ ...LOOK, outfit: null }, 'Mira').outfits).toEqual([])
  })

  it('opens an older look without other tags and LoRAs, and drops the name it had', () => {
    const { look } = studioState({ look: { name: 'Old name', face: 'red hair' } })
    expect(look).toEqual({ ...blankLook(), face: 'red hair' })
    const odd = studioState({ look: { extra: 4, loras: [{ name: 'a', strength: 'x' }, { strength: 1 }, null, { name: 'b', strength: 0.5, more: 1 }] } }).look
    expect([odd.extra, odd.loras]).toEqual(['', [{ name: 'a', strength: 1 }, { name: 'b', strength: 0.5 }]])
    expect(studioState({ look: { loras: 'a' } }).look.loras).toEqual([])
  })

  it('puts the other tags behind those of the body', () => {
    const look = { ...LOOK, body: 'tall, ', extra: '(red bag:1.2)' }
    expect([lookText(look).body, characterFields(look, 'Mira').body]).toEqual(['tall, (red bag:1.2)', 'tall, (red bag:1.2)'])
    expect([lookText({ ...look, body: '' }).body, lookText({ ...look, extra: ' ' }).body]).toEqual(['(red bag:1.2)', 'tall'])
  })

  it('loads the LoRAs of the character after those of the style, each once', () => {
    const own = [{ name: 'B\\ink.safetensors', strength: 1 }, { name: '', strength: 1 }, { name: 'mira.safetensors', strength: 0.7 }, { name: 'mira.safetensors', strength: 0.2 }]
    expect(drawnLoras([{ name: 'b/ink.safetensors', strength: 0.5 }], own)).toEqual([{ name: 'b/ink.safetensors', strength: 0.5 }, { name: 'mira.safetensors', strength: 0.7 }])
  })

  it('gives a character only the LoRAs it does not have, also when one was moved', () => {
    const own = [{ name: 'people\\mira.safetensors', strength: 0.7 }, { name: 'NEW/coat.safetensors', strength: 1 }, { name: 'a.safetensors', strength: 1 }]
    expect(newEntries(own, [lora('a.safetensors'), lora('old/coat.safetensors', { current_name: 'new/coat.safetensors' })])).toEqual([{ sha256: '', name: 'people/mira.safetensors', strength: 0.7, clip_strength: 0.7, active: true }])
  })

  it('draws the views of the outfit from the picked picture', () => {
    const current = state()
    expect(drawingFor(current, sheetOf(current, 'outfit')!, 'side', '')).toEqual({ blocked: 'picked' })
    const fixed = withView(current, 'outfit', 'side', { fix: ' the boots are gone ' })
    expect(drawingFor(fixed, sheetOf(fixed, 'outfit')!, 'side', 'picked')).toEqual({ task: { kind: 'view', view: 'side', dressed: true, fix: 'the boots are gone' }, look: expect.objectContaining({ outfit: { tags: 'red coat, boots', description: '' } }), reference: 'picked' })
  })

  it('draws the base first and its views from that picture; a look without an outfit is its own base', () => {
    const current = state()
    const base = sheetOf(current, 'base')!
    expect(drawingFor(current, base, SOURCE, 'picked')).toMatchObject({ task: { kind: 'base' }, reference: 'picked' })
    expect(drawingFor(current, base, 'front', 'picked')).toEqual({ blocked: 'base' })
    const drawn = withView(current, 'base', SOURCE, { picture: 'body' })
    expect(drawingFor(drawn, sheetOf(drawn, 'base')!, 'front', 'picked')).toMatchObject({ task: { kind: 'view', view: 'front', dressed: false }, reference: 'body' })
    const bare = state({ ...blankState({ ...LOOK, outfit: null }, 'sheet') })
    expect(sourceOf(bare, sheetOf(bare, 'base')!, 'picked')).toBe('picked')
    expect(drawingFor(bare, sheetOf(bare, 'base')!, 'back', 'picked')).toMatchObject({ task: { view: 'back', dressed: false }, reference: 'picked' })
  })

  it('dresses the base in something else', () => {
    const current = withDress(state(), 'dress-1', 'Armour', 'plate armour')
    expect(current.open).toBe('dress-1')
    const dress = sheetOf(current, 'dress-1')!
    expect(dress.layout).toBe('outfit')
    expect(drawingFor(current, dress, SOURCE, 'picked')).toEqual({ blocked: 'base' })
    const based = withView(current, 'base', SOURCE, { picture: 'body' })
    expect(drawingFor(based, dress, SOURCE, 'picked')).toMatchObject({ task: { kind: 'dress', wear: 'plate armour' }, reference: 'body' })
    expect(drawingFor(based, { ...dress, wear: 'plate armour, ' }, SOURCE, 'picked')).toMatchObject({ task: { wear: 'plate armour' } })
    expect(drawingFor(based, { ...dress, wear: ' ' }, SOURCE, 'picked')).toEqual({ blocked: 'wear' })
    const worn = withView(based, 'dress-1', SOURCE, { picture: 'armoured' })
    expect(drawingFor(worn, sheetOf(worn, 'dress-1')!, 'back', 'picked')).toMatchObject({ task: { kind: 'view', view: 'back', dressed: true }, look: { outfit: { tags: 'plate armour' } }, reference: 'armoured' })
  })

  it('knows which views are missing, and keeps a job per place', () => {
    const current = withJob(withJob(withView(state(), 'outfit', 'front', { picture: 'a' }), job('j1', 'side')), job('j2', 'back', { failed: 'no memory' }))
    expect(missingViews(current, sheetOf(current, 'outfit')!)).toEqual(['threequarter', 'back', 'face', 'smile'])
    expect(withJob(current, job('j3', 'side')).jobs.map((entry) => entry.id)).toEqual(['j2', 'j3'])
    const done = withResult(withView(current, 'outfit', 'side', { fix: 'too dark' }), job('j1', 'side'), 'new')
    expect(sheetOf(done, 'outfit')!.views.side).toEqual({ picture: 'new', fix: '' })
    expect(done.jobs.map((entry) => entry.id)).toEqual(['j2'])
    expect(withResult(current, job('j9', 'draft:1', { kind: 'draft', sheet: '' }), 'new').sheets).toEqual(current.sheets)
    expect([pictureKind(job('a', 'front')), pictureKind(job('a', SOURCE, { kind: 'source' })), pictureKind(job('a', QUICK, { kind: 'source' })), pictureKind(job('a', 'try:1', { kind: 'try' }))]).toEqual(['view', 'view', 'sheet', 'try'])
  })

  it('gains and loses the sheet of the outfit with the look', () => {
    const bare = withLook(state(), { ...LOOK, outfit: null })
    expect(bare.sheets.map((entry) => entry.id)).toEqual(['base'])
    expect(bare.open).toBe('base')
    expect(withLook(bare, LOOK).sheets.map((entry) => entry.id)).toEqual(['outfit', 'base'])
  })

  it('saves the reference sheet first, then the views by their role', () => {
    const current = withView(withView(withView(state(), 'outfit', 'front', { picture: 'f' }), 'outfit', 'face', { picture: 'g' }), 'outfit', 'side', { picture: 's' })
    const entry = sheetOf(current, 'outfit')!
    expect(savedPictures(entry, true)).toEqual([
      { source: { sheet: 'reference' }, role: 'sheet' }, { source: { picture: 'f' }, role: 'full_body' }, { source: { picture: 's' }, role: 'other' }, { source: { picture: 'g' }, role: 'face' }, { source: { sheet: 'design' }, role: 'other' },
    ])
    expect(savedPictures(entry, false)).toHaveLength(4)
    expect(savedPictures(sheetOf(state(), 'outfit')!, true)).toEqual([])
    // A quick sheet is a sheet already.
    const quick = withView(state(), 'outfit', QUICK, { picture: 'q' })
    expect(savedPictures(sheetOf(quick, 'outfit')!, true)).toEqual([{ source: { picture: 'q' }, role: 'sheet' }])
  })

  it('counts as unused what nothing shows any more', () => {
    const current = withView(state(), 'outfit', 'front', { picture: sha(3) })
    const pictures = [picture(1), picture(2), picture(3, 'view'), picture(4, 'view'), picture(5, 'sheet'), picture(6, 'try'), picture(7, 'source')]
    expect(unusedPictures(current, sha(1), pictures).map((entry) => entry.id)).toEqual([sha(2), sha(4), sha(5)])
  })
})

describe('the words of a colour', () => {
  it('names the nearest shade and writes it in the tags', () => {
    expect([wordFor(shadeOf('red')), wordFor(shadeOf('burgundy'))]).toEqual(['red', 'burgundy'])
    expect(wordFor('not a colour')).toBe('')
    expect(withColourWord('red scarf, blue eyes, long hair', 'scarf', 'mustard')).toBe('mustard scarf, blue eyes, long hair')
    expect(withColourWord('red_scarf, boots', 'scarf', 'dark green')).toBe('dark_green_scarf, boots')
    expect(withColourWord('red scarf', 'coat', 'mustard')).toBe('red scarf')
    expect(withColourWord('short red hair, long_dark_blue_coat', 'hair', 'silver')).toBe('short silver hair, long_dark_blue_coat')
    expect(withColourWord('short red hair, long_dark_blue_coat', 'coat', 'mustard')).toBe('short red hair, long_mustard_coat')
  })
})

describe('the answers of ComfyUI', () => {
  it('reads what the socket says about a job and about the queue', () => {
    expect(comfyEvent({ type: 'execution_start', data: { prompt_id: 'a' } })).toEqual({ type: 'start', job: 'a' })
    expect(comfyEvent({ type: 'progress', data: { prompt_id: 'a', value: 3, max: 10 } })).toEqual({ type: 'progress', job: 'a', value: 3, max: 10 })
    expect(comfyEvent({ type: 'executed', data: { prompt_id: 'a', output: { images: [{ filename: 'a.png', subfolder: '', type: 'temp' }] } } })).toEqual({ type: 'images', job: 'a', images: [{ filename: 'a.png', subfolder: '', type: 'temp' }] })
    expect(comfyEvent({ type: 'executed', data: { prompt_id: 'a', output: { text: ['x'] } } })).toBeNull()
    expect(comfyEvent({ type: 'execution_success', data: { prompt_id: 'a' } })).toEqual({ type: 'done', job: 'a' })
    expect(comfyEvent({ type: 'execution_interrupted', data: { prompt_id: 'a' } })).toEqual({ type: 'cancelled', job: 'a' })
    expect(comfyEvent({ type: 'execution_error', data: { prompt_id: 'a', node_type: 'KSampler', exception_message: 'out of memory' } })).toEqual({ type: 'failed', job: 'a', error: 'KSampler: out of memory' })
    expect(comfyEvent({ type: 'status', data: { status: { exec_info: { queue_remaining: 1 } } } })).toEqual({ type: 'queue' })
    expect(comfyEvent({ type: 'crystools.monitor', data: {} })).toBeNull()
  })

  it('names the node a refused workflow fails on', () => {
    expect(comfyError({ error: { message: 'Prompt outputs failed validation' }, node_errors: { model: { class_type: 'UNETLoader', errors: [{ message: 'Value not in list', details: "unet_name: 'edit.safetensors'" }] } } })).toBe("UNETLoader: Value not in list: unet_name: 'edit.safetensors'")
    expect(comfyError({ error: { message: 'Prompt has no outputs' } })).toBe('Prompt has no outputs')
    expect(comfyError(null)).toBe('')
    expect(outputImages({ a: { images: [{ filename: 'a.png' }] }, b: { text: [] } })).toEqual([{ filename: 'a.png', subfolder: '', type: 'temp' }])
  })
})

describe('the store', () => {
  let backend: StudioBackend
  let scope: EffectScope
  let studio: StudioStore

  /** Until the requests that are under way were answered: reading a file of a form takes a turn of the event loop each. */
  const idle = async () => {
    for (let turn = 0; turn < 30; turn++) {
      await new Promise((resolve) => setImmediate(resolve))
      await flushPromises()
    }
  }
  const settle = async () => {
    await idle()
    await vi.advanceTimersByTimeAsync(STUDIO_SAVE_DELAY_MS)
    await idle()
  }
  const start = async (overrides: Parameters<typeof installStudio>[0] = {}, prepare: (backend: StudioBackend) => void = () => undefined) => {
    backend = installStudio({ picked: sha(1), pictures: [picture(1)], state: state(), ...overrides })
    prepare(backend)
    scope = effectScope()
    studio = scope.run(() => useStudio())!
    await studio.loadCatalog()
    await studio.open(DESIGN)
    await flushPromises()
  }
  const finish = (id: string, images = [{ filename: `${id}.png`, subfolder: '', type: 'temp' }]) => (backend.jobs[id] = { status: 'completed', images, error: '' })
  const stored = () => studioState(backend.stored.state)

  beforeEach(() => {
    // The file reader of the test page waits with setImmediate, which stays real.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    sessionStorage.clear()
    localStorage.clear()
    resetCharacterBuild()
  })
  afterEach(() => {
    scope?.stop()
    setFetch(null)
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('opens a design and listens to ComfyUI only while a job waits', async () => {
    await start()
    expect(studio.design.value?.name).toBe('Mira')
    expect(studio.comfy.value).toBe(true)
    expect([studio.style.value?.id, studio.engine.value?.id]).toEqual(['s1', 'e1'])
    expect(FakeSocket.all).toHaveLength(0)
    expect(await studio.draw('outfit', 'side')).toBe(true)
    expect(FakeSocket.open).toHaveLength(1)
    expect(String(FakeSocket.open[0].url)).toContain(`clientId=${backend.queued[0].client}`)
    // The socket was open before the job was queued, or the start of the job is never heard.
    expect(backend.queued[0].listening).toBe(1)
    FakeSocket.open[0].say('execution_interrupted', { prompt_id: 'job1' })
    await flushPromises()
    expect(studio.state.value.jobs).toEqual([])
    expect(FakeSocket.open).toHaveLength(0)
  })

  it('draws a view: the workflow of the manager goes into the queue and the job into the design', async () => {
    await start()
    studio.setFix('outfit', 'side', 'the boots are gone')
    await studio.draw('outfit', 'side')
    await settle()
    const [sent] = backend.posts('studio/prompt')
    expect(sent).toMatchObject({ style: { family: 'qwen_edit', models: { model: 'edit.safetensors' } }, task: { kind: 'view', view: 'side', dressed: true, fix: 'the boots are gone' }, references: [{ design: DESIGN, picture: sha(1) }] })
    expect(sent.style).not.toHaveProperty('name')
    expect(backend.queued[0].prompt).toEqual({ task: { class_type: 'Task', inputs: sent } })
    expect(stored().jobs).toMatchObject([{ id: 'job1', kind: 'view', sheet: 'outfit', slot: 'side', text: 'text of view side', seed: sent.seed }])
    // The same place is not drawn twice at once.
    expect(await studio.draw('outfit', 'side')).toBe(false)
    expect(backend.queued).toHaveLength(1)
  })

  it('adds the picture of a finished job to the design and gives it its place', async () => {
    await start()
    studio.setFix('outfit', 'side', 'too dark')
    await studio.draw('outfit', 'side')
    const socket = FakeSocket.open[0]
    socket.say('progress', { prompt_id: 'job1', value: 5, max: 10 })
    expect(studio.progress.value).toEqual({ job1: 0.5 })
    socket.say('progress', { prompt_id: 'someone-else', value: 5, max: 10 })
    expect(Object.keys(studio.progress.value)).toEqual(['job1'])
    socket.say('executed', { prompt_id: 'job1', output: { images: [{ filename: 'side.png', subfolder: '', type: 'temp' }] } })
    await flushPromises()
    await settle()
    const [form] = backend.forms('pictures')
    expect([form.get('kind'), JSON.parse(String(form.get('note')))]).toEqual(['view', expect.objectContaining({ text: 'text of view side', sheet: 'outfit', slot: 'side' })])
    expect(await textOf(form.get('files') as File)).toBe('picture side.png')
    const added = backend.stored.pictures.at(-1)!.id
    expect(stored().sheets[0].views.side).toEqual({ picture: added, fix: '' })
    expect(stored().jobs).toEqual([])
    expect(studio.pictures.value.map((entry) => entry.id)).toEqual([sha(1), added])
    expect(studio.progress.value).toEqual({})
    expect(FakeSocket.open).toHaveLength(0)
  })

  it('keeps a failed job with its reason until it is drawn again or dismissed', async () => {
    await start()
    await studio.draw('outfit', 'side')
    FakeSocket.open[0].say('execution_error', { prompt_id: 'job1', node_type: 'KSampler', exception_message: 'out of memory' })
    await settle()
    expect(stored().jobs).toMatchObject([{ id: 'job1', failed: 'KSampler: out of memory' }])
    expect(await studio.draw('outfit', 'side')).toBe(true)
    expect(studio.state.value.jobs.map((entry) => [entry.id, entry.failed])).toEqual([['job2', '']])
    // A failed job is gone in ComfyUI already: dismissing it cancels nothing.
    expect(backend.cancelled).toEqual([])
    await studio.cancel('job2')
    expect(backend.cancelled).toEqual(['job2'])
    expect(studio.state.value.jobs).toEqual([])
  })

  it('finds out what became of its jobs after the page was away', async () => {
    const jobs = [job('done', 'side'), job('lost', 'back'), job('broken', 'front'), job('running', 'face'), job('old', 'smile', { failed: 'no memory' })]
    await start({ state: state({ jobs }) }, (queue) => {
      queue.jobs.done = { status: 'completed', images: [{ filename: 'done.png', subfolder: '', type: 'temp' }], error: '' }
      queue.jobs.broken = { status: 'failed', images: [], error: 'out of memory' }
      queue.jobs.running = { status: 'in_progress', images: [], error: '' }
    })
    await settle()
    expect(stored().jobs.map((entry) => [entry.id, entry.failed])).toEqual([
      ['lost', 'ComfyUI no longer knows this picture: it was restarted before the picture was drawn. Draw it again.'], ['broken', 'out of memory'], ['running', ''], ['old', 'no memory'],
    ])
    expect(stored().sheets[0].views.side.picture).toBe(backend.stored.pictures.at(-1)!.id)
    expect(FakeSocket.open).toHaveLength(1)
    // The job ComfyUI is drawing shows as drawing, not as waiting.
    expect(studio.progress.value).toEqual({ running: 0 })
    // A change of the queue that ended a job nobody told this page about.
    finish('running')
    FakeSocket.open[0].say('status', { status: {} })
    await flushPromises()
    await settle()
    expect(stored().jobs.map((entry) => entry.id)).toEqual(['lost', 'broken', 'old'])
    expect(FakeSocket.open).toHaveLength(0)
  })

  it('asks again and listens again when ComfyUI dropped the connection', async () => {
    await start()
    await studio.draw('outfit', 'side')
    const first = FakeSocket.open[0]
    finish('job1')
    first.drop()
    await flushPromises()
    await settle()
    expect(stored().sheets[0].views.side.picture).toBeTruthy()
    expect(FakeSocket.all).toHaveLength(1)
    await studio.draw('outfit', 'back')
    FakeSocket.open[0].drop()
    await flushPromises()
    expect(FakeSocket.open).toHaveLength(1)
    expect(FakeSocket.all).toHaveLength(3)
  })

  it('does not listen while the page is hidden, and asks when it is shown again', async () => {
    await start()
    await studio.draw('outfit', 'side')
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    document.dispatchEvent(new Event('visibilitychange'))
    expect(FakeSocket.open).toHaveLength(0)
    finish('job1')
    visibility.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    await settle()
    expect(stored().sheets[0].views.side.picture).toBeTruthy()
    visibility.mockRestore()
  })

  it('stops listening and saves when the page is left', async () => {
    await start()
    await studio.draw('outfit', 'side')
    studio.rename('Mira the second')
    const remove = vi.spyOn(document, 'removeEventListener')
    scope.stop()
    await flushPromises()
    expect(FakeSocket.open).toHaveLength(0)
    expect(remove).toHaveBeenCalledWith('visibilitychange', expect.any(Function))
    expect(backend.stored.name).toBe('Mira the second')
    // The job goes on in ComfyUI: leaving cancels nothing.
    expect(backend.cancelled).toEqual([])
  })

  it('asks for a style instead of drawing without one, and shows why the manager refused', async () => {
    await start()
    backend.styles = [style('s1', 'sdxl')]
    await studio.loadCatalog()
    expect(await studio.draw('outfit', 'side')).toBe(false)
    expect(studio.wanted.value).toBe('edit')
    expect(backend.queued).toEqual([])
    studio.wanted.value = null
    studio.setLook({ ...LOOK, base: 'nude', face: 'child' })
    studio.pick(sha(1))
    expect(await studio.draw('base', SOURCE)).toBe(false)
    expect(backend.queued).toEqual([])
    expect(studio.wanted.value).toBe('edit')
  })

  it('draws four drafts in one job and keeps the look with each', async () => {
    await start({ picked: '', pictures: [], state: state({ step: 'drafts', look: { ...LOOK, extra: 'red bag', loras: OWN } }) })
    await studio.drawDrafts()
    expect(backend.posts('studio/prompt')[0]).toMatchObject({ style: { family: 'sdxl' }, task: { kind: 'draft' }, batch: 4, references: [] })
    FakeSocket.open[0].say('executed', { prompt_id: 'job1', output: { images: [1, 2, 3, 4].map((index) => ({ filename: `${index}.png`, subfolder: '', type: 'temp' })) } })
    await flushPromises()
    await settle()
    expect(backend.stored.pictures.map((entry) => [entry.kind, (entry.note.look as StudioLook).face])).toEqual(Array(4).fill(['draft', 'red hair, green eyes']))
    expect(stored().jobs).toEqual([])
    const first = backend.stored.pictures[0]
    studio.pick(first.id)
    await settle()
    expect([backend.stored.picked, stored().step]).toEqual([first.id, 'sheet'])
    // The look of a draft can be taken again, with its other tags and LoRAs; the name stays.
    studio.setLook({ ...LOOK, face: 'blue hair', extra: '', loras: [] })
    studio.useLook(first)
    expect(studio.state.value.look).toMatchObject({ face: 'red hair, green eyes', extra: 'red bag', loras: OWN })
    expect(studio.name.value).toBe('Mira')
  })

  it('loads the LoRAs of the character for drafts and the quick sheet, not for the edit model', async () => {
    await start({ state: state({ look: { ...LOOK, loras: [{ name: 'ink.safetensors', strength: 1 }, ...OWN, { name: '', strength: 1 }] } }) }, (server) => {
      server.styles = [{ ...style('s1', 'sdxl'), loras: [{ name: 'ink.safetensors', strength: 0.5 }] }, style('e1', 'qwen_edit')]
    })
    await studio.drawDrafts()
    await studio.quickSheet('outfit')
    await studio.draw('outfit', 'side')
    await studio.openInComfy('outfit', 'side')
    const loras = [...backend.posts('studio/prompt'), ...backend.posts('studio/open')].map((body) => (body.style as { loras: unknown }).loras)
    const both = [{ name: 'ink.safetensors', strength: 0.5 }, ...OWN]
    expect(loras).toEqual([both, both, [], []])
  })

  it('removes what nothing shows any more', async () => {
    await start({ pictures: [picture(1), picture(2), picture(3, 'view')] })
    expect(studio.unused.value.map((entry) => entry.id)).toEqual([sha(2), sha(3)])
    await studio.removeUnused()
    expect(backend.posts('pictures/delete')).toEqual([{ ids: [sha(2), sha(3)] }])
    expect(studio.pictures.value.map((entry) => entry.id)).toEqual([sha(1)])
    expect(studio.picked.value).toBe(sha(1))
  })

  it('takes over a newer revision and saves on top of it', async () => {
    await start()
    backend.changeElsewhere()
    studio.rename('Mira the second')
    await settle()
    expect(backend.stored).toMatchObject({ name: 'Mira the second', revision: 3 })
    expect(studio.saveError.value).toBeNull()
    backend.intercept = (call) => (call.path.endsWith('/update') ? new Response(JSON.stringify({ success: false, error: 'The disk is full.', code: 'storage_error' }), { status: 500, headers: { 'Content-Type': 'application/json' } }) : undefined)
    studio.setFix('outfit', 'side', 'too dark')
    await settle()
    expect(studio.saveError.value).toBe('The disk is full.')
    backend.intercept = null
    await studio.flush()
    expect(stored().sheets[0].views.side.fix).toBe('too dark')
    expect(studio.saveError.value).toBeNull()
  })

  it('tries a scene with the reference sheet as the only picture of the character', async () => {
    await start({ state: withView(state(), 'outfit', 'front', { picture: sha(5) }), pictures: [picture(1), picture(5, 'view')] })
    expect(await studio.tryScene('outfit', 'sitting in a tavern')).toBe(true)
    const [form] = backend.forms('pictures')
    expect([form.get('kind'), await textOf(form.get('files') as File)]).toEqual(['sheet', 'reference sheet of 5'])
    const sheet = backend.stored.pictures.at(-1)!.id
    expect(backend.posts('studio/prompt')[0]).toMatchObject({ task: { kind: 'try', scene: 'sitting in a tavern', dressed: true }, references: [{ design: DESIGN, picture: sheet }] })
    FakeSocket.open[0].say('executed', { prompt_id: 'job1', output: { images: [{ filename: 'scene.png', subfolder: '', type: 'temp' }] } })
    await idle()
    expect(studio.pictures.value.at(-1)).toMatchObject({ kind: 'try', note: { scene: 'sitting in a tavern', sheet: 'outfit' } })
    // Without a view there is nothing to try with.
    expect(await studio.tryScene('base', 'walking')).toBe(false)
  })

  it('saves a sheet as a new character: the reference sheet first, then the views', async () => {
    const views = withView(withView(state(), 'outfit', 'front', { picture: sha(5) }), 'outfit', 'face', { picture: sha(6) })
    await start({ state: views, pictures: [picture(1), picture(5, 'view'), picture(6, 'view')] })
    const saved = await studio.saveCharacter('outfit', 'Mira of the North')
    await settle()
    expect(backend.posts('characters')[0]).toMatchObject({ name: 'Mira of the North', face: 'red hair, green eyes', body: 'tall', outfits: [{ name: 'Coat', tags: 'red coat, boots' }] })
    const sheet = backend.stored.pictures.find((entry) => entry.kind === 'sheet')!.id
    expect(saved?.images.map((image) => [image.id, image.role, image.outfit])).toEqual([[sheet, 'sheet', 'outfit1'], [sha(5), 'full_body', 'outfit1'], [sha(6), 'face', 'outfit1']])
    expect(saved?.design).toBe(DESIGN)
    expect(backend.stored.character).toBe(saved?.id)
    expect(stored().sheets[0].saved).toBe('outfit1')
    expect(studio.character.value).toBe(saved?.id)
    // One name: the design goes by the name its character got.
    expect([studio.name.value, backend.stored.name]).toEqual(['Mira of the North', 'Mira of the North'])
  })

  it('saves the LoRAs of the look with the character, and adds only new ones later', async () => {
    await start({ state: withView(state({ look: { ...LOOK, extra: 'red bag', loras: [...OWN, { name: '', strength: 1 }] } }), 'outfit', 'front', { picture: sha(5) }), pictures: [picture(1), picture(5, 'view')] })
    const first = await studio.saveCharacter('outfit')
    expect(first).toMatchObject({ name: 'Mira', body: 'tall, red bag', loras: [{ sha256: '', name: 'people/mira.safetensors', strength: 0.7, clip_strength: 0.7, active: true }] })
    backend.character = { ...backend.character, loras: [{ ...backend.character.loras[0], strength: 0.3 }] }
    studio.setLook({ ...studio.state.value.look, loras: [...OWN, { name: 'coat.safetensors', strength: 1 }] })
    const second = await studio.saveCharacter('outfit')
    expect(second?.loras.map((entry) => [entry.name, entry.strength])).toEqual([['people/mira.safetensors', 0.3], ['coat.safetensors', 1]])
  })

  it('keeps the pictures of a save when the LoRAs are refused, and says so', async () => {
    await start({ state: withView(state({ look: { ...LOOK, loras: OWN } }), 'outfit', 'front', { picture: sha(5) }), pictures: [picture(1), picture(5, 'view')] })
    useToasts().toasts.value = []
    backend.intercept = (call) => (call.path.startsWith('characters/') && call.body?.loras ? new Response(JSON.stringify({ success: false, error: 'Too many.' }), { status: 400, headers: { 'Content-Type': 'application/json' } }) : undefined)
    const saved = await studio.saveCharacter('outfit')
    expect(saved?.images).toHaveLength(2)
    expect(studio.character.value).toBe(saved?.id)
    expect(useToasts().toasts.value.map((toast) => [toast.kind, toast.message])).toEqual([['warning', 'The pictures are saved, but the LoRAs were not added to the character: Too many.']])
  })

  it('saves the base without an outfit and a dress sheet as a new outfit of the same character', async () => {
    let views = withView(withView(state(), 'base', SOURCE, { picture: sha(4) }), 'base', 'front', { picture: sha(5) })
    views = withView(withView(withDress(views, 'dress-1', 'Armour', 'plate armour'), 'dress-1', SOURCE, { picture: sha(6) }), 'dress-1', 'front', { picture: sha(7) })
    await start({ state: views, pictures: [1, 4, 5, 6, 7].map((index) => picture(index, 'view')) })
    const first = await studio.saveCharacter('base')
    expect(first?.images.map((image) => [image.role, image.outfit])).toEqual([['sheet', ''], ['full_body', '']])
    const second = await studio.saveCharacter('dress-1')
    await settle()
    expect(second?.id).toBe(first?.id)
    expect(second?.outfits.map((outfit) => [outfit.name, outfit.tags])).toEqual([['Coat', 'red coat, boots'], ['Armour', 'plate armour']])
    const armour = second!.outfits[1].id
    // The newest sheet stands first; the base keeps its pictures behind it.
    expect(second?.images.map((image) => [image.role, image.outfit])).toEqual([['sheet', armour], ['full_body', armour], ['sheet', ''], ['full_body', '']])
    expect(stored().sheets.find((entry) => entry.id === 'dress-1')!.saved).toBe(armour)
    // Saved again, the outfit is not made twice and the pictures are not added twice.
    const again = await studio.saveCharacter('dress-1')
    expect(again?.outfits).toHaveLength(2)
    expect(again?.images).toHaveLength(4)
  })

  it('opens the workflow of a view in ComfyUI without putting it in the queue', async () => {
    await start()
    expect(await studio.openInComfy('outfit', 'side')).toBe(true)
    expect(backend.posts('studio/open')[0]).toMatchObject({ name: 'Mira - side', task: { kind: 'view', view: 'side' }, references: [{ design: DESIGN, picture: sha(1) }] })
    expect(backend.queued).toEqual([])
  })

  it('says that ComfyUI is missing on the test server of the manager', async () => {
    backend = installStudio()
    backend.comfy = false
    scope = effectScope()
    studio = scope.run(() => useStudio())!
    await studio.loadCatalog()
    expect(studio.comfy.value).toBe(false)
  })
})
