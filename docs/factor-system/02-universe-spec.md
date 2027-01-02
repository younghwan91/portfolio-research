# 유니버스 스펙 — 필터 · WICS↔섹터 매핑

구현: `factor/universe/filters.py`, `factor/universe/sectors.py`

## 1. 설계 원칙

- **필터는 알파가 아니라 실현 가능성이다.** 유동성·페니스톡 필터를 끄면
  백테스트는 체결 불가능한 종목에서 수익을 만든다.
- **재무 기반 필터는 공시일 기준으로 적용된다.** 회계기간말 기준으로 걸면
  실적 발표 전에 적자를 '미리 알고' 빼는 look-ahead 가 된다.
  `ctx.eval_daily()` 가 이를 보장한다.
- **켠 필터의 입력이 없으면 멈춘다.** 필요한 일별 패널(`closeunadj`·`volume`·`mcap`)이나
  메타 키(`sector`·`industry`·`name`·`location`)가 컨텍스트에 없거나 전부 결측이면
  `build_universe` 가 `MissingDataError` 를 던진다. 예전에는 그 필터가 경고 없이 꺼졌고,
  최소주가 필터는 수정 종가로 조용히 대체했다(감사 A 1-21, CLAUDE.md §1-b). 끄려면 설정에서
  명시한다(bool 은 `false`, 문턱은 `0` 또는 `null`). 예외는 Altman Z 하나로, 구성 필드가
  없으면 경고 로그를 남기고 부실 필터만 건너뛴다.
- **필터마다 제외 수를 로그로 남긴다.** 필터별로 편입 셀 수 변화와 '전 기간 제외' 종목 수를
  INFO 로 찍는다(CLAUDE.md §1). 시총 밴드는 시총 결측으로 빠지는 셀 수도 따로 찍는다.
- **결측은 필터마다 다르게 다룬다.** 구현과 테스트가 고정한 규칙이다.

  | 필터 | 값이 결측인 종목 | 이유 |
  |---|---|---|
  | 부실(Altman Z) | **통과** | Z 가 계산 안 되는 종목을 '부실'로 간주하지 않는다 — 확인된 부실만 제외 |
  | 금융·중국·지주·PTP (메타 휴리스틱) | **통과** | 섹터·소재지·사명이 미상이면 해당 여부를 모른다 |
  | 적자(분기·TTM) | **제외** | 흑자가 확인된 종목만 남긴다. 첫 공시 전·4분기 미만도 제외(`test_deficit_filter_is_point_in_time`) |
  | 최소주가·최소 거래대금 | **제외** | 체결 가능성을 확인할 수 없다 |
  | 시총 밴드·시총 백분위 | **제외** | 밴드 판정은 확인된 시총으로만 한다. 보통주 약 6% 는 시총 결측이 정상이라(CLAUDE.md §2) 밴드를 켜면 이들이 빠지고, 그 수가 로그에 남는다 |

## 2. 일반 필터 — 요청된 퀀터스 항목의 미장 대응

| 요청 항목 | `UniverseConfig` 필드 | 기본값 | 구현 |
|---|---|---|---|
| 지수 편입 (시점 기준) | `index_membership` | **"sp500"** | 그 날짜의 구성종목만. `null` 이면 스토어 전체 |
| 금융주 제외 | `exclude_financials` | **True** | 섹터 ∈ {Financial Services, Real Estate} |
| 지주사 제외 | `exclude_holdings` | False | 사명 `\bHold(ing\|ings)\b` — 미장 의미 약함 |
| 관리종목 제외 | `exclude_distressed` | **True** | **Altman Z < 1.81** (미장 대체재) |
| 적자기업 제외 (분기) | `exclude_deficit_quarter` | False | 최근 분기 `netinc <= 0` |
| 적자기업 제외 (연간) | `exclude_deficit_ttm` | False | TTM `netinc <= 0` |
| 중국기업 제외 | `exclude_china` | **True** | 소재지 `China\|Hong Kong` |
| PTP 기업 제외 | `exclude_ptp` | **True** | 사명 `L.P.\|Partners` + 시드 리스트 |
| 소형주 하위 20%만 | `smallcap_bottom_pct` | None | 그날 시총 백분위 ≤ 지정값, (0, 1] 범위 |

`smallcap_bottom_pct` 의 백분위는 **다른 필터를 거치기 전**, 그날 시총이 있는 전 종목
(금융·페니스톡·중국기업 포함) 기준이다. "필터를 통과한 유니버스의 하위 p" 가 아니다.
예: 금융주가 시총 최하위라면 하위 p 의 자리를 금융주가 차지한 뒤 금융 필터로 빠지므로,
남는 종목은 p 보다 적다.

### 요청에 없지만 기본 활성인 것

| 필터 | 필드 | 기본값 | 이유 |
|---|---|---|---|
| 최소 주가 | `min_price_usd` | **$5** | 페니스톡 호가 스프레드가 수익률을 왜곡. 수정 **전** 종가(`closeunadj`)로 판정한다 |
| 최소 유동성 | `min_adv_usd` | **$1M** | 평균 거래대금 — 체결 가능성. 창은 `ADV_WINDOW_DAYS`(20거래일), 최소 관측 `ADV_MIN_PERIODS`(5일) |

명시적으로 `0.0` 을 주면 끌 수 있으나, 끄고 나온 백테스트 수치는 실현 불가능하다. 문턱은
음수·NaN 이면 `UniverseConfig` 생성 때 `ValueError` 다.

### PTP 필터 주의

IRS Sec.1446(f) 대상 PTP 는 **비거주 외국인 매도 시 손익과 무관하게 매도 총액의
10% 가 원천징수**된다 (2023~). 백테스트에는 안 잡히지만 실수익을 파괴한다.

`PTP_SEED` 의 19개 티커 + 사명 패턴은 **휴리스틱**이다. 정답은 IRS/브로커
공식 리스트이므로, 실전 투입 전 `extra_ptp_tickers` 로 보강할 것.

## 3. 산업 필터 — WICS(한국) → 미국 섹터 매핑

Sharadar TICKERS 는 Morningstar 계열 11개 섹터를 쓴다. 요청된 26개 WICS 분류를
`(섹터, industry 부분일치 키워드)` 쌍으로 매핑해 한국식 사고를 그대로 쓸 수 있게 했다.

```python
UniverseConfig(wics_industries=("반도체", "소프트웨어"))  # 한국식
UniverseConfig(sectors=("Technology", "Healthcare"))  # 미국 원본 (더 정확)
```
둘은 동시 지정 불가 (`__post_init__` 에서 거부). `sectors=` 의 이름이 데이터(메타 `sector`)의
값에 없으면 `ValueError` 다 — 오타(`"Technolgy"`)가 0종목 유니버스를 조용히 만들지 않게 한다.
섹터 어휘는 코드에 적지 않고 데이터에서 읽는다(벤더 표기를 추측하지 않는다, CLAUDE.md §4).
WICS 이름 오타는 `KeyError`, 한 종목도 잡지 못한 WICS 산업과 0종목 결과는 경고 로그다.

| WICS | 섹터 | industry 키워드 |
|---|---|---|
| 건강관리 | Healthcare | (전체) |
| 자동차 | Consumer Cyclical | Auto |
| 화장품,의류,완구 | Consumer Cyclical | Apparel, Personal, Leisure |
| 보험 | Financial Services | Insurance |
| 필수소비재 | Consumer Defensive | (전체) |
| 운송 | Industrials | Airlines, Railroads, Trucking, Marine, Logistics |
| 상사,자본재 | Industrials | Conglomerates, Capital, Distribution |
| 비철,목재등 | Basic Materials | Aluminum, Copper, Lumber, Paper, Metals |
| 화학 | Basic Materials | Chemicals |
| 건설,건축관련 | Industrials | Construction, Building, Engineering |
| 에너지 | Energy | (전체) |
| 기계 | Industrials | Machinery, Tools |
| 철강 | Basic Materials | Steel |
| 반도체 | Technology | Semiconductor |
| IT하드웨어 | Technology | Hardware, Computer, Electronic |
| 통신서비스 | Communication Services | Telecom |
| 증권 | Financial Services | Capital Markets, Brokers, Asset Management |
| 디스플레이 | Technology | Display, Optical |
| IT가전 | Technology | Consumer Electronics |
| 소매(유통) | Consumer Cyclical | Retail, Department, Specialty |
| 유틸리티 | Utilities | (전체) |
| 미디어,교육 | Communication Services | Media, Entertainment, Education |
| 은행 | Financial Services | Banks |
| 호텔,레저서비스 | Consumer Cyclical | Lodging, Resorts, Restaurants, Gambling |
| 소프트웨어 | Technology | Software, Information Technology |
| **조선** | Industrials | Marine Shipping, Aerospace — **근사, 미장에 순수 조선업 부재** |

> ⚠️ WICS 는 한국 시장 구조를 반영한 분류라 1:1 대응이 없는 항목이 있다.
> 정밀 분류가 필요하면 `siccode` 를 직접 쓸 것. 미장에서는 `sectors=` 쪽이 정확하다.
>
> ⚠️ 이 표는 Sharadar `industry` 실측 분포로 검증하지 않았다(리뷰 SEC-1). 정적 판독상 의심점:
> 화장품·교육은 Consumer Defensive 로 분류될 수 있어 섹터 고정 때문에 빠질 수 있고,
> 디스플레이·상사의 키워드(`Display`·`Optical`·`Capital`)는 0종목일 수 있으며,
> IT하드웨어(`Electronic`)/IT가전, 운송(`Marine`)/조선은 키워드가 겹친다.
> 로컬 스토어의 industry 값으로 대조하기 전에는 `sectors=` 를 쓴다.

## 4. 알려진 한계

| 항목 | 현황 |
|---|---|
| ADR / 이중상장 중복 제거 | **미구현** — 같은 기업이 두 번 편입될 수 있음 |
| SPAC / 셸컴퍼니 제외 | **미구현** — 재무비율이 무의미한 종목이 통과 |
| 과거 시점 지수 구성종목 | **지원** — Sharadar `sp500` 은 `current`/`historical`/`added`/`removed` 를 1957년부터 제공한다. 초판 문서가 무료 티어만 보고 "`current` 만 제공" 이라 적었으나 실측으로 뒤집혔다 |
| 상장폐지 종목 | **포함** — 현재 스토어에 20,931종목/1997~2026, 엔론(ENRNQ)·구 아메리칸항공(AAMRQ)·암박(ABKFQ) 실재 확인. 생존편향은 해소됐다 |
| 메타의 시점 | **현재 스냅샷** — 섹터·산업·사명·소재지는 TICKERS 의 지금 값을 전 기간에 적용한다(PIT 아님). 사명 변경(과거 "… Holdings"), LP→법인 전환, 섹터 재분류, 본사 이전이 과거 날짜에 현재 기준으로 걸린다. 재무 필터는 공시일 기준이라 해당 없음 |
| 거래대금의 가격 기준 | **확인 대기** — ADV 는 `volume × close`(= Sharadar `closeadj`, 배당까지 조정)다. 과거 거래대금이 배당 누적 계수만큼 작게 잡힐 수 있다. `volume` 의 조정 기준 실측(SC-8)이 먼저라 아직 고치지 않았다(원장 PR-1·UF-3) |

## 5. 검증

`tests/factor/test_production.py::TestUniverse` 가 합성 스토어의 특수 종목
(금융주 FINCO, 중국기업 CHINACO, PTP OILLP, 페니스톡 PENNY, 만년적자 LOSSCO)이
각 필터에 정확히 걸리는지, 그리고 적자 필터가 공시일 기준(PIT)으로 동작하는지
확인한다.

`tests/factor/test_universe_filters.py` 는 입력 부재 시 예외(`closeunadj`·`volume`·`mcap`·
메타 키), 필터별 제외 로그, 시총 결측의 밴드 제외, 섹터명 오타·범위 검증,
`smallcap_bottom_pct` 의 백분위 기준, ADV 창, WICS 0종목 경고를 고정한다.
`tests/factor/test_universe_mcap_band.py` 는 절대 시총 밴드를 본다.
