import logging
from typing import List, Optional

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class StrategyService:
    """
    Create, list, update and remove control strategies (threshold rules that drive device commands).

    A strategy looks like an alert rule plus commands. Document fields: `id`, `owner` (your
    account's client id), `name`, `description`, `sensorMacs` (comma-separated device MACs from your
    account), `sensorType`, `thresholdA` / `thresholdAType` (True = trigger above, False = below),
    an optional time-windowed override `thresholdB` / `thresholdBType` active between
    `thresholdBStartTime` and `thresholdBEndTime` (hours of the day as floats, 13.5 = 13:30),
    `controlStrategy`, `exceededCommand`, `backToNormalCommand` and `disabled`.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def build(owner: str, name: str, sensor_macs: List[int], sensor_type: int, threshold_a: float,
              trigger_above: bool = True, exceeded_command: str = "", back_to_normal_command: str = "",
              description: str = "", control_strategy: bool = True, disabled: bool = False) -> dict:
        """
        Build a strategy document ready for save()

        :param owner: your account's client id (APIClient.get_client_id())
        :param name: display name
        :param sensor_macs: device MACs from your account the strategy watches
        :param sensor_type: the sensor type integer the threshold applies to
        :param threshold_a: the threshold value
        :param trigger_above: True to trigger when readings go above threshold_a, False for below
        :param exceeded_command: command sent when the threshold is crossed
        :param back_to_normal_command: command sent when readings return to normal
        :param description: free-text description
        :param control_strategy: whether the strategy sends its commands
        :param disabled: create the strategy disabled
        :return: dict in the API's strategy shape (no time-windowed override; set thresholdB* to add one)
        """
        return {
            "id": None, "owner": owner, "name": name, "description": description,
            "sensorMacs": ",".join(str(int(m)) for m in sensor_macs), "sensorType": int(sensor_type),
            "thresholdA": float(threshold_a), "thresholdAType": bool(trigger_above),
            "thresholdB": 0.0, "thresholdBType": bool(trigger_above),
            "thresholdBStartTime": 0.0, "thresholdBEndTime": 0.0,
            "controlStrategy": bool(control_strategy), "exceededCommand": exceeded_command,
            "backToNormalCommand": back_to_normal_command, "disabled": bool(disabled),
        }

    def list(self) -> Optional[List[dict]]:
        """
        List the account's strategies

        :return: list of strategy dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "strategy/list")
        if response.status_code != 200:
            self.logger.error("Failed to list strategies: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None
        return response.json()

    def save(self, strategy: dict) -> WebServiceBoolean:
        """
        Create a strategy. The response does not carry the new id; find it again via list().

        :param strategy: strategy dict (see build()); `owner` must be your account's client id
        :return: WebServiceBoolean
        """
        body = {k: v for k, v in strategy.items() if not (k == 'id' and v is None)}
        response = authed_request(self.api_auth, "POST", "strategy/save", json_body=body)
        return ws_bool_from_response(response, "Failed to save strategy")

    def update(self, strategy: dict) -> WebServiceBoolean:
        """
        Update a strategy. Every field is replaced, so start from a document returned by list().

        :param strategy: the full strategy dict as returned by list() (id and owner required)
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "strategy/update", json_body=strategy)
        return ws_bool_from_response(response, "Failed to update strategy")

    def remove(self, strategy: dict) -> WebServiceBoolean:
        """
        Remove a strategy

        :param strategy: the strategy dict as returned by list() (id and owner are required)
        :return: WebServiceBoolean
        """
        body = {'id': strategy['id'], 'owner': strategy['owner']}
        response = authed_request(self.api_auth, "POST", "strategy/remove", json_body=body)
        return ws_bool_from_response(response, "Failed to remove strategy")
