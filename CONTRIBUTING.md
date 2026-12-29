# Contributing to PolyOffice Studio

Contributions, bug reports, and security-focused PRs are welcome.

## Development Setup

- **OS:** Windows 10 / 11 (64-bit)
- **Python:** 3.11 or newer (zero third-party `pip` dependencies required)
- **Node.js:** 20+ (optional, used by CI for frontend JS syntax checks)

## Before Opening a Pull Request

1. Create a dedicated feature or fix branch off `master` (e.g., `fix/...` or `feat/...`).
2. Keep the codebase zero-dependency (Python standard library only).
3. Verify frontend JS syntax, Python compilation, and the full offline test suite:

```powershell
Get-ChildItem polyoffice/web_ui -Filter "*.js" | ForEach-Object { node --check $_.FullName }
python -B -m compileall -q polyoffice tests
python -B -m unittest discover -s tests -p "test_*.py" -q
```

4. Never commit personal profiles, API keys, local Second Brain vaults, or machine-specific paths.
5. Add offline unit tests covering any new behavior or bug fix.
