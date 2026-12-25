# CameraAI — Datos que genera el agente (contexto para el servidor de estadísticas)

Documento de contexto para el equipo que construirá el servidor receptor. Describe **lo que el agente guarda hoy**
(verificado en `cameraai/db.py`, `cameraai/ai/zones.py`, `cameraai/ai/demographics.py`, `cameraai/ai/worker.py`).

> **Estado actual:** el agente NO envía nada a ningún servidor. Todo vive en una base SQLite local
> (`~/Library/Application Support/CameraAI`). El servidor y el envío son trabajo nuevo; la sección 9 es una
> **propuesta** de contrato, no algo implementado.

## 1. Convenciones generales
- **Tiempo:** `ts` = segundos Unix (float), UTC. Cuando es un registro de ventana, `ts` es el **fin** de la ventana.
- **Identificadores:** `camera_id` y `zone_id` son enteros **locales de cada instalación** (no son únicos globalmente).
  Hoy no existe `site_id`/`agent_id`; el servidor necesitará uno (ver sección 9).
- **Coordenadas:** normalizadas 0–1 respecto al fotograma (origen arriba-izquierda).
- **Persona** = detección de cuerpo (YOLOX). Su posición es el **centro de la base de la caja** (pies).
- Los datos son **agregados y anónimos**. No hay identificación de personas.

## 2. Qué NO se guarda (ni se enviará)
Imágenes ni video, audio, transcripciones, vectores o plantillas faciales, datos por persona, identificadores de
personas, credenciales de cámaras. Las cajas por persona existen solo en memoria / último instante (`ai_latest`) y
**no forman parte** de lo que debe viajar al servidor.

## 3. Conteo total por cámara — `ai_history`
Un punto cada **10 s** (`HISTORY_EVERY`), retención local **16 h** (hasta 7 días si aún no se envió; ver `ENVIO_AL_SERVIDOR.md`).

| Campo | Tipo | Significado |
|---|---|---|
| `camera_id` | int | Cámara |
| `ts` | float | Instante de la muestra |
| `count` | int | Personas contadas **después de aplicar zonas** |

Regla de zonas: "ignorar" gana a "contar". Si la cámara tiene zonas de conteo, solo cuentan las personas dentro de
alguna; si no, cuentan todas las no excluidas. Una persona en dos zonas cuenta en ambas, pero **una sola vez** en el total.

## 4. Historial por zona — `zone_history` (el dato más rico)
Un registro por zona cada `interval` segundos (configurable **10–600 s**, por defecto 60). Retención local **16 h**.
Solo se registran zonas de tipo `count` con "Guardar historial" activado.

| Campo | Tipo | Significado |
|---|---|---|
| `camera_id`, `zone_id` | int | Claves |
| `zone_name` | text | Nombre en el momento del registro (puede cambiar luego) |
| `ts` | float | Fin de la ventana |
| `interval` | int | Intervalo configurado (s) |
| `data` | JSON | Ver abajo |

`data` (promedios de la ventana, **no** conteos acumulados):
```json
{
  "samples": 6,            // fotogramas analizados en la ventana
  "window": 60.2,          // duración real (s)
  "avg": 2.333,            // promedio de personas presentes en la zona
  "min": 1, "max": 4,      // mínimo / máximo de personas simultáneas
  "gender": {"F": 1.0, "M": 0.833, "?": 0.0, "sin_rostro": 0.5},   // solo si "Sexo" está activo en la zona
  "age":    {"0-20": 0.2, "21-40": 1.0, "41-60": 0.5, "61-80": 0.3, "81-100": 0.0, "sin_rostro": 0.333}, // solo si "Edad" activa
  "cross":  {"F|21-40": 0.667, "M|41-60": 0.5, "sin_rostro": 0.333} // solo si Sexo y Edad están activos
}
```
Detalles importantes para estadísticas:
- Cada valor de `gender`/`age`/`cross` = **promedio de personas presentes** de esa categoría durante la ventana
  (la suma de las categorías ≈ `avg`). Es **ocupación promedio**, NO visitantes únicos ni entradas/salidas.
- Para unir ventanas (horas, días) pondere por `samples` (así lo hace `merge_records` en `zones.py`).
- Categorías de sexo: `F`, `M`, `?` (confianza < 0,65), `sin_rostro` (persona detectada sin rostro fiable).
- Categorías de edad: ver «Rangos de edad» más abajo. En `cross` la clave es `"<sexo>|<rango>"` (por ejemplo
  `F|21-40`, `?|41-60`) o solo `sin_rostro`.
- Las claves `gender`/`age`/`cross` **faltan** si esa opción no está activa en la zona (no son cero).
- Sexo y edad son **estimaciones aproximadas** (rostros < 24 px no se estiman); no usarlas como dato exacto.
- Una zona borrada elimina su historial; editar una zona conserva su `zone_id` y su historial.

### Rangos de edad (vigentes desde el cambio a rangos fijos)
Etiquetas exactas, en este orden: **`0-20`, `21-40`, `41-60`, `61-80`, `81-100`** (más `sin_rostro`).

| Etiqueta | Edad estimada (años, redondeada) |
|---|---|
| `0-20` | ≤ 20 |
| `21-40` | 21 a 40 |
| `41-60` | 41 a 60 |
| `61-80` | 61 a 80 |
| `81-100` | ≥ 81 |

- **Cómo se asigna:** el modelo estima una edad en años por rostro; se redondea al año (20,4 → `0-20`; 20,6 → `21-40`)
  y se asigna el rango. La edad exacta **no se guarda**: solo sale la etiqueta del rango.
- **Fiabilidad:** el modelo (Intel `age-gender-recognition-retail-0013`) se entrenó con adultos (~18–75 años).
  `21-40` y `41-60` son los más fiables (error típico de 6–8 años, así que hay cruces entre rangos vecinos);
  `61-80` es aceptable; `0-20` (niños y adolescentes) y `81-100` (el modelo casi nunca estima por encima de ~75–80)
  **son poco fiables**: interprételos como indicativos y no como cifras exactas.
- **Ordenamiento:** el orden alfabético de las etiquetas coincide con el orden de edad, el agente ya las devuelve
  ordenadas; para gráficas use el orden de la tabla.
- **Datos anteriores al cambio:** antes se usaban `<25`, `25-34`, `35-44`, `45-54`, `55+`. Esos rangos no se pueden
  convertir. Al actualizar, el agente **elimina la parte de edad (`age` y `cross`) de los registros antiguos** de
  `zone_history` y vacía `ai_demo_history`; conteos (`samples`, `avg`, `min`, `max`) y `gender` se conservan.
  Por tanto, un agente actualizado **nunca** entrega rangos antiguos desde su base local.
- **Qué debe hacer el servidor:** aceptar únicamente las cinco etiquetas nuevas. Si en algún momento recibe una
  etiqueta distinta (un agente sin actualizar que envía `<25`, `25-34`…), no debe mezclarla con los rangos nuevos:
  guárdela aparte o rechácela. Conviene fijar en el contrato un campo de versión (por ejemplo `age_scheme: "20y-v1"`)
  para poder cambiar los rangos otra vez sin ambigüedad; **hoy los registros no lo traen**.

## 5. Demografía por cámara (instante) — `ai_demo_history`
Solo si la cámara tiene edad/sexo activado (`ai_demo`). Un punto cada 10 s, retención **16 h**.
`resumen` (conteos del instante, sin datos por persona):
```json
{"F": {"21-40": 1, "41-60": 2}, "M": {"0-20": 1}, "?": 0, "sin_rostro": 1}
```
Las claves de edad dentro de `F` y `M` usan los mismos rangos de la subsección anterior.
Es un resumen por **cámara** (no por zona). Si el servidor recibe el historial por zona (sección 4), este es redundante.

## 6. Mapa de calor — `ai_heat`
Acumula **persona-segundos** por celda en una cuadrícula **32 columnas × 18 filas**.
| Campo | Significado |
|---|---|
| `camera_id` | Cámara |
| `bucket` | Inicio de cubeta (epoch s, cubetas de **600 s**) |
| `cells` | JSON `{"<índice>": persona_segundos}`; `índice = fila*32 + columna`; solo celdas con valor |

Retención local **16 h**. Suma las cubetas de una ventana para obtener el mapa; la cuadrícula es relativa al
fotograma, así que mapas de cámaras distintas no son comparables entre sí sin la zona/escena.

## 7. Palabras detectadas en el audio — `kw_events` (solo eventos)
Función opcional, apagada por defecto, con consentimiento. **Se guarda solo el evento, nunca audio ni texto.**

| Campo | Tipo | Significado |
|---|---|---|
| `camera_id` | int | Cámara |
| `ts` | float | Fin del enunciado reconocido (no el instante exacto de la palabra) |
| `word` | text | Palabra/frase **de la lista configurada** (normalizada, sin acentos) |
| `cat` | text | `mal_sonante` (lista básica) o `personalizada` (lista del usuario) |
| `conf` | float | Confianza del reconocimiento (0–1; mínimo aceptado 0,5) |

Retención local **16 h**. Puede haber varios eventos con la misma `ts` si el audio es continuo. Precisión limitada
(audio de cámara a 8 kHz): úselo como indicador, no como prueba. **Dato sensible**: no cruzarlo con identidad de personas.

## 8. Metadatos de contexto (sin credenciales)
- **Cámara** (`cameras`): `id`, `name`, `brand`, `model`, `kind`, `width`, `height`, `video_codec`, `audio_codec`,
  banderas `ai_enabled`, `ai_demo`, `kw_enabled`. **Excluir** `ip`, usuario, clave y rutas RTSP si no son necesarias.
- **Zona** (`zones`): `id`, `camera_id`, `name`, `kind` (`count`|`ignore`), `points` (polígono 3–60 vértices, 0–1),
  config: `gender` (bool), `age` (bool), `store` (guardar historial, bool), `interval` (10–600), `color` (`#rrggbb`).
  Máx. 20 zonas por cámara.
- **Palabras** (`kw_config`): lista de palabras y si usa la básica (opcional enviar; es configuración, no evento).

## 9. Contrato de envío (IMPLEMENTADO en el agente, T-043)
> El agente ya envía según el contrato `schema_version = 1` del servidor; detalle en `docs/ENVIO_AL_SERVIDOR.md`.
> Configuración local (`settings`, `GET/PUT /api/settings`): `site_name`, `server_host` (IP o nombre, puerto opcional; vacío = no enviar),
> `server_https`, `backup_minutes` (5–1440), `send_keywords` (apagado por defecto) y la API Key (cifrada, nunca expuesta).
> Las zonas con edad llevan `age_scheme: "20y-v1"`.
> Lo que sigue es la propuesta original, conservada como referencia; manda el contrato del servidor. `site_name` es un nombre legible, no un identificador único:
> el servidor debe asignar su propio `site_id`.
- Sobre: `{ "schema_version": 1, "site_id": "...", "agent_id": "...", "sent_at": <ts>, "events": [ ... ] }`.
- Cada evento con `event_id` único e idempotente (p. ej. `agent_id:tabla:id`), `type`
  (`count`, `zone_history`, `heat_bucket`, `keyword`), `camera_id`, `ts` y el payload de las secciones 3–7.
- Transporte: el agente **empuja** por HTTPS (`POST /v1/ingest`, lotes) con cola local y reintentos; el servidor
  no necesita acceso a la red del cliente. Token por sitio, revocable.
- El servidor debe: deduplicar por `event_id`, guardar en UTC, aplicar su propia retención, y **rechazar** campos
  desconocidos de tipo imagen/audio/texto.

## 10. Reglas legales y de privacidad que el servidor hereda
- Edad/sexo y palabras en audio son **opt-in por cámara/zona**; el agente solo debe enviar lo que esté activado.
- Activarlos con un cliente exige aviso, base legal y consentimiento según su país (tarea T-005, **abierta**).
- Sin reconocimiento facial ni identificación. Definir retención en el servidor por cliente y permitir su borrado.
- Cifrado en tránsito (TLS) y en reposo; acceso por roles; auditar consultas a datos sensibles (palabras).

## 11. Cosas a decidir con el equipo del servidor
1. `site_id`/`agent_id` y alta de sitios (el agente aún no los tiene).
2. Qué tablas se envían (recomendado: `zone_history`, `ai_history`, `ai_heat`, `kw_events`) y con qué retención.
3. Zona horaria del cliente para agrupar por hora/día. El agente guarda y envía todo en UTC; su ajuste «Franja horaria» (Configuración) solo cambia cómo se muestran las horas y los CSV **en el equipo** y **no viaja** en el contrato (los eventos rechazan campos extra). Si el servidor la necesita, hay que acordar un campo nuevo en el contrato.
4. Cómo identificar la versión de los rangos de edad (`age_scheme`) y qué hacer con agentes sin actualizar.
5. Estadísticas esperadas (ocupación por hora, picos, perfil demográfico, mapas de calor, alertas por palabras) para
   confirmar que el nivel de agregación actual alcanza (no hay entradas/salidas ni visitantes únicos).
