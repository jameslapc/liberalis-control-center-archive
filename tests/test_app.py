import http.client
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import suncomm_ui as sc


class TestParsersAndBuilders(unittest.TestCase):
    def test_encode_wapi_password(self):
        self.assertEqual(sc.encode_wapi_password("admin"), "YWRtaW4=")
        self.assertEqual(sc.encode_wapi_password("P@ss!123"), "UEBzczEyMw==".replace("MTIz", "ITF6").replace("ITF6", "ITEyMw==") if False else sc.base64.b64encode(b"P@ss!123").decode())

    def test_parse_wapi_json_tolerates_malformed_errcode(self):
        self.assertEqual(sc.parse_wapi_json('{"errcode":0,"result":{"sid":"abc"}}')["result"]["sid"], "abc")
        quirky = sc.parse_wapi_json('{"errcode", "-1000"}')
        self.assertEqual(quirky["errcode"], -1000)

    def test_parse_qeng_nr5g_sa(self):
        raw = '+QENG: "servingcell","NOCONN","NR5G-SA","TDD",310,260,1A4F8201,412,504990,41,12,1,-84,-10,23,1,24\r\nOK'
        res = sc.parse_qeng_servingcell(raw)
        self.assertEqual(res["rat"], "NR5G-SA")
        self.assertEqual(res["duplex"], "TDD")
        self.assertEqual(res["carrier"], "T-Mobile US")
        self.assertEqual(res["band"], "n41")
        self.assertEqual(res["bandwidth"], "100 MHz")
        self.assertEqual(res["pci"], 412)
        self.assertEqual(res["arfcn"], 504990)
        self.assertEqual(res["rsrp"], -84)
        self.assertEqual(res["rsrq"], -10)
        self.assertEqual(res["sinr"], 23)

    def test_parse_qeng_nr5g_nsa(self):
        raw = (
            '+QENG: "servingcell","NOCONN"\r\n'
            '+QENG: "LTE","FDD",310,260,1A2B3C,105,66536,66,5,5,1234,-94,-11,-64,14,0,-,32\r\n'
            '+QENG: "NR5G-NSA",310,260,412,-86,20,-9,504990,41,12,1\r\nOK'
        )
        res = sc.parse_qeng_servingcell(raw)
        self.assertEqual(res["rat"], "NR5G-NSA")
        self.assertIn("n41", res["band"])
        self.assertEqual(res["pci"], 412)
        self.assertEqual(res["rsrp"], -86)
        self.assertEqual(res["sinr"], 20)

    def test_parse_qeng_lte(self):
        raw = '+QENG: "servingcell","NOCONN","LTE","FDD",310,410,998877,55,5110,12,3,3,ABCD,-98,-12,-68,11,0,-,25\r\nOK'
        res = sc.parse_qeng_servingcell(raw)
        self.assertEqual(res["rat"], "LTE")
        self.assertEqual(res["carrier"], "AT&T")
        self.assertEqual(res["band"], "B12")
        self.assertEqual(res["bandwidth"], "10 MHz")
        self.assertEqual(res["rsrp"], -98)

    def test_parse_qcainfo_3cc(self):
        raw = (
            '+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,-84,-10,23\r\n'
            '+QCAINFO: "SCC",524000,11,"NR5G BAND 41",2,412,-86,-11,21\r\n'
            '+QCAINFO: "SCC",389000,3,"NR5G BAND 25",1,118,-89,-11,18\r\nOK'
        )
        ca = sc.parse_qcainfo(raw)
        self.assertEqual(len(ca), 3)
        self.assertEqual(ca[0]["role"], "PCC")
        self.assertEqual(ca[0]["band"], "n41")
        self.assertEqual(ca[0]["bandwidth"], "100 MHz")
        self.assertEqual(ca[1]["bandwidth"], "90 MHz")
        self.assertEqual(ca[1]["state"], "ACTIVE")
        self.assertEqual(ca[2]["band"], "n25")
        self.assertEqual(ca[2]["state"], "CONFIGURED")

    def test_parse_qrsrp_4x4(self):
        ants = sc.parse_qrsrp("+QRSRP: -84,-86,-85,-140,NR5G\r\nOK")
        self.assertEqual(len(ants), 4)
        self.assertEqual(ants[0]["rsrp"], -84)
        self.assertTrue(ants[0]["active"])
        self.assertIsNone(ants[3]["rsrp"])
        self.assertFalse(ants[3]["active"])

    def test_parse_qtemp(self):
        temps = sc.parse_qtemp('+QTEMP:"modem-ambient-usr","41"\r\n+QTEMP:"pa-therm0-usr","47"\r\nOK')
        self.assertEqual(temps["modem-ambient-usr"], 41)
        self.assertEqual(temps["pa-therm0-usr"], 47)

    def test_parse_qscan_and_qnerbcelinfo(self):
        raw = (
            '+QSCAN: "NR5G",310,260,504990,412,-84,-10,23,41,12,1\r\n'
            '+QSCAN: "LTE",310,260,66536,105,-93,-11,14,66,5\r\n'
            '+QNERBCELINFO: "NR",627264,619,-104,-26,5,32\r\n'
        )
        cells = sc.parse_qscan(raw)
        self.assertEqual(len(cells), 3)
        self.assertEqual(cells[0]["pci"], 412)  # sorted strongest RSRP first
        self.assertEqual(cells[0]["band"], "n41")
        self.assertEqual(cells[2]["pci"], 619)

    def test_parse_qnwprefcfg(self):
        raw = '+QNWPREFCFG: "nr5g_band",2:25:41:71:77\r\n+QNWPREFCFG: "mode_pref",NR5G:LTE\r\nOK'
        out = sc.parse_qnwprefcfg(raw)
        self.assertEqual(out["nr5g_band"], [2, 25, 41, 71, 77])
        self.assertEqual(out["mode_pref"], "NR5G:LTE")

    def test_payload_builders(self):
        ttl = sc.build_wapi_ttl_payload(True, 65, 65, True, 5)
        self.assertEqual(ttl, {"enabled": "1", "ttl": 65, "ttlv6": 65, "reapply": "1", "time": 5})
        cl = sc.build_wapi_cell_lock_payload(True, 504990, 412, band=41, scs="1")
        self.assertEqual(cl, {"enable": 1, "freq": 504990, "pci": 412, "scs": "1", "band": 41})
        self.assertEqual(sc.build_at_nr5g_lock_cmd(True, 412, 504990, 30, 41), 'AT+QNWLOCK="common/5g",412,504990,30,41')
        self.assertEqual(sc.build_at_nr5g_lock_cmd(False), 'AT+QNWLOCK="common/5g",0')
        self.assertEqual(sc.format_band_colon_str([77, 41, 2, 41]), "2:41:77")

    def test_parse_sms_text(self):
        raw = '+CMGL: 0,"REC READ","+15551234567","","26/12/21,14:22:10-24"\r\nHello 5G\r\nOK'
        msgs = sc.parse_sms_text(raw)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["number"], "+15551234567")
        self.assertEqual(msgs[0]["body"], "Hello 5G")


class TestWapiClientMocked(unittest.TestCase):
    def test_login_and_auto_relogin_on_1006(self):
        client = sc.SuncommWapiClient("192.168.88.1", password="secret")
        calls = []

        def fake_raw_post(module, api, param=None, mid=None, sid=None, timeout=None):
            calls.append((module, api, param, mid, sid))
            if module == "login" and api == "login":
                return {"errcode": 0, "result": {"sid": "sid_new_123"}}
            if len(calls) == 2:
                return {"errcode": -1006}  # expired session triggers relogin
            return {"errcode": 0, "result": {"result": "RM551EGLAAR01A04M8G\r\nOK"}}

        client._raw_post = fake_raw_post
        out = client.at_cmd("AT+QGMR")
        self.assertIn("RM551EGL", out)
        self.assertEqual(calls[0][0], "login")
        self.assertEqual(calls[0][2]["password"], sc.encode_wapi_password("secret"))
        self.assertEqual(calls[1][0], "lte")
        self.assertEqual(calls[1][1], "at_cmd")
        self.assertEqual(calls[1][3], 0)
        self.assertEqual(calls[2][0], "login")  # relogged in


class TestConfigAndHttpRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        sc.CONFIG_DIR = Path(cls.tmpdir.name)
        sc.CONFIG_PATH = sc.CONFIG_DIR / "config.json"
        cls.app = sc.SuncommApp(force_demo=True)
        cls.server = sc.ThreadingHTTPServer(("127.0.0.1", 0), sc.make_handler(cls.app))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmpdir.cleanup()

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"} if body is not None else {}
        payload = json.dumps(body) if body is not None else None
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, raw

    def test_static_root_and_status(self):
        st, html = self._req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("Suncomm Control Center", html)
        st, raw = self._req("GET", "/api/status")
        self.assertEqual(st, 200)
        d = json.loads(raw)
        self.assertTrue(d["demo"])
        self.assertGreaterEqual(len(d["at_presets"]), 8)

    def test_overview_and_aim(self):
        st, raw = self._req("GET", "/api/overview")
        self.assertEqual(st, 200)
        d = json.loads(raw)
        self.assertEqual(len(d["antennas"]), 4)
        self.assertGreaterEqual(len(d["ca"]), 2)
        st, raw = self._req("GET", "/api/aim")
        self.assertEqual(st, 200)
        a = json.loads(raw)
        self.assertIsNotNone(a["rsrp"])
        self.assertEqual(len(a["antennas"]), 4)

    def test_bands_and_cell_lock_and_scan(self):
        st, raw = self._req("POST", "/api/bands", {"nr5g_bands": [41, 77], "perl": "NR5G-SA"})
        self.assertEqual(st, 200)
        st, raw = self._req("GET", "/api/bands")
        self.assertEqual(json.loads(raw)["nr5g_bands"], [41, 77])

        st, _ = self._req("POST", "/api/cell-lock", {"enable": True, "rat": "NR5G", "arfcn": 504990, "pci": 412, "band": 41, "scs": "1"})
        self.assertEqual(st, 200)
        st, raw = self._req("GET", "/api/cell-lock")
        self.assertTrue(json.loads(raw)["nr5g"]["enabled"])

        st, raw = self._req("POST", "/api/cell-scan", {})
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(json.loads(raw)["neighbors"]), 3)

    def test_network_ttl_ippass_port_fan_apn(self):
        st, _ = self._req("POST", "/api/network/ttl", {"enabled": True, "ttl": 65, "ttlv6": 65})
        self.assertEqual(st, 200)
        st, _ = self._req("POST", "/api/network/ippass", {"enabled": True})
        self.assertEqual(st, 400)  # v1.2.0: direct toggle disabled; use /api/keep preflight + confirm
        st, raw = self._req("POST", "/api/keep/preflight", {"enable": True})
        self.assertEqual(st, 200)
        tok = json.loads(raw)["token"]
        st, _ = self._req("POST", "/api/keep/passthrough", {"token": tok, "confirm": True})
        self.assertEqual(st, 200)
        st, _ = self._req("POST", "/api/network/port", {"role": "LAN"})
        self.assertEqual(st, 200)
        st, _ = self._req("POST", "/api/network/fan", {"temp": 65})
        self.assertEqual(st, 200)
        st, _ = self._req("POST", "/api/network/apn", {"action": "add", "name": "TestAPN", "apn": "test.apn"})
        self.assertEqual(st, 200)
        st, raw = self._req("GET", "/api/network")
        net = json.loads(raw)
        self.assertTrue(net["ip_passthrough"]["enabled"])
        self.assertEqual(net["fan_target_c"], 65)

    def test_at_sms_watchdog_snapshot_and_config_permissions(self):
        st, raw = self._req("POST", "/api/at", {"cmd": "AT+QRSRP"})
        self.assertEqual(st, 200)
        self.assertIn("+QRSRP", json.loads(raw)["output"])

        st, raw = self._req("GET", "/api/sms")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(json.loads(raw)["messages"]), 1)

        # v1.6.2: Watchdog live arming is refused server-side; preview settings still save with enabled False.
        st, _ = self._req("POST", "/api/watchdog", {"enabled": True, "action": "radio_bounce", "min_sinr": 5})
        self.assertEqual(st, 400)
        st, _ = self._req("POST", "/api/watchdog", {"enabled": False, "action": "radio_bounce", "min_sinr": 5})
        self.assertEqual(st, 200)

        st, raw = self._req("GET", "/api/snapshot")
        self.assertEqual(st, 200)
        snap = json.loads(raw)
        self.assertEqual(snap["app"], "suncomm-ui")

        # Config save: verify 0600 permissions and password redaction
        st, raw = self._req("POST", "/api/config", {"mode": "demo", "host": "192.168.88.1", "password": "topsecretvalue"})
        self.assertEqual(st, 200)
        cfg_resp = json.loads(raw)["config"]
        self.assertTrue(cfg_resp["has_password"])
        self.assertEqual(cfg_resp["password"], "")
        if sys.platform != "win32":
            mode = stat.S_IMODE(os.stat(sc.CONFIG_PATH).st_mode)
            self.assertEqual(mode, 0o600)




    def test_wapi_port_mode_and_error_message(self):
        calls = []
        client = sc.SuncommWapiClient("192.168.88.1", 80, "secret")
        def fake_call(module, api, param=None, mid=None):
            calls.append((module, api, param, mid))
            return {"errcode": 0}
        client.call = fake_call
        r1 = client.set_port_mode("LAN")
        self.assertTrue(r1["ok"])
        self.assertEqual(calls[-1], ("wan", "set", {"network": "lan"}, None))
        r2 = client.set_port_mode("WAN")
        self.assertTrue(r2["ok"])
        self.assertEqual(calls[-1], ("wan", "set", {"network": "wan"}, None))

        def fail_call(module, api, param=None, mid=None):
            return {"errcode": -1001, "errmsg": "bad param"}
        client.call = fail_call
        r3 = client.set_port_mode("LAN")
        self.assertFalse(r3["ok"])
        self.assertIn("-1001", r3["error"])
        self.assertIn("bad param", r3["error"])


class TestRfReadoutRegressionsV102(unittest.TestCase):
    """Regression tests built from live RM551E-GL output (NR5G-SA, 3CC). Identifiers replaced with dummies."""

    QENG_SA_IDLE = ('AT+QENG="servingcell"\r\r\n'
                    '+QENG: "servingcell","NOCONN","NR5G-SA","TDD",310,260,1A2B3C4D5,412,ABC123,504990,41,16,-87,-10,19,1,-\r\n\r\nOK\r\n')
    QCAINFO_SA_3CC = ('AT+QCAINFO\r\r\n'
                      '+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,-87,-11,1735\r\n'
                      '+QCAINFO: "SCC",124410,3,"NR5G BAND 71",1,304,1,3,124410,-91,-13,121\r\n'
                      '+QCAINFO: "SCC",524000,11,"NR5G BAND 41",1,412,0,-,-,-88,-11,1600\r\n\r\nOK\r\n')

    def test_serving_bandwidth_code_16_is_not_16_mhz(self):
        s = sc.parse_qeng_servingcell(self.QENG_SA_IDLE)
        self.assertEqual(s["band"], "n41")
        self.assertNotEqual(s["bandwidth"], "16 MHz")
        self.assertEqual(s["bandwidth"], "45 MHz")  # manual: <NR_DL_bandwidth> 16 = 45 MHz
        self.assertEqual((s["rsrp"], s["rsrq"], s["sinr"]), (-87, -10, 19))

    def test_unknown_nr_bandwidth_code_never_shown_as_mhz(self):
        raw = self.QENG_SA_IDLE.replace(",41,16,-87", ",41,27,-87")
        s = sc.parse_qeng_servingcell(raw)
        self.assertEqual(s["bandwidth"], "")
        ca = sc.parse_qcainfo(self.QCAINFO_SA_3CC.replace('"PCC",504990,12,', '"PCC",504990,27,'))
        self.assertEqual(ca[0]["bandwidth"], "")

    def test_idle_serving_bandwidth_uses_qcainfo_pcc(self):
        s = sc.parse_qeng_servingcell(self.QENG_SA_IDLE)
        ca = sc.parse_qcainfo(self.QCAINFO_SA_3CC)
        sc.reconcile_serving_bandwidth(s, ca)
        self.assertEqual(s["bandwidth"], "100 MHz")
        self.assertEqual(s["bandwidth_source"], "qcainfo_pcc")

    def test_connected_serving_bandwidth_keeps_decoded_qeng_value(self):
        s = sc.parse_qeng_servingcell(self.QENG_SA_IDLE.replace('"NOCONN"', '"CONNECT"'))
        sc.reconcile_serving_bandwidth(s, sc.parse_qcainfo(self.QCAINFO_SA_3CC))
        self.assertEqual(s["bandwidth"], "45 MHz")

    def test_qcainfo_nr_sa_3cc_real_layout(self):
        ca = sc.parse_qcainfo(self.QCAINFO_SA_3CC)
        self.assertEqual(len(ca), 3)
        pcc, scc71, scc41 = ca
        self.assertEqual((pcc["role"], pcc["band"], pcc["bandwidth"], pcc["pci"]), ("PCC", "n41", "100 MHz", 412))
        self.assertEqual((pcc["rsrp"], pcc["rsrq"], pcc["sinr"]), (-87, -11, 17.35))
        self.assertEqual((scc71["role"], scc71["band"], scc71["bandwidth"], scc71["pci"]), ("SCC", "n71", "20 MHz", 304))
        self.assertEqual((scc71["rsrp"], scc71["rsrq"], scc71["sinr"]), (-91, -13, 1.21))
        self.assertEqual(scc71["state"], "CONFIGURED")
        self.assertTrue(scc71["ul_configured"])
        self.assertEqual((scc41["band"], scc41["bandwidth"], scc41["pci"]), ("n41", "90 MHz", 412))
        self.assertEqual((scc41["rsrp"], scc41["rsrq"], scc41["sinr"]), (-88, -11, 16))
        self.assertFalse(scc41["ul_configured"])
        for c in ca:
            if c["rsrp"] is not None:
                self.assertLessEqual(c["rsrp"], -44)
            if c["sinr"] is not None:
                self.assertTrue(-23 <= c["sinr"] <= 40)

    def test_qcainfo_negative_scaled_snr(self):
        ca = sc.parse_qcainfo('+QCAINFO: "SCC",124410,3,"NR5G BAND 71",1,304,1,3,124410,-91,-12,-54\r\nOK')
        self.assertEqual(ca[0]["sinr"], -0.54)

    def test_qcainfo_impossible_values_become_none(self):
        ca = sc.parse_qcainfo('+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,1,3,135620\r\nOK')
        self.assertIsNone(ca[0]["rsrp"])
        self.assertIsNone(ca[0]["sinr"])

    def test_qcainfo_joined_scc_rows(self):
        raw = ('+QCAINFO: "PCC",504990,12,"NR5G BAND 41",412,-87,-11,1735\r\n'
               '+QCAINFO: "SCC",124410,3,"NR5G BAND 71",1,304,0,-,-+QCAINFO: "SCC",524000,11,"NR5G BAND 41",1,412,0,-,-,-88,-11,1600\r\nOK')
        ca = sc.parse_qcainfo(raw)
        self.assertEqual(len(ca), 3)
        self.assertIsNone(ca[1]["rsrp"])
        self.assertEqual(ca[2]["rsrp"], -88)

    def test_qcainfo_lte_pcc_layout_unchanged(self):
        ca = sc.parse_qcainfo('+QCAINFO: "PCC",300,100,"LTE BAND 1",1,23,-66,-12,-34,30\r\n'
                              '+QCAINFO: "SCC",1575,100,"LTE BAND 3",2,43,-64,-7,-24,30,0,-,-\r\nOK')
        self.assertEqual((ca[0]["band"], ca[0]["bandwidth"], ca[0]["pci"], ca[0]["rsrp"], ca[0]["sinr"]), ("B1", "20 MHz", 23, -66, 30))
        self.assertEqual((ca[1]["pci"], ca[1]["rsrp"], ca[1]["rsrq"], ca[1]["sinr"], ca[1]["state"]), (43, -64, -7, 30, "ACTIVE"))

    def test_serving_sentinel_values_become_none(self):
        s = sc.parse_qeng_servingcell(self.QENG_SA_IDLE.replace("-87,-10,19", "-87,2147483647,2147483647"))
        self.assertIsNone(s["rsrq"])
        self.assertIsNone(s["sinr"])

    def test_qrsrp_live_format_and_invalid(self):
        ants = sc.parse_qrsrp('+QRSRP: -90,-85,-140,-32768,NR5G\r\n\r\nOK\r\n')
        self.assertEqual([a["rsrp"] for a in ants], [-90, -85, None, None])

    def test_qtemp_live_format_drops_minus_273(self):
        temps = sc.parse_qtemp('+QTEMP: "sdr0","40"\r\n+QTEMP: "mmw0","-273"\r\n+QTEMP: "cpuss-0","43"\r\nOK')
        self.assertEqual(temps, {"sdr0": 40, "cpuss-0": 43})

    def test_demo_lines_use_real_format_and_parse(self):
        d = sc.DemoModemClient()
        s = sc.parse_qeng_servingcell(d.at_cmd('AT+QENG="servingcell"'))
        ca = sc.parse_qcainfo(d.at_cmd("AT+QCAINFO"))
        self.assertEqual(s["bandwidth_code"], 16)
        sc.reconcile_serving_bandwidth(s, ca)
        self.assertEqual(s["bandwidth"], "100 MHz")
        self.assertEqual(len(ca), 3)
        self.assertEqual(ca[1]["rsrp"], -89)
        self.assertEqual(ca[2]["sinr"], 20.5)

    def test_wapi_overview_traffic_keys_and_bandwidth(self):
        c = sc.SuncommWapiClient("192.168.88.1", password="x")
        responses = {
            ("system", "get_info"): {"uptime": 1764852, "cpu_percent": 2, "mem_percent": 27},
            ("lte", "get_runtime"): {"info": {"LTE_RSRQ": 2147483647, "LTE_SINR": 2147483647}, "status": {"ipv4addr": "192.0.2.2"}},
            ("lte", "get_fan"): {"temp": "65"},
            ("ntraffic", "get_total"): {"txbytes": 12426078296, "rxbytes": 114872250725},
        }
        at = {
            'AT+QENG="servingcell"': self.QENG_SA_IDLE,
            "AT+QCAINFO": self.QCAINFO_SA_3CC,
            "AT+QRSRP": "+QRSRP: -90,-85,-140,-140,NR5G\r\nOK",
            "AT+QTEMP": '+QTEMP: "sdr0","40"\r\nOK',
            "AT+QGMR": "RM551EGL_DEMO\r\nOK",
        }
        c.call = lambda module, api, param=None, mid=None, timeout=None: {"errcode": 0, "result": responses.get((module, api), {})}
        c.at_cmd = lambda cmd, timeout=15.0: at.get(cmd, "OK")
        ov = c.get_overview()
        self.assertEqual(ov["wan"]["rx_bytes"], 114872250725)
        self.assertEqual(ov["wan"]["tx_bytes"], 12426078296)
        self.assertEqual(ov["serving"]["bandwidth"], "100 MHz")
        self.assertEqual(ov["ca"][1]["rsrp"], -91)
        self.assertEqual(ov["device"]["uptime_sec"], 1764852)


class TestUptimeSeparationV103(unittest.TestCase):
    """Router uptime and WAN session uptime must never be swapped or used as fallbacks for each other."""

    ROUTER_UP = 1765216   # system.get_info uptime (~20.4 days)
    WAN_UP = 137038       # lte.get_runtime status.uptime (~1d 14h)

    def _wapi(self, sys_info, status):
        c = sc.SuncommWapiClient("192.168.88.1", password="x")
        responses = {
            ("system", "get_info"): sys_info,
            ("lte", "get_runtime"): {"info": {}, "status": status, "ipv6status": {"uptime": self.WAN_UP - 6}},
            ("lte", "get_fan"): {"temp": "65"},
            ("ntraffic", "get_total"): {"rxbytes": 114880927403, "txbytes": 12428286579},
        }
        c.call = lambda module, api, param=None, mid=None, timeout=None: {"errcode": 0, "result": responses.get((module, api), {})}
        c.at_cmd = lambda cmd, timeout=15.0: "OK"
        return c.get_overview()

    def test_wapi_wan_and_router_uptime_are_separate(self):
        ov = self._wapi({"uptime": self.ROUTER_UP}, {"uptime": self.WAN_UP, "ipv4addr": "192.0.2.2"})
        self.assertEqual(ov["wan"]["uptime_sec"], self.WAN_UP)
        self.assertEqual(ov["device"]["uptime_sec"], self.ROUTER_UP)

    def test_wapi_missing_wan_uptime_is_none_not_router(self):
        ov = self._wapi({"uptime": self.ROUTER_UP}, {"ipv4addr": "192.0.2.2"})
        self.assertIsNone(ov["wan"]["uptime_sec"])
        self.assertEqual(ov["device"]["uptime_sec"], self.ROUTER_UP)

    def test_wapi_missing_router_uptime_is_none_not_wan(self):
        ov = self._wapi({}, {"uptime": self.WAN_UP})
        self.assertIsNone(ov["device"]["uptime_sec"])
        self.assertEqual(ov["wan"]["uptime_sec"], self.WAN_UP)

    def test_ssh_mode_wan_uptime_is_none(self):
        c = sc.SuncommSshClient("192.168.88.1")
        c.at_cmd = lambda cmd, timeout=18.0: "OK"
        c._run_ssh = lambda cmd, timeout=15.0: "1765216.42 7000000.00\n---\n5.15.0\n---\n\n---\n45000\n"
        ov = c.get_overview()
        self.assertEqual(ov["device"]["uptime_sec"], 1765216)
        self.assertIsNone(ov["wan"]["uptime_sec"])

    def test_demo_has_distinct_uptimes(self):
        ov = sc.DemoModemClient().get_overview()
        self.assertIsNotNone(ov["wan"]["uptime_sec"])
        self.assertNotEqual(ov["wan"]["uptime_sec"], ov["device"]["uptime_sec"])
        self.assertLess(ov["wan"]["uptime_sec"], ov["device"]["uptime_sec"])

    def test_overview_js_uses_wan_uptime_in_wan_tile(self):
        js = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("WAN IPv4 &amp; Uptime", js)
        tile = js.split("WAN IPv4 &amp; Uptime", 1)[1].split("</div></div>", 1)[0]
        self.assertIn("fmtUptime(d.wan.uptime_sec)", tile)
        self.assertNotIn("d.device.uptime_sec", tile)
        self.assertIn("fmtBytes(d.wan.rx_bytes) + ' total", js)
        self.assertEqual(js.count("fmtBytes(d.wan.rx_bytes) + ' total"), 1)
        # Router uptime is not shown: system.get_info uptime is unconfirmed as time since boot.
        self.assertNotIn("Router uptime", js)
        self.assertNotIn("fmtUptime(d.device.uptime_sec)", js)


def _dummy_key(seed: int) -> str:
    import base64 as _b64
    return _b64.b64encode(bytes((seed + i) % 256 for i in range(32))).decode()


DUMMY_PRIV = _dummy_key(1)
DUMMY_PUB = _dummy_key(50)
DUMMY_PSK = _dummy_key(100)

PROTON_LIKE_CONF = f"""[Interface]
# Key for example-server
PrivateKey = {DUMMY_PRIV}
Address = 10.2.0.2/32
DNS = 10.2.0.1

[Peer]
# example
PublicKey = {DUMMY_PUB}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = 203.0.113.10:51820
"""


class TestConnectedDevicesV110(unittest.TestCase):
    SAMPLE = {"errcode": 0, "result": {"device": [
        {"hostname": "example-laptop", "ipaddr": "192.168.88.21", "macaddr": "02:00:00:00:00:21", "access": "LAN"},
        {"hostname": "unknown", "ipaddr": "192.168.88.34", "macaddr": "020000000034", "access": "2.4G"},
    ]}}

    def test_devices_shape_from_stock_ui(self):
        out = sc.parse_ntraffic_devices(self.SAMPLE)
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["devices"]), 2)
        a, b = out["devices"]
        self.assertEqual((a["name"], a["ip"], a["mac"], a["conn_kind"], a["conn_label"]),
                         ("example-laptop", "192.168.88.21", "02:00:00:00:00:21", "wired", "Wired"))
        self.assertIsNone(b["name"])  # "unknown" hostname -> unavailable
        self.assertEqual(b["mac"], "02:00:00:00:00:34")
        self.assertEqual(b["conn_label"], "Wi-Fi 2.4 GHz")
        self.assertIsNone(a["traffic"])
        self.assertFalse(out["traffic_available"])

    def test_devices_empty_list(self):
        out = sc.parse_ntraffic_devices({"errcode": 0, "result": {"device": []}})
        self.assertTrue(out["ok"])
        self.assertEqual(out["devices"], [])

    def test_devices_missing_fields_and_missing_list(self):
        out = sc.parse_ntraffic_devices({"errcode": 0, "result": {"device": [{"ipaddr": "192.168.88.9"}]}})
        d = out["devices"][0]
        self.assertIsNone(d["name"])
        self.assertIsNone(d["mac"])
        self.assertIsNone(d["conn_label"])
        out2 = sc.parse_ntraffic_devices({"errcode": 0, "result": {}})
        self.assertTrue(out2["ok"])
        self.assertEqual(out2["devices"], [])
        out3 = sc.parse_ntraffic_devices({"errcode": 0})
        self.assertTrue(out3["ok"])

    def test_devices_unknown_access_shown_raw(self):
        out = sc.parse_ntraffic_devices({"errcode": 0, "result": {"device": [{"access": "MESH"}]}})
        self.assertEqual(out["devices"][0]["conn_label"], "MESH")
        self.assertIsNone(out["devices"][0]["conn_kind"])

    def test_devices_error_responses(self):
        out = sc.parse_ntraffic_devices({"errcode": -1006})
        self.assertFalse(out["ok"])
        self.assertIn("-1006", out["error"])
        out = sc.parse_ntraffic_devices({"errcode": 0, "result": {"device": "oops"}})
        self.assertFalse(out["ok"])
        self.assertFalse(sc.parse_ntraffic_devices([])["ok"])

    def test_dhcp_reservations(self):
        res = sc.parse_dhcp_hosts({"errcode": 0, "result": {"host": [
            {"enabled": "1", "mac": "02:00:00:00:00:21", "ip": "192.168.88.21", "comment": "example-laptop"}], "maxnum": 64}})
        self.assertEqual(res[0]["mac"], "02:00:00:00:00:21")
        self.assertTrue(res[0]["enabled"])
        self.assertEqual(sc.parse_dhcp_hosts({"errcode": -1004}), [])
        self.assertEqual(sc.parse_dhcp_hosts({"errcode": 0, "result": {}}), [])
        single = sc.parse_dhcp_hosts({"errcode": 0, "result": {"host": {"mac": "02-00-00-00-00-22", "ip": "192.168.88.22"}}})
        self.assertEqual(single[0]["mac"], "02:00:00:00:00:22")

    def test_demo_devices_endpoint(self):
        d = sc.DemoModemClient().get_devices()
        self.assertTrue(d["ok"])
        self.assertTrue(d["example"])
        self.assertGreaterEqual(len(d["devices"]), 2)


class TestPortLabelsV110(unittest.TestCase):
    def test_demo_ports_are_marked_rated_with_unknown_link(self):
        n = sc.DemoModemClient().get_network()
        for p in n["ports"]:
            self.assertEqual(p["speed_kind"], "rated")
            self.assertIsNone(p["link"])
            self.assertNotIn("Link Down", p["speed"])
        self.assertIn("Rated", n["ports_note"])


class TestWireGuardParserV110(unittest.TestCase):
    def test_proton_like_conf(self):
        import wgconf
        c = wgconf.parse_wireguard_conf(PROTON_LIKE_CONF)
        self.assertEqual(c["interface"]["addresses"], ["10.2.0.2/32"])
        self.assertEqual(c["interface"]["dns"], ["10.2.0.1"])
        self.assertEqual(c["peer"]["endpoint_host"], "203.0.113.10")
        self.assertEqual(c["peer"]["endpoint_port"], 51820)
        self.assertIsNone(c["peer"]["preshared_key"])
        self.assertIsNone(c["interface"]["listen_port"])

    def test_optional_fields_and_ipv6_endpoint(self):
        import wgconf
        conf = PROTON_LIKE_CONF.replace("DNS = 10.2.0.1", "DNS = 10.2.0.1, fd00::1\nMTU = 1380\nListenPort = 51821")
        conf = conf.replace("Endpoint = 203.0.113.10:51820", f"Endpoint = [2001:db8::1]:51820\nPersistentKeepalive = 25\nPresharedKey = {DUMMY_PSK}")
        c = wgconf.parse_wireguard_conf(conf)
        self.assertEqual(c["interface"]["mtu"], 1380)
        self.assertEqual(c["interface"]["listen_port"], 51821)
        self.assertEqual(c["peer"]["endpoint_host"], "2001:db8::1")
        self.assertEqual(c["peer"]["persistent_keepalive"], 25)
        self.assertEqual(c["peer"]["preshared_key"], DUMMY_PSK)

    def test_scripts_are_ignored_not_executed(self):
        import wgconf
        conf = PROTON_LIKE_CONF.replace("DNS = 10.2.0.1", "DNS = 10.2.0.1\nPostUp = touch /tmp/wgconf-should-not-exist\nPreDown = echo hi")
        c = wgconf.parse_wireguard_conf(conf)
        self.assertIn("PostUp", c["ignored"])
        self.assertTrue(any("never executed" in w for w in c["warnings"]))
        self.assertFalse(os.path.exists("/tmp/wgconf-should-not-exist"))

    def test_rejections(self):
        import wgconf
        bad = {
            "empty": "",
            "multi-peer": PROTON_LIKE_CONF + "\n[Peer]\nPublicKey = " + DUMMY_PSK + "\nAllowedIPs = 10.0.0.0/8\nEndpoint = 203.0.113.11:51820\n",
            "no peer": PROTON_LIKE_CONF.split("[Peer]")[0],
            "bad key": PROTON_LIKE_CONF.replace(DUMMY_PRIV, "not-a-key"),
            "bad endpoint": PROTON_LIKE_CONF.replace("203.0.113.10:51820", "203.0.113.10"),
            "bad port": PROTON_LIKE_CONF.replace(":51820", ":70000"),
            "openvpn": "client\ndev tun\nproto udp\nremote vpn.example 1194\n",
            "bad address": PROTON_LIKE_CONF.replace("10.2.0.2/32", "999.1.1.1/32"),
        }
        for name, conf in bad.items():
            with self.assertRaises(wgconf.WireGuardConfigError, msg=name) as cm:
                wgconf.parse_wireguard_conf(conf)
            self.assertNotIn(DUMMY_PRIV, str(cm.exception))


class TestVpnMappingAndControllerV110(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_cfg = (sc.CONFIG_DIR, sc.CONFIG_PATH, sc.VPN_BACKUP_PATH)
        sc.CONFIG_DIR = Path(self.tmp.name)
        sc.CONFIG_PATH = sc.CONFIG_DIR / "config.json"
        sc.VPN_BACKUP_PATH = sc.CONFIG_DIR / "vpn-previous.json"
        self.app = sc.SuncommApp(force_demo=True)
        self.vpn = sc.VpnController(self.app)
        sc.VPN_PENDING.clear()

    def tearDown(self):
        sc.CONFIG_DIR, sc.CONFIG_PATH, sc.VPN_BACKUP_PATH = self._old_cfg
        self.tmp.cleanup()

    def test_mapping_missing_optional_fields(self):
        import wgconf
        parsed = wgconf.parse_wireguard_conf(PROTON_LIKE_CONF)
        param, notes = sc.build_wireguard_vpn_param(parsed, mode="global")
        self.assertEqual(param["proto"], "wireguard")
        self.assertEqual(param["disabled"], "0")
        self.assertEqual(param["mode"], "global")
        self.assertNotIn("port", param)
        self.assertNotIn("mtu", param)
        self.assertNotIn("persistent_keepalive", param)
        self.assertNotIn("preshared_key", param)
        self.assertEqual(param["peerdns"], "0")
        self.assertEqual(param["ipv4dns1"], "10.2.0.1")
        self.assertEqual(param["ipv4dns2"], "10.2.0.1")
        self.assertEqual(param["allowed_ips"], "0.0.0.0/0,::/0")

    def test_mapping_clears_stale_psk_without_inventing(self):
        import wgconf
        parsed = wgconf.parse_wireguard_conf(PROTON_LIKE_CONF)
        param, notes = sc.build_wireguard_vpn_param(parsed, previous={"preshared_key": DUMMY_PSK})
        self.assertEqual(param["preshared_key"], "")

    def test_preview_masks_keys(self):
        r = self.vpn.preview(PROTON_LIKE_CONF, "global")
        self.assertTrue(r["ok"])
        blob = json.dumps(r)
        self.assertNotIn(DUMMY_PRIV, blob)
        self.assertIn("private_key_masked", r["preview"])

    def test_preview_rejects_bad_conf(self):
        r = self.vpn.preview("client\ndev tun\n", "global")
        self.assertFalse(r["ok"])
        self.assertTrue(r["error"])

    def test_apply_requires_confirmation_and_backs_up_0600(self):
        r = self.vpn.preview(PROTON_LIKE_CONF)
        self.assertFalse(self.vpn.apply(r["token"], confirm=False)["ok"])
        r = self.vpn.preview(PROTON_LIKE_CONF)
        res = self.vpn.apply(r["token"], confirm=True)
        self.assertTrue(res["ok"])
        self.assertNotIn("resp", res)
        self.assertTrue(sc.VPN_BACKUP_PATH.exists())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(sc.VPN_BACKUP_PATH).st_mode), 0o600)
        saved = json.loads(sc.VPN_BACKUP_PATH.read_text())["settings"]
        self.assertEqual(saved["proto"], "l2tp")
        demo = self.app.get_client()
        self.assertEqual(demo._vpn["proto"], "wireguard")
        self.assertEqual(demo._vpn["private_key"], DUMMY_PRIV)
        # token is single use
        self.assertFalse(self.vpn.apply(r["token"], confirm=True)["ok"])

    def test_disable_keeps_original_backup_and_restore(self):
        r = self.vpn.preview(PROTON_LIKE_CONF)
        self.vpn.apply(r["token"], confirm=True)
        self.assertTrue(self.vpn.disable(confirm=True)["ok"])
        demo = self.app.get_client()
        self.assertEqual(demo._vpn["disabled"], "1")
        self.assertEqual(demo._vpn["proto"], "wireguard")
        saved = json.loads(sc.VPN_BACKUP_PATH.read_text())["settings"]
        self.assertEqual(saved["proto"], "l2tp")  # original preserved, not overwritten by disable
        self.assertTrue(self.vpn.restore(confirm=True)["ok"])
        self.assertEqual(demo._vpn["proto"], "l2tp")
        self.assertFalse(sc.VPN_BACKUP_PATH.exists())
        self.assertFalse(self.vpn.restore(confirm=True)["ok"])

    def test_status_hides_keys_and_handles_errors(self):
        r = self.vpn.preview(PROTON_LIKE_CONF)
        self.vpn.apply(r["token"], confirm=True)
        st = self.vpn.status()
        self.assertTrue(st["ok"])
        self.assertTrue(st["has_private_key"])
        self.assertNotIn(DUMMY_PRIV, json.dumps(st))
        self.assertFalse(sc.parse_vpn_status({"errcode": -1006})["ok"])
        self.assertFalse(sc.parse_vpn_status({"errcode": 0})["ok"])
        ok = sc.parse_vpn_status({"errcode": 0, "result": {"status": "1", "ipaddr": "10.2.0.2", "disabled": "0"}})
        self.assertTrue(ok["connected"])

    def test_ssh_mode_vpn_unavailable(self):
        c = sc.SuncommSshClient("192.168.88.1")
        with self.assertRaises(RuntimeError):
            c.vpn_read_raw()


if __name__ == "__main__":
    unittest.main()
