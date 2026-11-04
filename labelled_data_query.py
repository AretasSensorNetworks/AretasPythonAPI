import logging
from typing import Optional

from auth import APIAuth
from rest_helper import authed_request
import requests
from requests import PreparedRequest
import json


class LabelledDataQuery:
    """
    This is a class for interacting with the labelled data service in the Aretas API
    """
    def __init__(self, api_auth: APIAuth):
        self.api_auth = api_auth
        self.logger = logging.getLogger(__name__)

    def get_labelled_data(self, classifier_id: str,
                          restrict_types: bool = True,
                          down_sample: bool = False,
                          threshold: int = 300,
                          moving_average: bool = False,
                          window_size: int = 10,
                          moving_average_type: int = 0,
                          iq_range: float = -1.0,
                          interpolate_data: bool = False,
                          interpolate_timestep: int = 30000,
                          interpolate_type: int = 0,
                          record_limit: int = 100000000,
                          max_time_align_diff: int = 100000,
                          ):
        """
        Get the column ordered labelled data from the API for this classifier id.
         :param classifier_id - classifierId the classifier ID (UUID from the BO Object)
         :param restrict_types - restrictTypes whether to restrict the returned data to the types specified in the classifier definition
         :param down_sample - downsample - whether to downsample the data
         :param threshold - threshold - the threshold for downsampling (essentially the number of records to downsample to)
         :param moving_average - movingAverage - whether to enable moving average
         :param window_size - windowSize - the moving average window size
         :param moving_average_type - movingAverageType - the type of moving average (see API docs)
         :param iq_range - iqRange - the interquartile range for interquartile filtering. -1 disables (API default)
         :param interpolate_data - interpolateData - whether to interpolate the data
         :param interpolate_timestep - interpolateTimestep - the interpolation timestep
         :param interpolate_type - interpolateType - the interpolation type (0 = Akima, 1 = Linear, etc)
         :param record_limit - recordLimit - specify the record limit for the query (API defaults are very large)
         :param max_time_align_diff - maxTimeAlignDiff - this is an important setting for column ordered results, since
         the API does not receive packets from the same MAC at the exact same millisecond timestamp, the various types
         have different timestamps - in fact, some columns (sensor types) might miss an interval. Columns are therefore
         always "full and aligned", meaning all the timestamps from each value in the column must be within
         max_time_align_diff in this way, we do not return columns with NaN or empty values. If you find a columns is
          missing too many values, you can simply interpolate first.
        :return:
        """

        headers = {"Authorization": "Bearer " + self.api_auth.get_token()}
        base_url = self.api_auth.api_config.get_api_url() + "labelleddata/exportjson"

        params = {
            'classifierId': classifier_id,
            'restrictTypes': restrict_types,
            'maxTimeAlignDiff': max_time_align_diff,
            'recordLimit': record_limit,
        }

        if down_sample:
            params['downsample'] = down_sample
            params['threshold'] = threshold

        if moving_average:
            params['movingAverage'] = moving_average
            params['windowSize'] = window_size
            params['movingAverageType'] = moving_average_type

        if iq_range > 0:
            params['iqRange'] = iq_range

        if interpolate_data:
            params['interpolateData'] = interpolate_data
            params['interpolateTimestep'] = interpolate_timestep
            params['interpolateType'] = interpolate_type

        req = PreparedRequest()
        req.prepare_url(base_url, params)
        # print(req.url)

        response = requests.get(req.url, headers=headers)

        if response.status_code == 200:
            response_content = json.loads(response.content.decode())
            return response_content
        else:
            self.logger.warning("Bad response code: " + str(response.status_code))
            return None

    @staticmethod
    def _pipeline_params(classifier_id: str, restrict_types: bool, down_sample: bool, threshold: int,
                         moving_average: bool, window_size: int, moving_average_type: int, iq_range: float,
                         interpolate_data: bool, interpolate_timestep: int, interpolate_type: int,
                         record_limit: int) -> dict:
        """Wire params shared by the labelled-data export endpoints"""
        return {
            'classifierId': classifier_id,
            'restrictTypes': restrict_types,
            'downsample': down_sample,
            'threshold': threshold,
            'movingAverage': moving_average,
            'windowSize': window_size,
            'movingAverageType': moving_average_type,
            'iqRange': iq_range,
            'interpolateData': interpolate_data,
            'interpolateTimestep': interpolate_timestep,
            'interpolateType': interpolate_type,
            'recordLimit': record_limit,
        }

    def export_csv(self, classifier_id: str,
                   restrict_types: bool = False,
                   down_sample: bool = False,
                   threshold: int = 100,
                   moving_average: bool = False,
                   window_size: int = 1,
                   moving_average_type: int = 0,
                   iq_range: float = -1.0,
                   interpolate_data: bool = False,
                   interpolate_timestep: int = 30000,
                   interpolate_type: int = 0,
                   record_limit: int = 2000000,
                   column_ordered: bool = False,
                   max_time_align_diff: int = 100000,
                   ) -> Optional[bytes]:
        """
        Export the sensor data behind every labelled record of a classifier as a ZIP of CSV files --
        one CSV per (record, device), named "<mac>-<start>-<end>-rowordered.csv" (or "-columnordered.csv").
         :param classifier_id - classifierId - id of a data classifier in your account
         :param restrict_types - restrictTypes - only export the sensor types listed in the classifier definition
         :param down_sample - downsample - whether to downsample the data
         :param threshold - threshold - the number of points to downsample to
         :param moving_average - movingAverage - whether to apply a moving average
         :param window_size - windowSize - the moving average window size
         :param moving_average_type - movingAverageType - the type of moving average
         :param iq_range - iqRange - interquartile-range outlier filter, -1 disables
         :param interpolate_data - interpolateData - whether to interpolate the data
         :param interpolate_timestep - interpolateTimestep - the interpolation timestep (ms)
         :param interpolate_type - interpolateType - the interpolation type (0 = Akima, 1 = Linear, etc)
         :param record_limit - recordLimit - maximum number of labelled records to export
         :param column_ordered - columnOrdered - one column per sensor type instead of one row per reading
         :param max_time_align_diff - maxTimeAlignDiff - column-ordered only: max ms between readings merged
          into one row (see get_labelled_data())
        :return: the ZIP file as bytes, or None if the request fails
        """
        params = self._pipeline_params(classifier_id, restrict_types, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, iq_range, interpolate_data,
                                       interpolate_timestep, interpolate_type, record_limit)
        params['columnOrdered'] = column_ordered
        params['maxTimeAlignDiff'] = max_time_align_diff

        response = authed_request(self.api_auth, "GET", "labelleddata/exportcsv", params=params, timeout=600)
        if response.status_code != 200:
            self.logger.error("Failed to export labelled data CSV: HTTP {}".format(response.status_code))
            return None
        return response.content

    def export_images(self, classifier_id: str,
                      restrict_types: bool = False,
                      down_sample: bool = False,
                      threshold: int = 100,
                      moving_average: bool = False,
                      window_size: int = 1,
                      moving_average_type: int = 0,
                      iq_range: float = -1.0,
                      interpolate_data: bool = False,
                      interpolate_timestep: int = 30000,
                      interpolate_type: int = 0,
                      record_limit: int = 2000000,
                      field_type: int = 0,
                      field_image_scale: float = 1.0,
                      stacking_orientation: int = 0,
                      rotate90: bool = False,
                      palette_type: int = 0,
                      ) -> Optional[bytes]:
        """
        Export every labelled record of a classifier as angular-field encoded images (for ML training) --
        a ZIP of JPEGs, one per (record, device), named "<mac>-<start>-<end>.jpg". When a record covers several
        sensor types, their images are stacked into one.
         :param classifier_id - classifierId - id of a data classifier in your account
         :param restrict_types ... record_limit - same data pipeline options as export_csv()
         :param field_type - fieldType - 0 = GASF, 1 = GADF, 2 = PASF, 3 = PADF
         :param field_image_scale - fieldImageScale - image scale factor
         :param stacking_orientation - stackingOrientation - how per-type images are stacked when there are several
         :param rotate90 - rotate90 - rotate each image 90 degrees
         :param palette_type - paletteType - color palette index
        :return: the ZIP file as bytes, or None if the request fails
        """
        params = self._pipeline_params(classifier_id, restrict_types, down_sample, threshold, moving_average,
                                       window_size, moving_average_type, iq_range, interpolate_data,
                                       interpolate_timestep, interpolate_type, record_limit)
        params.update({
            'fieldType': field_type,
            'fieldImageScale': field_image_scale,
            'stackingOrientation': stacking_orientation,
            'rotate90': rotate90,
            'paletteType': palette_type,
        })

        response = authed_request(self.api_auth, "GET", "labelleddata/exportimages", params=params, timeout=600)
        if response.status_code != 200:
            self.logger.error("Failed to export labelled data images: HTTP {}".format(response.status_code))
            return None
        return response.content

    @staticmethod
    def reshape_dataset(dataset: dict, can_cols: list):
        """
        We are building a list of rows for pandas, numpy, etc. however, we need to account for missing values
        As such, we should either discard the datum or let pandas/numpy fill it in for us
        the canonical definition of 'what columns belong in the rows' should be defined beforehand
        """
        count = 0
        data = []
        for datum in dataset:
            row = []
            timestamp = datum['key']
            row.append(int(timestamp))
            for sensor_type in can_cols:
                data_dict_keyset = [int(i) for i in datum['value'].keys()]
                if sensor_type in data_dict_keyset:
                    data_value = float(datum['value'][str(sensor_type)])
                else:
                    data_value = float("NaN")

                count += 1
                row.append(data_value)

            data.append(row)

        return data

    @staticmethod
    def get_columns(dataset: dict) -> list:
        """
        get the distinct columns from the dataset to use for indexing
        (these columns will be passed to reshape_dataset)
        """
        cols = set[int]()
        for datum in dataset:
            dict_data = datum['value']
            sensor_types = [int(i) for i in dict_data.keys()]
            for k in sensor_types:
                cols.add(k)

        return sorted(cols)

