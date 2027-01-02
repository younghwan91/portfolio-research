#!/bin/sh
# 빌드된 wheel 을 깨끗한 venv 에 설치하고 콘솔 스크립트 셋이 뜨는지 본다.
# CI 의 build 잡과 `make build` 가 같이 쓴다 — 두 곳의 절차가 갈라지지 않게.
#
# 테스트는 편집 가능 설치(`uv sync`)로 돈다. 그래서 wheel 에서 모듈이 빠지거나
# [project.scripts] 경로가 틀려도 테스트는 전부 통과한다. 이 검사가 그 틈을 막는다.
# 의존성은 uv.lock 의 런타임 버전으로 고정한다(테스트가 돈 버전과 같게).
#
# 사용: sh scripts/check_wheel.sh [dist 디렉터리]   — 저장소 루트에서, `uv build` 다음에
set -eu

dist_dir=${1:-dist}

set -- "$dist_dir"/*.whl
if [ "$#" -ne 1 ] || [ ! -f "$1" ]; then
    echo "wheel 이 정확히 1개여야 한다: $dist_dir/*.whl — 먼저 'uv build'" >&2
    exit 1
fi
# 절대 경로로 — 아래에서 $tmp 로 cd 한 뒤에도 extra 설치에 쓴다.
wheel=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")

# PyPI 배포 이름은 portfolio-research(결정 D2). 이름이 바뀌면 `uvx --from portfolio-research`
# 안내와 trusted publisher 등록이 엇나간다 — wheel 파일 이름(정규화형)으로 확인한다.
case $(basename "$wheel") in
    portfolio_research-*.whl) ;;
    *) echo "wheel 이름이 portfolio_research-*.whl 이 아니다: $(basename "$wheel")" >&2; exit 1 ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 런타임 의존성만(dev 그룹·프로젝트 자신 제외, `vaa` extra 포함) 잠금 파일 그대로 내보낸다.
# 제약 파일일 뿐이라 extra 를 넣어도 기본 설치에 패키지가 늘지 않는다.
uv export --frozen --no-dev --extra vaa --no-emit-project --no-hashes \
    --output-file "$tmp/constraints.txt" >/dev/null

# 1) 기본 설치 — 팩터 엔진만큼 가벼워야 하고, 구 VAA 메뉴는 설치 안내로 끝나야 한다.
uv venv --quiet "$tmp/venv"
uv pip install --quiet --python "$tmp/venv/bin/python" \
    --constraint "$tmp/constraints.txt" "$wheel"

bin=$tmp/venv/bin
# 저장소 밖에서 실행해 src/ 가 아니라 설치된 패키지를 import 하게 한다.
cd "$tmp"
"$bin/opt-factor" --help >/dev/null
"$bin/opt-factor-tui" --help >/dev/null
# 타입 힌트 표시 파일이 빠지면 패키지를 import 하는 쪽의 mypy 가 타입을 전부 무시한다.
if ! "$bin/python" -c "import importlib.resources as r, sys; sys.exit(not (r.files('opt_portfolio') / 'py.typed').is_file())"; then
    echo "wheel 에 py.typed 가 없다" >&2
    exit 1
fi
for mod in yfinance matplotlib; do
    if "$bin/python" -c "import $mod" 2>/dev/null; then
        echo "기본 설치에 $mod 가 들어 있다 — vaa extra 로만 와야 한다" >&2
        exit 1
    fi
done
if printf '6\n' | "$bin/opt-portfolio" >/dev/null 2>"$tmp/vaa_err"; then
    echo "vaa extra 없이 opt-portfolio 가 성공했다 — 설치 안내로 끝나야 한다" >&2
    exit 1
fi
if ! grep -q 'portfolio-research\[vaa\]' "$tmp/vaa_err"; then
    echo "vaa extra 없을 때 opt-portfolio 가 설치 안내를 내지 않았다:" >&2
    cat "$tmp/vaa_err" >&2
    exit 1
fi

# 2) vaa extra 설치 — 구 VAA 메뉴가 뜬다. opt-portfolio 는 인자를 받지 않는 대화형 메뉴라
#    6(종료)을 넣어 메뉴까지 뜨는지 본다.
uv pip install --quiet --python "$bin/python" \
    --constraint "$tmp/constraints.txt" "$wheel[vaa]"
printf '6\n' | "$bin/opt-portfolio" >/dev/null

echo "wheel OK: $(basename "$wheel") — opt-factor · opt-factor-tui 기동, opt-portfolio 는 extra 없이 안내·[vaa] 로 기동 확인"
