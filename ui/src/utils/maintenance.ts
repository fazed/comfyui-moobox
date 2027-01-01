/** Diagnostics, environment facts (Settings > About) and backups (Settings > Backups): response normalisation, the Markdown copy and the restore rules. */

const rec = (value: unknown): Record<string, unknown> => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {})

export interface EnvironmentInfo {
  app: string
  comfyui: string
  frontend: string
  python: string
  platform: string
  standalone: boolean
}

export function normaliseEnvironment(raw: unknown): EnvironmentInfo {
  const env = rec(rec(raw).environment ?? raw)
  const text = (value: unknown) => (value === null || value === undefined || value === '' ? 'Unavailable' : String(value))
  return {
    app: text(env.app_version),
    comfyui: text(env.comfyui_version),
    frontend: text(env.frontend_version),
    python: text(env.python_version),
    platform: text(env.platform),
    standalone: !!env.standalone,
  }
}

export function environmentMarkdown(env: EnvironmentInfo, browser: string): string {
  return [
    '**Environment**',
    `- MooBox LM: ${env.app}`,
    `- ComfyUI: ${env.comfyui}`,
    `- ComfyUI Frontend: ${env.frontend}`,
    `- Python: ${env.python}`,
    `- OS: ${env.platform}`,
    `- Browser: ${browser || 'Unavailable'}`,
  ].join('\n')
}

// --------------------------------------------------------------------------- diagnostics

export type CheckStatus = 'ok' | 'warning' | 'error'

export interface DoctorAction {
  id: string
  label: string
}

export interface DoctorDetail {
  kind: 'text' | 'conflicts' | 'misplaced' | 'version' | 'cache' | 'other'
  text: string
  status?: CheckStatus
}

export interface DoctorCheck {
  id: string
  title: string
  status: CheckStatus
  summary: string
  details: DoctorDetail[]
  actions: DoctorAction[]
}

export interface DoctorReport {
  status: CheckStatus
  issueCount: number
  checkedAt: string
  appVersion: string
  checks: DoctorCheck[]
  conflicts: { groups: number; files: number }
  /** Models in a folder for another type, and how many of them have a folder to go to. */
  misplaced: { total: number; movable: number }
}

const asStatus = (value: unknown): CheckStatus => (value === 'error' || value === 'warning' ? value : 'ok')

/** The five detail shapes the backend sends; anything else is shown as JSON. */
export function describeDetail(raw: unknown): DoctorDetail {
  if (typeof raw === 'string') return { kind: 'text', text: raw }
  const detail = rec(raw)
  if ('conflict_groups' in detail) {
    return { kind: 'conflicts', text: `Conflicts: ${Number(detail.conflict_groups) || 0} file names, ${Number(detail.total_conflict_files) || 0} files` }
  }
  if ('misplaced_models' in detail) {
    return { kind: 'misplaced', text: `Wrong folder: ${Number(detail.misplaced_models) || 0} models, ${Number(detail.movable_models) || 0} can be moved` }
  }
  if ('client_version' in detail || 'server_version' in detail) {
    return { kind: 'version', text: `Page: ${String(detail.client_version ?? '-')} / Server: ${String(detail.server_version ?? '-')}` }
  }
  if ('model_type' in detail) {
    const parts = [String(detail.label ?? detail.model_type), String(detail.message ?? '')].filter(Boolean)
    if (detail.corruption_rate) parts.push(`${String(detail.corruption_rate)} invalid`)
    return { kind: 'cache', text: parts.join(' - '), status: asStatus(detail.status) }
  }
  return { kind: 'other', text: JSON.stringify(raw) }
}

export function normaliseDoctor(raw: unknown): DoctorReport {
  const payload = rec(raw)
  const summary = rec(payload.summary)
  const diagnostics = (Array.isArray(payload.diagnostics) ? payload.diagnostics : []).map(rec)
  const checks = diagnostics.map((item) => ({
    id: String(item.id ?? ''),
    title: String(item.title ?? item.id ?? ''),
    status: asStatus(item.status),
    summary: String(item.summary ?? ''),
    details: (Array.isArray(item.details) ? item.details : []).map(describeDetail),
    actions: (Array.isArray(item.actions) ? item.actions : []).map(rec).map((a) => ({ id: String(a.id ?? ''), label: String(a.label ?? a.id ?? '') })),
  }))
  const rawConflicts = diagnostics.find((c) => c.id === 'filename_conflicts')
  const conflictDetail = rec((Array.isArray(rawConflicts?.details) ? rawConflicts.details : []).find((d) => 'conflict_groups' in rec(d)))
  const rawMisplaced = diagnostics.find((c) => c.id === 'misplaced_models')
  const misplacedDetail = rec((Array.isArray(rawMisplaced?.details) ? rawMisplaced.details : []).find((d) => 'misplaced_models' in rec(d)))
  return {
    status: asStatus(summary.status),
    issueCount: Number(summary.issue_count) || checks.filter((c) => c.status !== 'ok').length,
    checkedAt: String(summary.checked_at ?? ''),
    appVersion: String(payload.app_version ?? ''),
    checks,
    conflicts: { groups: Number(conflictDetail.conflict_groups) || 0, files: Number(conflictDetail.total_conflict_files) || 0 },
    misplaced: { total: Number(misplacedDetail.misplaced_models) || 0, movable: Number(misplacedDetail.movable_models) || 0 },
  }
}

/** Actions the page runs itself; anything else has no button. */
export type ActionKind = 'repair-cache' | 'resolve-filename-conflicts' | 'move-misplaced-models' | 'open-settings' | 'open-settings-syntax-format' | 'reload-page' | 'unknown'

export function actionKind(id: string): ActionKind {
  return (['repair-cache', 'resolve-filename-conflicts', 'move-misplaced-models', 'open-settings', 'open-settings-syntax-format', 'reload-page'] as const).find((k) => k === id) ?? 'unknown'
}

// --------------------------------------------------------------------------- metadata archive

export interface ArchiveStatus {
  available: boolean
  enabled: boolean
  size: number
  path: string
  downloadConfigured: boolean
  /** Why an existing file cannot be used, else null. */
  problem: string | null
}

export function normaliseArchiveStatus(raw: unknown): ArchiveStatus {
  const payload = rec(raw)
  return {
    available: !!payload.isAvailable,
    enabled: !!payload.isEnabled,
    size: Number(payload.databaseSize) || 0,
    path: String(payload.databasePath ?? ''),
    downloadConfigured: !!payload.downloadConfigured,
    problem: typeof payload.problem === 'string' && payload.problem ? payload.problem : null,
  }
}

/** The host of the configured archive address, for the download confirm. */
export function archiveHost(url: string): string {
  try {
    return new URL(url.trim()).host
  } catch {
    return url.trim()
  }
}

// --------------------------------------------------------------------------- backups

export interface BackupSnapshot {
  name: string
  path: string
  size: number
  mtime: number
  auto: boolean
}

/** The recipes, characters and Studio designs with their images, and the styles, that go into a backup; over the limit part of the images is left out. */
export interface BackupContents {
  recipes: number
  characters: number
  designs: number
  styles: number
  bytes: number
  limit: number
  over: boolean
}

export interface BackupStatus {
  backupDir: string
  enabled: boolean
  retentionCount: number
  snapshotCount: number
  latestAuto: BackupSnapshot | null
  snapshots: BackupSnapshot[]
  contents: BackupContents | null
}

function snapshot(raw: unknown): BackupSnapshot | null {
  const item = rec(raw)
  if (!item.name) return null
  return { name: String(item.name), path: String(item.path ?? ''), size: Number(item.size) || 0, mtime: Number(item.mtime) || 0, auto: !!item.is_auto }
}

export function normaliseBackupStatus(raw: unknown): BackupStatus {
  const payload = rec(raw)
  const status = rec(payload.status)
  const contents = rec(payload.contents)
  const snapshots = (Array.isArray(payload.snapshots) ? payload.snapshots : []).map(snapshot).filter((s): s is BackupSnapshot => !!s)
  snapshots.sort((a, b) => b.mtime - a.mtime)
  return {
    backupDir: String(status.backupDir ?? ''),
    enabled: status.enabled !== false,
    retentionCount: Number(status.retentionCount) || 0,
    snapshotCount: Number(status.snapshotCount ?? snapshots.length) || 0,
    latestAuto: snapshot(status.latestAutoSnapshot),
    snapshots,
    contents: payload.contents ? { recipes: Number(contents.recipes) || 0, characters: Number(contents.characters) || 0, designs: Number(contents.designs) || 0, styles: Number(contents.styles) || 0, bytes: Number(contents.bytes) || 0, limit: Number(contents.limit) || 0, over: !!contents.over } : null,
  }
}

/** `attachment; filename="x.zip"` -> `x.zip` (no path parts). */
export function filenameFromDisposition(header: string | null | undefined, fallback: string): string {
  // `filename*` holds the real name; `filename` beside it is the same in ASCII only.
  const encoded = /filename\*=UTF-8''([^";]+)/i.exec(header ?? '')
  const full = encoded ? decodeURIComponent(encoded[1]) : /filename="?([^";]+)"?/i.exec(header ?? '')?.[1]
  const name = full?.split(/[\/]/).pop() ?? ''
  return name.trim() || fallback
}

/** What a restore replaces; recipes, characters, designs and styles are only added or replaced one by one. */
export const RESTORED_FILES = [
  'settings.json (all settings, including API keys)',
  'download history and the record of downloaded versions',
  'usage statistics',
  'ignored updates and update flags',
  'the operation log',
  'file hashes',
  'active wildcard packs',
  'custom themes',
] as const

/** Client-side checks before an upload; the server validates the manifest and checksums. */
export function validateBackupFile(file: { name: string; size: number } | null): string | null {
  if (!file) return 'Choose a backup file first.'
  if (!/\.zip$/i.test(file.name)) return 'A MooBox LM backup is a .zip file.'
  if (file.size <= 0) return 'The file is empty.'
  return null
}

/** The restore confirm requires typing this word. */
export const RESTORE_CONFIRM_WORD = 'RESTORE'

export function restoreConfirmed(typed: string): boolean {
  return typed.trim() === RESTORE_CONFIRM_WORD
}
