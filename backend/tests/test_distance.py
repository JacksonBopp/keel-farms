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


def test_get_travel_distances_batch_uses_osrm_when_available():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    # meters for 3 destinations: 10mi, 20mi, 5mi
    mock_response.json.return_value = {"distances": [[16093.4, 32186.9, 8046.7]]}

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_travel_distances_miles_batch(
            28.0, -82.0, [(28.1, -82.1), (28.2, -82.2), (28.05, -82.05)]
        )

    assert result == pytest.approx([10.0, 20.0, 5.0], abs=0.01)
    assert mock_client.get.call_count == 1  # one request, not one per destination


def test_get_travel_distances_batch_requests_distance_annotation():
    # Regression test: OSRM's /table endpoint only returns *durations*
    # by default, not distances -- omitting annotations=distance meant
    # data["distances"] KeyError'd on every real call and silently fell
    # back to haversine even with OSRM fully up, discovered only by
    # timing a real end-to-end request, not by these mocked unit tests
    # (which had encoded the same wrong assumption about the response
    # shape). This asserts the actual request sent, not just a mocked
    # response shaped the way we assume the real one looks.
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"distances": [[16093.4]]}

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        distance.get_travel_distances_miles_batch(28.0, -82.0, [(28.1, -82.1)])

    call_kwargs = mock_client.get.call_args.kwargs
    assert call_kwargs["params"]["annotations"] == "distance"


def test_get_travel_distances_batch_reuses_provided_client():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"distances": [[16093.4]]}
    provided_client = MagicMock()
    provided_client.get.return_value = mock_response

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        result = distance.get_travel_distances_miles_batch(
            28.0, -82.0, [(28.1, -82.1)], client=provided_client
        )

    mock_client_cls.assert_not_called()  # no new client created
    provided_client.get.assert_called_once()
    assert result == pytest.approx([10.0], abs=0.01)


def test_get_travel_distances_batch_empty_destinations_makes_no_request():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value

        result = distance.get_travel_distances_miles_batch(28.0, -82.0, [])

    assert result == []
    mock_client.get.assert_not_called()


def test_get_travel_distances_batch_falls_back_on_connection_error():
    destinations = [(28.0, -82.0), (28.0, -82.0)]  # same point as origin

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        result = distance.get_travel_distances_miles_batch(28.0, -82.0, destinations)

    assert result == [0, 0]  # haversine fallback for identical points


def test_get_travel_distances_batch_falls_back_on_shape_mismatch():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    # Only 1 distance returned for 2 requested destinations.
    mock_response.json.return_value = {"distances": [[16093.4]]}

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_travel_distances_miles_batch(28.0, -82.0, [(28.0, -82.0), (28.0, -82.0)])

    assert result == [0, 0]  # fell back rather than returning a mismatched/truncated result


def test_get_route_geometry_uses_osrm_when_available():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    # GeoJSON coordinates are [lon, lat].
    mock_response.json.return_value = {
        "routes": [{"geometry": {"coordinates": [[-82.0, 28.0], [-82.05, 28.05], [-82.1, 28.1]]}}]
    }

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_route_geometry([(28.0, -82.0), (28.05, -82.05), (28.1, -82.1)])

    # Flipped back to (lat, lon) to match every other coordinate pair in
    # this codebase.
    assert result == [(28.0, -82.0), (28.05, -82.05), (28.1, -82.1)]
    assert mock_client.get.call_count == 1

    call_kwargs = mock_client.get.call_args.kwargs
    assert call_kwargs["params"]["overview"] == "full"
    assert call_kwargs["params"]["geometries"] == "geojson"


def test_get_route_geometry_reuses_provided_client():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"routes": [{"geometry": {"coordinates": [[-82.0, 28.0]]}}]}
    provided_client = MagicMock()
    provided_client.get.return_value = mock_response

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        result = distance.get_route_geometry([(28.0, -82.0), (28.1, -82.1)], client=provided_client)

    mock_client_cls.assert_not_called()
    provided_client.get.assert_called_once()
    assert result == [(28.0, -82.0)]


def test_get_route_geometry_returns_none_on_connection_error():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        result = distance.get_route_geometry([(28.0, -82.0), (28.1, -82.1)])

    # None, not a straight-line fallback -- a fabricated "road" shape
    # would be worse than the frontend just drawing straight lines itself.
    assert result is None


def test_get_route_geometry_returns_none_on_malformed_response():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {"routes": []}  # no route found

    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.return_value = mock_response

        result = distance.get_route_geometry([(28.0, -82.0), (28.1, -82.1)])

    assert result is None


def test_get_route_geometry_returns_none_for_fewer_than_two_waypoints():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value

        result = distance.get_route_geometry([(28.0, -82.0)])

    assert result is None
    mock_client.get.assert_not_called()


def test_get_route_with_legs_returns_geometry_and_per_leg_miles():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "routes": [
            {
                "geometry": {"coordinates": [[-82.0, 28.0], [-82.05, 28.05], [-82.1, 28.1]]},
                "legs": [{"distance": distance.METERS_PER_MILE * 2}, {"distance": distance.METERS_PER_MILE * 3}],
            }
        ]
    }
    provided_client = MagicMock()
    provided_client.get.return_value = mock_response

    result = distance.get_route_with_legs([(28.0, -82.0), (28.05, -82.05), (28.1, -82.1)], client=provided_client)

    assert result["geometry"] == [(28.0, -82.0), (28.05, -82.05), (28.1, -82.1)]
    assert result["leg_miles"] == pytest.approx([2.0, 3.0])
    provided_client.get.assert_called_once()


def test_get_route_with_legs_returns_none_on_connection_error():
    with patch("app.services.distance.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.get.side_effect = httpx.ConnectError("connection refused")

        assert distance.get_route_with_legs([(28.0, -82.0), (28.1, -82.1)]) is None


def test_get_route_with_legs_returns_none_on_a_leg_count_mismatch():
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "routes": [{"geometry": {"coordinates": [[-82.0, 28.0]]}, "legs": [{"distance": 100.0}]}]
    }
    provided_client = MagicMock()
    provided_client.get.return_value = mock_response

    # 3 waypoints need 2 legs; a partial answer would misalign per-stop miles.
    result = distance.get_route_with_legs([(28.0, -82.0), (28.05, -82.05), (28.1, -82.1)], client=provided_client)

    assert result is None


def test_get_route_with_legs_returns_none_for_fewer_than_two_waypoints():
    provided_client = MagicMock()

    assert distance.get_route_with_legs([(28.0, -82.0)], client=provided_client) is None
    provided_client.get.assert_not_called()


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
