# Equipo de agentes — CameraAI

Equipo de 7 agentes con una sola responsabilidad cada uno. Basado en
`EQUIPO_AGENTES_UNIVERSAL.md`, adaptado a CameraAI (Servitecsa).

| Agente | Rol en una frase | Modelo | Herramientas |
|---|---|---|---|
| `po` | Decide qué fase/objetivo toca y qué agente actúa después | sonnet | Read, Grep, Glob, Edit (solo `TASKS.md`) |
| `arquitecto` | Define y audita atomicidad, reutilización y seguridad | opus | Read, Grep, Glob, Write, Edit (solo docs de arquitectura) |
| `planificador` | Convierte un objetivo en tareas atómicas validadas | sonnet | Read, Grep, Glob, Write, Edit (solo `TASKS.md`) |
| `ux-ui` | Construye pantallas y componentes | sonnet | Read, Grep, Glob, Write, Edit, Bash |
| `codificador` | Implementa lógica de backend/datos/integraciones | sonnet | Read, Grep, Glob, Write, Edit, Bash |
| `qa` | Prueba contra el criterio de aceptación; no corrige | sonnet | Read, Grep, Glob, Bash |
| `documentador` | Documenta solo lo que QA verificó | sonnet | Read, Grep, Glob, Write, Edit (solo `docs/`) |

Las restricciones "solo X" de la tabla las imponen las instrucciones de cada
agente, no la herramienta: la plataforma no limita rutas.

## Flujo

```
PO (objetivo + alcance)
  └─▶ Arquitecto (solo si hay patrón nuevo o duda de diseño)
        └─▶ Planificador (tareas validadas)
              ├─▶ UX/UI        ─┐  (en paralelo si son independientes)
              └─▶ Codificador  ─┘
                    └─▶ QA
                          ├─▶ falla → vuelve al responsable
                          └─▶ pasa  → Documentador → PO (cierra y decide el siguiente)
```

## Regla de despacho
Ningún agente invoca a otro. Cada uno **termina su turno** con el bloque de
traspaso y la sesión principal decide a quién invocar.

## Formato de traspaso
```
Próximo agente: <po|arquitecto|planificador|ux-ui|codificador|qa|documentador>
Objetivo: <una frase concreta y verificable>
Entradas: <qué debe leer primero>
Criterio de aceptación: <cómo se sabe que terminó bien>
Tareas relacionadas: <ids de TASKS.md>
```
QA añade `Qué se probó` / `Qué se esperaba` / `Qué ocurrió` o `Evidencia`.
Codificador y UX/UI añaden `Cómo probarlo`.

## Tablero
`TASKS.md`: `pending → in_progress → blocked → done → verified`.
Solo PO y Planificador crean tareas o pasan a `blocked`; solo Codificador y
UX/UI pasan a `done`; solo QA pasa a `verified`, con evidencia.

## Estándares transversales
- **Atomicidad**: una función/tarea hace una sola cosa verificable.
- **Reutilización**: buscar antes de crear; patrones repetidos en un módulo compartido.
- **Seguridad**: entradas validadas; credenciales fuera del repo y de logs/reportes
  (URL RTSP enmascaradas); cuentas de cámara de solo lectura; un secreto en un diff
  es rechazo automático; datos biométricos con base legal documentada.
- **Verificación con evidencia**: solo QA marca `verified`, con salida real adjunta.

Reglas específicas del proyecto: `CLAUDE.md`.
