#!/usr/bin/env python3
"""Gate one real process until its observed identity has been durably registered.

No network, credentials, TTS imports, or worker-state mutation. The coordinator
must register the emitted identity, re-read its CAS, then create gate_request.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def save(path, value):
    raw = json.dumps(value, ensure_ascii=False, indent=2).encode() + b"\n"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("xb") as stream:
        os.chmod(temporary, 0o600)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return hashlib.sha256(raw).hexdigest()


def proc_info(pid):
    raw = Path(f"/proc/{pid}/stat").read_text()
    fields = raw[raw.rfind(")") + 2:].split()
    return {"pid": pid, "state": fields[0], "ppid": int(fields[1]),
            "process_group": int(fields[2]), "session_id": int(fields[3]),
            "proc_start_ticks": int(fields[19])}


def prctl(option, value):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl failed")


def live_group_members(pgid):
    members = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            info = proc_info(int(entry.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if info["process_group"] == pgid and info["state"] not in ("Z", "X"):
            members.append(info)
    return members


def child_main(config_path):
    config = json.loads(Path(config_path).read_text())
    # If the supervisor is lost, the direct child must not keep synthesizing.
    # This setting survives exec; rechecking ppid closes the setup race.
    prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    if os.getppid() != config["supervisor_pid"]:
        return 125
    info = proc_info(os.getpid())
    expected = {"schema": "production303-process-gate/v1", "allow": True,
                "gate_id": config["gate_id"], "boot_id": config["boot_id"],
                "pid": os.getpid(), "proc_start_ticks": info["proc_start_ticks"],
                "command_sha256": config["command_sha256"]}
    deadline = time.monotonic() + config["gate_timeout_seconds"]
    gate = Path(config["gate_path"])
    while time.monotonic() < deadline:
        if gate.exists():
            if gate.is_symlink() or json.loads(gate.read_text()) != expected:
                print("gate_identity_mismatch", file=sys.stderr, flush=True)
                return 125
            save(Path(config["exec_record_path"]), {
                "schema": "production303-process-exec/v1", **info,
                "boot_id": config["boot_id"], "gate_id": config["gate_id"],
                "actual_exec_at": now(), "command_sha256": config["command_sha256"],
                "gate_sha256": hashlib.sha256(gate.read_bytes()).hexdigest()})
            os.execvpe(config["command"][0], config["command"], os.environ.copy())
        time.sleep(0.1)
    print("gate_timeout_without_execution", file=sys.stderr, flush=True)
    return 124


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_child":
        return child_main(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-dir", required=True, type=Path)
    parser.add_argument("--label", required=True)
    parser.add_argument("--gate-timeout-seconds", type=float, default=300)
    parser.add_argument("--kill-grace-seconds", type=float, default=20)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not args.label or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-" for c in args.label):
        parser.error("A safe unique label and a command after -- are required")
    if not (0 < args.gate_timeout_seconds <= 300 and 0 < args.kill_grace_seconds <= 60):
        parser.error("Gate timeout must be 0..300 seconds; kill grace must be 0..60 seconds")
    directory = args.record_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths = {key: directory / f"{args.label}.{suffix}" for key, suffix in (
        ("start", "process-start.json"), ("terminal", "process-terminal.json"),
        ("exec", "process-exec.json"), ("config", "supervisor-config.json"),
        ("gate", "gate.json"), ("log", "process.log"))}
    if any(path.exists() or path.is_symlink() for path in paths.values()):
        raise FileExistsError("Use a new label; existing records are immutable")
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    config = {"schema": "production303-process-supervisor/v1", "label": args.label,
              "supervisor_pid": os.getpid(), "supervisor_proc_start_ticks": proc_info(os.getpid())["proc_start_ticks"],
              "boot_id": boot_id, "gate_id": secrets.token_hex(24), "gate_path": str(paths["gate"]),
              "exec_record_path": str(paths["exec"]), "command": command,
              "command_sha256": hashlib.sha256(canonical(command)).hexdigest(),
              "gate_timeout_seconds": args.gate_timeout_seconds,
              "kill_grace_seconds": args.kill_grace_seconds, "cwd": str(Path.cwd())}
    save(paths["config"], config)
    prctl(36, 1)  # PR_SET_CHILD_SUBREAPER: reap same-group grandchildren after parent exit.
    received = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: received.append((signum, now())))
    process = None
    started, clock = now(), time.monotonic()
    forwarded, error, launch_hash = [], None, None
    code = None
    with paths["log"].open("xb") as log:
        os.chmod(paths["log"], 0o600)
        try:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_child", str(paths["config"])],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            info = proc_info(process.pid)
            if info["process_group"] != process.pid or info["session_id"] != process.pid:
                raise RuntimeError("Child does not own its new process group/session")
            gate_request = {"schema": "production303-process-gate/v1", "allow": True,
                            "gate_id": config["gate_id"], "boot_id": boot_id,
                            "pid": process.pid, "proc_start_ticks": info["proc_start_ticks"],
                            "command_sha256": config["command_sha256"]}
            launch = {"schema": "production303-process-start/v1", "label": args.label,
                      **info, "boot_id": boot_id, "supervisor_pid": os.getpid(),
                      "supervisor_proc_start_ticks": config["supervisor_proc_start_ticks"],
                      "started_at": started, "status": "running_waiting_for_gate",
                      "command": command, "command_sha256": config["command_sha256"],
                      "gate_path": str(paths["gate"]), "gate_request": gate_request,
                      "log_path": str(paths["log"]), "terminal_path": str(paths["terminal"]),
                      "supervisor_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                      "environment_id": None}
            launch_hash = save(paths["start"], launch)
            print(json.dumps({"event": "process_gated", "start_record": str(paths["start"]),
                              "start_record_sha256": launch_hash, "pid": process.pid,
                              "proc_start_ticks": info["proc_start_ticks"], "gate_path": str(paths["gate"])}), flush=True)
            deadline = None
            killed = False
            while True:
                # WNOWAIT keeps the group leader PID reserved until every live
                # same-group process has stopped; no signal can hit a reused PGID.
                ended = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                members = live_group_members(process.pid)
                if received and deadline is None:
                    sig = received[0][0]
                    os.killpg(process.pid, sig)
                    forwarded.append({"signal": sig, "at": now(), "reason": "supervisor_signal"})
                    deadline = time.monotonic() + args.kill_grace_seconds
                if ended is not None and not members:
                    break
                if ended is not None and deadline is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    forwarded.append({"signal": int(signal.SIGTERM), "at": now(), "reason": "remaining_owned_group"})
                    deadline = time.monotonic() + args.kill_grace_seconds
                if deadline is not None and time.monotonic() >= deadline and not killed:
                    os.killpg(process.pid, signal.SIGKILL)
                    forwarded.append({"signal": int(signal.SIGKILL), "at": now(), "reason": "grace_expired"})
                    killed = True
                time.sleep(0.1)
            code = process.wait()
        except BaseException as exc:
            error = type(exc).__name__
            if process is not None:
                # This is only the group created above; never pkill or a name match.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                code = process.wait()
                while live_group_members(process.pid):
                    time.sleep(0.1)
        finally:
            if process is not None:
                while True:
                    try:
                        reaped, _ = os.waitpid(-process.pid, os.WNOHANG)
                        if reaped == 0:
                            break
                    except ChildProcessError:
                        break
                terminal = {"schema": "production303-process-terminal/v1", "label": args.label,
                    "pid": process.pid, "process_group": process.pid, "boot_id": boot_id,
                    "proc_start_ticks": info.get("proc_start_ticks") if "info" in locals() else None,
                    "started_at": started, "ended_at": now(), "exit_code": code,
                    "exit_signal": -code if isinstance(code, int) and code < 0 else None,
                    "status": "cancelled" if received else "completed" if code == 0 and error is None else "failed",
                    "process_wait_returned": code is not None,
                    "all_owned_group_processes_terminal": not live_group_members(process.pid),
                    "actual_command_exec_record_present": paths["exec"].is_file(),
                    "start_record_sha256": launch_hash, "command_sha256": config["command_sha256"],
                    "forwarded_signals": forwarded, "received_signals": received,
                    "elapsed_seconds": round(time.monotonic() - clock, 3), "error_type": error,
                    "log_path": str(paths["log"]), "log_sha256": hashlib.sha256(paths["log"].read_bytes()).hexdigest()}
                save(paths["terminal"], terminal)
                print(json.dumps({"event": "process_terminal", "terminal_record": str(paths["terminal"]),
                                  "status": terminal["status"], "exit_code": code}), flush=True)
    return code if isinstance(code, int) and 0 <= code <= 255 else 1


if __name__ == "__main__":
    raise SystemExit(main())
