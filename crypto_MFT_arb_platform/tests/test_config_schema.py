"""SDK02: config keys the platform does not read are rejected at load."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.config import load_config
from crypto_stat_arb.config_schema import SCHEMA, unknown_keys

ROOT = Path(__file__).parents[1]
SHIPPED = ("research", "paper_watch", "perp_research")


def shipped(name):
    return json.loads((ROOT / f"config/{name}.json").read_text())


class ConfigSchemaTests(unittest.TestCase):
    def test_shipped_configs_have_no_unknown_keys(self):
        for name in SHIPPED:
            self.assertEqual(unknown_keys(shipped(name)), [], name)

    def test_typos_are_reported_with_their_path_and_a_suggestion(self):
        raw = shipped("research")
        raw["strategy"]["entry_bpz"] = "5"                                          # top-level section
        raw["oms"]["timeouts"]["report_timeout"] = 100                              # nested
        raw["instruments"][1]["tick_sise"] = "0.01"                                 # list item
        raw["risk"]["margin_accounts"]["BINANCE"]["margn_enabled"] = True           # map value
        raw["telemetry"] = {}                                                       # unknown section
        self.assertEqual(sorted(unknown_keys(raw)), sorted([
            "strategy.entry_bpz (did you mean 'entry_bps'?)",
            "oms.timeouts.report_timeout (did you mean 'report_timeout_ms'?)",
            "instruments[1].tick_sise (did you mean 'tick_size'?)",
            "risk.margin_accounts.BINANCE.margn_enabled (did you mean 'margin_enabled'?)",
            "telemetry",
        ]))

    def test_keys_of_venue_instrument_and_strategy_maps_are_data(self):
        raw = shipped("perp_research")
        raw["risk"]["initial_capital_by_venue"]["OKX"] = "1000"            # any map key is allowed
        raw["risk"]["strategy_gross_limits"]["another_strategy"] = "1"
        self.assertEqual(unknown_keys(raw), [])

    def test_margin_tiers_accept_both_shapes_and_check_rows(self):
        raw = shipped("perp_research")
        tiers = raw["risk"]["margin"]["venues"]["BYBIT"]["tiers"]
        name = next(iter(tiers))
        tiers[name] = copy.deepcopy(tiers[name]["tiers"])                   # plain list form
        self.assertEqual(unknown_keys(raw), [])
        tiers[name][0]["maintenance_rte"] = "0.01"
        self.assertEqual(unknown_keys(raw),
                         [f"risk.margin.venues.BYBIT.tiers.{name}[0].maintenance_rte "
                          "(did you mean 'maintenance_rate'?)"])

    def test_underscore_keys_are_comments(self):
        raw = shipped("research")
        raw["_comment"] = "tuned 2026-10-25"
        raw["strategy"]["_why"] = "wider entry for the perp test"
        self.assertEqual(unknown_keys(raw), [])

    def test_load_config_fails_closed(self):
        raw = shipped("research")
        raw["strategy"]["min_net_edge_bp"] = "2"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, r"unknown config key\(s\): strategy\.min_net_edge_bp "
                                                    r"\(did you mean 'min_net_edge_bps'\?\)"):
                load_config(path)

    def test_every_documented_top_level_section_is_in_the_schema(self):
        seen = set().union(*(shipped(name).keys() for name in SHIPPED))
        self.assertLessEqual(seen, set(SCHEMA))


if __name__ == "__main__":
    unittest.main()


class TestnetExampleConfig(unittest.TestCase):
    """Queue item (f), owner decision 16 Nov: config.testnet.example.yaml follows the schema and loads (it was an unloadable YAML file), and it carries no key, secret or token."""

    def test_the_testnet_example_loads_and_holds_no_secret(self):
        import re
        from crypto_stat_arb.config import load_config
        path = Path(__file__).resolve().parents[1] / "src/crypto_stat_arb/config.testnet.example.yaml"
        cfg, _ = load_config(path)
        self.assertEqual(set(cfg.venues), {"BINANCE", "BYBIT"})
        text = path.read_text()
        self.assertIsNone(re.search(r"[A-Za-z0-9]{32,}", text))
        self.assertNotIn("api_secret", text.lower())


class OptexecKeys11Dec(unittest.TestCase):
    """Optimal-execution order of 11 Dec: the three new keys. execution.hedge.adaptive_schedule and adaptive_schedule_settings are execution keys (checked by ems/config._SECTION_KEYS, refused
    when misspelled); sor.parent.one_leg is a key of the sor.parent block (its values are checked by the session at start). None is set in any profile."""

    def test_the_new_keys_are_known_and_typos_are_refused(self):
        from crypto_stat_arb.ems.config import _SECTION_KEYS, ExecutionConfig, ExecutionConfigError
        self.assertLessEqual({"adaptive_schedule", "adaptive_schedule_settings"}, _SECTION_KEYS["hedge"])
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"adaptive_shedule": "shadow"})
        raw = shipped("research")
        raw["sor"] = {"parent": {"one_leg": True, "hedge_ratio": 0.0}}
        self.assertEqual(unknown_keys(raw), [])

    def test_block_g_eta0_basis_is_a_known_settings_key_and_a_misspelling_is_refused(self):
        """Block G, 11 Dec (G8): eta0_basis is a known key of both settings blocks (HEDGE_ADAPTIVE_OPTIONAL is the schema of execution.hedge.adaptive_schedule_settings;
        ADAPTIVE_SETTINGS_OPTIONAL of sor.parent.algo.adaptive_settings, which config_schema keeps as ANY and the session checks); a misspelling is refused."""
        from crypto_stat_arb.ems.config import HEDGE_ADAPTIVE_OPTIONAL, ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.venue_selector import ADAPTIVE_SETTINGS_OPTIONAL
        self.assertIn("eta0_basis", HEDGE_ADAPTIVE_OPTIONAL)
        self.assertIn("eta0_basis", ADAPTIVE_SETTINGS_OPTIONAL)
        st = {"normal_horizon_s": 2.0, "eta0": 1.0, "sigma0": 1.0, "dt_s": 1.0, "round_trip_s": 0.5, "label": "x"}
        basis = {"dt_s": 1.0, "venue": "BINANCE", "side": "both", "quantity_rule": "x", "days": ["2026-10-29"]}
        ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "eta0_basis": basis}})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "eta0_bases": basis}})
        for block in (HEDGE_ADAPTIVE_OPTIONAL, ADAPTIVE_SETTINGS_OPTIONAL):                # owner 12 Dec: sigma0_basis, in the same two blocks
            self.assertIn("sigma0_basis", block)
        ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "sigma0_basis": "outright"}})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "sigma_0_basis": "outright"}})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "eta0_basis": {**basis, "dt": 1.0}}})
        raw = shipped("research")
        raw["sor"] = {"parent": {"algo": {"adaptive": "shadow", "adaptive_settings": {"eta0_basis": basis, "sigma0_basis": "gap", "path": "exact"}}}}
        self.assertEqual(unknown_keys(raw), [])

    def test_g1d_path_is_a_key_of_the_parent_block_only(self):
        """Block G, 12 Dec: the hedge leg's recorded range stays under the order's threshold (G1c), so path is refused there."""
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.venue_selector import ADAPTIVE_SETTINGS_OPTIONAL
        self.assertIn("path", ADAPTIVE_SETTINGS_OPTIONAL)
        st = {"normal_horizon_s": 2.0, "eta0": 1.0, "sigma0": 1.0, "dt_s": 1.0, "round_trip_s": 0.5, "label": "x"}
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**st, "path": "exact"}})

    def test_absent_in_every_profile(self):
        import yaml
        for path in sorted((ROOT / "profiles").glob("*.yaml")):
            text = path.read_text()
            for key in ("adaptive_schedule", "one_leg", "eta0_basis", "sigma0_basis"):
                self.assertNotIn(key, text, f"{path.name}: {key}")
