# 접근성 로드맵 — 더 많은 사람이 키 없이 쓰게 한다 (2026-12-06)

## 완료 기준

uv 만 깔린 사람이 Windows·macOS·Linux 어디서든 **API 키 없이 5분 안에** ① 게시된 결과를 보고
② 전체 파이프라인(적재 → 백테스트 → walk-forward → DSR/PBO → 리포트)을 직접 돌리고 ③ HTML 리포트를
손에 쥔다. 검증은 사람이 아니라 **CI 의 "첫 사용자" 잡**이 한다 — README 의 Quick start 명령을 빈
체크아웃에서 세 OS 로 그대로 실행한다. README 와 실제 동작이 어긋나면 CI 가 빨개진다.

## 점검 결과 (2026-12-06)

GitHub 이슈는 0건(열린 것·닫힌 것 모두), 열린 PR 도 없다. 그래서 새 클론에서 첫 사용자 경로를 직접
밟아 보고, 레포에 적힌 제약을 읽어 문제를 모았다.

| # | 발견 | 근거 |
|---|---|---|
| F1 | **팩터 엔진은 키 없이 한 걸음도 못 간다.** `status` 가 "`ingest` 로 적재하라"고 안내하지만 `ingest` 는 유료 Sharadar 전용이다. 저자 본인도 2026-09-14 에 구독을 해지해 스토어가 2026-09-10 에서 멈췄다. | `opt-factor status --store x.duckdb` 출력, `factor/cli.py` 의 provider 는 `sharadar`·`csv` 둘뿐 |
| F2 | 키 없이 되는 것은 `strategy_search_cost.py`(DSR/PBO 재현, 5초)와 구 VAA(yfinance) 뿐이다. 둘 다 동작은 확인했다(VAA → `SHY`). | 새 클론 실행 |
| F3 | 합성 PIT 스토어 생성기가 이미 있는데 `tests/factor/conftest.py::populate()` 안에 갇혀 있다. 데모로 꺼내면 F1 의 데모 경로가 거의 공짜로 생긴다. | conftest.py |
| F4 | `opt-factor --help` 가 깨진다 — 모듈 docstring 의 예시 JSON 이 한 문단으로 뭉개지고(`RawDescriptionHelpFormatter` 없음) `validate`·`backtest`·`optimize` 에는 help 가 없다. | `--help` 출력, `cli.py:526` |
| F5 | README 는 영어가 주 언어인데 README 가 시키는 명령(`strategy_search_cost.py`, `opt-factor factors`, CLI help)의 출력은 전부 한국어다. | 실행 출력 |
| F6 | 설치 진입점이 클론 + `make` 뿐이다. Windows 에는 `make` 가 기본으로 없다. 반면 `uvx --from git+https://github.com/younghwan91/portfolio-research opt-factor factors` 는 클론 없이 6초에 돈다. PyPI 의 `opt-portfolio`·`portfolio-research` 이름은 둘 다 비어 있다. | 실측 |
| F7 | `configs/` 에 JSON 36개 — 처음 온 사람은 어느 것부터 봐야 할지 모른다. `configs/README.md` 는 한국어뿐이다. | ls |
| F8 | 결과를 보려면 JSON 을 직접 열어야 한다. 노트북·인터랙티브 페이지가 없다(Pages 는 README 렌더링뿐). | ls, `_config.yml` |
| F9 | 기여 경로가 없다 — `CONTRIBUTING.md` 없음, Discussions 꺼짐, 이슈 템플릿은 옛 `.md` 형식. 가장 자연스러운 기여(DSL 팩터 추가)의 안내서도 없다. | `.github/` |
| F10 | 정합성: `CLAUDE.md` 는 "holdings CSV 공개는 미결정"이라 적었지만 `results/analysis/holdings_20260816.csv`·`holdings_today.csv` 는 2026-08-16(43575db)부터 이미 공개돼 있다. `pyproject.toml` 의 저자가 "Portfolio Management Team" 이다. | git log, pyproject |

## 단계

각 항목이 PR 하나다. 순서대로 머지하되 P0 안의 항목은 서로 독립이라 병렬로 할 수 있다.

### P0 — 결정 없이 바로 (키 없이 전부 돌게)

1. **`opt-factor demo`** — `populate()` 를 `src/opt_portfolio/factor/demo.py` 로 옮기고(conftest 는 이를
   import) 한 명령으로 합성 스토어 생성 → `backtest` → 짧은 `optimize` → `report` HTML 까지 돈다.
   출력·리포트 첫머리에 **"SYNTHETIC DATA — 수치에 의미 없음"** 을 박는다(§1-b: 좋아 보이는 숫자가
   실제로 오인되지 않게). `status` 의 "스토어가 없습니다" 안내에 `demo` 를 함께 적는다.
   목표: 1분 이내, 메모리 1GB 이내. 테스트: demo 가 끝까지 돌고 리포트 파일이 생긴다.
2. **CLI help 고치기** — `RawDescriptionHelpFormatter`, 모든 서브커맨드에 한 줄 help.
   테스트: 모든 서브커맨드에 help 가 있는지 검사(되돌아가지 않게).
3. **클론 없는 체험 경로** — README Quick start 를 `make` 없이 `uv run`/`uvx` 명령으로 바꾸고
   `make` 는 개발자용으로 내린다. 첫 줄: `uvx --from git+…/portfolio-research opt-factor demo`.
4. **첫 사용자 CI 잡** — README 의 Quick start 코드 블록을 추출해 빈 체크아웃에서
   ubuntu·windows·macos 로 실행한다. 이것이 완료 기준의 검증 장치이자, README 가 코드와 다시 어긋나지
   않게 막는 체크다(`CLAUDE.md` '구현이 문서와 어긋나면' 규칙의 자동화).
5. **결과 탐색 노트북** — `notebooks/explore_results.ipynb`: `results/oos/` 만 읽어 누적수익·낙폭·
   DSR/PBO 를 그린다. README 에 Colab 배지. 설치 0, 키 0.
6. **`configs/` 길잡이** — `configs/README.md` 맨 위에 "여기서 시작" 3개(E안 `strategy_lean_timed`,
   스키마 예제 `strategy`, 기각 사례 `strategy_quantus`)와 영어판 `configs/README.en.md`.

### P1 — 언어

7. **사용자 대면 출력의 이중 언어** — 범위를 좁힌다: `demo`, `strategy_search_cost.py`, CLI help,
   `factors` 의 label 열만. `OPT_LANG=en|ko`(기본은 로케일). 내부 로그·연구 스크립트는 한국어 그대로.
8. **영어 개요 한 장** — `docs/factor-system/` 전체 번역은 하지 않는다. "어떻게 PIT 를 지키는가"
   한 장(`04-data-contract.md` §2 요약)만 영어로 쓴다.

### P2 — 무료 데이터 경로 (가장 큰 효과 — D1)

9. **스파이크(코드 전 실측, §4)** — 무료 소스의 커버리지를 실제로 잰다:
   - 재무: **SEC EDGAR Financial Statement Data Sets**(분기 벌크, 2009~, 무료). `sub.txt` 의 `filed`
     가 공시일이라 최초 공시 우선 PIT 가 성립하고, 폐지 기업도 공시 기록이 남는다.
   - 가격: 무료 소스는 폐지 종목 가격이 약하다(생존편향). 후보별로 Enron 이후 폐지 종목 몇 개를
     실제로 조회해 기록한다.
   - Sharadar 스토어(2026-09-10 까지)와 겹치는 구간에서 같은 팩터 값의 일치율을 잰다.
   결과는 `04-data-contract.md` 에 실측으로 남긴다.
   → **2026-12-20 실측 완료** (`04-data-contract.md` §6): 재무는 PIT·순위 일치 통과, 히스토리는
     2011Q3 부터, 무료 가격(Yahoo)은 폐지 종목 6.7% 만 → 생존편향 플래그를 단 채 구현한다.
10. **`--provider sec`** — 스파이크가 통과하면 구현. 생존편향이 남는 조합이면 스토어 메타데이터에
    `survivorship_biased=true` 를 기록하고 모든 리포트·`optimize` 결과에 경고를 찍는다(§1-b).
    부수 효과: 멈춘 저자 스토어도 2026-09 이후로 갱신돼 E안 재측정이 가능해진다.
    → **2026-12-20 구현** — `opt-factor ingest --provider sec`(`04-data-contract.md` §6.4). 티커 매핑이
      현재 상장사만 잡아 유니버스 자체도 생존편향이다(CIK 46% 제외). 플래그·경고는 `store_meta`.
      위 부수 효과는 아직 아니다 — 출처가 섞이지 않게 sec 는 새 스토어에만 적재한다.

### P3 — 배포·기여

11. **PyPI 배포** — `[project] name` 을 `portfolio-research` 로 바꾸고 `release.yml` 에 trusted
    publishing 추가(D2).
12. **기여 경로** — `CONTRIBUTING.md`(DSL 로 팩터 하나 추가하는 10줄 예제가 중심), 이슈 템플릿을
    폼(yml)으로, Discussions 켜기, `good first issue` 라벨.
13. **정리** — `pyproject.toml` 저자·Documentation URL.

## 하지 않는 것

- Docker 이미지: uv 가 이미 한 줄 설치를 준다. 유지비만 는다.
- 벤더 데이터 재배포: Sharadar 라이선스상 불가. 데모는 합성 데이터만 쓴다.
- 비용 가정 완화: 무료 경로에서도 정가 수수료·슬리피지 기본값 그대로(§1).
- 웹 앱/대시보드 서버: 노트북 + Pages 로 충분하다. 수요가 확인되면 다시 본다.

## 결정 (2026-12-06, 사용자)

- **D1** 무료 데이터 경로(P2)는 한다. 스파이크로 커버리지를 먼저 실측하고, 생존편향이 남는 조합도
  스토어 메타데이터 + 모든 리포트의 경고를 단 채로 허용한다.
- **D2** PyPI 배포 이름은 `portfolio-research`(레포명과 일치). import 경로 `opt_portfolio` 와 CLI
  `opt-factor` 는 그대로 둔다.
- **D3** 이미 공개된 holdings CSV 2개는 그대로 두고 공개로 확정한다 — `CLAUDE.md` 를 이 PR 에서 정정했다.
