from unittest import mock

from django.test import RequestFactory

from website import api


def call_pulse(query=''):
    request = RequestFactory().get('/api/v2/pulse/' + query)
    with mock.patch.object(api, '_pulse_cache_enabled', return_value=False):
        with mock.patch.object(api, '_build_pulse_payload', return_value={'ok': True}) as build:
            response = api.pulse_data(request)
    assert response.status_code == 200
    return build


def test_pulse_non_numeric_year_is_ignored():
    build = call_pulse('?year=abc')
    build.assert_called_once_with(None)


def test_pulse_valid_year_is_passed_to_builder():
    build = call_pulse('?year=2026')
    build.assert_called_once_with(2026)


def test_pulse_without_year_builds_all_years():
    build = call_pulse()
    build.assert_called_once_with(None)
