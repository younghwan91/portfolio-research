<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/wordmark-dark.svg">
  <img alt="portfolio-research" src="docs/images/brand/wordmark-light.svg" width="306" height="52">
</picture>

# portfolio-research

**탐색 비용을 스스로 정산하는 미국 주식 팩터 연구 — walk-forward 검증, Deflated Sharpe·PBO 관문, 기각 기록까지 함께 공개하는 도구**

상장폐지 종목을 포함한 point-in-time 데이터 위에서 조용한 절단 없이 검증하고, 기각 기록까지 남깁니다.

[![CI](https://github.com/younghwan91/portfolio-research/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/portfolio-research/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/portfolio-research/blob/main/notebooks/explore_results.ipynb)

[가이드](docs/guide.ko.md) · [팩터 라이브러리](docs/factor-library.ko.md) · [연구 저널](docs/journal/README.ko.md) · [English](README.md)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/performance-dark.png">
  <img alt="대형주 5팩터 + 200일 타이밍의 walk-forward 검증 구간 누적 성장, 2002-12부터 2026-08까지. 날짜마다 그 시점의 S&P 500 편입으로 재면 15bps 7배, 50bps 4배이고 SPY는 14배입니다. 68배인 회색 점선은 미래 편입을 선반영한 고정 목록 실행으로, 무효입니다. 세로축 로그" src="docs/images/performance-light.png" width="100%">
</picture>

<p align="center"><sub>세로축은 로그 스케일입니다 — 기울기가 같으면 수익률이 같습니다. 2008·2022 등의 평평한 구간은 200일 이동평균이 현금으로 전환한 자리입니다. 점선은 무효가 된 선반영 실행으로, 무엇이 바뀌었는지 보여 주려고 남겼습니다.</sub></p>

## 빠른 시작

[uv](https://docs.astral.sh/uv/)만 있으면 됩니다(Python 은 uv 가 받아 옵니다). 클론도 API 키도 필요 없고, Windows·macOS·Linux 에서 똑같이 동작합니다.

<!-- QUICKSTART:START -->
```bash
uvx --from git+https://github.com/younghwan91/portfolio-research opt-factor demo
```
<!-- QUICKSTART:END -->

`demo` 는 합성 PIT 스토어를 만들어 backtest → 짧은 walk-forward optimize → HTML 리포트(`opt-factor-demo/tearsheet.html`)까지 1분 안에 돌립니다. **합성 데이터라 수치에는 의미가 없습니다** — 결과가 아니라 파이프라인을 보여 줍니다. CI 가 이 블록을 그대로 Ubuntu·Windows·macOS 에서 실행합니다.

### 개발

코드를 고치거나 공개 수치를 재현하려면 클론합니다. `make` 는 선택이며, 각 타깃이 `uv` 명령 하나입니다.

```bash
git clone https://github.com/younghwan91/portfolio-research
cd portfolio-research
uv sync --extra dev --extra vaa                      # = make install
uv run pytest                                        # 오프라인 테스트, API 키 불필요
uv run python scripts/strategy_search_cost.py        # results/oos/ 기준 DSR/PBO 재현 (~6초)
```

첫 PyPI 릴리스가 나오면([#99](https://github.com/younghwan91/portfolio-research/issues/99)에서 추적, 아직 배포 전) 클론 없이 CLI 를 설치할 수 있습니다: `uv tool install portfolio-research`, 한 번만 돌릴 땐 `uvx --from portfolio-research opt-factor --help`. 그 전까지는 저장소에서 설치합니다: `uv tool install git+https://github.com/younghwan91/portfolio-research`.

VAA 원본 대화형 메뉴(`opt-portfolio`, 무료 yfinance 데이터)는 선택 extra `vaa` 가 있어야 합니다. 기본 설치를 가볍게 두려고 뺐습니다: `uv tool install "portfolio-research[vaa] @ git+https://github.com/younghwan91/portfolio-research"`, 클론에서는 `make run`. Sharadar 전체 이력 `ingest`·`optimize`(메모리 5~12GB, 한 번에 하나씩 실행)·`holdings` 명령과 JSON 설정·환경 변수는 [사용법](docs/guide.ko.md#사용법)과 [설정](docs/guide.ko.md#설정)에 정리했습니다.

## 성과

> **지금 관문을 통과하는 전략은 없습니다.** 2026년 12월 재측정([#100](https://github.com/younghwan91/portfolio-research/issues/100))에서 운용 후보의 유니버스가 미래 정보를 쓰고 있었다는 사실을 확인했습니다. 고정 목록 `universe_sp500_ever.txt`에는 S&P 500에 **한 번이라도** 편입된 종목이 모두 들어 있어서, 종목이 지수에 편입되기 몇 년 전부터 후보가 되었습니다. 날짜마다 그 시점의 편입 여부로 다시 재면 대형주 E안은 SPY에 뒤지고 두 관문을 모두 통과하지 못합니다. 이 결과를 보고 튜닝하지 않았으며, 설정은 기록으로 그대로 남깁니다.

<!-- PERFORMANCE:START -->

*walk-forward 검증 구간 · 2002-12-31 – 2026-08-14 (23.6년) · 감사 수정을 반영해 2026-12-20 재측정*

**대형주 5팩터 + 200일 이평 타이밍** (`configs/strategy_lean_timed.json`)

| 지표 | 시점 기준 편입, 15bps | 시점 기준, 50bps | SPY (같은 구간) | *고정 목록, 15bps (선반영, 무효)* |
|---|---|---|---|---|
| 연평균 수익률 | **8.84%** | 6.27% | 11.68% | *19.56%* |
| 최대낙폭 | −25.8% | −28.2% | −55.2% | *−22.3%* |
| 변동성 | 13.3% | 13.5% | 18.6% | *16.1%* |
| Sharpe (무위험 5% 초과) | **0.327** | 0.147 | 0.419 | *0.881* |
| Calmar | 0.34 | 0.22 | 0.21 | *0.88* |
| Deflated Sharpe (파라미터 시도 72회, 관문 0.95) | **0.206** ✗ | 0.045 ✗ | — | *0.968* |
| Deflated Sharpe (전략 탐색 35회) | **0.305** ✗ | 0.078 ✗ | — | *0.908* ✗ |
| PBO (35개 구성 CSCV · 월별 · S=16) | 판정 불가 | — | — | *0.283 (0.115~0.66)* |

**방어 장치를 모두 켠 채로 측정했습니다.** 최소 주가 $5, 최소 거래대금 $1M, 슬리피지가 모두 적용됩니다. 시점 기준 실행은 유니버스에 그날 이전 가장 최근 분기 `sp500` 스냅샷의 구성종목만 남기고, 나머지 조건은 바꾸지 않습니다. 임시 스크립트로 잰 값이고, 산출물은 `results/remeasure-2026-12/`에 있습니다. 이제 시점 기준 편입이 엔진 기본값입니다(`universe.index_membership: "sp500"`, 스냅샷 사이 편입·편출 이벤트까지 반영). 같은 E안을 이 방식으로 재면 Sharpe 0.347 · DSR 0.234로 여전히 관문 아래입니다. 고정 목록으로 잰 실행의 보유 종목 가운데 매수일에 실제 지수 구성종목이었던 것은 32%뿐입니다. SIZE 팩터가 목록 안의 작은 종목을 골랐는데, 이들은 대부분 아직 편입되지 않은 종목이었습니다.

슬리피지를 15bps에서 50bps로 올리면 연 수익률이 2.6%p 줄어듭니다.

PBO는 판정할 수 없습니다. 35개 구성 가운데 이번 재측정 실행은 하나뿐이고, 나머지 34개는 감사 전 산출물입니다. 그중 29개에는 #86에서 고친 '폴드가 현금으로 시작하는' 결함이 남아 있습니다. 게다가 값이 순위 기준, 블록 수, 주기에 따라 0.115에서 0.66까지 움직입니다. `uv run python scripts/strategy_search_cost.py`를 실행하면 `results/oos/`만으로 모든 변형을 출력합니다.

<!-- PERFORMANCE:END -->

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/portfolio-research/blob/main/notebooks/explore_results.ipynb) `results/oos/`만 읽어 누적수익·낙폭·DSR/PBO를 브라우저에서 그립니다: [`notebooks/explore_results.ipynb`](notebooks/explore_results.ipynb) (설치·키 불필요). 전략 탐색 산출물 35개를 읽으므로 노트북의 E안은 무효가 된 고정 목록 실행입니다.

- **감사 수정만의 효과:** 같은 스토어 복사본과 고정 목록에서 코드 수정만으로 E안의 연평균 수익률이 15.85%에서 19.56%로 바뀌었습니다. 이 중 +3.5%p는 #86에서 나왔습니다. 12월 31일이 주말인 해에는 옛 코드가 폴드의 1분기 내내 현금을 들고 있었습니다. 유니버스 선반영은 이와 별개이고 더 큰 효과입니다. 자세한 내용은 [07-experiment-log §5.8](docs/factor-system/07-experiment-log.md)에 있습니다.
- **TAA 9개 사전등록, 9개 전부 기각** (`PBO 0.778`) — [`docs/taa/01-results.md`](docs/taa/01-results.md)와 [전술적 자산배분](docs/guide.ko.md#전술적-자산배분--9개-사전등록-9개-기각)을 참고하세요.
- **초소형주 표제 철회** — CAGR 23.78%를 기록하던 초소형주 8팩터 전략은 필수 방어 장치를 켜자 Sharpe `1.047 → −0.224`로 무너졌습니다([폐기한 것과 그 대가](docs/guide.ko.md#폐기한-것과-그-대가)).

## 무엇이 들어 있나

세 개의 격리된 서브시스템이 서로 다른 질문에 답하고, 같은 과최적화 관문(Deflated Sharpe + PBO)으로 평가합니다. `taa/` → `factor.research.overfitting`을 제외하면 서로를 import하지 않습니다.

| | **팩터 엔진** (`factor/`) | **TAA 자산배분** (`taa/`) | **VAA 원본** (`strategies/`) |
|---|---|---|---|
| 질문 | 어떤 종목을 살까 | 어떤 자산군으로 갈아탈까 | (같음 — 첫 시도) |
| 대상 | 미국 개별주 (20,931종목, 1997~2026) | ETF 18종 | ETF 7~11종 |
| 데이터 | Sharadar 직판 (PIT · 상장폐지 포함) | Sharadar 펀드 벌크 (`closeadj`) | yfinance 일간 종가 |
| 진입점 | `opt-factor` · `opt-factor-tui` | `scripts/run_taa.py` | `make run` · `run.py` |
| 결과 | **채택 0건** — 대형주 후보는 시점 기준 편입에서 탈락 | **채택 0건** — 9개 전부 PBO 관문 탈락 | 보존 — 왜 실패했는지의 기록 |

- **선언형 DSL 기반 팩터 152개.** 문헌 근거(Novy-Marx 2013, Sloan 1996, Ball et al. 2016, Chen & Zimmermann)가 있는 팩터만 담고 TTM·QoQ·YoY·가속 변형을 자동 생성합니다 — [`docs/factor-library.ko.md`](docs/factor-library.ko.md).
- **전략당 JSON 한 파일.** 채택·기각·폐기한 전략은 [`configs/`](configs/README.md)에 공개하며, 디렉터리 구조와 설정 표는 [디렉터리 구조](docs/guide.ko.md#디렉터리-구조)와 [설정](docs/guide.ko.md#설정)에 있습니다.
- **PIT 스토어.** `PITStore`(DuckDB)가 최초 공시 우선 원칙을 지키며 상장폐지 종목을 보존합니다([ARCHITECTURE.md](ARCHITECTURE.md)).

한국 상장사 재무제표 쪽은 [fin-checkup](https://github.com/younghwan91/fin-checkup) 이 맡습니다 — DART 키 없이 재무비율 17개를 계산식과 함께 읽는 MCP 서버입니다.

## 왜 이렇게 만들었나

퀀트 백테스트가 실패하는 전형적인 원인을 구조적으로 차단합니다. 원칙은 하나, **조용히 틀리지 않는 것**입니다.

| 흔한 실패 | 이 엔진의 대응 |
|---|---|
| **생존편향** | 상장폐지 종목 포함 (엔론·구 아메리칸항공 등 실제 확인) |
| **Look-ahead** | 표현식이 원시 테이블에 접근 못 하고 `PanelContext`가 `datekey` 정렬 강제 |
| **재공시 오염** | **최초 공시 우선** — 시장이 처음 본 값만 저장 |
| **조용한 절단** | 페이지네이션이 기대 범위 미달 시 `TruncatedDataError` 발생 |
| **과최적화** | **DSR**(Deflated Sharpe) + **PBO**로 시도 횟수 정산 |
| **인샘플 성과 보고** | 공식 성과는 **walk-forward**만 인정, 단일 백테스트는 참고용 명시 |

## 한계와 가정

- **구간 내 큰 낙폭이 세 번뿐입니다** (2008·2020·2022) — 낙폭 방어 주장은 사건 세 개에 근거합니다.
- **거래비용은 측정이 아니라 가정입니다** — 15bps와 50bps를 모두 보고하지만 실제 보유 종목의 실현 스프레드는 측정하지 않았고, 세금도 반영하지 않았습니다.
- **지수 편입은 시점 기준이어야 합니다.** 한 번이라도 S&P 500에 들었던 종목의 고정 목록은 미래 정보입니다. 이제 시점 기준 S&P 500 편입이 기본 유니버스이고, 후보는 고정 파일이 아니라 스토어에서 유도합니다([#145](https://github.com/younghwan91/portfolio-research/issues/145)). 옛 목록은 경고가 붙는 `"sp500_ever"` 옵션으로만 남았습니다. 나머지 설정은 아직 이 기준으로 다시 재지 않았습니다.
- **팩터 집합 탐색은 정산되지 않았습니다** — 124개를 훑어 5개를 고른 과정에는 시도 횟수가 매겨지지 않았습니다. 전략 35개의 외부 탐색은 정산했지만, 그 PBO는 감사 전후 산출물이 섞여 있어 판정할 수 없습니다.
- **게시된 수치는 엔진 수정 두 건 이전 값이며, 다시 재지 않았습니다.** 이제 팩터 순위는 그날 살 수 있는 종목끼리만 매깁니다. 전에는 나중에 지수에 들어올 종목도 순위에 영향을 주었습니다. 또 이제 엔진은 200일 타이밍도 종목 신호처럼 다음 날 종가에 거래합니다. 판단한 그날 종가에 거래하던 방식은 낙관적이었습니다(하루 늦추면 시점 기준 Sharpe가 0.02 줄었습니다).
- **상장폐지 수익률을 따로 넣지 않습니다.** 폐지된 보유 종목은 마지막으로 기록된 가격에 청산하며, 추가 손실은 반영하지 않습니다.
- **숫자는 2026-08-14에서 멈춰 있습니다** — Sharadar 데이터 공급이 2026-09-14에 종료되어 라이브 `ingest`는 동작하지 않으며, 커밋된 `results/`만 재현할 수 있습니다.
- **TAA는 채택 건수가 0건입니다** — `strategies/`의 VAA 원본은 다른 데이터 소스에서 in-sample로 최적화한 결과이므로 비교 시 `taa/` 수치를 사용하세요.

> ⚠️ 모든 백테스트는 과거 데이터 기반이며 미래 수익을 보장하지 않습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [프로젝트 가이드](docs/guide.ko.md) | 아키텍처, 디렉터리 구조, 설정, CLI 사용법, 개발 명령, 폐기된 초소형주·TAA 상세 |
| [아키텍처](ARCHITECTURE.md) | 데이터 흐름, 모듈 의존성 그래프, 스토어 스키마, 외부 API, 설정 스키마 (영문) |
| [팩터 라이브러리](docs/factor-library.ko.md) | 152개 팩터 카탈로그 및 문헌 근거 |
| [연구 저널](docs/journal/README.ko.md) | 기각된 20개 이상의 후보와 PBO 수정 기록 |
| [팩터 시스템 설계](docs/factor-system/) | 설계 명세, 데이터 계약, walk-forward 수식, 실험 로그 |
| [작업 규약](docs/rules.md) | 절대 규칙과 알려진 제약 전문 |
| [로드맵](ROADMAP.md) | 남은 감사 수정, 막힌 항목, 키 없이 쓰는 경로와 PyPI 배포 계획 (영문) |

## 같은 저자의 도구

- [kiwoom-client](https://github.com/younghwan91/kiwoom-client) — 키움 REST API 비공식 파이썬 클라이언트·MCP 서버
- [fin-checkup](https://github.com/younghwan91/fin-checkup) — 상장사 재무제표를 신호등으로 읽는 무료 도구 (계산식·경계값 공개)
- [swing-it](https://github.com/younghwan91/swing-it) — 한국 주식 알파 가설을 랜덤 버전과 겨루어 심사하는 검증 프레임워크
- [macro-sector-agent](https://github.com/younghwan91/macro-sector-agent) — "지금 어느 산업이 잊혔나"를 묻는 미국 주식 하향식 리서치

## 기여

- 버그 제보 및 질문: [GitHub Issues](https://github.com/younghwan91/portfolio-research/issues)
- 만든 사람: **채영환 (Younghwan Chae)** · [GitHub @younghwan91](https://github.com/younghwan91) · [LinkedIn](https://www.linkedin.com/in/younghwan-chae/)

## 라이선스

[MIT](LICENSE)
