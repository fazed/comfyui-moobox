"""Other model sources: file listing and download addresses for Hugging Face, ModelScope and OpenModelDB, and the sidecar of a model that came from them.

A platform answers 501 `source_not_supported` until it is named in ENABLED_PLATFORMS. Says when that is allowed: after one real
answer per unverified fact has been recorded in tests/manager/fixtures/secondary/source_api_responses.json (`verified: true`). Hugging Face, ModelScope and OpenModelDB
were checked against live answers on 2026-12-01; ModelScope International (another host) was not and stays off. Enabling a provider is one line here plus that fixture update. No aiohttp or ComfyUI imports; requests go through the transport, limiter and proxy of the Civitai requester.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote, urljoin, urlsplit

from .library import GGUF, MODEL_EXTENSIONS
from .provider import INTERACTIVE, ProviderError, Requester
from .sidecar import DetailError

# THE SWITCH: the platforms whose provider is registered.
ENABLED_PLATFORMS: frozenset[str] = frozenset({"huggingface", "modelscope", "openmodeldb"})

SITES = {
    "huggingface": {"label": "Hugging Face", "host": "huggingface.co", "kind": "repo", "default_revision": "main", "metadata_source": "source:huggingface"},
    "modelscope": {"label": "ModelScope", "host": "modelscope.cn", "kind": "repo", "default_revision": "master", "metadata_source": "source:modelscope", "canonical": "https://modelscope.cn/models/{}"},
    "modelscope-ai": {"label": "ModelScope (International)", "host": "www.modelscope.ai", "kind": "repo", "default_revision": "master", "metadata_source": "source:modelscope-ai", "canonical": "https://www.modelscope.ai/models/{}"},
    "openmodeldb": {"label": "OpenModelDB", "host": "openmodeldb.info", "kind": "id", "default_revision": "", "metadata_source": "openmodeldb", "canonical": "https://openmodeldb.info/models/{}"},
}
REPO = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
MODEL_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
INDEX_URL = "https://openmodeldb.info/api/v1/models.json"
INDEX_LIMIT = 16 * 1024 * 1024
LISTING_SECONDS = 300
INDEX_SECONDS = 86400
LISTING_ENTRIES = 64
MAX_PAGES = 20
MAX_REDIRECTS = 3
REDIRECTS = (301, 302, 303, 307, 308)
NEXT_LINK = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
RATE_T = re.compile(r"t=(\d+)")


def invalid(message: str) -> DetailError:
    return DetailError("invalid_parameter", message, 400)


def weight(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in (*MODEL_EXTENSIONS, GGUF)


def direct(url: str) -> bool:
    """A resource URL a plain GET can fetch: GitHub release assets, Hugging Face resolve links, Oracle object storage."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    host, path = parts.hostname.lower(), parts.path
    if host == "github.com":
        return bool(re.match(r"^/[^/]+/[^/]+/releases/download/", path))
    if host == "huggingface.co":
        return bool(re.match(r"^/[^/]+/[^/]+/resolve/", path))
    return host.endswith(".oraclecloud.com") and path.startswith("/n/") and "/o/" in path


def segments(text: str) -> str:
    return "/".join(quote(part, safe="") for part in text.split("/"))


def valid_revision(value: str) -> str:
    if len(value) > 200 or CONTROL.search(value) or "\\" in value or "?" in value or "#" in value or any(part in ("", ".", "..") for part in value.split("/")):
        raise invalid("The revision is not valid.")
    return value


def valid_filename(value) -> str:
    if not isinstance(value, str) or not value or len(value) > 1000 or CONTROL.search(value) or "\\" in value or any(part in ("", ".", "..") for part in value.split("/")):
        raise invalid("filename must be a path inside the repository.")
    return value


def check(platform, repo, revision=None) -> tuple[dict, str, str]:
    """(site, repo, revision) of a listing or download request; 400, 400 unsupported_source or 501 before any request."""
    if not isinstance(platform, str) or not platform or not isinstance(repo, str) or not repo:
        raise invalid("platform and repo are required.")
    if platform == "tensorart":
        raise DetailError("source_not_supported", "TensorArt downloads are not available yet.", 501)
    site = SITES.get(platform)
    if site is None:
        raise DetailError("unsupported_source", f"Unknown model source: {platform}.", 400)
    if platform not in ENABLED_PLATFORMS:
        raise DetailError("source_not_supported", f"{site['label']} downloads are not available yet.", 501)
    if len(repo) > 96 or not (REPO.match(repo) and all(part not in (".", "..") for part in repo.split("/")) if site["kind"] == "repo" else MODEL_ID.match(repo)):
        raise invalid("repo is not valid for this site.")
    if revision is not None and not isinstance(revision, str):
        raise invalid("revision must be text.")
    return site, repo, valid_revision(revision) if revision else site["default_revision"]


def canonical_url(platform: str, repo: str) -> str:
    return (SITES[platform].get("canonical") or "https://huggingface.co/{}").format(repo)


class Sources:
    def __init__(self, requester: Requester, settings, clock):
        self.requester, self.settings, self.clock = requester, settings, clock
        self.listings: dict[tuple, tuple[float, list[dict]]] = {}
        self.index: tuple[float, dict] | None = None

    # ------------------------------------------------------------------ errors

    @staticmethod
    def rate_error(site: dict, seconds: int) -> DetailError:
        error = DetailError("rate_limited", f"{site['label']} is rate limiting requests. Try again in {seconds} seconds.", 429)
        error.extra = {"retry_after": seconds, "retryAfter": seconds}
        error.headers = {"Retry-After": str(seconds)}
        return error

    def failure(self, problem: ProviderError, site: dict, platform: str, token: bool, listing: bool = False) -> DetailError:
        if problem.kind == "rate_limited":
            return self.rate_error(site, problem.retry_after or 1)
        if problem.kind == "unauthorized":
            if platform == "huggingface":
                text = "The Hugging Face access token has no access to this repository; accept its terms on the repository page." if token else \
                    "This Hugging Face repository is gated or private; set a Hugging Face access token in Settings."
                if listing and not token:
                    text += " Or the repository does not exist."
                return DetailError("source_unauthorized", text, 401)
            return DetailError("source_unauthorized", f"This {site['label'].split(' (')[0]} repository is private or gated; MooBox LM cannot sign in to ModelScope.", 401)
        if problem.kind == "unavailable":
            return DetailError("source_unavailable", f"{site['label']} did not answer.", 503)
        return DetailError("source_error", f"{site['label']} answered something unexpected.", 502)

    # ------------------------------------------------------------------ A1

    async def listing(self, platform: str, repo: str, revision: str | None) -> list[dict]:
        """The weight files of a repository, largest first; the entries also carry the site's SHA-256 when it has one."""
        site, repo, revision = check(platform, repo, revision)
        token = bool(await self.token(platform))
        key = (platform, repo, revision, token)
        found = self.listings.get(key)
        if found and self.clock() - found[0] < LISTING_SECONDS:
            return found[1]
        if platform == "openmodeldb":
            files = await self.openmodeldb_files(site, repo)
        else:
            files = await (self.hf_files if platform == "huggingface" else self.ms_files)(site, platform, repo, revision, token)
        files.sort(key=lambda item: (-item["size"], item["filename"]))
        if len(self.listings) >= LISTING_ENTRIES:
            self.listings.pop(min(self.listings, key=lambda name: self.listings[name][0]))
        self.listings[key] = (self.clock(), files)
        return files

    async def token(self, platform: str) -> str:
        return ((await self.settings()).get("huggingface_api_key") or "") if platform == "huggingface" else ""

    async def get(self, site: dict, platform: str, url: str, token: str, priority: int = INTERACTIVE, max_bytes=None):
        """One request of a listing; a failure becomes the error answer of A1. Redirects are followed up to three times, to https and the same host only,
        so nothing sent with the request (the token) reaches another host."""
        host = urlsplit(url).hostname
        for hop in range(MAX_REDIRECTS + 1):
            try:
                status, response = await self.requester.send(site["host"] if host == site["host"] else host, "GET", url, key=token if host == "huggingface.co" else "",
                                                             priority=priority, expect_json=False, max_bytes=max_bytes)
            except ProviderError as problem:
                raise self.failure(problem, site, platform, bool(token), listing=True) from None
            if status not in REDIRECTS:
                return status, response
            target = urljoin(url, response.headers.get("location", ""))
            if hop == MAX_REDIRECTS or urlsplit(target).scheme != "https" or urlsplit(target).hostname != host:
                raise DetailError("source_error", "The site redirected the request somewhere it will not follow.", 502)
            url = target

    @staticmethod
    def body_of(response) -> object:
        try:
            return json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise DetailError("source_error", "The site did not answer JSON.", 502) from None

    async def hf_files(self, site, platform, repo, revision, token: bool) -> list[dict]:
        url = f"https://huggingface.co/api/models/{repo}/tree/{segments(revision)}?recursive=true&limit=1000"
        secret = await self.token(platform)
        files = []
        for _ in range(MAX_PAGES):
            status, response = await self.get(site, platform, url, secret)
            if status == 404:
                raise DetailError("source_not_found", f"Repository not found: {repo}", 404)
            entries = self.body_of(response)
            if not isinstance(entries, list):
                raise DetailError("source_error", "Hugging Face answered something unexpected.", 502)
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("type") != "file" or not isinstance(entry.get("path"), str) or not weight(entry["path"]):
                    continue
                lfs = entry.get("lfs") if isinstance(entry.get("lfs"), dict) else None
                size = lfs.get("size") if lfs and isinstance(lfs.get("size"), int) else entry.get("size")
                if isinstance(size, int) and not isinstance(size, bool) and size > 0:
                    files.append({"filename": entry["path"], "size": size, "sha256": (lfs.get("oid") or "").lower() if lfs else ""})
            link = NEXT_LINK.search(response.headers.get("link", ""))
            if not link or urlsplit(link.group(1)).hostname != "huggingface.co" or urlsplit(link.group(1)).scheme != "https":
                break
            url = link.group(1)
        return files

    async def ms_files(self, site, platform, repo, revision, token: bool) -> list[dict]:
        url = f"https://{site['host']}/api/v1/models/{repo}/repo/files?Revision={quote(revision, safe='')}&Recursive=True"
        status, response = await self.get(site, platform, url, "")
        if status == 404:
            raise DetailError("source_not_found", f"Repository not found: {repo}", 404)
        body = self.body_of(response)
        if not isinstance(body, dict) or body.get("Code") != 200 or body.get("Success") is not True or not isinstance(body.get("Data"), dict):
            raise DetailError("source_error", "ModelScope answered something unexpected.", 502)
        files = []
        for entry in body["Data"].get("Files") or []:
            if isinstance(entry, dict) and entry.get("Type") == "blob" and isinstance(entry.get("Path"), str) and weight(entry["Path"]) and isinstance(entry.get("Size"), int) and entry["Size"] > 0:
                files.append({"filename": entry["Path"], "size": entry["Size"], "sha256": str(entry.get("Sha256") or "").lower()})
        return files

    # ------------------------------------------------------------------ OpenModelDB

    async def load_index(self) -> dict:
        if self.index and self.clock() - self.index[0] < INDEX_SECONDS:
            return self.index[1]
        site = SITES["openmodeldb"]
        status, response = await self.get(site, "openmodeldb", INDEX_URL, "", max_bytes=INDEX_LIMIT)
        if status != 200 or not hasattr(response, "body"):
            raise DetailError("source_error", "OpenModelDB answered something unexpected.", 502)
        body = self.body_of(response)
        if not isinstance(body, dict):
            raise DetailError("source_error", "OpenModelDB answered something unexpected.", 502)
        self.index = (self.clock(), body)
        return body

    @staticmethod
    def resources(model_id: str, record: dict) -> list[dict]:
        """One entry per pth or safetensors resource with a direct URL; a second resource of one type gets `_<n>`."""
        found, seen = [], {}
        for resource in record.get("resources") or []:
            if not isinstance(resource, dict) or resource.get("type") not in ("pth", "safetensors"):
                continue
            url = next((item for item in resource.get("urls") or [] if isinstance(item, str) and direct(item)), None)
            if not url:
                continue
            kind = resource["type"]
            seen[kind] = seen.get(kind, 0) + 1
            name = f"{model_id}.{kind}" if seen[kind] == 1 else f"{model_id}_{seen[kind]}.{kind}"
            size = resource.get("size") if isinstance(resource.get("size"), int) else 0
            first = next((item for item in resource.get("urls") or [] if isinstance(item, str)), url)
            found.append({"filename": name, "size": size, "sha256": str(resource.get("sha256") or "").lower(), "url": url, "first_url": first, "type": kind})
        return found

    async def openmodeldb_files(self, site, repo: str) -> list[dict]:
        index = await self.load_index()
        record = index.get(repo)
        if not isinstance(record, dict):
            raise DetailError("source_not_found", f"Repository not found: {repo}", 404)
        return self.resources(repo, record)

    async def openmodeldb_record(self, repo: str) -> dict | None:
        record = (await self.load_index()).get(repo)
        return record if isinstance(record, dict) else None

    async def find_by_hash(self, sha: str) -> tuple[str, dict, dict] | None:
        """(model id, record, matching resource) of the model with this SHA-256, or None; the index is one request for a whole run."""
        wanted = sha.lower()
        for model_id, record in (await self.load_index()).items():
            for resource in (record.get("resources") if isinstance(record, dict) else None) or []:
                if isinstance(resource, dict) and str(resource.get("sha256") or "").lower() == wanted:
                    return model_id, record, resource
        return None

    # ------------------------------------------------------------------ A2

    async def target(self, platform: str, repo: str, revision: str | None, filename: str) -> dict:
        """What the worker needs for one file: the address, the size and SHA-256 the site states (or empty), and the site's label."""
        site, repo, revision = check(platform, repo, revision)
        valid_filename(filename)
        try:
            files = await self.listing(platform, repo, revision)
        except DetailError as problem:
            if problem.code in ("source_not_found",) and platform != "openmodeldb":
                raise
            if platform == "openmodeldb":
                raise
            files = []
        known = next((item for item in files if item["filename"] == filename), None)
        if platform == "openmodeldb":
            if known is None:
                raise DetailError("no_file", "This OpenModelDB model has no file that can be downloaded.", 404)
            url = known["url"]
        elif platform == "huggingface":
            url = f"https://huggingface.co/{repo}/resolve/{segments(revision)}/{segments(filename)}"
        else:
            url = f"https://{site['host']}/api/v1/models/{repo}/repo?Revision={quote(revision, safe='')}&FilePath={quote(filename, safe='')}"
        return {"url": url, "size": known["size"] if known else 0, "sha256": known["sha256"] if known else "", "label": site["label"], "host": urlsplit(url).hostname,
                "auth_host": "huggingface.co" if platform == "huggingface" else "", "revision": revision, "site": site, "listed_url": known.get("first_url") if known else None}


def merge_openmodeldb(data: dict, defaults: dict, found_data: dict, now: float, sha: str | None, preview) -> dict:
    """The sidecar after an OpenModelDB hash lookup: the user's own keys stay, the source's keys are written, `from_civitai` is false."""
    new = {**defaults, **data} if not data else dict(data)
    for key in ("model_name", "base_model", "civitai"):
        new[key] = found_data[key]
    if not new.get("tags"):
        new["tags"] = found_data["tags"]
    if not new.get("modelDescription"):
        new["modelDescription"] = found_data["modelDescription"]
    new.update(metadata_source="openmodeldb", from_civitai=False, civitai_deleted=False, last_checked_at=now)
    new.setdefault("source_url", found_data["source_url"])
    new.setdefault("source_platform", "openmodeldb")
    if sha:
        new["sha256"], new["hash_status"] = sha, "completed"
    if preview:
        new["preview_url"], new["preview_nsfw_level"] = os.path.basename(preview[0]), preview[1]
    return new


def openmodeldb_match(model_id: str, record: dict, resource: dict, filename: str, now: float) -> dict:
    """The sidecar keys of a model the index knows by hash; the file entry names the local file and keeps the resource's first URL."""
    first = next((item for item in resource.get("urls") or [] if isinstance(item, str)), "")
    data = source_sidecar("openmodeldb", model_id, "", filename, first, str(resource.get("sha256") or ""), now, record, model_id)
    if isinstance(resource.get("size"), int):
        data["civitai"]["files"][0]["sizeKB"] = resource["size"] / 1024
    return data


# ---------------------------------------------------------------------------- the sidecar

LICENCE_FLAGS = ("allowNoCredit", "allowCommercialUse", "allowDerivatives", "allowDifferentLicense")


def licence_flags(licence) -> dict:
    if not isinstance(licence, str) or not licence.startswith("CC"):
        return {}
    if licence.startswith("CC0"):
        return {"allowNoCredit": True, "allowCommercialUse": ["Image", "Rent", "Sell"], "allowDerivatives": True, "allowDifferentLicense": True}
    parts = set(licence.split("-")[1:])
    return {"allowNoCredit": "BY" not in parts, "allowCommercialUse": [] if "NC" in parts else ["Image", "Rent", "Sell"], "allowDerivatives": "ND" not in parts, "allowDifferentLicense": "SA" not in parts}


def thumb_path(value) -> str | None:
    """A thumbnail path of the index: a text, or an object whose first text value among SR, url and LR is the path."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        return next((value[key] for key in ("SR", "url", "LR") if isinstance(value.get(key), str) and value[key]), None)
    return None


def file_format(name: str) -> str:
    extension = os.path.splitext(name)[1].lower()
    return "SafeTensor" if extension in (".safetensors", ".sft") else "GGUF" if extension == ".gguf" else "PickleTensor"


def source_sidecar(platform: str, repo: str, revision: str, filename: str, url: str, digest: str, now: float, record: dict | None = None, model_id: str = "") -> dict:
    """The sidecar a source download writes: the `civitai` object in the shape of a version record, marked with `civitai.source` and without Civitai ids."""
    site = SITES[platform]
    stem = os.path.splitext(os.path.basename(filename))[0]
    canonical = canonical_url(platform, repo)
    omdb = platform == "openmodeldb"
    record = record or {}
    authors = record.get("author") if isinstance(record.get("author"), list) else [record["author"]] if record.get("author") else []
    name = record.get("name") or stem if omdb else stem
    description = record.get("description") or "" if omdb else ""
    file = {"name": os.path.basename(filename), "type": "Model", "sizeKB": 0, "downloadUrl": url, "primary": True, "hashes": {"SHA256": digest.upper()}, "metadata": {"format": file_format(filename)}}
    model = {"name": name, "description": description, "tags": list(record.get("tags") or []) if omdb else []}
    civitai = {"name": name, "baseModel": "Other" if omdb else "", "description": description, "trainedWords": [], "model": model, "creator": {"username": str(authors[0]) if omdb and authors else repo.split("/")[0] if not omdb else "", "image": None},
               "files": [file], "images": [], "source": platform}
    if omdb:
        model.update(type="Upscaler", nsfw=False)
        if record.get("license"):
            model["license"] = record["license"]
        model.update(licence_flags(record.get("license")))
        if record.get("date"):
            civitai["publishedAt"] = record["date"]
        thumb = thumb_path(record.get("thumbnail")) or next((path for path in (thumb_path(item.get("thumbnail")) for item in record.get("images") or [] if isinstance(item, dict)) if path), None)
        if thumb:
            civitai["images"] = [{"url": "https://openmodeldb.info" + thumb if thumb.startswith("/") else thumb, "nsfwLevel": 1, "type": "image"}]
        civitai["openmodeldb"] = {"id": model_id or repo, "url": canonical, "authors": [str(item) for item in authors], "architecture": record.get("architecture"), "scale": record.get("scale"),
                                  "inputChannels": record.get("inputChannels"), "outputChannels": record.get("outputChannels"), "size": record.get("size"), "license": record.get("license"), "date": record.get("date")}
    else:
        civitai[platform] = {"id": repo, "url": canonical, "revision": revision, "filename": filename}
    data = {"sha256": digest, "hash_status": "completed", "original_file_name": stem, "from_civitai": False, "civitai_deleted": False, "last_checked_at": now, "metadata_source": site["metadata_source"],
            "source_url": canonical, "source_platform": platform, "model_name": name, "base_model": civitai["baseModel"], "tags": list(model["tags"]), "modelDescription": description, "civitai": civitai}
    if platform == "huggingface":
        data["hf_url"] = canonical
    return data
