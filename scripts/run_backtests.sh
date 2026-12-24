#!/bin/sh
# 풀 히스토리 walk-forward 를 **한 프로세스에서 순차로** 돌린다.
#
# 왜 이렇게 쓰는가: 이전에는 `pgrep 이 비면 시작` 형태의 대기자를 여러 개
# 걸어두었는데, 대기자 둘이 같은 조건을 동시에 만족해 **같은 작업을 두 번**
# 띄웠다. 15GB 머신에서 8.5GB 짜리 프로세스가 둘이 되어 OOM 으로 죽었다
# (2026-08-15, 커널 로그 01:01·02:05 두 건).
#
# 대기 조건을 검사하지 않는 것이 요점이다. `;` 로 이은 한 줄은 정의상
# 순차 실행이고, 경쟁할 상대가 없다.
#
#   nohup sh scripts/run_backtests.sh > ~/data/logs/queue.log 2>&1 &
#
# 몇 개만: JOBS="eplan15_0814 eplan50_0814" RESULTS=... sh scripts/run_backtests.sh
set -u

REPO=$(cd "$(dirname "$0")/.." && pwd)
STORE=${STORE:-$HOME/data/us_micro.duckdb}
UNIVERSE=${UNIVERSE:-$HOME/data/universe_quantus.txt}
# 산출물은 처음부터 제 자리에 떨어뜨린다.
#
# 예전에는 둘 다 `$HOME/data` 최상위였고, `~/data/README.md` 는 "끝난 뒤
# logs/·results/ 로 옮긴다" 고 적어두었다. 그 이사를 아무도 하지 않아
# 최상위에 58개가 쌓였다 (2026-08-17 정리). 사람이 나중에 하기로 한
# 정리는 하지 않게 된다 — 애초에 옮길 일이 없게 만든다.
RESULTS=${RESULTS:-$HOME/data/results}
LOGS=${LOGS:-$HOME/data/logs}
mkdir -p "$RESULTS" "$LOGS"
# 전략 설정은 저장소 밖에도 한 벌 있다. 지금은 40개 중 33개가 저장소의
# `configs/` 와 바이트 단위로 같다 — 감출 이유가 없어진 뒤로도(전부 공개,
# `configs/README.md`) 사본이 남은 것이다. 저장소 쪽을 쓰려면
# CONFIGS=$REPO/configs 로 넘긴다.
CONFIGS=${CONFIGS:-$HOME/data/configs}
# 대형주 E안(역대 S&P500) 유니버스. 위 UNIVERSE 는 초소형 계열 기본값이다.
UNIVERSE_SP500=${UNIVERSE_SP500:-$HOME/data/universe_sp500_ever.txt}
# 고를 작업 이름(공백 구분). 비우면 아래 목록 전부를 순서대로 돈다.
#
# 새 결과 디렉터리(RESULTS=...)로 몇 개만 다시 재야 할 때가 있다(#100 재측정).
# "이미 있으면 건너뜀" 만으로는 그게 안 된다 — 빈 디렉터리면 목록 전부가 돈다.
JOBS=${JOBS:-}

# 시작 전에 벤치마크를 확인한다. 없으면 여기서 죽어야 한다.
#
# 두 번 당했다. 벌크 동기화가 `prices` 를 SEP 로 재구축하면 SFP 에 있는 SPY 가
# 사라지는데, 그 사실을 **몇 시간짜리 큐가 시작하고 나서야** 알았다
# (2026-08-15 band_8_150, 2026-08-16 cost_guards·band_8_150·roll5 3연속).
# 실패는 시끄러웠지만 너무 늦게 시끄러웠다 — 검사를 앞으로 당긴다.
if ! uv run --project "$REPO" python "$REPO/scripts/ensure_benchmark.py" \
        --store "$STORE" --check-only; then
    echo "!!! 벤치마크가 없어 배치를 시작하지 않는다."
    echo "    uv run python scripts/ensure_benchmark.py --store $STORE"
    exit 1
fi

FAILED=""
KNOWN=""
run() {
    name=$1
    KNOWN="$KNOWN $name"
    config=$2
    shift 2
    if [ -n "$JOBS" ]; then
        case " $JOBS " in
            *" $name "*) ;;
            *) return ;;
        esac
    fi
    if [ -f "$RESULTS/oos_$name.json" ]; then
        echo "건너뜀 (이미 있음): $name"
        return
    fi
    echo "=== $name 시작 $(date +%H:%M:%S) ==="
    # 최대 RSS 를 로그 끝에 남긴다. 폴드별 로그의 RSS 는 그 순간 값이라
    # 적재 단계의 정점을 놓친다 (#100: 성능 수정 B-5~B-11 의 메모리 증거).
    # RUSAGE_CHILDREN 은 기다린 자손 전부를 세므로 `uv run` 아래 python 도 잡힌다.
    timer=""
    if [ -x /usr/bin/time ]; then
        timer="/usr/bin/time -v"
    fi
    $timer uv run --project "$REPO" opt-factor optimize \
        --store "$STORE" --config "$config" \
        --space "$CONFIGS/space_small.json" \
        --tickers-file "$UNIVERSE" \
        --method grid --trials 3 --min-train-years 5 --objective calmar \
        --out "$RESULTS/oos_$name.json" "$@" > "$LOGS/opt_$name.log" 2>&1
    status=$?
    # 실패를 조용히 넘기지 않는다 — 이 저장소의 지배적 실패 유형이다.
    # OOM 킬은 종료코드 137 로 온다. 이걸 안 보면 다음 작업이 시작되면서
    # "돌고 있다" 는 인상만 남고 결과 파일이 없다는 사실은 몇 시간 뒤에 안다.
    if [ "$status" -ne 0 ]; then
        echo "!!! $name 실패 (종료코드 $status) — $LOGS/opt_$name.log 확인"
        FAILED="$FAILED $name"
    else
        grep -E "Deflated|OOS Sharpe|Maximum resident" "$LOGS/opt_$name.log"
    fi
    echo "=== $name 종료 $(date +%H:%M:%S) ==="
}

# 2026-08-16 배치 — 07-experiment-log §5.5 의 현실적 비용 검증.
#
# 순서에 의도가 있다. 비용 3건을 먼저 돌린다: 슬리피지만 올리는 것과 유동성
# 필터까지 켜는 것을 **따로** 재야 기여를 나눌 수 있고, 셋 중 `cost_guards` 가
# 이 저장소에서 가장 중요한 실험이기 때문이다 — 무너지면 알파가 거래 불가능한
# 종목에만 있었다는 뜻이다.
#
# 뒤의 둘은 어젯밤 미완으로 남은 것이다. band_8_150 은 SPY 가 아직 적재되기
# 전(21:45)에 시작해 벤치마크 없음으로 죽었고, roll5 는 로그가 0바이트다.
run cost_slip50 "$CONFIGS/strategy_cost_slip50.json"
run cost_slip150 "$CONFIGS/strategy_cost_slip150.json"
run cost_guards "$CONFIGS/strategy_cost_guards.json"
run band_8_150 "$CONFIGS/strategy_band_8_150.json"
run roll5 "$CONFIGS/strategy_quantus_timed.json" --train-window 5

# 아래쪽 사다리 — 밴드를 올리면 무너진다는 §3.4 의 반대편.
#
# **예상을 먼저 적는다: 셋 다 백테스트 성과가 오를 것이다.** 그리고 그 개선은
# 이 저장소에서 가장 못 믿을 숫자다. `universe/filters.py` 가 하한을 "선택이
# 아니라 방어" 라고 적어둔 이유가 이것이고(Hou·Xue·Zhang 2020), 체결 불가능한
# 초소형이 극단 분위수를 채우면 균등가중 백테스트는 조용히 부풀려진다.
#
# 그래서 `band_down06_guards` 가 이 묶음의 존재 이유다 — 같은 밴드를 방어
# 켠 채로 돌린다. 켜고도 남으면 진짜고, 켜면 사라지면 위 셋은 신기루다.
# 방어 없는 셋만 돌리고 "더 좋다" 고 적는 것이 정확히 §2.2 가 저지른 실수다.
run band_down06 "$CONFIGS/strategy_band_down06.json"
run band_down04 "$CONFIGS/strategy_band_down04.json"
run band_cap_half "$CONFIGS/strategy_band_cap_half.json"
run band_down06_guards "$CONFIGS/strategy_band_down06_guards.json"

# v2 후보 — 방어를 켜고도 살아남는 밴드가 있는가 (§5.7).
#
# 채택 밴드는 방어를 켜면 후보가 목표 보유 수를 밑돌 만큼 줄어든다.
# 위로 올릴수록 거래 가능한 종목은 늘지만 알파는 사라진다 — ×3 부터 DSR 이
# 관문 아래다. **겹치는 구간은 ×1.6~×2 뿐**이고, 그 둘을 방어 켠 채로 잰다.
#
# 두 조건의 DSR 0.999 는 **방어를 끈 상태의 값**이다. 켜면 유니버스도 수익도
# 달라지므로 추론하지 않고 실제로 돌린다.
run v2_band16_guards "$CONFIGS/strategy_v2_band16_guards.json"
run v2_band20_guards "$CONFIGS/strategy_v2_band20_guards.json"
# 2026-12 재측정 (#100) — 감사 수정 뒤 E안의 공식 성과를 다시 잰다.
#
# 두 구간을 따로 잰다. `_0814` 는 게시 수치와 **같은 구간**(데이터 2026-08-14 까지)
# 이라 차이를 수정 탓으로 돌릴 수 있고, `_full` 은 스토어 끝(2026-09-10)까지다.
# 설정은 저장소 `configs/` 의 것을 쓴다(CONFIGS=$REPO/configs 로 넘긴다).
# `--tickers-file` 을 한 번 더 넘기면 argparse 는 마지막 값을 쓴다 — 위 기본
# 유니버스를 E안의 역대 S&P500 으로 바꾸는 방법이다.
run eplan15_0814 "$CONFIGS/strategy_lean_timed.json" \
    --tickers-file "$UNIVERSE_SP500" --end 2026-08-14
run eplan50_0814 "$CONFIGS/strategy_lean_timed_slip50.json" \
    --tickers-file "$UNIVERSE_SP500" --end 2026-08-14
run eplan15_full "$CONFIGS/strategy_lean_timed.json" --tickers-file "$UNIVERSE_SP500"
run eplan50_full "$CONFIGS/strategy_lean_timed_slip50.json" --tickers-file "$UNIVERSE_SP500"
# 오타 난 JOBS 이름은 아무것도 돌리지 않고 "완료" 로 끝났다.
for job in $JOBS; do
    case " $KNOWN " in
        *" $job "*) ;;
        *) echo "!!! 모르는 작업 이름: $job"; FAILED="$FAILED $job" ;;
    esac
done
if [ -n "$FAILED" ]; then
    echo "!!! 실패:$FAILED ($(date +%H:%M:%S))"
    exit 1
fi
echo "전체 완료 $(date +%H:%M:%S)"
