"""Runtime settings and paths. The recipe decides how the app runs (design 13 §1)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:  # envconfig imports ConfigError from here: keep that direction only
    from .envconfig import EnvSpec


class ConfigError(Exception):
    """Invalid configuration or usage; the CLI maps this to exit code 5."""


@dataclass(frozen=True)
class Settings:
    home: Path
    repo: Path
    spec: EnvSpec

    @property
    def scenarios_dir(self) -> Path:
        return self.repo / self.spec.scenarios_dir

    @property
    def approvals_path(self) -> Path:
        return self.repo / ".varmistin" / "approved.json"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    @property
    def work_dir(self) -> Path:
        return self.home / "work"

    @property
    def env_dir(self) -> Path:
        return self.home / "env"

    @property
    def secrets_path(self) -> Path:
        return self.home / "secrets" / f"{self.spec.repo}.env"

    @property
    def ledger_path(self) -> Path:
        return self.home / "ledger.db"

    @property
    def auth_path(self) -> Path:
        return self.home / "auth.yaml"

    @property
    def repos_path(self) -> Path:
        return self.home / "repos.yaml"


@dataclass(frozen=True)
class RepoConfig:
    """One entry of `~/.varmistin/repos.yaml`: where a repo lives and how PRs trigger."""

    name: str
    path: Path
    github: str | None = None
    auto_run: bool = False


def load_repos(home) -> list[RepoConfig]:
    path = Path(home) / "repos.yaml"
    if not path.is_file():
        return []
    doc = yaml.safe_load(path.read_text()) or {}
    repos = []
    for entry in doc.get("repos") or []:
        name, repo_path = entry.get("name"), entry.get("path")
        if not name or not repo_path:
            raise ConfigError(f"{path}: each repo needs name and path")
        repos.append(RepoConfig(name=name, path=Path(repo_path).expanduser().resolve(),
                                github=entry.get("github") or None,
                                auto_run=bool(entry.get("auto_run", False))))
    return repos


def repo_config(home, name: str) -> RepoConfig | None:
    return next((repo for repo in load_repos(home) if repo.name == name), None)


def resolve_settings(home=None, repo=None) -> Settings:
    from .envconfig import load_env_config  # local import: envconfig imports this module

    home_path = Path(home or os.environ.get("VARMISTIN_HOME") or Path.home() / ".varmistin")
    repo_path = Path(repo or ".").resolve()
    if not repo_path.is_dir():
        raise ConfigError(f"repo not found: {repo_path}")
    return Settings(home=home_path, repo=repo_path, spec=load_env_config(repo_path))
