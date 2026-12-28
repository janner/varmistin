"""Docker provisioner: image build with a `/deps` layer, sandbox containers, readiness,
fixtures, selftest probes and the browser runner (design 13 §2, research 04 §2).

Every container runs as uid 10001 with a read-only rootfs, no capabilities, no docker.sock
and no published ports; the test phase network is `--internal` (no egress).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .envconfig import EnvSpec, dockerfile_hash, env_fingerprint, lockfile_hashes

DOCKER = "docker"
RUNNER_IMAGE = "varmistin-runner:1"
_NO_NEW_PRIV = ["--security-opt", "no-new-privileges"]
_MACHINE_LIMITS = {"S": (1024, 1.0), "M": (2048, 2.0), "L": (4096, 3.0)}
_PROBE = (
    "import sys, urllib.request\n"
    "try:\n"
    "    code = urllib.request.urlopen(sys.argv[1], timeout=3).status\n"
    "    sys.exit(0 if 200 <= code < 400 else 1)\n"
    "except Exception:\n"
    "    sys.exit(1)\n"
)


class ProvisionError(Exception):
    """Environment provisioning failed; callers map it to blocked or exit 5."""


@dataclass
class Environment:
    spec: EnvSpec
    run_id: str
    image: str
    network: str | None
    network_mode: str
    app: str
    runner: str
    services: list[str] = field(default_factory=list)
    workdir: Path | None = None
    run_dir: Path | None = None
    blockers: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def containers(self) -> list[str]:
        return [self.app, *self.services, self.runner]


def _run(argv: list[str], *, check: bool = True, input: str | None = None,
         timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(argv, check=False, capture_output=True, text=True,
                              input=input, timeout=timeout)
    except FileNotFoundError as exc:
        raise ProvisionError("docker not available on host") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProvisionError(f"timeout after {timeout}s: {' '.join(argv[:5])}") from exc
    if check and proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-4:]
        raise ProvisionError(f"{' '.join(argv[:4])} -> {proc.returncode}: {' | '.join(tail)}")
    return proc


def image_id(image: str) -> str | None:
    proc = _run([DOCKER, "image", "inspect", "--format", "{{.Id}}", image], check=False)
    digest = proc.stdout.strip()
    return digest if proc.returncode == 0 and digest else None


def ensure_image(image: str) -> str:
    digest = image_id(image)
    if digest is None:
        _run([DOCKER, "pull", image], timeout=900)
        digest = image_id(image)
    if digest is None:
        raise ProvisionError(f"base image unavailable: {image}")
    return digest


def fingerprint(spec: EnvSpec, repo: Path) -> str:
    return env_fingerprint(spec, lockfile_hashes(repo), image_id(spec.image),
                           dockerfile_hash(spec, repo))


def meta_path(settings: Settings, spec: EnvSpec, fingerprint_value: str) -> Path:
    return settings.env_dir / spec.repo / fingerprint_value.removeprefix("sha256:") / "meta.json"


def read_meta(settings: Settings, spec: EnvSpec, fingerprint_value: str) -> dict | None:
    path = meta_path(settings, spec, fingerprint_value)
    if not path.is_file():
        return None
    return json.loads(path.read_text())


def app_image(spec: EnvSpec, fingerprint_value: str) -> str:
    return f"varmistin-app-{spec.repo}:{fingerprint_value.removeprefix('sha256:')[:16]}"


def export_repo(repo: Path, dest: Path) -> None:
    """Copy the tracked revision plus the dirty overlay into `dest` (never the real repo)."""
    dest.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(["git", "-C", str(repo), "archive", "HEAD"], capture_output=True)
    if archive.returncode == 0:
        subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
        diff = subprocess.run(["git", "-C", str(repo), "diff", "HEAD", "--binary"],
                              capture_output=True, check=True).stdout
        if diff.strip():
            subprocess.run(
                ["patch", "-p1", "--forward", "--no-backup-if-mismatch", "-d", str(dest)],
                input=diff, capture_output=True, check=True,
            )
        untracked = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-o", "--exclude-standard", "-z"],
            capture_output=True, check=True,
        ).stdout
        for rel in untracked.decode().split("\0"):
            if not rel:
                continue
            source = repo / rel
            if not source.is_file():
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return
    shutil.copytree(
        repo, dest, dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", "__pycache__"),
    )


def _deps_in_image(image: str) -> tuple[list[str], bool]:
    proc = _run([
        DOCKER, "run", "--rm", "--entrypoint", "sh", image, "-c",
        "find /deps -maxdepth 5 -type d "
        "\\( -name node_modules -o -name venv -o -name .venv \\) -prune -print; "
        "test -d /deps/py && echo PY",
    ], check=False, timeout=120)
    links, python = [], False
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line == "PY":
            python = True
        elif line.startswith("/deps/"):
            links.append(line.removeprefix("/deps/"))
    return links, python


def runtime_env(meta: dict) -> dict[str, str]:
    env = {"NODE_PATH": "/deps/node_modules", "HOME": "/tmp", "CI": "1"}
    if meta.get("python_deps"):
        env["PYTHONPATH"] = "/deps/py"
    for rel in meta.get("deps") or []:
        if rel.rstrip("/").endswith("venv"):
            env["VIRTUAL_ENV"] = f"/deps/{rel}"
            env["PATH"] = f"/deps/{rel}/bin:/usr/local/bin:/usr/bin:/bin"
    return env


def _ensure_runner() -> None:
    context = Path(__file__).resolve().parent.parent
    dockerfile = Path(__file__).resolve().parent / "docker" / "runner.Dockerfile"
    _run([DOCKER, "build", "-f", str(dockerfile), "-t", RUNNER_IMAGE, str(context)],
         timeout=1800)


def _prune_old_images(repo: str, keep: str) -> None:
    """Keep the fresh image and one previous per repo; drop older tags and week-old cache."""
    listing = _run([DOCKER, "image", "ls", "--format", "{{.Repository}}:{{.Tag}}",
                    f"varmistin-app-{repo}"], check=False)
    older = [name for name in listing.stdout.split()
             if name != keep and name != "<none>:<none>"]
    if len(older) > 1:
        _run([DOCKER, "image", "rm", *older[1:]], check=False)
    _run([DOCKER, "builder", "prune", "--force", "--filter", "until=168h"], check=False)


def build(spec: EnvSpec, settings: Settings, ledger) -> dict:
    """Build the app image with its `/deps` layer; cache hit when the fingerprint matches."""
    repo = settings.repo
    ensure_image(spec.image)
    _ensure_runner()  # keep the runner image in step with the varmistin source
    digest = image_id(spec.image)
    fp = env_fingerprint(spec, lockfile_hashes(repo), digest, dockerfile_hash(spec, repo))
    image = app_image(spec, fp)
    cached_meta = read_meta(settings, spec, fp)
    row = ledger.env_latest(spec.repo)
    if (cached_meta and image_id(image) and row
            and row["fingerprint"] == fp and row["status"] == "ready"):
        ledger.env_touch(spec.repo, fp)
        return dict(cached_meta, fingerprint=fp, image=image, cached=True, setup_runs=0)

    ledger.env_set(spec.repo, fp, "building", None)
    build_dir = meta_path(settings, spec, fp).parent / "build"
    log_path = build_dir.parent / "build.log"
    build_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        if build_dir.exists():
            shutil.rmtree(build_dir)
        export_repo(repo, build_dir)
        if spec.dockerfile:
            dockerfile = repo / spec.dockerfile
        else:
            dockerfile = build_dir / "Dockerfile.varmistin"
            commands = " && ".join(f"sh -lc {json.dumps(cmd)}" for cmd in spec.setup) or "true"
            dockerfile.write_text(
                f"FROM {spec.image}\nCOPY . /deps\nWORKDIR /deps\nRUN {commands}\n"
            )
        proc = subprocess.run(
            [DOCKER, "build", "-f", str(dockerfile), "-t", image, str(build_dir)],
            capture_output=True, text=True, timeout=1800,
        )
        log_path.write_text(proc.stdout + proc.stderr)
        if proc.returncode != 0:
            tail = " | ".join((proc.stderr or proc.stdout).strip().splitlines()[-4:])
            raise ProvisionError(f"image build failed: {tail}")
        deps, python_deps = _deps_in_image(image)
        meta = {
            "fingerprint": fp,
            "image": image,
            "image_digest": image_id(image),
            "base_image": spec.image,
            "base_digest": digest,
            "machine": spec.machine,
            "deps": deps,
            "python_deps": python_deps,
            "setup_runs": len(spec.setup),
            "built_at": int(time.time()),
            "build_log": str(log_path),
        }
        meta_path(settings, spec, fp).parent.mkdir(parents=True, exist_ok=True)
        meta_path(settings, spec, fp).write_text(json.dumps(meta, indent=2) + "\n")
        ledger.env_set(spec.repo, fp, "ready", meta["image_digest"])
        _prune_old_images(spec.repo, image)
        return dict(meta, cached=False)
    except (ProvisionError, OSError, subprocess.SubprocessError) as exc:
        ledger.env_set(spec.repo, fp, "failed", None)
        raise ProvisionError(f"{exc} (build log: {log_path})") from exc


def _limits(spec: EnvSpec) -> list[str]:
    memory_mb, cpus = _MACHINE_LIMITS[spec.machine]
    memory_mb = spec.limits.get("memory_mb", memory_mb)
    cpus = spec.limits.get("cpus", cpus)
    pids = spec.limits.get("pids", 128)
    return ["--memory", f"{memory_mb}m", "--cpus", str(cpus), "--pids-limit", str(pids)]


def _common(spec: EnvSpec) -> list[str]:
    return [
        "--user", "10001:10001", "--read-only", "--cap-drop", "ALL", *_NO_NEW_PRIV,
        *_limits(spec), "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,mode=1777,size=128m",
        "--log-driver", "json-file", "--log-opt", "max-size=10m",
    ]


def secret_values(settings: Settings, spec: EnvSpec) -> dict[str, str]:
    """Values stay in ~/.varmistin/secrets/<repo>.env; callers redact, never log them."""
    values: dict[str, str] = {}
    if not settings.secrets_path.is_file():
        return values
    for line in settings.secrets_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            if key.strip() in spec.secrets:
                values[key.strip()] = value.strip()
    return values


def _secrets(spec: EnvSpec, settings: Settings) -> tuple[list[str], list[str]]:
    values = secret_values(settings, spec)
    args, missing = [], []
    for name in spec.secrets:
        if name in values:
            args += ["-e", f"{name}={values[name]}"]
        else:
            missing.append(name)
    return args, missing


def _start_service(spec: EnvSpec, settings: Settings, env: Environment, svc: dict) -> str:
    name = f"varmistin-{env.run_id}-{svc['name']}"
    argv = [DOCKER, "run", "-d", "--name", name, "--network", env.network or "none",
            "--network-alias", svc["name"], *_common(spec)]
    for key, value in (svc.get("env") or {}).items():
        argv += ["-e", f"{key}={value}"]
    argv += [svc["image"]]
    _run(argv)
    deadline = time.monotonic() + 60
    health = svc.get("healthcheck")
    if health:
        while time.monotonic() < deadline:
            proc = _run([DOCKER, "exec", name, *health], check=False, timeout=10)
            if proc.returncode == 0:
                return name
            time.sleep(0.5)
        raise ProvisionError(f"service {svc['name']} healthcheck timed out (60 s)")
    return name


def prepare(spec: EnvSpec, settings: Settings, run_id: str, run_dir: Path,
            meta: dict) -> Environment:
    """Export the repo, create the internal network and start app, services and runner."""
    env = Environment(
        spec=spec, run_id=run_id, image=meta["image"],
        network=None, network_mode="internal", app=f"varmistin-{run_id}-app",
        runner=f"varmistin-{run_id}-runner", run_dir=run_dir, meta=meta,
    )
    workdir = settings.work_dir / run_id / "app"
    try:
        export_repo(settings.repo, workdir)
        for path in spec.tmpfs:
            if path.startswith("/app/"):  # tmpfs over a ro bind needs the mount point to exist
                (workdir / path.removeprefix("/app/")).mkdir(parents=True, exist_ok=True)
        for rel in meta.get("deps") or []:
            link = workdir / rel
            link.parent.mkdir(parents=True, exist_ok=True)
            try:
                link.unlink()
            except FileNotFoundError:
                pass
            link.symlink_to(Path("/deps") / rel)
        env.workdir = workdir

        if os.environ.get("VARMISTIN_NETWORK", "internal") == "none":
            env.network_mode = "none"
            app_network = ["--network", "none"]
            runner_network = ["--network", f"container:{env.app}"]
            if spec.services:
                raise ProvisionError("network=none fallback supports a single container only")
        else:
            name = f"varmistin-net-{run_id[-10:]}"
            _run([DOCKER, "network", "create", "--internal", name])
            env.network = name
            app_network = runner_network = ["--network", name]

        for svc in spec.services:
            env.services.append(_start_service(spec, settings, env, svc))

        secret_args, missing = _secrets(spec, settings)
        env.blockers.extend(f"missing secret {name}" for name in missing)
        app_env = {**runtime_env(meta), **spec.env}
        alias = ["--network-alias", "app"] if env.network_mode == "internal" else []
        argv = [DOCKER, "run", "-d", "--name", env.app, *app_network, *alias,
                *_common(spec),
                "-w", "/app", "-v", f"{workdir}:/app:ro"]
        for path in spec.tmpfs:
            argv += ["--tmpfs", f"{path}:rw,mode=1777,size=64m"]
        for key, value in app_env.items():
            argv += ["-e", f"{key}={value}"]
        argv += secret_args
        if spec.mode == "service":
            argv += [meta["image"], *spec.start]
        else:
            argv += ["--entrypoint", "sh", meta["image"], "-c",
                     "trap 'exit 0' TERM; while :; do sleep 5; done"]
        _run(argv)

        os.chmod(run_dir, 0o777)
        runner_env = {"HOME": "/tmp", "PLAYWRIGHT_BROWSERS_PATH": "/ms-playwright"}
        argv = [DOCKER, "run", "-d", "--name", env.runner, *runner_network, *_common(spec),
                "-v", f"{run_dir}:/out:rw"]
        for key, value in runner_env.items():
            argv += ["-e", f"{key}={value}"]
        argv += ["--entrypoint", "sh", RUNNER_IMAGE, "-c",
                 "trap 'exit 0' TERM; while :; do sleep 5; done"]
        _run(argv)
        return env
    except Exception:
        stop(env)
        raise


def app_logs(env: Environment, lines: int = 20) -> str:
    proc = _run([DOCKER, "logs", "--tail", str(lines), env.app], check=False)
    return (proc.stdout + proc.stderr).strip()


def app_ip(env: Environment) -> str | None:
    proc = _run([DOCKER, "inspect", "-f",
                 "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", env.app],
                check=False)
    return proc.stdout.strip() or None


def access_url(url: str | None, env: Environment) -> str | None:
    """Replace the `app` host with an address reachable from the runner.

    Chromium's built-in resolver mis-resolves single-label names on this LXC's DNS search
    path, so the --internal path uses the container IP (still inside the isolated network).
    In the `--network none` fallback the runner shares the app's namespace, so localhost.
    """
    if not url or "://app:" not in url:
        return url
    if env.network_mode == "none":
        return url.replace("://app:", "://127.0.0.1:", 1)
    ip = app_ip(env)
    return url.replace("://app:", f"://{ip}:", 1) if ip else url


def wait_ready(env: Environment, timeout_s: int) -> float:
    url = access_url(env.spec.ready_url, env)
    if not url:
        return 0.0
    started = time.monotonic()
    deadline = started + timeout_s
    last = ""
    while time.monotonic() < deadline:
        proc = _run([DOCKER, "exec", env.runner, "python", "-c", _PROBE, url],
                    check=False, timeout=15)
        if proc.returncode == 0:
            return round(time.monotonic() - started, 3)
        last = (proc.stderr or proc.stdout).strip()
        time.sleep(0.5)
    raise ProvisionError(f"ready.url {url} not up in {timeout_s} s: {last} | "
                         f"{app_logs(env)}")


def fixtures(env: Environment, timeout_s: int = 60) -> float:
    command = (env.spec.fixtures or {}).get("command")
    if not command:
        return 0.0
    started = time.monotonic()
    proc = _run([DOCKER, "exec", "-w", "/app", env.app, "sh", "-c", command],
                check=False, timeout=timeout_s)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-4:]
        raise ProvisionError(f"fixtures failed: {' | '.join(tail)}")
    return round(time.monotonic() - started, 3)


def exec_app(env: Environment, command: str, timeout_s: int = 60) -> subprocess.CompletedProcess:
    """Run one CLI step inside the app container (design 13 §2.5)."""
    return _run([DOCKER, "exec", "-w", "/app", env.app, "sh", "-c", command],
                check=False, timeout=timeout_s)


def selftest(env: Environment) -> dict:
    """R4 §2 probes. A single unexpected success or writable root is a leak."""
    probes: list[dict] = []
    proc = _run([DOCKER, "exec", env.runner, "python", "-m", "varmistin.selftest"],
                check=False, timeout=120)
    if proc.returncode == 0:
        probes.extend(json.loads(proc.stdout)["probes"])
    else:
        probes.append({"probe": "runner-selftest", "ok": False,
                       "detail": (proc.stderr or proc.stdout)[-300:]})

    def app_case(probe: str, argv: list[str], expect_ok: bool) -> None:
        result = _run([DOCKER, "exec", env.app, *argv], check=False, timeout=15)
        probes.append({"probe": probe, "ok": (result.returncode == 0) == expect_ok,
                       "detail": (result.stderr or result.stdout).strip()[-200:]})

    app_case("app-uid-10001", ["sh", "-c", "test \"$(id -u)\" = 10001"], True)
    app_case("app-rootfs-readonly", ["sh", "-c", "echo x > /etc/varmistin-probe"], False)
    app_case("app-no-docker-sock", ["sh", "-c", "test ! -e /var/run/docker.sock"], True)
    for name in env.containers:
        inspected = _run([DOCKER, "inspect", name], check=False)
        if inspected.returncode != 0:
            probes.append({"probe": f"inspect-{name}", "ok": False, "detail": "missing"})
            continue
        info = json.loads(inspected.stdout)[0]
        host = info["HostConfig"]
        binds = [bind if isinstance(bind, str) else bind.get("Source", "")
                 for bind in host["Binds"] or []]
        good = (
            info["Config"]["User"] == "10001:10001"
            and host["ReadonlyRootfs"] is True
            and host["Privileged"] is False
            and "ALL" in host["CapDrop"]
            and not host.get("PortBindings")
            and not any("docker.sock" in bind for bind in binds)
        )
        probes.append({"probe": f"inspect-{name}", "ok": good, "detail": json.dumps(
            {"user": info["Config"]["User"], "ro": host["ReadonlyRootfs"],
             "caps": host["CapDrop"]})})
    leaks = [p for p in probes if not p["ok"]]
    return {"probes": probes, "leaks": leaks, "ok": not leaks}


def _open_scenario_dir(env: Environment, doc: dict) -> None:
    """The runner is uid 10001; host-created dirs are 0755, so open the tree before it writes."""
    if env.run_dir is None:
        return
    scenario_dir = Path(env.run_dir) / "scenarios" / doc["id"]
    if not scenario_dir.is_dir():
        return
    for path in [scenario_dir, *sorted(scenario_dir.rglob("*"))]:
        if path.is_dir() and not path.is_symlink():
            try:
                os.chmod(path, 0o777)
            except OSError:
                pass  # a previous attempt's runner-owned dir is already writable by uid 10001


def run_scenario(env: Environment, doc: dict, base_url: str, timeout_s: int = 300,
                 secrets: dict | None = None) -> dict:
    """Run a browser scenario inside the runner container (secret values only via stdin)."""
    _open_scenario_dir(env, doc)
    job = {"scenario": doc, "base_url": base_url, "out": "/out", "secrets": secrets or {}}
    proc = _run([DOCKER, "exec", "-i", env.runner, "python", "-m", "varmistin.runner"],
                input=json.dumps(job), check=False, timeout=timeout_s)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-4:]
        raise ProvisionError(f"runner failed: {' | '.join(tail)}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_http(env: Environment, doc: dict, base_url: str, timeout_s: int = 300) -> dict:
    """Run an HTTP scenario inside the runner container (same network as the app)."""
    _open_scenario_dir(env, doc)
    job = {"scenario": doc, "base_url": base_url, "out": "/out"}
    proc = _run([DOCKER, "exec", "-i", env.runner, "python", "-m", "varmistin.httpdrv"],
                input=json.dumps(job), check=False, timeout=timeout_s)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-4:]
        raise ProvisionError(f"http runner failed: {' | '.join(tail)}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def chown_run_dir(run_dir: Path) -> None:
    """Media is written as uid 10001; hand the tree back to the host user for gc/deletion."""
    if not Path(run_dir).exists():
        return
    _run([DOCKER, "run", "--rm", "-v", f"{run_dir}:/out", "--entrypoint", "sh", RUNNER_IMAGE,
          "-c", f"chown -R {os.getuid()}:{os.getgid()} /out"], check=False, timeout=120)


def stop(env: Environment, remove_work: bool = True) -> None:
    for name in env.containers:
        _run([DOCKER, "rm", "-f", name], check=False, timeout=60)
    if env.network:
        _run([DOCKER, "network", "rm", env.network], check=False, timeout=60)
    if env.run_dir is not None:
        chown_run_dir(Path(env.run_dir))
    if remove_work and env.workdir is not None:
        shutil.rmtree(env.workdir.parent, ignore_errors=True)


def origin(url: str | None) -> str | None:
    """`http://app:4321/` -> `http://app:4321` for `{{base_url}}` substitution."""
    if not url:
        return None
    parts = url.split("/")
    return "/".join(parts[:3])


def docker_version() -> str | None:
    proc = _run([DOCKER, "version", "--format", "{{.Server.Version}}"], check=False)
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def scenario_timeout(doc: dict) -> int:
    return int(doc.get("timeout_s") or 120)
