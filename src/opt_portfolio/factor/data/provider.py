"""
데이터 프로바이더 프로토콜 — 벤더 중립 계약

어댑터의 유일한 책임: 벤더 API/파일 → **정규화 프레임** 변환.
정규화 프레임의 컬럼은 schema.FIELDS 의 표준 이름이며,
PIT 키 (ticker, calendardate, datekey) 를 반드시 포함한다.

팩터·스토어·파이프라인은 벤더를 모른다 — 벤더 교체 시 어댑터만 바꾼다.

어댑터 공용 예외(재시도 대상·영구 오류·절단)와 PIT 판정도 여기 둔다. 어댑터마다
같은 이름의 예외를 따로 정의하면 한 `except` 로 두 어댑터를 잡을 수 없고, PIT 위반을
경로마다 다르게 다루면 같은 원본에서 서로 다른 스토어가 나온다 (리뷰 SH-20·PV-3).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import pandas as pd

from opt_portfolio.factor.data.schema import FIELDS

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ 어댑터 공용 예외


class TransientAPIError(RuntimeError):
    """재시도 대상 (429 / 5xx / 연결 오류·타임아웃 / 잘린 응답 본문).

    메시지에는 쿼리스트링 없는 기본 URL 만 담는다 — API 키가 로그에 남지 않게.
    """


class APIRequestError(RuntimeError):
    """재시도하지 않는 요청 오류 — 다시 보내도 결과가 같은 경우 (잘못된 URL·스킴 등).

    메시지에 API 키를 담지 않는다.
    """


class APIHTTPError(APIRequestError):
    """재시도하지 않는 HTTP 오류 (429 를 뺀 4xx). 메시지에 API 키를 담지 않는다."""


class TruncatedDataError(RuntimeError):
    """페이지네이션이 전 구간을 받지 못하고 끝났다 — 조용히 넘어가면 안 되는 상황.

    이 저장소의 실데이터 버그는 전부 절단이 '성공' 로그와 함께 발생해서
    한참 뒤에야 드러났다. 부분 데이터로 백테스트를 돌리면 수익률이 조용히
    틀리므로, 잘린 것이 확실한 경로에서는 진행하지 않고 즉시 실패한다.
    """


# --------------------------------------------------------------------- 프로토콜


@runtime_checkable
class DataProvider(Protocol):
    """모든 가격·재무 어댑터가 구현하는 핵심 계약 (`SharadarProvider` 가 기준 구현).

    `opt-factor ingest` 가 부르는 세 메서드의 **실제 시그니처**다. 테스트
    (`tests/factor/test_ingest_contract.py`)가 `SharadarProvider` 의 시그니처와 대조하므로
    어댑터가 바뀌면 여기서 먼저 깨진다. Sharadar 전용 테이블(`daily_metrics`·`institutions`·
    `insiders`·`actions`·`sp500`·`load_csv`)은 계약에 넣지 않는다 — 다른 벤더가 줄 수
    없는 데이터라서다.

    Attributes:
        name: 벤더 이름. `normalize_columns` 의 `vendor` 키와 같다.
    """

    name: str

    def fundamentals(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """분기 재무 청크 스트림 (정규화 컬럼 + ticker/calendardate/datekey).

        Args:
            since: 이 날짜(YYYY-MM-DD) 이후 갱신분만 받는다. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터 (벤더가 허용할 때만).

        Yields:
            정규화되고 PIT 검증을 통과한 분기 재무 청크.
        """
        ...

    def prices(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """일별 가격 청크 스트림 (정규화 컬럼 + ticker/date).

        Args:
            since: 이 날짜(YYYY-MM-DD) 이후 갱신분만 받는다. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터 (벤더가 허용할 때만).

        Yields:
            정규화된 일별 가격 청크.
        """
        ...

    def tickers(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """티커 메타 (ticker + sector/industry/location/category/name/...).

        Args:
            tickers: 대상 티커. None 이면 무필터.

        Returns:
            티커당 한 행인 메타 프레임.
        """
        ...


# ------------------------------------------------------------------- 컬럼 정규화


def normalize_columns(df: pd.DataFrame, vendor: str) -> pd.DataFrame:
    """벤더 컬럼명 → 표준 필드명.

    스키마에 매핑이 등록된 컬럼만 이름을 바꾸고, PIT 키 컬럼은 그대로 둔다.
    매핑되지 않은 벤더 컬럼은 보존된다 (스토어가 무시).

    벤더가 같은 항목의 원시/USD 변형을 함께 줄 때 (debt & debtusd,
    cashneq & cashnequsd, close & closeadj) 리네임 타깃과 이름이 겹치는
    원시 컬럼은 먼저 버린다 — 안 버리면 컬럼명이 중복돼 스토어가 깨진다.
    USD 표준화 컬럼이 항상 우선이다. (실데이터 적재에서 발견, 2026-08-05)

    **변형이 없고 원시 컬럼만 있어도 원시 컬럼을 버리고 경고한다** (리뷰 PV-1).
    원시 `debt`·`cashneq`·`close` 는 표준 필드와 이름이 같아서, 버리지 않으면
    보고 통화 값·미수정 종가가 'USD 표준화'·'수정 종가' 필드로 로그 없이 스토어에
    들어간다(CLAUDE.md §1·§4). 비워 두면 결측이 드러나고, 틀린 값은 드러나지 않는다.

    Args:
        df: 벤더 컬럼명을 가진 원본 프레임.
        vendor: `FieldSpec.vendor` 의 키 (`"sharadar"`, `"fmp"`).

    Returns:
        표준 필드명으로 바뀐 새 프레임. 겹치는 원시 컬럼과, 변형 없이 표준 이름을
        차지한 원시 컬럼은 빠진다.
    """
    rename = {
        spec.vendor[vendor]: spec.name
        for spec in FIELDS.values()
        if vendor in spec.vendor and spec.vendor[vendor] in df.columns
    }
    targets = set(rename.values())
    collisions = [c for c in df.columns if c in targets and c not in rename]
    # 표준 이름과 같은 원시 컬럼이 있는데 그 필드의 벤더 변형은 없다 — 원시 폴백
    impostors = [
        spec.name
        for spec in FIELDS.values()
        if vendor in spec.vendor
        and spec.vendor[vendor] != spec.name
        and spec.name in df.columns
        and spec.name not in rename
        and spec.vendor[vendor] not in df.columns
    ]
    if impostors:
        wanted = [FIELDS[name].vendor[vendor] for name in impostors]
        logger.warning(
            "%s: 변형 컬럼 %s 이 없어 같은 이름의 원시 컬럼 %s 를 버린다 (%d행) — "
            "원시 값을 표준 필드로 쓰지 않는다",
            vendor,
            wanted,
            impostors,
            len(df),
        )
    return df.drop(columns=collisions + impostors).rename(columns=rename)


# ---------------------------------------------------------------------- PIT 판정

#: calendardate(표준화 달력 분기말)와 실제 결산일의 최대 허용 어긋남.
#: 비표준 결산월 기업(NKE 5월 결산 등)은 실제 분기말이 calendardate 보다
#: 최대 한 분기 가까이 이르므로, 공시일이 calendardate 직전에 올 수 있다.
_CALENDAR_SNAP_TOLERANCE = pd.Timedelta(days=92)

#: PIT 위반 행을 버리고 계속 적재해도 되는 최대 비율 (누적). 풀 히스토리 SF1 벌크에
#: `datekey < reportperiod` 가 수백만 행 중 4건 있었다 (2026-08-11 실측). 이걸 넘으면
#: 개별 불량이 아니라 벤더·어댑터의 구조 문제로 보고 멈춘다.
PIT_MAX_VIOLATION_SHARE = 0.01


@dataclass
class PitViolationTally:
    """한 적재(한 번의 API 호출 스트림 또는 한 CSV 파일)에서 본 행 수와 PIT 위반 수.

    1% 판정을 청크마다 하면 마지막 작은 청크 하나가 전체 비율과 무관하게 적재를
    세운다(리뷰 SH-11). 청크를 넘어 누적해서 판정한다.

    Attributes:
        rows: 지금까지 본 행 수.
        violations: 지금까지 버린 위반 행 수.
    """

    rows: int = 0
    violations: int = 0

    @property
    def share(self) -> float:
        """누적 위반 비율. 본 행이 없으면 0."""
        return self.violations / self.rows if self.rows else 0.0


def _require_pit_columns(df: pd.DataFrame, date_col: str) -> None:
    """PIT 판정에 필요한 컬럼(ticker·`date_col`·datekey)이 있는지 본다.

    Args:
        df: 검사할 프레임.
        date_col: 기간 기준 컬럼명.

    Raises:
        ValueError: 필수 컬럼이 없을 때.
    """
    for col in ("ticker", date_col, "datekey"):
        if col not in df.columns:
            raise ValueError(f"PIT 계약 위반: '{col}' 컬럼 누락")


def _pit_violations(df: pd.DataFrame, date_col: str) -> tuple[pd.Series, str, list[str]]:
    """행마다 PIT 계약 위반 여부를 판정한다 — 두 PIT 경로가 쓰는 유일한 규칙.

    - 공시일(`datekey`)이 결측이거나 해석할 수 없으면 위반이다. 언제 공개됐는지 모르는
      행은 쓸 수 없다. 예전 비교는 NaT 를 `False` 로 보고 통과시켰다 (리뷰 PV-2).
    - `reportperiod` 가 있는 행: `datekey >= reportperiod` 를 엄격 검증한다.
    - `reportperiod` 컬럼이 없거나 그 행의 값이 결측이면: `date_col` 대비 92일(한 분기)까지의
      조기 공시만 허용한다. 기간 날짜까지 결측이면 판정할 수 없으므로 위반이다.

    Args:
        df: 필수 컬럼이 있는 프레임.
        date_col: 기간 기준 컬럼명.

    Returns:
        (위반 마스크, 사람이 읽는 위반 설명, 예시 출력용 컬럼 목록).
    """
    datekey = pd.to_datetime(df["datekey"], errors="coerce")
    period = pd.to_datetime(df[date_col], errors="coerce")
    no_datekey = datekey.isna()
    calendar_bad = datekey < period - _CALENDAR_SNAP_TOLERANCE
    if "reportperiod" in df.columns:
        report = pd.to_datetime(df["reportperiod"], errors="coerce")
        has_report = report.notna()
        bad = no_datekey | (has_report & (datekey < report))
        bad |= ~has_report & (period.isna() | calendar_bad)
        label = "공시일 결측·해석 불가 또는 공시일 < 실제 결산일(reportperiod)"
        cols = ["ticker", "reportperiod", "datekey"]
    else:
        bad = no_datekey | period.isna() | calendar_bad
        label = f"공시일 결측·해석 불가 또는 공시일이 {date_col} 보다 92일 이상 앞섬"
        cols = ["ticker", date_col, "datekey"]
    return bad.fillna(True).astype(bool), label, cols


def validate_pit_frame(df: pd.DataFrame, *, date_col: str = "calendardate") -> None:
    """어댑터 출력의 PIT 계약 검증 — 스토어 진입 전 마지막 방어선.

    회계기간이 끝나기 전에 공시될 수는 없다. 다만 calendardate 는
    '표준화된 달력 분기말'이라 실제 결산일(reportperiod)과 다를 수 있다
    — 실데이터 검증에서 NKE(5월 결산)의 datekey 2025-12-30 <
    calendardate 2025-12-31 이 정상 케이스로 확인됨 (2026-08-05).

    판정 규칙은 `_pit_violations` 하나다 (`drop_pit_violations` 와 같다). 위반이 한 행이라도
    있으면 멈춘다 — 위반 행을 버리고 진행하려면 먼저 `drop_pit_violations` 를 부른다.

    Args:
        df: 검증할 어댑터 출력. ticker·`date_col`·datekey 컬럼이 있어야 한다.
        date_col: 기간 기준 컬럼명. 기본 `calendardate`.

    Raises:
        ValueError: 필수 컬럼이 없거나, 공시일이 결측·해석 불가이거나 결산일(또는 허용
            범위)보다 앞선 행이 하나라도 있을 때.
    """
    _require_pit_columns(df, date_col)
    bad, label, cols = _pit_violations(df, date_col)
    if bad.any():
        examples = df.loc[bad, cols].head(3)
        raise ValueError(f"PIT 계약 위반: {label} 행 {int(bad.sum())}개\n{examples}")


def drop_pit_violations(
    df: pd.DataFrame,
    *,
    tally: PitViolationTally | None = None,
    date_col: str = "calendardate",
    max_share: float = PIT_MAX_VIOLATION_SHARE,
) -> pd.DataFrame:
    """PIT 위반 행을 경고와 함께 버린다. 누적 비율이 `max_share` 를 넘으면 멈춘다.

    API 경로와 벌크 CSV 경로가 같은 정책을 쓰게 하는 공용 판정이다 (리뷰 PV-3·SH-11).
    예전에는 API 는 한 행이면 청크 전체를 거부하고, CSV 는 1% 이하면 버렸다 — 같은 원본에서
    경로마다 다른 스토어가 나왔다.

    **버리는 방향이 안전한 방향이다** — 위반 행을 넣으면 없던 정보가 생기지만, 빼면 그
    분기 하나가 없을 뿐이다. 그래서 건수와 예시를 반드시 로그로 남긴다(CLAUDE.md §1).

    Args:
        df: 판정할 프레임. ticker·`date_col`·datekey 컬럼이 있어야 한다.
        tally: 청크를 넘어 누적할 집계. None 이면 이 프레임만으로 판정한다.
        date_col: 기간 기준 컬럼명. 기본 `calendardate`.
        max_share: 허용 누적 위반 비율. 기본 `PIT_MAX_VIOLATION_SHARE`(1%).

    Returns:
        위반 행이 빠진 프레임. 위반이 없으면 입력 그대로.

    Raises:
        ValueError: 필수 컬럼이 없거나, 누적 위반 비율이 `max_share` 를 넘을 때.
    """
    _require_pit_columns(df, date_col)
    bad, label, cols = _pit_violations(df, date_col)
    tally = tally if tally is not None else PitViolationTally()
    tally.rows += len(df)
    n_bad = int(bad.sum())
    tally.violations += n_bad
    if not n_bad:
        return df
    sample = df.loc[bad, cols].head(3)
    if tally.share > max_share:
        raise ValueError(
            f"PIT 계약 위반: {label} 행이 누적 {tally.violations}/{tally.rows}"
            f" ({tally.share:.1%}) 로 과다합니다 (허용 {max_share:.0%}) — "
            f"벤더/어댑터 구조 문제입니다\n{sample}"
        )
    logger.warning(
        "PIT 위반 %d행 제외 (수신 %d행, 누적 %d/%d) — %s:\n%s",
        n_bad,
        len(df),
        tally.violations,
        tally.rows,
        label,
        sample.to_string(index=False),
    )
    return df.loc[~bad]
