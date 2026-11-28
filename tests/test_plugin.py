"""
Offline tests for the Husqvarna Automower plugin.

The plugin runs against a fake of the Domoticz Extended plugin framework
(tests/fakes/DomoticzEx.py), an httpx MockTransport that imitates the Automower Connect
API (tests/fake_api.py) and, for the websocket tests, a local websocket server
(tests/ws_server.py, needs the python packages 'websockets' and 'websocket-client').
No Husqvarna account, Domoticz or network is needed.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""
import copy
import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(HERE, 'fakes'), HERE, ROOT]

import DomoticzEx      # noqa: E402  (fake)
import fake_api        # noqa: E402

try:
    import websocket   # noqa: F401  (websocket-client, used by the plugin)
    import ws_server   # needs 'websockets'
    WS_AVAILABLE = True
except ImportError:
    WS_AVAILABLE = False

MOWER = 'Brabander R4'
INITIAL_STATE = copy.deepcopy(fake_api.STATE)
SWITCH = {'fail_login': False, 'slow_sec': 0}

_original_handler = fake_api.handler
def _handler(request):
    url = str(request.url)
    if 'oauth2/token' in url and SWITCH['fail_login']:
        fake_api.CALLS.append((request.method, url, None, b''))
        raise httpx.ConnectError('network down', request=request)
    if request.method == 'GET' and url.endswith(fake_api.MOWER_ID) and SWITCH['slow_sec']:
        time.sleep(SWITCH['slow_sec'])
    return _original_handler(request)
fake_api.handler = _handler
fake_api.install()

if WS_AVAILABLE:
    ws_server.start()


class PluginTestCase(unittest.TestCase):
    """Every test gets a freshly imported plugin (it owns threads and module state)."""

    websocket = False
    debug = '0'

    def setUp(self):
        self.home = tempfile.mkdtemp()
        with open(os.path.join(ROOT, 'Husqvarna.json.example')) as f:
            config = json.load(f)
        config['websocket'] = self.websocket
        with open(os.path.join(self.home, 'Husqvarna.json'), 'w') as f:
            json.dump(config, f)
        DomoticzEx.LOG.clear()
        fake_api.CALLS.clear()
        fake_api.STATE.clear(); fake_api.STATE.update(copy.deepcopy(INITIAL_STATE))
        SWITCH.update(fail_login=False, slow_sec=0)
        for name in ('plugin', 'Husqvarna', 'HusqvarnaWebsocket', 'domoticzEx_tools'):
            sys.modules.pop(name, None)
        self.plugin = importlib.import_module('plugin')
        DomoticzEx.PLUGIN = self.plugin
        if WS_AVAILABLE:
            ws_server.AUTH.clear()
            self.plugin.HusqvarnaWebsocket.WS_URL = ws_server.URL
            self.plugin.HusqvarnaWebsocket.KEEPALIVE_INTERVAL = 1
            self.plugin.HusqvarnaWebsocket.RECV_TIMEOUT = 0.5
        self.plugin.Husqvarna.ApiConfig.RETRY_DELAY = 0.01
        self.plugin.Devices = {}
        self.plugin.Images = {}
        self.plugin.Parameters = {'Mode1': 'cid', 'Mode2': 'supersecret', 'Mode5': '2', 'Mode6': self.debug,
                                  'HomeFolder': self.home + '/', 'Name': 'Husqvarna'}
        self.plugin.Settings = {'Location': '50.84;4.34', 'Title': 'Home'}
        self.P = self.plugin._plugin
        self.U = self.plugin.UnitId

    def tearDown(self):
        try:
            self.plugin.onStop()
        finally:
            shutil.rmtree(self.home, ignore_errors=True)

    # --- helpers ---
    def settle(self, n=3):
        for _ in range(n):
            self.P.tasks_queue.join(); self.plugin.onHeartbeat(); time.sleep(0.02)
        self.P.tasks_queue.join(); self.plugin.onHeartbeat()

    def start(self):
        self.plugin.onStart()
        self.settle()
        self.assertIn(MOWER, self.plugin.Devices)

    def poll(self):
        self.P.run_again = 1
        self.settle()

    def unit(self, u):
        return self.plugin.Devices[MOWER].Units.get(u)

    def level(self, name_start):
        names = self.unit(self.U.ACTIONS).Options['LevelNames'].split('|')
        return [i for i, n in enumerate(names) if n.startswith(name_start)][0] * 10

    def logged(self, text, level=None):
        return any(text in m for l, m in DomoticzEx.LOG if level is None or l == level)

    def calls(self, method, suffix):
        return [c for c in fake_api.CALLS if c[0] == method and c[1].endswith(suffix)]


class StartupTests(PluginTestCase):

    def test_devices_and_values_after_start(self):
        self.start()
        self.assertEqual(sorted(self.plugin.Devices[MOWER].Units), list(range(1, 12)))
        self.assertEqual(self.unit(self.U.RUN).nValue, 1)            # charging counts as running
        self.assertEqual(self.unit(self.U.BATTERY).sValue, '55')
        self.assertEqual(self.unit(self.U.CHARGING).nValue, 1)
        self.assertEqual(self.unit(self.U.CHARGING_CYCLES).sValue, '1234')
        self.assertEqual(self.unit(self.U.CUTTING_TIME).sValue, '986.6')
        self.assertEqual(self.unit(self.U.CUTTING).sValue, '50')
        self.assertEqual(self.unit(self.U.LOCATION).sValue, 'Parked in base')
        self.assertEqual(self.plugin.Devices[MOWER].TimedOut, 0)
        self.assertFalse([m for l, m in DomoticzEx.LOG if l == 'E'])

    def test_stop_ends_all_threads(self):
        self.start()
        t = time.time()
        self.plugin.onStop()
        self.assertLess(time.time() - t, 5)
        alive = [th.name for th in threading.enumerate()
                 if th is not threading.main_thread() and th.name in ('QueueThread', 'WebsocketThread')]
        self.assertEqual(alive, [])


class CommandTests(PluginTestCase):

    def test_start_refused_while_charging(self):
        self.start()
        self.plugin.onCommand(MOWER, self.U.ACTIONS, 'Set Level', self.level('Start'), '')
        self.settle()
        self.assertTrue(self.logged('still charging'))
        self.assertEqual(self.calls('POST', '/actions'), [])

    def test_reset_blade_usage(self):
        self.start()
        self.plugin.onCommand(MOWER, self.U.ACTIONS, 'Set Level', self.level('Reset blade usage'), '')
        self.settle()
        self.assertTrue(self.logged('has been reset'))
        self.poll()
        self.assertEqual(self.unit(self.U.BLADE_USAGE).sValue, '0.0')

    def test_park_and_resume(self):
        self.start()
        self.plugin.onCommand(MOWER, self.U.RUN, 'Off', 0, ''); self.settle(); self.poll()
        self.assertTrue(any(b'ParkUntilFurtherNotice' in c[3] for c in self.calls('POST', '/actions')))
        self.assertEqual(self.unit(self.U.CHARGING).nValue, 0)
        self.plugin.onCommand(MOWER, self.U.RUN, 'On', 0, ''); self.settle(); self.poll()
        self.assertIn('Mowing', self.unit(self.U.STATE).sValue)

    def test_cutting_height(self):
        self.start()
        self.plugin.onCommand(MOWER, self.U.CUTTING, 'Set Level', 30, '')
        self.settle()
        body = json.loads(self.calls('POST', '/settings')[-1][3])
        self.assertEqual(body['data']['attributes']['cuttingHeight'], 3)

    def test_quick_status_update_after_command(self):
        self.start()
        self.plugin.onCommand(MOWER, self.U.RUN, 'Off', 0, '')
        self.P.tasks_queue.join(); self.plugin.onHeartbeat()
        self.assertLessEqual(self.P.run_again, self.plugin.DomoticzConstants.MINUTE // 2)


class PollingTests(PluginTestCase):

    def test_normal_interval_from_hardware_setting(self):
        self.start()
        if self.P._is_night_time():
            self.skipTest('night mode active at this hour')
        self.P.run_again = 1
        self.plugin.onHeartbeat(); self.P.tasks_queue.join(); self.plugin.onHeartbeat()
        self.assertEqual(self.P.speed_status, self.plugin.UpdateSpeed.NORMAL)
        self.assertEqual(self.P.run_again, 2 * self.plugin.DomoticzConstants.MINUTE - 1)   # applied, then one heartbeat

    def test_no_duplicate_polls_while_api_is_slow(self):
        self.start()
        before = len(self.calls('GET', fake_api.MOWER_ID))
        SWITCH['slow_sec'] = 0.6
        self.P.run_again = 1
        for _ in range(8):           # 8 heartbeats while one poll takes 0.6 s
            self.plugin.onHeartbeat(); time.sleep(0.1)
        SWITCH['slow_sec'] = 0
        self.P.tasks_queue.join(); self.plugin.onHeartbeat()
        self.assertEqual(len(self.calls('GET', fake_api.MOWER_ID)) - before, 1)

    def test_night_window(self):
        self.plugin.onStart()
        p = self.P
        cases = [({'start': 22, 'end': 6}, 23, True), ({'start': 22, 'end': 6}, 12, False),
                 ({'start': 1, 'end': 5}, 3, True), ({'start': 5, 'end': 5}, 5, False)]
        real = self.plugin.datetime.datetime
        for cfg, hour, expected in cases:
            p.config.night_mode = cfg
            class Fixed(real):
                @classmethod
                def now(cls, tz=None, _h=hour):
                    return real(2026, 6, 1, _h, 0)
            self.plugin.datetime.datetime = Fixed
            try:
                self.assertEqual(p._is_night_time(), expected, (cfg, hour))
            finally:
                self.plugin.datetime.datetime = real


class LoginTests(PluginTestCase):

    def test_failed_first_login_recovers(self):
        SWITCH['fail_login'] = True
        self.plugin.onStart()
        self.settle()
        self.assertNotIn(MOWER, self.plugin.Devices)
        SWITCH['fail_login'] = False
        self.poll(); self.poll()
        self.assertIn(MOWER, self.plugin.Devices)
        self.assertEqual(self.unit(self.U.BATTERY).sValue, '55')


class DebugLogTests(PluginTestCase):
    debug = '62'

    def test_client_secret_not_logged(self):
        self.start()
        self.assertFalse(self.logged('supersecret'))


@unittest.skipUnless(WS_AVAILABLE, "needs the python packages 'websockets' and 'websocket-client'")
class WebsocketTests(PluginTestCase):
    websocket = True

    def wait_connected(self, connections=1):
        for _ in range(60):
            if self.P.websocket and self.P.websocket.connected and len(ws_server.AUTH) >= connections:
                return True
            time.sleep(0.1)
        return False

    def test_connect_events_and_reconnect(self):
        self.start()
        self.assertTrue(self.wait_connected())
        self.settle()
        self.assertEqual(ws_server.AUTH[-1], 'Bearer tok123')
        if not self.P._is_night_time():
            self.assertEqual(self.P.speed_status, self.plugin.UpdateSpeed.WEBSOCKET)
        rest_calls = len(fake_api.CALLS)
        ws_server.send({'id': fake_api.MOWER_ID, 'type': 'mower-event-v2',
                        'attributes': {'mower': {'activity': 'GOING_HOME', 'state': 'IN_OPERATION'}}})
        ws_server.send({'id': fake_api.MOWER_ID, 'type': 'battery-event-v2',
                        'attributes': {'battery': {'batteryPercent': 21}}})
        time.sleep(0.5); self.settle(1)
        self.assertIn('Going home', self.unit(self.U.STATE).sValue)
        self.assertEqual(self.unit(self.U.BATTERY).sValue, '21')
        self.assertEqual(len(fake_api.CALLS), rest_calls, 'websocket events need no REST calls')
        ws_server.drop()
        time.sleep(0.5)
        self.assertTrue(self.wait_connected(connections=2), 'reconnected after the server dropped the connection')

    def test_websocket_starts_after_failed_first_login(self):
        SWITCH['fail_login'] = True
        self.plugin.onStart()
        self.settle()
        self.assertIsNone(self.P.websocket)
        SWITCH['fail_login'] = False
        self.poll(); self.poll()
        self.assertTrue(self.wait_connected())


class ToolsTests(unittest.TestCase):

    def test_dump_config_masks_secrets(self):
        import domoticzEx_tools
        DomoticzEx.LOG.clear()
        domoticzEx_tools.dump_config_to_log({'Mode2': 's3cr3t', 'Mode1': 'x'}, {}, secret_keys=('Mode2',))
        log = '\n'.join(m for l, m in DomoticzEx.LOG)
        self.assertNotIn('s3cr3t', log)
        self.assertIn('Mode1: x', log)

    def test_get_distance(self):
        from domoticzEx_tools import get_distance
        self.assertAlmostEqual(get_distance((50.84, 4.34), (50.84, 4.34)), 0)
        self.assertAlmostEqual(get_distance((50.0, 4.0), (51.0, 4.0)), 111.2, delta=0.5)


if __name__ == '__main__':
    unittest.main()
