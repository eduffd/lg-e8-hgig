#!/usr/bin/env python3
import argparse
import contextlib
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import e8_hgig
import hgig_patch
import tv_model as tm

SH = shutil.which("sh")
if SH is None and os.name == "nt":
    for candidate in (
        r"C:\Program Files\Git\usr\bin\sh.exe",
        r"C:\Program Files\Git\bin\sh.exe",
    ):
        if os.path.exists(candidate):
            SH = candidate
            break
SH = SH or "sh"

SCENARIOS = (
    "fresh",
    "clean",
    "patch-fail",
    "pending",
    "disabled",
    "invalid-manifest",
    "missing-manifest",
)

LUNA_SEND = """#!/bin/sh
state=${FAKE_STATE:?}
uri=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-f" ]; then uri=$a; fi
  prev=$a
done
printf 'luna %s\\n' "$*" >> "$state/luna.log"
case "$uri" in
  luna://com.webos.applicationManager/getForegroundAppInfo)
    printf '{"returnValue":true,"appId":"%s"}\\n' "${FAKE_ORIGINAL:-com.webos.app.hdmi1}"
    ;;
  luna://com.webos.settingsservice/getSystemSettings)
    printf '{"returnValue":true,"input":"%s","dimension":{"input":"%s"}}\\n' "${FAKE_SETTINGS_INPUT:-hdmi2}" "${FAKE_SETTINGS_INPUT:-hdmi2}"
    ;;
  *)
    printf '{"returnValue":true}\\n'
    ;;
esac
exit 0
"""

PYTHON_FAKE = """#!/bin/sh
state=${FAKE_STATE:?}
proc=${FAKE_PROC:?}
pid=${FAKE_TVPID:-4000}
printf 'python2 %s\\n' "$*" >> "$state/python.log"
case "$2" in
  check)
    [ -f "$state/patched" ] && exit 0
    exit 1
    ;;
  ensure)
    if [ -f "$state/ensure_fail" ]; then
      echo "forced failure" >&2
      exit 1
    fi
    touch "$state/patched"
    mkdir -p "$proc/$pid"
    printf '%s\\n' "${FAKE_TARGET:?}" > "$proc/$pid/target"
    printf '00010000-01510000 r-xp 00000000 b3:35 1709 %s\\n01510000-01512000 r-xp 04c2a000 b3:35 1709 %s\\n' "${FAKE_TARGET:?}" "${FAKE_TARGET:?}" > "$proc/$pid/maps"
    exit 0
    ;;
esac
exit 1
"""

ID_FAKE = """#!/bin/sh
echo 0
"""

READLINK_FAKE = """#!/bin/sh
target=${1:-}
case "$target" in
  */exe)
    dir=${target%/exe}
    if [ -f "$dir/exe_target" ]; then
      cat "$dir/exe_target"
      exit 0
    fi
    ;;
esac
PATH=/usr/bin:/bin
export PATH
exec readlink "$@"
"""

FAKE_SHELL = r"""
initctl() (
  state=${FAKE_STATE:?}
  printf 'initctl %s\n' "$*" >> "$state/calls.log"
  case "$1" in
    restart)
      : > "$state/restarted_$2"
      ;;
    stop)
      if [ "$2" = "tvservice" ]; then
        printf 'initctl-stop-tvservice\n' >> "$state/calls.log"
        for p in "${FAKE_PROC:?}"/[0-9]*; do
          if [ -f "$p/target" ]; then
            read -r t < "$p/target"
            if [ "$t" = "${FAKE_TARGET:?}" ]; then
              rm -f "$p/target"
            fi
          fi
        done
      fi
      ;;
    start)
      if [ "$2" = "tvservice" ]; then
        printf 'initctl-start-tvservice\n' >> "$state/calls.log"
        mkdir -p "${FAKE_PROC:?}/5001"
        printf '%s\n' "${FAKE_TARGET:?}" > "${FAKE_PROC:?}/5001/target"
        printf '00010000-01510000 r-xp 00000000 b3:35 1709 %s\n01510000-01512000 r-xp 04c2a000 b3:35 1709 %s\n' "${FAKE_TARGET:?}" "${FAKE_TARGET:?}" > "${FAKE_PROC:?}/5001/maps"
      fi
      ;;
  esac
)

mount() (
  state=${FAKE_STATE:?}
  printf 'mount %s\n' "$*" >> "$state/calls.log"
  if [ "$1" = "--bind" ]; then
    printf '1 1 0:1 %s %s rw - ext4 ext4 rw\n' "$2" "$3" >> "${LG_E8_MOUNTINFO:?}"
    printf '1 1 0:1 %s %s rw - ext4 ext4 rw\n' "$2" "${FAKE_REMOTE_ROOT:?}$3" >> "${LG_E8_MOUNTINFO:?}"
  fi
)

umount() (
  state=${FAKE_STATE:?}
  printf 'umount %s\n' "$*" >> "$state/calls.log"
  dest=$1
  case "$dest" in
    "${FAKE_REMOTE_ROOT}"*) mapped=$dest ;;
    *) mapped="${FAKE_REMOTE_ROOT}$dest" ;;
  esac
  grep -v -F " $dest " "${LG_E8_MOUNTINFO:?}" | grep -v -F " $mapped " > "${LG_E8_MOUNTINFO:?}.tmp" || true
  mv -f "${LG_E8_MOUNTINFO:?}.tmp" "${LG_E8_MOUNTINFO:?}"
)

sleep() {
  printf 'sleep %s\n' "$1" >> "${FAKE_STATE:?}/calls.log"
  wait
}

sha256sum() {
  n=$#
  i=0
  while [ "$i" -lt "$n" ]; do
    p=$1
    shift
    case "$p" in
      /*)
        if [ ! -e "$p" ] && [ -e "${FAKE_REMOTE_ROOT:?}$p" ]; then
          p="${FAKE_REMOTE_ROOT}$p"
        fi
        ;;
    esac
    set -- "$@" "$p"
    i=$((i + 1))
  done
  command sha256sum "$@"
}
"""


def fail(message):
    print("error: %s" % message, file=sys.stderr)
    raise SystemExit(1)


def sh_path(path):
    path = pathlib.Path(path).resolve()
    if os.name == "nt":
        posix = path.as_posix()
        return "/" + path.drive[0].lower() + posix[2:]
    return str(path)


def write_bytes(path, data, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mode is not None:
        os.chmod(path, mode)


def write_text(path, text, mode=None):
    write_bytes(path, text.encode("utf-8"), mode)


def read_text(path):
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def normalize_lf(data):
    return data.replace(b"\r\n", b"\n")


def runs_dir():
    configured = os.environ.get("LG_E8_VERIFY_DIR")
    if configured:
        return pathlib.Path(configured).expanduser().resolve()
    return pathlib.Path(tempfile.gettempdir()) / "lg-e8-verify"


def validate_run_id(run_id):
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        fail("run id must contain only letters, digits, dot, underscore, or hyphen")


def run_paths(run_dir):
    instance = run_dir / "instance"
    remote = instance / "remote"
    return {
        "instance": instance,
        "remote": remote,
        "base": remote / tm.BASE.lstrip("/"),
        "webosbrew": remote / tm.WEBOSBREW_DIR.lstrip("/"),
        "hook": remote / tm.HOOK.lstrip("/"),
        "proc": remote / "proc",
        "mountinfo": remote / "proc" / "self" / "mountinfo",
        "fakebin": instance / "fakebin",
        "state": instance / "state",
        "evidence": run_dir / "evidence",
    }


def remote_mapping(run_dir):
    paths = run_paths(run_dir)
    remote = paths["remote"]
    return {
        tm.SETTINGS_APP: sh_path(remote / tm.SETTINGS_APP.lstrip("/")),
        tm.TVSERVICE_ARTIFACT.destination: sh_path(
            remote / tm.TVSERVICE_ARTIFACT.destination.lstrip("/")
        ),
        tm.BASE: sh_path(paths["base"]),
        tm.WEBOSBREW_DIR: sh_path(paths["webosbrew"]),
        "/etc/palm": sh_path(remote / "etc" / "palm"),
        "/proc": sh_path(paths["proc"]),
    }


def rewrite_remote_script(script, mapping):
    pattern = re.compile(
        "|".join(re.escape(key) for key in sorted(mapping, key=len, reverse=True))
    )
    return pattern.sub(lambda match: mapping[match.group(0)], script)


def load_instance(run_id):
    validate_run_id(run_id)
    run_dir = runs_dir() / run_id
    if not (run_dir / "meta.json").is_file():
        fail("unknown run %s; launch it first" % run_id)
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    return run_dir, meta


def write_evidence(run_dir, prefix, label, text):
    evidence_dir = run_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        path = evidence_dir / ("%s-%d-%s.txt" % (prefix, index, label))
        if not path.exists():
            write_text(path, text)
            return path
        index += 1


def seed_instance(run_dir, scenario):
    paths = run_paths(run_dir)
    remote = paths["remote"]
    base = paths["base"]
    state = paths["state"]
    fakebin = paths["fakebin"]
    proc = paths["proc"]
    installed = scenario != "clean"

    paths["evidence"].mkdir(parents=True, exist_ok=True)
    for directory in (
        paths["webosbrew"] / "init.d",
        state,
        fakebin,
        proc / "4000",
        proc / "self",
        remote / "mnt" / "lg" / "tvservice" / "lgapp",
        remote / "etc" / "palm",
        remote / tm.SETTINGS_APP.lstrip("/"),
    ):
        directory.mkdir(parents=True, exist_ok=True)

    write_text(fakebin / "luna-send", LUNA_SEND, 0o755)
    write_text(fakebin / "python2", PYTHON_FAKE, 0o755)
    write_text(fakebin / "id", ID_FAKE, 0o755)
    write_text(fakebin / "readlink", READLINK_FAKE, 0o755)
    write_text(
        paths["webosbrew"] / "startup.sh",
        "#!/bin/sh\n# fake webOS Brew startup runner\n",
        0o755,
    )
    write_text(paths["mountinfo"], "")

    target = tm.TVSERVICE_ARTIFACT.destination
    mapping = remote_mapping(run_dir)
    write_text(proc / "4000" / "target", target + "\n")
    write_text(proc / "4000" / "exe_target", mapping[target] + "\n")
    write_text(
        proc / "4000" / "maps",
        "00010000-01510000 r-xp 00000000 b3:35 1709 %s\n" % mapping[target],
    )
    (remote / target.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
    write_bytes(remote / target.lstrip("/"), b"stock tvservice placeholder\n", 0o755)

    ui_payloads = {}
    for artifact in tm.UI_ARTIFACTS:
        name = artifact.source.rsplit("/", 1)[-1]
        payload = ("%s synthetic patched settings placeholder\n" % name).encode("ascii")
        ui_payloads[name] = payload
        dest = remote / artifact.destination.lstrip("/")
        if installed:
            write_bytes(dest, payload)
        else:
            write_bytes(dest, ("%s stock settings placeholder\n" % name).encode("ascii"))

    if installed:
        base.mkdir(parents=True, exist_ok=True)
        for artifact in tm.UI_ARTIFACTS:
            name = artifact.source.rsplit("/", 1)[-1]
            write_bytes(base / artifact.source, ui_payloads[name])
        tv_payload = b"#!/bin/sh\necho patched-tvservice\n"
        write_bytes(base / tm.TVSERVICE_ARTIFACT.source, tv_payload, 0o755)
        write_text(
            base / tm.TVSERVICE_SHA256_FILE,
            hashlib.sha256(tv_payload).hexdigest() + "\n",
        )
        write_bytes(base / tm.STARTUP_SCRIPT, normalize_lf((ROOT / tm.STARTUP_SCRIPT).read_bytes()), 0o755)
        write_bytes(
            base / tm.INJECT_SCRIPT,
            normalize_lf((ROOT / tm.INJECT_SCRIPT).read_bytes()),
        )
        write_bytes(
            base / tm.PATCH_MANIFEST_NAME,
            hgig_patch.render_patch_manifest().encode("ascii"),
        )
        write_bytes(base / tm.MANIFEST_NAME, tm.render_manifest().encode("ascii"))
        write_text(
            paths["hook"],
            "#!/bin/sh\nexec /bin/sh %s/%s\n" % (tm.BASE, tm.STARTUP_SCRIPT),
            0o755,
        )

        if scenario == "patch-fail":
            write_text(state / "ensure_fail", "1\n")
        elif scenario == "pending":
            write_text(base / ".apply-pending", "2026-12-16 00:00:00\n")
            first = tm.UI_ARTIFACTS[0]
            write_text(
                paths["mountinfo"],
                "1 1 0:1 %s %s rw - ext4 ext4 rw\n"
                % (sh_path(base / first.source), first.destination),
            )
        elif scenario == "disabled":
            write_text(base / ".disabled", "")
        elif scenario == "invalid-manifest":
            manifest = tm.render_manifest().replace("\n", "\r\n").encode("ascii")
            write_bytes(base / tm.MANIFEST_NAME, manifest)
        elif scenario == "missing-manifest":
            (base / tm.MANIFEST_NAME).unlink()


def startup_sha256(path):
    return hashlib.sha256(normalize_lf(path.read_bytes())).hexdigest()


def git_head():
    result = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def shell_ok(argv):
    result = subprocess.run([SH, "-c", argv[0], "sh", argv[1]], capture_output=True, text=True)
    return result.returncode == 0


def cmd_launch(args):
    validate_run_id(args.run_id)
    root = runs_dir()
    run_dir = root / args.run_id
    if run_dir.exists():
        fail("run %s already exists; choose a new run id" % args.run_id)
    root.mkdir(parents=True, exist_ok=True)
    seed_instance(run_dir, args.scenario)
    paths = run_paths(run_dir)
    staged = paths["base"] / tm.STARTUP_SCRIPT
    meta = {
        "run_id": args.run_id,
        "scenario": args.scenario,
        "repo_root": str(ROOT),
        "repo_head": git_head(),
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "startup_sha256": startup_sha256(staged) if staged.exists() else None,
    }
    write_text(run_dir / "meta.json", json.dumps(meta, indent=2) + "\n")
    print("run_id: %s" % args.run_id)
    print("scenario: %s" % args.scenario)
    print("run_dir: %s" % run_dir)
    print("evidence_dir: %s" % paths["evidence"])
    print("next: python3 .claude/skills/verify/tvctl.py doctor --run-id %s" % args.run_id)


def cmd_doctor(args):
    run_dir, meta = load_instance(args.run_id)
    paths = run_paths(run_dir)
    problems = []

    if meta.get("repo_root") != str(ROOT):
        problems.append("run belongs to another checkout: %s" % meta.get("repo_root"))
    if not paths["evidence"].is_dir():
        problems.append("missing evidence directory")
    for name in ("luna-send", "python2", "id", "readlink"):
        if not (paths["fakebin"] / name).is_file():
            problems.append("missing fakebin/%s" % name)
    if not paths["mountinfo"].is_file():
        problems.append("missing fake mountinfo")
    if not (paths["webosbrew"] / "startup.sh").is_file():
        problems.append("missing fake webOS Brew startup.sh")

    installed = meta["scenario"] != "clean"
    if installed:
        base = paths["base"]
        staged = base / tm.STARTUP_SCRIPT
        if not staged.is_file():
            problems.append("missing installed startup.sh")
        else:
            if not shell_ok(["sh -n \"$1\"", sh_path(staged)]):
                problems.append("installed startup.sh fails sh -n")
            if startup_sha256(ROOT / tm.STARTUP_SCRIPT) != meta.get("startup_sha256"):
                problems.append("startup.sh changed since launch; relaunch this run")
            elif startup_sha256(staged) != meta.get("startup_sha256"):
                problems.append("installed startup.sh does not match launch metadata")
        for artifact in tm.ARTIFACTS:
            if not (base / artifact.source).is_file():
                problems.append("missing %s" % artifact.source)
            if not (paths["remote"] / artifact.destination.lstrip("/")).is_file():
                problems.append("missing destination %s" % artifact.destination)
        for name in (tm.TVSERVICE_SHA256_FILE, tm.INJECT_SCRIPT, tm.PATCH_MANIFEST_NAME):
            if not (base / name).is_file():
                problems.append("missing %s" % name)
        if not paths["hook"].is_file():
            problems.append("missing boot hook")
        elif not shell_ok(["test -x \"$1\"", sh_path(paths["hook"])]):
            problems.append("boot hook is not executable")
        manifest = base / tm.MANIFEST_NAME
        if meta["scenario"] not in ("invalid-manifest", "missing-manifest"):
            if not manifest.is_file():
                problems.append("missing mounts.manifest")
            elif manifest.read_bytes() != tm.render_manifest().encode("ascii"):
                problems.append("mounts.manifest differs from tv_model; relaunch this run")
        patch_manifest = base / tm.PATCH_MANIFEST_NAME
        if patch_manifest.is_file() and patch_manifest.read_bytes() != hgig_patch.render_patch_manifest().encode("ascii"):
            problems.append("tvservice.patch differs from hgig_patch; relaunch this run")
        tv = base / tm.TVSERVICE_ARTIFACT.source
        digest_file = base / tm.TVSERVICE_SHA256_FILE
        if tv.is_file() and digest_file.is_file():
            expected = digest_file.read_text(encoding="ascii").strip()
            if hashlib.sha256(tv.read_bytes()).hexdigest() != expected:
                problems.append("seeded tvservice hash does not match tvservice.sha256")
    else:
        if paths["base"].exists():
            problems.append("clean scenario must not contain installed base")
        if paths["hook"].exists():
            problems.append("clean scenario must not contain a boot hook")
        if not (paths["remote"] / tm.TVSERVICE_ARTIFACT.destination.lstrip("/")).is_file():
            problems.append("clean scenario is missing the stock tvservice placeholder")

    print("run_id: %s" % args.run_id)
    print("scenario: %s" % meta["scenario"])
    print("run_dir: %s" % run_dir)
    print("evidence_dir: %s" % paths["evidence"])
    print("startup_sha256: %s" % meta.get("startup_sha256"))
    if problems:
        print("doctor: failed")
        for problem in problems:
            print("- %s" % problem)
        raise SystemExit(1)
    print("doctor: ok")


def boot_environment(run_dir, original, settings_input):
    paths = run_paths(run_dir)
    env = dict(os.environ)
    env.update(
        {
            "LG_E8_BASE": sh_path(paths["base"]),
            "LG_E8_MOUNTINFO": sh_path(paths["mountinfo"]),
            "LG_E8_PATH_PREFIX": sh_path(paths["fakebin"]),
            "FAKE_STATE": sh_path(paths["state"]),
            "FAKE_REMOTE_ROOT": sh_path(paths["remote"]),
            "FAKE_PROC": sh_path(paths["proc"]),
            "FAKE_TVPID": "4000",
            "FAKE_TARGET": tm.TVSERVICE_ARTIFACT.destination,
            "FAKE_ORIGINAL": original,
            "FAKE_SETTINGS_INPUT": settings_input,
            "PATH": "/usr/bin:/bin",
        }
    )
    return env


def process_state(proc):
    entries = []
    if not proc.is_dir():
        return entries
    for child in sorted(proc.iterdir(), key=lambda path: path.name):
        if not child.is_dir() or not child.name.isdigit():
            continue
        target_file = child / "target"
        maps_file = child / "maps"
        target = read_text(target_file).strip()
        maps = read_text(maps_file).splitlines()
        cave = any(line.startswith("%08x-" % hgig_patch.CAVE_VADDR) for line in maps)
        entries.append({"pid": child.name, "target": target, "cave": cave, "maps": maps})
    return entries


def snapshot_state(run_dir, meta):
    paths = run_paths(run_dir)
    base = paths["base"]
    lines = []
    lines.append("scenario: %s" % meta["scenario"])
    lines.append("hook: %s" % ("present" if paths["hook"].is_file() else "missing"))
    lines.append("base: %s" % ("present" if base.is_dir() else "missing"))
    lines.append(
        "disabled: %s"
        % ("yes" if (base / ".disabled").exists() else "no")
    )
    lines.append(
        "apply-pending: %s"
        % ("yes" if (base / ".apply-pending").exists() else "no")
    )
    lines.append("tvservice processes:")
    for entry in process_state(paths["proc"]):
        lines.append(
            "  pid=%s cave=%s target=%s"
            % (entry["pid"], "yes" if entry["cave"] else "no", entry["target"])
        )
    lines.append("mounts:")
    mountinfo = read_text(paths["mountinfo"])
    mapping = remote_mapping(run_dir)
    for artifact in tm.UI_ARTIFACTS:
        src = base / artifact.source
        dest = paths["remote"] / artifact.destination.lstrip("/")
        mapped_dest = rewrite_remote_script(artifact.destination, mapping)
        raw = " %s %s " % (sh_path(src), artifact.destination)
        mapped = " %s %s " % (sh_path(src), mapped_dest)
        bound = raw in mountinfo or mapped in mountinfo
        equal = src.is_file() and dest.is_file() and src.read_bytes() == dest.read_bytes()
        name = artifact.source.rsplit("/", 1)[-1]
        lines.append(
            "  %s bound=%s equal=%s"
            % (name, "yes" if bound else "no", "yes" if equal else "no")
        )
    for key in ("calls.log", "python.log", "luna.log"):
        content = read_text(paths["state"] / key)
        lines.append("== %s ==" % key)
        lines.append(content.rstrip("\n") if content else "(empty)")
    log = read_text(base / "startup.log")
    lines.append("== startup.log ==")
    lines.append(log.rstrip("\n") if log else "(missing)")
    return "\n".join(lines)


def cmd_boot(args):
    run_dir, meta = load_instance(args.run_id)
    if meta["scenario"] == "clean":
        fail("boot hook is not staged in the clean scenario")
    paths = run_paths(run_dir)
    startup = paths["base"] / tm.STARTUP_SCRIPT
    env = boot_environment(run_dir, args.original, args.settings_input)
    result = subprocess.run(
        [SH, "-c", FAKE_SHELL + '\n. "$1"', "sh", sh_path(startup)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    evidence = [
        "command: tvctl.py boot --run-id %s --original %s --settings-input %s"
        % (args.run_id, args.original, args.settings_input),
        "exit_code: %d" % result.returncode,
        "stdout:",
        result.stdout.rstrip(),
        "stderr:",
        result.stderr.rstrip(),
        "== state ==",
        snapshot_state(run_dir, meta),
    ]
    evidence_path = write_evidence(run_dir, "boot", "boot", "\n".join(evidence) + "\n")
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    print("exit_code: %d" % result.returncode)
    print("evidence: %s" % evidence_path)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def fake_run(run_dir, real_run, argv, **kwargs):
    mapping = remote_mapping(run_dir)
    paths = run_paths(run_dir)
    if argv and pathlib.Path(argv[0]).name == "ssh":
        script = kwargs.get("input", b"")
        if isinstance(script, bytes):
            script = script.decode("utf-8")
        script = rewrite_remote_script(script, mapping)
        env = dict(os.environ)
        env.update(
            {
                "PATH": sh_path(paths["fakebin"]) + ":/usr/bin:/bin",
                "FAKE_STATE": sh_path(paths["state"]),
                "FAKE_REMOTE_ROOT": sh_path(paths["remote"]),
                "FAKE_PROC": sh_path(paths["proc"]),
                "FAKE_TVPID": "4000",
                "FAKE_TARGET": mapping[tm.TVSERVICE_ARTIFACT.destination],
            }
        )
        result = real_run(
            [SH, "-c", script],
            capture_output=True,
            env=env,
            timeout=kwargs.get("timeout", 180),
        )
        return subprocess.CompletedProcess(list(argv), result.returncode, result.stdout, result.stderr)
    if argv and pathlib.Path(argv[0]).name == "scp":
        destination = argv[-1]
        if ":" not in destination:
            return subprocess.CompletedProcess(list(argv), 1, b"", b"scp: bad destination\n")
        remote_dir = destination.split(":", 1)[1]
        mapped = pathlib.Path(rewrite_remote_script(remote_dir, mapping))
        items = argv[1:]
        index = 0
        while index < len(items) and items[index].startswith("-"):
            index += 2 if items[index] == "-o" else 1
        try:
            mapped.mkdir(parents=True, exist_ok=True)
            for item in items[index:-1]:
                source = pathlib.Path(item)
                shutil.copyfile(source, mapped / source.name)
        except OSError as exc:
            return subprocess.CompletedProcess(list(argv), 1, b"", str(exc).encode() + b"\n")
        return subprocess.CompletedProcess(list(argv), 0, b"", b"")
    return real_run(argv, **kwargs)


def cmd_cli(args):
    run_dir, meta = load_instance(args.run_id)
    cli_argv = list(args.argv)
    if cli_argv and cli_argv[0] == "--":
        cli_argv = cli_argv[1:]
    if not cli_argv:
        fail("missing e8_hgig.py arguments after --")
    if "--reboot" in cli_argv:
        fail("--reboot is not simulated; do not use it for verification")
    label = cli_argv[0] if not cli_argv[0].startswith("-") else "cli"
    label = re.sub(r"[^A-Za-z0-9_.-]", "_", label)

    real_run = subprocess.run
    saved_argv = sys.argv
    stdout = io.StringIO()
    stderr = io.StringIO()

    def patched_run(argv, **kwargs):
        return fake_run(run_dir, real_run, argv, **kwargs)

    subprocess.run = patched_run
    sys.argv = ["e8_hgig.py"] + cli_argv
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                e8_hgig.main()
                exit_code = 0
            except SystemExit as exc:
                exit_code = exc.code if isinstance(exc.code, int) else 1
    finally:
        subprocess.run = real_run
        sys.argv = saved_argv

    out_text = stdout.getvalue()
    err_text = stderr.getvalue()
    evidence = [
        "command: python3 e8_hgig.py %s" % " ".join(cli_argv),
        "exit_code: %d" % exit_code,
        "stdout:",
        out_text.rstrip(),
        "stderr:",
        err_text.rstrip(),
        "== state ==",
        snapshot_state(run_dir, meta),
    ]
    evidence_path = write_evidence(run_dir, "cli", label, "\n".join(evidence) + "\n")
    if out_text:
        sys.stdout.write(out_text)
    if err_text:
        sys.stderr.write(err_text)
    print("exit_code: %d" % exit_code)
    print("evidence: %s" % evidence_path)
    if exit_code != 0:
        raise SystemExit(exit_code)


def cmd_snapshot(args):
    run_dir, meta = load_instance(args.run_id)
    text = snapshot_state(run_dir, meta) + "\n"
    if args.out:
        out = pathlib.Path(args.out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        write_text(out, text)
        print("evidence: %s" % out)
    else:
        sys.stdout.write(text)


def cmd_cleanup(args):
    validate_run_id(args.run_id)
    run_dir = runs_dir() / args.run_id
    if not run_dir.is_dir():
        fail("unknown run %s" % args.run_id)
    instance = run_dir / "instance"
    if instance.exists():
        shutil.rmtree(instance)
    evidence = run_dir / "evidence"
    print("cleanup: removed %s" % instance)
    if evidence.is_dir():
        print("preserved evidence: %s" % evidence)
    else:
        print("warning: no evidence directory found under %s" % run_dir)


def build_parser():
    parser = argparse.ArgumentParser(description="Disposable fake-TV driver for LG E8 HGIG verification")
    sub = parser.add_subparsers(dest="command", required=True)

    launch = sub.add_parser("launch", help="create a disposable fake-TV instance")
    launch.add_argument("--run-id", required=True)
    launch.add_argument("--scenario", choices=SCENARIOS, default="fresh")
    launch.set_defaults(func=cmd_launch)

    doctor = sub.add_parser("doctor", help="check that an instance is worth driving")
    doctor.add_argument("--run-id", required=True)
    doctor.set_defaults(func=cmd_doctor)

    boot = sub.add_parser("boot", help="run the staged boot hook against the fake TV")
    boot.add_argument("--run-id", required=True)
    boot.add_argument("--original", default="com.webos.app.hdmi1")
    boot.add_argument("--settings-input", default="hdmi2")
    boot.set_defaults(func=cmd_boot)

    cli = sub.add_parser("cli", help="drive e8_hgig.py against the fake remote boundary")
    cli.add_argument("--run-id", required=True)
    cli.add_argument("argv", nargs=argparse.REMAINDER)
    cli.set_defaults(func=cmd_cli)

    snapshot = sub.add_parser("snapshot", help="print or write the current fake-TV state")
    snapshot.add_argument("--run-id", required=True)
    snapshot.add_argument("--out")
    snapshot.set_defaults(func=cmd_snapshot)

    cleanup = sub.add_parser("cleanup", help="remove an instance and keep its evidence")
    cleanup.add_argument("--run-id", required=True)
    cleanup.set_defaults(func=cmd_cleanup)
    return parser


def main():
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
