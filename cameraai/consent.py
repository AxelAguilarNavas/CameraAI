"""Consentimiento del empleado para el reconocimiento facial (T-053).

El TEXTO es un BORRADOR: debe ser revisado por el área legal según el país del cliente (T-005, abierta).
Cada cambio de texto exige una `POLICY_VERSION` nueva; el servidor guarda la versión y la fecha que se le envían.
"""
POLICY_VERSION = "cai-v1-borrador"
DRAFT = True

TEXT = (
    "AVISO Y CONSENTIMIENTO PARA EL RECONOCIMIENTO FACIAL (BORRADOR)\n\n"
    "Qué se guarda: a partir de varias capturas de su rostro se calcula un conjunto de números (una «plantilla»). "
    "Las fotos NO se guardan ni se envían: se descartan al terminar el registro.\n\n"
    "Para qué: registrar su asistencia y el tiempo que permanece en las zonas de trabajo del local, "
    "y que el servidor de la empresa calcule esos datos. No se usa para identificar ni seguir a clientes.\n\n"
    "Dónde: la plantilla se guarda cifrada en este equipo y en el servidor de la empresa. "
    "Las zonas de descanso, baños y similares pueden quedar excluidas del registro.\n\n"
    "Cuánto tiempo: hasta que usted retire su consentimiento o la empresa le dé de baja; "
    "los registros de presencia siguen los plazos de retención definidos por la empresa.\n\n"
    "Sus derechos: puede retirar este consentimiento en cualquier momento pidiéndolo a un administrador; "
    "se borrarán su plantilla y sus datos. Negarse no debe afectar su empleo por esta razón.\n\n"
    "Este texto es un borrador pendiente de revisión legal."
)


def current() -> dict:
    return {"policy_version": POLICY_VERSION, "text": TEXT, "draft": DRAFT}
