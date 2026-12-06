# 팩터 라이브러리 — 155개

[← README](../README.ko.md) · [English](factor-library.md)


팩터를 155개 함수로 구현하지 않는다. **선언적 표현식(DSL)** 으로 쓰면 TTM·QoQ·YoY·가속 파생형이 자동 생성된다.

```python
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import factor

# 현금 기반 총이익성 — Ball et al. (2016) 의 근사
_CASH_GP = F.gp.ttm() - _delta(F.receivables) - _delta(F.inventory) + _delta(F.liabilitiesc)

CBOP = factor(
    "CBOP",
    _CASH_GP / F.assets,
    category="quality",
    label="현금기반 총이익성 (근사)",
)
```

`_delta(x)` 는 4분기 전 대비 차분이다. 횡단면 처리도 같은 방식으로 선언하고(예:
`CAPEX_INTENSITY` 의 `neutralize=("sector",)`) 스코어링 때 적용된다.

| 카테고리 | 개수 | 예 |
|---|---|---|
| quality | 56 | GP_A, ROIC, F-Score, 발생액, 순영업자산 |
| growth | 24 | 매출·이익 YoY/QoQ |
| price | 23 | 모멘텀 1/3/6/12개월, 12-1, 샤프·소르티노, RSI, 베타 |
| value_price | 24 | PER, PBR, PSR, PFCR, PGPR |
| acceleration | 14 | 성장률의 2차 미분 |
| value_ev | 9 | EV/EBITDA, EV/GP |
| flow_proxy | 5 | 13F 기관 보유 변화, 내부자 순매수 |

문헌 근거가 있는 것만 담는다 — Novy-Marx(2013), Sloan(1996), Hirshleifer et al.(2004), Pontiff & Woodgate(2008), Ball et al.(2016), Chen & Zimmermann 오픈소스 라이브러리 복제 등. 가진 필드로 인용 정의를 근사만 할 수 있는 팩터는 그 주석에 적었다.


정의는 `src/opt_portfolio/factor/library/` 에 있고, 명세는
[`factor-system/01-factor-spec.md`](factor-system/01-factor-spec.md) 다.
