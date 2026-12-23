"""Offline tests. Each HTTP response is synthetic and no test waits for backoff."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from unittest import TestCase, main
from unittest.mock import call, patch

import requests

from api_client import ApiClient, ApiClientError
from cli import main as run_cli

CITY = {
    "results": [
        {
            "name": "Pune",
            "admin1": "Maharashtra",
            "country": "India",
            "latitude": 18.52,
            "longitude": 73.85,
        }
    ]
}
FORECAST = {
    "timezone": "Asia/Kolkata",
    "current": {
        "time": "2026-12-23T12:00",
        "temperature_2m": 25.5,
        "relative_humidity_2m": 52,
        "wind_speed_10m": 9.1,
    },
    "daily": {
        "time": ["2026-12-23"],
        "temperature_2m_min": [17],
        "temperature_2m_max": [30],
        "precipitation_probability_max": [0],
    },
}


def response(data=None, status=200, retry_after=None):
    res = requests.Response()
    res.status_code = status
    res.encoding = "utf-8"
    res._content = json.dumps(data).encode("utf-8")
    if retry_after is not None:
        res.headers["Retry-After"] = retry_after
    return res


class TestClientBridge(TestCase):
    def setUp(self):
        self.client = ApiClient()
        self.get = self.enterContext(patch("api_client.requests.get"))
        self.sleep = self.enterContext(patch("api_client.time.sleep"))
        self.enterContext(patch.dict(os.environ, {"CLIENTBRIDGE_TIMEOUT": "10"}))

    def test_lookup_returns_only_clean_fields(self):
        self.get.return_value = response(CITY)
        self.assertEqual(
            self.client.find_city(" Pune "),
            {
                "name": "Pune",
                "region": "Maharashtra",
                "country": "India",
                "latitude": 18.52,
                "longitude": 73.85,
            },
        )
        self.get.assert_called_once_with(
            ApiClient.SEARCH, params={"name": "Pune", "count": 1}, timeout=10, allow_redirects=False
        )

    def test_forecast_preserves_zero_precipitation(self):
        self.get.return_value = response(FORECAST)
        result = self.client.get_forecast(18.52, 73.85, 1)
        self.assertEqual(
            result["daily"][0],
            {"date": "2026-12-23", "min_c": 17.0, "max_c": 30.0, "max_precip_pct": 0.0},
        )
        self.assertEqual(result["temperature_c"], 25.5)
        self.assertEqual(self.get.call_args.args[0], ApiClient.FORECAST)
        self.assertEqual(self.get.call_args.kwargs["params"]["timezone"], "auto")

    def test_bad_city_never_reaches_network(self):
        for city in ("", "   ", "x", "Pune\nMumbai", None):
            with self.subTest(city=city), self.assertRaises(ApiClientError):
                self.client.find_city(city)
        self.get.assert_not_called()

    def test_invalid_coordinates_and_day_count(self):
        for values in [(91, 0, 1), (0, 181, 3), (float("nan"), 0, 7), (0, 0, 8), (0, 0, True)]:
            with self.subTest(values=values), self.assertRaises(ApiClientError):
                self.client.get_forecast(*values)
        self.get.assert_not_called()

    def test_unknown_city_does_not_cache_a_failure(self):
        self.get.side_effect = [response({}), response(CITY)]
        with self.assertRaisesRegex(ApiClientError, "No city found"):
            self.client.find_city("Pune")
        self.assertEqual(self.client.find_city("Pune")["name"], "Pune")

    def test_timeouts_and_server_failures_retry_twice(self):
        self.get.side_effect = [requests.Timeout(), response(status=503), response(CITY)]
        self.assertEqual(self.client.find_city("Pune")["name"], "Pune")
        self.assertEqual(self.sleep.call_args_list, [call(0.5), call(1.0)])
        self.assertEqual(self.get.call_count, 3)

    def test_connection_error_has_a_bounded_number_of_attempts(self):
        self.get.side_effect = requests.ConnectionError("internal details")
        with self.assertRaisesRegex(ApiClientError, "3 attempts") as caught:
            self.client.find_city("Pune")
        self.assertNotIn("internal details", str(caught.exception))
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_non_retryable_http_error(self):
        self.get.return_value = response(status=400)
        with self.assertRaisesRegex(ApiClientError, "HTTP 400"):
            self.client.find_city("Pune")
        self.get.assert_called_once()
        self.sleep.assert_not_called()

    def test_rate_limit_respects_retry_after(self):
        self.get.side_effect = [response(status=429, retry_after="2"), response(CITY)]
        self.client.find_city("Pune")
        self.sleep.assert_called_once_with(2)

    def test_long_rate_limit_prompts_user_to_wait(self):
        self.get.return_value = response(status=429, retry_after="120")
        with self.assertRaisesRegex(ApiClientError, "120 seconds"):
            self.client.find_city("Pune")
        self.get.assert_called_once()
        self.sleep.assert_not_called()

    def test_invalid_json(self):
        res = response()
        res._content = b"<html>unavailable</html>"
        self.get.return_value = res
        with self.assertRaisesRegex(ApiClientError, "invalid JSON"):
            self.client.find_city("Pune")

    def test_invalid_200_response(self):
        for data in ([], {"error": True}, {"results": [None]}, {"results": [{"name": "Pune"}]}):
            self.get.return_value = response(data)
            with self.subTest(data=data), self.assertRaises(ApiClientError):
                self.client.find_city("Pune")

    def test_incomplete_forecast_and_bad_metric(self):
        for key, value in (
            ("time", []),
            ("temperature_2m_min", [None]),
            ("precipitation_probability_max", [121]),
        ):
            data = deepcopy(FORECAST)
            data["daily"][key] = value
            self.get.return_value = response(data)
            with self.subTest(key=key), self.assertRaisesRegex(ApiClientError, "invalid data"):
                self.client.get_forecast(18.52, 73.85, 1)

    def test_cache_expires_after_five_minutes(self):
        self.get.return_value = response(CITY)
        with patch("api_client.time.monotonic", return_value=10) as clock:
            first = self.client.find_city("Pune")
            first["name"] = "Modified"
            clock.return_value = 309
            self.assertEqual(self.client.find_city("Pune")["name"], "Pune")
            self.get.assert_called_once()
            clock.return_value = 310
            self.client.find_city("Pune")
            self.assertEqual(self.get.call_count, 2)

    def test_cache_is_separate_for_different_parameters(self):
        self.get.return_value = response(FORECAST)
        self.client.get_forecast(18.52, 73.85, 1)
        self.client.get_forecast(16.70, 74.23, 1)
        self.assertEqual(self.get.call_count, 2)

    def test_tls_failure_is_not_retried(self):
        self.get.side_effect = requests.exceptions.SSLError()
        with self.assertRaisesRegex(ApiClientError, "secure connection"):
            self.client.find_city("Pune")
        self.get.assert_called_once()

    def test_cli_human_output(self):
        self.get.side_effect = [response(CITY), response(FORECAST)]
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(run_cli(["Pune", "--days", "1"]), 0)
        self.assertIn("Pune, Maharashtra, India", stdout.getvalue())
        self.assertIn("25.5 °C", stdout.getvalue())
        self.assertEqual(self.get.call_count, 2)

    def test_cli_json_output(self):
        self.get.side_effect = [response(CITY), response(FORECAST)]
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(run_cli(["Pune", "--days", "1", "--json"]), 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["location"]["name"], "Pune")
        self.assertEqual(data["weather"]["daily"][0]["max_c"], 30)

    def test_cli_error_is_readable(self):
        self.get.return_value = response({})
        with redirect_stderr(io.StringIO()) as stderr, redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(run_cli(["NoSuchCityXYZ"]), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("ApiClientError", stderr.getvalue())
        self.assertIn("NoSuchCityXYZ", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        self.get.assert_called_once()

    def test_bad_timeout_does_not_start_requests(self):
        for value in ("nan", "zero", "-1", "1000"):
            with (
                self.subTest(timeout=value),
                patch.dict(os.environ, {"CLIENTBRIDGE_TIMEOUT": value}),
            ):
                with redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(run_cli(["Pune"]), 1)
                self.assertIn("CLIENTBRIDGE_TIMEOUT", stderr.getvalue())
        self.get.assert_not_called()


if __name__ == "__main__":
    main()
