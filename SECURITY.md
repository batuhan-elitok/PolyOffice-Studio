# Security Policy

## Local-First Security Architecture

PolyOffice Studio is built to run locally on `127.0.0.1` with zero external telemetry:

- **API Key Vault:** Optional API keys are encrypted at rest with Windows DPAPI (`CryptProtectData`) and masked in logs, UI responses, and backups.
- **Credential Leak Guard:** Prompts, logs, Second Brain notes, and tool outputs pass through `data_guard` checks to prevent accidental secret storage.
- **File & Shell Boundaries:** Agent file edits are restricted to the active project or explicitly allowed user directories, create pre-edit backups for 1-click Undo, and block sensitive OS folders.
- **Optional LAN / Phone Access:** Disabled by default. When enabled, requires a per-session token, enforces brute-force HTTP 429 rate-limiting, and supports instant token rotation or one-click shutdown.

## Reporting a Vulnerability

If you find a security issue (path traversal, command injection, token/credential exposure, DPAPI handling, or LAN access bypass):

1. **Do not open a public GitHub issue** with exploit details or reproduction payloads.
2. Report it privately using GitHub's **Security → Advisories → Report a vulnerability** feature on this repository, or contact the maintainer directly.
3. Include affected file paths, reproduction steps, and potential impact. Confirmed issues will be prioritized and covered with offline regression tests before release.
