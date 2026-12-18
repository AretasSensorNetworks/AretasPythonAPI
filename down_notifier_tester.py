"""End-to-end tester for per-device down-notification delays.

    python down_notifier_tester.py --config config.ini
    python down_notifier_tester.py --config config.ini --delay-min 3 --report report-down-test.json

The script behaves like a real multi-sensor device, then goes quiet on purpose:

1. creates a throwaway site location and a simulated device (random, obviously fake
   MAC) with down notifications OFF — a watched device that has never reported counts
   as down immediately, which would start the 24 h notice hold before the test begins,
2. waits until the ingest accepts the new MAC, then sends reports at a device-like
   cadence (--interval, default 40 s); each report is several sensor types sent one
   after another, a few hundred ms apart, the way real hardware does,
3. checks sensorlocation/downconfig: the measured reporting interval must match the
   cadence (per sensor type — not the ms spacing between types) and the shortest
   allowed delay must be 2 x that interval (never under the platform minimum),
4. checks validation: a delay below that floor is refused, a valid one is accepted,
   and an update that omits the field keeps the stored value,
5. turns notifications on with the chosen delay (--delay-min, default 1.5) and stops
   sending; the notice (downconfig.noticeSentAt) must not come before the delay and
   must come within one notifier pass (+ slack) after it,
6. checks the 24 h hold (no second notice while still down), then resets the hold and
   expects a fresh notice on the notifier's next pass,
7. with --test-default: brings the device back, sets the delay back to the platform
   default, goes quiet again and expects a notice after the default delay,
8. removes everything it created — pass, fail or Ctrl-C.

Each notice is a real email to the account's contact address (two per run, three
with --test-default). A run takes ~8-11 min, most of it waiting for the new MAC.

Exit codes: 0 = everything passed, 1 = a check failed, 2 = setup problem.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import signal
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

from api_config import APIConfig
from auth import APIAuth
from aretas_client import APIClient
from device_service import DeviceService
from rest_helper import authed_request, ws_bool_from_response
from sensor_data_ingest import SensorDataIngest
from sensor_type_info import APISensorTypeInfo
from site_location_service import SiteLocationService
from utils import Utils

log = logging.getLogger("down_notifier_tester")

FAKE_MAC_MIN = 900_000_000_000
FAKE_MAC_MAX = 999_999_999_999
AUTHMAC_POLL_S = 10.0
POLL_S = 5.0
NOTIFIER_PASS_S = 30.0          # the down notifier's run interval
LATE_SLACK_S = 45.0             # notifier pass + ingest/harvester lag + email send

# (type, value) pairs sent per report; types are checked against the server's metadata
CANDIDATE_TYPES = [(246, 21.5), (181, 450.0), (248, 40.0)]


class SetupError(Exception):
    pass


@dataclass
class Report:
    outcome: str = "NOT_RUN"
    started_at_ms: int = 0
    finished_at_ms: int = 0
    mac: Optional[int] = None
    types: list = field(default_factory=list)
    reports_sent: int = 0
    checks: list = field(default_factory=list)        # {name, ok, detail}
    downconfig: Optional[dict] = None
    cleanup: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({'name': name, 'ok': bool(ok), 'detail': detail})
        log.info("%s %s%s", "PASS" if ok else "FAIL", name, " — " + detail if detail else "")
        return ok

    def note(self, msg: str):
        log.info(msg)
        self.notes.append(msg)


class DownNotifierTester:

    def __init__(self, config: APIConfig, opts: argparse.Namespace):
        self.o = opts
        self.auth = APIAuth(config)
        self.client = APIClient(self.auth)
        self.devices = DeviceService(self.auth)
        self.sites = SiteLocationService(self.auth)
        self.ingest = SensorDataIngest(self.auth)
        self.rpt = Report()
        self._client_id = None
        self._location = None
        self._location_created = False
        self._device = None
        self._types = []
        self._last_send_ms = 0

    # ------------------------------------------------------------------ setup

    def setup(self):
        self.rpt.started_at_ms = Utils.now_ms()
        if self.auth.get_token(refresh_if_expired=True) is None:
            raise SetupError("Could not authenticate (check API_URL / credentials)")
        if self._downconfig(None) is None:
            raise SetupError("sensorlocation/downconfig is not available — is the new API deployed?")

        meta = APISensorTypeInfo(self.auth)
        for t, v in CANDIDATE_TYPES:
            info = meta.get_sensor_type_metadata(t)
            if info is None:
                continue
            hint = info.get('rangeHint') or {}
            lo, hi = hint.get('min'), hint.get('max')
            if lo is not None and hi is not None and not (float(lo) <= v <= float(hi)):
                v = (float(lo) + float(hi)) / 2.0      # ingest silently rejects out-of-range values
            self._types.append((t, v))
            log.info("type %d = %s (%s), sending %.2f", t, info.get('label'), info.get('units'), v)
        if len(self._types) < 2:
            raise SetupError("Need at least two known sensor types to simulate a multi-sensor device")
        self.rpt.types = [t for t, _ in self._types]

        view = self.client.get_client_location_view(invalidate_cache=True)
        if view is None or not view.id:
            raise SetupError("Could not load the account's location view")
        self._client_id = view.id
        known = {int(m) for m in (view.allMacs or [])}

        name = "Down notifier tester {}".format(time.strftime("%Y-%m-%d %H:%M:%S"))
        res = self.sites.create(SiteLocationService.build(owner=self._client_id, description=name,
                                                          lat=0.0, lon=0.0, timezone="UTC"))
        if not res.get_boolean_response():
            raise SetupError("Site location create failed: {}".format(res.get_message()))
        self._location = self.sites.find_by_description(self._client_id, name)
        if self._location is None:
            raise SetupError("Created site location but could not find it")
        self._location_created = True

        for _ in range(5):
            mac = random.randint(FAKE_MAC_MIN, FAKE_MAC_MAX)
            if mac in known:
                continue
            body = DeviceService.build(owner=self._location['id'], mac=mac,
                                       description="Down notifier tester simulated device",
                                       notify_if_down=False)
            res = self.devices.create(body)
            if res.get_boolean_response():
                self._device = self.devices.find_by_mac(self._location['id'], mac)
                if self._device is None:
                    raise SetupError("Created device {} but could not find it".format(mac))
                self.rpt.mac = mac
                self.rpt.note("Created simulated device MAC {} with types {}".format(mac, self.rpt.types))
                return
            if "MAC" not in (res.get_message() or "").upper():
                raise SetupError("Device create failed: {}".format(res.get_message()))
        raise SetupError("Could not find a free MAC")

    # ---------------------------------------------------------------- helpers

    def _downconfig(self, device_id: Optional[str]) -> Optional[dict]:
        r = authed_request(self.auth, "GET", "sensorlocation/downconfig",
                           params={'id': device_id} if device_id else None)
        return r.json() if r.status_code == 200 else None

    def _reset_notice(self) -> bool:
        r = authed_request(self.auth, "POST", "sensorlocation/resetdownnotice", params={'id': self._device['id']})
        return bool(ws_bool_from_response(r, "reset failed").get_boolean_response())

    def _fresh_device(self) -> dict:
        d = self.devices.find_by_mac(self._location['id'], self._device['mac'])
        if d is None:
            raise SetupError("Simulated device disappeared")
        return d

    def _update(self, **changes) -> tuple[bool, str]:
        d = self._fresh_device()
        for k, v in changes.items():
            if v is None:
                d.pop(k, None)          # simulate an older client that doesn't send the field
            else:
                d[k] = v
        res = self.devices.update(d)
        return bool(res.get_boolean_response()), res.get_message() or ""

    def _send_report(self) -> bool:
        """One device report: every type, one after another, current timestamps."""
        ok = True
        for t, v in self._types:
            ts = Utils.now_ms()
            res = self.ingest.send_datum_ws({'mac': self._device['mac'], 'type': t, 'data': v, 'timestamp': ts},
                                            overwritetimestamp=False)
            ok = ok and bool(res.get_boolean_response())
            self._last_send_ms = Utils.now_ms()
            if not res.get_boolean_response():
                log.warning("type %d rejected: %s", t, res.get_message())
        self.rpt.reports_sent += 1
        return ok

    def _wait_for_authorization(self):
        deadline = time.monotonic() + self.o.auth_wait
        log.info("Waiting for the ingest to accept MAC %d (up to %.0f s)...", self._device['mac'], self.o.auth_wait)
        t0 = time.monotonic()
        while True:
            res = self.ingest.send_datum_ws({'mac': self._device['mac'], 'type': self._types[0][0],
                                             'data': self._types[0][1], 'timestamp': Utils.now_ms()},
                                            overwritetimestamp=False)
            if res.get_boolean_response():
                self.rpt.note("Ingest accepted the MAC after {:.0f} s".format(time.monotonic() - t0))
                return
            if time.monotonic() > deadline:
                raise SetupError("Ingest never accepted the MAC ({})".format(res.get_message()))
            time.sleep(AUTHMAC_POLL_S)

    def _report_at_cadence(self, n: int):
        nxt = time.monotonic()
        for _ in range(n):
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._send_report()
            nxt += self.o.interval

    def _wait_for_notice(self, after_ms: int, deadline_s: float) -> Optional[int]:
        """Poll downconfig until noticeSentAt > after_ms; returns it or None."""
        end = time.monotonic() + deadline_s
        while time.monotonic() < end:
            cfg = self._downconfig(self._device['id'])
            sent = int((cfg or {}).get('noticeSentAt', -1))
            if sent > after_ms:
                return sent
            time.sleep(POLL_S)
        return None

    def _silence_and_expect(self, label: str, delay_ms: int) -> Optional[int]:
        last = self._last_send_ms
        self.rpt.note("{}: silent from {} — expecting a notice {:.0f}-{:.0f} s later".format(
            label, last, delay_ms / 1000, delay_ms / 1000 + LATE_SLACK_S))
        sent = self._wait_for_notice(last, delay_ms / 1000 + LATE_SLACK_S + 30)
        if sent is None:
            self.rpt.check(label + ": notice sent", False, "no notice within {:.0f} s".format(
                delay_ms / 1000 + LATE_SLACK_S + 30))
            return None
        after = (sent - last) / 1000.0
        self.rpt.check(label + ": not before the delay", after >= delay_ms / 1000 - 1,
                       "notice {:.1f} s after the last reading (delay {:.0f} s)".format(after, delay_ms / 1000))
        self.rpt.check(label + ": within one notifier pass", after <= delay_ms / 1000 + LATE_SLACK_S,
                       "{:.1f} s".format(after))
        return sent

    # ---------------------------------------------------------------- the test

    def run(self) -> int:
        o, rpt = self.o, self.rpt
        self._wait_for_authorization()

        time.sleep(o.interval)               # keep the accepted probe reading off the cadence
        rpt.note("Sending {} reports every {:.0f} s ({} types each)".format(o.reports, o.interval, len(self._types)))
        self._report_at_cadence(o.reports)

        # --- measured cadence + floor
        cfg = self._downconfig(self._device['id']) or {}
        rpt.downconfig = cfg
        median = cfg.get('medianIntervalMs', -1)
        floor = cfg.get('floorMs', -1)
        expected_ms = o.interval * 1000
        rpt.check("reporting interval measured per type", abs(median - expected_ms) <= 0.1 * expected_ms,
                  "median {} ms vs cadence {:.0f} ms ({} samples)".format(median, expected_ms, cfg.get('cadenceSamples')))
        rpt.check("shortest delay = max(min, 2 x interval)",
                  floor == max(cfg.get('minMs', 0), int(-(-median * cfg.get('cadenceMultiplier', 2) // 1))),
                  "floor {} ms, min {} ms".format(floor, cfg.get('minMs')))

        # --- validation
        below = int((floor + cfg.get('minMs', 0)) // 2)   # between the platform minimum and this device's floor
        if below > cfg.get('minMs', 0):
            ok, msg = self._update(downThresholdMs=below)
            rpt.check("delay below the floor is refused", not ok and "shortest" in msg.lower(), msg or "(accepted!)")
        else:
            rpt.note("Floor equals the platform minimum — skipping the below-floor refusal check")
        delay_ms = int(o.delay_min * 60_000)
        ok, msg = self._update(downThresholdMs=delay_ms, notifyIfDown=False)
        rpt.check("valid delay accepted", ok, msg)
        ok, msg = self._update(downThresholdMs=None, description="Down notifier tester (renamed)")
        stored = self._fresh_device().get('downThresholdMs')
        rpt.check("update without the field keeps the stored delay", ok and stored == delay_ms,
                  "stored {}".format(stored))

        # --- notify after the custom delay
        ok, msg = self._update(notifyIfDown=True)
        rpt.check("notifications enabled", ok, msg)
        self._send_report()                  # last reading before going quiet
        first = self._silence_and_expect("custom delay {:g} min".format(o.delay_min), delay_ms)
        if first is None:
            return 1

        # --- 24 h hold, then reset
        time.sleep(NOTIFIER_PASS_S + 5)
        cfg = self._downconfig(self._device['id']) or {}
        rpt.check("no repeat notice during the hold", int(cfg.get('noticeSentAt', -1)) == first,
                  "noticeSentAt {}".format(cfg.get('noticeSentAt')))
        reset_at = Utils.now_ms()
        rpt.check("reset accepted", self._reset_notice())
        again = self._wait_for_notice(reset_at - 1, NOTIFIER_PASS_S + LATE_SLACK_S)
        rpt.check("reset re-notifies a still-down device", again is not None,
                  "{:.1f} s after reset".format((again - reset_at) / 1000) if again else "no notice")

        if not o.test_default:
            return 0 if all(c['ok'] for c in rpt.checks) else 1

        # --- back online, default delay
        rpt.note("Bringing the device back, then testing the platform default delay")
        self._report_at_cadence(2)
        rpt.check("reset while online", self._reset_notice())
        ok, msg = self._update(downThresholdMs=0)
        rpt.check("delay set back to default", ok, msg)
        default_ms = int((self._downconfig(None) or {}).get('defaultMs', 140_000))
        self._send_report()
        if self._silence_and_expect("platform default", default_ms) is None:
            return 1

        return 0 if all(c['ok'] for c in rpt.checks) else 1

    # ---------------------------------------------------------------- cleanup

    def cleanup(self):
        steps = self.rpt.cleanup
        if self._device is not None:
            try:
                ok, _ = self._update(notifyIfDown=False)
                steps['notifications_off'] = ok
                steps['hold_cleared'] = self._reset_notice()
            except Exception as e:  # noqa: BLE001
                log.warning("pre-removal cleanup failed: %s", e)
            res = self.devices.remove(self._fresh_device() if self._location else self._device)
            steps['device_removed'] = bool(res.get_boolean_response())
        if self._location is not None and self._location_created:
            res = self.sites.delete(self._location)
            steps['location_removed'] = bool(res.get_boolean_response())
        try:
            self.client.get_client_location_view(invalidate_cache=True)
        except Exception:  # noqa: BLE001
            pass

    def print_report(self):
        rpt = self.rpt
        print("\n=== Down notifier tester: {} ===".format(rpt.outcome))
        print("  MAC      : {}   types: {}   reports sent: {}".format(rpt.mac, rpt.types, rpt.reports_sent))
        if rpt.downconfig:
            c = rpt.downconfig
            print("  measured : interval {} ms, shortest delay {} ms (default {} ms, min {} ms)".format(
                c.get('medianIntervalMs'), c.get('floorMs'), c.get('defaultMs'), c.get('minMs')))
        for c in rpt.checks:
            print("  {} {}{}".format("PASS" if c['ok'] else "FAIL", c['name'], " — " + c['detail'] if c['detail'] else ""))
        print("  cleanup  : {}".format(rpt.cleanup or "nothing"))
        print("  elapsed  : {:.0f} s\n".format((rpt.finished_at_ms - rpt.started_at_ms) / 1000))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="End-to-end test of per-device down-notification delays")
    p.add_argument("--config", default="config.ini")
    p.add_argument("--interval", type=float, default=40.0, help="seconds between reports (default 40)")
    p.add_argument("--reports", type=int, default=6, help="reports before measuring the interval (default 6, the minimum)")
    p.add_argument("--delay-min", type=float, default=1.5, help="custom delay to test, minutes (default 1.5)")
    p.add_argument("--test-default", action="store_true",
                   help="also test the platform default delay (adds ~4 min and a third email)")
    p.add_argument("--auth-wait", type=float, default=420.0, help="max seconds to wait for the new MAC")
    p.add_argument("--report", default=None, help="write the JSON report here")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    tester = DownNotifierTester(APIConfig(a.config), a)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    code = 2
    try:
        tester.setup()
        code = tester.run()
        tester.rpt.outcome = "PASS" if code == 0 else "FAIL"
    except SetupError as e:
        tester.rpt.outcome = "SETUP_ERROR"
        tester.rpt.note("Setup error: {}".format(e))
        code = 2
    except KeyboardInterrupt:
        tester.rpt.outcome = "INTERRUPTED"
        code = 1
    finally:
        try:
            tester.cleanup()
        except Exception as e:  # noqa: BLE001
            log.error("cleanup failed: %s", e)
        tester.rpt.finished_at_ms = Utils.now_ms()
        tester.print_report()
        if a.report:
            with open(a.report, "w") as f:
                json.dump(asdict(tester.rpt), f, indent=2)
    return code


if __name__ == "__main__":
    sys.exit(main())
