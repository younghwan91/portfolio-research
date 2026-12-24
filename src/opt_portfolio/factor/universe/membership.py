"""
시점 기준(point-in-time) 지수 편입 — 그날 실제로 지수에 들어 있던 종목만 후보로 둔다

퀀트 관점:
- "한 번이라도 S&P 500 에 들었던 종목" 을 고정 목록으로 쓰면 나중에 편입될 만큼 컸다는
  미래 정보가 처음부터 후보 자격에 섞인다. 2026-12 재측정에서 E안 보유의 32% 만 그날의
  실제 구성종목이었고, Sharpe 0.881 → 0.327 로 무너졌다 (#100 리뷰 C1, #145).
- 편입 이력은 벤더 `sp500` 표다. 분기말 'historical' 스냅샷(1998-03-31~, 각 약 500종목)과
  그 사이의 'added'/'removed' 이벤트(발효일)가 있다. 스냅샷만 쓰면 분기 중 편입·편출이
  최대 석 달 늦게 반영되므로 **스냅샷 사이는 이벤트로 굴리고, 스냅샷 날에 스냅샷으로
  되맞춘다.** 되맞출 때의 어긋남(굴린 상태 vs 스냅샷)을 로그로 남긴다 — 이벤트가 빠져
  있으면 여기서 드러난다 (CLAUDE.md §1).
- 첫 스냅샷 이전 날짜는 첫 스냅샷에서 이벤트를 **거꾸로** 되돌려 만든다. 옛 민감도
  스크립트처럼 첫 스냅샷을 앞으로 채우면(bfill) 그 석 달은 미래 구성이다.
- 편입 발효일은 발표일보다 늦다 — 발효일 기준 편입은 그날 이미 공개된 정보다.

이름 규약(`UniverseConfig.index_membership`):
    "sp500"       시점 기준 편입 (기본값)
    "sp500_ever"  한 번이라도 편입된 적 있는 종목 전부 — **미래 정보가 섞인다.** 옛 결과
                  재현용으로만 남기고, 쓸 때마다 경고한다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

import pandas as pd

logger = logging.getLogger(__name__)

#: 편입 이력이 평가 끝보다 이만큼 오래되면 경고한다 — 스냅샷이 분기마다 하나라 한 분기 + 여유.
MEMBERSHIP_MAX_AGE_DAYS = 100

#: 시점 기준 편입 — 그날의 구성종목만.
POINT_IN_TIME_MEMBERSHIPS = frozenset({"sp500"})

#: 미래 정보가 섞이는 이름. 옛 결과 재현용 — 쓸 때마다 경고한다.
LOOKAHEAD_MEMBERSHIPS = frozenset({"sp500_ever"})

#: `UniverseConfig.index_membership` 가 받는 이름 전부.
INDEX_MEMBERSHIPS = POINT_IN_TIME_MEMBERSHIPS | LOOKAHEAD_MEMBERSHIPS

#: 스냅샷 행의 action 값과 이벤트 action 값 (벤더 `sp500` 표 어휘, 04-data-contract.md).
SNAPSHOT_ACTION = "historical"
ADDED_ACTION = "added"
REMOVED_ACTION = "removed"


def membership_index(name: str) -> str:
    """편입 이름 → 스토어 지수 이름 (`"sp500_ever"` → `"sp500"`).

    Args:
        name: `INDEX_MEMBERSHIPS` 중 하나.

    Returns:
        스토어에서 이력을 읽을 지수 이름.

    Raises:
        ValueError: 모르는 이름일 때.
    """
    if name not in INDEX_MEMBERSHIPS:
        raise ValueError(f"모르는 index_membership {name!r} — 가능: {sorted(INDEX_MEMBERSHIPS)}")
    return name.removesuffix("_ever")


def _sets_by_date(frame: pd.DataFrame) -> dict[pd.Timestamp, set[str]]:
    """(date, ticker) 행 → 날짜별 티커 집합.

    Args:
        frame: `date`·`ticker` 열을 가진 프레임.

    Returns:
        {날짜: 티커 집합}.
    """
    return {
        pd.Timestamp(d): set(g["ticker"].astype(str)) for d, g in frame.groupby("date", sort=True)
    }


def reconstruct_membership(
    events: pd.DataFrame,
    calendar: pd.DatetimeIndex,
    tickers: Iterable[str] | None = None,
) -> pd.DataFrame:
    """지수 편입 이력 → (거래일 × 티커) 시점 기준 편입 마스크.

    그날 t 의 구성은 "t 이하의 가장 최근 스냅샷에 그 뒤 t 까지의 편입·편출 이벤트를 적용한
    것" 이다. 같은 날의 이벤트는 편출을 먼저, 편입을 나중에 적용한다. 스냅샷 날에는
    이벤트를 적용한 뒤 스냅샷으로 되맞춘다(스냅샷이 그날 종가 기준 구성이다). 첫 스냅샷
    이전은 첫 스냅샷에서 이벤트를 거꾸로 되돌린다.

    Args:
        events: 벤더 `sp500` 표 — `date`·`action`·`ticker` 열. action 은 'historical'
            (분기 스냅샷), 'added', 'removed' 를 쓰고 나머지('current' 등)는 무시한다.
        calendar: 결과 행 — 평가 거래일.
        tickers: 결과 열. None 이면 이력에 나온 티커 전부.

    Returns:
        bool 프레임 (calendar × tickers). 이력에 없는 티커 열은 전부 False.

    Raises:
        ValueError: 스냅샷('historical') 행이 하나도 없을 때 — 빈 마스크로 모든 종목을
            조용히 지우지 않는다 (CLAUDE.md §1).
    """
    frame = events.loc[:, ["date", "action", "ticker"]].dropna(subset=["date", "ticker"]).copy()
    frame["date"] = pd.to_datetime(frame["date"])
    frame["ticker"] = frame["ticker"].astype(str)
    snaps = _sets_by_date(frame[frame["action"] == SNAPSHOT_ACTION])
    if not snaps:
        raise ValueError(
            "지수 편입 이력에 'historical' 스냅샷이 없다 — 시점 기준 편입을 만들 수 없다"
        )
    added = _sets_by_date(frame[frame["action"] == ADDED_ACTION])
    removed = _sets_by_date(frame[frame["action"] == REMOVED_ACTION])
    event_dates = sorted(set(added) | set(removed))

    snap_dates = sorted(snaps)
    first = snap_dates[0]
    latest = max([snap_dates[-1], *event_dates])
    if len(calendar) and (calendar[-1] - latest).days > MEMBERSHIP_MAX_AGE_DAYS:
        logger.warning(
            "지수 편입 이력이 %s 에서 끝났는데 평가일은 %s 까지다 — 그 뒤의 편입·편출이 빠진 옛 "
            "구성을 계속 쓴다. `ingest --tables sp500` 으로 갱신하라",
            latest.date(),
            calendar[-1].date(),
        )
    # 체크포인트: (발효일, 그날부터 유효한 구성). 마지막에 거래일 캘린더로 앞으로 채운다.
    checkpoints: list[tuple[pd.Timestamp, frozenset[str]]] = []

    # ---- 첫 스냅샷 이전: 거꾸로 되돌린다 (편입은 빼고 편출은 되살린다).
    state = set(snaps[first])
    for d in reversed([d for d in event_dates if d <= first]):
        checkpoints.append((d, frozenset(state)))
        state = (state - added.get(d, set())) | removed.get(d, set())
    checkpoints.append((pd.Timestamp.min, frozenset(state)))

    # ---- 첫 스냅샷부터: 이벤트로 굴리고 스냅샷 날에 되맞춘다.
    state = set(snaps[first])
    drifts: list[int] = []
    for d in sorted({*snap_dates, *(e for e in event_dates if e > first)}):
        if d == first:
            continue
        state = (state - removed.get(d, set())) | added.get(d, set())
        if d in snaps:
            drifts.append(len(state ^ snaps[d]))
            state = set(snaps[d])
        checkpoints.append((d, frozenset(state)))
    checkpoints.append((first, frozenset(snaps[first])))

    if drifts:
        logger.info(
            "지수 편입: 스냅샷 %d개 (%s ~ %s), 이벤트 %d일. 스냅샷마다 이벤트로 굴린 구성과의 "
            "차이 평균 %.1f종목 · 최대 %d종목 (0 이 아니면 이벤트가 빠졌거나 티커 표기가 다르다)",
            len(snap_dates),
            first.date(),
            snap_dates[-1].date(),
            len(event_dates),
            sum(drifts) / len(drifts),
            max(drifts),
        )

    columns = (
        pd.Index(sorted(set().union(*(s for _, s in checkpoints))))
        if tickers is None
        else pd.Index(list(tickers))
    )
    checkpoints.sort(key=lambda c: c[0])
    idx = pd.DatetimeIndex([max(d, calendar[0]) if len(calendar) else d for d, _ in checkpoints])
    rows = pd.DataFrame(False, index=range(len(checkpoints)), columns=columns)
    col_pos = {t: i for i, t in enumerate(columns)}
    values = rows.to_numpy()
    for i, (_, members) in enumerate(checkpoints):
        hits = [col_pos[t] for t in members if t in col_pos]
        values[i, hits] = True
    table = pd.DataFrame(values, index=idx, columns=columns)
    # 같은 날짜의 체크포인트가 여럿이면(캘린더 시작 이전을 첫날로 당긴 것 포함) 마지막이 이긴다
    table = table[~table.index.duplicated(keep="last")]
    # 정수로 펼친다 — bool 프레임을 ffill 하면 object 로 바뀌었다가 되돌아온다(pandas 경고)
    out = table.astype("int8").reindex(calendar, method="ffill").fillna(0)
    return out.astype(bool)


def ever_members(events: pd.DataFrame) -> set[str]:
    """이력에 한 번이라도 나온 티커 — 후보를 미리 좁히는 용도(손실 없는 상위집합).

    Args:
        events: 벤더 `sp500` 표 — `action`·`ticker` 열.

    Returns:
        스냅샷·편입·편출 행에 나온 티커 집합.
    """
    used = events["action"].isin([SNAPSHOT_ACTION, ADDED_ACTION, REMOVED_ACTION])
    return set(events.loc[used, "ticker"].dropna().astype(str))
