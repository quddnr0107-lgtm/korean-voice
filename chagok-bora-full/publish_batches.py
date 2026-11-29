"""Durable, immutable Chagok audio checkpoints in GitHub release assets.

Runs outside the offline renderer. GITHUB_TOKEN/GH_TOKEN is used only for the
GitHub API and is never forwarded to cross-origin asset download redirects.
Each archive contains verified MP3 files, their atomic ready receipts, and one
manifest; publishing never changes or deletes a prior release asset.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from render_corpus import digest as recipe_digest, recipe_for


SCHEMA = "chagok-bora-batch/v1"
STATE_SCHEMA = "chagok-bora-checkpoint-state/v1"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
HASH_RE = re.compile(r"^[a-f0-9]{64}$")
ASSET_RE = re.compile(r"^bora-([a-f0-9]{16})-s(\d{3})-of(\d{3})-b(\d{4})-([a-f0-9]{64})\.tar$")
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_ASSET_BYTES = 2 * 1024 * 1024 * 1024 - 1
MAX_FILE_BYTES = 16 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def require(value, message):
    if not value:
        raise ValueError(message)


def regular(path, maximum=MAX_FILE_BYTES):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), "file_not_regular")
    require(0 < path.stat().st_size <= maximum, "file_size_invalid")
    return path


def atomic(path, data):
    path = Path(path)
    require(not path.is_symlink(), "output_symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".checkpoint-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_corpus(path):
    raw = regular(path, 64 * 1024 * 1024).read_bytes()
    if str(path).endswith(".gz"):
        raw = gzip.decompress(raw)
        require(len(raw) <= 64 * 1024 * 1024, "corpus_uncompressed_size_invalid")
    data = json.loads(raw)
    require(data.get("schema") == "chagok-bora-corpus/v1", "corpus_schema")
    jobs = data.get("jobs")
    require(isinstance(jobs, list) and jobs, "corpus_empty")
    by_id = {}
    for job in jobs:
        ident = job.get("id", "")
        require(isinstance(ident, str) and ID_RE.fullmatch(ident) and ".." not in ident, "job_id_invalid")
        require(ident not in by_id and job.get("language") in ("English", "Japanese", "Korean"), "job_invalid")
        require(isinstance(job.get("text"), str) and bool(job["text"].strip()), "job_text_invalid")
        by_id[ident] = job
    return sha(raw), by_id


def chosen_jobs(jobs, shard, shards):
    require(1 <= shards <= 256 and -1 <= shard < shards, "shard_invalid")
    if shard == -1:
        return jobs
    return {ident: jobs[ident] for ident in sorted(jobs)[shard::shards]}


def check_pair(job, receipt_raw, mp3_raw):
    require(0 < len(receipt_raw) <= MAX_FILE_BYTES, "receipt_size_invalid")
    require(500 <= len(mp3_raw) <= MAX_FILE_BYTES, "audio_size_invalid")
    receipt = json.loads(receipt_raw)
    ident = job["id"]
    source = json.dumps({"language": job["language"], "text": job["text"]},
                        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    require(receipt.get("schema") == "chagok-bora-clip/v1" and receipt.get("status") == "ready", "receipt_not_ready")
    require(receipt.get("id") == ident and receipt.get("language") == job["language"]
            and receipt.get("text") == job["text"], "receipt_source_mismatch")
    require(receipt.get("source_sha256") == sha(source), "receipt_source_hash_mismatch")
    expected_recipe = recipe_for(job["language"], job)
    require(receipt.get("recipe") == expected_recipe
            and receipt.get("recipe_sha256") == recipe_digest(expected_recipe)
            and expected_recipe.get("bitrate") == "48k", "receipt_recipe_mismatch")
    require(receipt.get("mp3_file") == ident + ".mp3", "receipt_filename_mismatch")
    require(receipt.get("mp3_bytes") == len(mp3_raw)
            and receipt.get("mp3_sha256") == sha(mp3_raw), "receipt_audio_mismatch")
    require(receipt.get("eos", {}).get("natural_eos") is True
            and receipt.get("signal", {}).get("blocked") is False, "receipt_quality_failed")
    return receipt


def ready_pair(directory, job):
    receipt_path = Path(directory) / (job["id"] + ".receipt.json")
    if not receipt_path.exists():
        return None
    receipt_raw = regular(receipt_path).read_bytes()
    mp3_raw = regular(Path(directory) / (job["id"] + ".mp3")).read_bytes()
    check_pair(job, receipt_raw, mp3_raw)
    return receipt_raw, mp3_raw


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(req.full_url)
        new = urllib.parse.urlsplit(newurl)
        require(new.scheme == "https", "insecure_download_redirect")
        result = super().redirect_request(req, fp, code, msg, headers, newurl)
        if result is not None and (old.scheme, old.netloc) != (new.scheme, new.netloc):
            for name in list(result.headers):
                if name.lower() in ("authorization", "cookie"):
                    del result.headers[name]
            for name in list(result.unredirected_hdrs):
                if name.lower() in ("authorization", "cookie"):
                    del result.unredirected_hdrs[name]
        return result


class GitHub:
    def __init__(self, repo):
        require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "repository_invalid")
        self.repo = repo
        self.token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        require(bool(self.token), "github_token_missing")
        self.opener = urllib.request.build_opener(SafeRedirect())

    def request(self, method, path, value=None, raw=None, content_type=None, binary=False):
        host = "uploads.github.com" if raw is not None else "api.github.com"
        url = "https://" + host + path
        body = raw if raw is not None else (encoded(value) if value is not None else None)
        headers = {
            "Authorization": "Bearer " + self.token,
            "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "chagok-bora-checkpoint",
        }
        if body is not None:
            headers["Content-Type"] = content_type or "application/json"
        began = time.monotonic()
        for attempt in range(50):
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=120) as response:
                    payload = response.read(MAX_ASSET_BYTES + 1 if binary else 16 * 1024 * 1024)
                if binary:
                    require(len(payload) <= MAX_ASSET_BYTES, "download_too_large")
                    return payload
                return json.loads(payload) if payload else None
            except urllib.error.HTTPError as error:
                if error.code not in (403, 429, 500, 502, 503, 504):
                    raise
                retry = error.headers.get("Retry-After")
                remaining = error.headers.get("X-RateLimit-Remaining")
                reset = error.headers.get("X-RateLimit-Reset")
                body_hint = error.read(4096).lower()
                rate_limited = (error.code == 429 or remaining == "0" or bool(retry)
                                or b"rate limit" in body_hint or b"abuse" in body_hint)
                if error.code == 403 and not rate_limited:
                    raise
                if (not rate_limited and attempt >= 6) or time.monotonic() - began >= 7200:
                    raise
                if retry and retry.isdigit():
                    delay = max(1, int(retry))
                elif remaining == "0" and reset and reset.isdigit():
                    delay = max(1, int(reset) - int(time.time()) + 5)
                elif rate_limited:
                    delay = min(300, 60 * (2 ** min(attempt, 3)))
                else:
                    delay = min(120, 10 * (2 ** attempt))
                delay = min(delay, max(1, int(7200 - (time.monotonic() - began))))
                print(json.dumps({"status": "github_retry", "http_status": error.code,
                                  "delay_seconds": delay}), flush=True)
                time.sleep(delay + random.random() * 2)
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt >= 6:
                    raise
                time.sleep(min(60, 3 * (2 ** attempt)) + random.random())
        raise RuntimeError("github_retry_budget_exhausted")

    def release(self, tag):
        # GitHub's by-tag endpoint resolves published releases only. Draft
        # checkpoints may not even have a Git tag yet, so use the authorized
        # release listing after a genuine 404. Permission and other failures
        # must still propagate rather than being mistaken for a missing draft.
        try:
            return self.request("GET", "/repos/" + self.repo + "/releases/tags/" + urllib.parse.quote(tag, safe=""))
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            missing = error
        for page in range(1, 101):
            releases = self.request("GET", f"/repos/{self.repo}/releases?per_page=100&page={page}")
            require(isinstance(releases, list), "release_listing_invalid")
            matches = [item for item in releases if item.get("tag_name") == tag]
            require(len(matches) <= 1, "ambiguous_release_tag")
            if matches:
                return matches[0]
            if len(releases) < 100:
                raise missing
        raise ValueError("release_lookup_page_limit")

    def create(self, tag, target):
        try:
            return self.release(tag)
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
        try:
            return self.request("POST", "/repos/" + self.repo + "/releases", {
                "tag_name": tag, "target_commitish": target,
                "name": "Chagok Bora production checkpoints " + tag,
                "body": "Immutable synthesis checkpoints. Not a completed course until the final coverage manifest passes.",
                "draft": True, "prerelease": True,
            })
        except urllib.error.HTTPError as error:
            if error.code != 422:
                raise
            return self.release(tag)

    def assets(self, release_id):
        rows = []
        for page in range(1, 12):
            got = self.request("GET", f"/repos/{self.repo}/releases/{int(release_id)}/assets?per_page=100&page={page}")
            rows.extend(got)
            if len(got) < 100:
                return rows
        raise ValueError("release_asset_count_exceeded")

    def download(self, asset):
        require(asset.get("state") == "uploaded", "asset_incomplete")
        require(0 < int(asset["size"]) <= MAX_ASSET_BYTES, "asset_size_invalid")
        raw = self.request("GET", f"/repos/{self.repo}/releases/assets/{int(asset['id'])}", binary=True)
        require(len(raw) == asset["size"], "asset_download_size_mismatch")
        digest = asset.get("digest")
        if digest:
            require(digest == "sha256:" + sha(raw), "asset_download_digest_mismatch")
        return raw

    def upload(self, release_id, name, raw, content_type=None):
        require(0 < len(raw) <= MAX_ASSET_BYTES, "asset_size_invalid")
        path = f"/repos/{self.repo}/releases/{int(release_id)}/assets?name=" + urllib.parse.quote(name, safe="")
        try:
            mime = content_type or ("audio/mpeg" if name.endswith(".mp3") else
                                    "application/json" if name.endswith(".json") else
                                    "application/zip" if name.endswith(".zip") else "application/x-tar")
            result = self.request("POST", path, raw=raw, content_type=mime)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ConnectionError):
            # An upload may have succeeded despite a lost response. Reconcile by
            # immutable name and digest; never delete or clobber a prior object.
            matches = [a for a in self.assets(release_id) if a.get("name") == name]
            require(len(matches) == 1, "upload_failed_or_asset_not_reconciled")
            result = matches[0]
        require(result.get("state") == "uploaded" and result.get("size") == len(raw), "upload_not_complete")
        digest = result.get("digest")
        if digest:
            require(digest == "sha256:" + sha(raw), "uploaded_digest_mismatch")
        else:
            require(sha(self.download(result)) == sha(raw), "uploaded_bytes_mismatch")
        return result


def archive_name(source, shard, shards, sequence, digest):
    require(0 <= shard < shards <= 256 and 0 <= sequence <= 9999, "archive_number_invalid")
    return f"bora-{source[:16]}-s{shard:03d}-of{shards:03d}-b{sequence:04d}-{digest}.tar"


def make_archive(source, shard, shards, sequence, jobs, directory):
    files = {}
    entries = []
    for job in sorted(jobs, key=lambda item: item["id"]):
        pair = ready_pair(directory, job)
        require(pair is not None, "batch_receipt_missing")
        receipt_raw, audio_raw = pair
        ident = job["id"]
        files[ident + ".receipt.json"] = receipt_raw
        files[ident + ".mp3"] = audio_raw
        entries.append({"id": ident, "receipt_sha256": sha(receipt_raw),
                        "mp3_sha256": sha(audio_raw), "mp3_bytes": len(audio_raw)})
    require(bool(entries), "empty_batch")
    manifest = {"schema": SCHEMA, "corpus_sha256": source, "shard": shard,
                "shards": shards, "sequence": sequence, "entries": entries}
    files["manifest.json"] = encoded(manifest)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name in sorted(files):
            data = files[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            archive.addfile(info, io.BytesIO(data))
    raw = out.getvalue()
    require(len(raw) <= MAX_ARCHIVE_BYTES, "batch_too_large")
    return archive_name(source, shard, shards, sequence, sha(raw)), raw, manifest


def unpack_archive(name, raw, source, jobs, shards, requested_shard=-1):
    match = ASSET_RE.fullmatch(name)
    require(match is not None and match[1] == source[:16], "archive_name_invalid")
    require(sha(raw) == match[5], "archive_hash_mismatch")
    shard, count, sequence = (int(match[i]) for i in (2, 3, 4))
    require(count == shards and 0 <= shard < shards
            and (requested_shard == -1 or shard == requested_shard), "archive_shard_mismatch")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        members = archive.getmembers()
        require(len(members) <= 1025, "archive_member_count_invalid")
        for member in members:
            require(member.isfile() and "/" not in member.name and "\\" not in member.name
                    and member.name not in (".", "..") and member.name not in files, "unsafe_archive_member")
            require(0 < member.size <= MAX_FILE_BYTES, "archive_member_size_invalid")
            handle = archive.extractfile(member)
            require(handle is not None, "archive_member_unreadable")
            data = handle.read(MAX_FILE_BYTES + 1)
            require(len(data) == member.size, "archive_member_length_mismatch")
            files[member.name] = data
    require("manifest.json" in files, "manifest_missing")
    manifest = json.loads(files["manifest.json"])
    require(manifest.get("schema") == SCHEMA and manifest.get("corpus_sha256") == source
            and manifest.get("shard") == shard and manifest.get("shards") == shards
            and manifest.get("sequence") == sequence, "manifest_identity_mismatch")
    expected = {"manifest.json"}
    selected = chosen_jobs(jobs, shard, shards)
    seen = set()
    for entry in manifest.get("entries", []):
        ident = entry.get("id")
        require(ident in selected and ident not in seen, "manifest_job_invalid")
        seen.add(ident)
        rp, ap = ident + ".receipt.json", ident + ".mp3"
        require(rp in files and ap in files, "manifest_file_missing")
        require(sha(files[rp]) == entry.get("receipt_sha256")
                and sha(files[ap]) == entry.get("mp3_sha256")
                and len(files[ap]) == entry.get("mp3_bytes"), "manifest_content_mismatch")
        check_pair(selected[ident], files[rp], files[ap])
        expected.update((rp, ap))
    require(seen and set(files) == expected, "archive_unexpected_files")
    return manifest, files


def state_path(directory):
    return Path(directory) / "checkpoint-state.json"


def empty_state(source, shard, shards):
    return {"schema": STATE_SCHEMA, "corpus_sha256": source, "shard": shard, "shards": shards,
            "next_sequence": 0, "published_ids": [], "asset_names": []}


def load_state(directory, source, shard, shards):
    path = state_path(directory)
    if not path.exists():
        return empty_state(source, shard, shards)
    state = json.loads(regular(path).read_bytes())
    require(state.get("schema") == STATE_SCHEMA and state.get("corpus_sha256") == source
            and state.get("shard") == shard and state.get("shards") == shards, "checkpoint_state_mismatch")
    return state


def restore(github, release, source, jobs, directory, shard, shards, asset_list=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    require(not directory.is_symlink(), "directory_symlink")
    selected = chosen_jobs(jobs, shard, shards)
    state = empty_state(source, shard, shards)
    assets = asset_list if asset_list is not None else github.assets(release["id"])
    found = []
    for asset in assets:
        match = ASSET_RE.fullmatch(asset.get("name", ""))
        if match and match[1] == source[:16] and int(match[3]) == shards and (shard == -1 or int(match[2]) == shard):
            found.append(asset)
    found.sort(key=lambda item: item["name"])
    published = set()
    known = {}
    for asset in found:
        raw = github.download(asset)
        manifest, files = unpack_archive(asset["name"], raw, source, jobs, shards, shard)
        for entry in manifest["entries"]:
            ident = entry["id"]
            require(ident in selected, "restored_job_outside_shard")
            pair_hashes = (entry["receipt_sha256"], entry["mp3_sha256"])
            require(ident not in known or known[ident] == pair_hashes, "conflicting_checkpoint_audio")
            known[ident] = pair_hashes
            audio_path = directory / (ident + ".mp3")
            receipt_path = directory / (ident + ".receipt.json")
            existing = ready_pair(directory, selected[ident])
            if existing is not None:
                require((sha(existing[0]), sha(existing[1])) == pair_hashes, "existing_audio_conflict")
            else:
                atomic(audio_path, files[ident + ".mp3"])
                atomic(receipt_path, files[ident + ".receipt.json"])
            published.add(ident)
        state["asset_names"].append(asset["name"])
        state["next_sequence"] = max(state["next_sequence"], manifest["sequence"] + 1)
    state["published_ids"] = sorted(published)
    atomic(state_path(directory), encoded(state))
    print(json.dumps({"status": "restored", "shard": shard, "ready": len(published),
                      "selected": len(selected), "archives": len(found)}), flush=True)
    return state


def publish_ready(github, release, source, jobs, directory, state, batch_size, final=False):
    require(1 <= batch_size <= 500, "batch_size_invalid")
    selected = chosen_jobs(jobs, state["shard"], state["shards"])
    published = set(state["published_ids"])
    pending = []
    for ident in sorted(selected):
        if ident not in published and ready_pair(directory, selected[ident]) is not None:
            pending.append(selected[ident])
    while len(pending) >= batch_size or (final and pending):
        group, pending = pending[:batch_size], pending[batch_size:]
        name, raw, manifest = make_archive(source, state["shard"], state["shards"],
                                          state["next_sequence"], group, directory)
        github.upload(release["id"], name, raw)
        published.update(item["id"] for item in manifest["entries"])
        state["published_ids"] = sorted(published)
        state["next_sequence"] += 1
        state["asset_names"].append(name)
        atomic(state_path(directory), encoded(state))
        print(json.dumps({"status": "checkpoint_published", "shard": state["shard"],
                          "new_ready": len(group), "durable_ready": len(published),
                          "selected": len(selected), "asset": name, "bytes": len(raw)}), flush=True)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("create", "restore", "publish", "watch"))
    parser.add_argument("--repo", default="quddnr0107-lgtm/korean-voice")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--target")
    parser.add_argument("--corpus")
    parser.add_argument("--directory")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=80)
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--poll-seconds", type=float, default=5)
    parser.add_argument("--stop-file")
    parser.add_argument("--asset-list", help="Optional saved GitHub asset array from the plan job")
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    github = GitHub(args.repo)
    if args.mode == "create":
        require(bool(args.target), "target_missing")
        release = github.create(args.tag, args.target)
        print(json.dumps({"status": "release_ready", "id": release["id"], "tag": args.tag,
                          "draft": release["draft"]}), flush=True)
        return
    require(args.corpus and args.directory, "corpus_or_directory_missing")
    source, jobs = load_corpus(args.corpus)
    chosen_jobs(jobs, args.shard, args.shards)
    release = github.release(args.tag)
    if args.mode == "restore":
        assets = json.loads(regular(args.asset_list).read_bytes()) if args.asset_list else None
        restore(github, release, source, jobs, args.directory, args.shard, args.shards, assets)
        return
    require(args.shard >= 0, "publishing_requires_one_shard")
    state = load_state(args.directory, source, args.shard, args.shards)
    if args.mode == "publish":
        publish_ready(github, release, source, jobs, args.directory, state, args.batch_size, args.final)
        return
    require(bool(args.stop_file) and 0.2 <= args.poll_seconds <= 60, "watch_arguments_invalid")
    while True:
        stopped = Path(args.stop_file).exists()
        state = publish_ready(github, release, source, jobs, args.directory, state, args.batch_size, stopped)
        if stopped:
            print(json.dumps({"status": "watch_finished", "shard": args.shard,
                              "durable_ready": len(state["published_ids"])}), flush=True)
            return
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never expose headers, token-bearing request objects, or signed URLs.
        print(json.dumps({"status": "failed", "reason": type(error).__name__,
                          "http_status": getattr(error, "code", None),
                          "detail": str(error) if isinstance(error, ValueError) else None}), flush=True)
        raise SystemExit(1)
