#!/bin/bash
# Short-lived launcher (owner 6 Dec open items rerun): verify the frozen folder, build the VWAP profile from EARLIER days (29 + 30 Oct prints, BYBIT + BINANCE; OKX missing),
# then run the arms two at a time, detached (setsid + nohup). Leaves ~/cmft and recorder folders untouched.
D=$1; cd $D || exit 2
sha256sum -c manifest.sha256 --quiet || { echo SHA_FAIL; exit 3; }
tar xzf code.tgz || exit 4
echo SHA_OK
export RDIR=$D
cat > $D/queue.sh <<'Q'
#!/bin/bash
D=$RDIR; PY=~/cmft/venv/bin/python
nice -n 10 $PY -I $D/vwap_profile.py $D/code/crypto_MFT_arb_platform/src $D/vwap_profile_29_30oct.json 300 \
  ~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42 ~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9 > $D/vwap_profile.log 2>&1
bash $D/run_fix.sh r_fix 90 & bash $D/run_fix.sh fixed_ctl 90 & wait
bash $D/run_fix.sh r_fix_sweepoff 90 & bash $D/run_fix.sh vwap 90 & wait
date -u > $D/all.done
Q
setsid nohup bash $D/queue.sh > $D/queue.log 2>&1 < /dev/null &
sleep 5; pgrep -af "queue.sh|vwap_profile" | cut -c1-120; df -h / | tail -1; date -u
