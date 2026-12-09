# N5 pre-registration: S3 again with the N4 controller corrections (written 10 Dec 2026, before any N5 run)

Owner order: NEXT STEPS N5 (revised 9 Dec, late); owner 10 Dec: "always go with your recommendation". Written before any N5 cell has run. The only run before this file is the N4
smoke run (mechanics only, its numbers are not N5 results). Every figure will be EXPLORATORY: simulated fills, profile perp_perp_maker_taker_v1_22 (TEST), SOLUSDT, the same USD 500,000
parent over 3,600 s in 12 slices (dt 300 s) as S3, Bybit Supreme and Binance VIP 9 fees, own refill tau 3.5 s (ASSUMED), margin tiers per D1 (Bybit read 10 Dec, Binance ASSUMED).

## In-sample warning
29 and 30 Oct are IN-SAMPLE to every N4 input (N3 fit on 29 Oct, selection on 30 Oct). Only the 3 Dec windows are out of sample. No result on 29/30 Oct can adopt anything.

## Arms (run_speed.sh; the settings below are fixed now)
1. `twap`: as S3.
2. `adaptive`: as on 8 Dec (the S3 settings; every N4 switch absent).
3. `uz_lt`: urgency zero + liquidity timing: `risk_source measured`, risk_basis gap, NO risk_table (sigma 0), plus `liquidity_timing`.
4. `mr_lt`: measured risk + liquidity timing: as 3 with `risk_table` (gap, N3c).
5. `mr_lt_dd_ad`: as 4 with `delay_drift use`, `arrival_depth`, `eta_source book_fit` (N3a past the displayed book only) and `cross_venue` (record only).

## Values (from the pinned N3 tables; sha256 in n3/n3_pins.json)
- risk_table (N3c, 1 s bins, FIT 29 Oct): half_life_s 9.6; var_bps2_per_s 1.9284 (the AR(1) innovation sd 1.34 bps per 1 s bin converted to the OU diffusion: 1.34^2 x 2 theta / (1 - e^(-2 theta)), theta = ln 2 / 9.6). Table sha256 388c674b9b61f748bfaefb678fa943362612277764dfc86afb3ff832ff6d2739.
- liquidity_timing: g 0.5, m_min 0.5, m_max 2.0, jump_band 0.5 (all ASSUMED); half_life_s 11.0 (N3d, the longest FIT AR(1) half-life of Binance depth, 5 bps; sha256 051b8470712820f8433deb6676884028e89e43b9b0164d92887b622bd75ff348); eta_normal = eta0 (the S3 fit-day median).
- delay_drift use: rate_bps_per_s 0.00333, window_s 300 (N3b's 10 s value, 1.00 bps, treated as saturated over the 300 s slice; ASSUMED beyond 10 s, where nothing is measured); bps_at_delay 0.034, delay_ms 5 (N3b sub-100 ms cut, SIMULATOR delays). sha256 195b1ac839cb56c878e62ee7e3563546d423745a3bc5282976c7c083ac962673.
- arrival_depth: ratio 0.996 (N3e FIT mean at 2 bps, pooled; not the uncalibrated survival scaling). sha256 54823d66a15d6589069eda5a729d84736a2dc41e0d4276f007034c41941e04e5.
- depth_form (N3a, a = 0): b 2.898, delta 0.44, band_bps 10, qd_max 1.685. sha256 b04d922bd568c0b7f055a44144c2a4ef55628e32f1904f4b8724bb0d394b9bd1.
- cross_venue (N3f): coef_now 0.44, coef_10s 0.74, coef_60s 0.90 (record only). sha256 f220fe457fb5bd560f138fd5bcc07fe626bf74a74d48c3de1e8e2a03537a2790.

## Expectations stated now (so a null result is not read as a finding)
- Arms 3 and 4 differ little: the OU variance over the time left (300-3,600 s) is 1-10% of the per-second variance, so the measured kappa x tau is small in arm 4 and zero in arm 3.
- Delay drift and arrival depth are near zero against costs of several bps (0.034 bps per fill; ratio 0.996), so arm 5 is expected to differ from arm 4 by less than the run-to-run spread. The depth form is expected never to fire (a 1,000-level Binance book).
- Liquidity timing applies on almost every slice (time left >> 11 s).

## Windows, margin, sensitivity, stress, tests
- Windows: 29 Oct w1/w2, 30 Oct w1/w2 (Mac or Singapore), 3 Dec windows (Tokyo after D2; D3 blocks the room, so 3 Dec runs only if Tokyo has the room after N2, else NOT RUN and said so).
- Sensitivity (arm 4 only): delta at N3h's Binance interval ends 0.40 and 0.48 (the controller's concave T*); lambda at half and double (eta0 x 0.5 and x 2); refill tau at 1.5 s and 10 s (N3g gives no interval: ASSUMED range).
- Stress: thin hedge book (S3 `_thin`), and the venue-down arm with four 60 s Binance outages placed by clock time inside the parent's hour (S3 `_down`, outages_s3.py), for twap and arm 4.
- F11 tests with depletion and refill (round trip, opposite trades, overlapping parents; no price shift): the existing F11 test set is run and its count reported.
- Intervals: day-clustered (two days on 29/30 Oct: stated as two independent days); stressed runs reported apart.
- Primary measure: N1a (IS per parent against the raw arrival mid, both legs marked at the end mid), with acquired quantity and cost per acquired unit beside it (Test D lesson).
- GATE: results with intervals; nothing adopted from replay alone.
