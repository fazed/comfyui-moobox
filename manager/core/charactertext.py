"""The prompt text of a character, with each of its outfits. Pure text work, also for use without the manager: standard library imports only."""
from __future__ import annotations

import json
import re

from .characterbuild import NUDE, build_words, proportions_of

PAIRS = {")": "(", "]": "[", "}": "{"}
WEIGHT = re.compile(r"(?<=[^\s:])\s*:\s*[\d.]+\s*$")
SPACES = re.compile(r"[\s_]+")
SEPARATOR = re.compile(r"[,\n\r]")


def brackets(text: str) -> dict[int, int]:
    """Open bracket position to the position of its partner. Escaped brackets and ones without a partner (the face `:(`) are left out."""
    found, stack, index = {}, [], 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 1
        elif char in "([{":
            stack.append(index)
        elif char in PAIRS:
            place = next((place for place in range(len(stack) - 1, -1, -1) if text[stack[place]] == PAIRS[char]), None)
            if place is not None:
                found[stack[place]] = index
                del stack[place:]
        index += 1
    return found


def split(text: str) -> list[str]:
    """The parts between the commas and line ends that stand outside brackets."""
    partner, parts, start, index = brackets(text), [], 0, 0
    while index < len(text):
        if index in partner:
            index = partner[index]
        elif text[index] in ",\n\r":
            parts.append(text[start:index])
            start = index + 1
        index += 1
    return [part.strip() for part in [*parts, text[start:]] if part.strip()]


def inner(part: str, opening: str = "(") -> str | None:
    """What a pair of brackets around the whole part holds, with its weight; None without one."""
    return part[1:-1] if part[:1] == opening and brackets(part).get(0) == len(part) - 1 else None


def tags_of(text: str) -> list[str]:
    """The tags of a prompt as written. A group with one weight, `(a, b:1.2)`, becomes `(a:1.2)` and `(b:1.2)`, so each tag can be moved or dropped alone."""
    result = []
    for part in split(text):
        held = inner(part)
        weight = WEIGHT.search(held) if held else None
        members = tags_of(held[:weight.start()] if weight else held) if held else []
        result += [f"({member}{weight[0].strip() if weight else ''})" for member in members] if len(members) > 1 else [part]
    return result


def bare(tag: str) -> str:
    """The tag without the brackets and the weight around it."""
    tag = tag.strip()
    while (held := inner(tag)) is not None or (held := inner(tag, "[")) is not None:
        if not held.strip():
            break
        tag = WEIGHT.sub("", held).strip() if tag[0] == "(" else held.strip()
    return tag


def tag_key(tag: str) -> str:
    """What every spelling of a tag has in common: no weight and escapes, lower case, underscores."""
    return SPACES.sub("_", bare(tag).replace("\\(", "(").replace("\\)", ")").casefold())


def unique(tags: list[str]) -> list[str]:
    """The tags without the ones that repeat an earlier one in any spelling."""
    found: dict[str, str] = {}
    for tag in tags:
        found.setdefault(tag_key(tag), tag)
    return list(found.values())


def fresh(parts: list[str], seen: set[str]) -> list[str]:
    """The parts of a prompt without the tags whose key is in `seen`, which takes up the others. A group keeps its form, minus the members that go."""
    kept = []
    for part in parts:
        held = inner(part)
        if held and SEPARATOR.search(held):
            weight = WEIGHT.search(held)
            members = split(held[:weight.start()] if weight else held)
            left = fresh(members, seen)
            if left != members:
                part = f"({', '.join(left)}{weight[0] if weight else ''})" if left else ""
        elif (key := tag_key(part)) in seen:
            part = ""
        else:
            seen.add(key)
        if part:
            kept.append(part)
    return kept


def joined_tags(*texts: str) -> str:
    """The texts as one list of tags, in which the first spelling of a tag wins; what is not repeated stays as written."""
    seen: set[str] = set()
    return ", ".join(part for text in texts for part in fresh(split(text), seen))


def added_negative(text: str, negative: str) -> str:
    """The negative text, kept as written, with the tags of a character's negative that it does not hold yet."""
    seen: set[str] = set()
    fresh(split(text), seen)
    added = ", ".join(fresh(split(negative), seen))
    return sentences(text, added) if added else text


def sentences(*parts: str) -> str:
    """The parts joined into one text, with a comma after one that does not end a sentence."""
    result = ""
    for part in filter(None, (part.strip() for part in parts)):
        result += ((" " if result[-1] in ".!?,;:" else ", ") if result else "") + part
    return result


WORDS = ("build_tags", "build_text", "base_tags", "base_text")


def build_fields(record: dict) -> dict[str, str]:
    """The words a character's proportions and base give, made when they are asked for and never stored with the character: the tags and the sentence of the build,
    and those of a nude base, which go in without an outfit only."""
    tags, sentence = build_words(proportions_of(record.get("proportions"), strict=False), {tag_key(tag) for tag in tags_of(record["body"])})
    nude = NUDE if record.get("base") == "nude" else ("", "")
    return dict(zip(WORDS, (tags, sentence, *nude)))


def character_text(record: dict) -> dict[str, dict]:
    """What the character gives to a prompt without an outfit (key "") and with each one (key: its id). The words of the build and the base come from the record
    when it holds them, as the copy in a workflow does, and are made from its proportions and base otherwise."""
    words = build_fields(record) if "proportions" in record else {key: record.get(key, "") for key in WORDS}
    face, body = tags_of(record["face"]), [*tags_of(record["body"]), *tags_of(words["build_tags"])]
    face_tags, negative = ", ".join(unique(face)), record["negative"].strip()
    result = {}
    for outfit in [{"id": "", "tags": "", "description": ""}, *record["outfits"]]:
        bare_tags, bare_text = (words["base_tags"], words["base_text"]) if not outfit["id"] else ("", "")
        result[outfit["id"]] = {"tags": ", ".join(unique([*face, *body, *tags_of(bare_tags), *tags_of(outfit["tags"])])), "face_tags": face_tags,
                                "description": sentences(record["description"], words["build_text"], bare_text, outfit["description"]), "negative": negative}
    return result


def saved_character(value) -> dict:
    """The character that the Character node saved in a workflow. A workflow can come from anyone, so whatever is missing or of another type counts as empty."""
    try:
        state = json.loads(value) if isinstance(value, str) else value
    except (ValueError, RecursionError):
        state = None
    state = state if isinstance(state, dict) else {}

    def texts(source: dict, *keys: str) -> dict[str, str]:
        return {key: source[key] if isinstance(source.get(key), str) else "" for key in keys}

    def rows(key: str) -> list[dict]:
        return [row for row in state[key] if isinstance(row, dict)] if isinstance(state.get(key), list) else []

    return {**texts(state, "id", "name", "outfit", "face", "body", "description", "negative", *WORDS),
            "outfits": [outfit for row in rows("outfits") if (outfit := texts(row, "id", "name", "tags", "description"))["id"]],
            "images": [image for row in rows("images") if (image := texts(row, "id", "role", "outfit"))["id"]],
            "loras": [row for row in rows("loras") if isinstance(row.get("name"), str)]}


def snapshot_of(item: dict, outfit: str) -> dict:
    """What the Character node saves in a workflow for a character of the library (as `characters.item_of` gives it) in an outfit, "" for none. The same as
    `takeCharacter` in web/characterstate.js; the notes and own tags stay out, as a workflow gets shared."""
    images = [{key: image[key] for key in ("id", "role", "outfit", "nsfw_level")} for image in item["images"]]
    return {**{key: item[key] for key in ("id", "name", "revision")}, "outfit": outfit,
            "cover": next(({"id": image["id"], "nsfw_level": image["nsfw_level"]} for image in images if image["id"] == item["cover"]), None),
            **{key: item[key] for key in ("face", "body", "description", "negative")}, **{key: item["words"][key] for key in WORDS},
            "outfits": [{key: worn[key] for key in ("id", "name", "tags", "description")} for worn in item["outfits"]],
            "loras": [{"name": entry["current_name"] or entry["name"], "strength": entry["strength"], "clipStrength": entry["clip_strength"], "active": entry["active"],
                       **({"selection": entry["selection"]} if entry.get("selection") else {})} for entry in item["loras"]],
            "images": images}


def chosen_text(character: dict) -> dict:
    """What the `character` wire carries: the name and the prompt text of a saved character in its chosen outfit, and what Character Image needs to find an image.
    An outfit it does not have counts as none."""
    outfit = next((outfit for outfit in character["outfits"] if outfit["id"] == character["outfit"]), {"id": "", "name": ""})
    return {"name": character["name"], **character_text(character)[outfit["id"]], "id": character["id"], "outfit": outfit["id"], "outfit_name": outfit["name"], "images": character["images"]}


def chosen_image(character: dict, role: str) -> dict | None:
    """The image of a `character` wire for a role: the first one in the chosen outfit, else the first one without an outfit."""
    images = [image for image in character["images"] if image["role"] == role]
    return next((image for outfit in (character["outfit"], "") for image in images if image["outfit"] == outfit), None)
