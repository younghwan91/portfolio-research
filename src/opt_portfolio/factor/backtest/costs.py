"""
거래비용 모델

퀀트 관점:
- 수수료(commission)는 협상 가능하지만 슬리피지는 유동성의 함수다.
  소형주 팩터일수록 슬리피지가 알파를 잠식한다 — 기본값 10bp 는
  대형주 기준이며, 유니버스가 작아질수록 올려 잡아야 한다.
- 시장충격(√ 모델)은 거래대금/일평균거래대금(ADV) 비율에 비례한다.
  운용 규모를 명시해야 계산되므로 기본 비활성 — 규모가 정해지면 켠다.
  켜면 호출자(엔진)가 ADV 를 반드시 넘겨야 한다 — 없으면 예외다(조용히 0 이 되지 않는다).
  충격 계수는 변동성 항 없이 √참여율에만 비례한다(σ 를 곱하는 Almgren 형이 아니다).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from opt_portfolio.constants import BPS_PER_UNIT

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CostModel:
    """리밸런싱 1회당 거래 비용률 계산기.

    Attributes:
        commission_bps: 편도 수수료 (bp). 기본 5 — 개인 할인·면제는 넣지 않는 정가 기준
            (CLAUDE.md §1).
        slippage_bps: 호가 스프레드 + 체결 지연 (bp, 편도).
        impact_coeff: √충격 계수. 0 이면 시장충격 비활성.
        portfolio_value: 운용 규모 (USD). 시장충격 계산에만 쓴다.
    """

    commission_bps: float = 5.0  # 편도 수수료
    slippage_bps: float = 10.0  # 호가 스프레드 + 체결 지연
    impact_coeff: float = 0.0  # √충격 계수 (0 = 비활성)
    portfolio_value: float = 0.0  # 운용 규모 USD (충격 계산에만 사용)

    def __post_init__(self) -> None:
        """필드 값을 검증하고, 비용을 끄는 설정에는 경고를 남긴다.

        음수 bp·계수·운용 규모는 비용을 수익으로 바꾸므로 거부한다. 선형 비용 0 이나
        규모 없이 켠 충격 계수는 유효하지만 낙관 쪽 설정이라 경고한다 — 끈 이유를 설정
        파일이나 커밋에 남겨야 한다(CLAUDE.md §1-b, 리뷰 CO-3).

        Raises:
            ValueError: 필드가 유한하지 않거나 음수일 때.
        """
        for name in ("commission_bps", "slippage_bps", "impact_coeff", "portfolio_value"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value >= 0.0):
                raise ValueError(f"CostModel.{name} 는 0 이상의 유한한 수여야 한다 ({value})")
        if self.linear_rate == 0.0:
            logger.warning(
                "CostModel: 수수료·슬리피지가 모두 0 이다 — 비용 민감도의 기준선 외에는 "
                "쓰지 않는다. 끈 이유를 설정이나 커밋에 남길 것 (CLAUDE.md §1-b)."
            )
        if self.impact_coeff > 0.0 and self.portfolio_value == 0.0:
            logger.warning(
                "CostModel: impact_coeff=%s 를 켰지만 portfolio_value 가 0 이라 √충격 비용이 "
                "적용되지 않는다.",
                self.impact_coeff,
            )

    @property
    def impact_enabled(self) -> bool:
        """√충격 비용이 켜졌는가.

        Returns:
            impact_coeff > 0 이고 portfolio_value > 0 이면 True.
        """
        return self.impact_coeff > 0.0 and self.portfolio_value > 0.0

    @property
    def linear_rate(self) -> float:
        """거래대금 1 단위당 선형 비용률.

        Returns:
            (commission_bps + slippage_bps) / 10,000 — 소수 비율.
        """
        return (self.commission_bps + self.slippage_bps) / BPS_PER_UNIT

    def rebalance_cost(
        self,
        traded_weight: pd.Series,
        adv_dollars: pd.Series | None = None,
    ) -> float:
        """리밸런싱 비용 (포트폴리오 수익률 차감분).

        Args:
            traded_weight: 종목별 |Δ비중| (매수+매도 모두 양수).
            adv_dollars: 종목별 평균 거래대금 (USD). √충격이 켜져 있으면
                (`impact_enabled`) 필수다.

        Returns:
            비용률 (소수). 총 거래 비중 × linear_rate 에 √충격 항을 더한 값.
            √충격 항은 Σ_i |Δw_i| · impact_coeff · √(|Δw_i| · portfolio_value / ADV_i).

        Raises:
            ValueError: √충격이 켜져 있는데 adv_dollars 가 없을 때 (리뷰 CO-1: 옛 구현은
                조용히 충격 0 으로 계산했다).
        """
        total_traded = float(traded_weight.sum())
        cost = total_traded * self.linear_rate
        if not self.impact_enabled:
            return cost
        if adv_dollars is None:
            raise ValueError(
                "√충격 비용이 켜져 있는데(impact_coeff·portfolio_value > 0) adv_dollars 가 "
                "없다 — 충격 비용을 조용히 0 으로 두지 않는다 (CLAUDE.md §1-b)."
            )

        adv = pd.to_numeric(adv_dollars.reindex(traded_weight.index), errors="coerce")
        # 리뷰 CO-2: ADV 0 은 참여율 inf → 비용 inf 로 수익률 시계열을 깨뜨린다.
        # 결측과 같이 다룬다.
        adv = adv.where(adv > 0.0)
        unknown = (traded_weight > 0.0) & adv.isna()
        if bool(unknown.any()):
            logger.warning(
                "√충격: 거래 종목 %d개의 ADV 가 없거나 0 이하라 그 종목의 충격 비용을 0 으로 "
                "둔다 (낙관 쪽) — 예: %s",
                int(unknown.sum()),
                list(traded_weight.index[unknown.to_numpy()][:5]),
            )
        participation = traded_weight * self.portfolio_value / adv
        impact = self.impact_coeff * np.sqrt(participation.clip(lower=0.0))
        cost += float((traded_weight * impact.fillna(0.0)).sum())
        return cost

    @classmethod
    def zero(cls) -> CostModel:
        """마찰 없는 세계 — 비용 민감도 분석의 기준선.

        Returns:
            수수료·슬리피지가 0 인 CostModel (충격 계수도 기본값 0).
        """
        return cls(commission_bps=0.0, slippage_bps=0.0)
