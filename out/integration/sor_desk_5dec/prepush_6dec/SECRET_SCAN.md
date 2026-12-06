# Before any push: secret scan, ignore entries, redaction (owner 6 Dec)

Nothing was pushed, and no push was prepared. A push still needs the owner's yes.

## What was scanned

- Every unpushed commit on both branches (`git rev-list HEAD --not --remotes`, remote refs as last fetched):
  - outer `integration-2026-11-01`: **280** commits ahead of `origin/integration-2026-11-01`;
  - core `consolidate-new-backtest`: **139** commits ahead of `origin/consolidate-new-backtest`.
- Each commit's ADDED lines (file and new line number, every line of any length: a first pass that skipped lines over 20,000 characters missed `OMS01_OMS03.xml`, and the rerun found it) and its message.
- Patterns:
  - private key blocks;
  - AWS access keys, EC2 instance ids, EC2 public and private hostnames;
  - Azure hosts;
  - user@IP;
  - GitHub, Slack, JWT and Telegram tokens;
  - key / secret / token / password assignments (placeholders skipped);
  - account / uid / subscription ids;
  - `.pem` names;
  - public IPv4 addresses;
  - the two VM hosts (passed in from the environment, so the scanner holds none).
- The scanner stays local (`scratchpad/secscan/scan.py`), so no host value enters the repo. Rows: `scan_outer_rows.json`, `scan_core_rows.json` (commit, file, line, pattern; never a value).

## Findings (file and line; no values)

**Real, VM identifiers (all redacted in the current files, see below):**

| Pattern | File : line | Commit that added it |
|---|---|---|
| Tokyo VM EC2 instance id | `out/integration/tokyo_vm/VM_RESULTS_22NOV.md:3` | b4242b1 |
| Tokyo VM EC2 instance id | `out/integration/tokyo_vm/a5/a5_report.json:49`, `:95` | b4242b1 |
| Tokyo VM private hostname | `out/integration/tokyo_vm/hostmeasure_24h/hostmeasure_meta.json:5` | 2f62ca0 |
| Tokyo VM private hostname | `out/integration/tokyo_vm/hostmeasure_24h/hostmeasure_summary.json:3` | 2f62ca0 |
| Tokyo VM private hostname | `out/integration/sim_integrity_30nov/part3/livepath/hotpath/tokyo_vm/host.txt:2` | 800d7b5 |
| Singapore VM hostname | `out/integration/client_proof/singapore/SG_DATA_SANITY_RESULTS.md:4` | c494b1d |
| Singapore VM hostname | `out/integration/client_proof/singapore/SG_PART5_RESULTS.md:4` | 7adf626 |
| Singapore VM hostname | `out/integration/client_proof/singapore/part5/*.xml:1` (18 files) and `part5/summary.txt:1` | 7adf626 |

**Low, not a VM id (not redacted, owner's call):** `out/integration/okx_derivs/OKX_DERIVS_REPORT.md:106` (commit 4070f10). This is the public address that `www.okx.com` resolved to from the Mac. It names the Mac's ISP.

**False positives (checked with the values masked):**
- core `testnet.py:1216` (07a2836): a function call that returns key / value / passphrase, not a value.
- `discarded/v1.18/.../tests/test_credentials.py:89` (two copies, a8af24d): a made-up lowercase-words fixture in a test that checks a plaintext key is refused.
- 239.x multicast groups and `0.0.0.0` in the UDP market-data defaults: `discarded/v1.18/.../cli.py:187`, `live_feed.py:181`, `market_data_output.py:546`, `test_market_data_output.py:198` (a8af24d), and `tests/test_paper_queue_sim.py:515` (d3cc589).

None of these turned up: private keys, API keys or secrets, tokens, the Tokyo VM's public IP, the Singapore VM's IP, or account ids. No commit message hit any pattern.

## Ignore entries added

- Outer `.gitignore`: `FAST_MM/`. It was never tracked (0 files in the index, 0 commits in the history).
- Core `.gitignore`: `Documents` and `Documents.pub`. Neither was ever tracked (0 in the index, 0 commits). Neither file was opened.

## Redaction

- **27 replacements in 26 tracked files** (every file above). The markers are `[TOKYO_VM_INSTANCE_ID_REDACTED]`, `[TOKYO_VM_PRIVATE_HOST_REDACTED]` and `[SG_VM_HOST_REDACTED]`. Square brackets keep the XML well-formed: all 18 parse, and the three JSON files load.
- The originals are kept in `crypto_MFT_arb_platform/_backups/vm_id_redaction_<ts>/`, which git ignores.
- A check of the current files afterwards finds 0 VM ids or hosts.
- No committed hash list names any of the 26 files (`*.sha256`, `*hashes*.txt`, `*manifest*.json`, `MANIFEST*` searched by file name), so no recorded hash is now wrong.
- **The history still holds them.** The redaction changes the current files only. Commits b4242b1, 2f62ca0, 800d7b5, c494b1d and 7adf626 still carry the values, so pushing these branches as they stand would publish them. Removing them needs a history rewrite of the unpushed commits, or a fresh squashed branch. That is an owner decision; nothing was rewritten.

## For the owner, before any push

1. Confirm the repo's visibility on GitHub (it was PUBLIC on 2 Dec).
2. Decide which branches to push.
3. Decide how to keep the five commits above out of what is pushed: a rewrite, a squashed branch, or making the repo private first.
4. Decide about the ISP address in `OKX_DERIVS_REPORT.md:106`.
5. Note that commit author lines carry an email address; earlier pushed commits already do.

## Added in this order

- New files:
  - this report;
  - `scan_outer_rows.json` and `scan_core_rows.json` (results only).
- New classes or functions: none. The scanner is a short-lived local script and is not committed.
