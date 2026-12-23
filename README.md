# ClientBridge | Weather brief

A travel coordinator can enter a destination and see the local temperature, humidity, wind and forecast in one command. The Python client first looks up the city, then requests weather for those coordinates. This is the Week 1 API integration for SkillMe’s Forward Deployed Engineer track.

## Run it

Use **Python 3.11 or newer** and an internet connection. Open a terminal in the folder containing `cli.py`. The public Open-Meteo endpoints used for this educational project require **no account or API key**.

### Windows PowerShell

```powershell
py -3 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
python --version
python -m pip install -r requirements.txt
python cli.py Kolhapur
```

Python 3.11 or newer is required. If `python --version` shows Python 3.10 or older, install a newer Python version and create the virtual environment again with that version, for example `py -3.13 -m venv .venv`.

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python cli.py Kolhapur
```

The examples below use `python` from the virtual environment. In PowerShell, use `.\.venv\Scripts\python.exe` in its place or first run `.\.venv\Scripts\Activate.ps1`.

## Try these checks

| Command | Expected result |
| --- | --- |
| `python cli.py Kolhapur` | Current conditions and three local dates, starting today |
| `python cli.py "New Delhi" --days 5` | Five daily rows. The tool accepts 1 to 7 days. |
| `python cli.py Pune --days 2 --json` | JSON with a location and two days of weather |
| `python cli.py NoSuchCityXYZ` | A readable `ApiClientError` on stderr and exit code 1 |
| `python -m unittest -v` | Run all tests offline with simulated HTTP responses |

Check the returned region and country. The client uses the top match. For ambiguous names, try `"Paris, France"`. The timestamp is the model’s local time for the selected city. Temperatures are in °C, wind is in km/h and the precipitation column shows the highest hourly probability for that day. Values change as forecasts update.

## Use the client in Python

```python
from api_client import ApiClient, ApiClientError

client = ApiClient()
try:
    place = client.find_city("Pune")
    weather = client.get_forecast(place["latitude"], place["longitude"], days=2)
    print(place["name"], weather["temperature_c"], weather["daily"][0])
except ApiClientError as error:
    print(error)
```

Both methods return Python dictionaries. The first calls [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api) at `/v1/search`. The second calls the [Weather Forecast API](https://open-meteo.com/en/docs) at `/v1/forecast`. Each daily record has `date`, `min_c`, `max_c` and `max_precip_pct` fields.

## Settings and failure handling

- To change the timeout, copy `.env.example` to `.env` beside `cli.py`. Set `CLIENTBRIDGE_TIMEOUT` to 0.1–60 seconds. The default is 10 seconds per connection or read. An existing environment variable takes priority. Keep `.env` out of Git.
- Timeouts, connection errors, HTTP 408, 429 and 5xx get up to two retries. Delays start at 0.5 and 1 second. A longer `Retry-After` is honoured up to five seconds. For longer waits the CLI reports when to try again.
- Invalid JSON, missing measurements and other non-200 responses produce `ApiClientError`. The CLI exits with 0 on success, 1 on a client error and 2 on invalid command syntax.
- A client instance caches successful results for five minutes by endpoint and request parameters. Reusing that instance saves calls. Each new CLI process starts with an empty cache.

## Data credits and usage

Weather data by [Open-Meteo](https://open-meteo.com/), location data by [GeoNames](https://www.geonames.org/) via Open-Meteo. Data is selected, renamed and rounded for display under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

This demo uses the non-commercial service. The published limits are 600 calls per minute, 5,000 per hour and 10,000 per day. A normal uncached run makes two requests. Review the [terms](https://open-meteo.com/en/terms) and [plans](https://open-meteo.com/en/pricing) before commercial use. Customer plans issue a key and use a separate endpoint. This demo uses only the public endpoints.
