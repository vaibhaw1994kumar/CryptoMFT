#!/bin/bash
# Step 2 launcher (Tokyo). Verifies the frozen folder, prints the host state the VM rules ask for, then runs the arms N at a time, detached. Usage: launch.sh <frozen folder> [N=4]
D=$1; N=${2:-4}; cd $D || exit 2
sha256sum -c manifest.sha256 --quiet || { echo SHA_FAIL; exit 3; }
[ -d code ] || { mkdir code && tar xzf code.tgz -C code; } || exit 4
echo SHA_OK; cat heads.txt
echo "cpus $(nproc)  load $(cut -d' ' -f1-3 /proc/loadavg)  mem_avail_mb $(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)  disk_free $(df -h ~ | awk 'NR==2{print $4}')"
echo "running replays: $(pgrep -fc 'batch_backtest session|run_obs.py')"
cat > $D/queue.sh <<Q
#!/bin/bash
export W=$D
run() { bash $D/run_step2.sh "\$1" "\$2"; }
slots() { while [ "\$(jobs -rp | wc -l)" -ge $N ]; do sleep 15; done; }
for day in 29 30; do
  for arm in off all_on on_1c on_1e on_1f on_1b on_3 p_off p_1a p_1g_amend off_r2 all_on_r2 faults_stressed faults_realistic thin_book; do slots; run \$day \$arm & done
done
slots; run 30 p_vwap_sessions &
[ -s $D/vwap_shares_29oct.json ] && { slots; run 30 p_vwap_shares & }
wait; date -u > $D/all.done
Q
setsid nohup bash $D/queue.sh > $D/queue.log 2>&1 < /dev/null &
sleep 3; echo "queue pid $!"; date -u
