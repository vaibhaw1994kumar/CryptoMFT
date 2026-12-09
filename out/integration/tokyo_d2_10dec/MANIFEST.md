# Tokyo D2 manifest (owner decision D2, 9 Dec 2026; never delete)

Each Tokyo run folder below was packed on Tokyo with its own sha256 list inside (`D2_SHA256SUMS.txt`) and copied to the Mac. Every file was checked against the archive by sha256 on both hosts (d2_verify.py). Only after that was the Tokyo folder replaced by its archive in `~/d2_archives/` (lossless; nothing deleted without a verified copy). Copies on the Mac: `~/cmft_mac_runs_20261208/tokyo_d2_archives/<folder>.tar.gz`. Excluded: anything the 9 Dec requeue reads, recordings, ~/data, ~/cmft, and folders whose results are not committed.

| folder | files | source kB | archive kB | archive sha256 | compressed (UTC) |
|---|---|---|---|---|---|
| cmft_burst_20261206T072428 | 829 | 18536 | 4324 | `611d879505114352f45895f8739bf10ac3ef7c902c4360936d4880188970e4a5` | 2026-12-09T18:56:17Z |
| cmft_step10_20261207T181011 | 2833 | 120160 | 33352 | `96d133db215a0b6aee579203a0aa9062c1651eb6c7afcccb8631f3a8edf92e18` | 2026-12-09T18:57:27Z |
| cmft_step13c_20261207T184155 | 3219 | 139944 | 35628 | `6b5020052584d787869c35257f7adc8c7c8e23d02473c1c50a9ec320b2fc9892` | 2026-12-09T18:58:44Z |
| cmft_step6_20261207T071644 | 2793 | 116004 | 31352 | `4562dfc2e8c878464c7743776859a66831e5b82afea13ce73d834f384e4bdffa` | 2026-12-09T19:00:34Z |
| cmft_step8_20261207T062015 | 2751 | 115152 | 31240 | `63f3fad63bccedc44b3fe979127006b4e3d9d835086757ff15b1a35197cf2af5` | 2026-12-09T19:01:30Z |
| cmft_testnet_stp_20261207T071443 | 2694 | 114880 | 31228 | `356e2b706dd64f7fc391a5454b70a6441e870c79e3b2a77a55ed5f8162a4c376` | 2026-12-09T19:02:35Z |
| cmft_step2_20261207T052812 | 2187 | 287708 | 65384 | `7010e4c780f2f4a86077d5119aa24d281c7cfac0f5d8da8390f818fff6078af1` | 2026-12-09T19:03:59Z |
| cmft_step6p_20261207T094606 | 2934 | 315452 | 62884 | `31fb68519be8e79225c589b482fe628a4f6cd57848db2bf59fafbbdd5479d7dc` | 2026-12-09T19:05:18Z |
| cmft_step8b_20261207T174734 | 2957 | 316360 | 44416 | `c136f4799ab676fceac43e1cb46179089743e9d0fbbe7c610f05921743fa03b2` | 2026-12-09T19:06:58Z |
| cmft_fillparity_20261206T074547 | 1635 | 2159028 | 449704 | `36e522f24efc5462d554818c6b725076ddf711fba39682952b6c5a71771e70e5` | 2026-12-09T19:12:18Z |

Total: 3703224 kB of source in 789512 kB of archives (saved 2.78 GB).

Tokyo disk after D2 (9 Dec 2026, 19:2x UTC): 50 GB volume, 7,346,556 kB (7.0 GB) free, 86% used.

**D2d (stop and report):** this is not enough room for D3 on Tokyo. Three-venue public recording runs at about 10 GB a day (2-3 Dec: okx_rec 9.7 GB for one day of three venues), so seven days need about 70 GB. N5 and N2 queues also need about 3 GB with the 4 GB guard. Recording on Tokyo is NOT STARTED. To get room, the owner picks one of: enlarge the Tokyo volume (recommended: +100 GB); name recordings to move off Tokyo after a verified copy (okx_rec_20261202c 9.7 GB, derivs_20261203 5.4 GB, derivs_20261202b 2.25 GB); or record on Singapore only (blocked until the owner runs `ssh-add`).
