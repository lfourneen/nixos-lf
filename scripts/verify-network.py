#!/usr/bin/env python3
"""Run component checks against recorded or frozen inputs and archive evidence."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


INPUT_DIRS = ("home", "system", "tests", "overlays", "scripts", "maintenance", "local-data")
INPUT_FILES = ("flake.nix", "flake.lock", ".sops.yaml")
EPHEMERAL_DIRS = {"__pycache__", ".direnv", ".git"}
EPHEMERAL_NAMES = {"result", ".DS_Store", ".dns-blocklist.lock"}
EPHEMERAL_SUFFIXES = (".pyc", ".pyo", ".swp", "~", ".bak")
CHECK_SYSTEM = "x86_64-linux"
LIGHT_CHECKS = frozenset(("proxy-regressions", "proxy-routing", "proxy-control",
                         "proxy-source", "proxy-refresh", "proxy-validation-tools"))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture(args, cwd, timeout=None):
    try:
        result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=False,
                                timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_output(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def skip_ephemeral(name, is_dir):
    if is_dir:
        return name in EPHEMERAL_DIRS
    return (name in EPHEMERAL_NAMES or name.startswith("result-")
            or name.endswith(EPHEMERAL_SUFFIXES))


def file_manifest(root):
    """Return a deterministic content manifest of all flake build inputs."""
    entries = []
    for dirname in INPUT_DIRS:
        base = root / dirname
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = sorted(name for name in dirnames
                                 if not skip_ephemeral(name, True))
            for name in dirnames[:]:
                path = Path(dirpath) / name
                if path.is_symlink():
                    entries.append({"path": path.relative_to(root).as_posix(),
                                    "type": "symlink", "target": os.readlink(path)})
                    dirnames.remove(name)
            for name in sorted(filenames):
                if skip_ephemeral(name, False):
                    continue
                path = Path(dirpath) / name
                rel = path.relative_to(root).as_posix()
                if path.is_symlink():
                    entries.append({"path": rel, "type": "symlink",
                                    "target": os.readlink(path)})
                elif path.is_file():
                    stat = path.stat()
                    entries.append({
                        "path": rel,
                        "type": "file",
                        "size": stat.st_size,
                        "sha256": sha256_file(path),
                        "executable": bool(stat.st_mode & 0o111),
                    })
                else:
                    entries.append({"path": rel, "type": "other"})
    for name in INPUT_FILES:
        path = root / name
        if path.is_symlink():
            entries.append({"path": name, "type": "symlink",
                            "target": os.readlink(path)})
        elif path.is_file():
            stat = path.stat()
            entries.append({"path": name, "type": "file", "size": stat.st_size,
                            "sha256": sha256_file(path),
                            "executable": bool(stat.st_mode & 0o111)})
        else:
            entries.append({"path": name, "type": "missing"})
    entries.sort(key=lambda entry: entry["path"])
    return entries


def manifest_sha256(entries):
    payload = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    return sha256_bytes(payload)


def collect_inputs(root):
    commit = capture(["git", "rev-parse", "HEAD"], root)
    diff = git_output(root, "diff", "HEAD", "--binary")
    entries = file_manifest(root)
    manifest_hash = manifest_sha256(entries)
    tracked = {name for name in git_output(root, "ls-files", "-z")
               .decode("utf-8", "surrogateescape").split("\0") if name}
    untracked = sorted(entry["path"] for entry in entries
                       if entry["type"] != "missing" and entry["path"] not in tracked)
    lock = root / "flake.lock"
    lock_data = lock.read_bytes() if lock.is_file() else None
    lock_hash = sha256_bytes(lock_data) if lock_data is not None else None
    lock_entry = next(entry for entry in entries if entry["path"] == "flake.lock")
    if lock_entry["type"] == "file" and lock_entry["sha256"] != lock_hash:
        raise RuntimeError("flake.lock changed while recording the inputs")
    diff_hash = sha256_bytes(diff)
    input_hash = sha256_bytes("\0".join([
        commit or "", diff_hash, manifest_hash, lock_hash or "",
    ]).encode())
    return {
        "commit": commit,
        "diff_sha256": diff_hash,
        "manifest_sha256": manifest_hash,
        "lock_sha256": lock_hash,
        "input_sha256": input_hash,
        "untracked_build_inputs": untracked,
        "files": entries,
        "diff": diff,
        "lock_data": lock_data,
    }


def input_view(inputs):
    return {key: inputs[key] for key in
            ("commit", "diff_sha256", "manifest_sha256", "lock_sha256", "input_sha256")}


def live_identity(inputs):
    return {"kind": "live", **input_view(inputs)}


def frozen_identity(root):
    manifest_hash = manifest_sha256(file_manifest(root))
    return {"kind": "frozen", "manifest_sha256": manifest_hash,
            "input_sha256": manifest_hash}


def export_frozen(root, inputs, destination):
    """Materialize the recorded input as HEAD + diff + untracked build inputs."""
    archive = git_output(root, "archive", "--format=tar", inputs["commit"])
    subprocess.run(["tar", "-xf", "-", "-C", str(destination)],
                   input=archive, check=True)
    diff = inputs["diff"]
    if diff:
        result = subprocess.run(
            ["git", "apply", "--binary", "--whitespace=nowarn", "-"],
            cwd=destination, input=diff, capture_output=True, check=False)
        if result.returncode != 0:
            raise RuntimeError("git apply failed: "
                               + result.stderr.decode("utf-8", "replace").strip())
    untracked = set(inputs["untracked_build_inputs"])
    for entry in inputs["files"]:
        rel = entry["path"]
        if rel not in untracked:
            continue
        source = root / rel
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry["type"] == "symlink":
            os.symlink(entry["target"], target)
        elif entry["type"] == "file":
            shutil.copy2(source, target)
        else:
            raise RuntimeError("cannot export untracked input: " + rel)
    exported = file_manifest(destination)
    if exported != inputs["files"]:
        expected = {entry["path"]: entry for entry in inputs["files"]}
        actual = {entry["path"]: entry for entry in exported}
        differing = sorted(set(expected) ^ set(actual)
                           | {name for name in set(expected) & set(actual)
                              if expected[name] != actual[name]})
        raise RuntimeError("frozen input does not match the recorded manifest: "
                           + ", ".join(differing[:10]))


def write_private(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o600)


def write_json(path, data):
    write_private(path, (json.dumps(data, indent=2) + "\n").encode())


def evaluate_checks(root, checks, offline, timeout, *, strict=False):
    names = " ".join(json.dumps(name, ensure_ascii=False).replace("${", r"\${") for name in checks)
    value = "metadata" if strict else "if builtins.hasAttr name checks && attempt.success then attempt.value else null"
    expression = """checks: builtins.listToAttrs (map (name:
      let
        check = checks.${name};
        defaults = check.meta.outputsToInstall or [];
        outputs = if check.outputSpecified or false then [ check.outputName ]
          else if defaults == [] then [ "out" ] else defaults;
        metadata = {
          inherit outputs;
          derivation = check.drvPath;
          output_path = check.outPath;
          output_paths = map (output: check.${output}.outPath) outputs;
        };
        attempt = builtins.tryEval (builtins.deepSeq metadata metadata);
      in {
        inherit name;
        value = """ + value + """;
      }) [ """ + names + " ])"
    try:
        result = subprocess.run(["nix", "eval", *offline, "--no-write-lock-file", "--json",
                                 f".#checks.{CHECK_SYSTEM}", "--apply", expression],
                                cwd=root, text=True, capture_output=True, check=False, timeout=timeout)
    except OSError as error:
        return None, str(error)
    except subprocess.TimeoutExpired:
        return None, "check evaluation timed out"
    if result.returncode:
        return {}, result.stderr or f"nix eval exited with {result.returncode}"
    try:
        metadata = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, "nix eval returned invalid JSON"
    if not isinstance(metadata, dict):
        return None, "nix eval returned invalid check metadata"
    for value in metadata.values():
        if value is None:
            continue
        if not isinstance(value, dict):
            return None, "nix eval returned invalid check metadata"
        outputs = value.get("outputs")
        paths = value.get("output_paths")
        if (not isinstance(value.get("derivation"), str) or not isinstance(value.get("output_path"), str)
                or not isinstance(outputs, list) or not outputs or not isinstance(paths, list)
                or len(outputs) != len(paths) or not all(isinstance(item, str) and item for item in outputs + paths)):
            return None, "nix eval returned invalid check metadata"
    return metadata, ""


def check_metadata(root, checks, offline, timeout):
    selected, error = evaluate_checks(root, checks, offline, timeout)
    if selected is None:
        return {}, dict.fromkeys(checks, error)
    errors = {}
    for check in checks:
        if selected.get(check) is not None:
            continue
        # An evaluation error in one check should preserve the others and its log.
        result, detail = evaluate_checks(root, [check], offline, timeout, strict=True)
        if result and check in result:
            selected[check] = result[check]
        else:
            errors[check] = detail or error or "check evaluation failed"
    metadata = {name: value for name, value in selected.items() if value is not None}
    paths = sorted({path for value in metadata.values() for path in value["output_paths"]})
    invalid = (capture(["nix-store", "--check-validity", "--print-invalid", *paths], root, timeout)
               if paths else None)
    unknown = set(invalid.splitlines()) if invalid is not None else set()
    for value in metadata.values():
        value["output_was_valid_before"] = None if invalid is None else unknown.isdisjoint(value["output_paths"])
    return metadata, errors


def light_workers(meminfo=Path("/proc/meminfo")):
    try:
        cpus = len(os.sched_getaffinity(0))
        available = next(int(line.split()[1]) for line in meminfo.read_text().splitlines()
                         if line.startswith("MemAvailable:"))
    except (OSError, ValueError, StopIteration):
        return 1
    # Leave room for the desktop and for cold dependencies of the small checks.
    return 2 if cpus >= 2 and available >= 4 * 1024 ** 2 else 1


def build_check(root, archive, name, metadata, evaluation_error, offline, timeout, cores):
    log_path = archive / (name + ".log")
    if metadata is None:
        write_private(log_path, (evaluation_error + "\n").encode())
        return {"status": "failed", "error": "evaluation-failed", "build_kind": "unknown"}
    record = {key: value for key, value in metadata.items() if key != "outputs"}
    start = time.monotonic()
    target = metadata["derivation"] + "^" + ",".join(metadata["outputs"])
    print("Checking " + name, flush=True)
    with log_path.open("wb") as log:
        try:
            result = subprocess.run(["nix", "build", "-L", *offline, "--no-write-lock-file",
                                     "--no-link", "--json", "--max-jobs", "1", "--cores", str(cores), target],
                                    cwd=root, stdout=subprocess.PIPE, stderr=log, timeout=timeout, check=False)
            record["exit_code"] = result.returncode
            record["status"] = "passed" if result.returncode == 0 else "failed"
            if result.returncode == 0:
                outputs = json.loads(result.stdout)
                if (not isinstance(outputs, list) or len(outputs) != 1 or not isinstance(outputs[0], dict)
                        or outputs[0].get("drvPath") != metadata["derivation"]
                        or not isinstance(outputs[0].get("outputs"), dict)
                        or not set(metadata["outputs"]) <= outputs[0]["outputs"].keys()):
                    record.update(status="failed", error="build-output-differs")
                else:
                    record["outputs"] = outputs
        except FileNotFoundError:
            record.update(status="environment-unavailable", error="nix-missing")
        except subprocess.TimeoutExpired:
            record.update(status="failed", error="timeout")
        except json.JSONDecodeError:
            record.update(status="failed", error="invalid-build-output")
    record["seconds"] = round(time.monotonic() - start, 3)
    if metadata["output_was_valid_before"] is True:
        record["build_kind"] = "already-valid"
    elif record["status"] == "passed":
        record["build_kind"] = "built"
    else:
        record["build_kind"] = "unknown"
    return record


def runtime_verification(runtime=Path("/run"), proc=Path("/proc"), maximum=330):
    """Require a fresh successful verdict for the active boot and policy."""
    try:
        verdict = json.loads((runtime / "netsec/state.json").read_text())
        policy = json.loads((runtime / "proxy-mode/state.json").read_text())
        boot = (proc / "sys/kernel/random/boot_id").read_text().strip()
        now = float((proc / "uptime").read_text().split()[0])
        stamp = verdict.get("monotonic_seconds")
        version = policy.get("policy_version", policy.get("version"))
        reasons = []
        if verdict.get("result") != "ok":
            reasons.append("nftables result is not ok")
        if type(version) is not int or type(verdict.get("version")) is not int or verdict.get("version") != version:
            reasons.append("policy generation mismatch")
        if verdict.get("boot_id") != boot:
            reasons.append("boot mismatch")
        if not isinstance(stamp, (int, float)) or not 0 <= now - stamp <= maximum:
            reasons.append("stale verification")
        return {"ok": not reasons, "reasons": reasons, "verdict": verdict,
                "policy_version": version}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        return {"ok": False, "reasons": ["runtime evidence unavailable: " + str(error)]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--allow-untracked", action="store_true",
                        help="include untracked build inputs and mark them accepted")
    parser.add_argument("--frozen", action="store_true",
                        help="copy the exact input to a private temporary directory")
    parser.add_argument("--runtime-verification", action="store_true",
                        help="also require fresh nftables JSON evidence from this host")
    args = parser.parse_args()
    os.umask(0o077)

    root = Path(__file__).resolve().parents[1]
    inventory = json.loads(
        (root / "system/config/network/maintenance/sources.json").read_text()
    )["components"]
    selected = sorted(inventory) if args.all else args.component
    if not selected or any(name not in inventory for name in selected):
        parser.error("choose --all or --component from: " + ", ".join(sorted(inventory)))
    checks = sorted({check for name in selected for check in inventory[name]["checks"]})
    if args.plan:
        print(json.dumps({"components": selected, "checks": checks}, indent=2))
        return 0

    archive = args.archive or root / "audit/validation" / time.strftime("%Y%m%d-%H%M%S")
    archive.mkdir(parents=True, exist_ok=False)
    os.chmod(archive, 0o700)
    results_path = archive / "results.json"

    try:
        inputs = collect_inputs(root)
    except (OSError, RuntimeError) as error:
        write_json(results_path, {"schema": 2, "status": "input-error",
                                  "error": str(error), "components": selected,
                                  "checks": [{"name": name, "status": "not-run"}
                                             for name in checks]})
        print(str(results_path), flush=True)
        return 2

    manifest = {
        "schema": 2,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        **input_view(inputs),
        "untracked_build_inputs": inputs["untracked_build_inputs"],
        "untracked_build_inputs_accepted": bool(args.allow_untracked),
        "frozen": bool(args.frozen or (args.allow_untracked and inputs["untracked_build_inputs"])),
        "host_kernel": capture(["uname", "-r"], root),
        "nix": capture(["nix", "--version"], root),
        "components": selected,
        "checks": [{"name": name, "status": "not-run"} for name in checks],
        "input_changed": False,
    }
    if inputs["lock_data"] is not None:
        write_private(archive / "flake.lock", inputs["lock_data"])
    write_json(results_path, manifest)

    if inputs["untracked_build_inputs"] and not args.allow_untracked:
        manifest.update({
            "status": "rejected",
            "error": "untracked build inputs are part of the flake input; add them "
                     "to Git or pass --allow-untracked",
        })
        write_json(results_path, manifest)
        print("untracked build inputs: " + ", ".join(inputs["untracked_build_inputs"]),
              file=sys.stderr)
        print(str(results_path), flush=True)
        return 2

    frozen_dir = None
    run_root = root
    if manifest["frozen"]:
        frozen_root = Path(tempfile.mkdtemp(prefix="nixos-lf-frozen-"))
        frozen_root.chmod(0o700)
        try:
            export_frozen(root, inputs, frozen_root)
        except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
            shutil.rmtree(frozen_root, ignore_errors=True)
            manifest.update({"status": "frozen-export-failed", "error": str(error)})
            write_json(results_path, manifest)
            print(str(results_path), flush=True)
            return 2
        frozen_dir = frozen_root
        run_root = frozen_root
        baseline_identity = {"kind": "frozen", "manifest_sha256": inputs["manifest_sha256"],
                             "input_sha256": inputs["manifest_sha256"]}
        manifest["frozen_input"] = baseline_identity
    else:
        baseline_identity = live_identity(inputs)

    offline = [] if args.online else ["--offline"]
    packages = capture(
        ["nix", "eval", *offline, "--no-write-lock-file", "--json",
         ".#nixosConfigurations.lfour.config",
         "--apply", "c: { kernel = c.boot.kernelPackages.kernel.version; "
                     "mihomo = c.my.proxy.managedCore.version; "
                     "gost = c.my.proxy.gostPackage.version; "
                     "unbound = c.services.unbound.package.version; }"],
        run_root, args.timeout)
    try:
        manifest["packages"] = json.loads(packages) if packages else {"status": "unavailable"}
    except json.JSONDecodeError:
        manifest["packages"] = {"status": "unavailable"}
    write_json(results_path, manifest)

    failure = None
    try:
        def identity():
            return frozen_identity(run_root) if frozen_dir else live_identity(collect_inputs(root))

        evaluation_start = time.monotonic()
        metadata, errors = check_metadata(run_root, checks, offline, args.timeout)
        observed = identity()
        manifest["evaluation_seconds"] = round(time.monotonic() - evaluation_start, 3)
        if observed != baseline_identity:
            manifest.update(status="input-changed", input_changed=True,
                            error="input changed during evaluation")
        else:
            manifest["input_binding"] = "evaluated-derivations"
            records = manifest["checks"]
            light = [record for record in records if record["name"] in LIGHT_CHECKS]
            workers = min(light_workers(), len(light))
            manifest["light_workers"] = max(1, workers)

            def build(record, cores):
                check = record["name"]
                return build_check(run_root, archive, check, metadata.get(check), errors.get(check, ""),
                                   offline, args.timeout, cores)

            def publish(record, result):
                record.update(result, input_before_sha256=observed["input_sha256"],
                              build_input_sha256=observed["input_sha256"])
                write_json(results_path, manifest)

            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    jobs = {executor.submit(build, record, 1): record for record in light}
                    for job in as_completed(jobs):
                        publish(jobs[job], job.result())
                records = [record for record in records if record["name"] not in LIGHT_CHECKS]
            for record in records:
                publish(record, build(record, 2))

        final = identity()
        manifest["final_input_sha256"] = final["input_sha256"]
        if final != baseline_identity:
            manifest.update(status="input-changed", input_changed=True)
        for record in manifest["checks"]:
            if record["status"] == "not-run":
                continue
            record["input_after_sha256"] = final["input_sha256"]
            if manifest["input_changed"]:
                record.update(build_status=record["status"], status="input-changed",
                              error="input changed during the check batch")
        if frozen_dir:
            try:
                source_after = collect_inputs(root)
                manifest["source_input_changed"] = (
                    source_after["input_sha256"] != inputs["input_sha256"])
            except (OSError, RuntimeError):
                manifest["source_input_changed"] = None
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        failure = error
        manifest["status"] = "error"
        manifest["error"] = str(error)
        write_json(results_path, manifest)
    finally:
        if frozen_dir is not None:
            shutil.rmtree(frozen_dir, ignore_errors=True)

    manifest["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if args.runtime_verification:
        manifest["runtime_verification"] = runtime_verification()
    write_json(results_path, manifest)
    print(str(results_path), flush=True)
    passed = (failure is None and not manifest["input_changed"]
              and manifest.get("runtime_verification", {"ok": True})["ok"]
              and all(record.get("status") == "passed" for record in manifest["checks"]))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
