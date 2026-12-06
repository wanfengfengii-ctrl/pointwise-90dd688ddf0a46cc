"""HTTP-only access from the intake service to the two bench archives.

The four services keep separate SQLite archives and never share files.  The
receipt calls are the original evidence verification path; the join-record
calls carry the replicated formal snapshot that makes a bench independently
able to provide the signed piece after an intake-archive rollback.
"""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from app.spec.references import SIDES

from .evidence import JoinEvidenceConflict


class ArchiveUnavailable(RuntimeError):
    """A required production bench endpoint is unreachable or unusable."""


class BenchArchive:
    def __init__(self, urls: dict[str, str], *, timeout: float = 4.0):
        if not isinstance(urls, dict) or set(urls) != set(SIDES) or not all(urls.get(side) for side in SIDES):
            raise ValueError('Both left and right bench URLs are required')
        self.urls = {side: str(urls[side]).rstrip('/') for side in SIDES}
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}))

    @staticmethod
    def _loads(raw: bytes) -> object:
        if not raw:
            return None
        try:
            return json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return None

    def _request(self, method: str, url: str, body: object = None) -> tuple[int, object]:
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.status, self._loads(response.read())
        except HTTPError as error:
            with error:
                return error.code, self._loads(error.read())
        except (URLError, TimeoutError, OSError) as error:
            raise ArchiveUnavailable(f'Production bench endpoint unreachable: {url}') from error

    def _url(self, side: str, *segments: str) -> str:
        tail = '/'.join(quote(segment, safe='') for segment in segments)
        return f'{self.urls[side]}/bench/{side}/{tail}'

    # Original first-receipt evidence, used by the first-signing verification.
    def receipt_bundle(self, side: str, receipt_id: str) -> dict | None:
        status, payload = self._request('GET', self._url(side, 'receipts', receipt_id))
        if status == 404:
            return None
        if status != 200 or not isinstance(payload, dict) or 'receipt' not in payload:
            raise ArchiveUnavailable(f'{side} bench could not supply receipt {receipt_id}')
        return payload

    # Backwards-compatible callable form: archive(side, receipt_id).
    def __call__(self, side: str, receipt_id: str) -> dict | None:
        return self.receipt_bundle(side, receipt_id)

    def get_join_record(self, side: str, join_id: str) -> dict | None:
        status, payload = self._request('GET', self._url(side, 'join-records', join_id))
        if status == 404:
            return None
        if status != 200 or not isinstance(payload, dict):
            raise ArchiveUnavailable(f'{side} bench could not supply join record {join_id}')
        return payload

    def get_order_join_record(self, side: str, order_id: str) -> dict | None:
        status, payload = self._request(
            'GET', self._url(side, 'join-records', 'by-order', order_id),
        )
        if status == 404:
            return None
        if status != 200 or not isinstance(payload, dict):
            raise ArchiveUnavailable(f'{side} bench could not supply order record {order_id}')
        return payload

    def put_join_record(self, side: str, snapshot: dict) -> dict:
        status, payload = self._request('POST', self._url(side, 'join-record'), snapshot)
        if status == 409:
            raise JoinEvidenceConflict('A production bench already holds a conflicting formal piece')
        if status != 200 or not isinstance(payload, dict):
            raise ArchiveUnavailable(f'{side} bench could not archive the formal join')
        return payload
