import base64
import logging
from typing import List, Optional, Sequence

import requests

from auth import APIAuth
from rest_helper import authed_request


class ExtSensorData:
    """
    Read extended sensor data (binary payloads such as audio frames and thermal-array images) and use the
    related audio/thermal helper utilities.

    Extended readings are separate from the standard numeric readings returned by SensorDataQuery. Note the
    time-window arguments for this family are named `start` / `end` (unix epoch milliseconds, UTC).
    """

    AUDIO_TYPE = 114
    AMG_THERMAL_TYPE = 247

    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def get_ext_reports(self, mac: int, start: int, end: int, sensor_type: int, limit: int = 500,
                        offset_data: bool = False) -> Optional[List[dict]]:
        """
        Fetch raw extended readings; decoding each payload is up to the caller (see payload_bytes())

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC)
        :param sensor_type: the extended sensor type (see SensorInfoService.get_ext_sensor_types())
        :param limit: maximum readings to return (default 500)
        :param offset_data: re-anchor the window so it ends at the device's last extended report
            (keeps the same duration)
        :return: list of dicts {'mac', 'type', 'timestamp', 'data'} or None if the request fails
        """
        params = self._params(mac, start, end, limit, offset_data)
        params['type'] = sensor_type
        return self._get_json("getextsensordata/bymactyperangelimit", params)

    def get_audio_data(self, mac: int, start: int, end: int, sensor_type: int = AUDIO_TYPE, limit: int = 500,
                       offset_data: bool = False) -> Optional[List[dict]]:
        """
        Fetch decoded audio frames (sensor type 114) with a pre-computed FFT for each frame

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC)
        :param sensor_type: the audio sensor type (default 114)
        :param limit: maximum frames to return (default 500)
        :param offset_data: re-anchor the window so it ends at the device's last audio report
        :return: list of dicts {'mac', 'type', 'timestamp', 'sampleData': [int], 'sampleRate',
            'ADCMaxVal', 'SPLRef', 'SPLRefADCValue', 'FFTData': [float], 'dominants': [float]}
            or None if the request fails. Frames that can't be decoded are skipped.
        """
        params = self._params(mac, start, end, limit, offset_data)
        params['type'] = sensor_type
        return self._get_json("getextsensordata/audiodata", params)

    def get_amg_thermal_report(self, mac: int, start: int, end: int, limit: int = 500,
                               offset_data: bool = False) -> Optional[dict]:
        """
        Fetch decoded 8x8 thermal-array frames (sensor type 247) plus summary statistics over the window

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC)
        :param limit: maximum frames to return (default 500)
        :param offset_data: re-anchor the window so it ends at the device's last thermal report
        :return: dict {'sensorData': [{'mac', 'timestamp', 'data': [64 floats, row-major], 'min', 'max',
            'avg'}], 'highestAvgTimestamp', 'highestPeakPixelTimestamp', 'lowestAvgTimestamp',
            'lowestLowPixelTimestamp', 'avgOfAllHottest', 'avgOfAllCoolest', 'avgOfAll'}, or None if the
            request fails -- including when the window holds no thermal frames, which the server reports
            as an error. Per-frame 'avg' describes that frame alone; per-frame 'min'/'max' accumulate
            across the frames returned so far, so compute a single frame's extremes from its 'data'.
        """
        params = self._params(mac, start, end, limit, offset_data)
        return self._get_json("getextsensordata/AMGThermalReport", params)

    def get_wav_file(self, mac: int, start: int, end: int, sensor_type: int = AUDIO_TYPE, limit: int = 500,
                     offset_data: bool = False) -> Optional[bytes]:
        """
        Download the audio frames in a window stitched together as one mono 16-bit PCM WAV file

        :param mac: a device MAC from your account (e.g. ClientLocationView.allMacs)
        :param start: window start, unix epoch milliseconds (UTC)
        :param end: window end, unix epoch milliseconds (UTC)
        :param sensor_type: the audio sensor type (default 114; the server's own default of 0 is not an
            audio type)
        :param limit: maximum audio frames to include (default 500)
        :param offset_data: re-anchor the window so it ends at the device's last audio report
        :return: the WAV file bytes (write them to a .wav file) or None if the request fails. A window with
            no audio yields an empty or unusable file, so check len() / the header before playing it.
        """
        params = self._params(mac, start, end, limit, offset_data)
        params['type'] = sensor_type
        response = authed_request(self.api_auth, "GET", "extutils/wavfile", params=params, timeout=120)
        if response.status_code != 200:
            self.logger.error("Failed to fetch WAV file for mac {}: HTTP {}".format(mac, response.status_code))
            return None
        return response.content

    def downsample_fft(self, data: List[dict], downsample_method: int = 0, epsilon: int = 50) -> Optional[List[dict]]:
        """
        Condense an FFT waterfall (magnitude-over-time per frequency bin) into fewer points per bin.
        This is a stateless utility: it only transforms the data you post.

        :param data: list of {'frequency': float, 'timestampMagPair': [{'timestamp': int, 'magnitude': float}, ...]}
        :param downsample_method: 0 = moving average (the only method that changes the data; other values
            return it unchanged)
        :param epsilon: roughly the number of points to keep per frequency bin (each bin is averaged in windows
            of len(points) // epsilon; bins already at or under epsilon points come back unchanged). Limits:
            10,000 bins and 2,000,000 points per call.
        :return: the condensed list in the same shape, or None if the request fails. In the averaged output
            each point's 'timestamp' holds half the span of its averaging window rather than an absolute
            time, so treat the result as an ordered sequence.
        """
        response = authed_request(self.api_auth, "POST", "extutils/downsampleFFT",
                                  params={'downsampleMethod': int(downsample_method), 'epsilon': int(epsilon)},
                                  json_body=data, timeout=60)
        if response.status_code != 200:
            self.logger.error("Failed to downsample FFT data: HTTP {}".format(response.status_code))
            return None
        return response.json()

    def thermal_image(self, thermal_data: Sequence[float]) -> Optional[bytes]:
        """
        Render one 8x8 thermal-array frame (64 temperatures in °C, row-major -- e.g. one frame's 'data' from
        get_amg_thermal_report()) as a PNG. The color scale is fixed at 18-30 °C. This is a stateless
        utility: it only renders the values you send.

        :param thermal_data: the 64 pixel temperatures
        :return: PNG bytes or None if the request fails
        """
        # This utility needs no authentication, so no credential is sent with it.
        url = self.api_auth.api_config.get_api_url() + "extutils/thermalimagehelper"
        csv = ",".join(str(float(v)) for v in thermal_data)
        response = requests.get(url, params={'thermalData': csv}, timeout=60)
        if response.status_code != 200:
            self.logger.error("Failed to render thermal image: HTTP {}".format(response.status_code))
            return None
        return response.content

    @staticmethod
    def payload_bytes(report: dict) -> bytes:
        """
        Convert the 'data' field of a get_ext_reports() item into raw bytes. The API serializes the payload
        as a list of signed byte values (-128..127); a base64 string is also accepted.

        :param report: one item from get_ext_reports()
        :return: the payload as bytes
        """
        data = report.get('data')
        if data is None:
            return b""
        if isinstance(data, str):
            return base64.b64decode(data)
        return bytes(int(b) & 0xFF for b in data)

    @staticmethod
    def _params(mac: int, start: int, end: int, limit: int, offset_data: bool) -> dict:
        return {
            'mac': mac,
            'start': int(start),
            'end': int(end),
            'limit': int(limit),
            'offsetData': 'true' if offset_data else 'false',
        }

    def _get_json(self, path: str, params: dict):
        response = authed_request(self.api_auth, "GET", path, params=params, timeout=120)
        if response.status_code != 200:
            self.logger.error("Failed to fetch {} for mac {}: HTTP {}".format(
                path, params.get('mac'), response.status_code))
            return None
        return response.json()
