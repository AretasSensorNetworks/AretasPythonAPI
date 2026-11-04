import logging
from typing import Optional

from auth import APIAuth
from rest_helper import authed_request


class TimeSeriesAggregation:
    """
    Bucketed summary statistics (mean/min/max/std dev/quantiles per hour, day or custom interval)
    for one device and one sensor type over a long period.

    Each call covers ONE device and ONE sensor type. Every response is a dict shaped like::

        {
            "timeIntervalBins": [
                {"index": int, "intervalStartMs": int, "intervalEndMs": int, "binFrequency": int,
                 "intervalStats": {"mean", "min", "minTime", "max", "maxTime", "stdDev",
                                   "skewness", "kurtosis", "quantiles": [...]}},
                ...
            ],
            "recordCount": int, "avgTimeInterval": float, "intervalViolations": int,
            "didAggregate": bool, "aggregatorFeedback": [str, ...], ...
        }

    Notes:
    - `didAggregate: False` (with an explanation in `aggregatorFeedback`) is a normal answer, not an
      error: it means there were no readings in the period, or the readings are spaced further apart
      than the bucket size (e.g. a device reporting every 2 h cannot fill hourly buckets).
    - A bucket's `index` is its position within the year (hour-of-year / day-of-year), so a period that
      crosses New Year would sort January before December. This class re-sorts `timeIntervalBins` by
      `intervalStartMs` before returning.
    - A period containing exactly one reading is rejected by the server; these methods log the error
      and return None in that case (as for any other non-200 response).
    """

    # The server's own default for `limit` returns zero rows, so a real limit is always sent.
    # 5,000,000 raw readings covers a year of 10-second data for one sensor type. If the period holds
    # more readings than the limit, the OLDEST readings are kept (the end of the period is cut off).
    DEFAULT_LIMIT = 5_000_000

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def hourly(self, mac: int, sensor_type: int, begin: int, end: int, limit: int = DEFAULT_LIMIT,
               n_quantiles: int = 0, timezone: str = "UTC", offset_data: bool = False,
               palette: int = 0) -> Optional[dict]:
        """
        Aggregate one sensor type of one device into hourly buckets

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param sensor_type: the sensor type to aggregate (required)
        :param begin: period start, unix epoch milliseconds (UTC)
        :param end: period end, unix epoch milliseconds (UTC)
        :param limit: maximum raw readings fed to the aggregator (see DEFAULT_LIMIT)
        :param n_quantiles: number of quantile groups per bucket; 10 returns the 9 deciles p10..p90,
            0 returns none
        :param timezone: IANA timezone id; bucket boundaries are local to this zone (default "UTC")
        :param offset_data: re-anchor the period so it ends at the device's last report
            (keeps the same duration)
        :param palette: when non-zero, the server also computes a thermal palette color per bucket
        :return: the aggregation dict (see class docstring) or None if the request fails
        """
        params = self._params(mac, sensor_type, begin, end, limit, n_quantiles, offset_data, palette)
        params['timezoneStr'] = timezone
        return self._get("timeseriesaggregation/hourly", params)

    def daily(self, mac: int, sensor_type: int, begin: int, end: int, limit: int = DEFAULT_LIMIT,
              n_quantiles: int = 0, timezone: str = "UTC", offset_data: bool = False,
              palette: int = 0) -> Optional[dict]:
        """
        Aggregate one sensor type of one device into daily buckets (local days in `timezone`).
        Weekly or monthly views are best built by rolling up these daily buckets.

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param sensor_type: the sensor type to aggregate (required)
        :param begin: period start, unix epoch milliseconds (UTC)
        :param end: period end, unix epoch milliseconds (UTC)
        :param limit: maximum raw readings fed to the aggregator (see DEFAULT_LIMIT)
        :param n_quantiles: number of quantile groups per bucket; 10 returns the 9 deciles p10..p90,
            0 returns none
        :param timezone: IANA timezone id; day boundaries are local to this zone (default "UTC")
        :param offset_data: re-anchor the period so it ends at the device's last report
            (keeps the same duration)
        :param palette: when non-zero, the server also computes a thermal palette color per bucket
        :return: the aggregation dict (see class docstring) or None if the request fails
        """
        params = self._params(mac, sensor_type, begin, end, limit, n_quantiles, offset_data, palette)
        params['timezoneStr'] = timezone
        return self._get("timeseriesaggregation/daily", params)

    def interval(self, mac: int, sensor_type: int, begin: int, end: int, bin_width_ms: int,
                 limit: int = DEFAULT_LIMIT, n_quantiles: int = 0, offset_data: bool = False,
                 palette: int = 0) -> Optional[dict]:
        """
        Aggregate one sensor type of one device into fixed-width buckets.

        Unlike hourly()/daily(), these buckets are anchored to the FIRST reading in the period rather
        than to the calendar, each bucket starts where the previous one ended (so after a gap in the
        data a bucket's window may not line up with its readings), and no timezone is taken. For
        calendar-aligned reports prefer hourly()/daily().

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param sensor_type: the sensor type to aggregate (required)
        :param begin: period start, unix epoch milliseconds (UTC)
        :param end: period end, unix epoch milliseconds (UTC)
        :param bin_width_ms: bucket width in MILLISECONDS (e.g. 15 * 60 * 1000 for 15 minutes); required
            here because the server's own default is 86400 ms (86.4 seconds), not a day
        :param limit: maximum raw readings fed to the aggregator (see DEFAULT_LIMIT)
        :param n_quantiles: number of quantile groups per bucket; 10 returns the 9 deciles p10..p90,
            0 returns none
        :param offset_data: re-anchor the period so it ends at the device's last report
        :param palette: when non-zero, the server also computes a thermal palette color per bucket
        :return: the aggregation dict (see class docstring) or None if the request fails
        """
        params = self._params(mac, sensor_type, begin, end, limit, n_quantiles, offset_data, palette)
        params['binWidth'] = int(bin_width_ms)
        return self._get("timeseriesaggregation/interval", params)

    @staticmethod
    def _params(mac: int, sensor_type: int, begin: int, end: int, limit: int, n_quantiles: int,
                offset_data: bool, palette: int) -> dict:
        if limit is None or int(limit) <= 0:
            raise ValueError("limit must be a positive number of readings")
        return {
            'mac': mac,
            'type': sensor_type,
            'begin': int(begin),
            'end': int(end),
            'limit': int(limit),
            'offsetData': 'true' if offset_data else 'false',
            'nQuantiles': int(n_quantiles) if n_quantiles else -1,
            'palette': int(palette),
        }

    def _get(self, path: str, params: dict) -> Optional[dict]:
        response = authed_request(self.api_auth, "GET", path, params=params, timeout=300)
        if response.status_code != 200:
            hint = ""
            if response.status_code == 500:
                hint = " (a period holding exactly one reading cannot be aggregated)"
            self.logger.error("Failed to fetch {} for mac {} type {}: HTTP {}{}".format(
                path, params.get('mac'), params.get('type'), response.status_code, hint))
            return None

        result = response.json()
        bins = result.get('timeIntervalBins') if isinstance(result, dict) else None
        if isinstance(bins, list):
            bins.sort(key=lambda b: b.get('intervalStartMs') or 0)
        return result
