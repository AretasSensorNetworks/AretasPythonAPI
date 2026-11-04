import logging
import time
from typing import Dict, List, Optional

from auth import APIAuth
from entities import AlertLogRecord
from rest_helper import authed_request


class AlertLogService:
    """
    Read / purge the persistent alert event log (the alertlog/* endpoints).

    Every alert incident the platform opens is written here as an AlertLogRecord and
    closed in place when the return-to-normal reading arrives. This is the durable
    counterpart of AlertHistoryService, which reads the short-lived recent-history cache.

    All time windows are epoch milliseconds (UTC) and are applied to the record's
    timestamp (the reading that opened the incident).
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def _parse_list(self, response, what: str) -> Optional[List[AlertLogRecord]]:
        if response.status_code != 200:
            self.logger.error("Failed to {}: HTTP {} {}".format(what, response.status_code, response.text[:200]))
            return None
        records = []
        for record_data in response.json():
            try:
                records.append(AlertLogRecord(**record_data))
            except Exception as e:
                self.logger.debug("Error parsing alert log record: {}".format(e))
        return records

    def list_by_alert_id(self, alert_id: str, start: int, end: int, limit: int = 1000) -> Optional[List[AlertLogRecord]]:
        """
        List the alert log records for one alert within a time window (ascending by timestamp)

        :param alert_id: the alert ID (must belong to the authenticated account)
        :param start: window start, epoch ms (must be > 0)
        :param end: window end, epoch ms (must be > 0)
        :param limit: maximum number of records; the API returns NOTHING when this is omitted, so it is always sent
        :return: List of AlertLogRecord or None if the request fails
        """
        params = {'alertId': alert_id, 'start': int(start), 'end': int(end), 'limit': int(limit)}
        response = authed_request(self.api_auth, "GET", "alertlog/listbyid", params=params)
        return self._parse_list(response, "list alert log by alert id")

    def list_by_mac(self, mac: int, start: int, end: int, limit: int = 1000) -> Optional[List[AlertLogRecord]]:
        """
        List the alert log records for one device MAC within a time window (newest first)

        :param mac: the device MAC (must belong to the authenticated account)
        :param start: window start, epoch ms
        :param end: window end, epoch ms
        :param limit: maximum number of records
        :return: List of AlertLogRecord or None if the request fails
        """
        params = {'mac': int(mac), 'start': int(start), 'end': int(end), 'limit': int(limit)}
        response = authed_request(self.api_auth, "GET", "alertlog/listbymac", params=params)
        return self._parse_list(response, "list alert log by mac")

    def list_account_history(self, start: int, end: int) -> Optional[List[AlertLogRecord]]:
        """
        List every alert log record in the account within a time window (newest first).
        The window may span at most 8 days.

        :param start: window start, epoch ms
        :param end: window end, epoch ms
        :return: List of AlertLogRecord or None if the request fails
        """
        params = {'start': int(start), 'end': int(end)}
        response = authed_request(self.api_auth, "GET", "alertlog/consolidatedhistory", params=params)
        return self._parse_list(response, "list account alert history")

    def get_by_event_id(self, event_id: int) -> Optional[AlertLogRecord]:
        """
        Fetch a single alert log record by its event ID

        :param event_id: the record's eventId
        :return: AlertLogRecord or None if not found / request fails
        """
        response = authed_request(self.api_auth, "GET", "alertlog/getbyeventid", params={'eventId': int(event_id)})
        if response.status_code != 200 or not response.content:
            self.logger.error("Failed to fetch alert log record {}: HTTP {}".format(event_id, response.status_code))
            return None
        try:
            return AlertLogRecord(**response.json())
        except Exception as e:
            self.logger.error("Error parsing alert log record {}: {}".format(event_id, e))
            return None

    def count_by_alert(self, start: int, end: int) -> Optional[Dict[str, int]]:
        """
        Count the alert log records of every alert in the account within a time window.
        The window may span at most 30 days (longer windows are rejected with HTTP 406).

        :param start: window start, epoch ms
        :param end: window end, epoch ms
        :return: dict of alert ID -> number of records in the window, or None if the request fails
        """
        params = {'start': int(start), 'end': int(end)}
        response = authed_request(self.api_auth, "GET", "alertlog/alerthistorycount", params=params)
        if response.status_code != 200:
            self.logger.error("Failed to count alert history: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None
        return response.json()

    def last_alert_time(self, alert_id: str) -> Optional[int]:
        """
        Get the timestamp of the most recent alert log record for one alert

        :param alert_id: the alert ID (must belong to the authenticated account)
        :return: epoch ms of the latest record, or None if the alert has no records or the request fails
        """
        response = authed_request(self.api_auth, "GET", "alertlog/lastalerttime", params={'alertId': alert_id})
        if response.status_code == 204 or (response.status_code == 200 and not response.content.strip()):
            return None
        if response.status_code != 200:
            self.logger.error("Failed to fetch last alert time for {}: HTTP {} {}".format(
                alert_id, response.status_code, response.text[:200]))
            return None
        value = response.json()
        return int(value) if value is not None else None

    def purge(self, alert_id: str, age_ms: int = 0, before_ms: Optional[int] = None) -> Optional[int]:
        """
        Delete alert log records for one alert.

        The API deletes every record whose timestamp is earlier than an ABSOLUTE epoch-ms cutoff.
        This method lets you give that cutoff directly (before_ms) or as a relative age (age_ms),
        which is converted to the cutoff ``now - age_ms`` on your machine before sending.

        Note: earlier versions of this method sent age_ms to the API unchanged, where it was read as an
        absolute timestamp (so a relative age like 86400000 meant "before 2 Jan 1970" and removed
        almost nothing). age_ms is now converted as documented. age_ms=0 still purges everything.

        :param alert_id: the alert ID (must belong to the authenticated account)
        :param age_ms: only purge records older than this many milliseconds (relative to now);
                       0 (default) with no before_ms purges ALL records for the alert
        :param before_ms: only purge records with a timestamp earlier than this epoch-ms cutoff;
                          takes precedence over age_ms when given
        :return: the number of records removed, or None if the request fails
        :raises ValueError: if the resulting cutoff is not a positive timestamp (a cutoff of 0 or less
                            would be read by the API as "purge everything")
        """
        if age_ms is not None and int(age_ms) < 0:
            raise ValueError("age_ms must be >= 0")

        if before_ms is not None:
            cutoff = int(before_ms)
        elif age_ms and int(age_ms) > 0:
            cutoff = int(time.time() * 1000) - int(age_ms)
        else:
            cutoff = 0  # the API reads 0 as "now": purge every record for the alert

        if (before_ms is not None or (age_ms and int(age_ms) > 0)) and cutoff <= 0:
            raise ValueError("purge cutoff must be a positive epoch-ms timestamp (got {}); "
                             "pass age_ms=0 explicitly to purge everything".format(cutoff))

        params = {'alertId': alert_id, 'age': cutoff}
        response = authed_request(self.api_auth, "GET", "alertlog/purgealerthistory", params=params)
        if response.status_code != 200:
            self.logger.error("Failed to purge alert log for {}: HTTP {} {}".format(
                alert_id, response.status_code, response.text[:200]))
            return None
        try:
            return int(response.text.strip())
        except ValueError:
            self.logger.error("Unexpected purge response: {}".format(response.text[:200]))
            return None

    def print_config(self):
        """Print the API configuration URL"""
        print(self.api_auth.api_config.get_api_url())
