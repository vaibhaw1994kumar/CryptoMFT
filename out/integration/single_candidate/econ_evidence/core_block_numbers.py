"""Report only (owner 21 Nov, item 2): every number inside v1_18's core-validated blocks, which guard A registers as whole blocks and does not label one by one, with the label its own
YAML comment gives (ASSUMED / MEASURED / APPROVED / other words), or NONE when the line has no label. Read-only; prints a markdown table."""
import re
import sys
from pathlib import Path

import yaml

P = Path("crypto_MFT_arb_platform/profiles/perp_perp_maker_taker_v1_18.yaml")
BLOCKS = ("oms", "feed_health", "dislocation", "incident_capture", "execution", "hedge_faults", "margin", "breaker", "timing", "cost_records")
doc = yaml.safe_load(P.read_text())
lines = P.read_text().splitlines()
LABELS = ("ASSUMED", "MEASURED", "APPROVED", "approved", "DECISION_PENDING", "PLACEHOLDER", "UNVERIFIED", "CALIBRATED", "MANDATORY", "PROVISIONAL", "EXPLORATORY", "owner")


def leaves(node, path):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, path + [str(k)])
    elif isinstance(node, list):
        if node and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in node):
            yield path, node
        else:
            for i, x in enumerate(node):
                yield from leaves(x, path + [str(i)])
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        yield path, node


def label_for(path):
    key = path[-1] if not path[-1].isdigit() else path[-2]
    hits = [ln for ln in lines if re.match(rf"\s*-?\s*{re.escape(key)}\s*:", ln)]
    found = set()
    for ln in hits:
        if "#" in ln:
            c = ln.split("#", 1)[1]
            found |= {w.upper() for w in LABELS if w in c}
    return ", ".join(sorted(found)) or "NONE", len(hits)


rows = []
for b in BLOCKS:
    if b in doc:
        for path, v in leaves(doc[b], [b]):
            lab, n = label_for(path)
            rows.append((".".join(path), v, lab, n))
print(f"| Key | v1_18 value | Label on its line | lines with this key |\n|---|---|---|---|")
for k, v, lab, n in rows:
    print(f"| `{k}` | {v} | {lab} | {n} |")
from collections import Counter
print(f"\n{len(rows)} numbers; labels: {dict(Counter('NONE' if r[2] == 'NONE' else 'LABELLED' for r in rows))}", file=sys.stderr)
