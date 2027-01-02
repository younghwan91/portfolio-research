"""
PIT 계약 경계 — `factor/data/provider.py::validate_pit_frame` (CLAUDE.md §3).

`test_production.py::TestProviderAdapters` 가 대표 위반 2건과 NKE 정상 케이스를 본다.
여기서는 경계(같은 날·92일 정확히), 오류 메시지의 행 수, 빈 입력, 결측 날짜를 고정한다.
"""

from __future__ import annotations

import pandas as pd
import pytest

from opt_portfolio.factor.data.provider import validate_pit_frame


def _frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


class TestRequiredColumns:
    @pytest.mark.parametrize("missing", ["ticker", "calendardate", "datekey"])
    def test_missing_key_column_named_in_error(self, missing: str) -> None:
        row = {"ticker": "A", "calendardate": "2024-03-31", "datekey": "2024-05-01"}
        del row[missing]
        with pytest.raises(ValueError, match=f"'{missing}' 컬럼 누락"):
            validate_pit_frame(_frame([row]))

    def test_custom_date_col_replaces_calendardate(self) -> None:
        df = _frame([{"ticker": "A", "period_end": "2024-03-31", "datekey": "2024-05-01"}])
        validate_pit_frame(df, date_col="period_end")  # calendardate 없어도 통과

    def test_custom_date_col_must_exist(self) -> None:
        df = _frame([{"ticker": "A", "calendardate": "2024-03-31", "datekey": "2024-05-01"}])
        with pytest.raises(ValueError, match="'period_end' 컬럼 누락"):
            validate_pit_frame(df, date_col="period_end")

    def test_non_frame_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            validate_pit_frame({"ticker": ["A"]})  # type: ignore[arg-type]


class TestReportPeriodRule:
    def test_same_day_filing_is_allowed(self) -> None:
        df = _frame(
            [
                {
                    "ticker": "A",
                    "calendardate": "2024-03-31",
                    "reportperiod": "2024-03-31",
                    "datekey": "2024-03-31",
                }
            ]
        )
        assert validate_pit_frame(df) is None

    def test_one_day_early_is_rejected(self) -> None:
        df = _frame(
            [
                {
                    "ticker": "A",
                    "calendardate": "2024-03-31",
                    "reportperiod": "2024-03-31",
                    "datekey": "2024-03-30",
                }
            ]
        )
        with pytest.raises(ValueError, match="reportperiod"):
            validate_pit_frame(df)

    def test_reportperiod_overrides_calendar_tolerance(self) -> None:
        # calendardate 보다 199일 이르지만 실제 결산일(reportperiod) 뒤라 정상
        df = _frame(
            [
                {
                    "ticker": "A",
                    "calendardate": "2025-12-31",
                    "reportperiod": "2025-05-31",
                    "datekey": "2025-06-15",
                }
            ]
        )
        validate_pit_frame(df)

    def test_error_reports_violation_count(self) -> None:
        good = {"calendardate": "2024-03-31", "reportperiod": "2024-03-31", "datekey": "2024-05-01"}
        bad = {"calendardate": "2024-03-31", "reportperiod": "2024-03-31", "datekey": "2024-01-01"}
        df = _frame([{"ticker": "G", **good}, {"ticker": "B1", **bad}, {"ticker": "B2", **bad}])
        with pytest.raises(ValueError, match="행 2개"):
            validate_pit_frame(df)

    def test_timestamp_columns_accepted(self) -> None:
        df = pd.DataFrame(
            {
                "ticker": ["A"],
                "calendardate": [pd.Timestamp("2024-03-31")],
                "reportperiod": [pd.Timestamp("2024-03-31")],
                "datekey": [pd.Timestamp("2024-04-30")],
            }
        )
        validate_pit_frame(df)

    def test_missing_datekey_is_rejected(self) -> None:
        # PV-2: 예전에는 NaT < reportperiod 가 False 라 공시일 결측 행이 마지막 PIT 관문을 통과했다
        df = _frame(
            [
                {
                    "ticker": "A",
                    "calendardate": "2024-03-31",
                    "reportperiod": "2024-03-31",
                    "datekey": None,
                }
            ]
        )
        with pytest.raises(ValueError, match="결측"):
            validate_pit_frame(df)

    def test_missing_reportperiod_falls_back_to_calendar_tolerance(self) -> None:
        # PV-2: reportperiod 결측 행은 비교를 건너뛰지 않고 calendardate 92일 규칙으로 본다
        early = {"ticker": "E", "calendardate": "2024-06-30", "reportperiod": None}
        ok = {"ticker": "K", "calendardate": "2024-06-30", "reportperiod": None}
        df = _frame([{**early, "datekey": "2024-01-01"}, {**ok, "datekey": "2024-07-15"}])
        with pytest.raises(ValueError, match="행 1개"):
            validate_pit_frame(df)


class TestCalendarToleranceRule:
    def test_exactly_92_days_early_is_allowed(self) -> None:
        cal = pd.Timestamp("2024-06-30")
        df = _frame([{"ticker": "A", "calendardate": cal, "datekey": cal - pd.Timedelta(days=92)}])
        validate_pit_frame(df)

    def test_93_days_early_is_rejected(self) -> None:
        cal = pd.Timestamp("2024-06-30")
        df = _frame([{"ticker": "A", "calendardate": cal, "datekey": cal - pd.Timedelta(days=93)}])
        with pytest.raises(ValueError, match="92일"):
            validate_pit_frame(df)

    def test_unparseable_date_raises(self) -> None:
        df = _frame([{"ticker": "A", "calendardate": "2024-03-31", "datekey": "not-a-date"}])
        with pytest.raises(ValueError, match="not-a-date"):
            validate_pit_frame(df)

    def test_empty_frame_passes(self) -> None:
        df = pd.DataFrame(
            {
                "ticker": pd.Series([], dtype=object),
                "calendardate": pd.Series([], dtype="datetime64[ns]"),
                "datekey": pd.Series([], dtype="datetime64[ns]"),
            }
        )
        validate_pit_frame(df)
