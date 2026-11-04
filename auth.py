import logging
import requests
from api_config import APIConfig


class APIAuth:
    def __init__(self, config_obj: APIConfig, token: str = None):
        """
        Initialize the APIAuth object.

        :param config_obj: An instance of APIConfig containing API configuration.
        :param token: Optional; an existing API token to use. If provided, the class will not attempt to refresh the token.
        """
        self.API_TOKEN = token
        self.api_config = config_obj
        self.logger = logging.getLogger(__name__)
        self._token_provided = token is not None

    def test_token(self) -> bool:
        """
        Test if the current API token is valid.

        :return: True if the token is valid, False otherwise.
        """
        if self.API_TOKEN is None:
            return False
        api_response = requests.get(
            self.api_config.get_api_url() + "greetings/isloggedin",
            headers={"Authorization": "Bearer " + self.API_TOKEN},
            timeout=30
        )

        if api_response.status_code in (401, 403):
            return False
        else:
            return True

    def refresh_token(self) -> str | None:
        """
        Refresh the access token by authenticating with the API using username and password.

        :return: The new API token as a string if successful, None otherwise.
        """
        # credentials travel in a POST body, never in the URL (URLs end up in access logs)
        api_response = requests.post(
            self.api_config.get_api_url() + "authentication/j",
            json={"username": self.api_config.get_api_username(),
                  "password": self.api_config.get_api_password()},
            timeout=30
        )

        if api_response.status_code != 200:
            self.logger.error("Could not get an access token from the API. Response code was: {}"
                              .format(api_response.status_code))
            return None

        self.API_TOKEN = api_response.content.decode().strip()
        return self.API_TOKEN

    def logout(self) -> bool:
        """
        Revoke the current API token on the server. A later call that needs a token will log in again
        (unless the token was supplied at construction, in which case there is nothing to fall back on).

        :return: True if the server acknowledged the logout
        """
        if self.API_TOKEN is None:
            return False

        api_response = requests.post(
            self.api_config.get_api_url() + "authentication/logout",
            # the server reads the body as the raw token string — send it unquoted
            headers={"Authorization": "Bearer " + self.API_TOKEN, "Content-Type": "text/plain"},
            data=self.API_TOKEN,
            timeout=30
        )

        if api_response.status_code != 200:
            self.logger.error("Logout failed: HTTP {}".format(api_response.status_code))
            return False

        self.API_TOKEN = None
        return True

    def auth_status(self) -> dict | None:
        """
        Ask the server whether the current token is accepted, and for which login.
        Unlike refresh_token(), this never logs in on its own — it reports on the token as it is.

        :return: {'booleanResponse': True, 'message': '<your username>'} when the token is valid,
                 None when there is no token, it was rejected (401/403), or the request failed
        """
        if self.API_TOKEN is None:
            return None

        api_response = requests.get(
            self.api_config.get_api_url() + "authentication/authstatus",
            headers={"Authorization": "Bearer " + self.API_TOKEN},
            timeout=30
        )

        if api_response.status_code != 200:
            if api_response.status_code not in (401, 403):
                self.logger.error("Auth status check failed: HTTP {}".format(api_response.status_code))
            return None

        return api_response.json()

    def get_token(self, refresh_if_expired=False) -> str | None:
        """
        Get the access token for the API.

        If a token was provided during initialization, this method will return that token and will not attempt
        to refresh it.

        :param refresh_if_expired: Boolean indicating whether to check if the token has expired (makes an extra API call).
        :return: The API token as a string.
        """
        if self._token_provided:
            if self.API_TOKEN is None:
                self.logger.error("No API token available.")
                return None
            return self.API_TOKEN

        if refresh_if_expired and not self.test_token():
            return self.refresh_token()

        if self.API_TOKEN is None:
            # Try to get a new token
            return self.refresh_token()
        else:
            return self.API_TOKEN
