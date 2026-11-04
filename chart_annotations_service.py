import logging
from typing import List, Optional

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class ChartAnnotationsService:
    """
    Create, list, update and delete chart annotations — point-in-time or range notes on your devices' charts
    ("filter changed", "HVAC serviced").

    Annotation shape: {id, owner, macs: [mac], types: [sensorType], startTimestamp, endTimestamp,
    text, color, createdBy, createdTime}. Timestamps are epoch ms UTC; endTimestamp 0 = a point note,
    endTimestamp > startTimestamp = a range note. An empty `types` list means the note applies to every
    analyte of the listed devices.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def build(macs: List[int], text: str, start_timestamp: int, end_timestamp: int = 0,
              types: Optional[List[int]] = None, color: str = "") -> dict:
        """
        Build an annotation document ready for save()

        :param macs: device MACs from your account the note belongs to (at least one)
        :param text: the note text (non-blank, at most 500 characters)
        :param start_timestamp: epoch ms UTC of the note (or the start of the range)
        :param end_timestamp: 0 for a point note, or the end of the range (must be > start_timestamp)
        :param types: optional sensor types the note applies to (empty = all analytes)
        :param color: optional display color (e.g. "#f5c542")
        :return: dict in the API's annotation shape
        """
        return {
            "id": None, "macs": [int(m) for m in macs], "types": [int(t) for t in (types or [])],
            "startTimestamp": int(start_timestamp), "endTimestamp": int(end_timestamp),
            "text": text, "color": color,
        }

    def list(self, begin: int = -1, end: int = -1) -> Optional[List[dict]]:
        """
        List the annotations in your account, optionally only those overlapping a time window

        :param begin: window start, epoch ms UTC (-1 together with end=-1 = no window, return everything)
        :param end: window end, epoch ms UTC (must be >= begin when both are set)
        :return: list of annotation dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "chartannotations/list", params={'begin': begin, 'end': end})
        if response.status_code != 200:
            self.logger.error("Failed to list chart annotations: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def save(self, annotation: dict) -> WebServiceBoolean:
        """
        Create (blank/None id) or update (id of an annotation in your account) an annotation.
        On create the message is "id:<new annotation id>".

        :param annotation: annotation dict (see build(), or a dict returned by list())
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "chartannotations/save", json_body=annotation)
        return ws_bool_from_response(response, "Failed to save chart annotation")

    def delete(self, annotation_id: str) -> WebServiceBoolean:
        """
        Delete an annotation (a GET request on the wire)

        :param annotation_id: id of an annotation in your account
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "GET", "chartannotations/delete", params={'id': annotation_id})
        return ws_bool_from_response(response, "Failed to delete chart annotation")
