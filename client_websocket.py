from auth import APIAuth
from urllib.parse import urlsplit
import json
import time
import websocket
import collections
import threading
import logging


class SensorDataWebsocket:
    """
    Stream live readings for devices at one of your locations over the sensor-data WebSocket.

    Pass one of your account's site location ids and the MACs of devices at that location
    (both straight from the client location view); readings for anything else are not sent.
    """
    def __init__(self, api_auth: APIAuth,
                 target_location_id: str,
                 target_macs: list,
                 message_callback,
                 ws_trace_enable=False):
        """
        :param api_auth: APIAuth instance
        :param target_location_id: id of a site location in your account
        :param target_macs: MACs of devices at that location
        :param message_callback: called with each reading dict
        :param ws_trace_enable: verbose websocket-client tracing. The connection URL carries your
            API token, so don't enable this where logs are shared.
        """

        self.api_auth = api_auth
        self.ws_thread = None
        self.ws_ping_thread = None
        self.ws = None
        self.message_callback = message_callback
        self._target_location_id = target_location_id
        self._target_macs = target_macs
        self.logger = logging.getLogger(__name__)
        self._ws_trace_enable = ws_trace_enable

        self._ws_ping_thread_run = False;

    def ws_run(self, *args):
        # run it async so we don't block other processing
        self.ws.run_forever()
        self.logger.info("ws_run forever thread terminating")

    def ws_run_ping(self):
        # in order to keep the web socket from closing, we need to ping it
        while True:
            if not self._ws_ping_thread_run:
                return
            time.sleep(10)
            self.ws.send("PING")

        self.logger.info("ws_run_ping terminating")

    def start(self):
        # url = self.api_auth.api_config.get_api_url() + "sensordata/byrange"
        # open the websocket and watch for messages
        websocket.enableTrace(self._ws_trace_enable)
        self._ws_ping_thread_run = True
        self.ws = websocket.WebSocketApp(
            self.socket_url() + self.api_auth.get_token(),
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close
        )
        self.ws.on_open = self.on_open
        x = threading.Thread(target=self.ws_run, args=())
        x.start()
        self.ws_thread = x

    def socket_url(self) -> str:
        """
        The sensor-data socket's base URL, derived from the configured API_URL: same host,
        wss:// for an https API (http → ws:// for a local development server).
        """
        api = urlsplit(self.api_auth.api_config.get_api_url())
        scheme = "ws" if api.scheme == "http" else "wss"
        return "{}://{}/sensordataevents/".format(scheme, api.netloc)

    def on_open(self, ws):
        """the aretas sensordataevents websocket-connection-example requires the first message
            to be the location entity ID and the list of
            entity (device) IDs you want to monitor
            end the request for the location ID and associated entity addresses"""

        mac_str = ",".join([str(i) for i in self._target_macs])
        req_str = "{0},{1}".format(self._target_location_id, mac_str)
        self.ws.send(req_str)

        x = threading.Thread(target=self.ws_run_ping, args=())
        x.start()
        # in case we need to access the thread
        self.ws_ping_thread = x

    def on_error(self, ws, error):
        self.logger.error("WS Error: {}".format(error))

    def on_close(self, ws, close_status_code, close_msg):
        self.logger.info("Web socket closed")

    def on_message(self, ws, message):
        # print(message)
        data = json.loads(message)
        # print(type(data))
        # check if it is an array, list, etc.
        if isinstance(data, collections.abc.Sequence):
            for datum in data:
                if 'type' in datum:
                    if self._ws_trace_enable:
                        self.logger.info("Received sensor data message:")
                    self.message_callback(datum)

    def stop(self):
        self._ws_ping_thread_run = False
        self.ws_ping_thread.join()
        self.ws.close()


