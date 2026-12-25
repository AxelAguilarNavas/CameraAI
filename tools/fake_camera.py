#!/usr/bin/env python3
"""Cámara RTSP simulada para pruebas sin hardware (video de prueba + tono de audio).

Uso:  python tools/fake_camera.py [--port 28554] [--audio aac|pcma|none] [--image foto.jpg]
Publica rtsp://127.0.0.1:PORT/Streaming/Channels/101 (y /102 como sub-stream).
Con --image muestra esa imagen fija (útil para probar la IA con personas).
Con --video repite un video en bucle (p. ej. una escena de tools/fake_scene.py con identidades que se cruzan, T-075).
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cameraai.paths import go2rtc_binary  # noqa: E402


def exec_source(w, h, fps, audio, image, audio_file=None, video=None):
    if video:
        v_in = f"-stream_loop -1 -i {video}"
        v_filter = f"-vf scale={w}:{h},format=yuv420p"
    elif image:
        v_in = f"-loop 1 -framerate {fps} -i {image}"
        v_filter = (f"-vf scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p")
    else:
        v_in, v_filter = f"-f lavfi -i testsrc2=size={w}x{h}:rate={fps}", ""
    a_in = "" if audio == "none" else "-f lavfi -i sine=frequency=440:sample_rate=8000"
    if audio_file and audio != "none":                 # audio de prueba (voz grabada) en bucle
        a_in = f"-stream_loop -1 -i {audio_file}"
    a_out = {"none": "-an", "aac": "-c:a aac -ar 16000", "pcma": "-c:a pcm_alaw -ar 8000 -ac 1"}[audio]
    return (f"exec:ffmpeg -hide_banner -loglevel error -re {v_in} {a_in} {v_filter} "
            f"-c:v libx264 -preset ultrafast -tune zerolatency -g {fps * 2} {a_out} -f rtsp {{output}}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=28554)
    ap.add_argument("--api-port", type=int, default=21984)
    ap.add_argument("--audio-file", help="archivo de audio en bucle (en vez del tono)")
    ap.add_argument("--audio", choices=["aac", "pcma", "none"], default="aac")
    ap.add_argument("--image")
    ap.add_argument("--video", help="video en bucle (escena simulada)")
    a = ap.parse_args()
    cfg = (f'api:\n  listen: "127.0.0.1:{a.api_port}"\nrtsp:\n  listen: "127.0.0.1:{a.port}"\n'
           f'webrtc:\n  listen: ":28555"\nlog:\n  level: warn\nstreams:\n'
           f'  "Streaming/Channels/101": "{exec_source(1280, 720, 15, a.audio, a.image, a.audio_file, a.video)}"\n'
           f'  "Streaming/Channels/102": "{exec_source(640, 360, 10, a.audio, a.image, a.audio_file, a.video)}"\n')
    f = Path(tempfile.mkdtemp(prefix="fakecam_")) / "go2rtc.yaml"
    f.write_text(cfg)
    print(f"Cámara simulada en rtsp://127.0.0.1:{a.port}/Streaming/Channels/101 (audio {a.audio})", flush=True)
    p = subprocess.Popen([str(go2rtc_binary()), "-config", str(f)])
    try:
        while p.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        p.terminate()


if __name__ == "__main__":
    main()
