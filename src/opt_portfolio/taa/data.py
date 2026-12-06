"""Sharadar 펀드 벌크 → 가격 패널.

**`closeadj`(배당조정) 를 쓴다.** 실측: TLT 2010-01-04 이 close 89.81 /
closeadj 55.163 이다. close 를 쓰면 16년간 −8.6%, closeadj 면 +48.7% 로
채권 ETF 수익이 통째로 뒤집힌다. 이 전략은 시간의 절반을 채권에 머무르므로
치명적이다.

yfinance 가 아니라 로컬 벌크를 쓰는 이유: 구독을 종료해도 남고, 팩터 엔진과
원본이 같아 두 서브시스템의 성과가 비교 가능해진다.
"""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

DEFAULT_ZIP = Path.home() / "data/sharadar/raw/funds.csv.zip"

#: 벌크에서 읽는 가격 컬럼. 바꾸지 말 것 — 모듈 docstring 참조.
PRICE_COLUMN = "closeadj"

#: `read_csv` 청크 크기 (행). 벌크(압축 303MB)를 한 번에 올리지 않으면서 C 파서를 쓴다.
_CHUNK_ROWS = 500_000

#: 오류 메시지에 예시로 보일 행 수.
_EXAMPLES = 5


def load_prices(tickers: list[str], zip_path: Path | None = None) -> pd.DataFrame:
    """요청한 티커의 일별 배당조정 종가 패널.

    벌크를 `pandas.read_csv` 청크로 읽어 세 컬럼(`ticker`·`date`·`closeadj`)만 남긴다.
    예전에는 `csv.DictReader` 로 행마다 dict 를 만들었다 — 비용이 요청 티커 수가
    아니라 벌크 전체 행 수에 비례한다. 인코딩은 `utf-8-sig` 라 BOM 이 붙은 CSV 도
    읽는다. 적재 후 티커별 행 수·기간과 빈 `closeadj` 행 수를 로그로 남긴다
    (CLAUDE.md §2 — 적재 후 수치로 확인).

    Args:
        tickers: 티커 목록
        zip_path: 펀드 벌크 zip (기본 `~/data/sharadar/raw/funds.csv.zip`)

    Returns:
        인덱스 = 거래일(오름차순), 컬럼 = 티커, 값 = `closeadj`

    Raises:
        FileNotFoundError: 벌크 zip 이 없으면.
        ValueError: zip 안의 csv 가 정확히 하나가 아니거나, 요청한 티커의 행을
            하나도 못 찾았거나, 요청한 티커 중 하나라도 벌크에 없거나 유효 가격이
            하나도 없거나(조용히 빈
            컬럼을 만들면 이후 모든 계산이 NaN 으로 흘러가 결과가 "성공" 으로
            보인다), 같은 (ticker, date) 행이 둘 이상이거나(어느 쪽이 맞는지 벤더
            규칙을 확인하기 전에는 고르지 않는다, CLAUDE.md §4), 가격이 0·음수·
            무한대이면(하류 수익률이 `inf` 가 된다).
    """
    path = zip_path or DEFAULT_ZIP
    if not path.exists():
        raise FileNotFoundError(f"펀드 벌크가 없다: {path}")

    wanted = set(tickers)
    parts: list[pd.DataFrame] = []
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"zip 안의 csv 가 하나가 아니다: {names}")
        with (
            zf.open(names[0]) as fh,
            pd.read_csv(
                fh,
                usecols=["ticker", "date", PRICE_COLUMN],
                dtype={"ticker": str, "date": str, PRICE_COLUMN: "float64"},
                encoding="utf-8-sig",
                float_precision="round_trip",
                chunksize=_CHUNK_ROWS,
            ) as reader,
        ):
            for chunk in reader:
                hit = chunk[chunk["ticker"].isin(wanted)]
                if len(hit):
                    parts.append(hit)

    if not parts:
        raise ValueError(f"벌크에서 아무 행도 못 찾았다: {sorted(wanted)}")
    frame = pd.concat(parts, ignore_index=True)

    missing = wanted - set(frame["ticker"])
    if missing:
        raise ValueError(f"벌크에 없는 티커: {sorted(missing)}")

    empty = frame[PRICE_COLUMN].isna()
    if empty.any():
        logger.warning(
            "빈 %s 행 %d개를 건너뛴다 — 티커별: %s",
            PRICE_COLUMN,
            int(empty.sum()),
            frame.loc[empty, "ticker"].value_counts().to_dict(),
        )
        frame = frame[~empty]
        no_price = wanted - set(frame["ticker"])
        if no_price:
            raise ValueError(f"유효한 {PRICE_COLUMN} 가 하나도 없는 티커: {sorted(no_price)}")

    px = frame[PRICE_COLUMN].to_numpy()
    bad = frame[~np.isfinite(px) | (px <= 0)]
    if len(bad):
        examples = bad.head(_EXAMPLES).to_dict("records")
        raise ValueError(f"{PRICE_COLUMN} 가 0·음수·무한대인 행 {len(bad)}개 — 예: {examples}")

    dup = frame.duplicated(["ticker", "date"], keep=False)
    if dup.any():
        examples = frame.loc[dup, ["ticker", "date"]].head(_EXAMPLES).to_dict("records")
        raise ValueError(f"(ticker, date) 중복 행 {int(dup.sum())}개 — 예: {examples}")

    panel = frame.pivot(index="date", columns="ticker", values=PRICE_COLUMN)
    panel.index = pd.DatetimeIndex(panel.index)
    panel = panel.sort_index()
    panel = panel[sorted(wanted)]

    for ticker in panel.columns:
        col = panel[ticker].dropna()
        logger.info(
            "%s: %d행 %s ~ %s", ticker, len(col), col.index.min().date(), col.index.max().date()
        )
    return panel
