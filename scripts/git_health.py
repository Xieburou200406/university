"""本仓库的离线健康检查与 Git bundle 备份工具（仅标准库，不访问网络）。

用法：
  python scripts/git_health.py check
  python scripts/git_health.py backup --output-dir <备份目录>

backup 只写入指定目录，不修改提交、分支、引用或工作区。
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run_git(*args: str) -> subprocess.CompletedProcess[str]:
    """执行只读或 bundle Git 命令并透传输出，失败时返回非零退出码。"""
    proc = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    if proc.returncode:
        raise RuntimeError(f"git {' '.join(args)} 失败（{proc.returncode}）")
    return proc


def check() -> None:
    """检查对象库、工作区与本地/远端跟踪分支差异，不访问网络。"""
    print("== git fsck --no-dangling ==")
    run_git("fsck", "--no-dangling")
    print("== git status --short --branch ==")
    run_git("status", "--short", "--branch")
    print("== HEAD...origin/main（左=仅本地，右=仅远端跟踪引用）==")
    run_git("rev-list", "--left-right", "--count", "HEAD...origin/main")


def backup(output_dir: Path) -> Path:
    """把 main 完整历史写入 bundle 并立即校验，返回备份路径。"""
    run_git("fsck", "--no-dangling")
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    short = run_git("rev-parse", "--short", "HEAD").stdout.strip()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bundle = output_dir / f"vol-demo-main-{stamp}-{short}.bundle"
    run_git("bundle", "create", str(bundle), "main")
    run_git("bundle", "verify", str(bundle))
    print(f"备份完成：{bundle}")
    return bundle


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="离线检查仓库健康")
    backup_parser = sub.add_parser("backup", help="备份 main 完整历史")
    backup_parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "check":
            check()
        else:
            backup(args.output_dir)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
