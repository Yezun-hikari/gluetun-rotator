"""Rotationslogik gegen einen Fake-Server: python -m unittest -v"""

import contextlib
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import rotator


class Fake(BaseHTTPRequestHandler):
    """Spielt Anbieter (/check) und gluetun Control-Server (/v1/...)."""

    def log_message(self, *args):
        pass

    def reply(self, code, body=None):
        data = json.dumps(body or {}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s = self.server
        if self.path.startswith("/check"):
            s.agents.append(self.headers["User-Agent"])
            return self.reply(s.codes.pop(0) if s.codes else 200)
        if self.headers["X-API-Key"] != "geheim-key":
            return self.reply(401)
        if self.path == "/v1/vpn/status":
            return self.reply(200, {"status": s.status})
        return self.reply(
            200, {"public_ip": f"10.0.0.{s.ip}" if s.status == "running" else ""}
        )

    def do_PUT(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s.puts.append(body["status"])
        if body["status"] == "running" and s.fail_starts:
            s.fail_starts -= 1
            return self.reply(500)
        s.status = body["status"]
        s.ip += s.status == "running"
        self.reply(200, {"outcome": s.status})


class RotationTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.server.__dict__.update(
            codes=[], agents=[], puts=[], status="running", ip=1, fail_starts=0
        )
        threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.output = io.StringIO()
        capture = contextlib.redirect_stdout(self.output)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def make(self, url=None, api=None, key="geheim-key"):
        env = {
            "CHECK_URL": url or self.base + "/check?password=geheim-pass",
            "GLUETUN_API_KEY": key,
            "USER_AGENT": "TestAgent",
            "CHECK_INTERVAL": "60",
            "MAX_ROTATIONS": "3",
            "COOLDOWN": "999",
        }
        return rotator.Rotator(env, api=api or self.base, sleep=lambda _: None)

    def test_403_rotates_until_ok(self):
        self.server.codes = [403, 403, 200]
        r = self.make()
        self.assertEqual([r.step(), r.step(), r.step()], [0, 0, 60])
        self.assertEqual(self.server.puts, ["stopped", "running"] * 2)
        self.assertEqual(self.server.agents[0], "TestAgent")
        self.assertEqual(r.rotations, 0)
        self.assertIn("10.0.0.1 -> 10.0.0.2", self.output.getvalue())

    def test_cooldown_after_max_rotations(self):
        self.server.codes = [403] * 5
        r = self.make()
        self.assertEqual([r.step() for _ in range(5)], [0, 0, 0, 999, 0])
        self.assertEqual(self.server.puts.count("stopped"), 4)

    def test_other_errors_do_not_rotate(self):
        self.server.codes = [500, 503, 401, 404]
        r = self.make()
        self.assertEqual([r.step() for _ in range(4)], [60] * 4)
        for url in (
            "http://127.0.0.1:1/?password=geheim-pass",
            "http://gibtsnicht.invalid/?password=geheim-pass",
            "kaputt geheim-pass",
        ):
            self.assertEqual(self.make(url=url).step(), 60)
        self.assertEqual(self.server.puts, [])
        self.assertNotIn("geheim", self.output.getvalue())

    def test_failed_start_is_retried(self):
        self.server.codes = [403]
        self.server.fail_starts = 4
        self.make().step()
        self.assertEqual(self.server.status, "running")
        self.assertEqual(self.server.puts.count("running"), 5)

    def test_lost_network_exits_but_wrong_key_does_not(self):
        r = self.make(key="geheim-falsch")
        for _ in range(5):
            r.step()
        r = self.make(api="http://127.0.0.1:1")
        r.step()
        r.step()
        with self.assertRaises(SystemExit):
            r.step()
        self.assertNotIn("geheim", self.output.getvalue())


if __name__ == "__main__":
    unittest.main()
