import logging
from typing import List, Optional

from auth import APIAuth
from rest_helper import authed_request


class SensorStatusService:
    """
    Read device reporting status: the platform's per-device status strings and last-report times.

    Status strings: SENSOR_OK, SENSOR_ALERT (an alert is active), SENSOR_IN_STRATEGY (a control
    strategy is active), SENSOR_DOWN (stopped reporting), NO_DATA (nothing recent on record).
    Last-report times are only known for devices that reported recently; long-silent devices are
    left out of those lists rather than returned with an old timestamp.
    """

    STATUSES = ("SENSOR_OK", "SENSOR_ALERT", "SENSOR_IN_STRATEGY", "SENSOR_DOWN", "NO_DATA")

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def list(self, macs: List[int]) -> Optional[List[dict]]:
        """
        Get the current status of a set of devices

        :param macs: device MACs from your account (e.g. ClientLocationView.allMacs)
        :return: list of {'mac': str, 'status': str, 'timestamp': str, 'type': str} dicts
                 (mac/timestamp/type arrive as strings) or None if the request fails
        """
        body = [str(int(mac)) for mac in macs]
        response = authed_request(self.api_auth, "POST", "sensorstatus/list", json_body=body)
        if response.status_code != 200:
            self.logger.error("Failed to list sensor statuses: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None
        return response.json()

    def last_report_times(self, location_id: str) -> Optional[List[dict]]:
        """
        Get the last-report times of the devices at one site location

        :param location_id: a site location id from your account
        :return: list of {'mac': int, 'timestamp': int (epoch ms)} dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "sensorstatus/getassocmacs",
                                  params={'locationId': location_id})
        if response.status_code != 200:
            self.logger.error("Failed to get last report times for location: HTTP {}".format(
                response.status_code))
            return None
        return response.json()

    def all_last_report_times(self) -> Optional[List[dict]]:
        """
        Get the last-report times of every device in your account

        :return: list of {'mac': int, 'timestamp': int (epoch ms)} dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "sensorstatus/getallassocmacs")
        if response.status_code != 200:
            self.logger.error("Failed to get account last report times: HTTP {}".format(response.status_code))
            return None
        return response.json()
