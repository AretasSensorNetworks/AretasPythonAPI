import logging
from auth import APIAuth
import requests
from requests.models import PreparedRequest
import json
from typing import Dict, List, Optional

from entities import SensorDatum, SensorDataByType, SensorBit
from rest_helper import authed_request


class SensorDataQuery:
    """
    Use this class for querying historical sensor data from the API
    There are many additional options for these queries, so see the function docs
    """

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def refresh_token(self):
        """Refresh the API token"""
        self.api_auth.refresh_token()

    def get_data(self, mac: int,
                 begin: int,
                 end: int,
                 types: list = [],
                 limit: int = 1000000,
                 down_sample: bool = False,
                 threshold: int = 300,
                 moving_average: bool = False,
                 window_size: int = 10,
                 moving_average_type: int = 0,
                 offset_data: bool = False,
                 requested_indexes: list = [],
                 arr_ieq_assumptions: list = [],
                 iq_range: float = -1.0,
                 interpolate_data: bool = False,
                 interpolate_timestep: int = 120000,
                 interpolate_type: int = 0
                 ) -> list[SensorDatum]:
        """
        This is the main sensor data query end point, most other data query
        endpoints are rarely used or may ultimately be deprecated

        Any of the unix epoch timestamps are in milliseconds and can be converted to python datetime with:
        datetime.utcfromtimestamp(sensorDatum.get("timestamp") / 1000)

        :param mac - the MAC address of the device being queried
        :param types - zero, one or many sensor types. If no types are specified,
         all the types belonging to the MAC are returned
        :param begin - the begin / start timestamp in unix epoch milliseconds
        (GMT)
        :param end - the end timestamp in unix epoch milliseconds (GMT)
        :param limit - the query size limit, defaults to 1,000,000 records
        :param down_sample - downsample - whether or not to downsample the data
        :param threshold - the threshold value for the downsampler
        :param moving_average - movingAverage - whether or not to enable moving average
        :param window_size - windowSize - the window size for the moving average
        :param moving_average_type - movingAverageType - the moving average type
        :param offset_data - offsetData - whether or not to offset the query time from when the
        sensor last reported
        :param requested_indexes - requestedIndexes - any IEQ indexes requested
        :param arr_ieq_assumptions - arrIEQAssumptions - an array of IEQ assumptions for the indexes
        :param iq_range - iqRange - whether or not to filter outliers, -1 (default) is
        disabled, otherwise specify an interquartile range
        :param interpolate_data - interpolateData - whether or not to interpolate the data
        :param interpolate_timestep - interpolateTimestep - the interpolation timestep
        :param interpolate_type - interpolateType - the interpolation type (akima, linear_

        :return: a dict with
        {
            'mac': device address,
            'type': sensor type,
            'data': the datum,
            'timestamp': unix epoch timestamp
        }
        """
        url = self.api_auth.api_config.get_api_url() + "sensordata/byrange"
        params = {
            'mac': mac,
            'begin': begin,
            'end': end,
            'limit': limit,
            'offsetData': offset_data
        }

        if len(types) > 0:
            params['type'] = types

        if down_sample:
            params['downsample'] = down_sample
            params['threshold'] = threshold

        if moving_average:
            params['movingAverage'] = moving_average
            params['windowSize'] = window_size
            params['movingAverageType'] = moving_average_type

        if iq_range > 0:
            params['iqRange'] = iq_range

        if len(requested_indexes) > 0:
            params['requestedIndexes'] = requested_indexes
            params['arrIEQAssumptions'] = arr_ieq_assumptions

        if interpolate_data:
            params['interpolateData'] = interpolate_data
            params['interpolateTimestep'] = interpolate_timestep
            params['interpolateType'] = interpolate_type

        req = PreparedRequest()
        req.prepare_url(url, params)
        self.logger.info("Request URL:".format(req.url))

        headers = {
            "Authorization": "Bearer {}".format(self.api_auth.get_token()),
            "X-AIR-Token": str(mac)}

        response = requests.get(req.url, headers=headers)

        if response.status_code == 200:

            sensor_data = []

            json_response = json.loads(response.content.decode())

            # the response headers contain the mac of the query if you need it for async calls
            # we'll put it in the dict for ease of use
            # normally the WS doesn't return it along with the query as these can be very data intensive calls
            # and adding a bunch of unnecessary string data to the response just adds overhead
            mac_rcvd = int(response.headers['X-AIR-Token'])

            for sensorDatum in json_response:
                sensor_data.append(
                    SensorDatum(
                        mac_rcvd,
                        sensorDatum.get('type'),
                        sensorDatum.get('timestamp'),
                        sensorDatum.get('data')
                    )
                )

            return sensor_data

        else:
            self.logger.warning("Invalid response code:{}".format(response.status_code))
            return None

    def print_config(self):
        print(self.api_auth.api_config.get_api_url())

    @staticmethod
    def reshape_by_type(raw_sensor_data: list[dict]) -> dict[int, SensorDataByType]:
        """
        Reshape a standard query response into a type indexed dict
        """
        sensor_data_reshaped = dict[int, SensorDataByType]()

        for datum in raw_sensor_data:
            sensor_type = int(datum['type'])
            if sensor_type not in sensor_data_reshaped:
                sensor_data_by_type = SensorDataByType(sensor_type=sensor_type, sensor_data=list())
                sensor_data_reshaped[sensor_type] = sensor_data_by_type

            sensor_data_reshaped[sensor_type].sensor_data.append(
                SensorBit(timestamp=datum['timestamp'], data=datum['data'])
            )

        return sensor_data_reshaped

    # ------------------------------------------------------------------
    # Additional sensor data endpoints
    #
    # The processing parameters shared by get_data_batch(), get_csv(), get_csv_column_ordered() and
    # get_field_encoded_image() behave exactly as documented on get_data(): limit, down_sample/threshold,
    # moving_average/window_size/moving_average_type, iq_range (outlier filter, -1 = off),
    # requested_indexes + arr_ieq_assumptions (five values in [lux, dB, temp C, RH, CO2] order, -1 = no
    # assumption) and interpolate_data/interpolate_timestep (ms)/interpolate_type (0 = Akima, 1 = linear).
    # Only the options you turn on are sent.
    # ------------------------------------------------------------------

    MAX_BATCH_MACS = 100

    @staticmethod
    def _pipeline_params(begin: int, end: int, types: Optional[List[int]], limit: int, down_sample: bool,
                         threshold: int, moving_average: bool, window_size: int, moving_average_type: int,
                         offset_data: bool, requested_indexes: Optional[List[int]],
                         arr_ieq_assumptions: Optional[List[float]], iq_range: float, interpolate_data: bool,
                         interpolate_timestep: int, interpolate_type: int) -> dict:
        if begin is None or end is None or int(begin) < 0 or int(end) < 0:
            raise ValueError("begin and end (unix epoch milliseconds) are required")
        params = {'begin': int(begin), 'end': int(end), 'limit': int(limit)}
        if offset_data:
            params['offsetData'] = 'true'
        if types:
            params['type'] = list(types)
        if down_sample:
            params['downsample'] = 'true'
            params['threshold'] = int(threshold)
        if moving_average:
            params['movingAverage'] = 'true'
            params['windowSize'] = int(window_size)
            params['movingAverageType'] = int(moving_average_type)
        if iq_range is not None and iq_range > 0:
            params['iqRange'] = iq_range
        if requested_indexes:
            params['requestedIndexes'] = list(requested_indexes)
            params['arrIEQAssumptions'] = list(arr_ieq_assumptions or [-1, -1, -1, -1, -1])
        if interpolate_data:
            params['interpolateData'] = 'true'
            params['interpolateTimestep'] = int(interpolate_timestep)
            params['interpolateType'] = int(interpolate_type)
        return params

    def get_data_batch(self, macs: List[int],
                       begin: int,
                       end: int,
                       types: Optional[List[int]] = None,
                       limit: int = 2000000,
                       down_sample: bool = False,
                       threshold: int = 100,
                       moving_average: bool = False,
                       window_size: int = 1,
                       moving_average_type: int = 0,
                       requested_indexes: Optional[List[int]] = None,
                       arr_ieq_assumptions: Optional[List[float]] = None,
                       iq_range: float = -1.0,
                       interpolate_data: bool = False,
                       interpolate_timestep: int = 30000,
                       interpolate_type: int = 0
                       ) -> Optional[Dict[int, List[dict]]]:
        """
        Query historical data for up to 100 devices in ONE request. Prefer this over calling get_data()
        in a loop: it is one round trip instead of one per device, and the processing options are applied
        to each device's data separately. For more than 100 devices, split the list into chunks of 100.

        offset_data is not supported here (each device would need its own time window); use get_data()
        per device if you need it.

        :param macs: 1-100 device MACs from your account (e.g. ClientLocationView.allMacs)
        :param begin: the begin / start timestamp in unix epoch milliseconds (UTC)
        :param end: the end timestamp in unix epoch milliseconds (UTC)
        :param types: zero, one or many sensor types; empty returns every type each device reports
        :param limit: the query size limit. It bounds the whole batch when no types are given; when types
            are given the readings are not truncated, so keep the window reasonable
        :param down_sample: see get_data()
        :param threshold: see get_data()
        :param moving_average: see get_data(); moving_average_type=1 with window_size in ms gives
            time-bucketed means per device
        :param window_size: see get_data()
        :param moving_average_type: see get_data()
        :param requested_indexes: see get_data()
        :param arr_ieq_assumptions: see get_data()
        :param iq_range: see get_data()
        :param interpolate_data: see get_data()
        :param interpolate_timestep: see get_data()
        :param interpolate_type: see get_data()
        :return: dict keyed by MAC (int) -> list of {'type', 'timestamp', 'data'} dicts. Every requested MAC
            is present (an empty list when it has no data in the window). None if the request fails.
        """
        if not macs:
            raise ValueError("at least one mac is required")
        if len(macs) > self.MAX_BATCH_MACS:
            raise ValueError("at most {} macs per batch query (got {}); split the list into chunks".format(
                self.MAX_BATCH_MACS, len(macs)))

        params = self._pipeline_params(begin, end, types, limit, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, False, requested_indexes,
                                       arr_ieq_assumptions, iq_range, interpolate_data, interpolate_timestep,
                                       interpolate_type)
        params['mac'] = [int(m) for m in macs]

        response = authed_request(self.api_auth, "GET", "sensordata/byrangebatch", params=params, timeout=300)
        if response.status_code != 200:
            self.logger.error("Batch sensor data query failed: HTTP {} {}".format(
                response.status_code, response.text[:200]))
            return None

        # JSON object keys are strings; hand back int MACs to match the rest of the library
        return {int(mac): data for mac, data in response.json().items()}

    def get_latest_readings(self, mac: int) -> Optional[List[dict]]:
        """
        Fetch the most recent stored reading of each sensor type for one device, read from historical
        storage. For live dashboards prefer APICache.get_latest_data(), which is faster and takes many
        devices at once.

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :return: list of {'type', 'timestamp', 'data'} dicts or None if the request fails
        """
        response = authed_request(self.api_auth, "GET", "sensordata/latest", params={'mac': mac}, timeout=60)
        if response.status_code != 200:
            self.logger.error("Failed to fetch latest readings for mac {}: HTTP {}".format(
                mac, response.status_code))
            return None
        return response.json()

    def get_csv(self, mac: int,
                begin: int,
                end: int,
                types: Optional[List[int]] = None,
                limit: int = 2000000,
                down_sample: bool = False,
                threshold: int = 100,
                moving_average: bool = False,
                window_size: int = 1,
                moving_average_type: int = 0,
                offset_data: bool = False,
                requested_indexes: Optional[List[int]] = None,
                arr_ieq_assumptions: Optional[List[float]] = None,
                iq_range: float = -1.0,
                interpolate_data: bool = False,
                interpolate_timestep: int = 30000,
                interpolate_type: int = 0
                ) -> Optional[str]:
        """
        Export a device's data as row-ordered CSV text (one reading per row). Accepts the same processing
        options as get_data().

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param begin: the begin / start timestamp in unix epoch milliseconds (UTC)
        :param end: the end timestamp in unix epoch milliseconds (UTC)
        :param types: zero, one or many sensor types; empty exports every type
        :param offset_data: offset the window so it ends when the device last reported
        :return: the CSV text or None if the request fails
        """
        params = self._pipeline_params(begin, end, types, limit, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, offset_data, requested_indexes,
                                       arr_ieq_assumptions, iq_range, interpolate_data, interpolate_timestep,
                                       interpolate_type)
        params['mac'] = mac
        response = authed_request(self.api_auth, "GET", "sensordata/byrange/csv", params=params, timeout=300)
        if response.status_code != 200:
            self.logger.error("CSV export failed for mac {}: HTTP {}".format(mac, response.status_code))
            return None
        return response.text

    def get_csv_column_ordered(self, mac: int,
                               begin: int,
                               end: int,
                               types: Optional[List[int]] = None,
                               limit: int = 2000000,
                               down_sample: bool = False,
                               threshold: int = 100,
                               moving_average: bool = False,
                               window_size: int = 1,
                               moving_average_type: int = 0,
                               offset_data: bool = False,
                               requested_indexes: Optional[List[int]] = None,
                               arr_ieq_assumptions: Optional[List[float]] = None,
                               iq_range: float = -1.0,
                               interpolate_data: bool = False,
                               interpolate_timestep: int = 30000,
                               interpolate_type: int = 0,
                               sensor_header_type: int = 0
                               ) -> Optional[str]:
        """
        Export a device's data as column-ordered CSV text: one row per timestamp, one column per sensor type
        (readings are grouped onto shared rows; with interpolate_data the columns are resampled onto a
        common time step). Accepts the same processing options as get_data().

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param begin: the begin / start timestamp in unix epoch milliseconds (UTC)
        :param end: the end timestamp in unix epoch milliseconds (UTC)
        :param types: zero, one or many sensor types; empty exports every type
        :param offset_data: offset the window so it ends when the device last reported
        :param sensor_header_type: column headers: 0 = sensor type numbers, 1 = sensor type labels
        :return: the CSV text, or None if the request fails or the window has no data
        """
        params = self._pipeline_params(begin, end, types, limit, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, offset_data, requested_indexes,
                                       arr_ieq_assumptions, iq_range, interpolate_data, interpolate_timestep,
                                       interpolate_type)
        params['mac'] = mac
        params['sensorHeaderType'] = int(sensor_header_type)
        response = authed_request(self.api_auth, "GET", "sensordata/byrange/csvordered", params=params,
                                  timeout=300)
        if response.status_code == 404:
            self.logger.warning("No data for mac {} in the requested window".format(mac))
            return None
        if response.status_code != 200:
            self.logger.error("Column-ordered CSV export failed for mac {}: HTTP {}".format(
                mac, response.status_code))
            return None
        return response.text

    def get_field_encoded_image(self, mac: int,
                                begin: int,
                                end: int,
                                types: Optional[List[int]] = None,
                                limit: int = 2000000,
                                down_sample: bool = False,
                                threshold: int = 100,
                                moving_average: bool = False,
                                window_size: int = 1,
                                moving_average_type: int = 0,
                                offset_data: bool = False,
                                requested_indexes: Optional[List[int]] = None,
                                arr_ieq_assumptions: Optional[List[float]] = None,
                                iq_range: float = -1.0,
                                interpolate_data: bool = False,
                                interpolate_timestep: int = 30000,
                                interpolate_type: int = 0,
                                field_type: int = 0,
                                field_image_scale: float = 1.0,
                                stacking_orientation: int = 0,
                                rotate90: bool = False,
                                palette_type: int = 0
                                ) -> Optional[bytes]:
        """
        Render a device's time series as angular-field images (Gramian / Markov-style encodings used as
        CNN inputs), one image per sensor type, merged into a single PNG. Types are stacked in descending
        sensor-type order. Accepts the same processing options as get_data().

        An N-reading series becomes an N x N image, so down-sample long windows first
        (e.g. down_sample=True, threshold=200).

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param begin: the begin / start timestamp in unix epoch milliseconds (UTC)
        :param end: the end timestamp in unix epoch milliseconds (UTC)
        :param types: zero, one or many sensor types; empty encodes every type
        :param offset_data: offset the window so it ends when the device last reported
        :param field_type: 0 = GASF (default), 1 = GADF, 2 = PASF, 3 = PADF
        :param field_image_scale: image scale factor (0.05 - 10)
        :param stacking_orientation: how per-type images are merged (0 or 1)
        :param rotate90: rotate each image 90 degrees
        :param palette_type: 0-3 thermal palette variants, 4 = visible spectrum
        :return: PNG image bytes or None if the request fails
        """
        params = self._pipeline_params(begin, end, types, limit, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, offset_data, requested_indexes,
                                       arr_ieq_assumptions, iq_range, interpolate_data, interpolate_timestep,
                                       interpolate_type)
        params.update({
            'mac': mac,
            'fieldType': int(field_type),
            'fieldImageScale': float(field_image_scale),
            'stackingOrientation': int(stacking_orientation),
            'rotate90': 'true' if rotate90 else 'false',
            'paletteType': int(palette_type),
        })
        response = authed_request(self.api_auth, "GET", "sensordata/fieldencoder", params=params, timeout=300)
        if response.status_code != 200:
            self.logger.error("Field encoder request failed for mac {}: HTTP {}".format(
                mac, response.status_code))
            return None
        return response.content
