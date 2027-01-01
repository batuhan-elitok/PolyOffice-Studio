"""Safe local Git status, unified diff, stage/commit, branch & worktree ops for PolyOffice Studio.

Zero external pip deps; runs `git` via strict argv lists (never shell=True) with
silent Windows subprocess flags and strict workspace path containment.
"""

from __future__ import annotations

import logging as _po_logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from polyoffice.providers.process_guard import silent_windows_popen_kwargs

_po_log = _po_logging.getLogger(__name__)

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$")
MAX_DIFF_BYTES = 160_000


def _run_git(cwd: Path, args: list[str], *, timeout: int = 20) -> tuple[bool, str, str]:
    git_exe = shutil.which("git")
    if not git_exe:
        return False, "", "Sistemde git bulunamadı."
    try:
        r = subprocess.run(
            [git_exe, "-c", "core.quotepath=false", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **silent_windows_popen_kwargs(),
        )
        return r.returncode == 0, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return False, "", f"git {args[0] if args else ''} zaman aşımına uğradı."
    except OSError as exc:
        return False, "", f"git çalıştırılamadı: {exc}"


def _find_git_root(start: Path) -> Path | None:
    p = Path(start).resolve()
    if not p.exists():
        return None
    ok, out, _ = _run_git(p, ["rev-parse", "--show-toplevel"], timeout=8)
    if not ok or not out.strip():
        return None
    return Path(out.strip()).resolve()


def _safe_rel_path(repo_root: Path, rel_path: str) -> str:
    raw = str(rel_path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or raw.startswith("-") or ".." in Path(raw).parts:
        raise ValueError("Geçersiz veya güvensiz dosya yolu.")
    cand = (repo_root / raw).resolve()
    try:
        cand.relative_to(repo_root)
    except ValueError as exc:
        raise ValueError("Dosya yolu depo sınırları dışında.") from exc
    return raw


def _validate_branch_name(name: str) -> str:
    b = str(name or "").strip()
    if not b or not _BRANCH_RE.match(b) or ".." in b or b.endswith("/") or b.endswith(".lock"):
        raise ValueError("Geçersiz dal adı (ör. feat/yeni-ozellik).")
    return b


def get_git_status(workspace_dir: Path) -> dict[str, Any]:
    root = _find_git_root(workspace_dir)
    if root is None:
        return {
            "is_repo": False,
            "root": str(workspace_dir),
            "branch": "",
            "files": [],
            "worktrees": [],
            "ahead": 0,
            "behind": 0,
        }

    ok_b, out_b, _ = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = out_b.strip() if ok_b else ""
    if not branch:
        ok_sym, out_sym, _ = _run_git(root, ["symbolic-ref", "--short", "HEAD"], timeout=8)
        if ok_sym and out_sym.strip():
            branch = out_sym.strip()

    ahead = 0
    behind = 0
    ok_ab, out_ab, _ = _run_git(root, ["rev-list", "--left-right", "--count", "@{u}...HEAD"])
    if ok_ab and out_ab.strip():
        parts = out_ab.strip().split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            behind, ahead = int(parts[0]), int(parts[1])

    ok_s, out_s, _ = _run_git(root, ["status", "--porcelain=v1", "-uall"])
    files: list[dict[str, Any]] = []
    if ok_s:
        for line in out_s.splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            rel = line[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip()
            rel = rel.strip('"')
            staged = xy[0] not in (" ", "?")
            unstaged = xy[1] != " "
            files.append({
                "path": rel,
                "xy": xy,
                "staged": staged,
                "unstaged": unstaged,
                "untracked": xy == "??",
            })

    worktrees: list[dict[str, str]] = []
    ok_w, out_w, _ = _run_git(root, ["worktree", "list", "--porcelain"])
    if ok_w:
        cur: dict[str, str] = {}
        for ln in out_w.splitlines():
            if not ln.strip():
                if cur:
                    worktrees.append(cur)
                    cur = {}
                continue
            if ln.startswith("worktree "):
                cur["path"] = ln[9:].strip()
            elif ln.startswith("branch "):
                cur["branch"] = ln[7:].strip().replace("refs/heads/", "")
            elif ln.startswith("HEAD "):
                cur["head"] = ln[5:].strip()[:10]
        if cur:
            worktrees.append(cur)

    ok_log, out_log, _ = _run_git(root, ["log", "-n", "6", "--oneline"])
    recent = [ln.strip() for ln in (out_log or "").splitlines() if ln.strip()] if ok_log else []

    return {
        "is_repo": True,
        "root": str(root),
        "branch": branch,
        "ahead": ahead,
        "behind": behind,
        "files": files[:200],
        "worktrees": worktrees[:24],
        "recent_commits": recent,
    }


def get_git_diff(workspace_dir: Path, rel_path: str = "", *, staged: bool = False) -> dict[str, Any]:
    root = _find_git_root(workspace_dir)
    if root is None:
        return {"ok": False, "error": "Bu klasör bir Git deposu değil.", "diff": ""}

    args = ["diff", "--no-color", "--unified=3"]
    if staged:
        args.append("--cached")
    clean_rel = ""
    if rel_path:
        clean_rel = _safe_rel_path(root, rel_path)
        args.extend(["--", clean_rel])

    ok, out, err = _run_git(root, args, timeout=15)
    effective_staged = staged
    # If unstaged diff is empty for a specific file, check staged index diff before untracked fallback
    if ok and not out.strip() and clean_rel and not staged:
        ok_c, out_c, _ = _run_git(root, ["diff", "--no-color", "--unified=3", "--cached", "--", clean_rel], timeout=15)
        if ok_c and out_c.strip():
            out = out_c
            effective_staged = True
    # If still empty and file is untracked, synthesize added-lines preview so user still sees its diff
    if ok and not out.strip() and clean_rel:
        is_tracked, _, _ = _run_git(root, ["ls-files", "--error-unmatch", "--", clean_rel], timeout=8)
        target = root / clean_rel
        if not is_tracked and target.is_file():
            try:
                raw_bytes = target.read_bytes()
                if b"\x00" in raw_bytes[:8192]:
                    out = (
                        f"--- /dev/null\n+++ b/{clean_rel}\n"
                        f"(İkili / binary dosya — {len(raw_bytes)} bayt, metin diff önizlemesi atlandı)"
                    )
                else:
                    raw = raw_bytes[:MAX_DIFF_BYTES].decode("utf-8", errors="replace")
                    lines = [f"+{ln}" for ln in raw.splitlines()]
                    out = f"--- /dev/null\n+++ b/{clean_rel}\n@@ -0,0 +1,{len(lines)} @@\n" + "\n".join(lines)
            except OSError as exc:
                _po_log.debug("untracked diff read failed: %s", exc)

    if len(out) > MAX_DIFF_BYTES:
        out = out[:MAX_DIFF_BYTES] + "\n... (diff kesildi)"
    return {"ok": ok, "path": clean_rel, "staged": effective_staged, "diff": out, "error": "" if ok else err.strip()}


def run_git_action(workspace_dir: Path, body: dict[str, Any]) -> dict[str, Any]:
    root = _find_git_root(workspace_dir)
    if root is None:
        raise ValueError("Bu proje klasörü bir Git deposu değil.")

    action = str(body.get("action") or "").strip().lower()
    if action == "stage":
        rel = _safe_rel_path(root, str(body.get("path") or ""))
        ok, out, err = _run_git(root, ["add", "--", rel])
        if not ok:
            raise ValueError(err.strip() or "Dosya sahnelenemedi.")
        return {"ok": True, "action": action, "path": rel, "message": f"Sahnelendi: {rel}"}

    if action == "stage_all":
        ok, out, err = _run_git(root, ["add", "-A"])
        if not ok:
            raise ValueError(err.strip() or "Değişiklikler sahnelenemedi.")
        return {"ok": True, "action": action, "message": "Tüm değişiklikler sahnelendi."}

    if action == "unstage":
        rel = _safe_rel_path(root, str(body.get("path") or ""))
        ok, out, err = _run_git(root, ["reset", "HEAD", "--", rel])
        if not ok:
            # Handle unborn HEAD (brand-new repo with zero commits)
            has_head, _, _ = _run_git(root, ["rev-parse", "--verify", "HEAD"], timeout=8)
            if not has_head:
                ok, out, err = _run_git(root, ["rm", "--cached", "--", rel])
        if not ok:
            raise ValueError(err.strip() or "Sahneleme geri alınamadı.")
        return {"ok": True, "action": action, "path": rel, "message": f"Sahnelemeden çıkarıldı: {rel}"}

    if action == "commit":
        msg = str(body.get("message") or "").strip()
        if not msg or len(msg) > 500:
            raise ValueError("Commit mesajı 1–500 karakter arasında olmalıdır.")
        if body.get("stage_all"):
            ok_a, _, err_a = _run_git(root, ["add", "-A"])
            if not ok_a:
                raise ValueError(err_a.strip() or "Dosyalar sahnelenemedi.")
        ok, out, err = _run_git(root, ["commit", "-m", msg])
        if not ok:
            raise ValueError(err.strip() or out.strip() or "Commit oluşturulamadı.")
        return {"ok": True, "action": action, "output": (out or "").strip()[:400], "message": "Commit kaydedildi."}

    if action == "create_branch":
        br = _validate_branch_name(str(body.get("branch") or ""))
        ok, out, err = _run_git(root, ["checkout", "-b", br])
        if not ok:
            raise ValueError(err.strip() or f"Dal oluşturulamadı: {br}")
        return {"ok": True, "action": action, "branch": br, "message": f"Yeni dala geçildi: {br}"}

    if action == "worktree_create":
        br = _validate_branch_name(str(body.get("branch") or ""))
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", br).strip("-")[:48] or "wt"
        wt_root = root / ".polyoffice_worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        # Keep local worktrees folder ignored in .git/info/exclude so git status stays clean
        try:
            excl = root / ".git" / "info" / "exclude"
            if excl.parent.is_dir():
                cur_ex = excl.read_text(encoding="utf-8", errors="replace") if excl.is_file() else ""
                if ".polyoffice_worktrees/" not in cur_ex:
                    sep = "" if (not cur_ex or cur_ex.endswith("\n")) else "\n"
                    excl.write_text(cur_ex + sep + ".polyoffice_worktrees/\n", encoding="utf-8")
        except OSError as exc:
            _po_log.debug("git exclude update skipped: %s", exc)
        wt_dir = (wt_root / slug).resolve()
        wt_dir.relative_to(root)
        ok, out, err = _run_git(root, ["worktree", "add", "-b", br, str(wt_dir)])
        if not ok:
            raise ValueError(err.strip() or f"Worktree oluşturulamadı: {br}")
        return {"ok": True, "action": action, "branch": br, "path": str(wt_dir), "message": f"İzole worktree oluşturuldu: {br}"}

    if action == "worktree_remove":
        raw_name = str(body.get("name") or "").strip()
        if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
            raise ValueError("Geçersiz worktree adı.")
        wt_dir = (root / ".polyoffice_worktrees" / raw_name).resolve()
        wt_dir.relative_to(root)
        ok, out, err = _run_git(root, ["worktree", "remove", "--force", str(wt_dir)])
        if not ok:
            raise ValueError(err.strip() or "Worktree silinemedi.")
        return {"ok": True, "action": action, "name": raw_name, "message": f"Worktree kaldırıldı: {raw_name}"}

    raise ValueError(f"Desteklenmeyen Git işlemi: {action}")
