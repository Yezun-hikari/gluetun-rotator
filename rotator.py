"""Rotiert das VPN von gluetun, wenn CHECK_URL mit HTTP 403 antwortet."""

import http.client
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8000"
TIMEOUT = 15
CONNECT_WAIT = 120  # Sekunden, die nach dem Wechsel auf das VPN gewartet wird
API_FAILURES_BEFORE_EXIT = 3
# Netzwerk, Timeout, HTTP-Status, kaputte URL oder Antwort
ERRORS = (OSError, ValueError, http.client.HTTPException)

# Ohne Proxy, damit HTTP_PROXY aus der Umgebung die Prüfung nicht an der VPN vorbeiführt.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def describe(error):
    # Nie str(error) loggen: die Meldung kann CHECK_URL samt Zugangsdaten enthalten.
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    reason = getattr(error, "reason", error)
    return type(reason).__name__


class Rotator:
    def __init__(self, env, api=API, sleep=time.sleep):
        missing = [k for k in ("CHECK_URL", "GLUETUN_API_KEY") if not env.get(k)]
        if missing:
            sys.exit("Fehlende Umgebungsvariablen: " + ", ".join(missing))
        self.url = env["CHECK_URL"]
        self.key = env["GLUETUN_API_KEY"]
        self.agent = env.get("USER_AGENT") or "VLC/3.0.20 LibVLC/3.0.20"
        self.interval = int(env.get("CHECK_INTERVAL") or 300)
        self.max_rotations = int(env.get("MAX_ROTATIONS") or 5)
        self.cooldown = int(env.get("COOLDOWN") or 1800)
        self.api_url = api
        self.sleep = sleep
        self.rotations = 0
        self.api_failures = 0

    def api(self, method, path, body=None):
        request = urllib.request.Request(
            self.api_url + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"X-API-Key": self.key, "Content-Type": "application/json"},
        )
        with opener.open(request, timeout=TIMEOUT) as response:
            return json.load(response)

    def check(self):
        """HTTP-Status von CHECK_URL, oder None bei Netzwerkfehlern."""
        try:
            request = urllib.request.Request(
                self.url, headers={"User-Agent": self.agent}
            )
            with opener.open(request, timeout=TIMEOUT) as response:
                return response.status
        except urllib.error.HTTPError as e:
            return e.code
        except ERRORS as e:
            log(f"Prüfung fehlgeschlagen: {describe(e)}")
            return None

    def public_ip(self):
        try:
            return self.api("GET", "/v1/publicip/ip").get("public_ip") or None
        except ERRORS as e:
            log(f"Public IP nicht abrufbar: {describe(e)}")
            return None

    def start_vpn(self):
        # Die VPN darf nie gestoppt liegen bleiben, sonst sind alle Dienste offline.
        while True:
            try:
                self.api("PUT", "/v1/vpn/status", {"status": "running"})
                return
            except ERRORS as e:
                log(f"VPN-Start fehlgeschlagen: {describe(e)}, neuer Versuch in 10 s")
                self.count_api_failure(e)
                self.sleep(10)

    def rotate(self):
        old_ip = self.public_ip()
        try:
            self.api("PUT", "/v1/vpn/status", {"status": "stopped"})
        finally:
            # Auch bei Timeout oder SIGTERM: der Stopp kann trotzdem angekommen sein.
            self.start_vpn()
        for _ in range(CONNECT_WAIT // 3):
            self.sleep(3)
            try:
                running = self.api("GET", "/v1/vpn/status").get("status") == "running"
            except ERRORS as e:
                log(f"Warte auf VPN: {describe(e)}")
                continue
            # "running" allein heißt noch nicht verbunden, erst die Public IP zeigt das.
            new_ip = running and self.public_ip()
            if new_ip:
                same = " (unverändert!)" if new_ip == old_ip else ""
                log(f"VPN verbunden: {old_ip} -> {new_ip}{same}")
                return
        log(f"VPN nach {CONNECT_WAIT} s noch nicht verbunden")

    def count_api_failure(self, error):
        # HTTP-Fehler (z. B. 401) heißen: Server erreichbar. Neustart hilft dann nicht.
        if isinstance(error, urllib.error.HTTPError):
            self.api_failures = 0
            return
        self.api_failures += 1
        if self.api_failures >= API_FAILURES_BEFORE_EXIT:
            # Nach einem gluetun-Neustart hängt dieser Container im alten Netzwerk.
            log("Control-Server nicht erreichbar, beende mich für einen Neustart")
            sys.exit(1)

    def step(self):
        """Ein Durchlauf. Rückgabe: Sekunden bis zum nächsten."""
        try:
            self.api("GET", "/v1/vpn/status")
            self.api_failures = 0
        except ERRORS as e:
            log(f"Control-Server: {describe(e)}")
            self.count_api_failure(e)
            return min(self.interval, 30)

        status = self.check()
        if status != 403:
            if status is not None and status < 500:
                self.rotations = 0
            if status is not None and status >= 400:
                log(f"HTTP {status}, keine Rotation")
            return self.interval

        if self.rotations >= self.max_rotations:
            log(f"{self.rotations} Rotationen ohne Erfolg, Pause {self.cooldown} s")
            self.rotations = 0
            return self.cooldown

        self.rotations += 1
        log(f"HTTP 403, Rotation {self.rotations}/{self.max_rotations}")
        try:
            self.rotate()
        except ERRORS as e:
            log(f"Rotation fehlgeschlagen: {describe(e)}")
            return self.interval
        return 0  # sofort erneut prüfen


def main():
    # Als PID 1 würde SIGTERM sonst ignoriert; SystemExit lässt "finally" laufen.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    rotator = Rotator(os.environ)
    log(
        f"Start: Intervall {rotator.interval} s, max. {rotator.max_rotations} Rotationen"
    )
    while True:
        time.sleep(rotator.step())


if __name__ == "__main__":
    main()
