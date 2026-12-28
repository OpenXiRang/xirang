"""Run smoke-safe fenced bash/console blocks from README.md and the skill manual.

Blocks tagged ``nocheck`` are skipped. Runnable blocks execute under the uv
workspace environment from a fresh temp cwd, 120s timeout per command.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = (ROOT / "README.md", ROOT / "docs" / "skills" / "xirang" / "SKILL.md")
TIMEOUT = 120
FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```", re.S | re.M)


def parse(path: Path) -> list[tuple[str, str, bool]]:
    text = path.read_text(encoding="utf-8")
    out: list[tuple[str, str, bool]] = []
    for m in FENCE.finditer(text):
        info, body = m.group(1).strip(), m.group(2)
        lang = info.split()[0] if info else ""
        if lang not in ("bash", "console"):
            continue
        out.append((info, body, "nocheck" in info.split()))
    return out


def commands(body: str, lang: str) -> list[str]:
    if lang == "bash":
        return [body]
    return [ln[2:].strip() for ln in body.splitlines() if ln.startswith("$ ") and ln[2:].strip()]


def wrap(cmd: str) -> str:
    """Run through the workspace env; map `ran`/`xirang` onto the CLI module."""
    if shutil.which("uv"):
        prefix = f'uv run --project "{ROOT}" '
    else:
        prefix = f'"{sys.executable}" '
    cmd = re.sub(r"(^|[;&|]\s+)ran\b", rf"\1{prefix}ran", cmd, flags=re.M)
    cmd = re.sub(r"(^|[;&|]\s+)xirang\b", rf"\1{prefix}xirang", cmd, flags=re.M)
    return cmd


def run_block(lang: str, body: str) -> tuple[bool, str]:
    env = os.environ.copy()
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
    env.setdefault("COLUMNS", "100")
    with tempfile.TemporaryDirectory(prefix="xirang-snippet-") as td:
        cmds = commands(body, lang)
        if not cmds:
            return True, "empty"
        for raw in cmds:
            try:
                proc = subprocess.run(
                    ["bash", "-lc", wrap(raw)],
                    cwd=td,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return False, f"timeout after {TIMEOUT}s: {raw}"
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
                return False, f"rc={proc.returncode}: {raw}\n" + "\n".join(tail)
        return True, f"{len(cmds)} cmd(s)"


def main() -> int:
    if not shutil.which("bash"):
        print("bash not found", file=sys.stderr)
        return 2
    ok = fail = skip = 0
    for path in DOCS:
        rel = path.relative_to(ROOT)
        if not path.is_file():
            print(f"missing {rel}", file=sys.stderr)
            return 2
        print(f"== {rel}")
        for info, body, skipped in parse(path):
            label = info or "block"
            if skipped:
                skip += 1
                print(f"  skip  {label}")
                continue
            good, detail = run_block(info.split()[0], body)
            if good:
                ok += 1
                print(f"  ok    {label}  {detail}")
            else:
                fail += 1
                print(f"  FAIL  {label}  {detail}")
    print(f"{ok} ok, {fail} failed, {skip} skipped")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
