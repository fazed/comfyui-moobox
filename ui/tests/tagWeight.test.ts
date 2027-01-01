/** The weight of a tag (utils/tagWeight.ts), and the colours of tags that have one. */
import { describe, expect, it } from 'vitest'
import { bodySwatches, colourOf, outfitSwatches, withColourWord } from '@/utils/characterColours'
import { clampWeight, hasTag, readTag, withWeight } from '@/utils/tagWeight'

const read = (tag: string) => {
  const { text, weight, raw, group } = readTag(tag)
  return [text, weight, raw, group]
}

describe('the weight of a tag', () => {
  it('reads the form ComfyUI writes, and leaves brackets that belong to the name', () => {
    expect(read('blue eyes')).toEqual(['blue eyes', 1, false, false])
    expect(read('(blue eyes:1.2)')).toEqual(['blue eyes', 1.2, false, false])
    expect(read(' ( blue eyes : 0.85 ) ')).toEqual(['blue eyes', 0.85, false, false])
    expect(read('holo \\(spice and wolf\\)')).toEqual(['holo \\(spice and wolf\\)', 1, false, false])
    expect(read('(holo \\(spice and wolf\\):1.3)')).toEqual(['holo \\(spice and wolf\\)', 1.3, false, false])
    expect(read('(a) and (b)')).toEqual(['(a) and (b)', 1, false, false])
    expect(read(':(')).toEqual([':(', 1, false, false])
    expect(read('(:3)')).toEqual([':3', 1.1, true, false])
  })

  it('shows other forms as written, with the weight they have', () => {
    expect(read('((tag))')).toEqual(['tag', 1.21, true, false])
    expect(read('(tag)')).toEqual(['tag', 1.1, true, false])
    expect(read('[tag]')).toEqual(['tag', 1, true, false])
    expect(read('((tag:1.2))')).toEqual(['tag', 1.32, true, false])
    expect(read('(a, b:1.2)')).toEqual(['a, b', 1.2, true, true])
    expect(read('()')).toEqual(['()', 1, false, false])
  })

  it('writes a weight, and the plain tag for weight 1', () => {
    expect(withWeight('blue eyes', 1.2)).toBe('(blue eyes:1.2)')
    expect(withWeight('(blue eyes:1.2)', 1.25)).toBe('(blue eyes:1.25)')
    expect(withWeight('(blue eyes:1.2)', 1)).toBe('blue eyes')
    expect(withWeight('holo \\(spice and wolf\\)', 0.8)).toBe('(holo \\(spice and wolf\\):0.8)')
    expect(withWeight('((tag))', 1.3)).toBe('(tag:1.3)')
    expect(withWeight('[tag]', 1)).toBe('tag')
    // A group stays one group.
    expect(withWeight('(a, b:1.2)', 1.25)).toBe('(a, b:1.25)')
    expect(withWeight('(a, b:1.2)', 1)).toBe('(a, b:1)')
    expect([withWeight('tag', 9), withWeight('tag', -1), withWeight('tag', 1.1 + 0.05)]).toEqual(['(tag:2)', '(tag:0.1)', '(tag:1.15)'])
    expect(clampWeight(1.2 + 0.05)).toBe(1.25)
  })

  it('compares tags without their weight', () => {
    const tags = ['(blue eyes:1.2)', '(hat, (long coat:1.1):1.3)', 'holo \\(wolf\\)']
    expect(['blue eyes', 'Blue_Eyes', '(blue eyes:0.5)', 'hat', 'long coat', '(hat, blue eyes:1.1)', 'holo (wolf)'].map((tag) => hasTag(tags, tag))).toEqual(Array(7).fill(true))
    expect(['eyes', '(hat, boots:1.1)'].map((tag) => hasTag(tags, tag))).toEqual([false, false])
  })
})

describe('the colours of a weighted tag', () => {
  it('reads the colour and the part', () => {
    expect(colourOf('(blue eyes:1.2)')).toEqual({ word: 'blue', part: 'eyes' })
    expect(bodySwatches('(blue eyes:1.25), (short red hair:0.9)', '(tan:1.1)', {}).map((swatch) => [swatch.part, swatch.word])).toEqual([['hair', 'red'], ['eyes', 'blue'], ['skin', 'tan']])
    expect(outfitSwatches('(red scarf, black boots:1.2)', {}).map((swatch) => swatch.part)).toEqual(['scarf', 'boots'])
  })

  it('changes the colour word and keeps the weight and the brackets', () => {
    expect(withColourWord('(blue eyes:1.2), freckles', 'eyes', 'dark green')).toBe('(dark green eyes:1.2), freckles')
    expect(withColourWord('(long_red_hair:0.85)', 'hair', 'light brown')).toBe('(long_light_brown_hair:0.85)')
    expect(withColourWord('(red scarf, black boots:1.2)', 'boots', 'white')).toBe('(red scarf, white boots:1.2)')
    expect(withColourWord('((dark skin))', 'skin', 'pale')).toBe('((pale skin))')
    // The word itself, not its letters in another word.
    expect(withColourWord('tired red hair', 'hair', 'blue')).toBe('tired blue hair')
  })
})
