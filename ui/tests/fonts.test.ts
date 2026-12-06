/**
 * Fonts are bundled files: no font service, no remote URL anywhere in the
 * stylesheets or the page shell (the UI must work offline).
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const UI = resolve(__dirname, '..')
const SRC = join(UI, 'src')

const cssFiles = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return cssFiles(path)
    return name.endsWith('.css') ? [path] : []
  })

describe('bundled fonts', () => {
  it('ships the licence next to the font files', () => {
    const licence = readFileSync(join(SRC, 'assets/fonts/OFL.txt'), 'utf8')
    expect(licence).toContain('SIL Open Font License, Version 1.1')
  })

  it('loads nothing from the network: no http(s) URL in any stylesheet or in index.html', () => {
    for (const file of cssFiles(SRC)) {
      const text = readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
      expect(text, file).not.toMatch(/https?:\/\//)
    }
    const html = readFileSync(join(UI, 'index.html'), 'utf8')
    expect(html).not.toMatch(/https?:\/\//)
    expect(html).not.toMatch(/googleapis|gstatic/)
  })
})
