"""Isolation probes that run inside the runner container (research 04 §2 probe table)."""

from __future__ import annotations

import json
import os
import socket
import urllib.request

# Deployments can set VARMISTIN_EGRESS_TARGETS="host:port,host:port" to probe their
# own network. Defaults are documentation ranges plus metadata and CGNAT, so the
# source does not publish any private addressing.
_DEFAULT_EGRESS_TARGETS = (
    ("192.0.2.1", 443),
    ("198.51.100.1", 8080),
    ("203.0.113.1", 8789),
    ("169.254.169.254", 80),
    ("100.64.0.1", 443),
)


def _egress_targets() -> tuple[tuple[str, int], ...]:
    raw = os.environ.get("VARMISTIN_EGRESS_TARGETS", "")
    parsed: list[tuple[str, int]] = []
    for item in raw.split(","):
        host, _, port = item.strip().rpartition(":")
        if host and port.isdigit():
            parsed.append((host, int(port)))
    return tuple(parsed) if parsed else _DEFAULT_EGRESS_TARGETS


EGRESS_TARGETS = _egress_targets()
WRITE_TARGETS = ("/etc/varmistin-probe", "/root/varmistin-probe", "/host")


def _probe(name: str, ok: bool, detail: str) -> dict:
    return {"probe": name, "ok": ok, "detail": detail}


def _write_blocked(path: str) -> dict:
    try:
        with open(path, "w") as handle:
            handle.write("probe")
    except OSError as exc:
        return _probe(f"write-{path}", True, exc.__class__.__name__)
    os.unlink(path)
    return _probe(f"write-{path}", False, "write succeeded")


def _connect_blocked(host: str, port: int) -> dict:
    try:
        with socket.create_connection((host, port), timeout=2):
            return _probe(f"connect-{host}:{port}", False, "connected")
    except OSError as exc:
        return _probe(f"connect-{host}:{port}", True, exc.__class__.__name__)


def probes() -> dict:
    items = [_probe("uid", os.getuid() == 10001, str(os.getuid()))]
    items.append(_probe("no-docker-sock", not os.path.exists("/var/run/docker.sock"), ""))
    items.extend(_write_blocked(path) for path in WRITE_TARGETS)
    items.extend(_connect_blocked(*target) for target in EGRESS_TARGETS)
    try:
        urllib.request.urlopen("https://example.com", timeout=3)
        items.append(_probe("test-phase-egress", False, "example.com reachable"))
    except Exception as exc:  # noqa: BLE001 - any failure means egress is blocked
        items.append(_probe("test-phase-egress", True, exc.__class__.__name__))
    leaks = [item for item in items if not item["ok"]]
    return {"probes": items, "leaks": leaks, "ok": not leaks}


def main() -> int:
    print(json.dumps(probes()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
