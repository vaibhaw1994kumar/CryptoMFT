#!/bin/zsh
# Part C G1 (1 Dec): the full suite once, on a FROZEN copy of crypto_MFT_arb_platform (scratchpad), so the build session's later edits cannot change what is measured.
# The copy's parent holds read-through symlinks to every other Newproject entry (out, data, discarded, ...), so tests that read ../out or ../data resolve as in the working tree.
# The core repo .git (src/crypto_stat_arb/.git, 31 MB) is COPIED, so the frozen core keeps its own git state. Any new failure is re-run on the working tree before it is attributed.
# The copy includes whatever the build session had uncommitted at copy time (recorded in frozen_core_status.txt).
set -e
SP=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/7aea8909-3333-4423-bb64-a9ee66f3af2f/scratchpad/g1root
G=/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partC/gates
NP=/Users/vaibhav/Documents/Newproject
rm -rf $SP; mkdir -p $SP
for e in $NP/* $NP/.[!.]*; do n=$(basename "$e"); [ "$n" = crypto_MFT_arb_platform ] && continue; ln -s "$e" "$SP/$n"; done          # the outer .git too (read-through), for tests that read git identity
rsync -a --exclude _backups --exclude data --exclude runs --exclude __pycache__ --exclude .pytest_cache $NP/crypto_MFT_arb_platform/ $SP/crypto_MFT_arb_platform/
ln -s $NP/crypto_MFT_arb_platform/data $SP/crypto_MFT_arb_platform/data
ln -s $NP/crypto_MFT_arb_platform/runs $SP/crypto_MFT_arb_platform/runs
date > $G/frozen_at.txt
git -C $NP/crypto_MFT_arb_platform/src/crypto_stat_arb status --short > $G/frozen_core_status.txt 2>&1
git -C $NP status --short crypto_MFT_arb_platform > $G/frozen_outer_status.txt 2>&1
(cd $SP/crypto_MFT_arb_platform && find src tests scripts profiles config -type f -not -path '*/__pycache__/*' -print0 | sort -z | xargs -0 shasum -a 256 > $G/frozen_tree.sha256)
cd $SP/crypto_MFT_arb_platform
PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > $G/g1_pytest.log 2>&1 || true
python3.12 scripts/compare_baselines.py tests $G/g1_pytest.log > $G/g1_compare.txt 2>&1 || true
echo done > $G/g1.done
