"""
평가 컨텍스트 — Point-in-Time 보장의 실행 지점

표현식은 원시 테이블에 직접 접근할 수 없다. 오직 PanelContext 를 통해서만
데이터를 얻으며, 컨텍스트가 공시일(datekey) 기준 정렬을 강제한다.
따라서 look-ahead 는 개발자의 규율이 아니라 구조로 차단된다.

퀀트 관점:
- 분기 데이터는 `calendardate`(회계기간말) 인덱스로 보관하되, 일별 승격 시에는
  반드시 `datekey`(공시일) 를 기준으로 매핑한다. 결산일과 공시일 사이는
  최대 90일이며, 이 구간을 잘못 다루면 백테스트가 조용히 미래를 본다.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass
from dataclasses import field as dc_field

import numpy as np
import pandas as pd

from opt_portfolio.factor.data.schema import FieldKind, get_field
from opt_portfolio.factor.dsl.expr import GridError, Panel

logger = logging.getLogger(__name__)

#: 일별 프레임에서 읽는 연속 통제변수 (`PanelContext.design_matrix`).
_CONTINUOUS_CONTROLS = frozenset({"size", "beta"})

#: 승격 캐시에 남길 프레임 수. 풀 히스토리에서 승격 프레임 하나가 362MB 다
#: (9,000 거래일 × 6,895종목). 무제한이면 팩터 20개를 평가하는 것만으로
#: 수 GB 가 쌓여 15GB 머신이 OOM 으로 죽는다 (2026-08-15 실측).
#:
#: 캐시의 실질적 값어치는 **한 표현식 안의 재사용**이다 — 파이프라인은 승격
#: 결과를 신호일 그리드로 줄인 직후 버리므로 호출 사이에 다시 쓰지 않는다.
#: 그래서 작은 LRU 로 충분하다.
PROMOTE_CACHE_SIZE = 4

#: `availability`(기본 공시일 프레임)가 대표하는 소스. 이 소스만 `availability_by_source`
#: 에 없을 때 기본 프레임으로 대신한다 — 다른 소스(13F 는 +45일)를 SF1 datekey 로
#: 승격하면 그만큼 일찍 노출된다(리뷰 CTX-5).
DEFAULT_AVAIL_SOURCE = "SF1"

#: `calendar` 가 없을 때 거래일 캘린더를 빌려 올 일별 필드. 첫 프레임(삽입 순서)을 쓰면
#: 날짜를 버린 피벗(mcap 등)이 먼저일 때 캘린더가 조용히 짧아진다(리뷰 CTX-7).
CALENDAR_FIELD = "close"


@dataclass
class PanelContext:
    """팩터 평가에 필요한 모든 데이터를 담는 컨테이너.

    분기→일별 승격 결과는 크기 `PROMOTE_CACHE_SIZE` 의 LRU(`_promote_cache`)에 둔다.

    Attributes:
        quarterly: {필드명: (calendardate × ticker) 프레임}
        availability: (calendardate × ticker) 프레임. 각 셀의 공시일(datekey).
            분기 데이터를 일별로 승격할 때의 기본 기준.
        availability_by_source: {소스명("SF1"/"SF3"/…): 공시일 프레임}.
            소스마다 공시 지연이 다를 때 (13F 는 +45일) 필드별로 올바른
            공시일을 쓰기 위한 오버라이드. `DEFAULT_AVAIL_SOURCE`(SF1)만 없을 때
            `availability` 로 대신하고, 다른 소스가 없으면 `MissingDataError` 다.
        daily: {필드명: (거래일 × ticker) 프레임}
        meta: {키: 시리즈}. 두 종류가 섞여 있다.
            - (ticker → 값) 시리즈: 스토어 `tickers` 테이블의 현재 스냅샷 —
              sector·industry·location·category·name·siccode·is_delisted 등 저빈도 속성.
              `field()` 가 거래일 캘린더로 펼치고, `groups()`·`design_matrix()` 가 그룹
              라벨·더미로 쓴다. 과거 날짜에도 현재 분류다(`02-universe-spec.md` §4).
            - `"benchmark_return"`: **날짜 인덱스**의 벤치마크 일별 수익률 시리즈
              (`PITStore.build_context(benchmark=...)` 가 넣는다). 티커 인덱스가 아니므로
              `field()` 로 읽으면 안 된다 — 베타 팩터(`library.price.Beta`)가 직접 꺼내고,
              파이프라인 타이밍은 close 에 벤치마크 열이 없을 때만 쓴다.
        calendar: 일별 평가 캘린더 (거래일). 미지정 시 daily `close` 의 인덱스.
        index_membership: {지수명("sp500"): (거래일 × ticker) bool 프레임}. 그날 그 지수의
            구성종목이었는지 — 시점 기준 유니버스(`UniverseConfig.index_membership`)가 읽는다
            (`universe.membership.reconstruct_membership`).
        delistings: 상장폐지 이벤트 — `ticker` 인덱스, `date`(폐지일 = 마지막 거래일)·`kind`
            ("performance" | "merger" | "unknown") 열. 파이프라인이 실적 사유 폐지의 다음 거래일
            수익률을 넣는다(`backtest.engine.apply_delisting_returns`). None 이면 정보 없음.
    """

    quarterly: dict[str, pd.DataFrame] = dc_field(default_factory=dict)
    availability: pd.DataFrame | None = None
    daily: dict[str, pd.DataFrame] = dc_field(default_factory=dict)
    meta: dict[str, pd.Series] = dc_field(default_factory=dict)
    calendar: pd.DatetimeIndex | None = None
    availability_by_source: dict[str, pd.DataFrame] = dc_field(default_factory=dict)
    index_membership: dict[str, pd.DataFrame] = dc_field(default_factory=dict)
    delistings: pd.DataFrame | None = None

    # (id(frame), id(avail)) → (원본 참조들, 승격 결과). 원본을 함께 보관해
    # GC 로 id 가 재사용되면서 엉뚱한 캐시가 히트하는 것을 막는다.
    # PROMOTE_CACHE_SIZE 개로 제한되는 LRU — 크기 제한이 없으면 메모리가 샌다.
    _promote_cache: OrderedDict[
        tuple[int, int], tuple[pd.DataFrame, pd.DataFrame | None, pd.DataFrame]
    ] = dc_field(default_factory=OrderedDict, repr=False, compare=False)

    # ------------------------------------------------------------------ 필드 접근
    def field(self, name: str) -> Panel:
        """필드명을 Panel 로 꺼낸다.

        스키마상 분기 필드는 `quarterly` 에서 찾아 소스별 공시일을 붙이고, 일별 필드는
        `daily` 를, 그 다음 `meta` 를 찾아 meta 값은 거래일 캘린더로 펼친다.

        Args:
            name: 스키마에 등록된 필드명.

        Returns:
            분기 필드면 avail 이 붙은 분기 그리드 Panel, 아니면 일별 그리드 Panel.

        Raises:
            MissingDataError: 필드가 컨텍스트에 없을 때.
        """
        spec = get_field(name)

        if spec.grid == "quarterly":
            if name not in self.quarterly:
                raise MissingDataError(
                    f"분기 필드 '{name}' 이(가) 컨텍스트에 없습니다. "
                    f"프로바이더가 이 필드를 제공하는지 확인하세요."
                )
            return Panel(self.quarterly[name], "quarterly", self._avail_for(spec.source))

        if name in self.daily:
            return Panel(self.daily[name], "daily")

        if name in self.meta:
            return Panel(self._broadcast_meta(self.meta[name]), "daily")

        raise MissingDataError(
            f"일별 필드 '{name}' 이(가) 컨텍스트에 없습니다. "
            f"보유 필드: {sorted(self.daily) + sorted(self.meta)}"
        )

    def field_kind(self, name: str) -> FieldKind:
        """스키마에 적힌 필드 종류 (stock/flow/price/ratio/meta).

        Args:
            name: 스키마에 등록된 필드명.

        Returns:
            필드의 `FieldKind`.
        """
        return get_field(name).kind

    def _avail_for(self, source: str) -> pd.DataFrame | None:
        """소스별 공시일 프레임.

        기본 프레임 `availability` 는 SF1 datekey 다. 그래서 오버라이드가 없을 때 기본
        프레임으로 대신하는 것은 SF1 뿐이다. 다른 소스를 SF1 datekey 로 승격하면 13F
        필드가 최대 45일 일찍 노출된다(look-ahead, CLAUDE.md §3, 리뷰 CTX-5).

        Args:
            source: 필드의 데이터 소스명 ("SF1"/"SF3"/…).

        Returns:
            `availability_by_source[source]`. SF1 이고 오버라이드가 없으면
            `availability`(None 일 수 있음 — 승격 시점에 `MissingDataError`).

        Raises:
            MissingDataError: SF1 이 아닌 소스의 공시일 프레임이 없을 때.
        """
        if source in self.availability_by_source:
            return self.availability_by_source[source]
        if source == DEFAULT_AVAIL_SOURCE:
            return self.availability
        raise MissingDataError(
            f"소스 '{source}' 의 공시일 프레임이 availability_by_source 에 없습니다. "
            f"{DEFAULT_AVAIL_SOURCE} datekey 로 대신하면 공시 지연이 다른 소스(13F 는 +45일)가 "
            f"일찍 노출됩니다(look-ahead). 보유 소스: {sorted(self.availability_by_source)}"
        )

    # -------------------------------------------------------------- PIT 승격
    def to_daily(self, quarterly: pd.DataFrame, avail: pd.DataFrame | None = None) -> pd.DataFrame:
        """분기 프레임을 일별 캘린더로 승격한다.

        각 (일자 d, 종목 t) 에는 `공시일 <= d` 를 만족하는 가장 최근 분기값이
        들어간다. 공시 전 분기 데이터는 절대 노출되지 않는다.

        Args:
            quarterly: (calendardate × ticker) 분기 값 프레임.
            avail: 이 프레임에 적용할 셀별 공시일. 표현식 평가 경로에서는
                Panel.avail (소스별 공시일이 BinOp 를 거치며 max 합성된 것)
                이 넘어온다. None 이면 컨텍스트 기본값.

        Returns:
            (거래일 × ticker) float64 프레임. 첫 공시 전 날짜는 NaN.
            결과는 승격 LRU 에 남고, 같은 (프레임, 공시일) 객체로 다시 부르면 재사용된다.

        Raises:
            MissingDataError: 넘긴 avail 도 컨텍스트 기본 공시일도 없을 때.
        """
        avail_frame = self._promotion_avail(avail)

        cache_key = (id(quarterly), id(avail_frame))
        cached = self._promote_cache.get(cache_key)
        if cached is not None and cached[0] is quarterly and cached[1] is avail_frame:
            self._promote_cache.move_to_end(cache_key)
            return cached[2]

        out = _promote_frame(quarterly, avail_frame, self.trading_calendar)

        self._promote_cache[cache_key] = (quarterly, avail_frame, out)
        while len(self._promote_cache) > PROMOTE_CACHE_SIZE:
            self._promote_cache.popitem(last=False)
        return out

    def promote_at(
        self,
        quarterly: pd.DataFrame,
        avail: pd.DataFrame | None,
        dates: pd.DatetimeIndex,
    ) -> pd.DataFrame:
        """분기 프레임을 주어진 날짜들에서만 승격한다 (캐시하지 않음).

        날짜마다 `공시일 <= d` 인 최신 분기값을 고르는 계산은 날짜끼리 독립이다. 그래서
        `dates` 가 전부 거래일 캘린더에 있으면 `to_daily(...).reindex(dates)` 와 값이
        비트 단위로 같다 — 파이프라인이 신호일 행만 승격할 때 쓴다(`FactorSpec.score_panel`).

        Args:
            quarterly: (calendardate × ticker) 분기 값 프레임.
            avail: 셀별 공시일. None 이면 컨텍스트 기본값.
            dates: 승격할 날짜들.

        Returns:
            (dates × ticker) float64 프레임. 첫 공시 전 날짜는 NaN.

        Raises:
            MissingDataError: 넘긴 avail 도 컨텍스트 기본 공시일도 없을 때.
        """
        return _promote_frame(quarterly, self._promotion_avail(avail), pd.DatetimeIndex(dates))

    def _promotion_avail(self, avail: pd.DataFrame | None) -> pd.DataFrame:
        """승격에 쓸 공시일 프레임 — 넘긴 것, 없으면 컨텍스트 기본값.

        Args:
            avail: 표현식이 실어 온 셀별 공시일. None 이면 컨텍스트 기본값.

        Returns:
            공시일 프레임.

        Raises:
            MissingDataError: 넘긴 avail 도 컨텍스트 기본 공시일도 없을 때.
        """
        avail_frame = avail if avail is not None else self.availability
        if avail_frame is None:
            raise MissingDataError(
                "availability(datekey) 프레임이 없어 PIT 승격을 할 수 없습니다. "
                "공시일 없이 분기 데이터를 일별로 펼치면 look-ahead 가 발생합니다."
            )
        return avail_frame

    def eval_daily(self, expr: object) -> pd.DataFrame:
        """표현식을 평가해 일별 그리드 프레임으로 돌려준다.

        분기 그리드 결과는 자신의 공시일(avail)로 승격된다 — 파이프라인과
        유니버스 필터가 쓰는 표준 진입점.

        Args:
            expr: `eval(ctx)` 로 Panel 을 돌려주는 표현식 (보통 `Expr`).

        Returns:
            (거래일 × ticker) 프레임.
        """
        panel = expr.eval(self)  # type: ignore[attr-defined]
        if panel.grid == "daily":
            return panel.data
        return self.to_daily(panel.data, panel.avail)

    def clear_promote_cache(self) -> None:
        """승격 LRU 를 비운다.

        파이프라인이 승격 결과를 신호일 그리드로 줄인 뒤(유니버스 마스크 완성 후, 팩터
        패널을 전부 만든 뒤) 부른다. 그 뒤로는 캐시를 다시 읽을 일이 없는데 일별 프레임
        최대 PROMOTE_CACHE_SIZE 개(풀 폭에서 ≈5GB)가 walk-forward 끝까지 남아 있었다.
        비운 뒤 같은 프레임을 다시 승격하면 같은 계산을 다시 할 뿐 값은 같다.
        """
        self._promote_cache.clear()

    @property
    def trading_calendar(self) -> pd.DatetimeIndex:
        """일별 평가 캘린더.

        예전에는 `calendar` 가 없으면 daily dict 의 첫 프레임 인덱스를 썼다. 삽입 순서에
        기대므로, 날짜를 버린 피벗(mcap 등)이 먼저 들어오면 캘린더가 조용히 짧아졌다
        (리뷰 CTX-7). 지금은 가격 필드(`CALENDAR_FIELD`)로 정해 둔다.

        Returns:
            `calendar` 가 있으면 그것, 없으면 daily `close` 프레임의 인덱스.

        Raises:
            MissingDataError: calendar 도 daily `close` 도 없을 때.
        """
        if self.calendar is not None:
            return self.calendar
        if CALENDAR_FIELD in self.daily:
            return pd.DatetimeIndex(self.daily[CALENDAR_FIELD].index)
        raise MissingDataError(
            f"평가 캘린더를 결정할 수 없습니다 — calendar 도 daily '{CALENDAR_FIELD}' 도 "
            f"없습니다. 보유 daily 필드: {sorted(self.daily)}"
        )

    # ------------------------------------------------------- 그룹 / 중립화 지원
    def groups(self, key: str, panel: Panel) -> pd.DataFrame:
        """그룹 라벨을 팩터 패널과 같은 모양으로 펼친다.

        Args:
            key: meta 의 그룹 필드명 (예: "sector").
            panel: 모양(인덱스·열)을 빌려올 팩터 패널.

        Returns:
            panel.data 와 같은 모양의 라벨 프레임. 라벨이 없는 종목은 NaN.

        Raises:
            MissingDataError: key 가 meta 에 없을 때.
        """
        if key not in self.meta:
            raise MissingDataError(f"그룹 키 '{key}' 이(가) meta 에 없습니다.")
        labels = self.meta[key].reindex(panel.data.columns)
        return pd.DataFrame(
            np.tile(labels.to_numpy(), (len(panel.data.index), 1)),
            index=panel.data.index,
            columns=panel.data.columns,
        )

    def design_matrix(self, keys: tuple[str, ...], panel: Panel) -> dict[str, pd.DataFrame]:
        """중립화용 설계행렬을 만든다.

        - "sector"/"industry" 등 범주형 → 원-핫 더미 (기준 카테고리 1개 제외)
        - "size" → 로그 시가총액 (연속 통제변수)
        - "beta" → daily 의 beta (연속 통제변수)

        Args:
            keys: 통제 키들.
            panel: 모양(인덱스·열)을 빌려올 팩터 패널.

        Returns:
            {통제변수명: panel.data 와 같은 모양의 프레임}. 더미 열 이름은 "key=카테고리".

        Raises:
            MissingDataError: 범주형 키가 meta 에 없을 때.
            GridError: 분기 그리드 panel 에 연속 통제변수("size"/"beta")를 요청할 때.
                일별 프레임을 calendardate(분기말, 흔히 비거래일)로 reindex 하면 행 전체가
                NaN 이 되어 팩터가 조용히 사라진다(리뷰 CTX-4). `Neutralize` 는 분기 자식을
                먼저 일별로 승격하므로 이 경로에 오지 않는다.
        """
        design: dict[str, pd.DataFrame] = {}
        index, columns = panel.data.index, panel.data.columns

        continuous = [k for k in keys if k in _CONTINUOUS_CONTROLS]
        if continuous and panel.grid != "daily":
            raise GridError(
                f"연속 통제변수 {continuous} 는 일별 그리드에서만 정의됩니다 "
                f"(받은 그리드: {panel.grid}). 분기 패널은 공시일로 먼저 승격하세요."
            )

        for key in keys:
            if key == "size":
                mcap = self._aligned_daily("mcap", index, columns)
                design["size"] = np.log(mcap.where(mcap > 0))
                continue
            if key == "beta":
                design["beta"] = self._aligned_daily("beta", index, columns)
                continue

            labels = self.meta.get(key)
            if labels is None:
                raise MissingDataError(f"중립화 키 '{key}' 이(가) meta 에 없습니다.")
            labels = labels.reindex(columns)
            categories = sorted(labels.dropna().unique())[1:]  # 더미 트랩 회피
            for cat in categories:
                dummy = labels.eq(cat).astype(float).where(labels.notna())
                design[f"{key}={cat}"] = pd.DataFrame(
                    np.tile(dummy.to_numpy(dtype="float64"), (len(index), 1)),
                    index=index,
                    columns=columns,
                )
        return design

    # ------------------------------------------------------------------ 내부
    def _aligned_daily(self, name: str, index: pd.Index, columns: pd.Index) -> pd.DataFrame:
        """daily 필드를 주어진 인덱스·열에 맞춘다.

        Args:
            name: daily 필드명.
            index: 맞출 날짜 인덱스.
            columns: 맞출 종목 열.

        Returns:
            reindex 된 프레임. 없는 칸은 NaN.

        Raises:
            MissingDataError: name 이 daily 에 없을 때.
        """
        if name not in self.daily:
            raise MissingDataError(f"통제변수 '{name}' 이(가) daily 에 없습니다.")
        return self.daily[name].reindex(index=index, columns=columns)

    def _broadcast_meta(self, series: pd.Series) -> pd.DataFrame:
        """종목별 meta 값을 거래일마다 반복해 일별 프레임으로 펼친다.

        Args:
            series: (ticker → 값) 시리즈.

        Returns:
            (거래일 × ticker) 프레임. 모든 행이 같은 값이다.
        """
        cal = self.trading_calendar
        return pd.DataFrame(
            np.tile(series.to_numpy(), (len(cal), 1)), index=cal, columns=series.index
        )


def _promote_frame(
    quarterly: pd.DataFrame, avail: pd.DataFrame, dates: pd.DatetimeIndex
) -> pd.DataFrame:
    """분기 프레임을 공시일 기준으로 주어진 날짜들에 펼친다.

    각 (날짜 d, 종목 t) 에 `공시일 <= d` 인 가장 최근 분기값을 넣는다. 날짜마다 독립적으로
    고르므로 결과의 한 행은 그 날짜와 공시일만으로 정해진다.

    값과 공시일을 처음에 한 번씩 numpy 배열로 바꾸고, 종목별 결과는 numpy 버퍼의 열에
    쓴 뒤 마지막에 한 번 프레임으로 감싼다. 예전에는 종목마다 `out[ticker] =` 로 열을
    교체해 블록이 쪼개지고 반복마다 `pd.to_datetime` 시리즈를 만들었다(감사 B-7). 값은
    비트 단위로 같다(`tests/factor/test_dsl_findings.py::TestPromoteFrameBuffer`).

    Args:
        quarterly: (calendardate × ticker) 분기 값 프레임.
        avail: 셀별 공시일 프레임. quarterly 모양으로 reindex 한다.
        dates: 펼칠 날짜들.

    Returns:
        (dates × ticker) float64 프레임. 첫 공시 전 날짜는 NaN.
    """
    avail_aligned = avail.reindex(index=quarterly.index, columns=quarterly.columns)
    all_values = quarterly.to_numpy(dtype="float64")
    all_keys = _datetime_matrix(avail_aligned)
    date_values = dates.to_numpy(dtype="datetime64[ns]")
    buffer = np.full((len(dates), quarterly.shape[1]), np.nan, dtype="float64")

    for j in range(quarterly.shape[1]):
        keys, values = all_keys[:, j], all_values[:, j]

        valid = ~np.isnat(keys)
        if not valid.any():
            continue
        keys, values = keys[valid], values[valid]

        order = np.argsort(keys, kind="stable")
        keys, values = keys[order], values[order]

        # searchsorted(side="right") - 1  ⇒  datekey <= d 인 마지막 인덱스
        pos = np.searchsorted(keys, date_values, side="right") - 1
        buffer[:, j] = np.where(pos >= 0, values[np.clip(pos, 0, None)], np.nan)
    return pd.DataFrame(buffer, index=dates, columns=quarterly.columns)


def _datetime_matrix(frame: pd.DataFrame) -> np.ndarray:
    """공시일 프레임을 (행 × 열) datetime64[ns] 배열로 한 번에 바꾼다.

    열이 전부 tz 없는 datetime64 면(스토어 경로) 프레임째 한 번에 변환한다. 아니면(문자열·
    object·tz 포함) 열마다 `pd.to_datetime` 을 거친다 — 예전 종목별 루프와 같은 변환이다.

    Args:
        frame: 공시일 프레임. 결측은 NaT/None/NaN.

    Returns:
        frame 과 같은 모양의 datetime64[ns] 배열. 결측은 NaT.
    """
    if all(pd.api.types.is_datetime64_dtype(dtype) for dtype in frame.dtypes):
        whole: np.ndarray = frame.to_numpy(dtype="datetime64[ns]")
        return whole
    out = np.empty(frame.shape, dtype="datetime64[ns]")
    for j in range(frame.shape[1]):
        out[:, j] = pd.to_datetime(frame.iloc[:, j]).to_numpy(dtype="datetime64[ns]")
    return out


class MissingDataError(KeyError):
    """컨텍스트에 필요한 데이터가 없을 때. 조용한 NaN 대신 명시적 실패."""
