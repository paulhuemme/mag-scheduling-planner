import csv
import json
import math
import socket
import time
from datetime import datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


AWC_API_BASE = 'https://aviationweather.gov/api/data'
OPEN_METEO_API_BASE = 'https://api.open-meteo.com/v1/forecast'
FAA_NOTAM_SEARCH_BASE = 'https://notams.aim.faa.gov/notamSearch/nsapp.html'
OURAIRPORTS_AIRPORTS_URL = 'https://davidmegginson.github.io/ourairports-data/airports.csv'
OURAIRPORTS_RUNWAYS_URL = 'https://davidmegginson.github.io/ourairports-data/runways.csv'
IWAKUNI_LATITUDE = '34.144'
IWAKUNI_LONGITUDE = '132.236'
SATELLITE_EMBED_URL = (
    'https://embed.windy.com/embed2.html?'
    f'lat={IWAKUNI_LATITUDE}&lon={IWAKUNI_LONGITUDE}&detailLat={IWAKUNI_LATITUDE}'
    f'&detailLon={IWAKUNI_LONGITUDE}&zoom=7&level=surface&overlay=satellite'
    '&product=satellite&menu=&message=true&marker=true&calendar=now&pressure='
    '&type=map&location=coordinates&detail=&metricWind=kt&metricTemp=%C2%B0C'
)
WEATHER_MAP_EMBED_URL = (
    'https://embed.windy.com/embed2.html?'
    f'lat={IWAKUNI_LATITUDE}&lon={IWAKUNI_LONGITUDE}&detailLat={IWAKUNI_LATITUDE}'
    f'&detailLon={IWAKUNI_LONGITUDE}&zoom=8&level=surface&overlay=radar'
    '&product=radar&menu=true&message=true&marker=true&calendar=now&pressure='
    '&type=map&location=coordinates&detail=&metricWind=kt&metricTemp=%C2%B0C'
)
RADAR_EMBED_URL = (
    'https://embed.windy.com/embed2.html?'
    f'lat={IWAKUNI_LATITUDE}&lon={IWAKUNI_LONGITUDE}&detailLat={IWAKUNI_LATITUDE}'
    f'&detailLon={IWAKUNI_LONGITUDE}&zoom=8&level=surface&overlay=radar'
    '&product=radar&menu=&message=true&marker=true&calendar=now&pressure='
    '&type=map&location=coordinates&detail=&metricWind=kt&metricTemp=%C2%B0C'
)
SATELLITE_SOURCE_URL = 'https://www.data.jma.go.jp/mscweb/data/himawari/'
RADAR_SOURCE_URL = 'https://www.jma.go.jp/bosai/nowc/#lat:34.144/lon:132.236/zoom:8/colordepth:normal/elements:hrpns&slmcs'
JST = ZoneInfo('Asia/Tokyo')
AIRFIELD_DATA_CACHE_SECONDS = 60 * 60 * 24
AIRFIELD_DATA_CACHE = {
    'loaded_at': 0,
    'airports': {},
    'runways': {},
}

def normalize_airport(value):
    airport = (value or '').strip().upper()
    if not airport.isalnum() or len(airport) not in (3, 4):
        return ''
    return airport


def normalize_airports(value):
    raw_airports = (value or '').replace(',', ' ').split()
    airports = []

    for raw_airport in raw_airports:
        airport = normalize_airport(raw_airport)
        if airport and airport not in airports:
            airports.append(airport)

    return airports


def fetch_csv_rows(url):
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation briefing'},
    )

    with urlopen(request, timeout=10) as response:
        text = response.read().decode('utf-8')

    return list(csv.DictReader(text.splitlines()))


def load_airfield_data():
    now = time.time()

    if (
        AIRFIELD_DATA_CACHE['airports']
        and now - AIRFIELD_DATA_CACHE['loaded_at'] < AIRFIELD_DATA_CACHE_SECONDS
    ):
        return AIRFIELD_DATA_CACHE['airports'], AIRFIELD_DATA_CACHE['runways']

    airports = {}
    runways = {}

    for row in fetch_csv_rows(OURAIRPORTS_AIRPORTS_URL):
        ident = (row.get('ident') or '').upper()
        if ident:
            airports[ident] = row

    for row in fetch_csv_rows(OURAIRPORTS_RUNWAYS_URL):
        airport_ident = (row.get('airport_ident') or '').upper()
        if not airport_ident:
            continue

        airport_runways = runways.setdefault(airport_ident, [])

        for ident_key, heading_key in (
            ('le_ident', 'le_heading_degT'),
            ('he_ident', 'he_heading_degT'),
        ):
            runway_name = row.get(ident_key)
            heading = row.get(heading_key)
            if not runway_name or not heading:
                continue

            try:
                airport_runways.append({
                    'name': runway_name,
                    'heading': float(heading),
                })
            except ValueError:
                continue

    AIRFIELD_DATA_CACHE.update({
        'loaded_at': now,
        'airports': airports,
        'runways': runways,
    })

    return airports, runways


def get_airfield_record(airport):
    try:
        airports, runways = load_airfield_data()
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, csv.Error):
        return None, []

    return airports.get(airport), runways.get(airport, [])


def fetch_awc_json(product, airports):
    query = urlencode({
        'ids': ','.join(airports),
        'format': 'json',
    })
    url = f'{AWC_API_BASE}/{product}?{query}'
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation briefing'},
    )

    try:
        with urlopen(request, timeout=3) as response:
            return json.loads(response.read().decode('utf-8')), None
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        return [], str(exc)


def fetch_station_info(airport):
    query = urlencode({
        'ids': airport,
        'format': 'json',
    })
    url = f'{AWC_API_BASE}/stationinfo?{query}'
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation briefing'},
    )

    try:
        with urlopen(request, timeout=3) as response:
            stations = json.loads(response.read().decode('utf-8'))
            return stations[0] if stations else None, None
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def get_station_coordinates(station):
    if not station:
        return None, None

    latitude = station.get('lat') or station.get('latitude')
    longitude = station.get('lon') or station.get('longitude')

    try:
        return float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None, None


def get_airfield_coordinates(airfield_record, station):
    if airfield_record:
        latitude = airfield_record.get('latitude_deg')
        longitude = airfield_record.get('longitude_deg')

        try:
            return float(latitude), float(longitude), 'OurAirports'
        except (TypeError, ValueError):
            pass

    latitude, longitude = get_station_coordinates(station)
    return latitude, longitude, 'Aviation Weather station metadata'


def get_station_elevation_ft(station):
    if not station:
        return None

    elevation = (
        station.get('elev')
        or station.get('elevation')
        or station.get('elevM')
    )

    try:
        elevation_value = float(elevation)
    except (TypeError, ValueError):
        return None

    if station.get('elevM') is not None and station.get('elev') is None:
        return elevation_value * 3.28084

    return elevation_value


def get_airfield_elevation_ft(airfield_record, station):
    if airfield_record:
        elevation = airfield_record.get('elevation_ft')

        try:
            return float(elevation), 'OurAirports'
        except (TypeError, ValueError):
            pass

    return get_station_elevation_ft(station), 'Aviation Weather station metadata'


def fetch_daily_hourly_weather(latitude, longitude):
    query = urlencode({
        'latitude': latitude,
        'longitude': longitude,
        'hourly': 'temperature_2m,pressure_msl',
        'temperature_unit': 'celsius',
        'timezone': 'Asia/Tokyo',
        'forecast_days': 1,
    })
    url = f'{OPEN_METEO_API_BASE}?{query}'
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation briefing'},
    )

    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode('utf-8')), None
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def fetch_hourly_forecast(latitude, longitude, forecast_date):
    query = urlencode({
        'latitude': latitude,
        'longitude': longitude,
        'hourly': 'temperature_2m,precipitation_probability,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m',
        'temperature_unit': 'celsius',
        'wind_speed_unit': 'kn',
        'timezone': 'Asia/Tokyo',
        'start_date': forecast_date.isoformat(),
        'end_date': forecast_date.isoformat(),
    })
    url = f'{OPEN_METEO_API_BASE}?{query}'
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation scheduling'},
    )

    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode('utf-8')), None
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


def fetch_takeoff_wind_forecast(latitude, longitude, takeoff_time):
    query = urlencode({
        'latitude': latitude,
        'longitude': longitude,
        'hourly': 'wind_speed_10m,wind_direction_10m',
        'wind_speed_unit': 'kn',
        'timezone': 'Asia/Tokyo',
        'forecast_days': 7,
    })
    url = f'{OPEN_METEO_API_BASE}?{query}'
    request = Request(
        url,
        headers={'User-Agent': 'TheBatCave/1.0 aviation briefing'},
    )

    try:
        with urlopen(request, timeout=5) as response:
            weather = json.loads(response.read().decode('utf-8'))
    except (HTTPError, URLError, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)

    hourly = weather.get('hourly') or {}
    times = hourly.get('time') or []
    speeds = hourly.get('wind_speed_10m') or []
    directions = hourly.get('wind_direction_10m') or []
    candidates = []

    for time_text, speed, direction in zip(times, speeds, directions):
        if speed is None or direction is None:
            continue

        try:
            forecast_time = datetime.fromisoformat(time_text).replace(tzinfo=JST)
        except ValueError:
            continue

        minutes_from_takeoff = abs((forecast_time - takeoff_time).total_seconds()) / 60
        candidates.append({
            'time': forecast_time,
            'speed': float(speed),
            'direction': float(direction),
            'minutes_from_takeoff': minutes_from_takeoff,
        })

    if not candidates:
        return None, 'No hourly wind forecast data was available.'

    within_window = [
        candidate for candidate in candidates
        if candidate['minutes_from_takeoff'] <= 30
    ]
    selected = min(
        within_window or candidates,
        key=lambda candidate: candidate['minutes_from_takeoff']
    )

    if selected['minutes_from_takeoff'] > 90:
        return None, 'No wind forecast was close enough to the takeoff time.'

    return selected, None


def hpa_to_inhg(value):
    return value * 0.0295299830714


def celsius_to_fahrenheit(value):
    return (value * 9 / 5) + 32


def calculate_pressure_altitude_ft(elevation_ft, altimeter_inhg):
    return elevation_ft + ((29.92 - altimeter_inhg) * 1000)


def parse_takeoff_time(value):
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)

    return parsed.astimezone(JST)


def angular_difference(first_heading, second_heading):
    return abs((first_heading - second_heading + 180) % 360 - 180)


def calculate_headwind_component(wind_direction, wind_speed, runway_heading):
    angle = math.radians(angular_difference(wind_direction, runway_heading))
    return wind_speed * math.cos(angle)


def get_airfield_runways(airport, airfield_runways):
    if airfield_runways:
        return airfield_runways, 'OurAirports'

    return [], 'unavailable'


def calculate_possible_runway(airport, latitude, longitude, takeoff_time_value, runways):
    takeoff_time = parse_takeoff_time(takeoff_time_value)
    if not takeoff_time:
        return None

    if not runways:
        return 'Runway data unavailable'

    wind, wind_error = fetch_takeoff_wind_forecast(latitude, longitude, takeoff_time)
    if wind_error:
        return f'Wind forecast unavailable: {wind_error}'

    best_runway = max(
        runways,
        key=lambda runway: calculate_headwind_component(
            wind['direction'],
            wind['speed'],
            runway['heading'],
        )
    )

    return f"Runway {best_runway['name']}"


def get_daily_weather_extremes(airport, takeoff_time=None):
    airfield_record, airfield_runways = get_airfield_record(airport)
    station, station_error = fetch_station_info(airport)
    latitude, longitude, coordinate_source = get_airfield_coordinates(airfield_record, station)
    elevation_ft, elevation_source = get_airfield_elevation_ft(airfield_record, station)
    runways, runway_source = get_airfield_runways(airport, airfield_runways)

    if latitude is None or longitude is None:
        return None, station_error or 'Airport coordinates were not found.'
    if elevation_ft is None:
        return None, 'Airport elevation was not found.'

    weather, weather_error = fetch_daily_hourly_weather(latitude, longitude)
    if weather_error:
        return None, weather_error

    hourly = weather.get('hourly') or {}
    temperatures = [
        value for value in hourly.get('temperature_2m', [])
        if value is not None
    ]
    pressures = [
        value for value in hourly.get('pressure_msl', [])
        if value is not None
    ]

    if not temperatures or not pressures:
        return None, 'Hourly temperature or pressure data was not available.'

    max_temperature = max(temperatures)
    min_pressure_hpa = min(pressures)
    min_pressure_inhg = hpa_to_inhg(min_pressure_hpa)
    pressure_altitude_ft = calculate_pressure_altitude_ft(elevation_ft, min_pressure_inhg)
    possible_runway = calculate_possible_runway(
        airport,
        latitude,
        longitude,
        takeoff_time,
        runways,
    )

    return {
        'max_temperature_c': round(max_temperature, 1),
        'max_temperature_f': round(celsius_to_fahrenheit(max_temperature), 1),
        'min_pressure_inhg': f'{min_pressure_inhg:.2f}',
        'min_pressure_hpa': round(min_pressure_hpa, 1),
        'elevation_ft': round(elevation_ft),
        'elevation_source': elevation_source,
        'coordinate_source': coordinate_source,
        'runway_source': runway_source,
        'pressure_altitude_ft': round(pressure_altitude_ft),
        'possible_runway': possible_runway,
    }, None


def get_metars(airports):
    reports, error = fetch_awc_json('metar', airports)
    reports_by_airport = {
        (report.get('icaoId') or '').upper(): report
        for report in reports
    }
    return reports_by_airport, error


def get_tafs(airports):
    reports, error = fetch_awc_json('taf', airports)
    reports_by_airport = {
        (report.get('icaoId') or '').upper(): report
        for report in reports
    }
    return reports_by_airport, error


def get_notam_search_url(airport):
    query = urlencode({
        'ACTIONTYPE': 'NOTAMRETRIEVALBYICAOS',
        'FORMATTYPE': 'ICAO',
        'METHOD': 'DISPLAYBYICAOS',
        'REPORTTYPE': 'REPORT',
        'RETRIEVELOCID': airport,
    })
    return f'{FAA_NOTAM_SEARCH_BASE}?{query}'
