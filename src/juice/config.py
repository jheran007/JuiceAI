"""Settings and secrets.

Secrets are never stored in files by Juice. They are read, in order, from:
1. an environment variable (for CI and containers), then
2. the operating system keychain via `keyring` (macOS Keychain, Windows Credential
   Manager, Secret Service on Linux). Set them with `juice auth set <provider>`.
"""

from __future__ import annotations

import os
from pathlib import Path

import keyring
from keyring.errors import KeyringError

KEYRING_SERVICE = "juice"

# provider name -> environment variable
SECRET_ENV = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai_compat": "JUICE_OPENAI_COMPAT_API_KEY",
}


def data_dir() -> Path:
    """Per-user data folder for the run store, created on first use."""
    override = os.environ.get("JUICE_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Juice"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "juice"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_secret(provider: str) -> str | None:
    env_name = SECRET_ENV.get(provider)
    if env_name and os.environ.get(env_name):
        return os.environ[env_name]
    try:
        return keyring.get_password(KEYRING_SERVICE, provider)
    except KeyringError:
        return None


def set_secret(provider: str, value: str) -> None:
    keyring.set_password(KEYRING_SERVICE, provider, value)


def delete_secret(provider: str) -> None:
    keyring.delete_password(KEYRING_SERVICE, provider)


def openai_compat_base_url() -> str:
    """Base URL for local models. Defaults to Ollama on this machine."""
    return os.environ.get("JUICE_OPENAI_COMPAT_BASE_URL", "http://localhost:11434/v1")
