import logging
import warnings
from typing import List, Optional

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class DeviceService:
    """
    Create, list, update and remove devices (the API calls them sensor locations).

    A device's `owner` is the id of the site location it belongs to; `mac` is a decimal
    integer. MACs are unique platform-wide — creating a device with a MAC that already
    exists (and is not shared) fails with the API's duplicate-MAC error. The API never
    returns the id of a newly created device, so `create()` is normally followed by
    `find_by_mac()`.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def build(owner: str, mac: int, description: str, lat: float = 0.0, lon: float = 0.0,
              notify_if_down: bool = False, down_threshold_ms: Optional[int] = None,
              area_type: int = 0, is_shared_public: bool = False,
              down_interval_ms: Optional[int] = None) -> dict:
        """
        Build a device document ready for create()

        :param owner: the id of the site location the device belongs to
        :param mac: the device MAC as a decimal integer
        :param description: display name of the device
        :param lat: latitude
        :param lon: longitude
        :param notify_if_down: whether the platform should raise down notifications for this device
        :param down_threshold_ms: how long the device may stay silent before a down notification is
                                  sent (ms). None or 0 = the platform default. The API rejects values
                                  below its floor (see down_config()) with a message explaining why.
        :param area_type: area type code
        :param is_shared_public: whether the device's data is publicly shared
        :param down_interval_ms: deprecated and ignored — the platform never read this field;
                                 use down_threshold_ms
        :return: dict in the API's device shape
        """
        if down_interval_ms is not None:
            warnings.warn("down_interval_ms is ignored by the platform; use down_threshold_ms",
                          DeprecationWarning, stacklevel=2)
        device = {
            "id": None, "owner": owner, "description": description, "mac": int(mac),
            "lat": float(lat), "lon": float(lon), "areaType": int(area_type),
            "notifyIfDown": bool(notify_if_down),
            "isSharedPublic": bool(is_shared_public), "buildingMapId": "", "imgMapX": -1, "imgMapY": -1,
            "areaUsageHints": {"floorArea": 0, "ceilingHeight": 0, "hasPeople": 0,
                               "occupantCountHint": 0, "hasOpeningWindows": 0},
        }
        if down_threshold_ms:
            device["downThresholdMs"] = int(down_threshold_ms)
        return device

    def list(self, location_id: str) -> Optional[List[dict]]:
        """
        List the devices belonging to a site location

        :param location_id: the site location id
        :return: list of device dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "sensorlocation/list", params={'id': location_id})
        if response.status_code != 200:
            self.logger.error("Failed to list devices: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def list_for_locations(self, location_ids: List[str]) -> Optional[List[dict]]:
        """
        List the devices of several site locations in one call

        :param location_ids: site location ids from your account (e.g. from SiteLocationService.list())
        :return: one flat list of device dicts (each device's `owner` tells you its location),
                 or None if the request fails
        """
        response = authed_request(self.api_auth, "POST", "sensorlocation/mlist",
                                  json_body=[str(i) for i in location_ids])
        if response.status_code != 200:
            self.logger.error("Failed to list devices for locations: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def find_by_mac(self, location_id: str, mac: int) -> Optional[dict]:
        """
        Find a device in a site location by MAC

        :param location_id: the site location id
        :param mac: the device MAC
        :return: the device dict or None if not found
        """
        for device in self.list(location_id) or []:
            if int(device.get('mac', -1)) == int(mac):
                return device
        return None

    def create(self, device: dict) -> WebServiceBoolean:
        """
        Create a device. The response does not carry the new id; use find_by_mac().

        :param device: device dict (see build())
        :return: WebServiceBoolean; a duplicate MAC yields booleanResponse False with the API's error message
        """
        response = authed_request(self.api_auth, "POST", "sensorlocation/create", json_body=device)
        return ws_bool_from_response(response, "Failed to create device")

    def update(self, device: dict) -> WebServiceBoolean:
        """
        Update a device (full document, including id and owner)

        :param device: the device dict as returned by list()
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "sensorlocation/update", json_body=device)
        return ws_bool_from_response(response, "Failed to update device")

    def remove(self, device: dict) -> WebServiceBoolean:
        """
        Remove a device

        :param device: the device dict as returned by list() (id and owner are required)
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "sensorlocation/remove", json_body=device)
        return ws_bool_from_response(response, "Failed to remove device")

    def down_config(self, device_id: Optional[str] = None) -> Optional[dict]:
        """
        Get a device's down-notification settings, or the platform's when no id is given

        Fields (ms; -1 = none): sensorLocationId, configuredMs (0 = platform default),
        effectiveMs (the delay actually applied), defaultMs, minMs, maxMs, cadenceMultiplier,
        medianIntervalMs (the device's measured reporting interval), cadenceSamples,
        floorMs (the smallest delay the API accepts for this device = max(minMs,
        cadenceMultiplier x medianIntervalMs)), noticeSentAt, noticeExpiresAt, noticeLastSeen.
        After a notification is sent the device is not notified again for 24 h
        (see reset_down_notice()).

        :param device_id: the device id (from list()); omit for the platform defaults only
        :return: dict, or None if the request fails (404 = unknown id or an older API without this feature)
        """
        params = {'id': device_id} if device_id else None
        response = authed_request(self.api_auth, "GET", "sensorlocation/downconfig", params=params)
        if response.status_code != 200:
            self.logger.error("Failed to get down config: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def set_down_threshold(self, device: dict, down_threshold_ms: Optional[int]) -> WebServiceBoolean:
        """
        Change how long a device may stay silent before a down notification is sent

        :param device: the device dict as returned by list()
        :param down_threshold_ms: delay in ms; None or 0 = the platform default
        :return: WebServiceBoolean; a value below the device's floor yields booleanResponse False
                 with the API's explanation
        """
        body = dict(device)
        body["downThresholdMs"] = int(down_threshold_ms or 0)
        return self.update(body)

    def reset_down_notice(self, device_id: str) -> WebServiceBoolean:
        """
        Clear a device's 24 h down-notification suppression, so its next outage notifies
        (immediately if it is down right now)

        :param device_id: the device id (from list())
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "sensorlocation/resetdownnotice",
                                  params={'id': device_id})
        return ws_bool_from_response(response, "Failed to reset down notice")

    def print_config(self):
        """Print the API configuration URL"""
        print(self.api_auth.api_config.get_api_url())
