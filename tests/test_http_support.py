"""The GUI fixture transport retains request bytes and exposes transport failures."""
import _paths  # noqa: F401
import http.client
import io
import json
import unittest
from unittest.mock import patch

from http_support import CoalescedHTTPConnection


class RecordingSocket:
    def __init__(self, response=b''):
        self.writes = []
        self.response = response

    def sendall(self, data):
        self.writes.append(bytes(data))

    def makefile(self, mode):
        return io.BytesIO(self.response)

    def close(self):
        pass


class CoalescedHTTPConnectionTests(unittest.TestCase):
    def connection(self, kind=CoalescedHTTPConnection, response=b''):
        connection = kind('127.0.0.1', 8123)
        connection.sock = sock = RecordingSocket(response)
        self.addCleanup(connection.close)
        return connection, sock

    def test_complete_small_requests_preserve_stdlib_wire_bytes(self):
        body = json.dumps({'label': '한글', 'items': [1, 2]}, ensure_ascii=False).encode('utf-8')
        for method, payload in (('GET', None), ('POST', None), ('POST', b''), ('POST', body), ('PUT', body)):
            with self.subTest(method=method, body=payload):
                requests = []
                for kind in (http.client.HTTPConnection, CoalescedHTTPConnection):
                    connection, sock = self.connection(kind)
                    connection.request(method, '/api/project?detail=1', body=payload,
                                       headers={'Host': '127.0.0.1:8123', 'X-Inspan-Token': 'fixture-token',
                                                'Content-Type': 'application/json'})
                    requests.append(b''.join(sock.writes))
                self.assertEqual(requests[0], requests[1])
                self.assertEqual(len(sock.writes), 1)
                if payload is not None:
                    headers, sent_body = requests[1].split(b'\r\n\r\n', 1)
                    self.assertIn(f'Content-Length: {len(payload)}'.encode(), headers)
                    self.assertEqual(sent_body, payload)

    def test_early_rejection_cannot_split_the_fixture_headers_and_body(self):
        body = b'{"decision":"keep the complete body"}'
        for status, code in ((403, 'FORBIDDEN'), (405, 'METHOD_NOT_ALLOWED')):
            with self.subTest(status=status):
                payload = json.dumps({'error': {'code': code}}).encode()
                reply = (f'HTTP/1.0 {status} Rejected\r\nContent-Length: {len(payload)}\r\n\r\n'.encode()
                         + payload)
                for kind in (http.client.HTTPConnection, CoalescedHTTPConnection):
                    with self.subTest(connection=kind.__name__):
                        connection, sock = self.connection(kind, reply)

                        def reject_a_later_write(client, data):
                            # Model a server that replies and closes after headers,
                            # before the ordinary client's separate body write.
                            if sock.writes:
                                raise ConnectionAbortedError('response closed before the body write')
                            sock.sendall(data)

                        with patch.object(http.client.HTTPConnection, 'send', reject_a_later_write):
                            if kind is http.client.HTTPConnection:
                                with self.assertRaises(ConnectionAbortedError):
                                    connection.request('POST', '/api/project', body=body)
                                self.assertTrue(sock.writes[0].endswith(b'\r\n\r\n'))
                                continue
                            connection.request('POST', '/api/project', body=body)
                        self.assertEqual(len(sock.writes), 1)
                        headers, sent_body = sock.writes[0].split(b'\r\n\r\n', 1)
                        self.assertIn(f'Content-Length: {len(body)}'.encode(), headers)
                        self.assertEqual(sent_body, body)
                        response = connection.getresponse()
                        self.assertEqual(response.status, status)
                        self.assertEqual(response.read(), payload)

    def test_invalid_request_never_flushes_partial_headers(self):
        connection, sock = self.connection()
        with self.assertRaises(ValueError):
            connection.request('POST', '/api/project', body=b'{}', headers={'X-Bad': 'first\nsecond'})
        self.assertEqual(sock.writes, [])
        connection.send(b'buffer was cleared')
        self.assertEqual(sock.writes, [b'buffer was cleared'])

    def test_send_failure_propagates_without_retry(self):
        connection, sock = self.connection()
        error = ConnectionAbortedError('transport failed')
        with patch.object(sock, 'sendall', side_effect=error) as send:
            with self.assertRaises(ConnectionAbortedError) as caught:
                connection.request('POST', '/api/project', body=b'{}')
        self.assertIs(caught.exception, error)
        send.assert_called_once()
        self.assertTrue(send.call_args.args[0].endswith(b'\r\n\r\n{}'))

    def test_missing_response_propagates_without_retry(self):
        connection, sock = self.connection()
        connection.request('POST', '/api/project', body=b'{}')
        with self.assertRaises(http.client.RemoteDisconnected):
            connection.getresponse()
        self.assertEqual(len(sock.writes), 1)


if __name__ == '__main__':
    unittest.main()
