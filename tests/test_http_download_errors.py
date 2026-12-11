"""真实 requests 适配器在认证/HTTP错误时不输出伪课件字节。"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from moodle_scraper.application import CancellableHttpClient
from moodle_scraper.auth import AuthError
from moodle_scraper.http import RequestsHttpClient


def _response(url: str, status: int = 200) -> tuple[RequestsHttpClient, MagicMock]:
    client = RequestsHttpClient()
    response = MagicMock()
    response.url = url
    response.status_code = status
    response.__enter__.return_value = response
    response.iter_content.return_value = iter([b"%PDF-material"])
    client._session.get = MagicMock(return_value=response)
    return client, response


def test_login_redirect_is_a_structured_auth_failure_before_reading_bytes() -> None:
    client, response = _response("https://moodle.telt.unsw.edu.au/login/index.php")
    wrapped = CancellableHttpClient(client, lambda: None)
    with pytest.raises(AuthError) as caught:
        list(wrapped.get_stream("https://moodle.telt.unsw.edu.au/mod/resource/view.php?id=1"))
    assert caught.value.key == "auth.session_expired"
    assert wrapped.auth_error is caught.value
    response.iter_content.assert_not_called()
    response.__exit__.assert_called_once()


def test_http_error_is_not_returned_as_downloaded_file_content() -> None:
    client, response = _response("https://moodle.telt.unsw.edu.au/pluginfile.php/file.pdf", 404)
    response.raise_for_status.side_effect = requests.HTTPError("HTTP 404")
    with pytest.raises(requests.HTTPError):
        list(client.get_stream(response.url))
    response.iter_content.assert_not_called()


@pytest.mark.parametrize("metadata_only", [False, True])
@pytest.mark.parametrize("sign_in", [False, True])
def test_forbidden_resource_only_expires_session_if_login_form_is_present(metadata_only: bool, sign_in: bool) -> None:
    client, response = _response("https://moodle.telt.unsw.edu.au/pluginfile.php/file.pdf", 403)
    response.raise_for_status.side_effect = requests.HTTPError("HTTP 403")
    body = b'<form id="login"><input type="password"></form>' if sign_in else b"<h1>Access denied</h1>"
    response.iter_content.return_value = iter([body[:13], body[13:]])
    wrapped = CancellableHttpClient(client, lambda: None)
    with pytest.raises(AuthError if sign_in else requests.HTTPError):
        if metadata_only:
            wrapped.resolve_resource(response.url)
        else:
            list(wrapped.get_stream(response.url))
    assert (wrapped.auth_error is not None) == sign_in
    response.__exit__.assert_called_once()


def test_successful_download_still_streams_the_original_bytes() -> None:
    client, response = _response("https://moodle.telt.unsw.edu.au/pluginfile.php/file.pdf")
    assert list(client.get_stream(response.url)) == [b"%PDF-material"]
    response.raise_for_status.assert_called_once()
