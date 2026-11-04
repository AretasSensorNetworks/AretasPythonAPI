import logging
from typing import List, Optional

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class AudioEventsService:
    """
    Audio classification events from your devices, the notification rules that act on them,
    and the class maps that group raw sound classes into categories.

    Every event carries per-class and per-category scores from an audio classification model.
    Those scores are model confidence, not proof that the sound occurred — treat them as a
    signal to review, not as a verified record.

    Event shape: {mac, timestamp (epoch ms UTC), modelId, mapVersion,
    topK: [{classIndex, mid, name, score}], categoryScores: {"<categoryId>": 0..1},
    clip: {durationMs, sampleRate, peakDbfs} | None, topClassName, topClassScore,
    topCategory, topCategoryScore}. `peakDbfs` is digital full-scale level, not a calibrated
    sound pressure level.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    # ---------------------------------------------------------------- events

    def get_latest_events(self, limit: int = 100) -> Optional[List[dict]]:
        """
        Get the most recent audio events across the devices in your account, newest first

        :param limit: maximum number of events (values <= 0 mean 100; capped at 5000)
        :return: list of event dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "audioevents/events/latest", params={'limit': limit})
        if response.status_code != 200:
            self.logger.error("Failed to get latest audio events: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def get_events_by_range(self, macs: List[int], begin: int, end: int, limit: int = 500) -> Optional[List[dict]]:
        """
        Get audio events for one or more devices within a time window, newest first

        :param macs: device MACs from your account (e.g. ClientLocationView.allMacs); at least one is required
        :param begin: window start, epoch ms UTC
        :param end: window end, epoch ms UTC (must be >= begin; windows longer than ~32 days are rejected)
        :param limit: maximum number of events (values <= 0 mean 100; capped at 5000)
        :return: list of event dicts or None if the request fails
        """
        params = {'macs': list(macs), 'begin': begin, 'end': end, 'limit': limit}
        response = authed_request(self.api_auth, "GET", "audioevents/events/byrange", params=params)
        if response.status_code != 200:
            self.logger.error("Failed to get audio events by range: HTTP {} {}"
                              .format(response.status_code, response.text[:200]))
            return None
        return response.json()

    def get_event_counts(self, begin: int, end: int) -> Optional[List[dict]]:
        """
        Count audio events per top category across the devices in your account

        :param begin: window start, epoch ms UTC
        :param end: window end, epoch ms UTC (must be >= begin)
        :return: list of {category, count, maxScore} dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "audioevents/events/counts",
                                  params={'begin': begin, 'end': end})
        if response.status_code != 200:
            self.logger.error("Failed to get audio event counts: HTTP {}".format(response.status_code))
            return None
        return response.json()

    # ----------------------------------------------------------------- rules

    @staticmethod
    def build_rule(description: str, macs: List[int], categories: Optional[List[str]] = None,
                   classes: Optional[List[str]] = None, min_confidence: float = 0.5,
                   emails: Optional[List[str]] = None, sms_numbers: Optional[List[str]] = None,
                   webhooks: Optional[List[dict]] = None, cooldown_seconds: int = 0,
                   quiet_start_hour: float = -1, quiet_end_hour: float = -1, timezone: str = "",
                   enabled: bool = True) -> dict:
        """
        Build a notification rule document ready for save_rule()

        :param description: display name of the rule
        :param macs: device MACs from your account the rule watches. REQUIRED — an empty list matches
                     nothing (it never means "all devices")
        :param categories: category ids (from the active class map) that trigger the rule
        :param classes: raw class names or ids (case-insensitive) that trigger the rule;
                        at least one of categories/classes is required
        :param min_confidence: minimum model score 0..1 for the rule to fire
        :param emails: email addresses to notify
        :param sms_numbers: phone numbers to notify by SMS
        :param webhooks: list of {"url": "https://...", "secret": "..."}; when a secret is set the POST carries
                         an X-Aretas-Signature header (HMAC-SHA256 hex of the body)
        :param cooldown_seconds: minimum seconds between notifications per device (0 = server default, 300)
        :param quiet_start_hour: start of a daily quiet window in float hours (13.5 = 13:30), -1 = disabled
        :param quiet_end_hour: end of the quiet window in float hours (may wrap past midnight), -1 = disabled
        :param timezone: IANA timezone for the quiet window (empty = UTC)
        :param enabled: whether the rule is armed
        :return: dict in the API's rule shape (at least one of emails/sms_numbers/webhooks is required to save)
        """
        return {
            "id": None, "description": description, "enabled": enabled,
            "macs": [int(m) for m in macs],
            "categories": list(categories or []), "classes": list(classes or []),
            "minConfidence": float(min_confidence), "cooldownSeconds": int(cooldown_seconds),
            "quietStartHour": float(quiet_start_hour), "quietEndHour": float(quiet_end_hour),
            "timezone": timezone, "emails": list(emails or []), "smsNumbers": list(sms_numbers or []),
            "webhooks": list(webhooks or []),
        }

    def list_rules(self) -> Optional[List[dict]]:
        """
        List the audio notification rules in your account

        :return: list of rule dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "audioevents/rules/list")
        if response.status_code != 200:
            self.logger.error("Failed to list audio rules: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def save_rule(self, rule: dict) -> WebServiceBoolean:
        """
        Create (blank/None id) or update (id of a rule in your account) an audio notification rule.
        The rule must name an explicit, non-empty list of device MACs from your account — an empty
        list matches nothing.

        :param rule: rule dict (see build_rule(), or a dict returned by list_rules())
        :return: WebServiceBoolean (the message explains validation failures)
        """
        response = authed_request(self.api_auth, "POST", "audioevents/rules/save", json_body=rule)
        return ws_bool_from_response(response, "Failed to save audio rule")

    def delete_rule(self, rule_id: str) -> WebServiceBoolean:
        """
        Delete an audio notification rule (note: this is a GET request on the wire)

        :param rule_id: id of a rule in your account
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "GET", "audioevents/rules/delete", params={'id': rule_id})
        return ws_bool_from_response(response, "Failed to delete audio rule")

    # ------------------------------------------------------------- class maps

    def list_class_maps(self) -> Optional[List[dict]]:
        """
        List the audio class maps (how raw model classes fold into categories)

        Class map shape: {id, modelId, mapVersion, description, active,
        categories: [{id, label, color, description}], mappings: [{classIndex, mid, name, category, weight}]}

        :return: list of class map dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "audioevents/classmap/list")
        if response.status_code != 200:
            self.logger.error("Failed to list audio class maps: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def get_active_class_map(self, model_id: str) -> Optional[dict]:
        """
        Get the active class map for a model (the highest active mapVersion)

        :param model_id: the classification model id
        :return: class map dict, or None if there is no active map for that model or the request fails
        """
        response = authed_request(self.api_auth, "GET", "audioevents/classmap/active", params={'modelId': model_id})
        if response.status_code == 404:
            self.logger.info("No active audio class map for model {}".format(model_id))
            return None
        if response.status_code != 200:
            self.logger.error("Failed to get active audio class map: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def save_class_map(self, class_map: dict) -> WebServiceBoolean:
        """
        Create (blank/None id) or update a class map. Only available to accounts with class-map
        administration enabled.

        Validation: modelId required, at least one category, unique category ids, and every mapping
        must reference a known category.

        :param class_map: class map dict (see list_class_maps() for the shape)
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "audioevents/classmap/save", json_body=class_map)
        return ws_bool_from_response(response, "Failed to save audio class map")

    def delete_class_map(self, class_map_id: str) -> WebServiceBoolean:
        """
        Delete a class map (a GET request on the wire). Only available to accounts with class-map
        administration enabled.

        :param class_map_id: id of the class map
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "GET", "audioevents/classmap/delete", params={'id': class_map_id})
        return ws_bool_from_response(response, "Failed to delete audio class map")
