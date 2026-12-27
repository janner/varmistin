"""Docker isolation checks. Run with VARMISTIN_DOCKER_TESTS=1 after `varmistin env build`."""

import os
import shutil
import subprocess
import uuid

import pytest

DOCKER = shutil.which("docker")
pytestmark = pytest.mark.skipif(
    not DOCKER or os.environ.get("VARMISTIN_DOCKER_TESTS") != "1",
    reason="docker integration tests need VARMISTIN_DOCKER_TESTS=1 and a built runner image",
)

RUNNER = "varmistin-runner:1"
LIMITS = ["--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
          "--security-opt", "no-new-privileges"]


def docker(*args, check=False) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120,
                          check=check)


def _connect(container: str, host: str, port: int) -> int:
    probe = ("import socket, sys\n"
             "s = socket.socket()\n"
             "s.settimeout(2)\n"
             "sys.exit(0 if s.connect_ex((sys.argv[1], int(sys.argv[2]))) == 0 else 1)\n")
    return docker("exec", container, "python", "-c", probe, host, str(port)).returncode


def _has_runner() -> bool:
    return docker("image", "inspect", RUNNER).returncode == 0


@pytest.mark.skipif(not _has_runner(), reason="varmistin-runner:1 not built")
def test_internal_network_has_no_egress():
    net = f"vtest-{uuid.uuid4().hex[:8]}"
    app = f"vtest-{uuid.uuid4().hex[:8]}"
    assert docker("network", "create", "--internal", net).returncode == 0
    try:
        started = docker("run", "-d", "--name", app, "--network", net, *LIMITS,
                         RUNNER, "sh", "-c", "sleep 60")
        assert started.returncode == 0, started.stderr
        assert _connect(app, "192.0.2.1", 443) != 0
        assert _connect(app, "198.51.100.1", 8080) != 0
        assert _connect(app, "169.254.169.254", 80) != 0
        assert _connect(app, "100.64.0.1", 443) != 0
    finally:
        docker("rm", "-f", app)
        docker("network", "rm", net)


@pytest.mark.skipif(not _has_runner(), reason="varmistin-runner:1 not built")
def test_network_none_with_shared_runner_namespace_is_the_fallback():
    app = f"vtest-{uuid.uuid4().hex[:8]}"
    runner = f"vtest-{uuid.uuid4().hex[:8]}"
    try:
        started = docker("run", "-d", "--name", app, "--network", "none", *LIMITS,
                         RUNNER, "python", "-m", "http.server", "4321")
        assert started.returncode == 0, started.stderr
        started = docker("run", "-d", "--name", runner, "--network", f"container:{app}",
                         *LIMITS, RUNNER, "sh", "-c", "sleep 60")
        assert started.returncode == 0, started.stderr
        probe = ("import sys, urllib.request\n"
                 "sys.exit(0 if urllib.request.urlopen(sys.argv[1], timeout=3).status == 200"
                 " else 1)\n")
        result = docker("exec", runner, "python", "-c", probe, "http://localhost:4321/")
        assert result.returncode == 0
        assert _connect(runner, "192.0.2.1", 443) != 0
    finally:
        docker("rm", "-f", app, runner)


@pytest.mark.skipif(not _has_runner(), reason="varmistin-runner:1 not built")
def test_service_healthcheck_path(tmp_path):
    import yaml

    from varmistin import provisioner
    from varmistin.config import Settings
    from varmistin.envconfig import load_env_config

    recipe = {
        "version": 1,
        "repo": "svc-demo",
        "environment": {
            "kind": "docker", "mode": "command", "machine": "S",
            "image": RUNNER, "setup": [],
            "services": [{"name": "cache", "image": "redis:7-alpine",
                          "healthcheck": ["redis-cli", "ping"]}],
        },
    }
    (tmp_path / ".varmistin.yaml").write_text(yaml.safe_dump(recipe))
    spec = load_env_config(tmp_path)
    settings = Settings(home=tmp_path / "home", repo=tmp_path, spec=spec)
    net = f"vtest-{uuid.uuid4().hex[:8]}"
    assert docker("network", "create", "--internal", net).returncode == 0
    env = provisioner.Environment(spec=spec, run_id=f"t-{uuid.uuid4().hex[:6]}",
                                  image=RUNNER, network=net, network_mode="internal",
                                  app=f"vtest-{uuid.uuid4().hex[:8]}",
                                  runner=f"vtest-{uuid.uuid4().hex[:8]}")
    started = False
    try:
        name = provisioner._start_service(spec, settings, env, spec.services[0])
        env.services.append(name)
        started = True
        assert docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip() == "true"
    finally:
        if started:
            provisioner.stop(env, remove_work=False)
        else:
            docker("network", "rm", net)


@pytest.mark.skipif(not _has_runner(), reason="varmistin-runner:1 not built")
def test_runner_container_hardening_flags_apply():
    name = f"vtest-{uuid.uuid4().hex[:8]}"
    try:
        started = docker("run", "-d", "--name", name, "--network", "none", *LIMITS,
                         "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
                         RUNNER, "sh", "-c", "sleep 60")
        assert started.returncode == 0, started.stderr
        inspected = docker("inspect", name)
        info = __import__("json").loads(inspected.stdout)[0]
        assert info["Config"]["User"] == "10001:10001"
        assert info["HostConfig"]["ReadonlyRootfs"] is True
        assert info["HostConfig"]["Privileged"] is False
        assert "ALL" in info["HostConfig"]["CapDrop"]
        uid = docker("exec", name, "id", "-u")
        assert uid.stdout.strip() == "10001"
        write = docker("exec", name, "sh", "-c", "echo x > /etc/probe")
        assert write.returncode != 0
        sock = docker("exec", name, "sh", "-c", "test -e /var/run/docker.sock")
        assert sock.returncode != 0
    finally:
        docker("rm", "-f", name)
