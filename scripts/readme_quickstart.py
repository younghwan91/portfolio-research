#!/usr/bin/env python3
"""
README 의 Quick start 코드 블록을 꺼내 셸 스크립트로 내보낸다 — 첫 사용자 CI 잡이 쓴다.

README 가 코드와 어긋나면(명령 이름이 바뀌었거나 옵션이 사라졌거나) 첫 사용자가 맨 처음
치는 명령이 실패한다. 사람이 가끔 확인하는 대신 CI 가 README 의 블록을 **그대로** 돌린다.

    python scripts/readme_quickstart.py README.md                    # 블록 그대로
    python scripts/readme_quickstart.py README.md --local .          # 체크아웃을 시험

블록은 `<!-- QUICKSTART:START -->` 와 `<!-- QUICKSTART:END -->` 사이의 첫 ```bash 블록이다.

`--local PATH` 는 저장소 URL(`git+https://github.com/younghwan91/portfolio-research`)
만 로컬 체크아웃 경로로 바꾼다. README 의 `uvx --from git+…` 는 기본 브랜치(main)를 받으므로,
그대로 돌리면 PR 의 코드가 아니라 이미 릴리스된 코드를 시험하게 된다. 다른 글자는 건드리지
않는다. 경로는 슬래시로 쓴다(Windows 의 bash 가 역슬래시를 먹는다).

표준 라이브러리만 쓴다 — 패키지를 설치하기 전에 돈다.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

START = "<!-- QUICKSTART:START -->"
END = "<!-- QUICKSTART:END -->"
REPO_URL = "git+https://github.com/younghwan91/portfolio-research"
_BLOCK = re.compile(r"```bash\n(.*?)```", re.DOTALL)


def extract(readme: str) -> str:
    """README 본문에서 Quick start 블록의 명령을 꺼낸다.

    Args:
        readme: README 마크다운 전문.

    Returns:
        블록 안의 텍스트(마지막 줄바꿈 포함).

    Raises:
        ValueError: 표식이 없거나 둘 이상이거나, 그 사이에 bash 블록이 없거나, 블록이 빌 때.
    """
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError(f"README 에 {START} / {END} 표식이 정확히 한 쌍 있어야 한다")
    section = readme.split(START, 1)[1].split(END, 1)[0]
    match = _BLOCK.search(section)
    if match is None or not match.group(1).strip():
        raise ValueError("Quick start 구역에 비어 있지 않은 ```bash 블록이 없다")
    return match.group(1)


def localize(block: str, checkout: Path) -> str:
    """저장소 URL 을 로컬 체크아웃 경로로 바꾼다 — PR 의 코드를 시험하려고.

    Args:
        block: `extract` 결과.
        checkout: 저장소 체크아웃 경로.

    Returns:
        URL 을 바꾼 블록.

    Raises:
        ValueError: 블록에 저장소 URL 이 없을 때 — 바꿀 게 없으면 PR 코드를 시험하지 못한다.
    """
    if REPO_URL not in block:
        raise ValueError(f"Quick start 블록에 {REPO_URL} 가 없다 — 로컬 체크아웃으로 바꿀 수 없다")
    return block.replace(REPO_URL, checkout.resolve().as_posix())


def main(argv: list[str] | None = None) -> int:
    """README 의 Quick start 블록을 `set -eux` 셸 스크립트로 표준 출력에 쓴다.

    Args:
        argv: 명령줄 인자. None 이면 `sys.argv[1:]`.

    Returns:
        종료 코드 0.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("readme", type=Path)
    parser.add_argument("--local", type=Path, default=None, help="이 체크아웃으로 URL 을 바꾼다")
    args = parser.parse_args(argv)

    block = extract(args.readme.read_text(encoding="utf-8"))
    if args.local is not None:
        block = localize(block, args.local)
    sys.stdout.write("set -eux\n" + block)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
