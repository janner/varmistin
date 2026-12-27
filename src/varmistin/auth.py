"""API tokens, roles, scopes and repo ACL (design 14 §6).

`auth.yaml` holds the tokens; a token's `repos` list is its repo ACL and an empty
list means every repo. The file is secret material, so it must be 0600.
"""

from __future__ import annotations

import secrets
import stat
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import ConfigError

SCOPES = ("run:read", "run:write", "evidence:read", "logs:read")
ROLE_SCOPES = {
    "reader": ("run:read", "evidence:read", "logs:read"),
    "writer": SCOPES,
}


class AuthError(Exception):
    """401 for a missing/unknown token, 403 for a missing scope or repo."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Token:
    name: str
    role: str
    scope: frozenset[str]
    repos: tuple[str, ...]
    value: str = field(default="", repr=False)

    def allows(self, scope: str, repo: str | None = None) -> bool:
        if scope not in self.scope:
            return False
        return repo is None or not self.repos or repo in self.repos


def auth_path(home) -> Path:
    return Path(home) / "auth.yaml"


def load_tokens(home) -> list[Token]:
    path = auth_path(home)
    if not path.is_file():
        raise ConfigError(
            f"auth.yaml missing: {path} (aja `varmistin token add --name local --role writer`)")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(f"{path}: permissions {mode:04o}, expected 0600")
    doc = yaml.safe_load(path.read_text()) or {}
    tokens = []
    for entry in doc.get("tokens") or []:
        role = entry.get("role")
        if role not in ROLE_SCOPES:
            raise ConfigError(f"{path}: token {entry.get('name')!r} has unknown role {role!r}")
        scope = frozenset(entry.get("scope") or ROLE_SCOPES[role])
        if not scope <= set(SCOPES):
            raise ConfigError(f"{path}: token {entry.get('name')!r} has unknown scope"
                              f" {sorted(scope - set(SCOPES))}")
        if not entry.get("token"):
            raise ConfigError(f"{path}: token {entry.get('name')!r} has no value")
        tokens.append(Token(entry.get("name") or "unnamed", role, scope,
                            tuple(entry.get("repos") or ()), str(entry["token"])))
    if not tokens:
        raise ConfigError(f"{path}: no tokens")
    return tokens


def authenticate(tokens: list[Token], authorization: str | None) -> Token:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthError(401, "missing bearer token")
    presented = authorization[len("Bearer "):].strip()
    for token in tokens:
        if secrets.compare_digest(token.value, presented):
            return token
    raise AuthError(401, "unknown token")


def authorize(token: Token, scope: str, repo: str | None = None) -> None:
    if scope not in token.scope:
        raise AuthError(403, f"token {token.name!r} lacks scope {scope}")
    if repo is not None and token.repos and repo not in token.repos:
        raise AuthError(403, f"token {token.name!r} has no access to repo {repo!r}")


def add_token(home, name: str, role: str, repos: list[str] | None = None) -> str:
    if role not in ROLE_SCOPES:
        raise ConfigError(f"unknown role {role!r}: use reader or writer")
    path = auth_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = yaml.safe_load(path.read_text()) if path.is_file() else {}
    doc = doc or {}
    entries = doc.setdefault("tokens", [])
    if any(entry.get("name") == name for entry in entries):
        raise ConfigError(f"token {name!r} already exists in {path}")
    value = secrets.token_urlsafe(32)
    entries.append({"name": name, "token": value, "role": role,
                    "scope": list(ROLE_SCOPES[role]), "repos": list(repos or ())})
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    path.chmod(0o600)
    return value
