import http.server
import os
import re
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["CAMERAAI_DATA"] = tempfile.mkdtemp(prefix="cameraai_test_")
os.environ["CAMERAAI_ALLOW_LOOPBACK"] = "1"


class FakeOnvif(http.server.BaseHTTPRequestHandler):
    """Servidor ONVIF mínimo: solo para pruebas (usuario válido: ro)."""
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        port = self.server.server_address[1]
        FakeOnvif.calls.append(body)
        authed = "<Username>ro</Username>" in body
        if "GetSystemDateAndTime" in body:
            return self._ok("<SystemDateAndTime/>")
        if "ContinuousMove" in body or "<Stop" in body:
            return self._ok("<ok/>") if authed else self._deny()
        if not authed:
            return self._deny()
        if "GetDeviceInformation" in body:
            return self._ok("<Model>Bullet 7Q</Model><FirmwareVersion>5.6.6</FirmwareVersion><SerialNumber>S123</SerialNumber>")
        if "GetCapabilities" in body:
            return self._ok(f"<Capabilities><Media><XAddr>http://10.9.9.9:{port}/onvif/media_service</XAddr></Media>"
                            f"<PTZ><XAddr>http://10.9.9.9:{port}/onvif/ptz_service</XAddr></PTZ></Capabilities>")
        if "GetProfiles" in body:
            prof = lambda tok, w, h, ptz: (f'<Profiles token="{tok}"><VideoEncoderConfiguration><Encoding>H264</Encoding>'
                                           f"<Resolution><Width>{w}</Width><Height>{h}</Height></Resolution></VideoEncoderConfiguration>"
                                           f'{"<PTZConfiguration/>" if ptz else ""}</Profiles>')
            return self._ok(prof("p1", 2560, 1440, True) + prof("p2", 640, 360, False))
        if "GetStreamUri" in body:
            ch = "101" if "<ProfileToken>p1<" in body else "102"
            return self._ok(f"<MediaUri><Uri>rtsp://10.9.9.9:2554/Streaming/Channels/{ch}</Uri></MediaUri>")
        self._deny()

    def _ok(self, inner):
        data = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                f'xmlns:tds="x"><s:Body s:x="1">{inner}</s:Body></s:Envelope>').encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _deny(self):
        self.send_response(400)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(scope="session")
def onvif_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOnvif)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
