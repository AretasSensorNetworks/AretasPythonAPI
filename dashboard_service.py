import logging
from typing import Dict, List, Optional

from auth import APIAuth
from rest_helper import authed_request


class DashboardService:
    """
    Pre-computed dashboard statistics: per-location and per-device period summaries, and location rankings.
    """

    # The location ranking endpoints reject windows longer than 8 days
    MAX_RANKING_WINDOW_MS = 8 * 24 * 60 * 60 * 1000

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def location_stats(self, location_id: str, start: int, end: int) -> Optional[List[dict]]:
        """
        Summarize every sensor type across all devices at one location over a period

        :param location_id: a site location id (must belong to the authenticated account)
        :param start: period start, unix epoch milliseconds (UTC)
        :param end: period end, unix epoch milliseconds (UTC)
        :return: list with one dict per sensor type: {'type', 'avgForPeriod', 'minForPeriod', 'maxForPeriod',
            'minTimestamp', 'maxTimestamp', 'maxMonitorMac', 'minMonitorMac', 'highestAvg', 'highestAvgMac',
            'lowestAvg', 'lowestAvgMac', 'recommendation', 'sparkLineData': [float]}, or None if the request
            fails. Note the sparkline field is spelled 'sparkLineData' here but 'sparklineData' in
            monitor_stats().
        """
        params = {'locationId': location_id, 'start': int(start), 'end': int(end)}
        return self._get("dashboard/stats", params)

    def monitor_stats(self, mac: int, start: int, end: int, spark_window_size: int = 50,
                      offset_data: bool = False) -> Optional[List[dict]]:
        """
        Summarize every sensor type of one device over a period

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param start: period start, unix epoch milliseconds (UTC)
        :param end: period end, unix epoch milliseconds (UTC)
        :param spark_window_size: number of points in each returned sparkline (default 50; the server's own
            default of 0 yields a single point)
        :param offset_data: re-anchor the period so it ends at the device's last report (keeps the same duration)
        :return: list with one dict per sensor type: {'type', 'avgForPeriod', 'minForPeriod', 'maxForPeriod',
            'minTimestamp', 'maxTimestamp', 'recommendation', 'sparklineData': [float]}, or None if the
            request fails
        """
        params = {
            'mac': mac,
            'start': int(start),
            'end': int(end),
            'sparkWindowSize': int(spark_window_size),
            'offsetData': 'true' if offset_data else 'false',
        }
        return self._get("dashboard/monitorstats", params)

    def location_averages(self, start: int, end: int) -> Optional[Dict[int, List[dict]]]:
        """
        Rank every location in your account for every sensor type over a window of at most 8 days.
        This can take a while on accounts with many locations; call it on demand rather than polling.

        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC); end - start must be <= 8 days
        :return: dict keyed by sensor type (int) -> list of {'key': '<location id>', 'value': {'average',
            'min', 'max', 'percentile_05', 'percentile_95'}} sorted by descending average ('average' may be
            None); or None if the request fails
        """
        self._check_window(start, end)
        result = self._get("dashboard/locationaverages", {'start': int(start), 'end': int(end)})
        if result is None:
            return None
        return {int(sensor_type): ranks for sensor_type, ranks in result.items()}

    def location_averages_by_type(self, sensor_type: int, start: int, end: int) -> Optional[List[dict]]:
        """
        Rank every location in your account for one sensor type over a window of at most 8 days

        :param sensor_type: the sensor type to rank by
        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC); end - start must be <= 8 days
        :return: list of {'key': '<location id>', 'value': {'average', 'min', 'max', 'percentile_05',
            'percentile_95'}} sorted by descending average; or None if the request fails
        """
        self._check_window(start, end)
        params = {'type': sensor_type, 'start': int(start), 'end': int(end)}
        return self._get("dashboard/locationaveragesbytype", params)

    def _check_window(self, start: int, end: int):
        if int(end) - int(start) > self.MAX_RANKING_WINDOW_MS:
            raise ValueError("Location ranking windows are limited to 8 days")

    def _get(self, path: str, params: dict):
        response = authed_request(self.api_auth, "GET", path, params=params, timeout=300)
        if response.status_code != 200:
            hint = " (window longer than 8 days)" if response.status_code == 406 else ""
            self.logger.error("Failed to fetch {}: HTTP {}{}".format(path, response.status_code, hint))
            return None
        return response.json()
