#!/bin/bash
# Short-lived launcher, Singapore VM (6 Dec, user: "run them on the Singapore VM instead"). Same frozen code (heads.txt) and inputs as the Tokyo folder; the VWAP profile JSON was
# built on Tokyo (29 + 30 Oct prints are only there) and copied. Recording: rec3v parts 1-400 + its root files (2 Dec 19:33 - 22:48 UTC; the 90-minute cut ends about 21:03), copied from Tokyo:
# the replay reads parts in order and stops at the cut, keepalive notes are off, so the parts after 400 are never read. Interpreter: /opt/cryptomft/venv/bin/python, used only as an
# interpreter (never its packages, service or folder). Memory guard 700 MB (the host has 3.8 GB and runs the owner's service). Two arms at a time (2 CPUs).
D=$1; cd $D || exit 2
sha256sum -c manifest.sha256 --quiet || { echo SHA_FAIL; exit 3; }
tar xzf code.tgz 2>/dev/null || exit 4
echo SHA_OK
cat > $D/queue.sh <<'Q'
#!/bin/bash
export PY=/opt/cryptomft/venv/bin/python REC=$RDIR/rec3v_first400 MINMEM_KB=700000
D=$RDIR
bash $D/run_fix.sh r_fix 90 & bash $D/run_fix.sh fixed_ctl 90 & wait
bash $D/run_fix.sh r_fix_sweepoff 90 & bash $D/run_fix.sh vwap 90 & wait
date -u > $D/all.done
Q
RDIR=$D setsid nohup bash $D/queue.sh > $D/queue.log 2>&1 < /dev/null &
sleep 15; pgrep -af "run_fix|run_obs_ems" | cut -c1-120; free -m | head -2; df -h / | tail -1; date -u
