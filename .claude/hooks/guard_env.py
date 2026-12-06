"""Claude Code hook (PreToolUse: Bash, PowerShell). .env를 건드리는 명령을 실행 전에 막는다.

.env에는 API 서비스 키와 비밀번호가 있다. 파일 도구(Read, Grep, Edit 등)는 settings.json의
permissions.deny가 막고, 그 규칙이 닿지 않는 셸 명령(cat .env 등)은 여기서 막는다.
종료 코드 2면 Claude Code가 명령을 실행하지 않고 stderr를 에이전트에게 보여 준다.

명령 문자열만 보는 검사라 완벽하지 않다. 예를 들어 .env를 여는 스크립트를 실행하는 것은
잡지 못한다. 실수로 읽는 것을 막는 장치이고, 비밀값 보호의 전부가 아니다.

입력은 stdin의 JSON이다 (tool_input.command). 형식은 Claude Code 문서의 Hooks reference.
"""

from __future__ import annotations

import json
import re
import sys

BLOCK = 2

# 경로 조각으로서의 .env 와 .env.<이름>. 예시 파일(.env.example)과 다른 이름(.envrc, os.environ,
# image.env)은 해당하지 않는다
_ENV_FILE = re.compile(r"(?<![\w.-])\.env(?!\.example(?![\w.-]))(?![\w-])")

_REASON = (
    "Blocked: this command touches .env, which holds the API key and passwords. "
    "Use the make targets (they pass the env file themselves) or read .env.example. "
    "If a value from .env is needed, ask the user."
)


def touches_env_file(command: str) -> bool:
    return _ENV_FILE.search(command) is not None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(command, str) and touches_env_file(command):
        print(_REASON, file=sys.stderr)
        return BLOCK
    return 0


if __name__ == "__main__":
    sys.exit(main())
