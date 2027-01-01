/**
 * Suggestions for the half-typed tag at the caret of a text field, as the tag autocomplete of the nodes gives them
 * (web/autocomplete.js): names and aliases from the tag catalog, `@` for artists only, Up and Down, Tab or Enter to
 * accept, Escape to close. An accepted tag goes in as an `input` event, so the field saves it like typed text.
 *
 * Without a catalog a field asks once after it gets the focus and not at every key; `noCatalog` then names the one
 * field that says so. Asking again at the next focus finds a catalog that was built since.
 */

import { onScopeDispose, ref, type Ref } from 'vue'
import { errorCode } from '@/api/stacks'
import { tagsApi, type TagSuggestion } from '@/api/tags'
import { useTagFormat } from '@/composables/useTagFormat'
import { useValueSuggestions } from '@/composables/useValueSuggestions'
import type { TextField } from '@/utils/caret'
import { SUGGEST_MIN_CHARS } from '@/utils/suggest'
import { completion, currentToken, inGroup, tagQuery } from '@/utils/tagText'

interface Token {
  start: number
  end: number
  /** `@` of an artist tag; it stays in front of the chosen one. */
  prefix: '@' | ''
  query: string
}

/** The field that shows that the catalog is missing. */
const noCatalogAt = ref<symbol | null>(null)

/** Keys that move the caret away from the token. */
const CARET_KEYS = /^(Arrow(Left|Right)|Home|End|Page(Up|Down))$/

export function useTagSuggestions(field: Ref<TextField | null>) {
  const self = Symbol('tag field')
  const { format, load: loadFormat } = useTagFormat()
  const suggestions = useValueSuggestions<TagSuggestion>(lookup, { first: 0 })
  const query = ref('')
  let token: Token | null = null
  let formatRead: Promise<void> | null = null
  let blocked = false

  function readToken(el: TextField): Token | null {
    const end = el.selectionStart!
    const found = el.selectionEnd === end && currentToken(el.value.slice(0, end))
    if (!found) return null
    const prefix = found.token.startsWith('@') ? '@' : ''
    const typed = tagQuery(found.token.slice(prefix.length))
    return typed.length < SUGGEST_MIN_CHARS ? null : { start: found.start, end, prefix, query: typed }
  }

  async function lookup(typed: string, signal: AbortSignal): Promise<TagSuggestion[]> {
    try {
      const [found] = await Promise.all([tagsApi.suggest(typed, token?.prefix ? 'artist' : 'all', signal), (formatRead ??= loadFormat())])
      noCatalogAt.value = null
      // The caret can have moved without a key or click of its own.
      return field.value?.selectionStart === token?.end ? found : []
    } catch (error) {
      if (!signal.aborted && errorCode(error) === 'no_catalog') {
        blocked = true
        noCatalogAt.value = self
      }
      throw error
    }
  }

  function stop(): void {
    suggestions.cancel()
    suggestions.close()
  }

  function onFocus(): void {
    blocked = false
    formatRead = null
  }

  /** The text or the caret changed by typing. */
  function update(): void {
    suggestions.cancel()
    token = readToken(field.value!)
    if (!token) return suggestions.close()
    if (blocked) {
      noCatalogAt.value = self
      return
    }
    query.value = token.query
    if (suggestions.open.value) {
      // Until the answer comes, the list keeps what still matches, so Enter never takes a tag that does not.
      suggestions.options.value = suggestions.options.value.filter(({ name, alias }) => name.includes(token!.query) || alias?.startsWith(token!.query))
      suggestions.active.value = 0
      if (!suggestions.options.value.length) suggestions.close()
    }
    suggestions.suggest(token.query)
  }

  function onInput(event: Event): void {
    if (!(event as InputEvent).isComposing) update()
  }

  function accept(option: TagSuggestion): void {
    const el = field.value!
    const { start, end, prefix } = token!
    const after = el.value.slice(end)
    const room = el.maxLength < 0 ? Infinity : el.maxLength - (el.value.length - (end - start))
    const write = (comma: boolean) => prefix + completion(after, option.name, { ...format.value, comma })
    const text = [write(!inGroup(el.value.slice(0, start))), write(false)].find((value) => value.length <= room)
    if (text !== undefined) {
      el.setSelectionRange(start, end)
      // Unlike `setRangeText` this keeps Ctrl+Z working; it is deprecated, hence the way without it.
      if (!document.execCommand?.('insertText', false, text)) {
        el.setRangeText(text, start, end, 'end')
        el.dispatchEvent(new Event('input', { bubbles: true }))
      }
    }
    stop()
  }

  function onKeydown(event: KeyboardEvent): void {
    if (event.isComposing || !suggestions.open.value) return
    if (event.key === 'Enter' || event.key === 'Tab') {
      if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return
      event.preventDefault()
      accept(suggestions.options.value[suggestions.active.value])
    } else if (event.key === 'Escape' || CARET_KEYS.test(event.key)) {
      // An open dialog leaves an Escape alone that was handled here.
      if (event.key === 'Escape') event.preventDefault()
      stop()
    } else {
      suggestions.onKeydown(event, accept)
    }
  }

  onScopeDispose(() => {
    if (noCatalogAt.value === self) noCatalogAt.value = null
  })

  const noCatalog = () => noCatalogAt.value === self
  return { options: suggestions.options, active: suggestions.active, open: suggestions.open, query, noCatalog, accept, stop, close: suggestions.close, update, onFocus, onInput, onKeydown }
}
