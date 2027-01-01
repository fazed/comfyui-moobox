/**
 * "Send to ComfyUI" / "Copy LoRA syntax" for LoRA cards and the detail drawer.
 * Node selection for workflows with several LoRA nodes goes through the shared
 * NodePickerDialog (mounted once in App.vue).
 */

import { ref } from 'vue'
import { ApiError } from '@/api/http'
import { createModelApi, workflowApi } from '@/api/endpoints'
import { charactersApi } from '@/api/characters'
import { errorCode, stacksApi, type StackSyntax } from '@/api/stacks'
import type { LibraryPrefix, ModelItem, WorkflowRegistry } from '@/api/types'
import { useAppSettings } from './useAppSettings'
import { copyText, useToasts } from './useFeedback'
import {
  buildLoraCopyText,
  buildLoraSyntax,
  buildUpdateLoraCodeBody,
  loraTargetNodes,
  resolveNodeReference,
  textTargetNodes,
  widgetTargetNodes,
  type RegistryNode,
  type SendExclusions,
  type SendMode,
  type StackSendMode,
} from '@/utils/workflow'
import { syntaxSkippedText } from '@/utils/stacks'
import { modelSendTarget, pickRelativePath } from '@/utils/modelSend'
import { t, type MessageKey } from '@/i18n'

/** Title and hint of the picker when the send is not about LoRAs. */
export interface NodePickerLabels {
  title: string
  hint: MessageKey
}

/** A send of the LoRAs of a preset stack or character: the dialog adds the mode choice (written back into `mode`) and names the ComfyUI tab. */
export interface StackPickOptions {
  mode: StackSendMode
  workflowName: string
  tabCount: number
}

/** The messages of a send of a stored list of LoRAs. */
interface SyntaxSendTexts {
  empty: MessageKey
  pickHint: MessageKey
  sent: Record<StackSendMode, MessageKey>
}

const STACK_TEXTS: SyntaxSendTexts = {
  empty: 'stacks.nothingToSend',
  pickHint: 'stacks.sendPickHint',
  sent: { append: 'stacks.sent.append', prepend: 'stacks.sent.prepend', replace: 'stacks.sent.replace' },
}
const CHARACTER_TEXTS: SyntaxSendTexts = {
  empty: 'characters.send.noLoras',
  pickHint: 'characters.send.pickHint',
  sent: { append: 'characters.sent.append', prepend: 'characters.sent.prepend', replace: 'characters.sent.replace' },
}

export interface NodePickerRequest {
  nodes: Record<string, RegistryNode>
  mode: SendMode
  labels?: NodePickerLabels
  stack?: StackPickOptions
  resolve: (keys: string[] | null) => void
}

const pickerState = ref<NodePickerRequest | null>(null)

export function useNodePicker() {
  function pick(nodes: Record<string, RegistryNode>, mode: SendMode, labels?: NodePickerLabels, stack?: StackPickOptions): Promise<string[] | null> {
    pickerState.value?.resolve(null)
    return new Promise((resolve) => {
      pickerState.value = {
        nodes,
        mode,
        labels,
        stack,
        resolve: (keys) => {
          pickerState.value = null
          resolve(keys)
        },
      }
    })
  }
  return { pickerState, pick }
}

export interface LoraActionOptions {
  mode?: SendMode
  /** Model strength override (drawer input); defaults to the usage tips. */
  strength?: number | null
  trainedWords?: string[]
}

type LoraLike = Pick<ModelItem, 'file_name' | 'folder' | 'usage_tips' | 'civitai'>

export function useSendToWorkflow() {
  const toasts = useToasts()
  const { settings, load } = useAppSettings()
  const { pick } = useNodePicker()

  function syntaxFor(item: LoraLike, strength?: number | null): string {
    return buildLoraSyntax(item, { format: String(settings.value?.lora_syntax_format ?? 'legacy'), strength })
  }

  async function copyLora(item: LoraLike, options: LoraActionOptions = {}): Promise<boolean> {
    await load()
    const words = options.trainedWords ?? item.civitai?.trainedWords ?? []
    const syntax = syntaxFor(item, options.strength)
    const text = buildLoraCopyText(syntax, words, !!settings.value?.include_trigger_words)
    const ok = await copyText(text)
    // The include_trigger_words setting adds the words: say so, the copy icon alone means "syntax".
    if (ok) toasts.brief(t(text === syntax ? 'workflow.syntaxCopied' : 'workflow.syntaxWordsCopied'))
    else toasts.error(t('common.copyFailed'))
    return ok
  }

  /** The nodes of the open ComfyUI workflows; a failure (standalone mode, nothing open, unreachable) goes to `warn`. */
  async function readRegistry(warn: (message: string) => void, noNodes: string): Promise<WorkflowRegistry | null> {
    try {
      const registry = await workflowApi.registry()
      return { ...registry, nodes: registry.nodes ?? {} }
    } catch (error) {
      const reason = error instanceof ApiError ? (error.payload as { error?: string } | null)?.error : undefined
      if (reason === 'Standalone Mode Active') warn(t('workflow.standalone'))
      else if (reason === 'Empty Registry') warn(noNodes)
      else warn(t('workflow.registryFailed', { error: (error as Error).message }))
      return null
    }
  }

  const exclusions = () => settings.value?.send_to_workflow_exclusions as SendExclusions | undefined

  /** Sends a ready LoRA code to the chosen node(s); `copyFallback` is offered when that is impossible. */
  async function sendCode(code: string, mode: SendMode, copyFallback: () => void): Promise<boolean> {
    const warnWithCopy = (message: string) => toasts.warning(message, { action: { label: t('workflow.copySyntax'), run: copyFallback } })
    const registry = await readRegistry(warnWithCopy, t('workflow.noNodes'))
    if (!registry) return false

    const targets = loraTargetNodes(registry.nodes, exclusions())
    const keys = Object.keys(targets)
    if (!keys.length) {
      warnWithCopy(t('workflow.noNodes'))
      return false
    }
    const chosen = keys.length === 1 ? keys : await pick(targets, mode)
    if (!chosen?.length) return false

    try {
      await workflowApi.updateLoraCode(buildUpdateLoraCodeBody(code, mode, chosen, targets))
      toasts.success(t(mode === 'replace' ? 'workflow.replaced' : 'workflow.appended'))
      return true
    } catch (error) {
      toasts.error(t('workflow.sendFailed', { error: (error as Error).message }))
      return false
    }
  }

  async function sendLora(item: LoraLike, options: LoraActionOptions = {}): Promise<boolean> {
    await load()
    return sendCode(syntaxFor(item, options.strength), options.mode ?? 'append', () => void copyLora(item, options))
  }

  /** Selection mode: all LoRAs in one update, joined with ", " like the classic bulk send. */
  async function sendLoras(items: LoraLike[], mode: SendMode = 'append'): Promise<boolean> {
    if (!items.length) return false
    await load()
    const code = items.map((item) => syntaxFor(item)).join(', ')
    return sendCode(code, mode, () =>
      void copyText(code).then((ok) => (ok ? toasts.brief(t('workflow.syntaxCopied')) : toasts.error(t('common.copyFailed')))),
    )
  }

  /**
   * Checkpoint, Other model or embedding: writes the file's relative path into the chosen loader widget(s)
   * (`ckpt_name`, `unet_name`, `vae_name`, ...) or appends `embedding:<name>` to the chosen prompt node(s). The value
   * can be copied instead, as for LoRAs, when no node can take it.
   */
  async function sendModelFile(prefix: LibraryPrefix, item: ModelItem): Promise<boolean> {
    const target = modelSendTarget(prefix, item)
    if (!target) {
      toasts.warning(t('send.model.unsupported'))
      return false
    }
    await load()
    const name = item.model_name || item.file_name
    const value = target.kind === 'text' ? target.text : pickRelativePath(await createModelApi(prefix).relativePaths(item.file_name).catch(() => []), item)
    const warnWithCopy = (message: string) =>
      toasts.warning(message, { action: { label: t('common.copy'), run: () => void copyText(value).then((ok) => (ok ? toasts.brief(t('common.copied')) : toasts.error(t('common.copyFailed')))) } })
    const noNodes = target.kind === 'text' ? t('send.model.noPromptNodes') : t('send.model.noWidgetNodes', { widget: target.widget })
    const registry = await readRegistry(warnWithCopy, noNodes)
    if (!registry) return false

    const targets = target.kind === 'text' ? textTargetNodes(registry.nodes, exclusions()) : widgetTargetNodes(registry.nodes, target.widget, exclusions())
    const keys = Object.keys(targets)
    if (!keys.length) {
      warnWithCopy(noNodes)
      return false
    }
    const chosen = keys.length === 1 ? keys : await pick(targets, target.kind === 'text' ? 'append' : 'replace', { title: t('send.model.pickTitle', { name }), hint: 'send.model.pickHint' })
    if (!chosen?.length) return false

    const nodeIds = chosen.map((key) => resolveNodeReference(key, targets))
    try {
      await workflowApi.updateNodeWidget(target.kind === 'text' ? { action: 'inject_text', value, mode: 'append', node_ids: nodeIds } : { widget_name: target.widget, value, node_ids: nodeIds })
      toasts.success(t('send.model.done', { name }))
      return true
    } catch (error) {
      toasts.error(t('workflow.sendFailed', { error: (error as Error).message }))
      return false
    }
  }

  /**
   * Tags of the Tag Explorer, already in prompt format: added to the chosen prompt or tag node(s), which keep the
   * tags they hold. `label` names what is sent, for the picker and the message.
   */
  async function sendTags(text: string, label: string): Promise<boolean> {
    await load()
    const warnWithCopy = (message: string) =>
      toasts.warning(message, { action: { label: t('common.copy'), run: () => void copyText(text).then((ok) => (ok ? toasts.brief(t('common.copied')) : toasts.error(t('common.copyFailed')))) } })
    const registry = await readRegistry(warnWithCopy, t('tags.send.noNodes'))
    if (!registry) return false
    const targets = textTargetNodes(registry.nodes, exclusions())
    const keys = Object.keys(targets)
    if (!keys.length) {
      warnWithCopy(t('tags.send.noNodes'))
      return false
    }
    const chosen = keys.length === 1 ? keys : await pick(targets, 'append', { title: t('send.model.pickTitle', { name: label }), hint: 'tags.send.pickHint' })
    if (!chosen?.length) return false
    try {
      await workflowApi.updateNodeWidget({ action: 'inject_text', value: text, mode: 'append', node_ids: chosen.map((key) => resolveNodeReference(key, targets)) })
      toasts.success(t('send.model.done', { name: label }))
      return true
    } catch (error) {
      toasts.error(t('workflow.sendFailed', { error: (error as Error).message }))
      return false
    }
  }

  /**
   * The LoRAs of a preset stack or a character: the syntax (switched-off and missing LoRAs are left out and named), then the node picker, always,
   * since Overwrite replaces what the node holds. The picker adds Append / Prepend / Overwrite and names the tab; the
   * send carries that tab's client_id, and a 409 `tab_changed` (another tab came to the front) lists the nodes again.
   */
  async function sendSyntax(name: string, read: () => Promise<StackSyntax>, texts: SyntaxSendTexts): Promise<boolean> {
    await load()
    let syntax
    try {
      syntax = await read()
    } catch (error) {
      toasts.error(t('workflow.sendFailed', { error: (error as Error).message }))
      return false
    }
    const skipped = syntaxSkippedText(syntax.skipped)
    if (!syntax.code) {
      toasts.warning(t(texts.empty))
      return false
    }
    if (skipped) toasts.warning(skipped)
    const code = syntax.code
    const warnWithCopy = (message: string) =>
      toasts.warning(message, { action: { label: t('workflow.copySyntax'), run: () => void copyText(code).then((ok) => (ok ? toasts.brief(t('workflow.syntaxCopied')) : toasts.error(t('common.copyFailed')))) } })
    const options: StackPickOptions = { mode: 'append', workflowName: '', tabCount: 1 }
    for (;;) {
      const registry = await readRegistry(warnWithCopy, t('workflow.noNodes'))
      if (!registry) return false
      const targets = loraTargetNodes(registry.nodes, exclusions())
      if (!Object.keys(targets).length) {
        warnWithCopy(t('workflow.noNodes'))
        return false
      }
      options.workflowName = registry.workflow_name || t('stacks.unnamedWorkflow')
      options.tabCount = registry.tab_count ?? 1
      const chosen = await pick(targets, 'append', { title: t('stacks.sendPickTitle', { name }), hint: texts.pickHint }, options)
      if (!chosen?.length) return false
      try {
        await workflowApi.updateLoraCode(buildUpdateLoraCodeBody(code, options.mode, chosen, targets, registry.client_id))
        toasts.success(t(texts.sent[options.mode]))
        return true
      } catch (error) {
        if (errorCode(error) !== 'tab_changed') {
          toasts.error(t('workflow.sendFailed', { error: (error as Error).message }))
          return false
        }
        toasts.warning(t('stacks.tabChanged'))
      }
    }
  }

  async function sendStack(stackId: string, stackName: string): Promise<boolean> {
    if (!(await sendSyntax(stackName, () => stacksApi.syntax(stackId), STACK_TEXTS))) return false
    // ComfyUI took the stack: only now it counts as used. The send stays a success when this note fails.
    await stacksApi.used(stackId).catch(() => undefined)
    return true
  }

  function sendCharacterLoras(id: string, name: string): Promise<boolean> {
    return sendSyntax(name, () => charactersApi.syntax(id), CHARACTER_TEXTS)
  }

  return { sendLora, sendLoras, sendModelFile, sendTags, copyLora, syntaxFor, sendCode, sendStack, sendCharacterLoras }
}
