"""Dividing a prompt over the fields of a new character: by the group of each tag in the tag catalog, and by a few words of our own where the catalog has no group
or one that is too wide. A proposal the user corrects; no aiohttp or ComfyUI imports."""
from __future__ import annotations

import re

from . import genmeta
from .charactertext import bare, sentences, split, tag_key, tags_of, unique
from .tagcatalog import slot_label

MAX_WORDS = 6
EXTRA_NETWORK = re.compile(r"<(?:lora|lyco|hypernet):[^>]*>", re.I)
BREAK = re.compile(r"\bBREAK\b")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")
SUBJECT = re.compile(r"(?:a|an|the|she|he|they|it|her|his|their|this|there)\s", re.I)

# About this picture and not about the character: framing, a state of the eyes that is an expression, undressing and what the hands do.
PICTURE = re.compile(r"""(?:(?:upper|lower|full)_body|cowboy_shot|portrait|close-up|.*_focus|.*_out_of_frame|(?:completely_)?nude|heart|anger_vein
    |(?:half-)?closed_eyes?|one_eye_closed|wide-eyed|(?:narrowed|rolling|averting|covered|hidden|crazy|sparkling|unusually_open|opening|closing|squinting)_eyes
    |(?:v-shaped|raised|furrowed|raised_inner)_(?:eyebrows?|brow)|parted_lips|floating_hair|wet_hair|(?:official_)?alternate_.*|blood_.*
    |(?:holding|adjusting|removing|grabbing|lifting|pulling|tying|tucking|covering|putting|taking|opening|touching|biting|playing|brushing|twirling|rubbing|hands?)_.*
    |.*_(?:lift|pull|tug|grab|aside|removed))""", re.X)
# The catalog has one group for ears, horns, tails and build; these belong to the head.
FACE = re.compile(r"""(?:.*_)?(?:hair|eyes|ears?|ear_fluff|horns?|antlers|fangs?|freckles|eyebrows|eyelashes|eyeshadow|eyeliner|mascara|makeup|lipstick|lips|beard|mustache|goatee|stubble|sideburns
    |facial_marks?|forehead_mark|forehead|whisker_markings|facepaint|dot_nose|bangs|ponytail|twintails|braids?|ahoge|sidelocks|hair_bun|double_bun|bob_cut|hime_cut|heterochromia|third_eye|head_wings|antennae)
    |mole|moles|(?:mole|scar|tattoo|mark|tattoo)s?_(?:on|under|above|below|across|over)_(?:\w+_)?(?:face|eyes?|mouth|lips?|cheeks?|nose|chin|forehead)|bags_under_eyes""", re.X)
# The builds are words of prompts that the catalog does not know as tags.
BODY = re.compile(r".*(?:pubic|armpit|chest|arm|leg|navel|body)_hair|(?:.*_)?(?:breasts|skin|tails?|wings|tattoos?|abs|muscular|scars?|thighs|hips|slender|slim|petite|athletic|toned|curvy|voluptuous|chubby|stocky)(?:_(?:build|body|figure))?")
OUTFIT = re.compile(r"""(?:.*_)?(?:dress|shirt|t-shirt|blouse|skirt|miniskirt|jacket|coat|blazer|hoodie|sweater|cardigan|vest|pants|trousers|jeans|shorts|boots|shoes|sneakers|heels|sandals|loafers
    |footwear|socks|thighhighs|kneehighs|stockings|pantyhose|leggings|tights|gloves|gauntlets|hat|cap|beret|hood|helmet|crown|tiara|headband|hairband|hairclip|headwear|uniform|serafuku|gakuran|kimono|yukata|hanfu|robe
    |bikini|swimsuit|leotard|bodysuit|bra|panties|underwear|lingerie|camisole|corset|apron|cape|cloak|shawl|scarf|(?:bow)?tie|necktie|neckerchief|ribbons?|bow|choker|collar|necklace|earrings?|bracelet|jewelry
    |piercings?|belt|strap|garter|glasses|sunglasses|goggles|eyepatch|mask|veil|armor|pauldrons|suit|tuxedo|overalls|pajamas|sleeves|maid|miko|hair_ornament|hair_bobbles|(?:crop|tank|tube|halter)_top)""", re.X)


def place_of(key: str, category: str | None, slot: str | None) -> str | None:
    """The field of a tag: name, face, body or outfit; None for what stays out. `category` and `slot` are what the catalog says, None when it does not know the tag."""
    group = (slot or "").partition(":")[0]
    if category in ("character", "copyright"):
        return "name"
    if category in ("artist", "meta") or group in ("pose", "scenery", "equipment", "creature") or PICTURE.fullmatch(key) or slot == "appearance:demographics":
        return None
    if group == "clothing":
        return "outfit"
    if slot in ("appearance:hair", "appearance:eyes"):
        return "face"
    if BODY.fullmatch(key):
        return "body"
    if FACE.fullmatch(key):
        return "face"
    if group == "appearance":
        return "body"
    return "outfit" if OUTFIT.fullmatch(key) else None


def is_prose(sentence: str) -> bool:
    """A sentence rather than tags that happen to end in a full stop: it starts with its subject or its parts are long."""
    parts = split(sentence)
    return sentence.rstrip()[-1:] in tuple(".!?") and len(sentence.split()) > 2 and bool(SUBJECT.match(sentence) or len(sentence.split()) > 3 * len(parts))


def read(text: str) -> tuple[list[str], list[str]]:
    """(tags as written, sentences) of a prompt; `<lora:...>` is dropped. A long part is among the tags until the catalog was asked for its name."""
    tags, prose = [], []
    for line in BREAK.sub("\n", EXTRA_NETWORK.sub(",", text)).splitlines():
        for sentence in SENTENCE_END.split(line):
            if is_prose(sentence):
                prose.append(sentence.strip())
            else:
                # The full stop after a list of tags is no part of the last one.
                tags += tags_of(re.sub(r"(?<=\w)\.\s*$", "", sentence))
    return unique(tags), prose


def from_image(path: str) -> tuple[str, str, list[dict]]:
    """(prompt, negative prompt, LoRAs as a recipe holds them) in the metadata of an image; all empty without a prompt."""
    try:
        sources = genmeta.collect(genmeta.read_image(path))["sources"]
    except Exception:
        # The metadata can have any shape: what cannot be read is no prompt.
        return "", "", []
    used = [sources[name] for name in genmeta.SOURCE_ORDER if name in sources]

    def text(key: str) -> str:
        return next((value for source in used if isinstance(value := source["gen"].get(key), str) and value.strip()), "")
    if not text("prompt"):
        return "", "", []
    loras = next((source["loras"] for source in used if source["loras"]), [])
    return text("prompt"), text("negative_prompt"), [{"file_name": known(lora["name"]), "modelName": known(lora["model_name"]), "hash": lora["hash"], "modelVersionId": lora["version_id"],
                                                      "strength": 1.0 if lora["strength"] is None else lora["strength"], "exclude": False} for lora in loras]


def known(value) -> str:
    return value if isinstance(value, str) else ""


def divide(tags: list[str], prose: list[str], known: dict[str, tuple[str, str | None]]) -> dict:
    """The text fields of a draft. `known` maps a tag key to its category and slot in the catalog."""
    fields: dict[str, list[str]] = {"name": [], "face": [], "body": [], "outfit": []}
    left_out, long_parts = [], []
    for tag in tags:
        key = tag_key(tag)
        words = bare(tag).split()
        if key not in known and (len(words) > MAX_WORDS or len(words) > 2 and words[-1][-1] in ".!?"):
            long_parts.append(tag)
            continue
        category, slot = known.get(key, (None, None))
        place = place_of(key, category, slot)
        if place:
            fields[place].append(tag)
        else:
            left_out.append({"tag": tag, "section_label": slot_label(slot) or (category.capitalize() if category in ("artist", "meta") else "")})
    return {"face": ", ".join(fields["name"] + fields["face"]), "body": ", ".join(fields["body"]), "outfit": ", ".join(fields["outfit"]),
            "description": sentences(*prose, *long_parts), "left_out": left_out}
