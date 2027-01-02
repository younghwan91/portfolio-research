"""SEC 무료 경로 어댑터 (`factor/data/sec.py`, 이슈 #98 P2) — 네트워크 없이 돈다.

픽스처는 SEC FSDS 의 실제 파일 형식(탭 구분, 실제 헤더 열 순서)과 Yahoo chart 응답 형식을
따라 손으로 만든 가상 회사다. 실측 근거는 `04-data-contract.md` §6.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from opt_portfolio.factor import cli
from opt_portfolio.factor.data import sec
from opt_portfolio.factor.data.provider import APIHTTPError, DataProvider, TransientAPIError
from opt_portfolio.factor.data.sec import (
    SecProvider,
    _nearest_quarter_end,
    build_quarterly,
    download_fsds,
    fsds_quarters,
    sic_sector,
)
from opt_portfolio.factor.data.store import META_SURVIVORSHIP_BIASED, PITStore

# 실제 FSDS 헤더 (2009q2~2026q3 동일, 2026-12-20 확인)
SUB_HEADER = [
    "adsh",
    "cik",
    "name",
    "sic",
    "countryba",
    "stprba",
    "cityba",
    "zipba",
    "bas1",
    "bas2",
    "baph",
    "countryma",
    "stprma",
    "cityma",
    "zipma",
    "mas1",
    "mas2",
    "countryinc",
    "stprinc",
    "ein",
    "former",
    "changed",
    "afs",
    "wksi",
    "fye",
    "form",
    "period",
    "fy",
    "fp",
    "filed",
    "accepted",
    "prevrpt",
    "detail",
    "instance",
    "nciks",
    "aciks",
]
NUM_HEADER = [
    "adsh",
    "tag",
    "version",
    "ddate",
    "qtrs",
    "uom",
    "segments",
    "coreg",
    "value",
    "footnote",
]

AAA, BBB, ORPHAN = "0000000001", "0000000002", "0000000003"


def _sub(adsh: str, cik: str, form: str, period: str, fp: str, filed: str, **kw: str) -> dict:
    row = dict.fromkeys(SUB_HEADER, "")
    row.update(
        adsh=adsh,
        cik=str(int(cik)),
        name=kw.get("name", f"CO {cik}"),
        sic=kw.get("sic", "3571"),
        countryba=kw.get("countryba", "US"),
        form=form,
        period=period,
        fy=period[:4],
        fp=fp,
        filed=filed,
        accepted=f"{filed[:4]}-{filed[4:6]}-{filed[6:]} 16:00:00.0",
        instance=f"x-{period}.xml",
    )
    return row


def _num(adsh: str, tag: str, ddate: str, qtrs: int, value: float, **kw: str) -> dict:
    return {
        "adsh": adsh,
        "tag": tag,
        "version": "us-gaap/2022",
        "ddate": ddate,
        "qtrs": str(qtrs),
        "uom": kw.get("uom", "USD"),
        "segments": kw.get("segments", ""),
        "coreg": "",
        "value": f"{value:.4f}",
        "footnote": "",
    }


def _write_zip(path: Path, subs: list[dict], nums: list[dict]) -> None:
    def tsv(rows: list[dict], header: list[str]) -> str:
        lines = ["\t".join(header)] + ["\t".join(r[h] for h in header) for r in rows]
        return "\n".join(lines) + "\n"

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("sub.txt", tsv(subs, SUB_HEADER))
        zf.writestr("num.txt", tsv(nums, NUM_HEADER))


A_Q3, A_FY, A_FYA = "0000000001-22-000003", "0000000001-23-000001", "0000000001-23-000002"
B_Q1, O_Q1 = "0000000002-23-000001", "0000000003-23-000001"


@pytest.fixture
def fsds_dir(tmp_path: Path) -> Path:
    """가상 회사 셋: AAA(3분기 10-Q → 10-K, 10-K/A), BBB(2개 주식 클래스), 티커 없는 CIK."""
    d = tmp_path / "fsds"
    d.mkdir()
    shares = {"uom": "shares"}
    _write_zip(
        d / "2022q4.zip",
        [_sub(A_Q3, AAA, "10-Q", "20220930", "Q3", "20221101")],
        [
            _num(A_Q3, "Revenues", "20220930", 1, 90),
            _num(A_Q3, "Revenues", "20220930", 3, 270),
            _num(A_Q3, "GrossProfit", "20220930", 1, 40),
            _num(A_Q3, "NetCashProvidedByUsedInOperatingActivities", "20220930", 3, 60),
            _num(A_Q3, "PaymentsToAcquirePropertyPlantAndEquipment", "20220930", 3, 15),
            _num(A_Q3, "Assets", "20220930", 0, 1000),
            _num(A_Q3, "Goodwill", "20220930", 0, 50),
            _num(A_Q3, "IntangibleAssetsNetExcludingGoodwill", "20220930", 0, 30),
            _num(A_Q3, "EntityCommonStockSharesOutstanding", "20221025", 0, 100, **shares),
        ],
    )
    _write_zip(
        d / "2023q1.zip",
        [
            _sub(A_FY, AAA, "10-K", "20221231", "FY", "20230215"),
            # 정정 공시 — 최초 공시 우선으로 버린다
            _sub(A_FYA, AAA, "10-K/A", "20221231", "FY", "20230301"),
        ],
        [
            _num(A_FY, "Revenues", "20221231", 4, 400),
            _num(A_FY, "Revenues", "20211231", 4, 999),  # 비교 기간 — 쓰지 않는다
            _num(A_FY, "Revenues", "20221231", 4, 7, segments="ProductOrServiceAxis=X;"),
            _num(A_FY, "GrossProfit", "20221231", 4, 170),
            _num(A_FY, "NetCashProvidedByUsedInOperatingActivities", "20221231", 4, 100),
            _num(A_FY, "PaymentsToAcquirePropertyPlantAndEquipment", "20221231", 4, 20),
            _num(A_FY, "Assets", "20221231", 0, 1100),
            _num(A_FY, "EntityCommonStockSharesOutstanding", "20230201", 0, 110, **shares),
            _num(A_FYA, "Revenues", "20221231", 4, 555),
        ],
    )
    _write_zip(
        d / "2023q2.zip",
        [
            _sub(B_Q1, BBB, "10-Q", "20230331", "Q1", "20230505", sic="6022", countryba="CN"),
            _sub(O_Q1, ORPHAN, "10-Q", "20230331", "Q1", "20230510"),
        ],
        [
            _num(B_Q1, "Revenues", "20230331", 1, 50),
            _num(B_Q1, "CostOfRevenue", "20230331", 1, 20),
            _num(B_Q1, "Assets", "20230331", 0, 500),
            _num(
                B_Q1,
                "EntityCommonStockSharesOutstanding",
                "20230501",
                0,
                30,
                segments="ClassOfStock=CommonClassA;",
                uom="shares",
            ),
            _num(
                B_Q1,
                "EntityCommonStockSharesOutstanding",
                "20230501",
                0,
                70,
                segments="ClassOfStock=CommonClassB;",
                uom="shares",
            ),
            _num(O_Q1, "Revenues", "20230331", 1, 5),
        ],
    )
    return d


def _provider(fsds_dir: Path, responses: dict[str, tuple[int, bytes]] | None = None) -> SecProvider:
    def get(url: str, headers: dict[str, str]) -> requests.Response:
        for key, (status, body) in (responses or {}).items():
            if key in url:
                return _resp(status, body)
        return _resp(404, b"")

    return SecProvider(
        fsds_dir, company_tickers={1: "AAA", 2: "BBB"}, get=get, sleep=lambda _: None
    )


def _resp(status: int, body: bytes) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = body
    return r


def _fund(fsds_dir: Path) -> pd.DataFrame:
    return pd.concat(list(_provider(fsds_dir).fundamentals())).set_index(["ticker", "calendardate"])


class TestFundamentals:
    def test_protocol(self, fsds_dir: Path) -> None:
        assert isinstance(_provider(fsds_dir), DataProvider)

    def test_discrete_quarters_and_first_print(self, fsds_dir: Path) -> None:
        f = _fund(fsds_dir)
        q3 = f.loc[("AAA", pd.Timestamp("2022-09-30"))]
        q4 = f.loc[("AAA", pd.Timestamp("2022-12-31"))]
        assert q3["revenue"] == 90  # 3개월 값 직접
        assert q4["revenue"] == 400 - 270  # FY − YTD9, 정정(555)·비교 기간·세그먼트 무시
        assert q4["datekey"] == pd.Timestamp("2023-02-15")  # 원본 공시일
        assert q4["reportperiod"] == pd.Timestamp("2022-12-31")
        assert q4["ncfo"] == 100 - 60
        assert q4["capex"] == -(20 - 15)  # Sharadar 부호(음수)
        assert q4["fcf"] == q4["ncfo"] + q4["capex"]
        assert q3["dimension"] == "ARQ"

    def test_ytd_difference_uses_one_tag(self, tmp_path: Path) -> None:
        """Q3 는 세후 매출만, 10-K 는 총매출과 세후 매출을 다 싣는다 — Q4 는 세후끼리 뺀 80 이다."""
        tax_free = "RevenueFromContractWithCustomerExcludingAssessedTax"
        sub = pd.DataFrame(
            [
                _sub(A_Q3, AAA, "10-Q", "20220930", "Q3", "20221101"),
                _sub(A_FY, AAA, "10-K", "20221231", "FY", "20230215"),
            ]
        )
        num = pd.DataFrame(
            [
                _num(A_Q3, tax_free, "20220930", 3, 240),
                _num(A_FY, "Revenues", "20221231", 4, 400),
                _num(A_FY, tax_free, "20221231", 4, 320),
                _num(A_Q3, "NetIncomeLoss", "20220930", 3, 30),
                _num(A_FY, "ProfitLoss", "20221231", 4, 50),
            ]
        ).astype({"qtrs": float, "value": float})
        got = build_quarterly(sub, num).set_index("reportperiod")
        q4 = got.loc[pd.Timestamp("2022-12-31")]
        assert q4["revenue"] == 80.0
        assert pd.isna(q4["netinc"])  # 같은 태그가 없으면 결측

    def test_gp_is_strict_not_revenue(self, fsds_dir: Path) -> None:
        """매출원가가 없으면 gp 를 revenue 로 채우지 않는다 (§6: GP_A 일치 0.974 → 0.837)."""
        f = _fund(fsds_dir)
        assert f.loc[("AAA", pd.Timestamp("2022-09-30")), "gp"] == 40
        # Q4: GrossProfit FY(170) 는 있지만 YTD9 가 없어 차감 불가, cor 도 없다 → 결측
        assert np.isnan(f.loc[("AAA", pd.Timestamp("2022-12-31")), "gp"])
        assert f.loc[("BBB", pd.Timestamp("2023-03-31")), "gp"] == 50 - 20

    def test_intangibles_and_shares(self, fsds_dir: Path) -> None:
        f = _fund(fsds_dir)
        assert f.loc[("AAA", pd.Timestamp("2022-09-30")), "intangibles"] == 50 + 30
        assert f.loc[("AAA", pd.Timestamp("2022-12-31")), "intangibles"] == 0  # 태그 없음 → 0
        assert f.loc[("AAA", pd.Timestamp("2022-09-30")), "sharesbas"] == 100
        # 주식 클래스가 여럿이면 클래스 합
        assert f.loc[("BBB", pd.Timestamp("2023-03-31")), "sharesbas"] == 100

    def test_unmapped_cik_dropped_with_warning(
        self, fsds_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.data.sec"):
            f = _fund(fsds_dir)
        assert set(f.index.get_level_values("ticker")) == {"AAA", "BBB"}
        assert "티커 없는 CIK 1개" in caplog.text

    def test_since_and_tickers_filter(self, fsds_dir: Path) -> None:
        p = _provider(fsds_dir)
        f = pd.concat(list(p.fundamentals(since="2023-01-01", tickers=["aaa"])))
        assert list(f["calendardate"]) == [pd.Timestamp("2022-12-31")]

    def test_pit_violation_share_stops(self, fsds_dir: Path) -> None:
        """공시일 < 결산일인 원본이 1%를 넘으면 구조 문제로 보고 멈춘다 (drop_pit_violations)."""
        bad = "0000000002-23-000009"
        _write_zip(
            fsds_dir / "2023q3.zip",
            [_sub(bad, BBB, "10-Q", "20230630", "Q2", "20230601")],
            [_num(bad, "Revenues", "20230630", 1, 1)],
        )
        with pytest.raises(ValueError, match="PIT 계약 위반"):
            list(_provider(fsds_dir).fundamentals())

    def test_no_zips(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="--download"):
            list(_provider(tmp_path).fundamentals())


class TestTickers:
    def test_meta(self, fsds_dir: Path) -> None:
        t = _provider(fsds_dir).tickers().set_index("ticker")
        assert t.loc["AAA", "sector"] == "Technology"
        assert t.loc["BBB", "sector"] == "Financial Services"
        assert t.loc["BBB", "location"] == "China"  # 중국기업 필터가 읽는 이름
        assert t.loc["BBB", "secfilings"].endswith("CIK=0000000002")

    def test_sic_sector(self) -> None:
        assert sic_sector("6770") == "Industrials"  # SPAC — Sharadar 와 같게
        assert sic_sector("6798") == "Real Estate"
        assert sic_sector("2834") == "Healthcare"
        assert sic_sector("3571.0") == "Technology"
        assert sic_sector("") is None

    def test_company_tickers_file(self, tmp_path: Path) -> None:
        (tmp_path / "company_tickers.json").write_text(
            json.dumps(
                {
                    "0": {"cik_str": 7, "ticker": "brk-a", "title": "X"},
                    "1": {"cik_str": 7, "ticker": "BRK-B", "title": "X"},
                }
            ),
            encoding="utf-8",
        )
        assert SecProvider(tmp_path).company_tickers() == {7: "BRK-A"}  # 먼저 나온 것


def _chart(adj_split: bool = True) -> bytes:
    days = pd.to_datetime(["2023-06-01", "2023-06-02", "2023-06-05", "2023-06-06"])
    stamps = [int((d + pd.Timedelta(hours=13, minutes=30)).timestamp()) for d in days]
    split_ts = int((days[2] + pd.Timedelta(hours=13, minutes=30)).timestamp())
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "meta": {"exchangeTimezoneName": "America/New_York"},
                        "timestamp": stamps,
                        "events": {
                            "splits": {
                                str(split_ts): {
                                    "date": split_ts,
                                    "numerator": 2,
                                    "denominator": 1,
                                }
                            },
                            "dividends": {str(stamps[1]): {"date": stamps[1], "amount": 0.25}},
                        },
                        "indicators": {
                            "quote": [
                                {
                                    "open": [10, 10, 10, 10],
                                    "high": [11, 11, 11, 11],
                                    "low": [9, 9, 9, 9],
                                    "close": [10.0, 10.0, 10.0, 12.0],
                                    "volume": [100, 100, 100, 100],
                                }
                            ],
                            "adjclose": [{"adjclose": [9.9, 9.9, 10.0, 12.0]}],
                        },
                    }
                ],
                "error": None,
            }
        }
    ).encode()


class TestPrices:
    def test_unadjust_and_mcap(self, fsds_dir: Path) -> None:
        p = _provider(fsds_dir, {"/chart/AAA": (200, _chart())})
        px = pd.concat(list(p.prices(since="2023-06-01", tickers=["AAA"]))).set_index("date")
        assert list(px["close"]) == [9.9, 9.9, 10.0, 12.0]  # adjclose
        # 2:1 분할 전 날짜는 분할 수정 종가 × 2 가 실제 거래 가격
        assert list(px["closeunadj"]) == [20.0, 20.0, 10.0, 12.0]
        assert px.loc["2023-06-02", "dividends"] == 0.25
        # 2023-02-15 에 공시된 표지 주식수 110 (2022-10 의 100 이 아니다 — 늦은 공시가 이긴다)
        # 2:1 분할(06-05) 뒤에는 그 주식수가 220 이 된다 — 다음 공시까지 시총이 반토막 나지 않는다
        assert px.loc["2023-06-02", "mcap"] == 20.0 * 110
        assert px.loc["2023-06-05", "mcap"] == 10.0 * 220
        assert px.loc["2023-06-06", "mcap"] == 12.0 * 220

    def test_split_before_the_requested_window_still_counts(self, fsds_dir: Path) -> None:
        """증분 적재: 분할이 `--since` 보다 앞이고 주식수 기준일보다 뒤면 곱해야 한다."""
        p = _provider(fsds_dir, {"/chart/AAA": (200, _chart())})
        px = pd.concat(list(p.prices(since="2023-06-06", tickers=["AAA"])))
        assert list(px["date"]) == [pd.Timestamp("2023-06-06")]
        assert list(px["mcap"]) == [12.0 * 220]

    def test_missing_prices_warned(self, fsds_dir: Path, caplog: pytest.LogCaptureFixture) -> None:
        p = _provider(fsds_dir, {"/chart/AAA": (200, _chart())})
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.data.sec"):
            got = list(p.prices(since="2023-06-01", tickers=["AAA", "GONE"]))
        assert len(got) == 1
        assert "가격 없는 종목 1/2" in caplog.text

    def test_rate_limit_is_transient(self, fsds_dir: Path) -> None:
        p = _provider(fsds_dir, {"/chart/AAA": (429, b"")})
        with pytest.raises(TransientAPIError):
            list(p.prices(tickers=["AAA"]))


class TestDownload:
    def _zip_bytes(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("sub.txt", "\t".join(SUB_HEADER) + "\n")
        return buf.getvalue()

    def test_saves_skips_and_warns(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        seen: list[tuple[str, str]] = []

        def get(url: str, headers: dict[str, str]) -> requests.Response:
            seen.append((url, headers["User-Agent"]))
            return _resp(404, b"") if "2023q2" in url else _resp(200, self._zip_bytes())

        (tmp_path / "2022q4.zip").write_bytes(self._zip_bytes())  # 이미 있음
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.data.sec"):
            got = download_fsds(
                tmp_path, ["2022q4", "2023q1", "2023q2"], get=get, sleep=lambda _: None
            )
        assert [p.name for p in got] == ["2022q4.zip", "2023q1.zip"]
        assert [u.rsplit("/", 1)[1] for u, _ in seen] == ["2023q1.zip", "2023q2.zip"]
        # 설명형 User-Agent — 개인 이메일·이름 없음
        assert all("@" not in ua and ua.startswith("opt-factor-research/") for _, ua in seen)
        assert "미공개 분기 1개" in caplog.text

    def test_html_block_page_is_not_saved(self, tmp_path: Path) -> None:
        """SEC 는 User-Agent 가 부적절하면 HTML 을 준다 — zip 이 아니면 저장하지 않는다."""

        def get(url: str, headers: dict[str, str]) -> requests.Response:
            return _resp(200, b"<html>Request Rate Threshold Exceeded</html>")

        with pytest.raises(ValueError, match="zip 이 아닌"):
            download_fsds(tmp_path, ["2023q1"], get=get, sleep=lambda _: None)
        assert not list(tmp_path.glob("*.zip"))

    def test_forbidden(self, tmp_path: Path) -> None:
        with pytest.raises(APIHTTPError, match="User-Agent"):
            download_fsds(
                tmp_path, ["2023q1"], get=lambda u, h: _resp(403, b""), sleep=lambda _: None
            )


def test_quarter_helpers() -> None:
    assert fsds_quarters("2011-07-01", "2012-01-15") == ["2011q3", "2011q4", "2012q1"]
    got = _nearest_quarter_end(
        pd.Series(pd.to_datetime(["2023-11-30", "2023-02-28", "2023-12-31"]))
    )
    assert list(got) == list(pd.to_datetime(["2023-12-31", "2023-03-31", "2023-12-31"]))


class TestCLI:
    def _patch(self, monkeypatch: pytest.MonkeyPatch, fsds_dir: Path) -> None:
        (fsds_dir / "company_tickers.json").write_text(
            json.dumps(
                {
                    "0": {"cik_str": 1, "ticker": "AAA", "title": "A"},
                    "1": {"cik_str": 2, "ticker": "BBB", "title": "B"},
                }
            ),
            encoding="utf-8",
        )

        def get(url: str, headers: dict[str, str]) -> requests.Response:
            if "/chart/AAA" in url or "/chart/SPY" in url:
                return _resp(200, _chart())
            return _resp(404, b"")

        monkeypatch.setattr(sec, "_default_get", get)
        monkeypatch.setattr(sec.time, "sleep", lambda _: None)

    def test_ingest_sets_flag(
        self,
        fsds_dir: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        self._patch(monkeypatch, fsds_dir)
        store_path = tmp_path / "sec.duckdb"
        code = cli.main(
            ["ingest", "--store", str(store_path), "--provider", "sec"]
            + ["--fsds-dir", str(fsds_dir)]
        )
        assert code == 0
        assert "SURVIVORSHIP-BIASED DATA" in capsys.readouterr().out
        with PITStore(store_path, read_only=True) as store:
            meta = store.store_meta()
            cov = store.coverage().set_index("table")
        assert meta[META_SURVIVORSHIP_BIASED] == "true"
        assert meta["data_source"] == "sec"
        assert meta["fundamentals_start"] == sec.FUNDAMENTALS_START
        assert cov.loc["fundamentals", "tickers"] == 2
        assert cov.loc["prices", "tickers"] == 2  # AAA + 벤치마크 SPY (BBB 는 가격 없음)
        assert cov.loc["tickers", "rows"] == 2

    def test_refuses_store_with_other_source(
        self, fsds_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._patch(monkeypatch, fsds_dir)
        store_path = tmp_path / "other.duckdb"
        with PITStore(store_path) as store:
            store.upsert_prices(
                pd.DataFrame(
                    {"ticker": "X", "date": pd.bdate_range("2024-01-01", periods=2)}
                ).assign(close=1.0)
            )
        with pytest.raises(SystemExit, match="다른 출처"):
            cli.main(
                ["ingest", "--store", str(store_path), "--provider", "sec"]
                + ["--fsds-dir", str(fsds_dir)]
            )

    def test_option_misuse(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="--fsds-dir"):
            cli.main(["ingest", "--store", str(tmp_path / "s"), "--provider", "sec"])
        with pytest.raises(SystemExit, match="sec 프로바이더 전용"):
            cli.main(
                ["ingest", "--store", str(tmp_path / "s"), "--provider", "csv"]
                + ["--fsds-dir", "x"]
            )
        with pytest.raises(SystemExit, match="알 수 없는 테이블"):
            cli.main(
                ["ingest", "--store", str(tmp_path / "s"), "--provider", "sec"]
                + ["--fsds-dir", "x", "--tables", "daily"]
            )
