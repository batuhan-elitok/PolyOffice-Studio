"""Encrypted multi-provider account vault (Vault v2).

Stores multi-provider configurations and optional API secrets in a dedicated
Windows DPAPI sealed file (`providers.dpapi`), completely separate from legacy
SIWC `accounts.dpapi` and SQLite databases. Secrets never appear in logs,
SQLite tables, or public profile dicts.
"""
from contextlib import contextmanager
import ipaddress
import json
import os
from pathlib import Path
import stat
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .budget_guard import (
    AccountProfile,
    BillingMode,
    ProviderKind,
    default_billing_mode,
)
from .vault import MAX_VAULT_BYTES, _acquire_lock, _normal_file, protect
from .workspace import _check, _check_ancestors

VAULT_FILENAME = "providers.dpapi"
LOCK_FILENAME = "providers.lock"
MAX_ACCOUNTS = 64


def validate_secret(secret: str) -> str:
    if not isinstance(secret, str) or not 4 <= len(secret) <= 4096:
        raise ValueError("API anahtarı 4–4096 karakter olmalı.")
    if any(ord(c) <= 32 or ord(c) >= 127 for c in secret):
        raise ValueError("API anahtarı boşluk veya kontrol karakteri içeremez.")
    return secret


def validate_loopback_url(url: str) -> str:
    if not url:
        return "http://127.0.0.1:11434"
    parsed = urlsplit(url.strip())
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost") or parsed.query or parsed.fragment:
        raise ValueError("Yerel Ollama adresi yalnız http://127.0.0.1:<port> veya http://localhost:<port> olabilir.")
    port = parsed.port or 11434
    if not 1 <= port <= 65535:
        raise ValueError("Geçersiz yerel port.")
    return f"http://127.0.0.1:{port}"


def validate_openai_compat_url(url: str, *, allow_private_lan: bool = False) -> tuple[str, bool]:
    """Validate an OpenAI-compatible base URL (LM Studio/vLLM loopback OR remote HTTPS).

    Returns `(normalized_url_without_trailing_slash, is_loopback)`.
    """
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("OpenAI-uyumlu sağlayıcı için Base URL gerekli (ör. http://127.0.0.1:1234/v1 veya https://api.deepseek.com/v1).")
    if any(ord(c) <= 32 for c in raw) or len(raw) > 512:
        raise ValueError("Geçersiz Base URL biçimi.")
    parsed = urlsplit(raw)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Base URL içinde kimlik bilgisi, sorgu (?) veya # bölümü olamaz.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Geçerli bir sunucu adresi gerekli.")
    # Block link-local cloud metadata and unspecified addresses
    if host.startswith("169.254.") or host in ("0.0.0.0", "::", "[::]"):
        raise ValueError("Bu sunucu adresi güvenlik politikası gereği engellendi.")
    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    if not is_loopback:
        try:
            ip_obj = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            ip_obj = None
        if ip_obj is not None:
            if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified or ip_obj.is_reserved:
                raise ValueError("Bu sunucu adresi güvenlik politikası gereği engellendi.")
            if ip_obj.is_private and not allow_private_lan:
                raise ValueError("Özel yerel ağ (RFC 1918 / LAN) IP adresleri uzak OpenAI-uyumlu uç nokta olarak engellendi.")
        else:
            # DNS SSRF defense: if hostname resolves to loopback/metadata/private IP, reject it!
            import socket

            try:
                infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except OSError:
                infos = []
            for _fam, _st, _pr, _cn, sockaddr in infos:
                try:
                    rip = ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0])
                except ValueError:
                    continue
                if rip.is_loopback or rip.is_link_local or rip.is_multicast or rip.is_unspecified or rip.is_reserved:
                    raise ValueError("Bu alan adı dahili/metadata IP adresine çözümlendiği için güvenlik politikası gereği engellendi.")
                if rip.is_private and not allow_private_lan:
                    raise ValueError("Bu alan adı özel yerel ağ (RFC 1918 / LAN) IP adresine çözümlendiği için engellendi.")
    if is_loopback:
        if parsed.scheme not in ("http", "https"):
            raise ValueError("Yerel sunucu adresi http:// veya https:// ile başlamalı.")
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            raise ValueError("Geçersiz yerel port.")
        clean_host = "127.0.0.1" if host in ("127.0.0.1", "localhost") else "[::1]"
        netloc = f"{clean_host}:{port}" if port else clean_host
    else:
        if parsed.scheme != "https":
            raise ValueError("Uzak OpenAI-uyumlu uç noktalar güvenlik gereği yalnızca https:// olabilir.")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Geçersiz port.")
        netloc = f"{host}:{parsed.port}" if parsed.port else host
    path = (parsed.path or "").rstrip("/")
    if not path:
        path = "/v1"
    return f"{parsed.scheme}://{netloc}{path}", is_loopback


_ALLOWED_CLI_STEMS: dict[ProviderKind, frozenset[str]] = {
    ProviderKind.CODEX_CLI: frozenset({"codex"}),
    ProviderKind.GEMINI_CLI: frozenset({"gemini"}),
    ProviderKind.CLAUDE_CLI: frozenset({"claude"}),
    ProviderKind.ANTIGRAVITY_CLI: frozenset({"agy", "antigravity"}),
}


def validate_cli_path(kind: ProviderKind, raw_path: str) -> str:
    """Validate an HTTP-submitted custom CLI executable path against strict provider allowlists."""
    clean = str(raw_path or "").strip()
    if not clean:
        return ""
    if len(clean) > 400 or any(ord(c) < 32 for c in clean):
        raise ValueError("Geçersiz CLI yürütülebilir dosya yolu.")
    if any(ch in clean for ch in (";", "&", "|", "`", ">", "<", "\n", "\r")):
        raise ValueError("CLI yolunda kabuk kontrol karakterleri kullanılamaz.")
    allowed_stems = _ALLOWED_CLI_STEMS.get(kind)
    if not allowed_stems:
        raise ValueError("Bu sağlayıcı türü için özel CLI yolu tanımlanamaz.")
    name = Path(clean).name.lower()
    stem = name.rsplit(".", 1)[0] if name.endswith((".exe", ".cmd", ".bat")) else name
    if stem not in allowed_stems:
        allowed_txt = ", ".join(sorted(allowed_stems))
        raise ValueError(
            f"Güvenlik engeli: '{kind.value}' için CLI dosyası yalnızca izinli adlardan ({allowed_txt}) biri olabilir."
        )
    return clean


class _DPAPICipher:
    def seal(self, raw: bytes) -> bytes:
        return protect(raw, decrypt=False)

    def unseal(self, raw: bytes) -> bytes:
        return protect(raw, decrypt=True)


class ProviderVault:
    """Multi-provider encrypted account store with atomic replace and file locking."""

    def __init__(self, root: Path | str, *, cipher=None):
        self.root = Path(root).absolute()
        if cipher is None:
            if os.name != "nt":
                raise RuntimeError("Windows DPAPI veya açık şifreleyici gerekli.")
            self._cipher = _DPAPICipher()
        else:
            self._cipher = cipher

    @contextmanager
    def _locked_state(self):
        _check_ancestors(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        if not stat.S_ISDIR(_check(self.root).st_mode):
            raise OSError("provider_vault_unsafe_path")
        path = self.root / VAULT_FILENAME
        lock_path = self.root / LOCK_FILENAME
        _normal_file(lock_path)
        with lock_path.open("a+b") as lock:
            locked_file = os.fstat(lock.fileno())
            visible = _normal_file(lock_path)
            if visible is None or (locked_file.st_dev, locked_file.st_ino) != (visible.st_dev, visible.st_ino):
                raise OSError("provider_vault_unsafe_path")
            if os.name == "nt":
                import msvcrt
                _acquire_lock(lock, msvcrt)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                info = _normal_file(path)
                if info is None:
                    state = {"version": 2, "accounts": {}}
                else:
                    with path.open("rb") as stream:
                        raw = stream.read(MAX_VAULT_BYTES + 1)
                    if len(raw) > MAX_VAULT_BYTES:
                        raise OSError("provider_vault_size")
                    state = json.loads(self._cipher.unseal(raw).decode("utf-8"))
                    if (
                        not isinstance(state, dict)
                        or state.get("version") != 2
                        or not isinstance(state.get("accounts"), dict)
                    ):
                        raise ValueError("provider_vault_invalid")
                before = json.dumps(state, sort_keys=True)
                yield state
                after = json.dumps(state, sort_keys=True)
                if not path.exists() or before != after:
                    sealed = self._cipher.seal(after.encode("utf-8"))
                    with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as tmp:
                        tmp_path = Path(tmp.name)
                        try:
                            tmp.write(sealed)
                            tmp.flush()
                            os.fsync(tmp.fileno())
                        except BaseException:
                            tmp.close()
                            tmp_path.unlink(missing_ok=True)
                            raise
                    try:
                        _normal_file(path)
                        os.replace(tmp_path, path)
                    finally:
                        tmp_path.unlink(missing_ok=True)
            finally:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _to_profile(record: dict) -> AccountProfile:
        return AccountProfile(
            id=record["id"],
            label=record["label"],
            kind=ProviderKind(record["kind"]),
            billing_mode=BillingMode(record["billing_mode"]),
            enabled=bool(record.get("enabled", True)),
            max_calls_per_job=int(record.get("max_calls_per_job", 24)),
            max_daily_calls=int(record.get("max_daily_calls", 200)),
            max_daily_usd=float(record.get("max_daily_usd", 0.0)),
            max_concurrency=int(record.get("max_concurrency", 2)),
            cli_path=str(record.get("cli_path", "")),
            base_url=str(record.get("base_url", "")),
            default_model=str(record.get("default_model", "")),
            default_effort=str(record.get("default_effort", "default")),
            created_at=int(record.get("created_at", 0)),
            has_secret=bool(record.get("secret")),
            notes=str(record.get("notes", "")),
            profile_dir=str(record.get("profile_dir", "")),
        )

    def list_accounts(self) -> list[AccountProfile]:
        with self._locked_state() as state:
            profiles = [self._to_profile(rec) for rec in state["accounts"].values()]
        profiles.sort(key=lambda p: (p.created_at, p.label.lower()))
        return profiles

    def get_account(self, account_id: str) -> AccountProfile:
        with self._locked_state() as state:
            rec = state["accounts"].get(account_id)
            if not rec:
                raise KeyError("Hesap bulunamadı.")
            return self._to_profile(rec)

    def get_secret(self, account_id: str) -> str | None:
        with self._locked_state() as state:
            rec = state["accounts"].get(account_id)
            if not rec:
                raise KeyError("Hesap bulunamadı.")
            return rec.get("secret")

    def add_account(
        self,
        label: str,
        kind: ProviderKind | str,
        *,
        billing_mode: BillingMode | str | None = None,
        secret: str | None = None,
        cli_path: str = "",
        base_url: str = "",
        default_model: str = "",
        default_effort: str = "default",
        max_calls_per_job: int = 24,
        max_daily_calls: int = 200,
        max_daily_usd: float = 0.0,
        max_concurrency: int = 2,
        enabled: bool = True,
        notes: str = "",
        profile_dir: str = "",
    ) -> AccountProfile:
        kind = ProviderKind(kind)
        clean_secret = None
        clean_base_url = ""
        if kind is ProviderKind.OPENAI_COMPAT:
            clean_base_url, is_loopback = validate_openai_compat_url(base_url)
            if billing_mode is None:
                mode = BillingMode.LOCAL_ZERO_COST if is_loopback else BillingMode.API_BUDGETED
            else:
                mode = BillingMode(billing_mode)
            if not is_loopback and mode is BillingMode.LOCAL_ZERO_COST:
                raise ValueError("Uzak HTTPS uç nokta yerel ücretsiz (local_zero_cost) modunda kaydedilemez.")
            if secret:
                clean_secret = validate_secret(secret)
            elif not is_loopback:
                raise ValueError("Uzak OpenAI-uyumlu sağlayıcı için API anahtarı gerekli (yerel 127.0.0.1 için isteğe bağlı).")
        else:
            mode = default_billing_mode(kind) if billing_mode is None else BillingMode(billing_mode)
            if kind in (ProviderKind.OPENAI_API, ProviderKind.GEMINI_API, ProviderKind.ANTHROPIC_API):
                if not secret:
                    raise ValueError("API sağlayıcısı için geçerli API anahtarı gerekli.")
                clean_secret = validate_secret(secret)
            elif secret is not None and secret != "":
                raise ValueError("CLI/yerel/mock hesapta ham API anahtarı saklanmaz.")

            clean_base_url = validate_loopback_url(base_url) if kind is ProviderKind.OLLAMA_LOCAL else ""
            if kind is not ProviderKind.OLLAMA_LOCAL and base_url:
                raise ValueError("Özel base_url yalnızca yerel Ollama veya OpenAI-uyumlu uç noktalar için kullanılabilir.")

        account_id = str(uuid4())
        now = int(time.time())
        profile = AccountProfile(
            id=account_id,
            label=label.strip(),
            kind=kind,
            billing_mode=mode,
            enabled=enabled,
            max_calls_per_job=max_calls_per_job,
            max_daily_calls=max_daily_calls,
            max_daily_usd=float(max_daily_usd),
            max_concurrency=max_concurrency,
            cli_path=cli_path.strip(),
            base_url=clean_base_url,
            default_model=default_model.strip(),
            default_effort=default_effort,
            created_at=now,
            has_secret=bool(clean_secret),
            notes=notes.strip()[:500],
            profile_dir=profile_dir.strip()[:500],
        )
        with self._locked_state() as state:
            if len(state["accounts"]) >= MAX_ACCOUNTS:
                raise ValueError("En fazla 64 sağlayıcı hesabı eklenebilir.")
            if any(rec["label"].casefold() == profile.label.casefold() for rec in state["accounts"].values()):
                raise ValueError("Bu etiketle kayıtlı bir hesap zaten var.")
            record = profile.to_public_dict()
            record.pop("family", None)
            record.pop("has_secret", None)
            if clean_secret is not None:
                record["secret"] = clean_secret
            state["accounts"][account_id] = record
        return profile

    def update_account(self, account_id: str, **changes) -> AccountProfile:
        allowed = {
            "label",
            "billing_mode",
            "enabled",
            "max_calls_per_job",
            "max_daily_calls",
            "max_daily_usd",
            "max_concurrency",
            "cli_path",
            "base_url",
            "default_model",
            "default_effort",
            "notes",
            "profile_dir",
            "secret",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError("Desteklenmeyen hesap alanı: " + ", ".join(sorted(unknown)))
        with self._locked_state() as state:
            rec = state["accounts"].get(account_id)
            if not rec:
                raise KeyError("Hesap bulunamadı.")
            updated = dict(rec)
            kind = ProviderKind(updated["kind"])
            if "label" in changes:
                new_label = str(changes["label"]).strip()
                if any(k != account_id and v["label"].casefold() == new_label.casefold() for k, v in state["accounts"].items()):
                    raise ValueError("Bu etiketle başka bir hesap zaten var.")
                updated["label"] = new_label
            if "billing_mode" in changes:
                updated["billing_mode"] = BillingMode(changes["billing_mode"]).value
            for field_name in ("enabled", "max_calls_per_job", "max_daily_calls", "max_daily_usd", "max_concurrency", "default_effort"):
                if field_name in changes:
                    updated[field_name] = changes[field_name]
            for text_field in ("cli_path", "default_model"):
                if text_field in changes:
                    updated[text_field] = str(changes[text_field]).strip()
            if "notes" in changes:
                updated["notes"] = str(changes["notes"]).strip()[:500]
            if "base_url" in changes:
                if kind is ProviderKind.OLLAMA_LOCAL:
                    updated["base_url"] = validate_loopback_url(str(changes["base_url"]))
                elif changes["base_url"]:
                    raise ValueError("Özel base_url yalnızca yerel Ollama için kullanılabilir.")
            if "secret" in changes:
                if kind not in (ProviderKind.OPENAI_API, ProviderKind.GEMINI_API, ProviderKind.ANTHROPIC_API):
                    raise ValueError("CLI/yerel/mock hesapta ham API anahtarı saklanmaz.")
                updated["secret"] = validate_secret(changes["secret"])
            profile = self._to_profile(updated)
            state["accounts"][account_id] = updated
            return profile

    def delete_account(self, account_id: str) -> bool:
        with self._locked_state() as state:
            if account_id not in state["accounts"]:
                return False
            del state["accounts"][account_id]
            return True

    def ensure_detected_accounts(self, detected: dict[ProviderKind, str]) -> list[AccountProfile]:
        """Register missing CLI/local accounts for explicitly detected local tools."""
        labels = {
            ProviderKind.ANTIGRAVITY_CLI: "Antigravity CLI (Neon / Carbon / Claude)",
            ProviderKind.CODEX_CLI: "Codex CLI (ChatGPT Abonelik)",
            ProviderKind.GEMINI_CLI: "Gemini CLI (Google Abonelik)",
            ProviderKind.CLAUDE_CLI: "Claude Code CLI (Abonelik)",
            ProviderKind.OLLAMA_LOCAL: "Ollama (Yerel)",
        }
        added = []
        existing = self.list_accounts()
        existing_kinds = {a.kind for a in existing}
        for kind, path_or_url in detected.items():
            if kind in existing_kinds or kind not in labels:
                continue
            kwargs = {"base_url": path_or_url} if kind is ProviderKind.OLLAMA_LOCAL else {"cli_path": path_or_url}
            added.append(self.add_account(labels[kind], kind, **kwargs))
        return added


SECRETS_FILENAME = "secrets.dpapi"
SECRETS_LOCK_FILENAME = "secrets.lock"
MAX_NAMED_SECRETS = 128


class NamedSecretVault:
    """General-purpose Windows DPAPI encrypted key-value store for MCP env, plugins & media APIs.

    Never returns plaintext values in list APIs; values are only resolved inside local backend
    processes when invoking an authorized MCP server, plugin, or image/video tool.
    """

    def __init__(self, root: Path | str, *, cipher=None):
        self.root = Path(root).absolute()
        if cipher is None:
            if os.name != "nt":
                raise RuntimeError("Windows DPAPI veya açık şifreleyici gerekli.")
            self._cipher = _DPAPICipher()
        else:
            self._cipher = cipher

    @staticmethod
    def validate_name(name: str) -> str:
        import re as _re
        clean = str(name or "").strip()
        if not _re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,63}", clean):
            raise ValueError("Anahtar adı harfle başlamalı ve 2–64 [A-Za-z0-9_.-] karakter olmalıdır.")
        return clean

    @staticmethod
    def validate_value(value: str) -> str:
        raw = str(value or "").strip()
        if not 1 <= len(raw) <= 8192:
            raise ValueError("Gizli değer 1–8192 karakter arasında olmalıdır.")
        if any(ord(c) < 32 and c not in ("\t", "\n", "\r") for c in raw):
            raise ValueError("Gizli değer geçersiz kontrol karakteri içeriyor.")
        return raw

    @contextmanager
    def _locked_map(self):
        _check_ancestors(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        if not stat.S_ISDIR(_check(self.root).st_mode):
            raise OSError("secret_vault_unsafe_path")
        path = self.root / SECRETS_FILENAME
        lock_path = self.root / SECRETS_LOCK_FILENAME
        _normal_file(lock_path)
        with lock_path.open("a+b") as lock:
            locked_file = os.fstat(lock.fileno())
            visible = _normal_file(lock_path)
            if visible is None or (locked_file.st_dev, locked_file.st_ino) != (visible.st_dev, visible.st_ino):
                raise OSError("secret_vault_unsafe_path")
            if os.name == "nt":
                import msvcrt
                _acquire_lock(lock, msvcrt)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                state: dict[str, dict] = {}
                if _normal_file(path) is not None:
                    blob = path.read_bytes()
                    if len(blob) > MAX_VAULT_BYTES:
                        raise ValueError("Gizli kasa boyutu sınırı aşıldı.")
                    if blob:
                        raw = self._cipher.unseal(blob).decode("utf-8")
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict):
                            state = parsed
                before = json.dumps(state, sort_keys=True, ensure_ascii=False)
                yield state
                after = json.dumps(state, sort_keys=True, ensure_ascii=False)
                if after != before:
                    sealed = self._cipher.seal(after.encode("utf-8"))
                    fd, tmp_name = tempfile.mkstemp(dir=str(self.root), prefix=".sec_", suffix=".tmp")
                    try:
                        os.write(fd, sealed)
                        os.close(fd)
                        os.replace(tmp_name, path)
                    except Exception:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                        try:
                            os.unlink(tmp_name)
                        except OSError:
                            pass
                        raise
            finally:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    try:
                        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def set_secret(self, name: str, value: str, *, description: str = "") -> dict:
        key = self.validate_name(name)
        val = self.validate_value(value)
        with self._locked_map() as state:
            if key not in state and len(state) >= MAX_NAMED_SECRETS:
                raise ValueError(f"En fazla {MAX_NAMED_SECRETS} gizli anahtar saklanabilir.")
            state[key] = {
                "value": val,
                "description": str(description or "").strip()[:160],
                "updated_at": int(time.time()),
            }
        return {"name": key, "description": str(description or "").strip()[:160], "saved": True}

    def get_secret(self, name: str) -> str | None:
        key = str(name or "").strip()
        if not key:
            return None
        if key.startswith("vault:"):
            key = key[6:].strip()
        with self._locked_map() as state:
            rec = state.get(key)
            if isinstance(rec, dict) and isinstance(rec.get("value"), str):
                return rec["value"]
        return None

    def list_names(self) -> list[dict]:
        with self._locked_map() as state:
            out = [
                {
                    "name": k,
                    "description": str(v.get("description") or "") if isinstance(v, dict) else "",
                    "updated_at": int(v.get("updated_at") or 0) if isinstance(v, dict) else 0,
                }
                for k, v in state.items()
            ]
        out.sort(key=lambda x: x["name"].lower())
        return out

    def delete_secret(self, name: str) -> bool:
        key = str(name or "").strip()
        with self._locked_map() as state:
            if key not in state:
                return False
            del state[key]
            return True

    def resolve_template(self, text: str) -> str:
        """Replace `{{secret:NAME}}` placeholders with DPAPI-unsealed values."""
        import re as _re
        raw = str(text or "")
        if "{{secret:" not in raw:
            return raw

        def _sub(m) -> str:
            val = self.get_secret(m.group(1))
            if val is None:
                raise ValueError(f"Kasada kayıtlı gizli anahtar bulunamadı: '{m.group(1)}'")
            return val

        return _re.sub(r"\{\{secret:([A-Za-z][A-Za-z0-9_.-]{1,63})\}\}", _sub, raw)
