"""The build and the base of a character: the measures of the neutral figure, the words each step gives to a prompt, the presets, and what the body shows
without an outfit. Pure data and text work, also for use without the manager: standard library imports only."""
from __future__ import annotations

import re

FIGURES = ("female", "male")
# How the body shows without an outfit: nude, or one of the grey base layers.
BASES = {"nude": "Nude", "tshirt_leggings": "Grey t-shirt and leggings", "tshirt_shorts": "Grey t-shirt and shorts", "bodysuit": "Grey bodysuit"}
NUDE = ("nude", "The character is nude.")
# What a grey base layer is in tags and in a sentence, for the pictures the Studio draws of it. It never goes into the prompt of a workflow.
LAYERS = {"tshirt_leggings": ("grey t-shirt, grey leggings, barefoot", "a plain grey t-shirt and plain grey leggings, with bare feet"),
          "tshirt_shorts": ("grey t-shirt, grey shorts, barefoot", "a plain grey t-shirt and plain grey shorts, with bare feet"),
          "bodysuit": ("grey bodysuit, barefoot", "a plain grey close-fitting bodysuit, with bare feet")}
MAX_PARTS = 40
MAX_PART = 60
COLOUR = re.compile(r"#[0-9a-f]{6}")

# A step is (id, label, amount, tags, phrase). The amount places it for the figure: -1 to 1 with 0 for average, and the number of head lengths for the height.
# The tags go into a prompt of tags and the phrase into one of sentences; `{figure}` stands for female or male. A step without tags adds nothing.
SCALE = {
    "waist": [("narrow", "Narrow", -1.0, "narrow waist", "a narrow waist"), ("average", "Average", 0.0, "", ""), ("wide", "Wide", 1.0, "wide waist", "a wide waist")],
    "glutes": [("flat", "Flat", -1.0, "flat ass", "flat buttocks"), ("average", "Average", 0.0, "", ""), ("large", "Large", 0.6, "large ass", "large buttocks"),
               ("very_large", "Very large", 1.0, "huge ass", "very large buttocks")],
    "hips": [("narrow", "Narrow", -1.0, "narrow hips", "narrow hips"), ("average", "Average", 0.0, "", ""), ("wide", "Wide", 0.6, "wide hips", "wide hips"),
             ("very_wide", "Very wide", 1.0, "wide hips, thick thighs", "very wide hips and thick thighs")],
    "shoulders": [("narrow", "Narrow", -1.0, "narrow shoulders", "narrow shoulders"), ("average", "Average", 0.0, "", ""), ("broad", "Broad", 1.0, "broad shoulders", "broad shoulders")],
    "legs": [("short", "Short", -1.0, "short legs", "short legs"), ("average", "Average", 0.0, "", ""), ("long", "Long", 1.0, "long legs", "long legs")],
    # A short figure gets no word: the figure shows it, and the words for it pull a model towards a younger body.
    "height": [("6", "6 heads", 6.0, "", ""), ("6.5", "6.5 heads", 6.5, "", ""), ("7", "7 heads", 7.0, "", ""), ("7.5", "7.5 heads", 7.5, "", ""),
               ("8", "8 heads", 8.0, "tall {figure}", "a tall build"), ("8.5", "8.5 heads", 8.5, "tall {figure}", "a tall build"), ("9", "9 heads", 9.0, "tall {figure}", "a very tall build")],
    "arms": [("thin", "Thin", -1.0, "thin arms", "thin arms"), ("average", "Average", 0.0, "", ""), ("thick", "Thick", 1.0, "thick arms", "thick arms")],
    "muscle": [("average", "Average", 0.0, "", ""), ("toned", "Toned", 0.35, "toned", "a toned body"), ("muscular", "Muscular", 0.7, "muscular {figure}", "a muscular body"),
               ("very_muscular", "Very muscular", 1.0, "muscular {figure}, abs, biceps", "a very muscular body")],
    "fat": [("lean", "Lean", -1.0, "skinny", "a lean body"), ("average", "Average", 0.0, "", ""), ("soft", "Soft", 0.5, "plump", "a soft, plump body"), ("heavy", "Heavy", 1.0, "fat", "a heavy body")],
}
BUST = [("aa", "AA", -1.0, "flat chest", "a flat chest"), ("a", "A", -0.7, "small breasts", "small breasts"), ("b", "B", -0.35, "small breasts", "small breasts"),
        ("c", "C", 0.0, "", ""), ("d", "D", 0.3, "large breasts", "large breasts"), ("e", "E", 0.5, "large breasts", "large breasts"),
        ("f", "F", 0.7, "huge breasts", "very large breasts"), ("g", "G", 0.85, "huge breasts", "very large breasts"), ("h", "H", 1.0, "gigantic breasts", "enormous breasts")]
# Words for wide hips draw a woman: for a man the figure shows the hips and the prompt says nothing.
HIPS_MALE = [("narrow", "Narrow", -1.0, "", ""), ("average", "Average", 0.0, "", ""), ("wide", "Wide", 0.6, "", ""), ("very_wide", "Very wide", 1.0, "", "")]
CHEST = [("narrow", "Narrow", -1.0, "narrow chest", "a narrow chest"), ("average", "Average", 0.0, "", ""), ("broad", "Broad", 0.5, "pectorals", "a broad chest"),
         ("very_broad", "Very broad", 1.0, "large pectorals", "a very broad chest")]
LABELS = {"chest": {"female": "Bust", "male": "Chest"}, "waist": "Waistline", "glutes": "Glutes", "hips": "Hips", "shoulders": "Shoulders", "legs": "Legs", "height": "Height",
          "arms": "Arms", "muscle": "Muscle", "fat": "Body fat"}
AVERAGE = {"chest": {"female": "c", "male": "average"}, "height": "7.5"}
# The measures per figure: what matters most first, then the rest, then the ones under More.
GROUPS = {"female": (("chest", "waist", "glutes"), ("hips", "shoulders", "legs", "height"), ("arms", "muscle", "fat")),
          "male": (("shoulders", "chest", "arms"), ("waist", "glutes", "legs", "height"), ("muscle", "fat", "hips"))}
PRESETS = {
    "slim": ("Slim", {"female": {"chest": "b", "waist": "narrow", "hips": "narrow", "arms": "thin", "fat": "lean"},
                      "male": {"chest": "narrow", "waist": "narrow", "shoulders": "narrow", "arms": "thin", "fat": "lean"}}),
    "athletic": ("Athletic", {"female": {"waist": "narrow", "legs": "long", "muscle": "toned"}, "male": {"shoulders": "broad", "chest": "broad", "waist": "narrow", "muscle": "toned"}}),
    "curvy": ("Curvy", {"female": {"chest": "e", "waist": "narrow", "hips": "wide", "glutes": "large"}, "male": {"hips": "wide", "glutes": "large", "fat": "soft"}}),
    "heavy": ("Heavy", {"female": {"chest": "e", "waist": "wide", "hips": "wide", "glutes": "large", "arms": "thick", "fat": "heavy"},
                        "male": {"chest": "broad", "waist": "wide", "arms": "thick", "fat": "heavy"}}),
    "broad": ("Broad", {"female": {"shoulders": "broad", "arms": "thick", "muscle": "muscular"}, "male": {"shoulders": "broad", "chest": "very_broad", "arms": "thick", "muscle": "muscular"}}),
}
# Words about the same measure that are no step of it.
ALSO = {"chest": ("medium breasts",), "muscle": ("muscular", "toned female", "toned male", "abs"), "fat": ("chubby", "slim", "slender", "obese"),
        "height": ("tall", "short", "petite")}
# Words that say a character is no adult. A nude base is refused for a character whose texts hold one.
MINOR = re.compile(r"(?<![a-z])(?:loli(?:con)?|shota(?:con)?|child(?:ren)?|kids?|toddler|infant|preteen|underage|teen(?:s|age|aged|ager)?|schoolgirl|schoolboy|aged down|"
                   r"(?:little|young) (?:girl|boy)|kindergarten|elementary school|randoseru)(?![a-z])")
AGE = re.compile(r"(?<![\d.])(\d{1,2})[\s-]*(?:years?[\s-]*old|yo\b|y/o)|\bage[ds]?:?\s*(\d{1,2})(?![\d.])")


def steps_of(measure: str, figure: str) -> list[tuple]:
    if measure == "chest":
        return BUST if figure == "female" else CHEST
    return HIPS_MALE if measure == "hips" and figure == "male" else SCALE[measure]


def per_figure(table: dict, measure: str, figure: str, default=None):
    value = table.get(measure, default)
    return value[figure] if isinstance(value, dict) else value


def key_of(tag: str) -> str:
    return "_".join(tag.casefold().split())


def words_of(tags: str, figure: str) -> list[str]:
    return [tag.strip().replace("{figure}", figure) for tag in tags.split(",") if tag.strip()]


def claims(measure: str) -> set[str]:
    """The keys of every tag that speaks about a measure, for either figure."""
    return {key_of(word) for figure in FIGURES for step in steps_of(measure, figure) for word in words_of(step[3], figure)} | {key_of(word) for word in ALSO.get(measure, ())}


MEASURES = ("chest", *SCALE)
CLAIMS = {measure: claims(measure) for measure in MEASURES}


def catalog() -> dict:
    """What the page needs to show the measures: per figure the groups and each measure with its steps, the presets and the bases."""
    return {"figures": {figure: {"groups": [list(group) for group in GROUPS[figure]],
                                 "measures": {measure: {"label": per_figure(LABELS, measure, figure), "average": per_figure(AVERAGE, measure, figure, "average"),
                                                        "steps": [{"id": step_id, "label": label, "amount": amount, "tags": ", ".join(words_of(tags, figure))}
                                                                  for step_id, label, amount, tags, _ in steps_of(measure, figure)]} for measure in MEASURES}}
                        for figure in FIGURES},
            "presets": [{"id": preset, "label": label, "measures": measures} for preset, (label, measures) in PRESETS.items()],
            "bases": [{"id": base, "label": label} for base, label in BASES.items()]}


def proportions_of(value, strict: bool = True) -> dict:
    """The stored form of sent proportions: the figure and the step of each measure that is not average. With `strict` off, as for the copy in a workflow, what is
    not known counts as not set; otherwise it raises ValueError."""
    blank = {"figure": "", "measures": {}}
    if not isinstance(value, dict) or not isinstance(value.get("measures", {}), dict) or value.get("figure", "") not in ("", *FIGURES):
        if strict:
            raise ValueError("proportions must hold a figure (female or male) and its measures.")
        return blank
    figure = value.get("figure", "")
    if not figure:
        return blank
    measures = {}
    for measure, step_id in value.get("measures", {}).items():
        known = measure in MEASURES and any(step[0] == step_id for step in steps_of(measure, figure))
        if not known and strict:
            raise ValueError(f"proportions names a measure or step that does not exist: {measure}.")
        if known and step_id != per_figure(AVERAGE, measure, figure, "average"):
            measures[measure] = step_id
    return {"figure": figure, "measures": {measure: measures[measure] for measure in MEASURES if measure in measures}}


def build_words(proportions: dict, taken: set[str]) -> tuple[str, str]:
    """(tags, sentence) of the measures that are not average, in the order of the figure's list. A measure the character's own body tags speak about, whose keys
    are in `taken`, is left to those tags."""
    figure = proportions["figure"]
    tags, phrases = [], []
    for measure in (measure for group in GROUPS.get(figure, ()) for measure in group):
        step = next((step for step in steps_of(measure, figure) if step[0] == proportions["measures"].get(measure)), None)
        if step and step[3] and not CLAIMS[measure] & taken:
            tags += words_of(step[3], figure)
            phrases.append(step[4])
    sentence = f"The body has {', '.join(phrases[:-1])}{' and ' if len(phrases) > 1 else ''}{phrases[-1]}." if phrases else ""
    return ", ".join(dict.fromkeys(tags)), sentence


def base_of(value) -> str:
    if value not in ("", *BASES):
        raise ValueError(f"base must be one of {', '.join(BASES)}, or empty.")
    return value


def palette_of(value) -> dict[str, str]:
    """Colours by part, such as hair or scarf: six hex digits each, in lower case."""
    if not isinstance(value, dict) or len(value) > MAX_PARTS:
        raise ValueError(f"palette must name at most {MAX_PARTS} parts with a colour each.")
    result = {}
    for part, colour in value.items():
        colour = colour.casefold() if isinstance(colour, str) else ""
        if not part.strip() or len(part) > MAX_PART or not COLOUR.fullmatch(colour):
            raise ValueError("A colour of the palette needs a part name and a colour such as #a1b2c3.")
        result[part.strip()] = colour
    return result


def minor_words(*texts: str) -> list[str]:
    """The words in the texts that say the character is no adult, and ages under 18."""
    found = []
    for text in texts:
        plain = re.sub(r"[_\s]+", " ", text.casefold())
        found += [match[0] for match in MINOR.finditer(plain)]
        found += [match[0].strip() for match in AGE.finditer(plain) if int(match[1] or match[2]) < 18]
    return list(dict.fromkeys(found))
