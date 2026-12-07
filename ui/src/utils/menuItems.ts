/**
 * Entries of the shared context menu (`ModelActionMenu`) for the library
 * pages: one model, the current selection and a folder of the tree, plus the
 * dispatchers that turn a chosen entry into an action. Pure: labels come from
 * the i18n table, every side effect goes through the injected handlers, so the
 * menus are tested without a backend (`tests/menuItems.test.ts`).
 */
import type { IconName } from '@/components/icons'
import type { ModelItem } from '@/api/types'
import { civitaiModelUrl } from './civitai'
import { enrichmentState } from './modelSources'
import { t, type MessageKey } from '@/i18n'

export type ModelAction =
  | 'move'
  | 'rename'
  | 'template'
  | 'preview'
  | 'rating'
  | 'refresh'
  | 'relink'
  | 'sourceLink'
  | 'enrich'
  | 'exclude'
  | 'delete'
  | 'localVersions'
  | 'checkUpdates'

export interface ActionMenuItem {
  action: string
  label: string
  icon: IconName
  danger?: boolean
  /** External link: rendered as an anchor that opens in a new tab (no select event). */
  href?: string
  /** Draws a separator line above the entry. */
  divider?: boolean
  /** Shown but not selectable (`aria-disabled`, stays in the arrow-key order). */
  disabled?: boolean
  /** Tooltip, e.g. why an entry is disabled. */
  title?: string
  /** Display-only hint on the right, e.g. "Enter". */
  shortcut?: string
  /** Caption drawn above the entry; starts a labelled group (with `divider`, below the line). */
  group?: string
  /** Opens a submenu with these entries instead of selecting; the entry's own action is never emitted. */
  children?: ActionMenuItem[]
}

/** The model actions of the card menu and the drawer's "More actions" menu, in this order. */
export const MODEL_ITEMS: { action: ModelAction; label: MessageKey; icon: IconName; danger?: boolean }[] = [
  { action: 'move', label: 'actions.move', icon: 'folderMove' },
  { action: 'rename', label: 'actions.rename', icon: 'pencil' },
  { action: 'template', label: 'tools.template.open', icon: 'type' },
  { action: 'preview', label: 'tools.preview.open', icon: 'image' },
  { action: 'rating', label: 'tools.nsfw.open', icon: 'shield' },
  { action: 'refresh', label: 'tools.refresh.open', icon: 'refresh' },
  { action: 'relink', label: 'tools.relink.open', icon: 'link' },
  { action: 'sourceLink', label: 'tools.source.open', icon: 'globe' },
  { action: 'exclude', label: 'actions.exclude', icon: 'eyeOff' },
  { action: 'delete', label: 'actions.delete', icon: 'trash', danger: true },
]

/** Model actions that make no sense for a workflow or a wildcard pack. */
export const NO_FILE_ACTIONS = new Set<string>(['rename', 'template', 'sourceLink'])

/** The model actions as menu entries; `divider` puts a line and the "Manage" caption above the first one. */
export function modelActionItems(divider = false): ActionMenuItem[] {
  return MODEL_ITEMS.map((entry, index) => ({
    ...entry,
    label: t(entry.label),
    divider: divider && index === 0,
    group: divider && index === 0 ? t('menu.groupManage') : undefined,
  }))
}

export interface ItemMenuContext {
  /** The library can send to a ComfyUI workflow (LoRAs). */
  canSend: boolean
  /** Checkpoints, embeddings and Other models: one "Send to ComfyUI" entry (the file goes into a node). */
  sendModel?: boolean
  /** LoRA syntax can be copied. */
  isLora: boolean
  civitaiHost: string
  /** Workflows library: the menu has the ComfyUI entries instead of the LoRA ones. */
  workflow?: WorkflowMenuState
  /** Wildcards library: Activate / Deactivate instead of the LoRA entries. */
  wildcard?: boolean
  /** Model libraries: "Enrich metadata (AI)". */
  enrich?: boolean
}

/** What the workflow menu needs to know: standalone mode and whether a ComfyUI tab has this workflow open / edited. */
export interface WorkflowMenuState {
  standalone: boolean
  comfy: 'notOpen' | 'clean' | 'dirty'
}

/** "View local versions" and "Check for updates": only for a model with a Civitai model id. */
export function civitaiModelItems(item: ModelItem): ActionMenuItem[] {
  if (!item.civitai?.modelId) return []
  return [
    { action: 'localVersions', label: t('menu.localVersions'), icon: 'layers' },
    { action: 'checkUpdates', label: t('menu.checkUpdates'), icon: 'update' },
  ]
}

/** "Enrich metadata (AI)": only for a model linked to a source whose page the agent reads; the title says why not. */
export function enrichMenuItem(item: ModelItem): ActionMenuItem {
  const state = enrichmentState(item)
  return {
    action: 'enrich',
    label: t('agent.open'),
    icon: 'sparkle',
    disabled: state.state !== 'ok',
    title: state.state === 'ok' ? undefined : state.state === 'noSource' ? t('agent.needsSource') : t('agent.unsupportedSource', { site: state.label }),
  }
}

/**
 * One model: Open, a "Send to ComfyUI" submenu with Append / Replace,
 * "Add to send tray" and "Add to preset stack…" (when sending is possible), Copy LoRA syntax (LoRAs), Favorite, View local
 * versions, Check for updates and View on Civitai (with a model id), then the model actions under a
 * "Manage" caption.
 */
export function itemMenu(item: ModelItem, ctx: ItemMenuContext): ActionMenuItem[] {
  if (ctx.workflow) return workflowItemMenu(item, ctx.workflow, ctx.civitaiHost)
  if (ctx.wildcard) return wildcardItemMenu(item, ctx.civitaiHost)
  const entries: ActionMenuItem[] = [{ action: 'open', label: t('menu.open'), icon: 'eye' }]
  const missing = item.available === false
  if (ctx.canSend) {
    entries.push({
      action: 'sendMenu',
      label: t('detail.sendAppend'),
      icon: 'send',
      children: [
        { action: 'send', label: t('menu.sendAppend'), icon: 'send', disabled: missing },
        { action: 'replace', label: t('menu.sendReplace'), icon: 'layers', disabled: missing },
      ],
      disabled: missing,
    })
    entries.push({ action: 'tray', label: t('tray.add'), icon: 'inbox', disabled: missing })
    entries.push({ action: 'stack', label: t('stacks.menuAdd'), icon: 'stack' })
  }
  if (ctx.sendModel) entries.push({ action: 'send', label: t('card.sendToComfy'), icon: 'send', disabled: missing })
  if (ctx.isLora) entries.push({ action: 'copySyntax', label: t('detail.copySyntax'), icon: 'copy' })
  entries.push({ action: 'favorite', label: t(item.favorite ? 'menu.favoriteRemove' : 'menu.favoriteAdd'), icon: 'star' })
  entries.push(...civitaiModelItems(item))
  if (ctx.enrich) entries.push(enrichMenuItem(item))
  const href = civitaiModelUrl(ctx.civitaiHost, item.civitai?.modelId, item.civitai?.id)
  if (href) entries.push({ action: 'civitai', label: t('detail.civitai'), icon: 'external', href, divider: true })
  return [...entries, ...modelActionItems(true)]
}

/**
 * One workflow: Open details, Open in ComfyUI and Update from ComfyUI (not in standalone mode; the update waits
 * for a ComfyUI tab with the workflow open and edited), Copy workflow, Restore downloaded, Favorite, the Civitai
 * entries, then the model actions without rename and path template.
 */
export function workflowItemMenu(item: ModelItem, state: WorkflowMenuState, civitaiHost: string): ActionMenuItem[] {
  const entries: ActionMenuItem[] = [{ action: 'open', label: t('menu.open'), icon: 'eye' }]
  if (!state.standalone) {
    entries.push({ action: 'openComfy', label: t('workflows.open'), icon: 'send', disabled: item.available === false })
    entries.push({
      action: 'updateComfy',
      label: t('workflows.update'),
      icon: 'download',
      disabled: state.comfy !== 'dirty',
      title: state.comfy === 'dirty' ? undefined : t(state.comfy === 'clean' ? 'workflows.update.clean' : 'workflows.update.notOpen'),
    })
  }
  entries.push({ action: 'copyWorkflow', label: t('workflows.copy'), icon: 'copy', disabled: item.available === false })
  entries.push({ action: 'restoreWorkflow', label: t('workflows.restore'), icon: 'reload' })
  entries.push({ action: 'favorite', label: t(item.favorite ? 'menu.favoriteRemove' : 'menu.favoriteAdd'), icon: 'star' })
  entries.push(...civitaiModelItems(item))
  const href = civitaiModelUrl(civitaiHost, item.civitai?.modelId, item.civitai?.id)
  if (href) entries.push({ action: 'civitai', label: t('detail.civitai'), icon: 'external', href, divider: true })
  return [...entries, ...modelActionItems(true).filter((entry) => !NO_FILE_ACTIONS.has(entry.action))]
}

/** One wildcard pack: Open details, Activate / Deactivate, Favorite, the Civitai entries, then the model actions without rename and path template. */
export function wildcardItemMenu(item: ModelItem, civitaiHost: string): ActionMenuItem[] {
  const entries: ActionMenuItem[] = [
    { action: 'open', label: t('menu.open'), icon: 'eye' },
    { action: 'toggleActive', label: t(item.active ? 'wildcards.deactivate' : 'wildcards.activate'), icon: 'bolt' },
    { action: 'activationSettings', label: t('wildcards.settings'), icon: 'sliders' },
    { action: 'favorite', label: t(item.favorite ? 'menu.favoriteRemove' : 'menu.favoriteAdd'), icon: 'star' },
    ...civitaiModelItems(item),
  ]
  const href = civitaiModelUrl(civitaiHost, item.civitai?.modelId, item.civitai?.id)
  if (href) entries.push({ action: 'civitai', label: t('detail.civitai'), icon: 'external', href, divider: true })
  return [...entries, ...modelActionItems(true).filter((entry) => !NO_FILE_ACTIONS.has(entry.action))]
}

/** The selection: the bulk actions of the selection bar and its "More" menu, delete last. */
export function selectionMenu(count: number, ctx: { canSend: boolean; refreshFlag?: boolean; enrich?: boolean; previews?: boolean }): ActionMenuItem[] {
  const disabled = count === 0
  const entries: ActionMenuItem[] = [
    { action: 'move', label: t('selection.move'), icon: 'folderMove' },
    { action: 'tags', label: t('selection.tags'), icon: 'tag' },
    { action: 'favorite', label: t('selection.favorite'), icon: 'star' },
    { action: 'baseModel', label: t('bulk.baseModel.open'), icon: 'layers' },
    { action: 'rating', label: t('bulk.rating.open'), icon: 'shield' },
    { action: 'template', label: t('selection.template'), icon: 'type' },
  ]
  if (ctx.canSend) {
    entries.push({ action: 'send', label: t('selection.send'), icon: 'send' })
    entries.push({ action: 'tray', label: t('tray.add'), icon: 'inbox' })
    entries.push({ action: 'stack', label: t('stacks.menuAdd'), icon: 'stack' })
    entries.push({ action: 'copySyntax', label: t('selection.copySyntax'), icon: 'copy' })
  }
  entries.push({ action: 'copyNames', label: t('selection.copyNames'), icon: 'copy' })
  if (ctx.enrich) entries.push({ action: 'enrich', label: t('agent.open'), icon: 'sparkle' })
  if (ctx.previews) {
    entries.push({ action: 'previews', label: t('tools.previews.open'), icon: 'image' })
    entries.push({ action: 'refreshMeta', label: t('tools.refreshMeta.open'), icon: 'refresh' })
  }
  if (ctx.refreshFlag) {
    entries.push({ action: 'skipRefresh', label: t('selection.skipRefresh'), icon: 'pause', divider: true })
    entries.push({ action: 'resumeRefresh', label: t('selection.resumeRefresh'), icon: 'play' })
  }
  entries.push({ action: 'delete', label: t('selection.delete'), icon: 'trash', danger: true, divider: true })
  return entries.map((entry) => ({ ...entry, disabled }))
}

/** Right-click on the grid background: Download, Select all, then the page's Tools entries. */
export function pageMenu(tools: { id: string; label: string; icon?: IconName }[]): ActionMenuItem[] {
  return [
    { action: 'download', label: t('download.open'), icon: 'download' },
    { action: 'selectAll', label: t('selection.all'), icon: 'checkSquare' },
    ...tools.map((tool, index) => ({ action: tool.id, label: tool.label, icon: tool.icon ?? ('wrench' as IconName), divider: index === 0 })),
  ]
}

/** Action id prefix of "Scan <root>" (the root's path follows). */
export const SCAN_ROOT_ACTION = 'scanRoot:'

/**
 * A folder of the tree: new subfolder, rename, filename template, "Scan this folder", "Check updates in
 * this folder", forget (a folder that is gone from disk), delete. At the library root ('') only a new folder and one "Scan <root>" per library root
 * (`roots`; "Scan the library folder" when there is one) are possible.
 */
export function folderMenu(path: string, roots: string[] = []): ActionMenuItem[] {
  const disabled = !path
  const scan: ActionMenuItem[] = path
    ? [
        { action: 'scan', label: t('folders.scan'), icon: 'reload', divider: true },
        { action: 'checkUpdates', label: t('folders.checkUpdates'), icon: 'update' },
      ]
    : roots.map((root, index) => ({
        action: `${SCAN_ROOT_ACTION}${root}`,
        label: roots.length === 1 ? t('folders.scanLibrary') : t('folders.scanRoot', { root }),
        icon: 'reload',
        divider: index === 0,
      }))
  return [
    { action: 'create', label: t(path ? 'folders.newSub' : 'folders.new'), icon: 'folderPlus' },
    { action: 'rename', label: t('folders.rename'), icon: 'pencil', disabled },
    { action: 'template', label: t('folders.template'), icon: 'type', disabled },
    ...scan,
    { action: 'forget', label: t('folders.forget'), icon: 'ban', title: t('folders.forgetHint'), disabled },
    { action: 'delete', label: t('folders.delete'), icon: 'trash', danger: true, divider: true, disabled },
  ]
}

/** Where `selected` lives after the folder `path` was renamed to `name` (unchanged when outside it). */
export function renamedFolderPath(selected: string, path: string, name: string): string {
  if (!path || (selected !== path && !selected.startsWith(`${path}/`))) return selected
  const parent = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
  const renamed = parent ? `${parent}/${name}` : name
  return renamed + selected.slice(path.length)
}

export type ItemDialog = 'move' | 'rename' | 'template' | 'preview' | 'rating' | 'relink' | 'sourceLink'

export interface ItemMenuDeps {
  /** Guarded flows: confirm + staged delete / Undo toast live inside them. */
  actions: { deleteItems: (items: ModelItem[]) => unknown; excludeItem: (item: ModelItem) => unknown }
  tools: { refreshFromCivitai: (item: ModelItem) => unknown }
  open: (item: ModelItem) => void
  send: (item: ModelItem, replace: boolean) => void
  tray: (item: ModelItem) => void
  /** Opens the "Add to preset stack" picker. */
  stack?: (item: ModelItem) => void
  copySyntax: (item: ModelItem) => void
  toggleFavorite: (item: ModelItem) => void
  /** Shows only the local versions of the item's Civitai model in the library. */
  localVersions: (item: ModelItem) => void
  /** Asks Civitai for new versions of the item's model. */
  checkUpdates: (item: ModelItem) => void
  /** Workflows library only. */
  workflow?: {
    open: (item: ModelItem) => void
    update: (item: ModelItem) => void
    copy: (item: ModelItem) => void
    restore: (item: ModelItem) => void
  }
  /** Wildcards library only: switches the pack on or off. */
  toggleActive?: (item: ModelItem) => void
  /** Wildcards library only: opens the activation settings dialog. */
  activationSettings?: (item: ModelItem) => void
  /** Model libraries: opens the "Enrich metadata (AI)" dialog. */
  enrich?: (item: ModelItem) => void
  /** Opens the dialog of an action that needs input first (nothing is changed yet). */
  dialog: (kind: ItemDialog, item: ModelItem) => void
}

const DIALOG_ACTIONS = new Set<string>(['move', 'rename', 'template', 'preview', 'rating', 'relink', 'sourceLink'])

/** Runs one entry of the item menu (or the drawer's More actions menu). Links and unknown ids do nothing. */
export function runItemMenuAction(action: string, item: ModelItem, deps: ItemMenuDeps): void {
  if (action === 'open') deps.open(item)
  else if (action === 'send' || action === 'replace') deps.send(item, action === 'replace')
  else if (action === 'tray') deps.tray(item)
  else if (action === 'stack') deps.stack?.(item)
  else if (action === 'copySyntax') deps.copySyntax(item)
  else if (action === 'openComfy') deps.workflow?.open(item)
  else if (action === 'updateComfy') deps.workflow?.update(item)
  else if (action === 'copyWorkflow') deps.workflow?.copy(item)
  else if (action === 'restoreWorkflow') deps.workflow?.restore(item)
  else if (action === 'toggleActive') deps.toggleActive?.(item)
  else if (action === 'activationSettings') deps.activationSettings?.(item)
  else if (action === 'favorite') deps.toggleFavorite(item)
  else if (action === 'localVersions') deps.localVersions(item)
  else if (action === 'checkUpdates') deps.checkUpdates(item)
  else if (action === 'enrich') deps.enrich?.(item)
  else if (DIALOG_ACTIONS.has(action)) deps.dialog(action as ItemDialog, item)
  else if (action === 'refresh') void deps.tools.refreshFromCivitai(item)
  else if (action === 'exclude') void deps.actions.excludeItem(item)
  else if (action === 'delete') void deps.actions.deleteItems([item])
}

export interface SelectionMenuDeps {
  move: (items: ModelItem[]) => void
  tags: (items: ModelItem[]) => void
  favorite: (items: ModelItem[]) => void
  baseModel: (items: ModelItem[]) => void
  rating: (items: ModelItem[]) => void
  template: (items: ModelItem[]) => void
  send: (items: ModelItem[]) => void
  tray: (items: ModelItem[]) => void
  stack?: (items: ModelItem[]) => void
  copySyntax: (items: ModelItem[]) => void
  copyNames: (items: ModelItem[]) => void
  /** Leaves the models out of (or back in) "fetch all from Civitai". */
  skipRefresh: (items: ModelItem[]) => void
  resumeRefresh: (items: ModelItem[]) => void
  /** Model libraries: opens the "Enrich metadata (AI)" dialog. */
  enrich?: (items: ModelItem[]) => void
  /** Model libraries: downloads the missing thumbnails of the selection. */
  previews?: (items: ModelItem[]) => void
  /** Model libraries: refreshes the Civitai metadata of the selection. */
  refreshMeta?: (items: ModelItem[]) => void
  delete: (items: ModelItem[]) => void
}

/** Runs one entry of the selection menu on the selected items (nothing without a selection). */
export function runSelectionMenuAction(action: string, items: ModelItem[], deps: SelectionMenuDeps): void {
  if (!items.length || !Object.prototype.hasOwnProperty.call(deps, action)) return
  deps[action as keyof SelectionMenuDeps]?.(items)
}
