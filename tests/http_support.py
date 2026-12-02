"""HTTP transport for small, complete GUI fixture requests."""
import http.client


class CoalescedHTTPConnection(http.client.HTTPConnection):
    """Send fixture headers and body together, retaining stdlib HTTP framing.

    An early rejection can close the connection between HTTPConnection's header
    and body writes. Buffer these small fixture requests into one send instead;
    this does not make TCP delivery atomic or retry connection failures.
    """

    def request(self, *args, **kwargs):
        self._request_parts = []
        try:
            super().request(*args, **kwargs)
            message = b''.join(self._request_parts)
        finally:
            self._request_parts = None
        super().send(message)

    def send(self, data):
        parts = getattr(self, '_request_parts', None)
        if parts is None:
            return super().send(data)
        parts.append(bytes(data))
