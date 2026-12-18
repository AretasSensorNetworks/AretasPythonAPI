"""
Export an account's alert log and device reporting statuses to two CSV files.

By using this code you agree to the repository disclaimer (DISCLAIMER.md): it is
provided "as is", without warranty, and you use it at your own risk. It is a
reporting export, not an alarm or safety system.

Built to run unattended on a schedule (e.g. hourly) with a view-only API login:
it only ever reads. Every location in the account is included, so new locations
show up automatically on the next run.

Outputs (written atomically: a reader never sees a half-written file):

  alert_log.csv        one row per alert event in the lookback window, newest first
      event_id, location, device_mac, device_name, analyte, units, alert_id, alert_name,
      rule, rule_time_window, reading_at_trigger, started_utc, returned_to_normal_utc,
      still_active, started_ms, returned_to_normal_ms

  sensor_statuses.csv  one row per device in the account
      location, device_mac, device_name, reporting, platform_status,
      last_check_in_utc, last_check_in_ms, silent_for_minutes

Each alert event has a stable event_id. An event that is still active when you export
it gets its return-to-normal time later, so load alert_log.csv as an UPSERT keyed on
event_id rather than appending rows. Events still active from the previous export are
looked up again even if they started before the lookback window, so none of them is
left open forever.

Usage (from the repository root):

  python examples/export-alert-log-and-statuses.py --config config.ini --out ./export
  python examples/export-alert-log-and-statuses.py --lookback-hours 48

config.ini needs the API_URL, API_USERNAME and API_PASSWORD of the login to use
(see config.ini.sample). Exit code is non-zero if the export failed, so a scheduler
can flag it.
"""
import argparse
import csv
import os
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from api_config import APIConfig  # noqa: E402
from auth import APIAuth  # noqa: E402
from aretas_client import APIClient  # noqa: E402
from alert_log_service import AlertLogService  # noqa: E402
from alert_service import AlertService  # noqa: E402
from sensor_status_service import SensorStatusService  # noqa: E402
from sensor_type_info import APISensorTypeInfo  # noqa: E402

# the alert log endpoint refuses windows longer than 8 days
MAX_LOOKBACK_HOURS = 8 * 24

# the reporting scale the Aretas web app uses on its Sensor Statuses page
ONLINE_MS = 15 * 60 * 1000          # reported within 15 min
OFFLINE_MS = 24 * 60 * 60 * 1000    # silent for more than 24 h

PLATFORM_STATUS_TEXT = {
    "SENSOR_OK": "normal",
    "SENSOR_ALERT": "in alert",
    "SENSOR_IN_STRATEGY": "control strategy active",
    "SENSOR_DOWN": "not responding",
    "NO_DATA": "no data",
}

ALERT_COLUMNS = ["event_id", "location", "device_mac", "device_name", "analyte", "units",
                 "alert_id", "alert_name", "rule", "rule_time_window", "reading_at_trigger",
                 "started_utc", "returned_to_normal_utc", "still_active",
                 "started_ms", "returned_to_normal_ms"]

STATUS_COLUMNS = ["location", "device_mac", "device_name", "reporting", "platform_status",
                  "last_check_in_utc", "last_check_in_ms", "silent_for_minutes"]


def iso_utc(ms):
    """Epoch ms -> ISO 8601 UTC, '' for unset (0 / negative)."""
    if not ms or ms <= 0:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clock(float_hours):
    """The alert engine stores time windows as float hours (13.5 = 13:30)."""
    minutes = int(round((float_hours or 0) * 60))
    return "{:02d}:{:02d}".format((minutes // 60) % 24, minutes % 60)


def describe_rule(alert, units):
    """
    Describe an alert rule's threshold(s) in words.

    Returns (rule, rule_time_window). A rule can carry a second threshold that applies
    only during a daily time window (site-local time); otherwise rule_time_window is ''.
    Note this is the rule as it stands NOW: if it was edited after an event fired,
    the event was judged against the old threshold.
    """
    if alert is None:
        return "", ""

    def one(value, above):
        if value is None:
            return ""
        return "{} {:g} {}".format("above" if above is not False else "below", value, units).strip()

    rule = one(alert.thresholdA, alert.thresholdAType)
    start, end = alert.thresholdBStartTime or 0, alert.thresholdBEndTime or 0
    has_window = (alert.thresholdB is not None and round(start * 60) != round(end * 60)
                  and (alert.thresholdB != alert.thresholdA
                       or alert.thresholdBType != alert.thresholdAType))
    window = ""
    if has_window:
        window = "{} from {} to {} (site local time)".format(
            one(alert.thresholdB, alert.thresholdBType), clock(start), clock(end))
    return rule, window


def reporting_state(last_ms, now_ms):
    if not last_ms or last_ms <= 0:
        return "never reported"
    age = now_ms - last_ms
    if age <= ONLINE_MS:
        return "online"
    return "stale" if age <= OFFLINE_MS else "offline"


def write_csv_atomic(path, columns, rows):
    """Write to a temp file, then rename over the target."""
    tmp = path + ".tmp"
    # utf-8-sig adds a byte-order mark so Excel shows accented names correctly
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)


def previously_open_event_ids(path):
    """event_ids the previous export left still active."""
    if not os.path.exists(path):
        return set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {int(r["event_id"]) for r in csv.DictReader(f)
                if r.get("still_active") == "yes" and r.get("event_id")}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", default="config.ini", help="path to config.ini (default: ./config.ini)")
    parser.add_argument("--out", default=".", help="output folder (default: current folder)")
    parser.add_argument("--lookback-hours", type=int, default=7 * 24,
                        help="alert events that started within this many hours (default 168, max 192)")
    args = parser.parse_args()

    lookback_h = max(1, min(args.lookback_hours, MAX_LOOKBACK_HOURS))
    os.makedirs(args.out, exist_ok=True)
    alert_path = os.path.join(args.out, "alert_log.csv")
    status_path = os.path.join(args.out, "sensor_statuses.csv")

    # 1. Log in. The login hands back a session token valid for 24 h; logging in once
    #    per run (rather than keeping a token around) is the simplest way to stay valid.
    auth = APIAuth(APIConfig(args.config))
    if auth.get_token() is None:
        print("ERROR: login failed: check API_URL / API_USERNAME / API_PASSWORD", file=sys.stderr)
        return 2

    try:
        # 2. Every location and device the login can see
        view = APIClient(auth).get_client_location_view()
        if view is None:
            print("ERROR: could not read the account's locations and devices", file=sys.stderr)
            return 3

        devices = {}  # mac -> (location name, device name, lastReportTime)
        for lsv in view.locationSensorViews:
            for sensor in lsv.sensorList:
                devices[int(sensor.mac)] = (lsv.location.description, sensor.description,
                                            sensor.lastReportTime)

        types = APISensorTypeInfo(auth)

        def analyte(type_id):
            meta = types.get_sensor_type_metadata(int(type_id)) if types.sensor_type_metadata else None
            return (meta.get("label", str(type_id)), meta.get("units", "")) if meta else (str(type_id), "")

        # 3. Alert rules, by id
        alerts = {a.id: a for a in (AlertService(auth).list() or [])}

        # 4. Alert log for the lookback window, plus events the last export left open
        now_ms = int(time.time() * 1000)
        log_svc = AlertLogService(auth)
        records = log_svc.list_account_history(now_ms - lookback_h * 3600 * 1000, now_ms)
        if records is None:
            print("ERROR: could not read the alert log", file=sys.stderr)
            return 4
        seen = {r.eventId for r in records}
        for event_id in previously_open_event_ids(alert_path) - seen:
            record = log_svc.get_by_event_id(event_id)
            if record is not None:
                records.append(record)

        alert_rows = []
        for r in sorted(records, key=lambda rec: rec.timestamp, reverse=True):
            location, device_name, _ = devices.get(int(r.mac), ("", "", 0))
            label, units = analyte(r.type)
            alert = alerts.get(r.alertId)
            rule, window = describe_rule(alert, units)
            alert_rows.append({
                "event_id": r.eventId, "location": location, "device_mac": r.mac,
                "device_name": device_name, "analyte": label, "units": units,
                "alert_id": r.alertId, "alert_name": (alert.name or alert.description or "") if alert else "",
                "rule": rule, "rule_time_window": window, "reading_at_trigger": r.data,
                "started_utc": iso_utc(r.timestamp), "returned_to_normal_utc": iso_utc(r.rtnTimestamp),
                "still_active": "yes" if r.isActive else "no",
                "started_ms": r.timestamp, "returned_to_normal_ms": r.rtnTimestamp if r.rtnTimestamp > 0 else "",
            })

        # 5. Reporting status of every device
        status_svc = SensorStatusService(auth)
        platform_status = {int(s["mac"]): s.get("status", "NO_DATA")
                           for s in (status_svc.list(list(devices.keys())) or [])}
        last_seen = {int(p["mac"]): int(p["timestamp"])
                     for p in (status_svc.all_last_report_times() or []) if int(p.get("timestamp", 0)) > 0}

        status_rows = []
        for mac, (location, device_name, view_last) in devices.items():
            last_ms = last_seen.get(mac) or (view_last if view_last and view_last > 0 else 0)
            status_rows.append({
                "location": location, "device_mac": mac, "device_name": device_name,
                "reporting": reporting_state(last_ms, now_ms),
                "platform_status": PLATFORM_STATUS_TEXT.get(platform_status.get(mac, "NO_DATA"), "no data"),
                "last_check_in_utc": iso_utc(last_ms), "last_check_in_ms": last_ms or "",
                "silent_for_minutes": round((now_ms - last_ms) / 60000) if last_ms else "",
            })
        # silent longest first, the way a triage list reads
        status_rows.sort(key=lambda row: row["last_check_in_ms"] or 0)

        write_csv_atomic(alert_path, ALERT_COLUMNS, alert_rows)
        write_csv_atomic(status_path, STATUS_COLUMNS, status_rows)
        print("{} alert events -> {}\n{} devices -> {}".format(
            len(alert_rows), alert_path, len(status_rows), status_path))
        return 0
    finally:
        auth.logout()


if __name__ == "__main__":
    sys.exit(main())
