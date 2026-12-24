.PHONY: install test test-one lint format typecheck build quickstart ci run clean help

# 커버리지 하한 — .github/workflows/ci.yml 의 --cov-fail-under 와 같은 값으로 둔다.
# pyproject 에 두지 않는 이유: `make test-one` 이 테스트 하나로 전체 하한에 걸려 실패한다.
COV_MIN := 65
LINT_PATHS := src/ tests/ scripts/ run.py

help:
	@echo "사용 가능한 명령어:"
	@echo "  make install     - 의존성 설치 (dev 포함)"
	@echo "  make test        - 전체 테스트 실행"
	@echo "  make test-one    - 특정 테스트 실행 (예: make test-one T=tests/test_config.py::TestAllocationConfig::test_default_validation)"
	@echo "  make lint        - 코드 스타일 검사 (ruff check + format --check)"
	@echo "  make format      - 코드 자동 포맷 (ruff --fix + format)"
	@echo "  make typecheck   - 타입 검사 (mypy src/ scripts/ + run.py)"
	@echo "  make build       - sdist·wheel 빌드 + twine 메타데이터 검사 + 깨끗한 venv 설치 확인"
	@echo "  make quickstart  - README Quick start 블록을 빈 디렉터리에서 이 체크아웃으로 실행"
	@echo "  make ci          - CI(.github/workflows/ci.yml)와 같은 관문을 로컬에서 전부 실행"
	@echo "  make run         - 인터랙티브 메뉴 실행"
	@echo "  make clean       - 임시 파일 정리"

install:
	uv sync --extra dev --extra vaa

test:
	uv run pytest tests/ -v --cov=src/opt_portfolio --cov-report=term-missing

test-one:
	uv run pytest $(T) -v

lint:
	uv run ruff check $(LINT_PATHS)
	uv run ruff format --check $(LINT_PATHS)

format:
	uv run ruff check --fix $(LINT_PATHS)
	uv run ruff format $(LINT_PATHS)

typecheck:
	uv run mypy src/ scripts/
	uv run mypy run.py

build:
	rm -rf dist/
	uv build
	uvx twine@7.0.0 check --strict dist/*.whl dist/*.tar.gz
	sh scripts/check_wheel.sh dist

# README Quick start 블록 그대로(저장소 URL 만 이 체크아웃으로) — CI first-user 잡과 같다
quickstart:
	@tmp=$$(mktemp -d) && \
	uv run --no-project python scripts/readme_quickstart.py README.md --local . > "$$tmp/quickstart.sh" && \
	mkdir "$$tmp/first-user" && cd "$$tmp/first-user" && bash "$$tmp/quickstart.sh" && \
	test -s opt-factor-demo/tearsheet.html && rm -rf "$$tmp"

# CI 의 잡을 같은 순서·같은 명령으로 돈다: 잠금 확인 → pre-commit → lint → typecheck →
# 테스트(커버리지 하한) → 빌드 → 첫 사용자 Quick start. ci.yml 을 고치면 여기도 고친다.
ci:
	uv sync --locked --extra dev --extra vaa
	uv run pre-commit run --all-files --show-diff-on-failure
	$(MAKE) lint
	$(MAKE) typecheck
	uv run pytest tests/ --cov=src/opt_portfolio --cov-report=term-missing --cov-fail-under=$(COV_MIN)
	$(MAKE) build
	$(MAKE) quickstart

run:
	uv run python run.py

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete
	rm -rf .coverage htmlcov/ coverage.xml dist/ build/
	rm -f *.db *.duckdb
