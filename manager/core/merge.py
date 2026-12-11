"""The sidecar merge. Pure functions; no ComfyUI imports."""
from __future__ import annotations

import os
from typing import Any

LICENCE_KEYS = ("allowNoCredit", "allowCommercialUse", "allowDerivatives", "allowDifferentLicense")
MODEL_KEYS = ("description", "tags", "nsfw", *LICENCE_KEYS)


def _words(value: Any) -> list[str]:
    return [word for word in value if isinstance(word, str)] if isinstance(value, list) else []


def merge_words(stored: list[str], fetched: list[str], same_version: bool) -> list[str]:
    if not same_version:
        return list(fetched)
    known = {word.strip().casefold() for word in stored}
    return [*stored, *[word for word in fetched if word.strip().casefold() not in known]]


def new_sidecar_defaults(path: str, size: int, modified: float, sub_type: str | None, preview: str) -> dict:
    name = os.path.basename(path)
    base = {"file_name": os.path.splitext(name)[0], "file_path": name, "size": size, "modified": modified, "notes": "", "usage_tips": "{}", "favorite": False, "exclude": False,
            "skip_metadata_refresh": False, "preview_url": os.path.basename(preview), "preview_nsfw_level": 0}
    if sub_type:
        base["sub_type"] = sub_type
    return base


def _unedited(stored: Any, previous: Any) -> bool:
    """A stored value the user did not change: empty, or the value Civitai gave on the previous fetch."""
    return not stored or stored == previous


def merge_record(data: dict, version: dict, model: dict | None, *, source: str, deleted: bool | None, now: float, sha: str | None = None,
                 preview: tuple[str, int] | None = None, defaults: dict | None = None, keep_edited: bool = False) -> dict:
    """The new sidecar object after a fetch or relink: `version` is the version record, `model` the optional model record; `deleted` None keeps the stored flag.
    `keep_edited` keeps a model name and base model that differ from what Civitai gave on the previous fetch (edited by hand)."""
    new = {**(defaults or {}), **data} if not data and defaults else dict(data)
    old = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
    previous_name = old["model"].get("name") if isinstance(old.get("model"), dict) else None
    civitai = dict(old)
    for key, value in version.items():
        if key in ("trainedWords", "model", "creator"):
            continue
        civitai[key] = value
    if "trainedWords" in version:
        same = old.get("id") in (None, version.get("id"))
        civitai["trainedWords"] = merge_words(_words(old.get("trainedWords")), _words(version.get("trainedWords")), same)
    stored_model = dict(old.get("model")) if isinstance(old.get("model"), dict) else {}
    if isinstance(version.get("model"), dict):
        stored_model.update(version["model"])
    if model:
        for key in MODEL_KEYS:
            if key in model:
                stored_model[key] = model[key]
    if stored_model or "model" in old or isinstance(version.get("model"), dict):
        civitai["model"] = stored_model
    creator = model.get("creator") if model else None
    if isinstance(creator, dict) and creator.get("username"):
        civitai["creator"] = {"username": creator["username"], "image": creator.get("image")}
    elif isinstance(version.get("creator"), dict) and "creator" not in civitai:
        civitai["creator"] = version["creator"]
    new["civitai"] = civitai
    name = (version.get("model") or {}).get("name") if isinstance(version.get("model"), dict) else None
    if isinstance(name, str) and name.strip() and (not keep_edited or _unedited(data.get("model_name"), previous_name)):
        new["model_name"] = name
    if isinstance(version.get("baseModel"), str) and version["baseModel"].strip() and (not keep_edited or _unedited(data.get("base_model"), old.get("baseModel"))):
        new["base_model"] = version["baseModel"]
    if model:
        if isinstance(model.get("description"), str) and model["description"] and not new.get("modelDescription"):
            new["modelDescription"] = model["description"]
        if isinstance(model.get("tags"), list) and not (isinstance(new.get("tags"), list) and new["tags"]):
            new["tags"] = _words(model["tags"])
    new["from_civitai"] = True
    new["civitai_deleted"] = bool(data.get("civitai_deleted")) if deleted is None else deleted
    new["metadata_source"] = source
    new["last_checked_at"] = now
    if sha:
        new["sha256"], new["hash_status"] = sha, "completed"
    if preview:
        new["preview_url"], new["preview_nsfw_level"] = os.path.basename(preview[0]), preview[1]
    return new


def fill_rating(data: dict, version: dict) -> dict:
    """Only civitai.nsfwLevel and civitai.model.nsfw change, to the values of `version` when it has them."""
    new = dict(data)
    civitai = dict(new["civitai"]) if isinstance(new.get("civitai"), dict) else {}
    if "nsfwLevel" in version:
        civitai["nsfwLevel"] = version["nsfwLevel"]
    flag = version["model"].get("nsfw") if isinstance(version.get("model"), dict) else None
    if isinstance(flag, bool):
        civitai["model"] = {**(civitai["model"] if isinstance(civitai.get("model"), dict) else {}), "nsfw": flag}
    new["civitai"] = civitai
    return new


def mark_miss(data: dict, now: float) -> dict:
    """The sidecar of a model nobody knows: only the check time and the Civitai flags change."""
    new = dict(data)
    new["last_checked_at"] = now
    civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
    if civitai.get("id") is not None:
        new["civitai_deleted"] = True
    else:
        new["from_civitai"], new["civitai_deleted"] = False, False
    return new


def fill_licence(data: dict, model: dict) -> dict:
    """Only the four licence keys of civitai.model change."""
    new = dict(data)
    civitai = dict(new["civitai"]) if isinstance(new.get("civitai"), dict) else {}
    stored = dict(civitai["model"]) if isinstance(civitai.get("model"), dict) else {}
    for key in LICENCE_KEYS:
        if key in model:
            stored[key] = model[key]
    civitai["model"] = stored
    new["civitai"] = civitai
    return new
