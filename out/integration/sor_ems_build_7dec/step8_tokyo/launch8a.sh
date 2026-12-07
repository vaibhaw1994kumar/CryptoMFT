#!/bin/bash
# Step 8a launcher (Tokyo). Verifies the frozen folder, then WAITS until the runs named in WAIT (files that must exist) are finished, prints the host state the VM rules ask for, and runs the arms
# detached, starting one only while fewer than N replays run ON THE WHOLE HOST (so it shares the CPUs with a queue that is still running). Fixed arms run once; the enforce arms run twice.
# Usage: launch8a.sh <frozen folder> <folder with the 3 Dec funding files> "<files to wait for>" [N=8]
D=$1; F3=$2; WAITFOR=$3; N=${4:-8}; cd $D || exit 2
sha256sum -c manifest.sha256 --quiet || { echo SHA_FAIL; exit 3; }
[ -d code ] || { mkdir code && tar xzf code.tgz -C code; } || exit 4
echo SHA_OK; cat heads.txt
cat > $D/queue.sh <<Q
#!/bin/bash
export W=$D F3=$F3
for f in $WAITFOR; do while [ ! -e \$f ]; do sleep 60; done; done
echo "start \$(date -u)  cpus \$(nproc)  load \$(cut -d' ' -f1-3 /proc/loadavg)  mem_avail_mb \$(awk '/MemAvailable/ {print int(\$2/1024)}' /proc/meminfo)  disk_free \$(df -h ~ | awk 'NR==2{print \$4}')  running replays: \$(pgrep -fc 'batch_backtest session|run_obs.py')"
run() { bash $D/run_step8a.sh "\$1" "\$2" "\$3"; }
bash $D/run_step8a.sh 29 measure x; bash $D/run_step8a.sh 30 measure x
slots() { sleep 8; while [ "\$(pgrep -fc 'batch_backtest session')" -ge $N ]; do sleep 15; done; }
# short arms first (180 minutes each), then the whole-recording arms
for mode in fixed enforce enforce_r2; do for day in 29 30; do for stress in thin_book stressed; do slots; run \$day \$stress \$mode & done; done; done
for day in 29 30; do slots; run \$day s2_stressed fixed & done
for mode in fixed enforce enforce_r2; do slots; run 3v rotation \$mode & done
wait; date -u > $D/all.done
Q
setsid nohup bash $D/queue.sh > $D/queue.log 2>&1 < /dev/null &
sleep 2; echo "queue pid $!"; date -u
