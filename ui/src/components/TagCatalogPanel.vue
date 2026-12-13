<script setup lang="ts">
/**
 * The tag catalog at the top of the Tag Explorer. Missing: what the catalog is, its sources with their licenses
 * and the build button. Building: the stage and the percentage. Ready and outdated: one line that opens to the
 * counts, the source revisions, the credit and Rebuild / Remove; an outdated catalog also says that it needs a rebuild.
 */
import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import type { TagCatalogStatus } from '@/api/tags'
import { stageLabel, type TagBuildProgress } from '@/composables/useTagCatalog'
import { formatBytes, formatDate } from '@/utils/format'
import { t } from '@/i18n'

const props = defineProps<{ status: TagCatalogStatus; busy: 'build' | 'remove' | null; progress: TagBuildProgress }>()
const emit = defineEmits<{ build: []; remove: [] }>()

const building = computed(() => props.busy === 'build' || props.status.state === 'building')
</script>

<template>
  <section v-if="building" class="lm-panel flex flex-col gap-2 p-4" aria-labelledby="tag-catalog-building" data-testid="tag-catalog-building">
    <h2 id="tag-catalog-building" class="text-lg">{{ t('tagCatalog.job') }}</h2>
    <p class="flex items-center gap-2 text-sm" role="status">
      <span class="size-[14px] flex-none animate-spinner rounded-pill border-2 border-border border-t-accent" aria-hidden="true"></span>
      <span>{{ stageLabel(progress.stage) }}</span>
      <span v-if="progress.percent !== null" class="text-muted tabular-nums">{{ progress.percent }}%</span>
    </p>
    <div v-if="progress.percent !== null" class="h-[8px] overflow-hidden rounded-pill bg-sunken" role="progressbar" :aria-valuenow="progress.percent" aria-valuemin="0" aria-valuemax="100" :aria-label="t('tagCatalog.progress')">
      <div class="h-full bg-accent transition-[width]" :style="{ width: `${progress.percent}%` }"></div>
    </div>
  </section>

  <section v-else-if="status.state === 'missing'" class="lm-panel flex flex-col items-start gap-3 p-4" aria-labelledby="tag-catalog-missing" data-testid="tag-catalog-missing">
    <h2 id="tag-catalog-missing" class="text-lg">{{ t('tagCatalog.missingTitle') }}</h2>
    <p class="max-w-[72ch] text-sm text-muted">{{ t('tagCatalog.about') }}</p>
    <div v-if="status.sources.length" class="text-sm">
      <p class="lm-overline">{{ t('tagCatalog.sources') }}</p>
      <ul class="mt-1 flex list-disc flex-col gap-1 pl-5">
        <li v-for="source in status.sources" :key="source.repo">
          <a class="text-accent underline" :href="source.url" target="_blank" rel="noopener noreferrer">{{ source.repo }}</a>
          <span class="text-muted"> ({{ source.license }})</span>
        </li>
      </ul>
    </div>
    <button type="button" class="lm-btn lm-btn--primary phone:min-h-touch" :disabled="!!busy" data-testid="tag-catalog-build" @click="emit('build')">
      <AppIcon name="download" :size="16" />{{ t('tagCatalog.build') }}
    </button>
  </section>

  <div v-else class="flex flex-col gap-2">
    <p v-if="status.state === 'outdated'" class="flex items-start gap-2 text-sm text-warning" role="status" data-testid="tag-catalog-outdated">
      <AppIcon class="mt-[2px] flex-none" name="alert" :size="14" />{{ t('tagCatalog.outdated') }}
    </p>
    <details class="group/catalog text-sm" data-testid="tag-catalog-info">
      <summary class="flex w-fit cursor-pointer list-none items-center gap-2 text-muted hover:text-fg">
        <AppIcon class="transition-transform group-open/catalog:rotate-90 motion-reduce:transition-none" name="chevronRight" :size="14" />
        <span class="font-medium">{{ t('tagCatalog.title') }}</span>
        <span class="tabular-nums">{{ t('tagCatalog.ready', { count: status.tagCount.toLocaleString(), date: formatDate(status.builtAt) }) }}</span>
      </summary>
      <div class="mt-2 flex flex-col items-start gap-2 pl-[22px] text-muted">
        <p class="tabular-nums">{{ t('tagCatalog.coverage', { described: status.generalDescribed.toLocaleString(), total: status.generalCount.toLocaleString() }) }}</p>
        <ul class="flex flex-col gap-1">
          <li v-for="source in status.sources" :key="source.repo">
            {{ t('tagCatalog.revision', { repo: source.repo, revision: source.revision.slice(0, 8) }) }}
          </li>
        </ul>
        <p class="font-mono text-xs wrap-anywhere">{{ t('tagCatalog.size', { size: formatBytes(status.sizeBytes), path: status.path }) }}</p>
        <p class="max-w-[72ch] text-xs">{{ t('tagCatalog.credit') }}</p>
        <div class="flex flex-wrap gap-2">
          <button type="button" class="lm-btn lm-btn--sm phone:min-h-touch" :disabled="!!busy" data-testid="tag-catalog-rebuild" @click="emit('build')">{{ t('tagCatalog.rebuild') }}</button>
          <button type="button" class="lm-btn lm-btn--sm lm-btn--danger phone:min-h-touch" :disabled="!!busy" data-testid="tag-catalog-remove" @click="emit('remove')">{{ t('tagCatalog.remove') }}</button>
        </div>
      </div>
    </details>
  </div>
</template>
