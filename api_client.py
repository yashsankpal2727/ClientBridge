"""Small Open-Meteo client for a travel desk's weather brief."""

import math
import time
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime

import requests


class ApiClientError(Exception):
    """An error that can safely be displayed to the person using the client."""


def _number(value, low=-math.inf, high=math.inf) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("Expected a number within range")
    return float(value)


def _text(value) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("Expected a non-empty string")
    return value.strip()


def _retry_after(header: str | None) -> float:
    """Support both delay seconds and HTTP dates in Retry-After."""
    if not header:
        return 0
    try:
        if header.isdecimal():
            return int(header)
        target = parsedate_to_datetime(header)
        return max(0, (target - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 0


class ApiClient:
    SEARCH = "https://geocoding-api.open-meteo.com/v1/search"
    FORECAST = "https://api.open-meteo.com/v1/forecast"
    RETRY_DELAYS = (0.5, 1.0)
    CACHE_SECONDS = 300

    def __init__(self, timeout: float = 10):
        try:
            self.timeout = _number(timeout, 0.1, 60)
        except (ValueError, OverflowError):
            raise ApiClientError("Set CLIENTBRIDGE_TIMEOUT between 0.1 and 60 seconds.") from None
        self._cache = {}

    def find_city(self, city: str) -> dict:
        """Return the best matching location, including its coordinates."""
        if not isinstance(city, str) or not city.strip().isprintable() or len(city.strip()) < 2:
            raise ApiClientError("Enter a city name with at least two characters.")
        city = city.strip()

        def parse(data):
            results = data.get("results", [])
            if not isinstance(results, list):
                raise TypeError
            if not results:
                raise ApiClientError(f'No city found for "{city}". Check the spelling.')
            place = results[0]
            return {
                "name": _text(place["name"]),
                "region": _text(place["admin1"]) if place.get("admin1") else "",
                "country": _text(place["country"]) if place.get("country") else "",
                "latitude": _number(place["latitude"], -90, 90),
                "longitude": _number(place["longitude"], -180, 180),
            }

        return self._get(self.SEARCH, {"name": city, "count": 1}, parse)

    def get_forecast(self, latitude: float, longitude: float, days: int = 3) -> dict:
        """Return current conditions and daily forecasts in the city's local time."""
        if type(days) is not int or not 1 <= days <= 7:
            raise ApiClientError("Choose a forecast length from 1 to 7 days.")
        try:
            lat = _number(latitude, -90, 90)
            lon = _number(longitude, -180, 180)
        except (ValueError, OverflowError):
            raise ApiClientError("Check the latitude and longitude.") from None

        params = {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m",
            "daily": "temperature_2m_min,temperature_2m_max,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": days,
        }

        def parse(data):
            current, daily = data["current"], data["daily"]
            fields = ["time", *params["daily"].split(",")]
            if any(not isinstance(daily[k], list) or len(daily[k]) != days for k in fields):
                raise ValueError
            rows = []
            for i in range(days):
                low = _number(daily["temperature_2m_min"][i])
                rows.append(
                    {
                        "date": date.fromisoformat(daily["time"][i]).isoformat(),
                        "min_c": low,
                        "max_c": _number(daily["temperature_2m_max"][i], low),
                        "max_precip_pct": _number(
                            daily["precipitation_probability_max"][i], 0, 100
                        ),
                    }
                )
            return {
                "timezone": _text(data["timezone"]),
                "local_time": datetime.fromisoformat(current["time"]).isoformat(timespec="minutes"),
                "temperature_c": _number(current["temperature_2m"]),
                "humidity_pct": _number(current["relative_humidity_2m"], 0, 100),
                "wind_kmh": _number(current["wind_speed_10m"], 0),
                "daily": rows,
            }

        return self._get(self.FORECAST, params, parse)

    def _get(self, url: str, params: dict, parse: Callable[[dict], dict]) -> dict:
        key = (url, tuple(sorted(params.items())))
        now = time.monotonic()
        for old_key, (expiry, _) in list(self._cache.items()):
            if expiry <= now:
                del self._cache[old_key]
        if key in self._cache:
            return deepcopy(self._cache[key][1])

        response = self._request(url, params)
        try:
            data = response.json()
        except ValueError:
            raise ApiClientError("Open-Meteo returned invalid JSON. Try again later.") from None
        if not isinstance(data, dict) or data.get("error"):
            raise ApiClientError("Open-Meteo returned an unexpected response.")
        try:
            result = parse(data)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError):
            raise ApiClientError(
                "Open-Meteo returned incomplete or invalid data. Try again later."
            ) from None

        # Cache only validated data. A caller can safely edit its own copy.
        self._cache[key] = (time.monotonic() + self.CACHE_SECONDS, deepcopy(result))
        return result

    def _request(self, url: str, params: dict) -> requests.Response:
        for attempt in range(len(self.RETRY_DELAYS) + 1):
            wait = 0
            try:
                response = requests.get(
                    url, params=params, timeout=self.timeout, allow_redirects=False
                )
            except requests.exceptions.SSLError:
                raise ApiClientError(
                    "Could not verify the secure connection to Open-Meteo."
                ) from None
            except requests.Timeout:
                message = "The weather service timed out"
            except requests.ConnectionError:
                message = "Could not reach Open-Meteo"
            except requests.RequestException:
                raise ApiClientError("The weather request failed. Check your connection.") from None
            else:
                status = response.status_code
                if status == 200:
                    return response
                if status == 429:
                    message = "Open-Meteo rate limit reached (HTTP 429)"
                elif status == 408 or 500 <= status <= 599:
                    message = f"Open-Meteo is temporarily unavailable (HTTP {status})"
                else:
                    raise ApiClientError(
                        f"Open-Meteo rejected the request (HTTP {status}). Check the input."
                    )
                wait = _retry_after(response.headers.get("Retry-After"))
                if wait > 5:
                    raise ApiClientError(f"{message}. Try again in {math.ceil(wait)} seconds.")

            if attempt == len(self.RETRY_DELAYS):
                raise ApiClientError(f"{message} after {attempt + 1} attempts. Try again later.")
            time.sleep(max(wait, self.RETRY_DELAYS[attempt]))
