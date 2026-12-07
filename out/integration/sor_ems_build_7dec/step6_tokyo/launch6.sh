#!/bin/bash
# Step 6 launcher (Tokyo). Verifies the frozen folder, dry-runs both days for 2 minutes of data (a start-up refusal shows now, not after hours), prints the host state the VM rules ask for,
# then runs the four held-out replays detached, starting one only while fewer than N replays run on the whole host. Usage: launch6.sh <frozen folder> <3 Dec funding folder> [N=8] [TAB TSHA]
D=$1; F3=$2; N=${3:-8}; TAB=${4:-5ms}; TSHA=${5:-4e3baf5f579d626fb8d0f40555463234f7f8f9a5abb0b2cb7b5d0fec997ba84d}; SUF=; [ "$TAB" = 5ms ] || SUF=_$TAB; cd $D || exit 2
sha256sum -c manifest.sha256 --quiet || { echo SHA_FAIL; exit 3; }
[ -d code ] || { mkdir code && tar xzf code.tgz -C code 2>/dev/null; } || exit 4
echo SHA_OK; cat heads.txt
export W=$D F3=$F3 TAB=$TAB TSHA=$TSHA
for day in 30 3v; do bash $D/run_step6.sh $day r1 2; echo "dry $day: $(cat $D/dry_${day}_r1$SUF.done) $(tail -c 300 $D/dry_${day}_r1$SUF.err | tr '\n' ' ')"; grep -q "rc=0" $D/dry_${day}_r1$SUF.done || { echo DRY_FAIL; exit 5; }; done
cat > $D/queue.sh <<Q
#!/bin/bash
export W=$D F3=$F3 TAB=$TAB TSHA=$TSHA
echo "start \$(date -u)  cpus \$(nproc)  load \$(cut -d' ' -f1-3 /proc/loadavg)  mem_avail_mb \$(awk '/MemAvailable/ {print int(\$2/1024)}' /proc/meminfo)  disk_free \$(df -h ~ | awk 'NR==2{print \$4}')  running replays: \$(pgrep -fc 'batch_backtest session')"
slots() { sleep 8; while [ "\$(pgrep -fc 'batch_backtest session')" -ge $N ]; do sleep 15; done; }
for run in r1 r2; do for day in 30 3v; do slots; bash $D/run_step6.sh \$day \$run & done; done
wait; date -u > $D/all.done
Q
setsid nohup bash $D/queue.sh > $D/queue.log 2>&1 < /dev/null &
sleep 2; echo "queue pid $!"; date -u
