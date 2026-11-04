import logging
from typing import List, Optional

from auth import APIAuth
from rest_helper import authed_request


class AlertStatusService:
    """
    Read the live alert-engine state (trigger / re-arm counters) of devices in your account.

    Each returned status carries a `triggers` list; every trigger describes one alert currently
    tracking a device: `alertID`, `mac`, `initialThresholdExceededTime` (epoch ms the reading first
    crossed the threshold), `lastThresholdExceededTime`, `lastMessageTime` (epoch ms of the last
    notification sent), `numMessagesSent` and `expectTTL`. Devices with nothing in progress are
    simply absent.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def list(self, macs: List[int]) -> Optional[List[dict]]:
        """
        Get the live alert status for a set of devices

        :param macs: device MACs from your account (e.g. ClientLocationView.allMacs); MACs that are not
                     devices in your account are skipped
        :return: list of status dicts ({'triggers': [...]}) or None if the request fails
        """
        body = [str(int(mac)) for mac in macs]
        response = authed_request(self.api_auth, "POST", "alertstatus/list", json_body=body)
        if response.status_code != 200:
            self.logger.error("Failed to list alert statuses: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None
        return response.json()
