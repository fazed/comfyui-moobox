"""The prompt text of a character, with each of its outfits. Pure text work, also for use without the manager: standard library imports only."""
from __future__ import annotations

import re

PAIRS = {")": "(", "]": "[", "}": "{"}
WEIGHT = re.compile(r"(?<=[^\s:])\s*:\s*[\d.]+\s*$")
SPACES = re.compile(r"[\s_]+")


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


def sentences(*parts: str) -> str:
    """The parts joined into one text, with a comma after one that does not end a sentence."""
    result = ""
    for part in filter(None, (part.strip() for part in parts)):
        result += ((" " if result[-1] in ".!?,;:" else ", ") if result else "") + part
    return result


def character_text(record: dict) -> dict[str, dict]:
    """What the character gives to a prompt without an outfit (key "") and with each one (key: its id)."""
    face, body = tags_of(record["face"]), tags_of(record["body"])
    face_tags, negative = ", ".join(unique(face)), record["negative"].strip()
    return {outfit["id"]: {"tags": ", ".join(unique([*face, *body, *tags_of(outfit["tags"])])), "face_tags": face_tags,
                           "description": sentences(record["description"], outfit["description"]), "negative": negative}
            for outfit in [{"id": "", "tags": "", "description": ""}, *record["outfits"]]}
