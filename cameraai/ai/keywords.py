"""Detección de palabras (mal sonantes o específicas) en el audio EN VIVO de la cámara. POC, opcional y apagada por defecto.

Reconocimiento de voz local con Vosk (Apache-2.0) y el modelo pequeño de español (Apache-2.0).
Privacidad por diseño:
  - El audio se procesa en memoria y se descarta; NUNCA se graba ni se escribe a disco.
  - La transcripción NUNCA se guarda ni se registra: solo se compara con la lista de palabras y se
    descarta. En la base solo queda el evento (hora, cámara, palabra de la lista, categoría).
  - No identifica a quien habla.
Activarla en un cliente exige aviso, base legal y consentimiento según el país (ver CLAUDE.md, T-005).

Limitaciones: micrófono de cámara con ruido y distancia -> habrá palabras que se escapen y falsos
positivos; el modelo pequeño es el más ligero, no el más preciso.
"""
import re
import unicodedata

from ..paths import PROJECT_ROOT

MODEL_DIR = PROJECT_ROOT / "models" / "vosk-es"
SAMPLE_RATE = 16000
MIN_CONF = 0.5            # confianza mínima por palabra reconocida
MAX_WORDS = 50
WORD_RE = re.compile(r"^[a-záéíóúüñ ]{2,40}$")

# Lista básica (español neutro/latinoamericano y España). El cliente puede añadir las suyas.
PROFANITY = (
    "mierda", "puta", "puto", "putas", "cabrón", "cabron", "pendejo", "pendeja", "joder", "coño",
    "carajo", "chingada", "chingar", "verga", "gilipollas", "hijo de puta", "malparido", "marica",
    "imbécil", "idiota", "estúpido", "culero", "hijueputa",
)


def available() -> bool:
    try:
        import vosk  # noqa: F401
    except Exception:
        return False
    return (MODEL_DIR / "am").is_dir()


def normalize(text: str) -> str:
    """Minúsculas, sin acentos (la ñ se conserva como n para tolerar variantes), espacios simples."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z ]", " ", t).split())


def clean_words(words) -> list:
    """Valida y normaliza la lista del usuario. Lanza ValueError si algo no es válido."""
    out = []
    for w in words or []:
        w = " ".join(str(w).strip().lower().split())
        if not w:
            continue
        if not WORD_RE.match(w):
            raise ValueError(f"Palabra no válida: «{w[:20]}». Use solo letras y espacios (2 a 40 caracteres).")
        if w not in out:
            out.append(w)
    if len(out) > MAX_WORDS:
        raise ValueError(f"Máximo {MAX_WORDS} palabras.")
    return out


def targets(profanity: bool, words) -> dict:
    """{frase normalizada: (palabra mostrada, categoría)}."""
    t = {}
    if profanity:
        for w in PROFANITY:
            t[normalize(w)] = (w, "mal_sonante")
    for w in words or []:
        t[normalize(w)] = (w, "personalizada")
    t.pop("", None)
    return t


def find_matches(tokens, tgt: dict, min_conf=MIN_CONF):
    """tokens: [(palabra, confianza)] de un resultado final. Devuelve [(mostrada, categoría, conf)].
    Coincidencia por palabra completa o frase completa (nunca por subcadena)."""
    norm = [(normalize(w), c) for w, c in tokens]
    found = []
    for phrase, (shown, cat) in tgt.items():
        parts = phrase.split()
        n = len(parts)
        for i in range(len(norm) - n + 1):
            seg = norm[i:i + n]
            if [s[0] for s in seg] == parts:
                conf = sum(s[1] for s in seg) / n
                if conf >= min_conf:
                    found.append((shown, cat, round(conf, 2)))
    return found


class Spotter:
    """Un reconocedor por cámara (comparten el modelo). Usar desde un solo hilo."""
    _model = None

    @classmethod
    def load_model(cls):
        if cls._model is None:
            from vosk import Model, SetLogLevel
            SetLogLevel(-1)
            cls._model = Model(str(MODEL_DIR))
        return cls._model

    def __init__(self, tgt: dict):
        from vosk import KaldiRecognizer
        self.tgt = tgt
        self.rec = KaldiRecognizer(self.load_model(), SAMPLE_RATE)
        self.rec.SetWords(True)

    def feed(self, pcm: bytes):
        """pcm: s16le mono 16 kHz. Devuelve la lista de coincidencias de las frases terminadas.
        El texto reconocido se descarta aquí mismo."""
        import json
        if not self.rec.AcceptWaveform(pcm):
            return []
        res = json.loads(self.rec.Result())
        tokens = [(w.get("word", ""), float(w.get("conf", 0))) for w in res.get("result", [])]
        return find_matches(tokens, self.tgt)

    def flush(self):
        import json
        res = json.loads(self.rec.FinalResult())
        tokens = [(w.get("word", ""), float(w.get("conf", 0))) for w in res.get("result", [])]
        return find_matches(tokens, self.tgt)
