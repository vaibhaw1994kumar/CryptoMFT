"""Run wrapper (docs only): rebuild the 15 Oct traceability table with the three acceptance columns from proof_map.json, into BOTH copies (outer and core),
kept identical. Grouped rows of the C5 table (REF01, REF04 / SDK01, SDK02 / OMS01 to OMS03 / GAP01, GAP03) are split into one row per ID."""
import json, re
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
DOCS = [ROOT / "crypto_MFT_arb_platform/docs/requirements_traceability.md", ROOT / "crypto_MFT_arb_platform/src/crypto_stat_arb/docs/requirements_traceability.md"]
proof = {k: v for k, v in json.loads((HERE / "proof_map.json").read_text()).items() if not k.startswith("_")}
text = DOCS[0].read_text()
head, rest = text.split("| ID | Status |", 1)
table, tail = rest.split("\n\n", 1)
rows = [ln for ln in ("| ID | Status |" + table).splitlines() if ln.startswith("|")][2:]
def ids_of(cell):
    cell = cell.strip()
    m = re.fullmatch(r"([A-Z]+)(\d+) to [A-Z]+(\d+)", cell)
    if m:
        return [f"{m.group(1)}{i:02d}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
    return [c.strip() for c in cell.split(",")]
out = ["| ID | Status | Where (file, function) | Evidence (test or drill) | Not verified | Acceptance evidence file (acceptance_15oct) | Stage | Proof |",
       "| --- | --- | --- | --- | --- | --- | --- | --- |"]
seen = []
for ln in rows:
    cells = [c for c in ln.strip().strip("|").split(" | ")]
    for rid in ids_of(cells[0]):
        ev, stage, pr = proof[rid]
        pr_cell = f"**{pr}**" if pr.startswith("PROVEN") else pr
        out.append("| " + " | ".join([rid] + cells[1:] + [ev, stage, pr_cell]) + " |")
        seen.append(rid)
missing = sorted(set(proof) - set(seen))
assert not missing, f"proof ids without a table row: {missing}"
new_head = re.sub(r"Rewritten 3 Dec 2026 \(15 Oct gap order, item C5\)\.[^\n]*", lambda m: m.group(0), head)
note = ("\nAcceptance columns (owner's close-out order, 3 Dec 2026, PART 5): the evidence file comes from THIS acceptance run (`out/integration/acceptance_15oct/<stage>/`); "
        "PROVEN only with such a file; BLOCKED names what is missing (mainnet, a live OKX account, a Bybit institutional account, a push, or a component not built). "
        "Grouped rows of the C5 table are split, one row per ID. Values are kept in `out/integration/req_gaps_15oct/acceptance_proof/proof_map.json`.\n\n")
if "Acceptance columns (owner's close-out order" not in head:
    head = head.rstrip("\n") + "\n" + note
doc = head + "\n".join(out) + "\n\n" + tail
for p in DOCS:
    p.write_text(doc)
counts = {}
for rid in seen:
    g = re.match(r"[A-Z]+", rid).group(0); k = proof[rid][2].split(":")[0].strip()
    counts.setdefault(g, {}).setdefault(k, 0); counts[g][k] += 1
print(json.dumps(counts))

# ACCEPTANCE_RESULTS.md: counts per group, then every row that is not PROVEN.
RES = ROOT / "out/integration/acceptance_15oct/ACCEPTANCE_RESULTS.md"
RES.parent.mkdir(parents=True, exist_ok=True)
groups = ["REF", "DAT", "ECO", "SDK", "OMS", "EMS", "GAP"]
kinds = ["PROVEN", "NOT PROVEN", "BLOCKED"]
lines = ["# 15 Oct acceptance: proof per requirement (PART 5)", "",
         "Owner's close-out and acceptance order, 3 Dec 2026, PART 5. Docs only, no code. Source of the values: "
         "`out/integration/req_gaps_15oct/acceptance_proof/proof_map.json`; the table is in `docs/requirements_traceability.md` (core and outer copies identical).",
         "PROVEN only with an evidence file from THIS acceptance run (`out/integration/acceptance_15oct/<stage>/`).",
         "Evidence so far: `part5_tests/` (each row's own tests, run 3 Dec on committed heads outer 41f2783 / core dd2c6b3, all passing; `run_tests.sh`, `summary.txt`, `heads.txt`) and `part2/gates/` (v1_18 3-hour identity 26/26, G0 31 PASS). "
         "PROVEN by a test means the mechanism works under test; where its switch is OFF in v1_19, that is unchanged, and the table's Not verified column still applies.", "",
         "## Counts per group", "", "| Group | " + " | ".join(kinds) + " | Rows |", "| --- | --- | --- | --- | --- |"]
tot = {k: 0 for k in kinds}
for g in groups:
    c = counts.get(g, {})
    for k in kinds: tot[k] += c.get(k, 0)
    lines.append(f"| {g} | " + " | ".join(str(c.get(k, 0)) for k in kinds) + f" | {sum(c.values())} |")
lines.append("| **All** | " + " | ".join(str(tot[k]) for k in kinds) + f" | {sum(tot.values())} |")
lines += ["", "## Every row that is not PROVEN", "", "| ID | Proof | Evidence file | Stage |", "| --- | --- | --- | --- |"]
for rid in seen:
    ev, stage, pr = proof[rid]
    if not pr.startswith("PROVEN"):
        lines.append(f"| {rid} | {pr} | {ev} | {stage} |")
RES.write_text("\n".join(lines) + "\n")
print(RES)
