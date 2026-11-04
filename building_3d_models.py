import logging
import os
from typing import List, Optional

import requests

from auth import APIAuth
from entities import WebServiceBoolean
from rest_helper import authed_request, ws_bool_from_response


class Building3DModelService:
    """
    Upload, list, update and delete 3D building models (GLB or STL) and the device placements inside them.

    Model document shape: {id, owner (the site location id), ownerClientId, description,
    name (the uploaded filename), mimeType ("model/gltf-binary" | "model/stl"), fileSize,
    scaleFactor (model units -> metres), upAxis ("Y" | "Z"), units (display label),
    placements: [{mac, x, y, z, source}], createdBy, createdTime}.

    Placements are embedded in the model document as MODEL-LOCAL coordinates (before the
    scaleFactor/upAxis calibration is applied), so re-calibrating a model never moves its
    devices. A device that is absent from `placements` is unplaced. Change any number of
    placements and save them with ONE update() call.
    """

    MAX_UPLOAD_BYTES = 64 * 1024 * 1024
    MIME_TYPES = {".glb": "model/gltf-binary", ".stl": "model/stl"}

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def build(location_id: str, description: str, name: str, mime_type: str, scale_factor: float = 1.0,
              up_axis: str = "Y", units: str = "m", file_size: int = 0,
              placements: Optional[List[dict]] = None) -> dict:
        """
        Build a 3D model document ready for create()

        :param location_id: id of a site location in your account (becomes the model's `owner`)
        :param description: display name of the model
        :param name: the sanitized filename returned by upload_file() — must match exactly
        :param mime_type: "model/gltf-binary" for .glb or "model/stl" for .stl
        :param scale_factor: model units -> metres (must be > 0; e.g. 0.001 for a model drawn in millimetres)
        :param up_axis: "Y" or "Z" — which model axis points up
        :param units: display label for the model's units
        :param file_size: file size in bytes (informational)
        :param placements: optional list of placement dicts (see build_placement())
        :return: dict in the API's 3D model shape
        """
        return {
            "id": None, "owner": location_id, "description": description, "name": name,
            "mimeType": mime_type, "fileSize": int(file_size), "scaleFactor": float(scale_factor),
            "upAxis": up_axis, "units": units, "placements": list(placements or []),
        }

    @staticmethod
    def build_placement(mac: int, x: float, y: float, z: float, source: str = "manual") -> dict:
        """
        Build one device placement for a model's `placements` list

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param x: model-local x coordinate (model units, before calibration)
        :param y: model-local y coordinate
        :param z: model-local z coordinate
        :param source: how the position was obtained ("manual")
        :return: placement dict
        """
        return {"mac": int(mac), "x": float(x), "y": float(y), "z": float(z), "source": source}

    def list(self, location_id: str = "") -> Optional[List[dict]]:
        """
        List 3D models

        :param location_id: optional id of a site location in your account; empty = every model in your account
        :return: list of model dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "building3dmodels/list", params={'locationId': location_id})
        if response.status_code != 200:
            self.logger.error("Failed to list 3D models: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def upload_file(self, location_id: str, file_path: str) -> Optional[str]:
        """
        Upload a model file (step one of creating a model). Only .glb and .stl are accepted — a .gltf
        is rejected because its external buffer/texture files cannot travel in a single upload (export
        as binary GLB instead). Files over 64 MB are rejected.

        :param location_id: id of a site location in your account the model belongs to
        :param file_path: local path to a .glb or .stl file
        :return: the SANITIZED filename the server stored the file under (use it as the document's
                 `name`), or None if the upload fails
        """
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in self.MIME_TYPES:
            self.logger.error("Only .glb and .stl model files are accepted (got {})".format(ext or "no extension"))
            return None
        if os.path.getsize(file_path) > self.MAX_UPLOAD_BYTES:
            self.logger.error("Model file exceeds the 64 MB upload limit")
            return None

        url = self.api_auth.api_config.get_api_url() + "file/upload"

        def _do(token: str) -> requests.Response:
            # multipart upload: requests sets the Content-Type boundary itself, so this can't go through
            # authed_request (which only sends JSON bodies)
            with open(file_path, "rb") as fh:
                return requests.post(url, headers={"Authorization": "Bearer {}".format(token)},
                                     files={"file": (os.path.basename(file_path), fh, "application/octet-stream")},
                                     data={"type": "BUILDING_MODEL", "locationId": location_id},
                                     timeout=300)

        response = _do(self.api_auth.get_token() or "")
        if response.status_code == 401:
            self.api_auth.refresh_token()
            response = _do(self.api_auth.get_token() or "")

        result = ws_bool_from_response(response, "Failed to upload 3D model file")
        message = result.get_message() or ""
        if not result.get_boolean_response() or not message.startswith("name:"):
            self.logger.error("3D model upload rejected: {}".format(message))
            return None
        return message[len("name:"):]

    def create(self, model: dict) -> WebServiceBoolean:
        """
        Create a 3D model document (step two, after upload_file()). On success the message is
        "id:<new model id>".

        :param model: model dict (see build()); `name` must be the filename returned by upload_file()
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "building3dmodels/create", json_body=model)
        return ws_bool_from_response(response, "Failed to create 3D model")

    def upload_and_create(self, location_id: str, file_path: str, description: str, scale_factor: float = 1.0,
                          up_axis: str = "Y", units: str = "m",
                          placements: Optional[List[dict]] = None) -> Optional[str]:
        """
        Convenience: upload a .glb/.stl file and create its model document in one call

        :param location_id: id of a site location in your account
        :param file_path: local path to a .glb or .stl file (max 64 MB)
        :param description: display name of the model
        :param scale_factor: model units -> metres (> 0)
        :param up_axis: "Y" or "Z"
        :param units: display label for the model's units
        :param placements: optional initial placements (see build_placement())
        :return: the new model's id, or None if either step fails
        """
        safe_name = self.upload_file(location_id, file_path)
        if safe_name is None:
            return None

        ext = os.path.splitext(safe_name)[1].lower()
        model = self.build(location_id, description, safe_name, self.MIME_TYPES.get(ext, "model/gltf-binary"),
                           scale_factor=scale_factor, up_axis=up_axis, units=units,
                           file_size=os.path.getsize(file_path), placements=placements)
        result = self.create(model)
        message = result.get_message() or ""
        if not result.get_boolean_response():
            self.logger.error("Failed to create 3D model document: {}".format(message))
            return None
        return message[len("id:"):] if message.startswith("id:") else None

    def update(self, model: dict) -> WebServiceBoolean:
        """
        Update a 3D model document — description, calibration (scaleFactor/upAxis/units) and the full
        `placements` list are all saved in this one call.

        :param model: the full model dict as returned by list(), with your edits applied
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "POST", "building3dmodels/update", json_body=model)
        return ws_bool_from_response(response, "Failed to update 3D model")

    def delete(self, model_id: str) -> WebServiceBoolean:
        """
        Delete a 3D model and its uploaded file (a GET request on the wire)

        :param model_id: id of a 3D model in your account
        :return: WebServiceBoolean
        """
        response = authed_request(self.api_auth, "GET", "building3dmodels/delete", params={'id': model_id})
        return ws_bool_from_response(response, "Failed to delete 3D model")

    def get_model_file(self, model_id: str) -> Optional[bytes]:
        """
        Download a model's binary file (GLB or STL — check the document's `mimeType`)

        :param model_id: id of a 3D model in your account
        :return: the file bytes or None if the request fails
        """
        url = self.api_auth.api_config.get_api_url() + "building3dmodels/getmodel"

        # this endpoint authenticates with a query-string token (it was built for direct links), so the
        # request URL carries a credential — don't log or share it
        def _do(token: str) -> requests.Response:
            return requests.get(url, params={'bearerToken': token, 'modelId': model_id}, timeout=300)

        response = _do(self.api_auth.get_token() or "")
        if response.status_code == 401:
            self.api_auth.refresh_token()
            response = _do(self.api_auth.get_token() or "")

        if response.status_code != 200:
            self.logger.error("Failed to download 3D model file: HTTP {}".format(response.status_code))
            return None
        return response.content
