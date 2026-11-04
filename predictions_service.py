import logging
from typing import List, Optional

from auth import APIAuth
from rest_helper import authed_request


class PredictionsService:
    """
    Simple forecasts built from a device's recent history (e.g. the expected value for each hour of the day).
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def daily_by_hour(self, mac: int, sensor_type: int, regression_depth_days: int = 30,
                      timezone: str = "") -> Optional[List[dict]]:
        """
        Forecast the typical value of one sensor type for each hour of the day, learned from the
        last `regression_depth_days` days of readings

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param sensor_type: the sensor type to forecast
        :param regression_depth_days: how many days of history to learn from (default 30; the server's
            own default of 0 uses no history and returns an empty list)
        :param timezone: IANA timezone id (e.g. "America/Vancouver") the hours of the day are counted in.
            Blank uses the server's zone, so pass your own zone to get a curve aligned to local time.
            An invalid zone id is rejected (returns None).
        :return: list of up to 24 dicts {'hourOfDay': 0-23, 'forecastValue': float,
            'predictionStrength': float}, sorted by hourOfDay; empty when there is no history in the
            window; None if the request fails
        """
        params = {
            'mac': mac,
            'type': sensor_type,
            'regressionDepthDays': int(regression_depth_days),
            'timezoneStr': timezone or "",
        }
        response = authed_request(self.api_auth, "GET", "predictions/dailybyhour", params=params, timeout=120)
        if response.status_code != 200:
            self.logger.error("Failed to fetch daily-by-hour forecast for mac {} type {}: HTTP {}".format(
                mac, sensor_type, response.status_code))
            return None

        items = response.json() or []
        items.sort(key=lambda item: item.get('hourOfDay', 0))
        return items
