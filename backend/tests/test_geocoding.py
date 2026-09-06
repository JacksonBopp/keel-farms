from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.services import geocoding


@pytest.fixture(autouse=True)
def _reset_rate_limit_clock():
    geocoding._last_request_at = None
    yield
    geocoding._last_request_at = None


def test_geocode_address_returns_lat_lon_on_success():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = [{"lat": "28.0289229", "lon": "-82.1561432"}]

    with patch("app.services.geocoding.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = geocoding.geocode_address("5202 Thonotosassa Rd", "Plant City")

    assert result == (28.0289229, -82.1561432)


def test_geocode_address_sends_a_descriptive_user_agent():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = [{"lat": "28.0", "lon": "-82.0"}]

    with patch("app.services.geocoding.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        geocoding.geocode_address("123 Main St", "Tampa")

    call_kwargs = mock_client.get.call_args.kwargs
    assert "User-Agent" in call_kwargs["headers"]
    assert call_kwargs["headers"]["User-Agent"] == geocoding.NOMINATIM_USER_AGENT


def test_geocode_address_returns_none_when_no_results():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = []

    with patch("app.services.geocoding.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = geocoding.geocode_address("Nonexistent Address", "Nowhere")

    assert result is None


def test_geocode_address_returns_none_on_connection_error():
    with patch("app.services.geocoding.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        result = geocoding.geocode_address("123 Main St", "Tampa")

    assert result is None


def test_geocode_address_reuses_provided_client():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = [{"lat": "28.0", "lon": "-82.0"}]
    provided_client = MagicMock()
    provided_client.get.return_value = mock_response

    with patch("app.services.geocoding.httpx.Client") as mock_client_cls:
        result = geocoding.geocode_address("123 Main St", "Tampa", client=provided_client)

    mock_client_cls.assert_not_called()
    provided_client.get.assert_called_once()
    assert result == (28.0, -82.0)


def test_rate_limit_sleeps_when_called_again_too_soon():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = [{"lat": "28.0", "lon": "-82.0"}]

    with (
        patch("app.services.geocoding.httpx.Client") as mock_client_cls,
        patch("app.services.geocoding.time.sleep") as mock_sleep,
    ):
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        geocoding.geocode_address("123 Main St", "Tampa")
        geocoding.geocode_address("456 Oak Ave", "Tampa")

    # Second call within the same instant should have triggered a sleep
    # to respect Nominatim's ~1 req/sec usage policy.
    mock_sleep.assert_called_once()
