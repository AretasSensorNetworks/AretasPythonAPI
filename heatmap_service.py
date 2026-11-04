import logging
from typing import List, Optional

import requests

from auth import APIAuth
from rest_helper import authed_request


class HeatmapService:
    """
    Server-rendered heatmap images (PNG) and palette mapping utilities.
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def get_building_map_heatmap(self, building_map_id: str, sensor_type: int, palette_choice: int = 4,
                                 k: float = 0.135, scale_factor: int = 1) -> Optional[bytes]:
        """
        Render a heatmap overlay of the LATEST readings of one sensor type from the devices placed on one
        of your site maps. The PNG has the site map image's pixel dimensions divided by scale_factor, so it
        can be laid directly over the map image.

        :param building_map_id: id of a site (building) map in your account
        :param sensor_type: the sensor type to render
        :param palette_choice: color palette index
        :param k: interpolation kernel width (larger = smoother spread)
        :param scale_factor: integer downscale factor for the output image (1 = full size)
        :return: PNG bytes or None if the request fails
        """
        params = {'buildingMapId': building_map_id, 'type': sensor_type, 'paletteChoice': palette_choice,
                  'k': k, 'scaleFactor': scale_factor}
        response = authed_request(self.api_auth, "GET", "heatmaps/buildingmap", params=params, timeout=60)
        if response.status_code != 200:
            self.logger.error("Failed to get building map heatmap: HTTP {}".format(response.status_code))
            return None
        return response.content

    def get_heatmap(self, width: int, height: int, x_positions: List[int], y_positions: List[int],
                    values: List[float], palette_choice: int = 0, k: float = 0.125,
                    scale_factor: int = 1) -> Optional[bytes]:
        """
        Utility: render a heatmap PNG from points you supply. No account data is involved.

        :param width: image width in pixels (1-4096)
        :param height: image height in pixels (1-4096)
        :param x_positions: x pixel coordinate of each point
        :param y_positions: y pixel coordinate of each point (same length as x_positions)
        :param values: value at each point (same length as x_positions; at most 5000 points)
        :param palette_choice: color palette index
        :param k: interpolation kernel width
        :param scale_factor: integer downscale factor for the output image
        :return: PNG bytes or None if the request fails (e.g. mismatched list lengths)
        """
        if not (len(x_positions) == len(y_positions) == len(values)):
            self.logger.error("x_positions, y_positions and values must be the same length")
            return None
        params = {'width': width, 'height': height, 'paletteChoice': palette_choice,
                  'xpositions': list(x_positions), 'ypositions': list(y_positions), 'values': list(values),
                  'k': k, 'scaleFactor': scale_factor}
        response = authed_request(self.api_auth, "GET", "heatmaps/get", params=params, timeout=60)
        if response.status_code != 200:
            self.logger.error("Failed to render heatmap: HTTP {}".format(response.status_code))
            return None
        return response.content

    def map_palette(self, source_values: List[int], palette_selection: int = 0) -> Optional[List[int]]:
        """
        Utility: map integers onto a color palette, scaled over the list's own min-max range.
        No account data is involved.

        :param source_values: integers to map (1 to 10,000 values)
        :param palette_selection: palette index
        :return: list of packed RGB integers (0xRRGGBB), one per input value, or None if the request fails
        """
        if not source_values:
            self.logger.error("source_values must not be empty")
            return None
        # unauthenticated utility endpoint: no account data, so no Authorization header is sent
        response = requests.get(self.api_auth.api_config.get_api_url() + "palette/mapint",
                                params={'sourceValues': list(source_values), 'paletteSelection': palette_selection},
                                timeout=30)
        if response.status_code != 200:
            self.logger.error("Failed to map palette: HTTP {}".format(response.status_code))
            return None
        return response.json()
