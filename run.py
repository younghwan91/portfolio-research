#!/usr/bin/env python3
"""
Optimal Portfolio Management System - Main Entry Point

VAA (Vigilant Asset Allocation) 전략 기반 포트폴리오 관리 시스템
동적 VAA 선택 + Sharpe Ratio 기반 비중 최적화 지원

Usage:
    python run.py              # Interactive menu
    python run.py --cli        # Launch CLI
    python run.py --backtest   # Run dynamic backtest
    python run.py --optimize   # Run optimization
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from opt_portfolio.analysis.backtest import BacktestResult
    from opt_portfolio.analysis.optimizer import OptimizationResult

# 패키지 이름 `opt_portfolio` 로 import 한다 (A 3-8). 예전의 `src.opt_portfolio.*` 는 같은
# 코드를 두 번째 모듈 이름으로 올려서, 패키지 안의 `opt_portfolio.*` 절대 import 와 섞이면
# `config` 같은 모듈이 서로 다른 객체 두 개로 로드됐다. 설치하지 않고 레포 루트에서 바로
# 돌려도 되도록 이 파일 옆의 `src/` 를 경로 맨 앞에 둔다 — 설치본보다 이 체크아웃이 먼저다.
_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))


def launch_cli() -> None:
    """Launch the command line interface.

    한국어 대화형 메뉴(`opt_portfolio.ui.cli.main`)로 넘어간다. 그 메뉴의 종료는
    `sys.exit(0)` 이라 이 함수로 돌아오지 않는다.
    """
    print("\n💻 Launching CLI...")
    from opt_portfolio.ui.cli import main

    main()


def run_vaa_analysis() -> str:
    """Run VAA analysis directly.

    OU 예측을 켠 `VAAStrategy` 로 오늘 날짜 기준 ETF 를 고르고 결과를 출력한다.

    Returns:
        선택된 ETF 티커.
    """
    from datetime import date

    from opt_portfolio.strategies.vaa import VAAStrategy

    print("\n📊 Running VAA Analysis...")
    vaa = VAAStrategy(use_forecasting=True)
    result = vaa.select(date.today())

    print(f"\n🎯 Selected ETF: {result.selected_etf}")
    return result.selected_etf


def run_dynamic_backtest() -> BacktestResult:
    """Run dynamic VAA backtest with default weights.

    기간(년)을 입력받고(빈 입력·숫자가 아니면 15), 원하면 자산 곡선 그래프를 띄운다.

    Returns:
        동적 VAA 백테스트 결과.
    """
    from opt_portfolio.analysis.backtest import BacktestEngine

    print("\n📈 Running Dynamic VAA Backtest...")
    engine = BacktestEngine()

    # Get user input for years
    try:
        years_input = input("Enter backtest period in years (default 15): ").strip()
        years = int(years_input) if years_input else 15
    except ValueError:
        years = 15

    result = engine.run_dynamic_vaa_backtest(years=years)

    # Optionally plot
    show_plot = input("\nShow equity curve plot? (y/n, default n): ").strip().lower()
    if show_plot == "y":
        engine.plot_results({"Dynamic VAA": result})

    return result


def run_optimized_backtest() -> tuple[BacktestResult, OptimizationResult]:
    """Run backtest with Sharpe Ratio optimization.

    기간(년)을 입력받고(빈 입력·숫자가 아니면 15), 최적화 요약을 출력한 뒤 원하면 자산 곡선
    그래프를 띄운다.

    Returns:
        (최적 비중으로 돌린 백테스트 결과, Sharpe 최적화 결과).
    """
    from opt_portfolio.analysis.backtest import BacktestEngine

    print("\n🔬 Running Optimized Backtest...")
    print("This will find the optimal portfolio weights based on Sharpe Ratio.")

    engine = BacktestEngine()

    # Get user input for years
    try:
        years_input = input("Enter backtest period in years (default 15): ").strip()
        years = int(years_input) if years_input else 15
    except ValueError:
        years = 15

    result, opt_result = engine.run_optimized_backtest(years=years)

    print("\n" + opt_result.get_summary())

    # Optionally plot
    show_plot = input("\nShow equity curve plot? (y/n, default n): ").strip().lower()
    if show_plot == "y":
        engine.plot_results({"Optimized VAA": result})

    return result, opt_result


def run_strategy_comparison() -> dict[str, BacktestResult]:
    """Run comparison of different VAA strategies.

    기간(년)을 입력받고(빈 입력·숫자가 아니면 15), 원하면 전략별 비교 그래프를 띄운다.

    Returns:
        전략 이름 → 백테스트 결과.
    """
    from opt_portfolio.analysis.backtest import BacktestEngine

    print("\n📊 Running VAA Strategy Comparison...")
    engine = BacktestEngine()

    try:
        years_input = input("Enter backtest period in years (default 15): ").strip()
        years = int(years_input) if years_input else 15
    except ValueError:
        years = 15

    results = engine.run_vaa_backtest(years=years)

    # Plot comparison
    show_plot = input("\nShow comparison plot? (y/n, default n): ").strip().lower()
    if show_plot == "y":
        engine.plot_results(results)

    return results


def plot_momentum() -> None:
    """Plot momentum history.

    공격(1) 또는 방어(그 외 입력) 자산군과 조회 기간(년, 기본 2)을 입력받아 모멘텀 점수를
    matplotlib 창에 그린다. 기간 입력이 숫자가 아니면 `int()` 의 `ValueError` 가 그대로 난다.
    """
    from datetime import date, timedelta

    import matplotlib.pyplot as plt

    from opt_portfolio.config import ASSETS
    from opt_portfolio.strategies.momentum import MomentumAnalyzer

    print("\n📉 VAA MOMENTUM HISTORY")
    print("-" * 40)

    print("1. Aggressive Assets (SPY, EFA, EEM, AGG)")
    print("2. Protective Assets (LQD, IEF, SHY)")

    choice = input("Choose (1-2): ").strip()

    tickers = list(ASSETS.AGGRESSIVE_TICKERS) if choice == "1" else list(ASSETS.PROTECTIVE_TICKERS)
    title = "Aggressive" if choice == "1" else "Protective"

    years = int(input("History in years (default 2): ") or "2")

    analyzer = MomentumAnalyzer()
    end_date = date.today()
    start_date = end_date - timedelta(days=years * 365)

    momentum_df = analyzer.calculate_historical_momentum(tickers, start_date, end_date)

    if not momentum_df.empty:
        plt.figure(figsize=(12, 6))
        for col in momentum_df.columns:
            plt.plot(momentum_df.index, momentum_df[col], label=col, linewidth=2)

        plt.axhline(y=0, color="k", linestyle="-", alpha=0.3)
        plt.title(f"{title} Assets Momentum History")
        plt.xlabel("Date")
        plt.ylabel("Momentum Score")
        plt.legend()
        plt.grid(True, alpha=0.3)
        plt.tight_layout()
        plt.show()
    else:
        print("No data available.")


def cache_management() -> None:
    """Cache management menu.

    전역 캐시의 통계 보기, 전체 삭제(`yes` 확인), DB 최적화 중 하나를 실행한다.
    """
    from opt_portfolio.core.cache import get_cache

    print("\n💾 CACHE MANAGEMENT")
    print("-" * 40)
    print("1. View statistics")
    print("2. Clear all")
    print("3. Optimize")

    choice = input("Choose (1-3): ").strip()
    cache = get_cache()

    if choice == "1":
        stats = cache.get_cache_stats()
        if stats.empty:
            print("No cached data.")
        else:
            print(stats.to_string())
    elif choice == "2":
        if input("Clear ALL? (yes/no): ").lower() == "yes":
            cache.clear_cache()
    elif choice == "3":
        cache.optimize()


def main() -> None:
    """Main entry point with menu.

    로깅이 아직 설정되지 않았으면 INFO 수준·메시지만 출력하도록 설정한다 — 백테스트·VAA 의
    진행 메시지가 `logger.info` 로 나가므로 이게 없으면 화면에 보이지 않는다. 이미 핸들러가
    있으면 `basicConfig` 는 아무것도 하지 않는다.

    `--cli`·`--backtest`·`--optimize` 중 하나가 있으면 그 작업만 하고 끝낸다. 플래그가 없으면
    영문 대화형 메뉴를 종료(8)까지 반복한다.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Optimal Portfolio Management System")
    parser.add_argument("--cli", action="store_true", help="Launch CLI")
    parser.add_argument("--backtest", action="store_true", help="Run dynamic backtest")
    parser.add_argument("--optimize", action="store_true", help="Run optimization")
    args = parser.parse_args()

    if args.cli:
        launch_cli()
        return

    if args.backtest:
        run_dynamic_backtest()
        return

    if args.optimize:
        run_optimized_backtest()
        return

    print("\n" + "=" * 60)
    print("🚀 OPTIMAL PORTFOLIO MANAGEMENT SYSTEM")
    print("   VAA Strategy with Dynamic Selection & Weight Optimization")
    print("=" * 60)

    while True:
        print("\nChoose an option:")
        print("1. 💻 Launch CLI")
        print("2. 📊 Quick VAA Analysis")
        print("3. 📈 Run Dynamic VAA Backtest")
        print("4. 🔬 Run Optimized Backtest (Sharpe Ratio)")
        print("5. 📉 Compare VAA Strategies")
        print("6. 📊 Plot Momentum History")
        print("7. 💾 Cache Management")
        print("8. ❌ Exit")

        choice = input("\nEnter choice (1-8): ").strip()

        if choice == "1":
            launch_cli()
        elif choice == "2":
            run_vaa_analysis()
        elif choice == "3":
            run_dynamic_backtest()
        elif choice == "4":
            run_optimized_backtest()
        elif choice == "5":
            run_strategy_comparison()
        elif choice == "6":
            plot_momentum()
        elif choice == "7":
            cache_management()
        elif choice == "8":
            print("\n👋 Goodbye!")
            break
        else:
            print("Invalid choice.")


if __name__ == "__main__":
    main()
