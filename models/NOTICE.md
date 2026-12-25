# Avisos de modelos de terceros (se conservan por exigencia de sus licencias)

- **YOLOX** (nano, s) — Apache-2.0, © Megvii Inc. https://github.com/Megvii-BaseDetection/YOLOX
- **YuNet** `face_yunet_2023mar.onnx` — MIT, © 2020 Shiqi Yu. Distribuido por OpenCV Zoo:
  https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet
- **age-gender-recognition-retail-0013** — Apache-2.0, © Intel Corporation (Open Model Zoo):
  https://github.com/openvinotoolkit/open_model_zoo/tree/master/models/intel/age-gender-recognition-retail-0013
  `age_gender_retail_0013.onnx` es una conversión de los pesos originales (OpenVINO IR → ONNX) hecha con
  `tools/ir_to_onnx_age_gender.py`; no se modificaron los pesos. Texto de la licencia Apache-2.0:
  https://www.apache.org/licenses/LICENSE-2.0

Los modelos se ofrecen "tal cual", sin garantía. Limitaciones del de edad/género según su ficha:
solo adultos de 18 a 75 años; error medio de edad ~7 años; ~96 % de acierto en género sobre datos de Intel.
El uso de estimación de edad/género en un cliente exige base legal, aviso y consentimiento (ver CLAUDE.md).
- **Vosk** (biblioteca) y **vosk-model-small-es-0.42** — Apache-2.0, © Alpha Cephei Inc. https://alphacephei.com/vosk/
  Se usan para detectar palabras en el audio en vivo (POC). El audio y el texto reconocido no se guardan. Instalar con
  `python tools/fetch_models.py voz`. Modelo pequeño: precisión limitada, sobre todo con ruido y micrófonos de cámara.
- **SFace** `face_sface_2021dec.onnx` — Apache-2.0, © Zhong Yaoyao et al. (OpenCV Zoo):
  https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface
  Genera el vector facial de 128 números de los empleados inscritos con consentimiento (alta de empleados, T-050).
  Se usa con YuNet (MIT) para detectar y alinear. Instalar con `python tools/fetch_models.py rostros`. Los vectores son datos
  biométricos: ver el consentimiento (`cameraai/consent.py`) y T-005. Pendiente de revisión legal también la procedencia de los datos con que se entrenó el modelo.
