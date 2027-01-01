<script setup lang="ts">
/**
 * The tags of a divided prompt as chips per section, with what was left out as the last one. Choosing a chip opens a menu
 * to move the tag to another section; the focus goes along with the chip and the move is announced.
 */
import { nextTick, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { DRAFT_SECTIONS, type DraftSection, type DraftTag } from '@/utils/characters'
import { t } from '@/i18n'

const tags = defineModel<DraftTag[]>({ required: true })

const announcement = ref('')
/** The tag that was just moved: the closing menu gives it the focus instead of its old chip, which is gone. */
let moved: number | null = null

const inSection = (section: DraftSection) => tags.value.filter((entry) => entry.section === section)
const label = (section: DraftSection) => t(`characters.create.section.${section}`)

/** A moved tag goes to the end of its new section. */
function move(tag: DraftTag, section: DraftSection): void {
  tags.value = [...tags.value.filter((entry) => entry.id !== tag.id), { ...tag, section }]
  announcement.value = t('characters.create.moved', { tag: tag.tag, section: label(section) })
  moved = tag.id
}

async function onClosed(event: Event): Promise<void> {
  if (moved === null) return
  event.preventDefault()
  const id = moved
  moved = null
  await nextTick()
  document.getElementById(`draft-tag-${id}`)?.focus()
}
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="character-draft-tags">
    <section v-for="section in DRAFT_SECTIONS" :key="section" :aria-labelledby="`draft-${section}`" :data-testid="`character-draft-${section}`">
      <h3 :id="`draft-${section}`" class="lm-label">{{ label(section) }}</h3>
      <p v-if="section === 'left' && inSection(section).length" class="lm-hint mt-0 mb-1">{{ t('characters.create.leftHint') }}</p>
      <ul v-if="inSection(section).length" class="flex flex-wrap gap-1">
        <li v-for="tag in inSection(section)" :key="tag.id" class="max-w-full">
          <DropdownMenu :modal="false">
            <DropdownMenuTrigger as-child>
              <button
                :id="`draft-tag-${tag.id}`"
                type="button"
                class="lm-chip phone:min-h-touch phone:px-3"
                :class="section === 'left' ? 'text-muted' : ''"
                :title="tag.group || undefined"
                :aria-label="t('characters.create.moveTag', { tag: tag.tag, section: label(section) })"
              >
                <span class="truncate">{{ tag.tag }}</span><AppIcon name="chevronDown" :size="12" class="flex-none" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" :aria-label="tag.tag" @close-auto-focus="onClosed">
              <DropdownMenuItem v-for="target in DRAFT_SECTIONS.filter((name) => name !== section)" :key="target" class="phone:min-h-touch" @select="move(tag, target)">
                {{ t('characters.create.moveTo', { section: label(target) }) }}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </li>
      </ul>
      <p v-else class="text-xs text-muted">{{ t('characters.create.sectionEmpty') }}</p>
    </section>
    <p class="sr-only" aria-live="polite">{{ announcement }}</p>
  </div>
</template>
