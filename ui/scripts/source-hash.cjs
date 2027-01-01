// Fingerprint of everything that feeds the build. `write` stores it in dist/source-hash.txt after a build;
// `check` (CI) fails when the sources changed since the committed dist was built. Comparing built bytes is not
// possible: Vite orders chunks differently on Windows and Linux, so the same sources hash differently.
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const root = path.resolve(__dirname, '..')
const target = path.join(root, 'dist', 'source-hash.txt')
const inputs = ['src', 'public', 'index.html', 'package.json', 'bun.lock', 'vite.config.mts', 'tsconfig.json', 'tsconfig.node.json']

function listFiles(rel) {
  const full = path.join(root, rel)
  if (!fs.existsSync(full)) return []
  if (!fs.statSync(full).isDirectory()) return [rel]
  return fs.readdirSync(full).flatMap((name) => listFiles(`${rel}/${name}`))
}

function fingerprint() {
  const hash = createHash('sha256')
  for (const file of inputs.flatMap(listFiles).sort()) {
    const bytes = fs.readFileSync(path.join(root, file))
    const text = file.endsWith('.woff2') || file.endsWith('.png') ? bytes : Buffer.from(bytes.toString('latin1').replace(/\r\n/g, '\n'), 'latin1')
    hash.update(`${file}\0`).update(text).update('\0')
  }
  return hash.digest('hex')
}

const mode = process.argv[2]
if (mode === 'write') {
  fs.writeFileSync(target, `${fingerprint()}\n`)
} else if (mode === 'check') {
  const committed = fs.existsSync(target) ? fs.readFileSync(target, 'utf8').trim() : ''
  if (committed !== fingerprint()) {
    console.error("ui/dist is stale: run 'bun run build' in ui/ and commit the result")
    process.exit(1)
  }
} else {
  console.error('usage: bun scripts/source-hash.cjs write|check')
  process.exit(2)
}
