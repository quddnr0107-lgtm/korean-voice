"""Read only the explicitly pinned Actions artifacts used by final publication.

This module never creates a release, executes downloaded content, or extracts
arbitrary archive paths. Artifact downloads are the only token-bearing input
step; synthesis, recognition, approval validation and assembly run separately.
"""
from __future__ import annotations
import importlib
import io
from pathlib import Path, PurePosixPath
import re
import stat
import urllib.parse
import urllib.request
import zipfile

c = importlib.import_module("bake-common")
index = importlib.import_module("build-reviewed-index")
from publish_batches import GitHub, MAX_ASSET_BYTES

MAX_FILES = 100000
MAX_EXPANDED = 6 * 1024 ** 3


class ActionsArtifactAccept(urllib.request.BaseHandler):
    """Actions ZIPs use a JSON API redirect, unlike release asset downloads."""
    def __init__(self, repo):
        self.path = re.compile(re.escape('/repos/' + repo) + r'/actions/artifacts/[1-9][0-9]*/zip\Z')

    def https_request(self, request):
        url = urllib.parse.urlsplit(request.full_url)
        if (request.get_method() == 'GET' and url.netloc == 'api.github.com'
                and not url.query and not url.fragment and self.path.fullmatch(url.path)):
            request.add_header('Accept', 'application/vnd.github+json')
        return request


def download_artifact_zip(api, path):
    """Retain upstream authentication, retries, bounds and SafeRedirect logic.

    Read-only wrappers call this again for their underlying client so their
    path/size checks remain in force. Custom test transports still use request.
    https://docs.github.com/en/rest/actions/artifacts#download-an-artifact
    """
    c.require(re.fullmatch(re.escape('/repos/' + api.repo) + r'/actions/artifacts/[1-9][0-9]*/zip', path),
              'artifact_download_path_invalid')
    if isinstance(api, GitHub) and not any(isinstance(handler, ActionsArtifactAccept) for handler in api.opener.handlers):
        api.opener.add_handler(ActionsArtifactAccept(api.repo))
    return api.request('GET', path, binary=True)


def relative(value):
    c.require(isinstance(value, str) and value and "\\" not in value
              and not value.startswith("/") and all(p not in ("", ".", "..") for p in value.split("/")),
              "artifact_relative_path_invalid")
    return PurePosixPath(value)


def artifact_spec(spec):
    c.require(isinstance(spec, dict)
              and all(type(spec.get(k)) is int and spec[k] > 0 for k in ("artifact_id", "run_id"))
              and isinstance(spec.get("head_sha"), str) and re.fullmatch("[a-f0-9]{40}", spec["head_sha"])
              and isinstance(spec.get("name"), str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", spec["name"])
              and c.HASH.fullmatch(spec.get("sha256", "")), "artifact_pin_required")
    path = relative(spec.get("workflow_path"))
    c.require(len(path.parts) == 3 and path.parts[:2] == (".github", "workflows")
              and path.suffix in (".yml", ".yaml"), "artifact_workflow_pin_required")
    return spec


def safe_extract(raw, output):
    """Extract regular bounded members only; never overwrite or follow links."""
    output = Path(output)
    c.require(not output.exists(), "artifact_output_must_be_new")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        c.require(0 < len(members) <= MAX_FILES and sum(i.file_size for i in members) <= MAX_EXPANDED,
                  "artifact_expansion_limit")
        names = set()
        for info in members:
            path = relative(info.filename.rstrip("/") if info.is_dir() else info.filename)
            c.require(str(path) not in names and not (info.flag_bits & 1)
                      and info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                      and 0 <= info.file_size <= MAX_ASSET_BYTES,
                      "artifact_member_contract")
            mode = info.external_attr >> 16
            c.require(stat.S_IFMT(mode) in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG),
                      "artifact_special_member_forbidden")
            names.add(str(path))
        output.mkdir(parents=True)
        for info in members:
            destination = output / str(relative(info.filename.rstrip("/") if info.is_dir() else info.filename))
            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            c.require(not destination.exists() and not destination.is_symlink(), "artifact_member_collision")
            with archive.open(info) as source, destination.open("xb") as target:
                size = 0
                while chunk := source.read(1024 * 1024):
                    size += len(chunk)
                    c.require(size <= info.file_size, "artifact_member_expansion_changed")
                    target.write(chunk)
            c.require(size == info.file_size, "artifact_member_truncated")
    return output


def fetch_artifact(api, spec, output):
    spec = artifact_spec(spec)
    run = api.request("GET", f"/repos/{api.repo}/actions/runs/{spec['run_id']}")
    c.require(run.get("id") == spec["run_id"] and run.get("head_sha") == spec["head_sha"]
              and run.get("repository", {}).get("full_name", "").lower() == api.repo.lower()
              and run.get("path") == spec["workflow_path"] and run.get("status") == "completed"
              and run.get("conclusion") == "success", "artifact_run_identity_or_completion")
    asset = api.request("GET", f"/repos/{api.repo}/actions/artifacts/{spec['artifact_id']}")
    c.require(asset.get("id") == spec["artifact_id"] and asset.get("name") == spec["name"]
              and asset.get("expired") is False
              and asset.get("workflow_run", {}).get("id") == spec["run_id"]
              and asset["workflow_run"].get("head_sha") == spec["head_sha"]
              and type(asset.get("size_in_bytes")) is int and 0 < asset["size_in_bytes"] <= MAX_ASSET_BYTES,
              "artifact_identity_or_size")
    raw = download_artifact_zip(api, f"/repos/{api.repo}/actions/artifacts/{spec['artifact_id']}/zip")
    c.require(c.sha(raw) == spec["sha256"] and len(raw) == asset["size_in_bytes"], "artifact_download_hash_or_size")
    if asset.get("digest"):
        c.require(asset["digest"] == "sha256:" + spec["sha256"], "artifact_api_digest_mismatch")
    return safe_extract(raw, output)


def unique_file(root, name):
    c.require(Path(name).name == name, "artifact_basename_required")
    paths = [p for p in Path(root).rglob(name) if p.is_file()]
    c.require(len(paths) == 1, "artifact_file_missing_or_ambiguous:" + name)
    return c.regular(paths[0], MAX_ASSET_BYTES)


def json_input(api, spec, checkout, scratch, output):
    c.require(isinstance(spec, dict) and c.HASH.fullmatch(spec.get("sha256", "")), "json_input_pin_required")
    if spec.get("kind") == "repository":
        path = Path(checkout) / str(relative(spec.get("path")))
        c.require(path.resolve().is_relative_to(Path(checkout).resolve()), "json_input_outside_checkout")
    elif spec.get("kind") == "artifact":
        root = fetch_artifact(api, spec["artifact"], scratch)
        path = root / str(relative(spec.get("member")))
    else:
        raise ValueError("json_input_kind_invalid")
    raw, _ = c.read_json(path)
    # Parse strictly as well, preserving exact original decompressed bytes.
    index.parse_json(raw)
    c.require(c.sha(raw) == spec["sha256"], "json_input_sha256_mismatch")
    c.atomic(Path(output), raw)
    return Path(output)
