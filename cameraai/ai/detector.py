"""Detector de personas (YOLOX, licencia Apache-2.0) sobre ONNX Runtime.

Portable: elige el mejor proveedor disponible (CoreML en Apple, CUDA/TensorRT en
NVIDIA, DirectML en Windows, OpenVINO en Intel) y cae a CPU. Solo la clase
"persona" (COCO 0). No hay reconocimiento facial ni se almacenan imágenes.
"""
import numpy as np
import cv2

from ..paths import model_path

PERSON_CLASS = 0
PROVIDER_PRIORITY = ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CoreMLExecutionProvider",
                     "DmlExecutionProvider", "OpenVINOExecutionProvider", "CPUExecutionProvider"]
MODELS = {"nano": ("yolox_nano", 416), "s": ("yolox_s", 640)}


def pick_providers(available):
    return [p for p in PROVIDER_PRIORITY if p in available] or ["CPUExecutionProvider"]


def preprocess(frame, size):
    """Letterbox a size x size (relleno 114, como YOLOX). Devuelve (tensor, ratio)."""
    h, w = frame.shape[:2]
    r = min(size / h, size / w)
    nh, nw = int(h * r), int(w * r)
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[:nh, :nw] = resized
    tensor = canvas.transpose(2, 0, 1)[None].astype(np.float32)   # BGR, 0-255, CHW
    return tensor, r


def decode(output, size):
    """Decodifica la salida cruda de YOLOX (cuadrículas y strides 8/16/32)."""
    grids, strides_all = [], []
    for stride in (8, 16, 32):
        n = size // stride
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        grid = np.stack((xv, yv), 2).reshape(1, -1, 2)
        grids.append(grid)
        strides_all.append(np.full((1, grid.shape[1], 1), stride))
    grids, strides_all = np.concatenate(grids, 1), np.concatenate(strides_all, 1)
    out = output.copy()
    out[..., :2] = (out[..., :2] + grids) * strides_all
    out[..., 2:4] = np.exp(out[..., 2:4]) * strides_all
    return out


def postprocess(output, size, ratio, score_thr=0.4, nms_thr=0.45):
    """Devuelve [(x1, y1, x2, y2, score)] de personas en píxeles del fotograma original."""
    pred = decode(output, size)[0]
    scores = pred[:, 4] * pred[:, 5 + PERSON_CLASS]
    keep = scores > score_thr
    if not keep.any():
        return []
    pred, scores = pred[keep], scores[keep]
    cx, cy, bw, bh = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
    boxes = np.stack([cx - bw / 2, cy - bh / 2, bw, bh], 1) / ratio     # x, y, w, h
    idx = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), score_thr, nms_thr)
    idx = np.array(idx).flatten().astype(int) if len(idx) else []
    return [(float(boxes[i][0]), float(boxes[i][1]), float(boxes[i][0] + boxes[i][2]),
             float(boxes[i][1] + boxes[i][3]), float(scores[i])) for i in idx]


class PersonDetector:
    def __init__(self, model="nano", providers=None, score_thr=0.4):
        import onnxruntime as ort
        name, self.size = MODELS[model]
        path = model_path(name)
        if not path.exists():
            raise FileNotFoundError(f"Falta el modelo {path}")
        self.model_name = name
        self.score_thr = score_thr
        wanted = providers or pick_providers(ort.get_available_providers())
        self.session = ort.InferenceSession(str(path), providers=wanted)
        self.providers = self.session.get_providers()
        self.input_name = self.session.get_inputs()[0].name

    def detect(self, frame):
        tensor, ratio = preprocess(frame, self.size)
        out = self.session.run(None, {self.input_name: tensor})[0]
        boxes = postprocess(out, self.size, ratio, self.score_thr)
        h, w = frame.shape[:2]
        return [(max(0, x1), max(0, y1), min(w, x2), min(h, y2), s) for x1, y1, x2, y2, s in boxes]
