#!/usr/bin/env python3
"""Descarga los modelos a models/ y verifica su SHA-256.

Uso:  python tools/fetch_models.py [nano|s|demografia|rostros|voz ...]
Fuentes:
  - voz (opcional, detección de palabras en audio): modelo Vosk pequeño de español (Apache-2.0) de
      https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip (~40 MB). El SHA-256 fijado es el del
      archivo descargado y revisado el 2026-12-24 (el autor no publica uno). Requiere `pip install vosk`.
  - YOLOX (Apache-2.0, Megvii): https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0
  - rostros (alta de empleados, vectores faciales; ver cameraai/ai/faceid.py): YuNet (MIT) y SFace (Apache-2.0),
      ambos de OpenCV Zoo. El SHA-256 fijado es el del archivo descargado y revisado el 2026-12-25.
  - demografia (opcional, estimación de edad/género; ver cameraai/ai/demographics.py):
      YuNet (MIT, OpenCV Zoo) y age-gender-recognition-retail-0013 (Apache-2.0, Intel Open Model Zoo,
      se convierte de OpenVINO IR a ONNX con tools/ir_to_onnx_age_gender.py). Avisos en models/NOTICE.md
"""
import hashlib
import sys
import tempfile
from _download import fetch
from pathlib import Path

BASE = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0"
MODELS = {
    "nano": ("yolox_nano.onnx", "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d"),
    "s": ("yolox_s.onnx", "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),
}
DEST = Path(__file__).resolve().parent.parent / "models"

YUNET = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
         "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", "face_yunet_2023mar.onnx")
OMZ = ("https://storage.openvinotoolkit.org/repositories/open_model_zoo/2022.1/models_bin/3/"
       "age-gender-recognition-retail-0013/FP32/age-gender-recognition-retail-0013")
OMZ_SHA = {".xml": "b5b6b8b3464ccd8f49eea944690980ad368dad0882ee01023ef38cc65b1b24a8",
           ".bin": "827dd202bea64dd755ed2b767ef8625e89d84b27dd14ed53a9d194592fa90d3a"}
SFACE = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
         "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", "face_sface_2021dec.onnx")
AGE_GENDER_ONNX_SHA = "99b5c4d4de1891d9ec4f01e0814a388737d98255728b36676105801cac0632bf"


def get(url, sha):
    data = fetch(url)
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        sys.exit(f"{url.rsplit('/', 1)[-1]}: SHA-256 no coincide ({got}); no se guardó.")
    return data


def fetch_demografia():
    url, sha, name = YUNET
    (DEST / name).write_bytes(get(url, sha))
    print(f"OK {name} (SHA-256 verificado)")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ir_to_onnx_age_gender import convert
    with tempfile.TemporaryDirectory() as tmp:
        for ext, h in OMZ_SHA.items():
            (Path(tmp) / f"ag{ext}").write_bytes(get(OMZ + ext, h))
        out = DEST / "age_gender_retail_0013.onnx"
        convert(Path(tmp) / "ag.xml", Path(tmp) / "ag.bin", out)
    if hashlib.sha256(out.read_bytes()).hexdigest() != AGE_GENDER_ONNX_SHA:
        sys.exit("age_gender_retail_0013.onnx: la conversión no coincide con la verificada")
    print("OK age_gender_retail_0013.onnx (convertido y verificado)")


def fetch_rostros():
    for url, sha, name in (YUNET, SFACE):
        (DEST / name).write_bytes(get(url, sha))
        print(f"OK {name} (SHA-256 verificado)")


VOSK_URL = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
VOSK_SHA = "09b239888f633ef2f0b4e09736e3d9936acfd810bc65d53fad45261762c6511f"


def fetch_voz():
    import io
    import shutil
    import zipfile
    data = get(VOSK_URL, VOSK_SHA)
    dest = DEST / "vosk-es"
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(data)) as z:
        root = Path(tmp).resolve()
        for info in z.infolist():                     # el zip es dato no confiable: sin rutas fuera del destino
            if not (root / info.filename).resolve().is_relative_to(root):
                sys.exit(f"Entrada sospechosa en el zip: {info.filename}")
        z.extractall(root)
        src = next(p for p in root.iterdir() if p.is_dir())
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
    print("OK vosk-es (modelo pequeño de español, SHA-256 verificado)")


def main(names):
    DEST.mkdir(exist_ok=True)
    for key in names or MODELS:
        if key == "voz":
            fetch_voz()
            continue
        if key == "rostros":
            fetch_rostros()
            continue
        if key == "demografia":
            fetch_demografia()
            continue
        fname, sha = MODELS[key]
        data = fetch(f"{BASE}/{fname}")
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            sys.exit(f"{fname}: SHA-256 no coincide ({got}); no se guardó.")
        (DEST / fname).write_bytes(data)
        print(f"OK {fname} ({len(data) / 1e6:.1f} MB, SHA-256 verificado)")


if __name__ == "__main__":
    main(sys.argv[1:])
