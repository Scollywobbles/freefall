"""One KWallet record for the host broker. Never import this in the child."""

import json
import os
import subprocess


class WalletError(RuntimeError):
    """Messages deliberately exclude wallet contents and subprocess output."""


_WALLET = "kdewallet"
_FOLDER = "Passwords"
_KEY = "FreefallIsolated-v1"
_QUERY = ("/usr/bin/kwallet-query", "--folder", _FOLDER)
_READ = (*_QUERY, "--read-password", _KEY, _WALLET)
_WRITE = (*_QUERY, "--write-password", _KEY, _WALLET)
_MISSING = (
    "/usr/bin/gdbus", "call", "--session", "--dest", "org.kde.kwalletd6",
    "--object-path", "/modules/kwalletd6", "--method", "org.kde.KWallet.keyDoesNotExist",
    _WALLET, _FOLDER, _KEY,
)
_UNKNOWN = f"Failed to read entry {_KEY} value from the {_WALLET} wallet.\n".encode()
_LIMIT = 64 * 1024
_EMPTY = b"null"


def _run(command, payload=b""):
    env = {"PATH": "/usr/bin", "LC_ALL": "C", "QT_QPA_PLATFORM": "offscreen"}
    for name in ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        if name in os.environ:
            env[name] = os.environ[name]
    try:
        return subprocess.run(
            command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd="/", env=env, timeout=60, check=False, close_fds=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise WalletError("Cannot contact KDE Wallet. Check kwallet-query and the session bus.") from None


def _load():
    result = _run(_READ)
    if result.returncode == 0:
        raw = result.stdout.removesuffix(b"\n")
        if not raw or len(raw) >= _LIMIT:
            raise WalletError("Invalid KDE Wallet record size.")
        return raw
    # kwallet-query uses status 4 for multiple failures. Only the unknown-type
    # message plus a separate absence check qualifies as a first launch.
    if result.returncode == 4 and result.stdout == _UNKNOWN:
        missing = _run(_MISSING)
        if missing.returncode == 0 and missing.stdout.strip() == b"(true,)":
            return None
    raise WalletError("Cannot read FreefallIsolated-v1. Unlock kdewallet and check its Passwords folder.")


def _replace(raw):
    # One password write replaces the whole record. Some kwallet-query versions
    # report success without creating new keys, so always compare the readback.
    if _run(_WRITE, raw + b"\n").returncode or _load() != raw:
        raise WalletError(
            "KDE Wallet write could not be verified. If FreefallIsolated-v1 is absent, "
            "create it as a password with value null in kdewallet / Passwords, then retry."
        )


def _encode(data):
    if isinstance(data, dict):
        try:
            raw = json.dumps(data, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
            if len(raw) < _LIMIT and json.loads(raw) == data:
                return raw
        except (TypeError, ValueError, RecursionError, OverflowError):
            pass
    raise WalletError("Expected a JSON object smaller than 64 KiB.")


class Wallet:
    def read(self) -> dict | None:
        raw = _load()
        if raw is None or raw == _EMPTY:
            return None
        try:
            data = json.loads(raw.decode("ascii"))
        except (ValueError, RecursionError):
            raise WalletError("Invalid JSON in KDE Wallet.") from None
        if _encode(data) != raw:
            raise WalletError("Unexpected KDE Wallet record format.")
        return data

    def write(self, data: dict) -> None:
        _replace(_encode(data))

    def clear(self) -> None:
        # kwallet-query has no delete operation. Replace only our password with
        # a verified nonsecret tombstone. This is not server-side revocation.
        if _load() not in (None, _EMPTY):
            _replace(_EMPTY)
