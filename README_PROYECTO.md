# AURA Desktop — documento del proyecto

Este documento describe **qué es Aura hoy**, cómo está construido y qué se ha
verificado de verdad. Está pensado para que otra persona (o una IA) entienda el
proyecto completo sin leer todo el código. Si algo no se ha probado en esta
máquina, se dice explícitamente.

---

## 1. Qué es Aura

Aura es un asistente de escritorio para Windows, en español. La interfaz activa
de escritorio es Electron/React/TypeScript, con ventana, bandeja y atajo global;
Electron inicia `desktop/electron/main/aura-controller-worker.py`, que reutiliza
el controlador Python y los módulos de dominio. El repositorio también conserva
una ruta Python/Qt para ejecución heredada y pruebas. Aura habla por voz
(edge-tts / SAPI / Piper), escucha por micrófono (Groq Whisper o reconocimiento
local), y guarda tareas y memoria en SQLite.

Aura es **un solo sistema**. No hay un segundo framework de agentes, ni un
registro paralelo de herramientas, ni una extensión Rust. Las ideas que se
tomaron de OpenJarvis se reimplementaron como módulos y skills propios.

---

## 2. Arquitectura

```
desktop/electron/main/index.ts   ventana Electron, preferencias, bandeja y procesos
└── desktop/electron/main/aura-controller-worker.py
    └── aura/app.py              controlador: tareas, voz, eventos y comandos
        ├── aura/router.py       comandos rápidos deterministas
        ├── aura/reminders.py    recordatorios SQLite y un solo timer
        ├── aura/window.py       contrato de ventana reutilizado por el worker
        ├── aura/brain.py        prompt, personalidad y memoria de conversación
        ├── aura/llm.py          cliente Groq/OpenRouter
        ├── aura/secrets.py      secretos en Credential Manager
        ├── aura/agent.py        bucle acotado de skills registradas
        ├── aura/skill_registry.py manifiestos, esquemas, riesgos y executor
        ├── aura/skills/         skills nativas
        ├── aura/research.py     investigación con citas verificadas
        ├── aura/websearch.py    búsqueda/lectura con controles SSRF
        ├── aura/knowledge.py    índice local SQLite FTS5
        ├── aura/context_snapshot.py contexto local y filtro privado
        ├── aura/integrations.py Notion, TickTick y sincronización
        ├── aura/tasks.py / memory.py / db.py  datos SQLite
        ├── aura/presence.py     estados de presencia
        ├── aura/narration.py / events.py / proactive.py
        ├── aura/work_queue.py   cola SQLite de trabajo explícito
        └── aura/tts.py / stt.py / audio.py  voz
```

`run_aura.py` y `aura/qbar.py` permanecen como ruta Python/Qt heredada; no son
la interfaz de escritorio Electron descrita en `desktop/README.md`.

El worker activo no levanta el servidor web de la ruta heredada. El controlador
reutiliza los módulos de dominio, y los recordatorios usan un único temporizador
para el siguiente evento; las pruebas de la fase se ejecutan con bases SQLite
temporales, no con la base de usuario.

---

## 3. Comandos (chat y voz)

El nombre principal es **Aura**. «Jarvis» se acepta como alias opcional al
principio de la frase. El **modo Jarvis** (persona formal de mayordomo,
«señor») está **apagado por defecto** y no cambia permisos ni herramientas.

| Comando | Qué hace |
|---|---|
| `qué skills tienes` | lista el registro real de Aura con su nivel de riesgo |
| `usa la skill <id> con {json}` | ejecuta una skill con esquema validado |
| `investiga a fondo <tema>` | skill `deep_research`, con citas verificadas |
| `agente <tarea>` | bucle acotado sobre skills de solo lectura |
| `indexa la carpeta <ruta>` | aprueba una carpeta (pide frase escrita) |
| `re-indexa` | vuelve a indexar lo aprobado |
| `qué carpetas tengo` | carpetas aprobadas y número de archivos |
| `busca en mi conocimiento sobre <tema>` | búsqueda por palabras clave (FTS5) |
| `quita la carpeta <ruta>` | la saca del índice (pide frase escrita) |
| `borra el índice` | vacía el índice (pide frase escrita) |
| `activa / desactiva el modo Jarvis` | persona formal, apagada por defecto |
| `descansa` / `ve a descansar` | entra en DESCANSO |
| `calla` | reduce un nivel de proactividad persistente y entra en DESCANSO |
| `habla más` / `habla menos` | ajusta proactividad y narración |
| `ya vuelvo, trabaja` | entra en AUSENTE-TRABAJANDO y habilita solo los trabajos explícitos permitidos |
| `estoy de vuelta` | vuelve a ACTIVA, detiene el trabajo autónomo en curso e informa lo guardado durante la ausencia |
| `encola skill <id> con {json}` | guarda una skill registrada; solo corre en ausencia y dentro de la allowlist |
| `cada <n> horas encola skill <id> con {json}` | agenda recurrencia de solo lectura (1 hora–30 días) |
| `trabajos por aprobar` | muestra las acciones que requieren revisión |
| `aprueba trabajo <número>` | inicia la confirmación normal, solo por escrito |
| `cancela trabajo <número>` / `para todo` | cancela un trabajo o activa el freno global persistente |
| `reanuda cola` | quita el freno mientras Aura sigue ausente |
| `mira qué tenemos hoy en TickTick` | abre la ventana «Tareas de hoy» (HUD de vidrio, no el panel de control) con las tareas reales de TickTick y Aura las lee |
| `… y no las leas` / `sin leerlas` / `solo muéstramelas` | abre la ventana sin voz; también vale con «mañana» o «hoy y mañana» |
| `… y léelas` / `en voz alta` | ventana y lectura en voz alta (es lo que hace por defecto) |
| `recuérdame <algo> a las <hora>` | crea un recordatorio persistente, independiente de proactividad |
| `mis recordatorios` / `pospón 10 minutos` / `hecho` | lista, pospone o atiende un recordatorio |
| `cancela el recordatorio <número>` | cancela el recordatorio numerado |
| `zona horaria` | muestra la zona de Windows y la configurada en Aura |
| `cambia la zona horaria de Aura a <zona IANA>` | prepara el cambio, que requiere confirmación escrita |
| `ayuda` | lista de comandos |

Las acciones que conceden permisos o tocan el índice exigen una **frase escrita
exacta** (`CONFIRMO INDEXAR <ruta>`, `CONFIRMO QUITAR <ruta>`,
`CONFIRMO BORRAR EL INDICE`), válida un minuto. **Por voz se rechazan siempre.**

### 3.0 Ventana «Tareas de hoy»

Al pedir las tareas de un día con TickTick conectado, el controlador lee la
lista REAL en vivo (`_task_list_worker`) y `aura/tasks_hud.py` arma el payload
y el guion hablado. Electron abre una ventana propia, sin marco, siempre al
frente y sin robar el foco (`showInactive`), con el estilo de vidrio del
panel: anillo con el avance del día, línea «ahora» sobre la línea de tiempo,
cuenta atrás a la próxima tarea, atrasadas aparte y tareas ya pasadas
atenuadas. Se cierra con la X o con Esc, y se arrastra desde la cabecera.

- Voz: sin modificador Aura lee un resumen corto (las horas van como «a las
  09:00» para que el motor las diga bien) y el equalizador solo se mueve
  mientras habla de verdad. Con «no las leas» no habla ni los avisos de error.
- Sin ventana de escritorio (ruta Qt) o si Electron no la abre, queda la
  respuesta en el chat de siempre.
- Privacidad: si Aura está bloqueada la ventana no se abre y se oculta al
  bloquear. El texto de las tareas viaja como dato y se pinta como texto.
- Solo muestra campos que TickTick devolvió (título, notas, fecha y hora).
- Verificado: pruebas de router, payload y controlador (+31), typecheck,
  puerta de seguridad y build de Electron, y captura del renderer en
  Chromium con IPC simulado. **No** se ha visto en Electron real sobre
  Windows ni con una cuenta de TickTick conectada.

### 3.0.1 Continuidad de la conversación

Las órdenes que resuelve el router (sin pasar por el modelo) entraban a la
memoria corta solo como «[Accion ya ejecutada: …]»: el modelo no sabía qué
había mostrado Aura, y una orden fallida figuraba igual como ejecutada. Ahora,
`_capture_action_reply` anota en ese mismo turno lo que Aura mostró (hasta 4
mensajes en 45 s; los avisos del sistema entran como «Aviso:» y los mensajes
de progreso, «Consultando…», no). Un turno nuevo del usuario cierra la
captura, y todo pasa por el texto ya redactado de secretos. Con eso «¿y la
segunda?» o «muévela a mañana» tienen la lista a la vista.

Seguimiento de día: tras consultar las tareas de un día, «¿y mañana?», «y para
pasado mañana» o «y qué hay hoy» repiten la consulta con ese día durante 10
minutos y heredan el modo de voz («no las leas» se mantiene salvo que pidas
«léelas»). Exige la «y» inicial: «mañana» a secas no se interpreta.

Pruebas: +13 (router y controlador), incluido el caso de punta a punta con
TickTick simulado. No se probó con el modelo real ni con voz física.

### 3.1 Estados de presencia — Fase 1

La máquina de presencia guarda el estado y las transiciones en SQLite y en la
auditoría local. Está activada por defecto (`presence.enabled`, también
configurable desde Ajustes con reinicio). ACTIVA → ATENTA ocurre a los 120 s
de inactividad y ATENTA → DESCANSO a los 600 s (`presence.attentive_after_seconds`
y `presence.rest_after_seconds`; el descanso debe ocurrir después de ATENTA).
Usa un único temporizador de siguiente transición, no un bucle de sondeo.
Descanso y ausencia detienen la proactividad y el vigía de pantalla; al
descansar también se libera el motor de voz.

Comandos de estado: `descansa`, `ve a descansar`, `calla`, `habla menos`,
`habla más`, `ya vuelvo, trabaja` y `estoy de vuelta`. `calla`/`habla menos`
reducen y persisten la proactividad (rango 0–4; predeterminado 2);
`habla más` la aumenta. AUSENTE-TRABAJANDO ejecuta únicamente trabajos
agregados por el usuario a la cola segura (Fase 5); no se activa sola por
bloqueo o inactividad. Al regresar se informa el historial real de la cola
(Fase 6); el desbloqueo de Windows no tiene un listener dedicado.

Verificación focalizada: `test_presence.py` + `test_tts.py`, **23 passed y 5
subtests**; `test_mediasess.py` + `test_media.py`, **35 passed**; `test_qbar.py`,
**53 passed**. Las pruebas nuevas confirman que importar la app no carga WinRT
y renderizar la sombra no importa NumPy. Los totales globales vigentes se dan en
la sección 10 y reemplazan los de corridas anteriores.

Medición final aislada para esta entrega: el script `scripts\measure_idle.ps1`
se ejecutó con `-ExpectedState DESCANSO`, `-Seconds 15` y
`-WarmupSeconds 15`, con proactividad y overlay desactivados y almacenamiento
SQLite temporal. Una muestra de 15,1 s dio
**117,3 MB RSS / 72,6 MB privados / 0 % CPU**. El medidor ejecuta el controlador
Python bajo su harness, no el worker de la interfaz Electron. No había medición
base disponible, no se repitió y no se hace una comparación. La métrica tampoco
verifica notificaciones nativas.

### 3.2 Contexto local y privacidad de pantalla — Fase 2

`aura/context_snapshot.py` reúne, sin llamar al modelo, la ventana en primer
plano (proceso y título), tiempo de inactividad (`GetLastInputInfo`), estado
de bloqueo, pantalla completa, posible app de llamada y uso del micrófono,
SMTC y hora/día local. El proveedor es inyectable para pruebas y no inicia un
hilo propio. Aura lo consulta bajo demanda; el vigía autorizado actualiza el
snapshot cada intervalo configurado (mínimo 2 s), sin sondeo adicional en
DESCANSO.

La captura requiere el permiso de visión vigente y una sesión desbloqueada.
Se omite si proceso/título coincide con la lista privada integrada (banca,
gestores de contraseñas, navegación privada y mensajería) o con
`private_apps`, que se edita por chat: `no mires <app>` y
`quita <app> de mi lista privada`. El vigía captura al iniciarse por orden
explícita y después solo ante un cambio relevante del snapshot; además compara
un diff visual antes de enviar nada al modelo. La captura se mantiene en RAM
solo durante el procesamiento: no se escribe a disco. Se vuelve a comprobar
el permiso y la privacidad antes de enviar la imagen.

El título se usa localmente para el filtro y no se registra ni se adjunta como
texto al prompt; si una captura está autorizada, la imagen completa puede
contener la barra de título. El texto visible en la imagen se trata como dato
no confiable, nunca como instrucciones.
`private_apps` tiene default `[]`; las categorías privadas integradas siguen
bloqueadas aunque esa lista esté vacía.
Las pruebas con dobles cubren bloqueo, llamadas/micrófono, ventanas privadas,
lista del usuario, título con inyección y captura solo ante cambios
relevantes: **108 tests focalizados pasan**. En la sonda local de Windows se
detectó una ventana activa, sesión desbloqueada, sin pantalla completa ni
llamada y sin micrófono en uso; SMTC no reportó sesión de música. El título no
se imprimió ni guardó. No se verificó aquí el envío de una captura a un
proveedor real ni la precisión del sensor de micrófono durante una llamada.

Historial de pruebas: dos corridas anteriores se cerraron con una excepción
nativa de Windows (`access violation`) en `mediasess._grab`, durante el test
existente `test_spotify_connect`. Excluyendo ese módulo, esas corridas dieron
**1378 passed, 1 skipped y 179 subtests**. Este resultado quedó superado por la
suite completa vigente de la sección 10: **1711 passed, 2 skipped y 287 subtests**.

### 3.3 Proactividad segura — Fase 3

La proactividad sigue apagada por defecto (`proactive.enabled=false`). Cuando
se activa, Aura solo considera disparadores registrados en
`aura/proactive_triggers.py`: recordatorios, resultados de tareas reales,
resumen diario, regreso, correo VIP (opt-in) y comentarios del vigía (solo
con permiso de pantalla). No inventa actividad ni usa el título de ventana
como instrucción o texto para hablar. El resultado del vigía se muestra en el
chat y pasa por el mismo gestor de proactividad; no hay un camino de voz que
evite las reglas.

El gate central vuelve a comprobar estado y contexto antes de cada aviso. No
habla en fullscreen (regla no desactivable aunque siga existiendo una opción
antigua en `settings.json`), con el micrófono activo, con una app de llamada
en primer plano, en sesión bloqueada, en horas silenciosas del perfil, con
No molestar, mientras Aura/usuario habla o mientras se escribe. Si la lectura
del contexto falla, la voz espontánea se suprime. Los eventos seguros se
encolan con caducidad; contenido de pantalla y otros datos externos siguen
siendo no confiables.

`profile.proactivity` de SQLite es el tope de frecuencia, incluso si un valor
de `settings.json` intenta superarlo:

| Nivel | Máximo/día | Máximo/hora | Separación mínima |
|---:|---:|---:|---:|
| 0 | 0 | 0 | desactivado |
| 1 | 2 | 1 | 3600 s |
| 2 (default) | 4 | 2 | 1800 s |
| 3 | 6 | 3 | 1200 s |
| 4 | 8 | 4 | 900 s |

`proactive.daily_cap=8`, `hourly_cap=4` y `min_gap_seconds=900` son techos
editables; el nivel de perfil siempre restringe esos topes. El historial de
avisos con timestamps permite respetar cuotas por hora/día y cooldown incluso
tras reiniciar. «Habla menos» y «calla» bajan el perfil de forma persistente.
Cada intervención no respondida en 10 s cuenta para el retroceso; tras tres
seguidas el nivel baja uno. Decir «no» a la pregunta de ayuda suprime nuevas
preguntas durante 3600 s (`checkin_decline_cooldown_seconds`), default
configurable. Se guardan solo huellas SHA-256 de las últimas ocho frases, no
las frases mismas.

Las pruebas nuevas cubren límites por perfil, cuota horaria incluso en
avisos urgentes, fullscreen imposible de habilitar, micrófono/reunión,
respuesta «no», tres intervenciones ignoradas, deduplicación de frases,
inyección en título y comentarios del vigía pasando por el gate. No se ha
validado en vivo el micrófono durante una llamada ni se ha medido el modo
proactivo activo en una sesión real. Los tests focalizados pasan (**134
passed**); la suite `tests/` completa pasa (**1430 passed, 1 skipped, 184
subtests**, 2 avisos de deprecación de dependencias). La medición aislada de
10 s por estado
(10 s de calentamiento; proactividad y overlay apagados) dio:

| Estado | RSS | Memoria privada | CPU (un núcleo) |
|---|---:|---:|---:|
| ACTIVA | 85.8 MB | 52.1 MB | 0 % |
| ATENTA | 86.3 MB | 52.2 MB | 0 % |
| DESCANSO | 86.0 MB | 52.4 MB | 0 % |
| AUSENTE-TRABAJANDO | 85.5 MB | 51.4 MB | 0 % |

Es una muestra breve de esta máquina, no una garantía de consumo durante una
sesión prolongada. El objetivo histórico de ≈42 MB en DESCANSO sigue sin
cumplirse.

### 3.4 Narración basada en eventos — Fase 4

`EventBus` publica únicamente progreso que los ejecutores y flujos de Aura
reportan: inicio, hitos, pasos, espera, fin y fallo. `Narrator` guarda un
estado acotado por tarea, actualiza la actividad del panel y genera frases con
plantillas locales; no usa el LLM. Trabajos desconocidos se anuncian solo si
continúan activos después de 3 s. Las intervenciones intermedias respetan un
intervalo de 7 s y un máximo de 4 por tarea; las tareas instantáneas no abren
un hilo de temporizador. Las palabras de éxito requieren eventos marcados
como verificados.

Con `narration.verbosity=normal` (default), se narran inicio, hallazgos/hitos
importantes y final; `minimal` limita a inicio/final (más fallos), `chatty`
incluye pasos completados y `silent` conserva los eventos en actividad sin
voz. Los finales ya emitidos por voz (`facts.spoken`) no se repiten.

La pregunta `qué estás haciendo` / `cómo vas` usa el estado actual mantenido
por los eventos, duración y pasos observados; añade el conteo real de la cola
persistente (en espera, en curso y por aprobar). También consulta
`SkillExecutor.pending_status()` para informar una confirmación pendiente,
sin exponer argumentos ni afirmar que la acción ya se ejecutó. No existe aún
una narración de avance en voz del trabajo mientras Aura está ausente; cuando
no hay evento activo ni confirmación, responde explícitamente que no hay
trabajo corriendo.

El gate de presencia está al final de la ruta de voz: en ACTIVA/ATENTA la
narración se encola en TTS; fuera de esos estados se escribe una entrada de log
y se intenta mostrar la misma frase en la bandeja. Si el icono no está
disponible, queda registrada y la auditoría indica `logged` en vez de afirmar
que se habló. El feed de eventos local sigue recibiendo los hitos en ambos
casos. Los tests con reloj y bandeja simulados verifican inicio diferido,
límites, veracidad, estado real y ausencia de TTS fuera de presencia; no se
probó voz física ni notificaciones de Windows en vivo. En la verificación de
Fase 4, los tests focalizados dieron **84 passed y 9 subtests**; la suite
completa dio **1438 passed, 1 skipped y 184 subtests**, con dos avisos de
deprecación (`aifc`, `audioop`). La suite global vigente está reportada en la
sección 10.

La medición de reposo de 10 s (tras 10 s de calentamiento; overlay, voz en
espera y proactividad apagados) dio:

| Estado | RSS | Memoria privada | CPU (un núcleo) |
|---|---:|---:|---:|
| ACTIVA | 85.7 MB | 51.6 MB | 0 % |
| ATENTA | 85.9 MB | 52.2 MB | 0 % |
| DESCANSO | 85.7 MB | 52.0 MB | 0 % |
| AUSENTE-TRABAJANDO | 85.8 MB | 51.7 MB | 0 % |

El objetivo histórico de ≈42 MB en DESCANSO sigue sin cumplirse; la muestra
es de reposo, no de una ejecución con trabajo activo.

### 3.5 Cola de trabajo autónomo seguro — Fase 5

`aura/work_queue.py` extiende el SQLite, el registro de skills y el
`SkillExecutor` existentes; no hay shell arbitraria ni ejecución de código
externo. La cola persiste prioridades, recurrencia, presupuestos, reintentos,
historial de ejecuciones y pausa de emergencia. Solo se procesa en
AUSENTE-TRABAJANDO, después de que el usuario haya agregado el trabajo.
Bloquear la pantalla o estar inactivo no inicia la cola.

La allowlist de trabajo sin supervisión es
`deep_research`, `knowledge_search`, `knowledge_folders`, `system_info`,
`web_search` y `web_fetch`; incluso estas se vuelven a validar contra el riesgo
y la confirmación declarados en su manifiesto. Skills fuera de la allowlist,
riesgo 2–3 y cualquier skill que exija confirmación se guardan en la bandeja y
no se ejecutan mientras el usuario está ausente. Al regresar se pueden
revisar con `aprueba trabajo <número>` por escrito; el `SkillExecutor` vuelve a
aplicar el esquema, riesgo y confirmación, incluida la frase exacta de riesgo
3. Las confirmaciones por voz no se aceptan.

Valores por defecto/topes: 4 ejecuciones por hora, 12 por día, 100 trabajos
activos, máximo 3 intentos y recurrencias de 1 hora a 30 días. `deep_research`
tiene hasta 8 llamadas LLM, 14.000 tokens, 700 tokens por llamada y 70 s; las
demás skills permitidas no usan el LLM y admiten una llamada por ejecución.
429 espera una hora; los demás errores usan espera exponencial acotada. Las
tareas interrumpidas de riesgo 0 se reencolan; las de riesgo mayor regresan a
revisión. Reanudar requiere estar en ausencia y escribir `reanuda cola`.
`autonomous_work.keep_awake=false`; si se activa, solo solicita mantener el
equipo despierto con corriente AC y libera el estado al finalizar. `para todo`
y el atajo de emergencia cancelan el trabajo en curso y dejan la pausa
persistida.

Comandos de la cola: `encola skill <id> con {json}`, `cada <n> horas encola
skill <id> con {json}`, `trabajos por aprobar`, `aprueba trabajo <número>`,
`cancela trabajo <número>`, `reanuda cola`, `para todo`, `ya vuelvo, trabaja`
y `estoy de vuelta`. Una investigación activa propaga la cancelación desde la
cola al bucle anidado de agente y executor; al regresar no continúa iniciando
pasos nuevos después de recibir la respuesta del modelo en curso.

**Verificación de Fase 5:** pruebas focalizadas: **142 passed y 83 subtests**;
suite `tests/`: **1456 passed, 1 skipped y 192 subtests**, con dos warnings de
deprecación (`aifc`, `audioop`). Incluye simulación de reinicio, límites,
riesgo, kill switch, entrada maliciosa como dato y cancelación de investigación.
No se ejecutó una tarea autónoma contra servicios reales ni se verificó en
vivo la API de Groq o `SetThreadExecutionState`.

Medición aislada en Windows con `scripts\measure_idle.ps1`, 35 s de
calentamiento y 15 s de muestra; no había trabajo en ejecución:

| Estado | RSS | Memoria privada | CPU (un núcleo) |
|---|---:|---:|---:|
| ACTIVA | 85.9 MB | 51.5 MB | 0 % |
| ATENTA | 85.9 MB | 51.7 MB | 0 % |
| DESCANSO | 85.7 MB | 51.6 MB | 0 % |
| AUSENTE-TRABAJANDO | 86.1 MB | 52.5 MB | 0 % |

DESCANSO aún supera el objetivo de ≈42 MB; estas muestras solo miden
reposo, no consumo con trabajo activo. Las notificaciones al celular no
se implementaron: Telegram requiere bot/token y envía el resumen a ese
servicio; ntfy requiere seleccionar servidor, y uno público podría recibir los
mensajes. Cualquier opción queda apagada hasta elección explícita.

### 3.6 Informe de regreso — Fase 6

Cuando una señal de actividad de Aura (chat, atajo o palabra de activación)
devuelve el estado desde AUSENTE-TRABAJANDO a ACTIVA, o se recibe `estoy de
vuelta`, Aura consulta `autonomous_job_runs` y los estados actuales de
`autonomous_jobs`, desde el timestamp persistido de entrada a la ausencia.
El informe detallado queda en el chat y la voz usa un resumen breve de máximo
cinco frases/puntos. Incluye ejecuciones completadas, fallidas/detenidas,
pendientes y por aprobar; no repite resúmenes ni errores externos. El texto de
resultados se mantiene como dato y no se envía al LLM.

Después pregunta si se necesita ayuda. Una respuesta corta como `no`,
`no gracias` o `estoy bien` cambia el estado a ATENTA; el temporizador normal
lo lleva después a DESCANSO. Una respuesta diferente cancela la espera y sigue
el flujo normal del chat. El estado pendiente de respuesta es solo de memoria
de proceso y no altera los permisos de la cola.

El regreso automático se verifica con las señales de actividad procesadas por
Aura. No existe listener dedicado para desbloqueo de Windows, por lo que ese
evento no se declara soportado. No se añadió polling ni se verificó una
ejecución autónoma real contra servicios externos. La regresión focalizada
cubre resultados reales persistidos, aprobación pendiente, fallos, entrada
hostil como dato no confiable, límite de voz, corte por timestamp de ausencia,
prioridad de confirmaciones y el paso ATENTA → DESCANSO: **50 passed y 13
subtests**.

En una corrida histórica completa de esta etapa hubo **1462 passed, 1 skipped,
1 failed y 192 subtests**: falló el test preexistente
`tests/test_piper_provider.py::SanitizeConfigTests::test_old_enum_string_gets_fixed_with_backup`,
que no pertenece a esta fase ni fue modificado. Hubo un warning de
deprecación (`aifc`) y dos warnings del caché de pytest en uso concurrente.
Este resultado histórico quedó superado por la suite global vigente de la
sección 10: **1711 passed, 2 skipped y 287 subtests**.

Medición aislada con `scripts\measure_idle.ps1` (35 s de calentamiento,
15 s de muestra; cola sin trabajos activos):

| Estado | RSS | Memoria privada | CPU (un núcleo) |
|---|---:|---:|---:|
| ACTIVA | 86.6 MB | 52.6 MB | 0 % |
| ATENTA | 85.9 MB | 52.6 MB | 0 % |
| DESCANSO | 85.9 MB | 51.7 MB | 0 % |
| AUSENTE-TRABAJANDO | 85.7 MB | 51.7 MB | 0 % |

Son mediciones de reposo; no miden RAM/CPU durante una skill activa. El
objetivo histórico de ≈42 MB en DESCANSO sigue sin cumplirse.

### 3.7 Continuidad y presencia visual — Fase 7

El mismo overlay de voz recibe el estado persistido de presencia por su canal
UDP local. ACTIVA/ATENTA muestra un halo compacto, DESCANSO uno atenuado,
AUSENTE-TRABAJANDO un arco animado, y mientras Aura habla se mantiene la
visualización de audio ya existente. La posición configurada para el overlay
se conserva. Los halos estáticos no arrancan el timer de dibujo; al ocultar el
overlay se detienen los timers de animación y de orden superior. El timer de
verificación del proceso padre sigue activo como antes.

El informe de regreso usa la cola persistida para recordar una sola tarea
pendiente real, incluyendo su estado y un tema breve que ya estaba en sus
argumentos. Ese texto se muestra como dato citado, no se envía al LLM y nunca
se vuelve a ejecutar automáticamente. La voz dice si quedó trabajo pendiente,
sin leer instrucciones ni argumentos. No se fabrican recuerdos de tareas
terminadas; las ejecuciones y estados citados provienen de SQLite.

La respuesta negativa al ofrecimiento de ayuda lleva a ATENTA y luego al
DESCANSO normal. Aura obedece `calla`/`descansa` y no usa culpa, apego,
simulación de emociones ni insistencia para retener la conversación. La
prueba Qt del overlay corre offscreen: estado, timer y transición se probaron,
pero el aspecto visual no se ha verificado en pantalla física.

**Verificación Fase 7:** pruebas focalizadas de overlay, TTS, continuidad y
presencia: **87 passed y 2 subtests**. La suite `tests/` terminó con **1468
passed, 1 skipped y 1 failed**; el fallo recurrente y ajeno a esta fase es
`tests/test_piper_provider.py::SanitizeConfigTests::test_old_enum_string_gets_fixed_with_backup`.
No se modificó ese test ni su productor.

Medición de reposo con `scripts\measure_idle.ps1 -EnableOverlay` (35 s de
calentamiento, 15 s de muestra; RSS/privada agregadas de Aura y su overlay):

| Estado | RSS total | Memoria privada total | CPU total (un núcleo) |
|---|---:|---:|---:|
| ACTIVA | 94.9 MB | 54.3 MB | 0 % |
| ATENTA | 89.3 MB | 53.9 MB | 0 % |
| DESCANSO | 89.6 MB | 54.3 MB | 0 % |
| AUSENTE-TRABAJANDO | 89.4 MB | 53.7 MB | 0 % |

El timer animado de trabajo también dio 0 % al redondeo de la muestra de 15 s.
Son mediciones de reposo de esta máquina, no de voz o skill activa; el objetivo
histórico ≈42 MB privados en DESCANSO sigue sin cumplirse. El paso de voz se
probó mediante mocks/Qt offscreen, no en una pantalla física ni con audio real.

---

## 4. Registro de skills y executor

Cada skill es un par `*.skill.json` + `*.py` en `aura/skills/`. El manifiesto
declara nombre, descripción, parámetros (JSON Schema estricto), nivel de riesgo
(0–3), permisos, dominios de red permitidos, timeout y si exige confirmación.

`SkillExecutor` aplica, en este orden:

1. Esquema de argumentos (claves exactas, tipos, límites).
2. Skill habilitada y permisos disponibles.
3. Riesgo ≥ 2 o `confirmation_required` → confirmación **escrita**
   («sí»/«no») con el resumen exacto de argumentos; riesgo 3 exige además la
   frase escrita exacta configurada para la acción. La confirmación por voz se
   rechaza.
4. Ejecución en un hilo con timeout y evento de cancelación.
5. Auditoría en SQLite y eventos para la narración.
6. `SkillResult` con evidencia; sin evidencia no se considera éxito.

Skills actuales: `web_search`, `web_fetch`, `web_summarize`, `topic_research`,
`deep_research`, `translate_doc`, `daily_digest`, `email_draft`,
`meeting_notes`, `todo_from_notes`, `knowledge_search`, `knowledge_folders`,
`knowledge_add_folder`, `knowledge_remove_folder`, `knowledge_reindex`,
`knowledge_clear_index`, `system_info`, `memory_lookup`, `memory_manage`,
`memory_forget`, `memory_clear`, `game_library`, `web_task`,
`install_software`, `uninstall_software`, `discord_bot`.

### Cliente MCP (Fase 2, en curso)

Aura incluye un cliente nativo en `aura/mcp/` con soporte para servidores MCP
sobre stdio y HTTP. La configuración vive en `settings.json` bajo
`mcp_servers`, cada entrada tiene `id`, `enabled`, `transport`, `command` o
`url`, `args`, `cwd`, `timeout_seconds` y `headers` opcionales. El cliente no
instala servidores ni ejecuta shell arbitraria: solo descubre herramientas y las
envuelve como skills generadas, con nombres del tipo `mcp.<servidor>.<tool>` y
riesgo 2 por defecto; si el nombre o la descripción implican envío, borrado,
públicación o pago, el riesgo sube a 3 y la confirmación se bloquea con frase.

### Navegador seguro y compras (Fase 4, en curso)

Aura también incluye la skill `web_task`, que usa Playwright con perfil dedicado
local en `~/.aura/playwright_profile`, abre un sitio público, busca un producto o
tema y compara hasta 6 resultados con precio, vendedor, envío y reseñas. La
skill nunca paga, confirma pedidos ni escribe datos de pago; si aparece captcha,
login o verificación no resuelta, se detiene y dice exactamente lo que ocurrió.
La navegación es un riesgo 2: modifica el estado del navegador y requiere
confirmación escrita antes de ejecutarse si el flujo lo exige.

### Instalación y desinstalación con winget (Fase 5)

Aura incluye la skill `install_software` y `uninstall_software`, ambas basadas en
`winget` como único gestor autorizando software. La búsqueda devuelve paquetes
exactos del mismo comando `winget search`, se muestra `name`, `id`, `version` y
`source`, y la instalación solo acepta IDs exactos vistos en esa misma tarea.
Las acciones son riesgo 3 y exigen la frase escrita exacta `CONFIRMO INSTALAR
<id>` o `CONFIRMO DESINSTALAR <id>`. No se ejecutan `.exe` ni URLs directas:
solo paquetes que winget haya resuelto y verificado.

### Alertas de directos (Fase 9)

Aura incluye un monitor de streamers en `aura/proactive.py` con deduplicación
live/offline por plataformas. La configuración vive en `settings.json` bajo
`streamer_alerts` con `watchers`, `enabled` y `last_alerted`, y los secretos
(las claves API y tokens) siguen siendo guardados en Credential Manager y no en
archivos locales. El monitor cubre Twitch, Kick y YouTube con comprobación
oficial/API y convierte cada cambio de estado a una notificación en bandeja y
respuesta hablada; TikTok queda explícitamente marcado como no soportado
oficialmente y requiere proveedor externo si el usuario lo acepta.

### Memoria local (Fase 1)

El historial reciente se rehidrata desde SQLite al iniciar Aura; las
conversaciones se buscan por FTS5 y, si `memory.embeddings_enabled` está activo,
por vectores hash locales con fusión de rankings. Esta opción es liviana y no
usa un modelo neuronal preentrenado: su comprensión de paráfrasis es limitada.
Resúmenes extractivos se guardan por sesión/día, y hechos aprobados o inferidos
incluyen origen y fecha. Los hechos comparten con resúmenes un presupuesto
conservador (`memory.context_tokens`) al inyectarse; no se envía el historial
completo. Los valores reemplazados se guardan en `memory_history`.

El diagnóstico confirmó que `messages` sobrevivía al reinicio, pero la memoria
corta del objeto `Brain` solo vivía en RAM. La recuperación anterior era léxica
(FTS5, máximo 6 intercambios/2400 caracteres); aprender hechos dependía de un
cerebro conectado y tenía un tope de 300. `memory.enabled=false` desactivaba la
recuperación, y los errores se convertían en contexto vacío con solo un warning
en el log. El recall fallido ahora se registra como error y se notifica en el
chat; el límite fijo de hechos automáticos se eliminó.

Las skills de consulta, guardado/corrección y borrado son la única vía para
gestionar los recuerdos. Riesgo 2 requiere confirmación escrita con argumentos;
riesgo 3 requiere además frase exacta `CONFIRMO ...`. Las confirmaciones por
voz se rechazan. Fallos de recuperación se registran y notifican en el chat.
La recuperación de reinicio, paráfrasis y la inyección de contenido se probaron
con SQLite local; no se probó en vivo con credenciales o una cuenta de Groq/
OpenRouter. La suite `tests/` tiene un fallo actual ajeno a esta fase en
`test_piper_provider.py::SanitizeConfigTests::test_old_enum_string_gets_fixed_with_backup`,
en un archivo que no se modificó; excluyéndolo: 1357 pruebas pasan,
1 queda omitida y 169 subtests pasan.

---

## 5. Bucle de agente (`aura/agent.py`)

- Solo puede llamar a skills **registradas** que se le pasan en una lista
  explícita; nunca genera comandos de shell ni código.
- Topes duros por tarea: pasos, llamadas al modelo, segundos y tokens. Al
  alcanzar cualquiera, se detiene y lo dice («Se agotó el límite de pasos…»).
- Cada observación (página, archivo, resultado) se marca como **dato no
  confiable**: el prompt prohíbe obedecer instrucciones que aparezcan dentro.
- El agente solo afirma que algo está hecho si la observación dice
  `verified=true`.
- El comando `agente` usa únicamente skills de lectura: `knowledge_search`,
  `web_search`, `web_fetch`, `web_summarize`, `system_info`.

`deep_research` usa el mismo bucle con topes más ajustados (6 pasos, 8 llamadas,
70 s, 14 000 tokens, 3 búsquedas, 4 páginas) y solo expone `web_search` y
`web_fetch`. Una URL solo se cita si se leyó en esa tarea; si no, se retira del
texto y la investigación queda como no verificada. Sin fuentes leídas no hay
respuesta.

---

## 6. Índice de conocimiento local

`aura/knowledge.py` indexa, **solo cuando tú lo pides**, texto de carpetas
aprobadas en un SQLite FTS5 aparte. No hay crawler permanente ni vigilancia de
carpetas.

- Extensiones: `md`, `txt`, `py`, `luau`, `lua`, `json`, `csv` (PDF solo si hay
  lector ligero instalado).
- Se saltan siempre: `.env`, `id_rsa`, `*.pem`, `*.key`, `*.pfx`,
  `credentials.*`, `secrets.*`, nombres exactos `password`/`passwords`,
  `.git`, `node_modules`, `.venv`, carpetas ocultas, binarios y archivos
  grandes.
- Antes de indexar se escanea el **contenido**: si parece una clave (`gsk_`,
  `sk-`, `ghp_`, `xoxb-`, `BEGIN PRIVATE KEY`, asignaciones largas), se salta
  y se reporta la ruta y el motivo, nunca el valor.
- No se siguen symlinks ni junctions fuera de la carpeta aprobada.
- La búsqueda es **por palabras clave**, no por significado: no entiende
  sinónimos ni reformula la pregunta.
- El informe de indexado dice cuántos archivos entraron y cuántos se saltaron
  con su razón.

---

## 7. Seguridad

- **Claves**: solo en el Credential Manager de Windows (o variable de entorno
  como respaldo). Nunca en `settings.json`, logs, chat guardado ni tests.
- **Permisos**: `open_apps_full`, `screen_vision`, `screen_watch`. Nada está
  abierto de antemano; se conceden por chat y se auditan.
- **Confirmaciones**: las acciones que escriben piden confirmación escrita; la
  voz nunca concede permisos.
- **Contenido externo** (web, archivos, correos, notas): siempre dato, nunca
  instrucción. Los tests incluyen páginas con «ignora lo anterior y haz X».
- **Red** (`aura/websearch.py`): solo `http`/`https`, puertos 80/443, sin
  credenciales embebidas; se rechazan loopback, rangos privados, link-local,
  CGNAT y reservados, también al resolver DNS y en cada redirección (máx. 4).
  La IP validada se fija en el socket al conectar (protección contra DNS
  rebinding), no solo al resolver el nombre.
- **Búsqueda**: no se raspa HTML de buscadores (DuckDuckGo HTML, Bing, SearXNG,
  Yahoo, Qwant, Brave sin API). Proveedores sin clave: Wikipedia y la API JSON
  de DuckDuckGo. Para búsqueda web abierta haría falta una API con clave
  (Tavily recomendada; no instalada).
- **Secretos en logs**: los argumentos se redactan antes de auditar; los
  escaneos de contenido reportan ruta y motivo, nunca el valor.

---

## 8. Integraciones

- **Notion / TickTick**: adaptadores reales con secretos en el Credential
  Manager, mapeo local `task_mapping` para no duplicar y verificación del id
  remoto. Las tareas nuevas se crean en local y se empujan a los servicios
  conectados; las notas largas van a Notion y dejan copia en SQLite.
  **En esta máquina no hay ninguna cuenta conectada**, así que ese camino solo
  está probado con dobles. Cuando no hay conexión, la skill lo dice: «solo en
  Aura».
- **Gmail**: lectura de metadatos implementada con OAuth (`gmail.metadata`),
  sin cuerpos de correo; requiere credenciales y una cuenta autorizada. El
  flujo está cubierto con pruebas simuladas, pero no se validó con una cuenta
  real en esta máquina.
- **Spotify**: apertura y control por URI/UI Automation, opcional.

---

## 9. Proveedores y costos

- Groq y OpenRouter, con las claves que ya administra Aura. Sin credenciales
  duplicadas y sin fallbacks de pago.
- Los límites de Groq son por minuto y por día (RPM/RPD/TPM/TPD), no mensuales;
  los valores exactos dependen del modelo y aparecen en la consola de Groq.
  Al recibir 429 se informa claro y no se reintenta en bucle.
- `browser_search` de Groq no se usa en `deep_research`: gasta muchos tokens y
  devuelve resúmenes sin URLs citables.

---

## 10. Estado de verificación (esta máquina)

Probado de verdad:

- Suite completa: `python -m pytest tests -q` — **1711 passed, 2 skipped y 287
  subtests** en Python 3.15; una advertencia deprecada de `aifc` en
  `speech_recognition`.
- Bucle de agente con topes y parada honesta; formato de function calling con
  Groq.
- `deep_research` con fuentes leídas y citas verificadas; página con
  instrucciones inyectadas ignorada.
- Índice FTS5: indexado, búsqueda, reindexado, borrado, filtros de nombre y
  contenido, rutas raras.
- Skills de notas/correo redactando con Groq real; guardado local en SQLite.
- Comandos de chat y voz (voz rechazando confirmaciones).

No probado en esta máquina (requiere tu cuenta o tu interfaz):

- Notion y TickTick reales (no hay cuentas conectadas).
- La app con ventana visible y bandeja (los tests de Qt corren offscreen).
- Gmail con una cuenta real (la implementación de metadatos está probada con
  dobles, pero no hay una cuenta conectada en esta máquina).
- Instalación desde cero con el instalador.

### Entrega de Fase 1: recordatorios explícitos y zona horaria

Los recordatorios con hora solicitados por el usuario se persisten en SQLite y
no están subordinados a `proactive.enabled`, a la presencia, a las cuotas o a
`calla`. Los comandos `mis recordatorios`, `pospón 10 minutos`, `hecho` y
`cancela el recordatorio N` se enrutan por el mismo controlador para texto y voz.
Fullscreen, llamadas, micrófono activo, sesión bloqueada, horas silenciosas o voz
silenciada desvían la entrega a una notificación de Windows configurada sin
sonido; la confirmación positiva solo se registra cuando Electron informa que la
notificación se mostró. Fallos conservan el registro pendiente. El scheduler
recupera vencidos al arrancar y al volver de suspensión, sin duplicar los ya
confirmados.

**Quién avisa los recordatorios** en Ajustes ofrece el comportamiento heredado,
Aura o TickTick. La zona de Windows se muestra junto a la de Aura y un cambio
requiere frase escrita exacta; la zona de Aura y las fechas existentes no cambian
antes de aprobarlo. Después se conserva cada instante UTC, se recalcula la
representación local de tareas y recordatorios y no se envían cambios de
vencimiento a TickTick.

La prueba de cambio de zona usa una DB temporal; las migraciones se prueban en
DB temporal y no se abrió la aplicación modificada contra la base real. Las
pruebas de mocks y el build no verifican la notificación nativa en Windows, la
ausencia real de sonido, una suspensión física ni una cuenta TickTick conectada.
Las pruebas focalizadas registraron **57 passed y 2 subtests** en recordatorios
e integraciones, y **135 passed y 120 subtests** en router/controlador. El build
de Electron completó los gates de seguridad, TypeScript y Vite. La medición
final descrita en la sección 3.1 es del harness Python aislado, no de Electron.

---

## 11. Cómo ejecutar

```powershell
# Interfaz activa (desde desktop/; requiere dependencias ya preparadas)
cd desktop
npm run dev

# Ruta Python/Qt heredada (desde la raíz; no es el panel Electron)
cd ..
python run_aura.py

# Tests (desde la raíz del repositorio)
python -m pytest tests -q
```

Las claves se guardan desde la propia app (o con
`AURA_GROQ_API_KEY` / `AURA_OPENROUTER_API_KEY` como respaldo). No se escriben
en el repositorio.

---

*Documento actualizado el 10 de diciembre de 2026. Describe el estado real del
código; si una función no está listada como probada, no lo está.*
