import logging
from typing import List, Optional

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class DownAlertService:
    """
    List and edit "down alerts" — notifications raised when devices stop reporting.

    A down alert has no threshold: it fires once its devices have been silent for `durationTrigger`
    milliseconds. Document fields: `id`, `revision`, `owner` (your client id), `sensorMacs`
    (comma-separated device MACs from your account), `sensorType`, `durationTrigger` (ms of silence),
    `alertEmails` / `alertSMSes` (comma-separated contacts), `alertFrequency`, `maxNumAlerts`,
    `alertTriggerTTL`.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)
        self._client_id: Optional[str] = None

    def _own_client_id(self) -> Optional[str]:
        """The authenticated account's client id, read once from the client location view."""
        if self._client_id is None:
            response = authed_request(self.api_auth, "GET", "client/locationview")
            if response.status_code == 200:
                self._client_id = response.json().get('id') or None
            else:
                self.logger.error("Failed to read client id: HTTP {}".format(response.status_code))
        return self._client_id

    def list(self, client_id: Optional[str] = None) -> Optional[List[dict]]:
        """
        List the account's down alerts

        :param client_id: your account's client id; looked up automatically when omitted (older servers
                          require it, so it is always sent)
        :return: list of down alert dicts or None if the request fails
        """
        client_id = client_id or self._own_client_id()
        params = {'id': client_id} if client_id else None
        response = authed_request(self.api_auth, "GET", "downalert/list", params=params)
        if response.status_code != 200:
            self.logger.error("Failed to list down alerts: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None
        return response.json()

    def update(self, down_alert: dict) -> WebServiceBoolean:
        """
        Update a down alert. Every field is replaced, so start from a document returned by list()
        and change what you need (e.g. `durationTrigger`, `alertEmails`, `sensorMacs`).

        :param down_alert: the full down alert dict; `id` and `owner` must be the ones returned by list()
                           (owner = your account's client id)
        :return: WebServiceBoolean
        """
        if not down_alert.get('owner'):
            return WebServiceBoolean(False, "down_alert['owner'] must be your account's client id")
        response = authed_request(self.api_auth, "POST", "downalert/update", json_body=down_alert)
        return ws_bool_from_response(response, "Failed to update down alert")
