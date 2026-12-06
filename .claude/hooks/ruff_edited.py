"""Claude Code hook (PostToolUse: Edit, Write). 에이전트가 고친 파이썬 파일에 ruff를 돌린다.

커밋할 때 pre-commit이 잡던 것(줄 길이, import 순서, 포맷)을 고친 직후에 잡는다.
자동으로 고칠 수 있는 것은 고치고, 남은 오류나 바뀐 사실은 stderr로 알린다. 종료 코드 2면
Claude Code가 stderr를 에이전트에게 보여 준다. 사람이 직접 고친 파일에는 돌지 않는다
(그쪽은 pre-commit이 맡는다).

입력은 stdin의 JSON이다 (tool_input.file_path). 형식은 Claude Code 문서의 Hooks reference.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

FEEDBACK = 2  # stderr를 에이전트에게 보여 준다. 도구 실행은 이미 끝났으므로 되돌리지는 않는다


def edited_python_file(payload: dict[str, object], root: Path) -> Path | None:
    """hook 입력에서 프로젝트 안의 .py 파일 경로를 꺼낸다. 대상이 아니면 None."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not raw.endswith(".py"):
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    if not path.is_file() or not path.is_relative_to(root):
        return None
    return path


def ruff(args: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    # 이 스크립트를 띄운 파이썬(프로젝트 venv)의 ruff를 쓴다. pre-commit, make lint와 같은 버전이다
    return subprocess.run(
        [sys.executable, "-m", "ruff", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0

    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
    path = edited_python_file(payload, root)
    if path is None:
        return 0

    before = path.read_bytes()
    # 안 쓰는 import(F401)는 지우지 않고 알리기만 한다. 에이전트는 import를 먼저 넣고 다음
    # 수정에서 쓰는 일이 많아서, 그 사이에 지워 버리면 방금 넣은 줄이 사라진다
    check = ruff(
        [
            "check",
            "--fix",
            "--extend-unfixable",
            "F401",
            "--quiet",
            "--output-format",
            "concise",
            str(path),
        ],
        root,
    )
    ruff(["format", "--quiet", str(path)], root)
    shown = path.relative_to(root).as_posix()

    if check.returncode != 0:
        detail = (check.stdout + check.stderr).strip()
        print(f"ruff found problems it could not fix in {shown}:\n{detail}", file=sys.stderr)
        return FEEDBACK
    if path.read_bytes() != before:
        print(f"ruff rewrote {shown}. Read it again before the next edit.", file=sys.stderr)
        return FEEDBACK
    return 0


if __name__ == "__main__":
    sys.exit(main())
