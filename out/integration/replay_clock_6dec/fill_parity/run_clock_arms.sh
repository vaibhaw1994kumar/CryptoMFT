#!/bin/bash
# Fill parity, both clock arms (owner 6 Dec "Wait for parity"): after the paper hour of run_fill_parity.sh, match paper's fills against the replay with the clock OFF (as profiled, run/replay, written by
# the parity command) and ON (session_monotonic_clock), by step11's rule (within 1 s on venue, side, quantity and price). No new logic: batch_backtest parity --from-recording + step11_paper_clock.py.
# Runs in the fill-parity folder. Exits if the paper hour gave up (NOT_QUIET) or failed. Disk guard 4 GB. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python
log() { echo "$(date -u +%FT%TZ) arms: $*" >> $D/status.txt; }
until [ -f $D/done.txt ] || [ -f $D/NOT_QUIET ]; do sleep 300; done
[ -f $D/NOT_QUIET ] && { log "paper hour not run (NOT_QUIET); nothing to do"; touch $D/arms_done.txt; exit 3; }
grep -q "parity rc=0" $D/status.txt || { log "paper hour failed; nothing to do"; touch $D/arms_done.txt; exit 4; }
[ -d $D/run/live/a2 ] && [ -d $D/run/replay ] || { log "missing run/live/a2 or run/replay"; touch $D/arms_done.txt; exit 5; }
FREE=$(df -k ~ | awk 'NR==2{print $4}'); [ "$FREE" -lt 4194304 ] && { log "STOPPED: free $FREE kB < 4 GB"; touch $D/arms_done.txt; exit 6; }
DATE=$(date -u -d "$(head -1 $D/host_at_start.txt)" +%F)
cd $D/stage/crypto_MFT_arb_platform
PYTHONPATH=src $PY -B -m new_backtest.batch_backtest parity perp_perp_maker_taker_v1_20 $D/clockon --minutes 60 --date $DATE --from-recording $D/run/live/a2 \
  --set session_monotonic_clock=true --case monotonic_clock_on > $D/clockon.out 2>&1; log "clock-on replay rc=$?"
PYTHONPATH=src $PY -B $D/stage/tools/step11_paper_clock.py $D/run $DATE $D/match_on $D/clockon/replay --profile perp_perp_maker_taker_v1_20 --rpi-from-profile > $D/match_on.out 2>&1; log "match_on rc=$?"
PYTHONPATH=src $PY -B $D/stage/tools/step11_paper_clock.py $D/run $DATE $D/match_off $D/run/replay --profile perp_perp_maker_taker_v1_20 --rpi-from-profile > $D/match_off.out 2>&1; log "match_off rc=$?"
touch $D/arms_done.txt
