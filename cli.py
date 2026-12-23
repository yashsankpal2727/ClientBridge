"""Run a local weather brief with two live Open-Meteo requests."""

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from api_client import ApiClient, ApiClientError


def color(text: str, code: str, stream) -> str:
    if not stream.isatty() or "NO_COLOR" in os.environ:
        return text
    if os.name == "nt" and "WT_SESSION" not in os.environ:
        return text
    return f"\033[{code}m{text}\033[0m"


def print_brief(place: dict, weather: dict) -> None:
    def heading(text):
        return color(text, "1;36", sys.stdout)

    location = ", ".join(filter(None, [place["name"], place["region"], place["country"]]))
    local_time = weather["local_time"].replace("T", "  ")
    print(heading("ClientBridge") + "  /  Weather brief")
    print(f"{location}   ({place['latitude']:.2f}, {place['longitude']:.2f})")
    print(f"{local_time}  {weather['timezone']}")
    print()
    print(heading("Current conditions"))
    print(
        f"{weather['temperature_c']:.1f} °C    Humidity {weather['humidity_pct']:.0f}%"
        f"    Wind {weather['wind_kmh']:.1f} km/h"
    )
    print()
    print(heading(f"{'Local date':<14}{'Low °C':>9}{'High °C':>11}{'Precip. %':>13}"))
    for row in weather["daily"]:
        day = date.fromisoformat(row["date"]).strftime("%a %d %b")
        print(f"{day:<14}{row['min_c']:>9.1f}{row['max_c']:>11.1f}{row['max_precip_pct']:>13.0f}")
    print()
    print("Weather by Open-Meteo  /  Locations by GeoNames")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Get current weather and a local forecast.")
    parser.add_argument("city", help='City name, e.g. "Kolhapur" or "Paris, France"')
    parser.add_argument(
        "--days", type=int, default=3, choices=range(1, 8), help="Days including today (default 3)"
    )
    parser.add_argument("--json", action="store_true", help="Print the result as JSON")
    args = parser.parse_args(argv)
    try:
        load_dotenv(Path(__file__).with_name(".env"))
        try:
            timeout = float(os.getenv("CLIENTBRIDGE_TIMEOUT", "10"))
        except ValueError:
            raise ApiClientError("Set CLIENTBRIDGE_TIMEOUT to a number of seconds.") from None

        client = ApiClient(timeout=timeout)
        place = client.find_city(args.city)
        weather = client.get_forecast(place["latitude"], place["longitude"], args.days)
        if args.json:
            print(json.dumps({"location": place, "weather": weather}, indent=2))
        else:
            print_brief(place, weather)
        return 0
    except ApiClientError as exc:
        print(color("ApiClientError", "1;33", sys.stderr), file=sys.stderr)
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    # On Windows, redirected output can otherwise fail on accented city names.
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
