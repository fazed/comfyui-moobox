/**
 * English strings of "Recently deleted" (the Trash dialog, the kept-for texts
 * of the delete confirms and toasts, the folder `trash_not_empty` flow).
 * Merged into the single table in ./index.ts.
 */

export const trashMessages = {
  'trash.open': 'Recently deleted…',
  'trash.title': 'Recently deleted',
  'trash.item': 'item',
  'trash.items': 'items',
  'trash.day': 'day',
  'trash.days': 'days',
  'trash.summary': '{count} {items}, {size}',
  'trash.kept': 'Deleted models, recipes and characters are kept here for {days}, then removed for good.',
  'trash.off':
    'Keeping deleted items is off: a deleted model, recipe or character can only be brought back with Undo during the {seconds} seconds after the delete. To keep them here for some days, set "Keep deleted items (days)" in Settings.',
  'trash.offExisting': 'Items deleted while it was on stay here until they expire.',
  'trash.openSettings': 'Open Settings',
  'trash.empty': 'Nothing in Recently deleted.',
  'trash.emptyHint': 'Deleted models, recipes and characters show up here while they are kept.',
  'trash.kind.model': 'Model',
  'trash.kind.recipe': 'Recipe',
  'trash.kind.character': 'Character',
  'trash.rootFolder': 'Library root',
  'trash.ago.now': 'Deleted just now',
  'trash.ago.minutes': 'Deleted {count} min ago',
  'trash.ago.hours': 'Deleted {count} h ago',
  'trash.ago.days': 'Deleted {count} {days} ago',
  'trash.left': '{count} {days} left',
  'trash.leftToday': 'Less than a day left',
  'trash.notRestorable': 'Cannot be restored: a file now exists at its original location.',
  'trash.selectAll': 'Select all',
  'trash.selectRow': 'Select {name}',
  'trash.restore': 'Restore',
  'trash.restoreSelected': 'Restore {count}',
  'trash.deleteForever': 'Delete forever',
  'trash.deleteForeverOne': 'Delete "{name}" forever',
  'trash.deleteSelected': 'Delete {count} forever',
  'trash.emptyAll': 'Empty trash',
  'trash.showMore': 'Show {count} more',
  'trash.restoredOne': 'Restored "{name}".',
  'trash.restored': 'Restored {count} {items}.',
  'trash.restorePartial': 'Restored {ok} of {total} {items}. Not restored:',
  'trash.restoreNone': 'Nothing was restored:',
  'trash.restoreFailed': 'Restore failed: {error}',
  'trash.failureLine': '{name}: {reason}',
  'trash.reason.not_found': 'it is no longer in Recently deleted (it expired or was already restored or deleted)',
  'trash.reason.not_restorable': 'it can no longer be restored (it expired, or its delete record is damaged)',
  'trash.reason.not_in_batch': 'it is no longer part of this delete (it was probably restored already)',
  'trash.reason.target_occupied': 'a file already exists at its original location; move or rename that file first',
  'trash.reason.staged_missing': 'its deleted files are missing from the trash folder',
  'trash.reason.unsafe_target': 'its original location is outside your library folders',
  'trash.reason.restore_failed': 'the files could not be moved back (see the server log)',
  'trash.reason.unknown': 'it could not be restored ({code})',
  'trash.forever.titleOne': 'Delete "{name}" forever?',
  'trash.forever.title': 'Delete {count} {items} forever?',
  'trash.forever.message': 'The files are removed from disk and cannot be restored.',
  'trash.forever.siblings':
    'This also removes {count} other {items} deleted in the same operation, because they are stored together: {names}.',
  'trash.forever.confirm': 'Delete forever',
  'trash.forever.done': 'Deleted {count} {items} forever.',
  'trash.forever.failed': 'Delete forever failed: {error}',
  'trash.emptyConfirm.title': 'Empty Recently deleted?',
  'trash.emptyConfirm.message': '{count} {items} ({size}) will be removed from disk and cannot be restored.',
  'trash.emptyConfirm.confirm': 'Empty trash',
  'trash.emptied': 'Emptied Recently deleted ({count} {items}).',
  'trash.keptFor': 'Kept in Recently deleted for {days}.',

  // Delete confirms and toasts while trash_retention_days > 0.
  'actions.delete.messageKept':
    'The model file, its metadata and its previews are kept in Recently deleted for {days}, then removed for good. Restore them from there, or use Undo right after the delete. A third-party .civitai.info file stays where it is.',
  'actions.delete.bulkMessageKept':
    'The files, metadata and previews of these {count} models are kept in Recently deleted for {days}, then removed for good. Restore them from there, or use Undo right after the delete.',
  'actions.delete.bulkDonePermanent': 'Deleted {count} models permanently (no undo was possible).',
  'recipes.delete.messageKept':
    'The recipe image and its .recipe.json are kept in Recently deleted for {days}, then removed for good. LoRA and checkpoint files are not affected.',
  'recipes.delete.bulkMessageKept':
    'The {count} recipe images and their .recipe.json files are kept in Recently deleted for {days}, then removed for good. LoRA and checkpoint files are not affected.',
  'recipes.delete.bulkDonePermanent': 'Deleted {count} recipes permanently (no undo was possible).',
  'versions.delete.messageKept':
    'File: {file} ({size})\nFolder: {folder}\n\nThe file and its sidecars (metadata, previews) are kept in Recently deleted for {days}, then deleted for good.',
  'oldVersions.deleteAll.messageKept':
    '{count} {files}, {size} in total:\n{list}\n\nKept: {newest}.\n\nThe files and their sidecars are kept in Recently deleted for {days}, then deleted for good.',

  // Folder rename/delete refused with trash_not_empty.
  'folders.trash.title': '"{name}" holds deleted items',
  'folders.trash.messageRename':
    'Recently deleted still keeps {count} {items} from inside this folder. To rename the folder, they have to be removed for good first; they cannot be restored afterwards.',
  'folders.trash.messageDelete':
    'Recently deleted still keeps {count} {items} ({size}) from inside this folder. To delete the folder, they have to be removed for good first; they cannot be restored afterwards.',
  'folders.trash.confirm': 'Empty the trash of this folder and continue',
  'folders.refused.trash': '"{name}" cannot be deleted: {error}',
  'folders.trash.purgeFailed': 'Could not empty the trash of this folder: {error}',
} as const
