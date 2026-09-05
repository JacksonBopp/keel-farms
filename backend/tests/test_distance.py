from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.services import distance


@pytest.fixture(autouse=True)
def _reset_availability_cache():
    distance._availability_cache = None
    yield
    distance._availability_cache = None


def test_haversine_zero_distance_for_same_point():
    assert distance.haversine_miles(28.0, -82.0, 28.0, -82.0) == 0


def test_haversine_known_distance_roughly_correct():
    # Plant City, FL to Tampa, FL is roughly 20-25 miles as the crow flies.
    d = distance.haversine_miles(28.0189, -82.1201, 27.9506, -82.4572)
    assert 15 < d < 30


def test_get_travel_distance_uses_osrm_when_available():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"routes": [{"distance": 16093.4}]}  # 10 miles in meters

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_travel_distance_miles(28.0, -82.0, 28.1, -82.1)

    assert result == pytest.approx(10.0, abs=0.01)


def test_get_travel_distance_falls_back_on_connection_error():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        result = distance.get_travel_distance_miles(28.0, -82.0, 28.0, -82.0)

    assert result == 0  # same point -- matches haversine fallback exactly


def test_get_travel_distance_falls_back_on_malformed_response():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"routes": []}  # no route found

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_travel_distance_miles(28.0, -82.0, 28.0, -82.0)

    assert result == 0


def test_is_osrm_available_true_on_200():
    mock_response = MagicMock()
    mock_response.status_code = 200

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        assert distance.is_osrm_available() is True


def test_is_osrm_available_false_on_connection_error():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        assert distance.is_osrm_available() is False


def test_is_osrm_available_result_is_cached():
    mock_response = MagicMock()
    mock_response.status_code = 200

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        distance.is_osrm_available()
        distance.is_osrm_available()
        distance.is_osrm_available()

        assert mock_client.get.call_count == 1
