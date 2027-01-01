"""Settings of MooBox LM: keys, defaults, validation and the JSON file store. No ComfyUI imports."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import sys
import tempfile
from typing import Any
from urllib.parse import urlsplit

SECRET_KEYS = ("civitai_api_key", "huggingface_api_key", "llm_api_key", "proxy_password", "mcp_token_hash")
# Written by the server's own code only (`store`); a request that names one is refused.
INTERNAL_KEYS = ("mcp_token_hash",)
DELETE_MARKER = "__DELETE__"
# A client that only echoes a masked value must not overwrite the stored secret.
MASK = "••••••"
OTHER_SUB_TYPES = ("vae", "upscaler", "text_encoder", "clip_vision", "controlnet")
EXTRA_FOLDER_KEYS = ("loras", "checkpoints", "unet", "embeddings", *OTHER_SUB_TYPES)
ARIA2_NAMES =("aria2c", "aria2c.exe")
SHA256 = re.compile(r"[0-9a-f]{64}")


class SettingsError(ValueError):
    pass


def _int_range(low: int, high: int):
    def check(key: str, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or not low <= value <= high:
            raise SettingsError(f"{key} must be a whole number from {low} to {high}.")
        return int(value)
    return check


def _choice(*options: str):
    def check(key: str, value: Any) -> Any:
        if value not in options:
            raise SettingsError(f"{key} must be one of: {', '.join(options)}.")
        return value
    return check


def _bool(key: str, value: Any) -> Any:
    if not isinstance(value, bool):
        raise SettingsError(f"{key} must be true or false.")
    return value


def _text(key: str, value: Any) -> Any:
    if not isinstance(value, str):
        raise SettingsError(f"{key} must be text.")
    return value.strip()


def _list(key: str, value: Any) -> Any:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SettingsError(f"{key} must be a list of text values.")
    return [item.strip() for item in value if item.strip()]


def _sub_types(key: str, value: Any) -> Any:
    value = _list(key, value)
    unknown = [item for item in value if item not in OTHER_SUB_TYPES]
    if unknown:
        raise SettingsError(f"{key} has unknown entries: {', '.join(unknown)}.")
    return value


def _map(key: str, value: Any) -> Any:
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise SettingsError(f"{key} must map text to text.")
    return {k.strip(): v.strip() for k, v in value.items() if k.strip() and v.strip()}


def _object(fields: dict[str, Any]):
    """An object setting with fixed entries; each entry has its own validator."""
    def check(key: str, value: Any) -> Any:
        if not isinstance(value, dict):
            raise SettingsError(f"{key} must be an object.")
        unknown = [name for name in value if name not in fields]
        if unknown:
            raise SettingsError(f"{key} has unknown entries: {', '.join(unknown)}.")
        return {name: fields[name](f"{key}.{name}", item) for name, item in value.items()}
    return check


def _port(key: str, value: Any) -> Any:
    value = _text(key, value if isinstance(value, str) else str(value))
    if value and not (value.isdigit() and 1 <= int(value) <= 65535):
        raise SettingsError(f"{key} must be a port from 1 to 65535.")
    return value


def _url(key: str, value: Any) -> Any:
    value = _text(key, value)
    if value and not (value.lower().startswith(("http://", "https://")) and " " not in value):
        raise SettingsError(f"{key} must be an http or https address.")
    return value


def _archive_url(key: str, value: Any) -> Any:
    """The address of the metadata archive download: http(s), a host, no credentials, at most 2000 characters."""
    value = _url(key, value)
    if len(value) > 2000:
        raise SettingsError(f"{key} must be at most 2000 characters.")
    if value:
        try:
            parts = urlsplit(value)
        except ValueError:
            raise SettingsError(f"{key} must be an http or https address.") from None
        if not parts.hostname or "@" in parts.netloc:
            raise SettingsError(f"{key} must be an http or https address with a host and without a user name or password.")
    return value


def is_aria2c(path: str) -> bool:
    """An absolute path to an existing regular file named aria2c or aria2c.exe (any case on Windows)."""
    name = os.path.basename(path)
    return os.path.isabs(path) and os.path.isfile(path) and (name.lower() if sys.platform == "win32" else name) in ARIA2_NAMES


def _aria2c_path(key: str, value: Any) -> Any:
    value = _text(key, value)
    if value and not is_aria2c(value):
        raise SettingsError(f"{key} must be the absolute path of an aria2c executable, or empty to use aria2c from the PATH.")
    return value


def _sha256(key: str, value: Any) -> Any:
    value = _text(key, value)
    if value and not SHA256.fullmatch(value):
        raise SettingsError(f"{key} must be a SHA-256 in hex, or empty.")
    return value


def _lower_list(key: str, value: Any) -> Any:
    return [item.lower() for item in _list(key, value)]


def _texts(*names: str) -> Any:
    return _object({name: _text for name in names})


# key -> (default, validator)
SCHEMA: dict[str, tuple[Any, Any]] = {
    "civitai_api_key": ("", _text),
    "huggingface_api_key": ("", _text),
    "civitai_host": ("civitai.com", _choice("civitai.com", "civitai.red")),
    "use_portable_settings": (False, _bool),
    "download_queue_max_concurrent": (2, _int_range(1, 5)),
    "skip_previously_downloaded_model_versions": (False, _bool),
    "download_backend": ("python", _choice("python", "aria2")),
    "aria2c_path": ("", _aria2c_path),
    "download_skip_base_models": ([], _list),
    "unknown_base_model_routing": ("diffusion_model", _choice("diffusion_model", "checkpoint")),
    "llm_provider": ("openai", _choice("openai", "ollama", "deepseek", "groq", "openrouter", "google", "opencode-go", "custom")),
    "llm_api_base": ("", _url),
    "llm_api_key": ("", _text),
    "llm_model": ("", _text),
    "proxy_enabled": (False, _bool),
    "proxy_type": ("http", _choice("http", "https", "socks4", "socks5")),
    "proxy_host": ("", _text),
    "proxy_port": ("", _port),
    "proxy_username": ("", _text),
    "proxy_password": ("", _text),
    "blur_mature_content": (True, _bool),
    "show_only_sfw": (False, _bool),
    "lora_syntax_format": ("legacy", _choice("legacy", "full")),
    "include_trigger_words": (False, _bool),
    "send_to_workflow_exclusions": ({"node_classes": [], "title_patterns": []}, _object({"node_classes": _list, "title_patterns": _list})),
    "default_lora_root": ("", _text),
    "default_checkpoint_root": ("", _text),
    "default_unet_root": ("", _text),
    "default_embedding_root": ("", _text),
    "enable_other_models": (False, _bool),
    "enabled_other_sub_types": (["vae", "upscaler", "text_encoder"], _sub_types),
    "default_other_roots": ({}, _texts(*OTHER_SUB_TYPES)),
    "enable_workflows": (False, _bool),
    "workflow_path": ("", _text),
    "enable_wildcards": (False, _bool),
    "wildcard_path": ("", _text),
    "recipes_path": ("", _text),
    "characters_path": ("", _text),
    "trash_retention_days": (0, _int_range(0, 3650)),
    "extra_folder_paths": ({name: [] for name in EXTRA_FOLDER_KEYS}, _object({name: _list for name in EXTRA_FOLDER_KEYS})),
    "version_grouping": ("same_base", _choice("same_base", "any")),
    "hide_early_access_updates": (False, _bool),
    "hide_paid_updates": (False, _bool),
    "price_tracking_enabled": (False, _bool),
    "price_check_ttl_hours": (24, _int_range(1, 8760)),
    "download_path_templates": ({"lora": "{base_model}/{first_tag}", "checkpoint": "{base_model}/{first_tag}", "embedding": "{base_model}/{first_tag}", "workflow": ""}, _texts("lora", "checkpoint", "embedding", "workflow")),
    "download_filename_templates": ({"lora": "", "checkpoint": "", "embedding": ""}, _texts("lora", "checkpoint", "embedding")),
    "base_model_path_mappings": ({}, _map),
    "unsorted_fallback_enabled": (False, _bool),
    "unsorted_fallback_folder": ("unsorted", _text),
    "priority_tags": ({"lora": "character(characters|person), style, concept, clothing, pose(poses), background, tool, asset(assets), vehicle, building(buildings), object(objects), action, animal", "checkpoint": "", "embedding": ""}, _texts("lora", "checkpoint", "embedding")),
    "auto_organize_exclusions": ([], _list),
    "example_images_path": ("", _text),
    "auto_download_example_images": (False, _bool),
    "optimize_example_images": (True, _bool),
    "example_images_open_mode": ("system", _choice("system", "clipboard", "uri_template")),
    "example_images_local_root": ("", _text),
    "example_images_open_uri_template": ("", _text),
    "enable_civarchive_api": (True, _bool),
    "enable_openmodeldb_api": (True, _bool),
    "enable_metadata_archive_db": (False, _bool),
    "metadata_provider_order": ("civitai_archive_sqlite", _choice("civitai_archive_sqlite", "civitai_sqlite_archive")),
    "metadata_archive_url": ("", _archive_url),
    "metadata_refresh_skip_paths": ([], _list),
    "backup_auto_enabled": (True, _bool),
    "backup_retention_count": (5, _int_range(1, 365)),
    "operation_log_max_entries": (500, _int_range(0, 10000)),
    "bulk_fetch_prompt_pending": (False, _bool),
    "allowed_hosts": ([], _lower_list),
    "update_channel": ("stable", _choice("stable", "nightly")),
    "model_name_display": ("model_name", _choice("model_name", "file_name")),
    "sidecar_storage_mode": ("alongside", _choice("alongside", "centralized")),
    "sidecar_storage_path": ("", _text),
    "mcp_enabled": (False, _bool),
    "mcp_canvas": (False, _bool),
    "mcp_token_hash": ("", _sha256),
}

DELETABLE = ("proxy_username", "proxy_password")


def defaults() -> dict[str, Any]:
    return {key: copy.deepcopy(default) for key, (default, _) in SCHEMA.items()}


def validate_patch(patch: Any, internal: bool = False) -> dict[str, Any]:
    """Return the cleaned patch, or raise SettingsError naming the first problem. Nothing is applied here. `internal`: the values come from the
    server itself or from a backup, which may hold INTERNAL_KEYS."""
    if not isinstance(patch, dict):
        raise SettingsError("Send an object of settings.")
    cleaned: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in SCHEMA:
            raise SettingsError(f"Unknown setting: {key}.")
        if key in INTERNAL_KEYS and not internal:
            raise SettingsError(f"{key} cannot be set here.")
        if key in DELETABLE and value == DELETE_MARKER:
            cleaned[key] = SCHEMA[key][0]
        elif key in SECRET_KEYS and value == MASK:
            continue
        else:
            cleaned[key] = SCHEMA[key][1](key, value)
    return cleaned


def public_view(settings: dict[str, Any]) -> dict[str, Any]:
    """Settings for GET: secrets only as `<key>_set` flags."""
    view = copy.deepcopy(settings)
    for key in SECRET_KEYS:
        view[f"{key}_set"] = bool(view.pop(key, ""))
    return view


class SettingsStore:
    """The changed settings in one JSON file, written atomically. One instance is shared by all requests."""

    def __init__(self, path: str):
        self.path = path
        self._lock = asyncio.Lock()
        self._values: dict[str, Any] | None = None

    def _read(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as file:
                stored = json.load(file)
        except (FileNotFoundError, ValueError):
            return {}
        return {key: value for key, value in stored.items() if key in SCHEMA} if isinstance(stored, dict) else {}

    def _write(self, values: dict[str, Any]) -> None:
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=folder, prefix="settings.", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(values, file, indent=2, ensure_ascii=False)
            os.replace(temp, self.path)
        except BaseException:
            if os.path.exists(temp):
                os.remove(temp)
            raise

    async def get(self) -> dict[str, Any]:
        async with self._lock:
            if self._values is None:
                self._values = await asyncio.to_thread(self._read)
            return {**defaults(), **copy.deepcopy(self._values)}

    def current(self) -> dict[str, Any]:
        """The settings for a caller outside the event loop (the Wildcards node): as last loaded or saved, else read from the file."""
        values = self._values
        return {**defaults(), **copy.deepcopy(values if values is not None else self._read())}

    async def update(self, patch: Any) -> None:
        """Save changes that come from a request."""
        await self._merge(validate_patch(patch))

    async def store(self, values: dict[str, Any]) -> None:
        """Save changes of the server itself, INTERNAL_KEYS included."""
        await self._merge(validate_patch(values, internal=True))

    async def _merge(self, cleaned: dict[str, Any]) -> None:
        async with self._lock:
            if self._values is None:
                self._values = await asyncio.to_thread(self._read)
            merged = {**self._values, **cleaned}
            await asyncio.to_thread(self._write, merged)
            self._values = merged

    async def stored(self) -> dict[str, Any]:
        """The changed settings as saved, without the defaults."""
        async with self._lock:
            if self._values is None:
                self._values = await asyncio.to_thread(self._read)
            return copy.deepcopy(self._values)

    async def replace(self, values: Any) -> None:
        """Make `values` the whole saved settings (a restored backup); keys left out take their defaults."""
        cleaned = validate_patch(values, internal=True)
        async with self._lock:
            await asyncio.to_thread(self._write, cleaned)
            self._values = cleaned
