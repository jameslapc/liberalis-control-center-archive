"""v1.2.1 fixes found against the real Suncomm O8 Ultra. Dummy values only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import keepreach  # noqa: E402
import suncomm_ui as ui  # noqa: E402


class TestFixesV121(unittest.TestCase):
    def test_empty_host_object_means_no_reservations(self):
        self.assertEqual(ui.parse_dhcp_hosts({"errcode": 0, "result": {"host": {}}}), [])
        one = ui.parse_dhcp_hosts({"errcode": 0, "result": {"host": {"mac": "02:00:00:00:00:21", "ip": "192.168.88.21"}}})
        self.assertEqual(len(one), 1)

    def test_passthrough_flag_not_redacted_but_passwords_are(self):
        out = keepreach.redact_obj({"passthrough_on": False, "password": "dummy", "pass": "dummy"})
        self.assertIs(out["passthrough_on"], False)
        self.assertEqual(out["password"], "[redacted]")
        self.assertEqual(out["pass"], "[redacted]")

    def test_malformed_public_ipv6_like_token_redacted(self):
        tok = ":".join(["2607", "0db8", "0001", "002", "1111", "2222", "3333", "4444", "55"])
        out = keepreach.redact_text("tcp 0 0 " + tok + " :::* LISTEN")
        self.assertNotIn("2607", out)
        self.assertIn("12:30:45", keepreach.redact_text("time 12:30:45"))
        self.assertIn("[ipv6]", keepreach.redact_text("fe80::1"))

    def test_swconfig_bridge_lan_device_resolves_to_br_lan(self):
        secs = {
            "release": "DISTRIB_ID='OpenWrt'", "tools": "uci yes\nconfig_network yes",
            "uci_network": ("network.lan=interface\nnetwork.lan.type='bridge'\n"
                            "network.lan.ifname='lan1 lan2 lan3 lan4 wan'\nnetwork.lan.proto='static'\n"
                            "network.lan.ipaddr='192.168.88.1'\n"),
            "uci_firewall": "firewall.lan=zone\nfirewall.lan.name='lan'\nfirewall.lan.network='lan'\n",
            "addrs": "41: br-lan    inet 192.168.88.1/24 scope global br-lan",
        }
        lay = keepreach.detect_layout(secs)
        self.assertTrue(lay["recognised"])
        self.assertEqual(lay["lan_device"], "br-lan")
        plan = keepreach.plan_case_b(lay, secs)
        self.assertTrue(plan["available"], plan.get("reason"))
        self.assertIn("uci set network.suncomm_keep.device='br-lan'", plan["changes"])


if __name__ == "__main__":
    unittest.main()
