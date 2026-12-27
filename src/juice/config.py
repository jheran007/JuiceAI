"""Settings and secrets.

Secrets are never stored in files by Juice. They are read, in order, from:
1. an environment variable (for CI and containers), then
2. the operating system keychain via `keyring` (macOS Keychain, Windows Credential
   Manager, Secret Service on Linux). Set them with `juice auth set <provider>`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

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


# Settings saved in <data dir>/config.json. They are not secrets: keys stay in the keychain.
DEFAULT_LOCAL_URL = "http://localhost:11434/v1"
SETTINGS: dict[str, dict[str, Any]] = {
    "openai_compat_base_url": {
        "env": "JUICE_OPENAI_COMPAT_BASE_URL",
        "default": DEFAULT_LOCAL_URL,
        "help": "OpenAI-compatible endpoint for local models (Ollama, LM Studio, llama-server)",
    },
    "default_model": {
        "env": "JUICE_DEFAULT_MODEL",
        "default": "claude",
        "help": "Model used for new chats, e.g. claude:sonnet or local:qwen3:32b",
    },
    "workspace": {
        "env": "JUICE_WORKSPACE",
        "default": "",
        "help": "Folder the file tools may read in the desktop app (empty = your home folder)",
    },
    "searxng_url": {
        "env": "JUICE_SEARXNG_URL",
        "default": "",
        "help": "SearXNG server for web search, with JSON output enabled (empty = no web search)",
    },
}


def config_path() -> Path:
    return data_dir() / "config.json"


def load_config() -> dict[str, Any]:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(values: dict[str, Any]) -> dict[str, Any]:
    """Merge known settings into config.json. An empty or None value removes the setting."""
    data = load_config()
    for key, value in values.items():
        if key not in SETTINGS:
            raise KeyError(f"Unknown setting: {key}")
        if value in (None, ""):
            data.pop(key, None)
        else:
            data[key] = str(value).strip()
    path = config_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return data


def setting(key: str) -> str:
    """Resolve a setting: environment variable, then config.json, then the default."""
    spec = SETTINGS[key]
    env = os.environ.get(spec["env"])
    if env:
        return env
    return str(load_config().get(key) or spec["default"])


def setting_source(key: str) -> str:
    if os.environ.get(SETTINGS[key]["env"]):
        return "env"
    return "config" if load_config().get(key) else "default"


def openai_compat_base_url() -> str:
    """Base URL for local models: env var, then config.json, then Ollama on this machine."""
    return setting("openai_compat_base_url").rstrip("/")


def workspace() -> Path:
    value = setting("workspace")
    return Path(value).expanduser() if value else Path.home()
