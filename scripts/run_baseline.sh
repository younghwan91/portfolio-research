#!/bin/sh
# 정직한 기준선(#145)으로 전략 구성 35개를 다시 잰다 — 15·50bps 두 번씩, 한 프로세스에서 순차로.
#
# 기준선: 시점 기준 유니버스(지수 설정은 그날의 S&P 500 구성종목, 밴드 설정은 스토어에서 유도한
# 후보 — 고정 목록 파일 없음), 타이밍 오버레이 t+1 체결, 실적 사유 폐지 −30%. 비용은 설정과
# 무관하게 --slippage-bps 로 맞춘다(설정의 0bps 는 실현되지 않는 값이다).
#
# 프로토콜은 하나다: grid · 폴드당 3시도(space_small) · 학습 5년 · Calmar · 데이터 08-14 까지.
# 원래 35개는 프로토콜이 제각각이었다(19폴드·24폴드, bayesian·grid). 구성의 차이가 프로토콜
# 차이 그 자체인 것만 그 인자를 남긴다 — 학습 10년(lean_timed·quantus_timed), 롤링 5년(roll5),
# 앙상블(quantus_ens3), Sharpe 목적(lean_sharpe), 비중 탐색(quantus_w·aggressive).
#
#   STORE=~/data/us_micro.remeasure.duckdb nohup sh scripts/run_baseline.sh > ~/data/logs/baseline-2026-12/queue.log 2>&1 &
#
# 몇 개만: JOBS="lean_timed_train5 quantus_train5" sh scripts/run_baseline.sh
set -u

REPO=$(cd "$(dirname "$0")/.." && pwd)
STORE=${STORE:-$HOME/data/us_micro.remeasure.duckdb}
RESULTS=${RESULTS:-$HOME/data/results/baseline-2026-12}
LOGS=${LOGS:-$HOME/data/logs/baseline-2026-12}
END=${END:-2026-08-14}
COSTS=${COSTS:-"15 50"}
JOBS=${JOBS:-}
C=$REPO/configs
mkdir -p "$RESULTS" "$LOGS"

if ! uv run --project "$REPO" python "$REPO/scripts/ensure_benchmark.py" \
        --store "$STORE" --check-only; then
    echo "!!! 벤치마크가 없어 배치를 시작하지 않는다."
    exit 1
fi

run() {
    name=$1
    config=$2
    shift 2
    if [ -n "$JOBS" ]; then
        case " $JOBS " in
            *" $name "*) ;;
            *) return ;;
        esac
    fi
    for bps in $COSTS; do
        out="$RESULTS/oos_${name}_${bps}.json"
        log="$LOGS/opt_${name}_${bps}.log"
        if [ -f "$out" ]; then
            echo "건너뜀 (이미 있음): ${name}_${bps}"
            continue
        fi
        echo "=== ${name}_${bps} 시작 $(date +%H:%M:%S) ==="
        /usr/bin/time -v uv run --project "$REPO" opt-factor optimize \
            --store "$STORE" --config "$config" --space "$C/space_small.json" \
            --method grid --trials 3 --min-train-years 5 --objective calmar \
            --end "$END" --slippage-bps "$bps" --out "$out" "$@" > "$log" 2>&1
        status=$?
        if [ "$status" -ne 0 ]; then
            echo "!!! ${name}_${bps} 실패 (종료코드 $status) — $log"
        else
            grep -E "^후보 유니버스|OOS Sharpe|Deflated|Maximum resident|Elapsed" "$log"
        fi
    done
}

# 대형주 — 시점 기준 S&P 500
run lean_timed_train5 "$C/strategy_lean_timed.json"
run lean_timed_slip50 "$C/strategy_lean_timed_slip50.json"
run lean_timed "$C/strategy_lean_timed.json" --min-train-years 10
run lean_calmar "$C/strategy_lean.json"
run lean_sharpe "$C/strategy_lean.json" --objective sharpe
run lean_vw "$C/strategy_lean_vw.json"
run aggressive "$C/strategy_aggressive.json" --space "$C/space_aggressive.json" --method random
run returns "$C/strategy.json"
# 초소형 밴드 — 스토어에서 유도한 후보
run quantus_train5 "$C/strategy_quantus_timed.json"
run quantus_timed "$C/strategy_quantus_timed.json" --min-train-years 10
run quantus "$C/strategy_quantus.json"
run quantus_ens3 "$C/strategy_quantus_timed.json" --ensemble 3
run quantus_w "$C/strategy_quantus_timed.json" --space "$C/space_smallw.json"
run roll5 "$C/strategy_quantus_timed.json" --train-window 5
run quantus_regime "$C/strategy_quantus_regime.json"
run quantus_sectorcap "$C/strategy_quantus_sectorcap.json"
run quantus_voltarget "$C/strategy_quantus_voltarget.json"
run volonly "$C/strategy_volonly.json"
run select "$C/strategy_select.json"
run select_residual "$C/strategy_select_residual.json"
run cost_slip50 "$C/strategy_cost_slip50.json"
run cost_slip150 "$C/strategy_cost_slip150.json"
run cost_guards "$C/strategy_cost_guards.json"
run band_8_150 "$C/strategy_band_8_150.json"
run band_10_120 "$C/strategy_band_10_120.json"
run band_15_180 "$C/strategy_band_15_180.json"
run band_25_300 "$C/strategy_band_25_300.json"
run band_down06 "$C/strategy_band_down06.json"
run band_down04 "$C/strategy_band_down04.json"
run band_cap_half "$C/strategy_band_cap_half.json"
run band_down06_guards "$C/strategy_band_down06_guards.json"
# 소형·중형 밴드
run micro "$C/strategy_micro.json"
run small_agg "$C/strategy_small_agg.json"
run mid_calmar "$C/strategy_mid.json"
run midD "$C/strategy_mid_dfactors.json"
echo "전체 완료 $(date +%H:%M:%S)"
