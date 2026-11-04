import logging
from typing import List, Optional

import requests

from api_config import APIConfig


class PublicAccessService:
    """
    Read the devices and data an account owner has shared publicly, using the public-access token they issued.

    The public-access token is NOT your API login: an account owner issues it for the locations they choose
    to share, and it only reaches data the owner has shared under that token. No login is needed, so this
    class takes an APIConfig (for the API URL) rather than an APIAuth.
    """

    def __init__(self, api_config: APIConfig, public_access_token: str):
        """
        :param api_config: APIConfig providing the API URL
        :param public_access_token: the public-access token the account owner shared with you
        """
        self.api_config = api_config
        self.public_access_token = public_access_token
        self.logger = logging.getLogger(__name__)

    def _url(self, path: str) -> str:
        return self.api_config.get_api_url() + path

    def get_devices(self, location_ids: Optional[List[str]] = None) -> Optional[List[dict]]:
        """
        List the shared locations and their devices

        :param location_ids: optional ids of shared locations to restrict to (None/empty = every shared location)
        :return: list of location view dicts (each with its `sensorLocations`), or None if the request fails
        """
        params = {'publicAccessToken': self.public_access_token}
        if location_ids:
            params['locationIds'] = list(location_ids)
        # public-access token auth: no Authorization header
        response = requests.get(self._url("publicaccess/getdevices"), params=params, timeout=30)
        if response.status_code != 200:
            self.logger.error("Failed to get public devices: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def get_latest_data(self, sensor_location_ids: List[str]) -> Optional[List[dict]]:
        """
        Get the latest readings for shared devices

        :param sensor_location_ids: device (sensor location) ids shared under this token, as returned by
                                    get_devices() (`sensorLocations[].id`)
        :return: list of {mac, type, data, timestamp} dicts, or None if the request fails
        """
        # public-access token auth: no Authorization header
        response = requests.post(self._url("publicaccess/latestdata"),
                                 params={'publicAccessToken': self.public_access_token},
                                 json=list(sensor_location_ids), timeout=30)
        if response.status_code != 200:
            self.logger.error("Failed to get public latest data: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def get_data(self, mac: int, begin: int, end: int, types: Optional[List[int]] = None, limit: int = 2000000,
                 downsample: bool = False, threshold: int = 100,
                 moving_average: bool = False, window_size: int = 1, moving_average_type: int = 0,
                 iq_range: float = -1.0, interpolate_data: bool = False, interpolate_timestep: int = 30000,
                 interpolate_type: int = 0, offset_data: bool = False) -> Optional[List[dict]]:
        """
        Get historical readings for one shared device

        :param mac: MAC of a device shared under this token (from get_devices())
        :param begin: window start, epoch ms UTC (required)
        :param end: window end, epoch ms UTC (required)
        :param types: optional sensor types to restrict to (None = all types)
        :param limit: maximum number of records
        :param downsample: whether to downsample the result
        :param threshold: target number of points when downsampling
        :param moving_average: whether to apply a moving average
        :param window_size: moving average window size
        :param moving_average_type: moving average type
        :param iq_range: interquartile-range outlier filter (-1 disables)
        :param interpolate_data: whether to interpolate onto a regular timestep
        :param interpolate_timestep: interpolation timestep in ms
        :param interpolate_type: interpolation type (0 = Akima, 1 = Linear, ...)
        :param offset_data: shift the window so it ends at the device's last report
        :return: list of {mac, type, data, timestamp} dicts, or None if the request fails
        """
        params = {
            'publicAccessToken': self.public_access_token, 'mac': mac, 'begin': begin, 'end': end,
            'limit': limit, 'downsample': downsample, 'threshold': threshold,
            'movingAverage': moving_average, 'windowSize': window_size, 'movingAverageType': moving_average_type,
            'iqRange': iq_range, 'interpolateData': interpolate_data,
            'interpolateTimestep': interpolate_timestep, 'interpolateType': interpolate_type,
            'offsetData': offset_data,
        }
        if types:
            params['type'] = list(types)
        # public-access token auth: no Authorization header
        response = requests.get(self._url("publicaccess/data"), params=params, timeout=120)
        if response.status_code != 200:
            self.logger.error("Failed to get public data: HTTP {}".format(response.status_code))
            return None
        return response.json()
