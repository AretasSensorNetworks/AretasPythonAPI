import logging
from typing import List, Optional

from auth import APIAuth
from rest_helper import authed_request


class SensorInfoService:
    """
    Per-device metadata derived from stored readings: which sensor types a device reports and how many
    readings it has stored.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def get_sensor_types(self, mac: int, dive_depth: int = 20) -> Optional[List[int]]:
        """
        List the (standard) sensor types a device has reported, sampled from a small number of its
        stored readings

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param dive_depth: how many stored readings to sample (default 20); raise it for devices with
            many sensor types or types that report at very different rates, or the list may be incomplete
        :return: list of sensor type ints or None if the request fails
        """
        return self._get("sensorinfo/getallsensorsformac", {'mac': mac, 'diveDepth': int(dive_depth)})

    def get_ext_sensor_types(self, mac: int) -> Optional[List[int]]:
        """
        List the extended (binary payload, e.g. audio or thermal-array) sensor types a device has reported

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :return: list of sensor type ints or None if the request fails
        """
        return self._get("sensorinfo/getexttypesbymac", {'mac': mac})

    def get_reading_count(self, mac: int) -> Optional[int]:
        """
        Count every stored (standard) reading for a device, across all of its sensor types

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :return: the reading count or None if the request fails
        """
        return self._get("sensorinfo/getsensorreadingcountbymac", {'mac': mac})

    def get_reading_count_by_type(self, mac: int, sensor_type: int) -> Optional[int]:
        """
        Count the stored readings of one sensor type for a device

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param sensor_type: the sensor type to count
        :return: the reading count or None if the request fails
        """
        return self._get("sensorinfo/getsensorreadingcountbymactype", {'mac': mac, 'type': sensor_type})

    def _get(self, path: str, params: dict):
        response = authed_request(self.api_auth, "GET", path, params=params, timeout=120)
        if response.status_code != 200:
            self.logger.error("Failed to fetch {} for mac {}: HTTP {}".format(
                path, params.get('mac'), response.status_code))
            return None
        return response.json()
