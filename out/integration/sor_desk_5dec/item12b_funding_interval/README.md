# 12b: Binance SOLUSDT funding interval (user 7 Dec)

Fetched with the existing `python -m crypto_stat_arb.cli contract-master --output-dir <this>/contract_master --allow-partial` (public endpoints, no keys), dump 20261206T193242Z, CSV sha256 701c132a4cf46f7456ad9e99c3f1edbcc7b282cdad548766449e573753eb37c8.

Committed: the dump manifest, Binance's raw `fundingInfo` response (`binance_usd_m_futures_funding_info.json`, the source of `fundingIntervalHours`), and `solusdt_perp_rows.csv` (the Binance and Bybit SOLUSDT perp rows of the CSV).
Kept local only (about 11 MB, public data, reproducible with the command above): the full CSVs and the other raw responses. Results: SOR_DESK_RESULTS.md, section "12b".
