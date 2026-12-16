import { splitWords } from "./state.js";

function splitCsv(line) {
  const fields = [];
  let field = "", quoted = false;
  for (let i = 0; i < line.length; i++) {
    const char = line[i];
    if (quoted) {
      if (char !== '"') field += char;
      else if (line[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (char === '"') quoted = true;
    else if (char === ",") { fields.push(field); field = ""; }
    else field += char;
  }
  fields.push(field);
  return fields;
}

// Type column value of artist tags in the a1111 format.
const ARTIST_TYPE = "1";

// Accepts "tag", "tag,count" and the a1111 "tag,type,count,aliases" format.
export function parseTags(text) {
  const entries = [];
  for (const line of text.split(/\r?\n/)) {
    const fields = splitCsv(line);
    const tag = fields[0].trim();
    if (!tag) continue;
    const count = Number(fields.length === 2 ? fields[1] : fields[2]) || 0;
    const aliases = (fields[3] || "").split(",").map((alias) => alias.trim().toLowerCase()).filter((alias) => alias && alias !== "null");
    entries.push({ tag, key: tag.toLowerCase(), count, aliases, artist: fields.length > 2 && fields[1].trim() === ARTIST_TYPE });
  }
  return entries.sort((a, b) => b.count - a.count);
}

export function searchTags(entries, query, limit, artistOnly = false) {
  const q = query.trimStart().toLowerCase().replaceAll(" ", "_").replace(/\\([()])/g, "$1");
  if (!q) return [];
  const starts = [], contains = [];
  for (const { tag, key, count, aliases, artist } of entries) {
    if (artistOnly && !artist) continue;
    if (key.startsWith(q)) {
      starts.push({ tag, count });
    } else {
      const alias = aliases.find((name) => name.startsWith(q));
      if (alias) starts.push({ tag, count, alias });
      else if (key.includes(q)) contains.push({ tag, count });
    }
    if (starts.length >= limit) break;
  }
  return starts.concat(contains).slice(0, limit);
}

// The orders of the tag browser. By posts it filters on tag names only: descriptions match too loosely to order by count.
export const TAG_SORTS = [["relevance", "Best match"], ["popular", "Most posts"], ["rare", "Fewest posts"]];

// A page of the tag browser: the most popular tags of the list, or the tags the user added most often (`usage` maps prompt text to a count).
// `sort` orders the tags of the list by post count instead of by how well they match.
export function browseTags(entries, usage, query, used, limit, format, sort = "relevance") {
  const q = query.trim().toLowerCase();
  if (used) {
    return Object.entries(usage).filter(([text]) => text.toLowerCase().includes(q)).sort((a, b) => b[1] - a[1]).slice(0, limit).map(([text, count]) => ({ text, count }));
  }
  let hits;
  if (sort === "relevance") hits = q ? searchTags(entries, q, limit) : entries.slice(0, limit);
  else hits = (q ? searchTags(entries, q, Infinity) : [...entries]).sort((a, b) => (sort === "rare" ? a.count - b.count : b.count - a.count)).slice(0, limit);
  return hits.map(({ tag, count }) => ({ text: format(tag), count }));
}

// The manager's tag catalog also searches descriptions; an outdated one still answers.
export const catalogReady = (status) => status?.state === "ready" || status?.state === "outdated";

// `slot` is a taxonomy group such as "clothing" or one slot such as "clothing:headwear"; with one an empty query lists its most used tags.
export function tagSearchPath(query, limit, offset, sort = "relevance", slot = "") {
  return `/lm/tags/search?${new URLSearchParams({ q: query.trim(), category: "all", sort, limit, offset, ...(slot && { slot }) })}`;
}

// The answer of /lm/tags/slots as groups of slots, in the order and with the labels the catalog gives them.
export function slotGroups(slots) {
  const groups = new Map();
  for (const slot of slots) {
    const group = slot.slot.split(":")[0];
    const entry = groups.get(group) || { group, label: slot.groupLabel, count: 0, slots: [] };
    entry.count += slot.count;
    entry.slots.push(slot);
    groups.set(group, entry);
  }
  return [...groups.values()];
}

// The rows of the group list: all groups, every group and, under the group of `slot`, its slots. A group with one slot is that slot.
export function groupRows(groups, slot) {
  const rows = [{ value: "", label: "All groups" }];
  for (const { group, label, count, slots } of groups) {
    const open = slots.length > 1 && slot.split(":")[0] === group;
    rows.push({ value: group, label, count, examples: slots.map((entry) => entry.examples[0]), ...(slots.length > 1 && { open }) });
    if (open) rows.push(...slots.map((entry) => ({ value: entry.slot, label: entry.label, count: entry.count, examples: entry.examples, child: true })));
  }
  return rows;
}

// The tags the taxonomy could not place; their slot says nothing about them.
const UNSORTED = "other:unclassified";

// Catalog hits as rows of the tag browser; `name` is in the form of the local list. `group` names the taxonomy group of a general tag, such as "Clothing · Headwear".
export function catalogRows(items, format) {
  return items.map(({ name, postCount, summary, category, slot, slotLabel }) => ({ text: format(name), count: postCount || 0, summary: summary || "", slot, group: category === "general" && slot !== UNSORTED && slotLabel || "" }));
}

export function bumpUsage(usage, text, cap) {
  const next = { ...usage, [text]: (usage[text] || 0) + 1 };
  const keep = Object.entries(next).sort((a, b) => b[1] - a[1]).slice(0, cap);
  return Object.fromEntries(keep);
}

export function promptTags(text) {
  return splitWords(formatTags(text));
}

export function toggleTag(text, tag) {
  const tags = promptTags(text);
  const kept = tags.filter((item) => item.toLowerCase() !== tag.toLowerCase());
  return (kept.length === tags.length ? [...tags, tag] : kept).join(", ");
}

export function currentToken(before) {
  if (/<[^>]*$/.test(before)) return null;
  // An escaped bracket belongs to the tag: "hatsune miku \(voc" is one token.
  const token = /(?:\\[()]|[^,\n()[\]{}|:])*$/.exec(before)[0].trimStart();
  if (!token || /^[\d.]+$/.test(token)) return null;
  return { token, start: before.length - token.length };
}

// True inside a weight group that is still open, as in "(long ha" or "(@artist".
export function inGroup(before) {
  const open = before.replace(/\\[()]/g, "");
  return open.split("(").length > open.split(")").length;
}

// No comma is added where one follows, nor before the weight or the closing bracket of a group.
export function completion(after, tag, { spaces, escape, comma }) {
  let text = spaces && !/^score_|^\S{1,2}_\S{1,2}$/.test(tag) ? tag.replaceAll("_", " ") : tag;
  if (escape) text = text.replace(/[()]/g, "\\$&");
  return comma && !/^[ \t]*[,:)]/.test(after) ? `${text}, ` : text;
}

// Whitespace cleanup for plain prompt fields: one space after a comma, none before it or at line edges. Tags, order and line breaks stay.
export function tidyWhitespace(text) {
  return text.replace(/[ \t]*,[ \t]*/g, ", ").replace(/[ \t]+/g, " ").replace(/^ | $/gm, "");
}

export function formatTags(text) {
  const seen = new Set();
  const tags = [];
  for (const word of splitWords(text.replace(/\r?\n/g, ","))) {
    const tag = word.split(/\s+/).join(" ");
    if (!seen.has(tag.toLowerCase())) { seen.add(tag.toLowerCase()); tags.push(tag); }
  }
  return tags.join(", ");
}
