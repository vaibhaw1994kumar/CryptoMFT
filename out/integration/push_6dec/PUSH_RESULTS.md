# Push and sync, 6 Dec 2026 (owner's PUSH AND SYNC ORDER)

Done from the Mac on 6 Dec 2026, about 06:50–07:10 UTC. Plain pushes on the existing remotes and branches. Nothing was rewritten, squashed or force-pushed, and nothing was fixed.

## Pushed heads

| Repo | Branch | Local head = remote head | Commits pushed | Ahead after |
|---|---|---|---|---|
| core (`crypto_MFT_arb_platform/src/crypto_stat_arb`) | `consolidate-new-backtest` | `f795d185d10743e3b86a31cb560299d93f15c94d` | 144 (`306aa08..f795d18`) | 0 |
| outer (`Newproject/`) | `integration-2026-11-01` | `f62c85729a6643065dc8e811276e19b3f89a0187` | 293 (`50d196e..f62c857`) | 0 |

- Core was pushed first, then outer.
- Both repos push to the same GitHub repository, `vaibhaw1994kumar/CryptoMFT`, on different branches.
- The outer head includes `f62c857`, which another session committed while this order was running: "replay clock: measure before deciding", results only, 5 files under `out/integration/replay_clock_6dec/`. It was pushed as it stood.
- This file is committed after the push, so the outer branch has one more commit. It is pushed the same way, and the final check is 0 ahead.

## Check 1: files over 100 MB

- Every blob in `origin/<branch>..HEAD` was listed with `git rev-list --objects | git cat-file --batch-check`.
- **No blob is over 100 MB.**
  - core: 426 blobs, the largest 0.40 MB (`oms.py`).
  - outer: 2,767 blobs, the largest 4.1 MB (`out/integration/c4_30oct_fullday_funding/off/session_safety_events.jsonl`).
  - No blob in either repo is over 50 MB.

## Check 2: rescan of the commits after the 6 Dec secret scan

- **Scope.**
  - The 6 Dec scan (`out/integration/sor_desk_5dec/prepush_6dec/SECRET_SCAN.md`) covered 280 outer and 139 core commits. The redaction commits that followed it are outer `773b34b` and core `7c65475`.
  - The rescan took a wider window so the boundary is certainly covered:
    - outer: the 16 newest commits, `f0fef5c` to `f62c857`, which includes `faf69c6` and `773b34b`;
    - core: the 7 newest, `5391aa6` to `f795d18`, which includes `da8fd6f` and `7c65475`.
- **What was scanned:** every added line (file and new line number, any length) and every commit message.
- **Patterns:**
  - private key blocks;
  - AWS access keys;
  - EC2 instance ids and hostnames (public and private);
  - Azure hosts;
  - user@IP;
  - GitHub, Slack, `sk-`, JWT and Telegram tokens;
  - key, secret, token, password and passphrase assignments;
  - account, uid and subscription ids;
  - `.pem` names;
  - public IPv4 addresses;
  - the VM hosts.
- **How.**
  - The VM hosts were passed in from the environment, so neither the scanner nor this file holds them.
  - The scanner is a short-lived local script outside the repo.
  - It was self-tested on a throwaway repo first: it caught a key assignment, an instance id, user@IP and a public IP, and left a private 10.x address alone.
- **Result: 0 hits in both repos.** No key, token, account id or VM identifier was found.

**Known and accepted, not changed.** Five older commits still carry VM identifiers (a Tokyo instance id, Tokyo private hostnames and a Singapore hostname): `b4242b1`, `2f62ca0`, `800d7b5`, `c494b1d`, `7adf626`.
- The current files were redacted in `773b34b`.
- The owner's order was to push as it is, with no history rewrite, so these values are now public in the branch history.
- The ISP address line (`OKX_DERIVS_REPORT.md:106`, commit `4070f10`) is also pushed as it stood.

## Tags

| Tag | Points to | Pushed |
|---|---|---|
| `sync-2026-12-06-core` | core `f795d18` | yes |
| `sync-2026-12-06-outer` | outer `f62c857` (the pushed head before this file) | yes |

**Deviation from the order.** The order asked to tag both heads `sync-2026-12-06`. Core and outer share one GitHub repository, so one tag name cannot mark two different commits there. Pushing the second tag would have needed a force-push, and force-pushing is not allowed. Each tag therefore carries a `-core` or `-outer` suffix.
- Both are annotated tags.
- If the owner wants other names, renaming is a deletion of a remote tag, which needs the owner's yes.
- The outer tag stays on `f62c857`, the head that was synced. The commit that adds this file has the same code and only adds this file.

## GitHub checks after the push (read only)

"The two GitHub checks" in step 6 could mean the two pre-push checks above (size, rescan) or GitHub's own checks. This section covers GitHub's own checks.

**Result: no checks were triggered.** Nothing was dispatched and no trigger was changed.

What I read, about 07:20 UTC on 6 Dec:
- `gh api repos/vaibhaw1994kumar/CryptoMFT/commits/<sha>/check-runs` returns `total_count 0` for:
  - core `f795d18`;
  - outer `f62c857`;
  - outer `0f2d3a7`.
- The combined commit status for each of those three has 0 statuses. GitHub reports that as `state=pending`, which here means no status was posted, not a run waiting.
- `gh run list --repo vaibhaw1994kumar/CryptoMFT --limit 5`: the newest runs are `image` and `wheels` from 29 Oct 2026, all `workflow_dispatch`, all success. Nothing from 6 Dec.

Why nothing ran:
- Both repos carry the same two workflows at their roots, `.github/workflows/image.yml` and `wheels.yml`. The core and outer copies of `wheels.yml` are byte-identical.
- Both trigger only on a push to `main`, a tag matching `v*`, `pull_request`, or `workflow_dispatch`. The pushed branches and the `sync-2026-12-06-*` tags match none of these.
- `crypto_MFT_arb_platform/.github/workflows` in the outer tree is not at a repository root, so GitHub ignores it.
- `wheels.yml` runs `uv run --frozen pytest -q`. That is the kit's tests, not the arb gate set (v1_18 identity, G0, G1/G3). Even a triggered run would not be the project's gate.

## Added in this order

- New files: this report. The owner asked for both hashes in `out/integration/push_6dec/PUSH_RESULTS.md`.
- New source files, classes or functions: none.
