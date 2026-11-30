"""Read-only RL receipt/plan audit. No synthesis, ASR, Git writes, or plaintext uploads."""
from __future__ import annotations
import argparse
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

REQUEST_SHA256 = "e6ca1c2313ebc53a8f9bb81214135ed89724b981ea5162b63449869e16218fea"
PARAGRAPH = re.compile(r'(?:[^\r\n]+(?:\r?\n(?![ \t]*\r?\n)[^\r\n]+)*)')
SECRET_NAMES = ("ADMIN_LAW_PREMIUM_SOURCE_KEY_B64", "ADMIN_LAW_PREMIUM_MEDIA_KEY_B64")


class AuditFailure(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(value, code):
    if not value:
        raise AuditFailure(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(value):
    return digest(json.dumps(value, ensure_ascii=True, sort_keys=True,
                             separators=(",", ":")).encode("ascii"))


def git_blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def bounded_file(path, cap):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= cap,
            "file_bounds")
    raw = path.read_bytes()
    require(0 < len(raw) <= cap, "file_read_bounds")
    return raw


def request():
    raw = bounded_file(Path(__file__).with_name("request.json"), 65536)
    require(digest(raw) == REQUEST_SHA256, "request_identity")
    value = json.loads(raw)
    require(value["operation"] == "audit_only"
            and [r["id"] for r in value["lessons"]] == ["RL-004", "RL-022"]
            and value["policy"]["generation_performed"] is False, "request_scope")
    return value


@contextlib.contextmanager
def quiet():
    # Suppress library diagnostics while any plaintext or keys are in memory.
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        for fd, target in zip(saved, (1, 2)):
            os.dup2(fd, target)
            os.close(fd)
        os.close(devnull)


def dependency(directory, name, config):
    file = Path(directory).resolve() / (name + ".py")
    raw = bounded_file(file, 2 * 1024**2)
    require(git_blob(raw) == config["transport_file_blobs"][name], "transport_code_pin")
    if str(file.parent) not in sys.path:
        sys.path.append(str(file.parent))
    spec = importlib.util.spec_from_file_location("_exam80_rl_audit_" + name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class PrivateReader:
    """GET-only client. No destination write or generic URL API exists."""
    def __init__(self, token, repo):
        require(bool(token), "private_read_credential_missing")
        self.repo = repo
        self.base = "/repos/" + repo
        self.opener = build_opener(NoRedirect())
        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "exam80-private-rl-receipt-audit",
        }

    def get(self, suffix=""):
        path = self.base + suffix
        require(path == self.base or path.startswith(self.base + "/"), "private_read_scope")
        req = Request("https://api.github.com" + path, headers=self.headers, method="GET")
        try:
            with self.opener.open(req, timeout=90) as response:
                raw = response.read(4 * 1024**2 + 1)
        except (HTTPError, URLError, TimeoutError):
            raise AuditFailure("private_read_transport_failed") from None
        require(len(raw) <= 4 * 1024**2, "private_response_bounds")
        return json.loads(raw)

    def check_private(self):
        repo = self.get()
        require(repo.get("full_name") == self.repo and repo.get("private") is True
                and repo.get("visibility", "private") == "private"
                and not repo.get("archived"), "private_repository_identity")

    def source(self, commit, row, version):
        obj = self.get("/contents/" + quote(row["path"], safe="/") + "?"
                       + urlencode({"ref": commit}))
        require(obj.get("type") == "file" and obj.get("path") == row["path"]
                and obj.get("encoding") == "base64"
                and obj.get("size") == row[version + "_bytes"], "private_source_metadata")
        raw = base64.b64decode("".join(obj["content"].splitlines()), validate=True)
        require(len(raw) == row[version + "_bytes"]
                and digest(raw) == row[version + "_sha256"]
                and git_blob(raw) == obj["sha"], "private_source_identity")
        return raw


def fetch_private(config, output):
    require(not any(os.environ.get(name) for name in SECRET_NAMES), "network_with_media_key")
    reader = PrivateReader(os.environ.pop("YEBIJUN_AUDIO_WRITE_TOKEN", ""),
                           config["private_repository"])
    reader.check_private()
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    for row in config["lessons"]:
        for version, commit_key in (("original", "original_source_commit"),
                                    ("corrected", "corrected_source_commit")):
            raw = reader.source(config[commit_key], row, version)
            (output / (row["id"] + "." + version + ".txt")).write_bytes(raw)


def fetch_receipts(config, producer, output):
    require(not any(os.environ.get(name) for name in SECRET_NAMES), "network_with_media_key")
    require(not os.environ.get("YEBIJUN_AUDIO_WRITE_TOKEN"), "unexpected_private_write_token")
    tr = dependency(producer / "bora-production", "transport", config)
    gh = tr.GitHubBackend()
    listed = [r for r in gh.assets({"id": config["original_release_id"]})
              if r["state"] == "uploaded"]
    assets = {r["name"]: r for r in listed}
    require(len(assets) == len(listed), "original_asset_inventory")
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    for row in config["lessons"]:
        ident, pin = row["id"], row["release"]
        folder = output / ident
        folder.mkdir(mode=0o700)
        file = folder / (ident + ".descriptor.json")
        asset = assets[file.name]
        require(asset["id"] == pin["descriptor_asset_id"]
                and asset["digest"] == "sha256:" + pin["descriptor_sha256"],
                "original_descriptor_asset")
        tr._fetch_final_object(gh, asset, file, tr.DESCRIPTOR_CAP)
        require(digest(file.read_bytes()) == pin["descriptor_sha256"],
                "original_descriptor_digest")
        _, names = tr._read_descriptor(file, ident)
        content = assets[names["content"]]
        require(content["id"] == pin["content_asset_id"]
                and content["digest"] == "sha256:" + pin["content_sha256"]
                and content["size"] == pin["content_bytes"], "original_content_asset")
        target = folder / names["content"]
        tr._fetch_final_object(gh, content, target, tr.FINAL_OBJECT_CAPS["content"])
        require(digest(target.read_bytes()) == pin["content_sha256"],
                "original_content_digest")


def source_scope(row, original, corrected):
    old = list(PARAGRAPH.finditer(original))
    new = list(PARAGRAPH.finditer(corrected))
    require(len(old) == len(new) == row["paragraph_count"], "paragraph_inventory")
    allowed = {r["paragraph_index_zero_based"]: r for r in row["changes"]}
    require(len(allowed) == len(row["changes"])
            and all(r["paragraph_1based"] == i + 1 for i, r in allowed.items()),
            "paragraph_index_contract")
    changed = {i for i, (a, b) in enumerate(zip(old, new)) if a[0] != b[0]}
    require(changed == set(allowed), "changed_paragraph_scope")
    for i, change in allowed.items():
        require(digest(old[i][0].encode()) == change["original_paragraph_sha256"]
                and digest(new[i][0].encode()) == change["corrected_paragraph_sha256"],
                "paragraph_identity")
    reconstructed = original
    for i in sorted(allowed, reverse=True):
        a, b = old[i].span()
        reconstructed = reconstructed[:a] + new[i][0] + reconstructed[b:]
    require(reconstructed == corrected, "outside_paragraph_bytes_changed")
    return old, new


def selected_units(plan, spans, changes):
    """Editorial blank-line paragraphs are not producer line-paragraph IDs."""
    selected = []
    source = plan["source"]
    for change in changes:
        number = change["paragraph_index_zero_based"]
        a, b = spans[number].span()
        inside = []
        for index, unit in enumerate(plan["units"]):
            ua, ub = unit["start_cp"], unit["end_cp"]
            raw = unit["source"]
            require(raw == source[ua:ub], "unit_source_mapping")
            va = ua + len(raw) - len(raw.lstrip())
            vb = ub - len(raw) + len(raw.rstrip())
            if max(a, va) < min(b, vb):
                require(a <= va < vb <= b, "unit_crosses_editorial_boundary")
                inside.append((index, va, vb))
        require(bool(inside) and not source[a:inside[0][1]].strip()
                and not source[inside[-1][2]:b].strip(), "selected_unit_edges")
        require(all(not source[left[2]:right[1]].strip()
                    for left, right in zip(inside, inside[1:])), "selected_unit_coverage")
        selected.append({
            "paragraph_1based": number + 1,
            "corrected_paragraph_sha256": change["corrected_paragraph_sha256"],
            "unit_indexes": [x[0] for x in inside],
            "unit_count": len(inside),
        })
    return selected


def read_receipt(config, row, producer, folder, media_key):
    crypto = dependency(producer / "bora-production", "lecture_crypto", config)
    ident = row["id"]
    raw = bounded_file(folder / (ident + ".descriptor.json"), 1024**2)
    require(digest(raw) == row["release"]["descriptor_sha256"], "descriptor_pin")
    desc = json.loads(raw)
    require(desc["lesson_id"] == ident and desc["version"] == "integrated-lecture-output/v2",
            "descriptor_identity")
    manifest = desc["content"]
    require(re.fullmatch("[0-9a-f]{32}", manifest["object_id"]), "content_object_identity")
    encrypted = bounded_file(folder / f'{ident}.content.{manifest["object_id"]}.bin', 8 * 1024**2)
    require(len(encrypted) == row["release"]["content_bytes"]
            and digest(encrypted) == row["release"]["content_sha256"], "content_cipher_pin")
    raw, _ = crypto.open_range(media_key, manifest, encrypted, expected_id=ident,
                               expected_kind="private-metadata",
                               expected_key_id="integrated-lectures-media-v1")
    receipt = json.loads(raw)
    require(receipt["audio_pack_sha256"] == desc["audio"]["pack_sha256"]
            and receipt["total_samples"] == desc["audio"]["total_samples"],
            "original_audio_metadata_binding")
    require(receipt["id"] == ident
            and receipt["recipe_sha256"] == config["recipe_sha256"]
            and receipt["render_settings_sha256"] == config["render_settings_sha256"]
            and receipt["sample_rate"] == 44100
            and receipt["total_samples"] == row["segmented_player_samples"],
            "original_settings_identity")
    return receipt


def validate_receipt_source(row, receipt, original, original_plan):
    source = receipt["narration_text"]
    require(receipt.get("plan_sha256") == identity(original_plan)
            and receipt.get("source_sha256") == original_plan["source_sha256"],
            "original_plan_binding")
    require(digest(source.encode()) == receipt["source_sha256"]
            and source.strip("\r\n") + "\n" == original
            and original_plan["source"] == source, "original_source_binding")
    segments, total = receipt["segments"], receipt["total_samples"]
    require(len(segments) == row["original_unit_count"] == len(original_plan["units"])
            and segments[0]["start_sample"] == 0
            and segments[-1]["end_sample"] == total, "original_unit_inventory")
    cursor = previous_sample = 0
    for segment in segments:
        a, b = segment["start_cp"], segment["end_cp"]
        x, y = segment["start_sample"], segment["end_sample"]
        require(type(a) is type(b) is type(x) is type(y) is int
                and a == cursor and a < b <= len(source)
                and source[a:b] == segment["text"]
                and previous_sample <= x < y <= total, "original_unit_coverage")
        cursor, previous_sample = b, y
    require(cursor == len(source), "original_source_coverage")


def audit(config, engine, producer, private, receipts, output):
    require(not os.environ.get("GITHUB_TOKEN") and not os.environ.get("YEBIJUN_AUDIO_WRITE_TOKEN"),
            "network_credentials_in_offline_process")
    # Verify the pinned source implementation before importing it.
    for path, blob in config["engine_file_blobs"].items():
        require(git_blob(bounded_file(engine / path, 2 * 1024**2)) == blob, "engine_code_pin")
    sys.path.insert(0, str((engine / "bora-production").resolve()))
    with quiet():
        import runtime
        import planning
        import rl_pronunciation
        campaign, recipe, original_request, eligible = runtime.config("single_pass")
        require(runtime.identity(recipe) == config["recipe_sha256"]
                and runtime.identity(campaign) == config["campaign_sha256"]
                and original_request["course"] == "RL"
                and set(r["id"] for r in config["lessons"]) <= set(eligible),
                "original_campaign_identity")
        require(recipe["model_revision"] == config["model"]["revision"]
                and recipe["speaker"] == config["model"]["speaker"]
                and recipe["device"] == "cpu" and recipe["dtype"] == "float32",
                "original_model_recipe_identity")
        source_key, media_key = runtime.protected_keys(media=True, profile="single_pass")
        rows = []
        for row in config["lessons"]:
            ident = row["id"]
            original_raw = bounded_file(private / (ident + ".original.txt"), 1024**2)
            corrected_raw = bounded_file(private / (ident + ".corrected.txt"), 1024**2)
            require(len(original_raw) == row["original_bytes"]
                    and digest(original_raw) == row["original_sha256"]
                    and len(corrected_raw) == row["corrected_bytes"]
                    and digest(corrected_raw) == row["corrected_sha256"], "private_source_pin")
            original, corrected = original_raw.decode("utf-8"), corrected_raw.decode("utf-8")
            _, new_spans = source_scope(row, original, corrected)
            original_plan, _ = runtime.course_plan(ident, campaign, source_key, "single_pass")
            receipt = read_receipt(config, row, producer, receipts / ident, media_key)
            validate_receipt_source(row, receipt, original, original_plan)
            require(original_plan["review_unit_count"] == 0
                    and all(not u["review"] and u["reading_mode_verified"]
                            for u in original_plan["units"]), "original_plan_review")
            plan = rl_pronunciation.apply_to_plan(planning.build_plan(ident, corrected))
            require(plan["source_sha256"] == row["corrected_sha256"]
                    and planning.identity(plan) == row["expected_corrected_plan_sha256"],
                    "corrected_plan_identity")
            require(plan["review_unit_count"] == 0
                    and all(not u["review"] and u["reading_mode_verified"]
                            for u in plan["units"]), "corrected_plan_review")
            selected = selected_units(plan, new_spans, row["changes"])
            rows.append({
                "lesson_id": ident,
                "original_source_sha256": row["original_sha256"],
                "corrected_source_sha256": row["corrected_sha256"],
                "original_private_plan_sha256": planning.identity(original_plan),
                "corrected_private_plan_sha256": planning.identity(plan),
                "recipe_sha256": receipt["recipe_sha256"],
                "render_settings_sha256": receipt["render_settings_sha256"],
                "authenticated_original_receipt": True,
                "outside_target_source_bytes_preserved": True,
                "original_review_unit_count": 0,
                "corrected_review_unit_count": 0,
                "corrected_plan_unit_count": len(plan["units"]),
                "corrected_plan_line_paragraph_count": len(plan["paragraphs"]),
                "editorial_paragraph_count": len(new_spans),
                "selected": selected,
                "original_segmented_player_samples": receipt["total_samples"],
                "expected_private_audio_samples": row["private_audio_samples"],
                "private_audio_bytes_read": False,
                "segmented_clock_is_private_mp3_offsets": False,
            })
        del source_key, media_key
    safe = {
        "schema": "exam80-rl-receipt-audit-result/v1",
        "status": "passed",
        "request_sha256": REQUEST_SHA256,
        "request_id": config["request_id"],
        "coordinator_run_id": config["coordinator_run_id"],
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "engine_commit": config["engine_commit"],
        "transport_commit": config["transport_commit"],
        "corrected_source_commit": config["corrected_source_commit"],
        "results": rows,
        "generation_performed": False,
        "asr_performed": False,
        "model_downloaded": False,
        "renderer_instantiated": False,
        "fresh_renderer_settings_verified": False,
        "human_listening": False,
        "generation_authorized_by_this_result": False,
    }
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    (output / "safe-audit.json").write_text(json.dumps(safe, sort_keys=True, indent=2) + "\n")
    print(json.dumps({"status": "rl_receipt_and_plan_audit_passed", "lessons": len(rows),
                      "generation_performed": False, "asr_performed": False}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("fetch-private", "fetch-receipts", "audit"))
    p.add_argument("--engine", type=Path)
    p.add_argument("--producer", type=Path)
    p.add_argument("--private", type=Path)
    p.add_argument("--receipts", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    config = request()
    os.umask(0o077)
    if args.action == "fetch-private":
        fetch_private(config, args.output)
    elif args.action == "fetch-receipts":
        require(args.producer is not None, "producer_required")
        fetch_receipts(config, args.producer, args.output)
    else:
        require(all(x is not None for x in (args.engine, args.producer, args.private, args.receipts)),
                "audit_inputs_required")
        audit(config, args.engine, args.producer, args.private, args.receipts, args.output)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        category = exc.code if isinstance(exc, AuditFailure) else "unexpected_audit_failure"
        print(json.dumps({"status": "blocked", "category": category,
                          "generation_performed": False}), file=sys.stderr)
        raise SystemExit(1) from None
