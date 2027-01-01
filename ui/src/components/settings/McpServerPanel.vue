<script setup lang="ts">
/**
 * MCP server: the address, creating, replacing (confirm) and revoking (confirm) the token, and the new token with
 * the command that connects Claude Code. The server keeps only a hash, so both are shown until the page is left.
 */
import { ref } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import { mcpApi } from '@/api/maintenance'
import { copyText, useConfirm, useToasts } from '@/composables/useFeedback'
import { appUrl } from '@/utils/basePath'
import { t } from '@/i18n'

defineProps<{ enabled: boolean; hasToken: boolean }>()
/** `changed`: the server stored or removed the token; the page reloads its form. */
const emit = defineEmits<{ changed: [] }>()
const { confirm } = useConfirm()
const toasts = useToasts()
const address = appUrl('../api/lm/mcp')
const token = ref('')
const busy = ref(false)
const error = ref('')

async function run(action: () => Promise<void>): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    await action()
    emit('changed')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}

async function create(replace: boolean): Promise<void> {
  if (replace && !(await confirm({ title: t('mcp.replace.title'), message: t('mcp.replace.message'), confirmLabel: t('mcp.replace'), danger: true }))) return
  await run(async () => {
    token.value = (await mcpApi.createToken()).token
  })
}

async function revoke(): Promise<void> {
  if (!(await confirm({ title: t('mcp.revoke.title'), message: t('mcp.revoke.message'), confirmLabel: t('mcp.revoke'), danger: true }))) return
  await run(async () => {
    await mcpApi.revokeToken()
    token.value = ''
    toasts.success(t('mcp.revoked'))
  })
}

const command = () => `claude mcp add --transport http moobox ${address} --header "Authorization: Bearer ${token.value}"`

async function copy(text: string): Promise<void> {
  if (await copyText(text)) toasts.success(t('common.copied'))
  else toasts.error(t('common.copyFailed'))
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
      <span class="inline-flex items-center gap-2" data-testid="mcp-token-state">
        <span class="size-[6px] rounded-pill" :class="hasToken ? 'bg-success' : 'bg-border-strong'" aria-hidden="true"></span>{{ hasToken ? t('mcp.tokenSet') : t('mcp.tokenNone') }}
      </span>
      <span class="min-w-0 text-muted">{{ t('mcp.address') }}: <span class="font-mono text-xs wrap-anywhere" data-testid="mcp-address">{{ address }}</span></span>
    </div>
    <p v-if="!enabled" class="lm-hint" data-testid="mcp-off">{{ t('mcp.off') }}</p>
    <p v-if="error" class="lm-error-text" role="alert">{{ error }}</p>
    <div class="flex flex-wrap gap-2">
      <button type="button" class="lm-btn lm-btn--sm" :disabled="busy" data-testid="mcp-create" @click="create(hasToken)">
        <AppIcon :name="hasToken ? 'refresh' : 'plus'" :size="14" />{{ hasToken ? t('mcp.replace') : t('mcp.create') }}
      </button>
      <button v-if="hasToken" type="button" class="lm-btn lm-btn--sm text-danger" :disabled="busy" data-testid="mcp-revoke" @click="revoke">{{ t('mcp.revoke') }}</button>
    </div>
    <div v-if="token" class="flex flex-col gap-3 rounded-md hairline border-border p-3" data-testid="mcp-new-token">
      <p class="text-sm" role="status">{{ t('mcp.once') }}</p>
      <div class="flex flex-col gap-1">
        <label class="lm-label" for="mcp-token">{{ t('mcp.token') }}</label>
        <div class="flex flex-wrap gap-2">
          <input id="mcp-token" class="lm-input min-w-0 flex-1 font-mono text-xs" readonly :value="token" @focus="($event.target as HTMLInputElement).select()" />
          <button type="button" class="lm-btn" data-testid="mcp-copy-token" @click="copy(token)"><AppIcon name="copy" :size="14" />{{ t('mcp.copyToken') }}</button>
        </div>
      </div>
      <div class="flex flex-col gap-1">
        <p class="lm-label">{{ t('mcp.command') }}</p>
        <p class="rounded-sm bg-sunken p-2 font-mono text-xs wrap-anywhere" data-testid="mcp-command">{{ command() }}</p>
        <div><button type="button" class="lm-btn lm-btn--sm" data-testid="mcp-copy-command" @click="copy(command())"><AppIcon name="copy" :size="14" />{{ t('mcp.copyCommand') }}</button></div>
      </div>
      <p class="lm-hint">{{ t('mcp.otherAgents') }}</p>
    </div>
  </div>
</template>
