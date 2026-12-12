#!/bin/bash
# Both G8f arms, one after the other (no logic). Run from Newproject/.
for a in shadow_t60 enforce_t60; do (bash out/integration/block_g_11dec/g8f/run_g8f.sh $a); done
