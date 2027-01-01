/** The character library without its page: the pure helpers and the state (serialised saves, conflicts, late answers, undo). */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, type EffectScope } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { setFetch } from '@/api/http'
import type { CharacterSummary } from '@/api/characters'
import { useAppSettings } from '@/composables/useAppSettings'
import { SAVE_DELAY_MS, useCharacters, type CharactersState } from '@/composables/useCharacters'
import { useConfirm, useToasts } from '@/composables/useFeedback'
import { addDraftTag, applyEdits, checkImages, draftTags, editsBody, fieldLabel, imageKey, listCharacters, missingEntries, outfitKey, rebaseEdits, removeDraftTag, sectionText, summaryOf } from '@/utils/characters'
import { character, ID, image, installCharacters, json, lora, OUTFIT } from './characterBackend'

const TAGS = outfitKey(OUTFIT, 'tags')

describe('unsaved edits', () => {
  it('lays edits over the stored character and sends only the changed fields, lists as a whole', () => {
    const base = character({ images: [image('one'), image('two')], outfits: [{ id: OUTFIT, name: 'Armor', tags: 'x', description: '', palette: {} }, { id: 'bbbbbbbb', name: 'Casual', tags: 'y', description: '', palette: {} }] })
    const edits = { face: 'black hair', [TAGS]: 'gold armor', [imageKey('two', 'role')]: 'face' }
    const next = applyEdits(base, edits)
    expect([next.face, next.outfits[0].tags, next.outfits[1].tags, next.images[1].role]).toEqual(['black hair', 'gold armor', 'y', 'face'])
    expect(base.outfits[0].tags).toBe('x')
    expect(editsBody(base, edits)).toEqual({
      face: 'black hair',
      outfits: next.outfits,
      images: [{ id: 'one', role: 'other', outfit: '', nsfw_level: 0 }, { id: 'two', role: 'face', outfit: '', nsfw_level: 0 }],
    })
    expect(editsBody(base, { loras: [lora('a.safetensors')] }).loras).toEqual([{ sha256: '', name: 'a.safetensors', strength: 1, clip_strength: 1, active: true }])
  })

  it('drops what was saved, keeps what was typed since, and takes over other fields', () => {
    const before = character()
    const after = { ...before, face: 'a', body: 'elsewhere' }
    expect(rebaseEdits(before, after, { face: 'ab' }, { face: 'a' })).toEqual({ base: after, edits: { face: 'ab' }, conflicts: [] })
    expect(rebaseEdits(before, after, { face: 'a' }, { face: 'a' }).edits).toEqual({})
  })

  it('marks text that was changed on both sides and merges tags and LoRAs', () => {
    const before = character({ loras: [lora('a'), lora('b')] })
    const after = { ...before, face: 'theirs', tags: ['oc', 'new'], loras: [lora('b'), lora('c')] }
    const result = rebaseEdits(before, after, { face: 'mine', tags: ['oc', 'mine'], loras: [lora('b'), lora('a'), lora('d')] })
    expect(result.conflicts).toEqual(['face'])
    expect(result.edits.face).toBe('mine')
    expect(result.edits.tags).toEqual(['oc', 'mine', 'new'])
    expect((result.edits.loras as { name: string }[]).map((entry) => entry.name)).toEqual(['b', 'd', 'c'])
    expect(fieldLabel(before, 'face')).toBe('Face and hair')
    expect(fieldLabel(before, TAGS)).toBe('Armor: Clothing tags')
  })

  it('brings back an outfit that was removed elsewhere while it is edited here, but not an image', () => {
    const before = character({ images: [image('one')] })
    const after = { ...before, outfits: [], images: [] }
    const result = rebaseEdits(before, after, { [TAGS]: 'mine', [imageKey('one', 'role')]: 'face' })
    expect(result.base.outfits.map((outfit) => outfit.id)).toEqual([OUTFIT])
    expect(result.edits).toEqual({ [TAGS]: 'mine' })
  })
})

describe('list, images and draft helpers', () => {
  const row = (name: string, more: Partial<CharacterSummary> = {}): CharacterSummary => ({ ...summaryOf(character({ name, tags: [] })), id: name, ...more })

  it('filters by name and tag and orders with pinned ones first', () => {
    const list = [row('Mira', { created: 1, modified: 9, tags: ['elf'] }), row('Anna', { created: 3, modified: 2, tags: ['Elf', 'knight'] }), row('Zoe', { created: 2, modified: 5, pinned: true })]
    const names = (...args: Parameters<typeof listCharacters>) => listCharacters(...args).map((entry) => entry.name)
    expect(names(list, 'name')).toEqual(['Zoe', 'Anna', 'Mira'])
    expect(names(list, 'newest')).toEqual(['Zoe', 'Anna', 'Mira'])
    expect(names(list, 'modified')).toEqual(['Zoe', 'Mira', 'Anna'])
    expect(names(list, 'name', 'ELF an')).toEqual(['Anna'])
    expect(names(list, 'name', '', ['elf', 'knight'])).toEqual(['Anna'])
  })

  it('takes only new LoRAs of a stack, as far as they fit', () => {
    expect(missingEntries([lora('A.safetensors')], [lora('a.safetensors'), lora('b.safetensors')]).map((entry) => entry.name)).toEqual(['b.safetensors'])
    const full = Array.from({ length: 63 }, (_, index) => lora(`l${index}`))
    expect(missingEntries(full, [lora('x'), lora('y')])).toHaveLength(1)
  })

  it('names files that are no image or too large', () => {
    const large = new File(['x'], 'large.png', { type: 'image/png' })
    Object.defineProperty(large, 'size', { value: 51 * 1024 * 1024 })
    const { files, errors } = checkImages([new File(['x'], 'a.webp', { type: 'image/webp' }), new File(['x'], 'b.gif', { type: 'image/gif' }), large])
    expect(files.map((file) => file.name)).toEqual(['a.webp'])
    expect(errors).toEqual(['b.gif: not a PNG, JPEG or WebP image', 'large.png: larger than 50 MB'])
  })

  it('splits a draft into tags per section and joins them again', () => {
    const tags = draftTags({ name: '', face: 'a, (b, c:1.2)', body: '', outfit: 'd', description: '', negative: '', loras: [], left_out: [{ tag: 'e', section_label: 'Places' }] })
    expect(tags.map((entry) => [entry.tag, entry.section])).toEqual([['a', 'face'], ['(b, c:1.2)', 'face'], ['d', 'outfit'], ['e', 'left']])
    expect(sectionText(tags, 'face')).toBe('a, (b, c:1.2)')
  })

  it('adds, moves and removes one tag of a draft and leaves the other chips as they are', () => {
    const tags = draftTags({ name: '', face: 'a, (b, c:1.2)', body: '(Long Hair:1.1)', outfit: 'd', description: '', negative: '', loras: [], left_out: [{ tag: 'e_f', section_label: 'Places' }] })
    const shown = (list: typeof tags) => list.map((entry) => `${entry.section}:${entry.tag}`)
    const added = addDraftTag(tags, 'face', 'solo')
    expect(added.slice(0, -1)).toEqual(tags)
    expect(added.at(-1)).toMatchObject({ section: 'face', tag: 'solo', group: '' })

    // From Left out with its id and group, from another section with its weight, and out of a weight group.
    expect(addDraftTag(tags, 'outfit', 'e f').at(-1)).toEqual({ ...tags[4], section: 'outfit' })
    expect(shown(addDraftTag(tags, 'face', 'long hair'))).toEqual(['face:a', 'face:(b, c:1.2)', 'outfit:d', 'left:e_f', 'face:(Long Hair:1.1)'])
    expect(shown(addDraftTag(tags, 'body', 'b'))).toEqual(['face:a', 'face:(c:1.2)', 'body:(Long Hair:1.1)', 'outfit:d', 'left:e_f', 'body:b'])

    const removed = removeDraftTag(tags, 'c', 'face')
    expect(removed[1]).toEqual({ ...tags[1], tag: '(b:1.2)' })
    expect(removeDraftTag(tags, 'd', 'face')).toEqual(tags)
    // An id is never given out again.
    const gone = removeDraftTag(added, 'solo', 'face')
    expect(added.map((entry) => entry.id)).not.toContain(addDraftTag(gone, 'face', 'new').at(-1)!.id)
    // A weight that no longer fits is left behind, as the picker counted without it.
    const full = [...tags, { id: -1, tag: 'x'.repeat(8000 - 11), section: 'outfit' as const, group: '' }].filter((entry) => entry.tag !== 'd')
    expect(addDraftTag(full, 'outfit', 'long hair').at(-1)!.tag).toBe('long hair')
    expect(sectionText(addDraftTag(full, 'outfit', 'long hair'), 'outfit')).toHaveLength(8000)
  })
})

describe('useCharacters', () => {
  let scope: EffectScope
  let state: CharactersState

  async function open() {
    scope = effectScope()
    state = scope.run(() => useCharacters())!
    await state.loadList()
    await state.select(ID)
  }

  beforeEach(() => {
    useAppSettings().settings.value = {}
    useToasts().toasts.value = []
  })
  afterEach(async () => {
    scope.stop()
    await flushPromises()
    useConfirm().confirmState.value?.resolve(false)
    vi.useRealTimers()
    setFetch(null)
  })

  it('saves text a second after the last keystroke, as one request', async () => {
    const backend = installCharacters()
    await open()
    vi.useFakeTimers()
    void state.edit({ face: 'b' }, true)
    await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS - 1)
    void state.edit({ face: 'bl' }, true)
    await vi.advanceTimersByTimeAsync(SAVE_DELAY_MS - 1)
    expect(backend.posts('/update')).toEqual([])
    await vi.advanceTimersByTimeAsync(1)
    expect(backend.posts('/update')).toEqual([{ revision: 3, face: 'bl' }])
    expect(state.dirty.value).toBe(false)
    expect(state.current.value!.revision).toBe(4)
  })

  it('sends one request at a time with the newest revision, and a late answer leaves newer typing alone', async () => {
    const backend = installCharacters()
    await open()
    let release = () => {}
    let running = 0
    backend.intercept = async (call) => {
      if (!call.path.endsWith('/update')) return
      expect(++running).toBe(1)
      await new Promise<void>((resolve) => (release = resolve))
      running--
    }
    void state.edit({ face: 'one' })
    await flushPromises()
    void state.edit({ face: 'one two' }, true)
    void state.edit({ body: 'short' })
    await flushPromises()
    expect(backend.posts('/update')).toHaveLength(1)
    release()
    await flushPromises()
    expect(state.current.value).toMatchObject({ face: 'one two', body: 'short' })
    expect(backend.posts('/update')[1]).toEqual({ revision: 4, face: 'one two', body: 'short' })
    release()
    await flushPromises()
    expect(backend.stored).toMatchObject({ face: 'one two', body: 'short', revision: 5 })
    expect(state.dirty.value).toBe(false)
  })

  it('takes over a change of another field after a stale revision and saves again', async () => {
    const backend = installCharacters()
    await open()
    backend.changeElsewhere({ body: 'elsewhere' })
    await state.edit({ face: 'mine' })
    expect(backend.posts('/update').map((body) => body.revision)).toEqual([3, 4])
    expect(backend.stored).toMatchObject({ face: 'mine', body: 'elsewhere' })
    expect(state.current.value!.body).toBe('elsewhere')
    expect(state.conflicts.value).toEqual([])
  })

  it('keeps my text when the same field was changed elsewhere, until the user chooses', async () => {
    const backend = installCharacters()
    await open()
    backend.changeElsewhere({ face: 'theirs' })
    await state.edit({ face: 'mine' })
    expect(state.conflicts.value).toEqual(['face'])
    expect(state.current.value!.face).toBe('mine')
    expect(backend.stored.face).toBe('theirs')
    // Other fields are still saved.
    await state.edit({ body: 'short' })
    expect(backend.stored).toMatchObject({ face: 'theirs', body: 'short' })
    await state.resolve('mine')
    expect(backend.stored.face).toBe('mine')

    backend.changeElsewhere({ face: 'again' })
    await state.edit({ face: 'mine too' })
    await state.resolve('stored')
    expect(state.current.value!.face).toBe('again')
    expect(state.dirty.value).toBe(false)
  })

  it('keeps an edit that could not be saved and saves it with the next try', async () => {
    const backend = installCharacters()
    await open()
    backend.intercept = (call) => (call.path.endsWith('/update') ? json({ success: false, error: 'disk full' }, 500) : undefined)
    await state.edit({ face: 'mine' })
    expect(state.saveError.value).toBe('disk full')
    expect(state.current.value!.face).toBe('mine')
    backend.intercept = null
    expect(await state.flush()).toBe(true)
    expect(state.saveError.value).toBeNull()
    expect(backend.stored.face).toBe('mine')
  })

  it('saves before another character opens, and stays when that fails and the user does not want to lose it', async () => {
    const backend = installCharacters()
    await open()
    void state.edit({ face: 'typed' }, true)
    backend.intercept = (call) => (call.path.endsWith('/update') ? json({ success: false, error: 'no' }, 500) : undefined)
    const staying = state.select('d'.repeat(32))
    await flushPromises()
    useConfirm().confirmState.value!.resolve(false)
    expect(await staying).toBe(false)
    expect(state.current.value).toMatchObject({ id: ID, face: 'typed' })
    backend.intercept = null
    expect(await state.select(null)).toBe(true)
    expect(backend.stored.face).toBe('typed')
  })

  it('sends text that still waits when the page goes away', async () => {
    const backend = installCharacters()
    await open()
    void state.edit({ notes: 'remember' }, true)
    scope.stop()
    await flushPromises()
    expect(backend.stored.notes).toBe('remember')
  })

  it('adds an outfit with the id of the manager and removes one with its waiting edits', async () => {
    const backend = installCharacters()
    await open()
    const id = await state.addOutfit({ name: 'Casual', tags: '', description: '' })
    expect(backend.stored.outfits.map((outfit) => outfit.id)).toEqual([OUTFIT, id])
    void state.editOutfit(id!, 'tags', 'jeans', true)
    expect(await state.removeOutfit(id!)).toBe(true)
    expect(backend.stored.outfits.map((outfit) => outfit.id)).toEqual([OUTFIT])
    expect(state.dirty.value).toBe(false)
  })

  it('adds images one by one with the revision of the last answer and names what was refused', async () => {
    const backend = installCharacters()
    await open()
    await state.addImages([new File(['1'], 'one.png', { type: 'image/png' }), new File(['2'], 'two.png', { type: 'image/png' }), new File(['3'], 'x.txt')], OUTFIT)
    const forms = backend.calls.filter((call) => call.form).map((call) => call.form!)
    expect(forms.map((form) => [form.get('revision'), form.get('outfit'), (form.get('files') as File).name])).toEqual([['3', OUTFIT, 'one.png'], ['4', OUTFIT, 'two.png']])
    expect(state.current.value!.images).toHaveLength(2)
    expect(state.upload.value).toBeNull()
    expect(useToasts().toasts.value.at(-1)!.message).toContain('x.txt: not a PNG')
  })

  it('deletes after a confirm and brings the character back with Undo', async () => {
    const backend = installCharacters()
    await open()
    const removing = state.remove()
    await flushPromises()
    useConfirm().confirmState.value!.resolve(true)
    expect(await removing).toBe(true)
    expect(state.characters.value).toEqual([])
    expect(state.current.value).toBeNull()
    useToasts().toasts.value.at(-1)!.action!.run()
    await flushPromises()
    expect(backend.posts('undo-delete')).toEqual([{ batch_id: 'f'.repeat(32) }])
    expect(state.current.value!.id).toBe(ID)
  })

  it('pins a character of the list with the revision of its row, and says when a name is taken', async () => {
    const backend = installCharacters()
    await open()
    await state.togglePin(ID)
    expect(backend.posts('/update')).toEqual([{ revision: 3, pinned: true }])
    backend.intercept = (call) => (call.path.endsWith('/update') ? json({ success: false, error: 'x', code: 'name_taken' }, 409) : undefined)
    expect(await state.rename('Anna')).toBe('A character with this name already exists.')
    expect(state.current.value!.name).toBe('Mira')
  })
})
