# AURA Desktop — asistente personal de voz para Windows

Asistente personal con identidad original, voz opcional y atajos rápidos.
El cerebro IA y la transcripción usan credenciales que aporta el usuario;
las tareas locales, el lanzador allowlisted y la voz SAPI siguen disponibles
sin contratar servicios de pago.

## Estado de capacidades

Cada fila indica su propio nivel de verificación; que una función tenga tests
no significa que se haya probado en vivo con micrófono, servicios externos o
hardware de audio. Las mediciones de voz nuevas siguen pendientes de ejecutar.

| Capacidad | Estado |
|---|---|
| **Barra rápida NATIVA (PySide6/Qt Widgets)**: tipo Spotlight, compacta premium (420×36 px, ajustable `bar_width` 380-640, se cambia EN VIVO desde su panel), losa de vidrio pintada 100 % con QPainter (sin web, sin Tkinter, sin QtWebEngine/QML) con sombra Gaussiana propia; acrílico del sistema en Win11 22H2+ y losa pintada en Win10 (el blur-behind de DWM se retiró: granulaba y cortaba sin antialias — «pixeleado»); abre al instante con animación (entrada fade+slide 130 ms OutQuart / salida simétrica 90 ms) | ✅ (48 tests; el atajo la abre y el texto va al MISMO camino `handle_user_text`; **sin barra web de respaldo**: si Qt no arranca, aviso honesto en la bandeja y NUNCA lanza WebView2) |
| **Onda de conexión**: pulso Qt translúcido y click-through (1,8 o 2,5 s) después del registro del atajo y una respuesta autenticada `200` del endpoint `/models` del proveedor; nunca bloquea el arranque, usa la `QApplication` de la barra. Portones: su toggle propio, modo (`every_start`/`windows_sign_in`/`reconnection`), conexión real, fullscreen (presentaciones/juegos), cooldown 60 s — el ajuste de accesibilidad «reducir animaciones» de Windows **NO** la veta (bug 2026-10-22 corregido: la dejaba muda en equipos con animaciones off). Estética HUD militar premium (pedido 2026-10-22): cian eléctrico `#53C3FF` con filo blanco y glow azul profundo, rejilla de crucetas, barrido tipo radar y blip tech — **capas HUD**: retícula rotante con brackets de esquina en el origen, rejilla polar radar (círculos + radiales), barrido con estela cónica degradada, anillo de ticks tipo brújula (se encienden con el barrido), readout `SYS//LINK 047%` y flicker eléctrico | ✅ Implementada y verificada en vivo (log `connection wave started` + anillo azul capturado en frames reales del arranque + gate de render en el suite) |
| **Interfaz web local (Fase UI)**: chat oscuro minimalista con halo de presencia, TTS conectado, transiciones honestas; **cero Tkinter** | ✅ (proceso AURA: stdlib + hilos; la página vive en tu navegador — tray "Abrir chat"; **la ventana WebView2 fue ELIMINADA**, sin `msedgewebview2.exe`) |
| Ventana de chat oscura (Tkinter), historial persistente en SQLite | ♻️ reemplazada por la interfaz web (historial persistente igual, en SQLite) |
| Hotkey global **Ctrl+Alt+J** vía `RegisterHotKey` (sin interceptar más teclado) | ✅ (registro verificado; si la barra no sube se relanza solita: el atajo se auto-repara y esconde con SW_HIDE para reabrir al instante) |
| **Investigación con búsqueda web**: `investiga sobre <tema>` usa la herramienta documentada `browser_search` de Groq con gpt-oss; resume con enlaces y trata páginas como contenido no confiable | requiere clave válida y modelo compatible |
| **Energía del PC (acciones fijas de Windows, jamás shell arbitraria)**: apagado/reinicio preguntan antes, usan cuenta regresiva fija de 30 s y `cancela` la aborta; bloquear usa `LockWorkStation` | sujeto a confirmación |
| **Aura siempre contesta POR VOZ**: los avisos de cerebro (sin clave, clave expirada, red, límite) ahora tienen versión corta hablada; antes se escribían solos y parecías hablar con una sorda | ✅ |
| **Chat rápido sin IA**: `como estas`, `quien eres` responden local y hablado (además de `hola`) | ✅ |
| **Aura es MUJER y así se presenta**: los prompts del cerebro y las respuestas fijas la describen como una asistente mujer y la orientan a hablar de sí misma en femenino | ✅ (prompts actualizados; respuestas fijas cubiertas por los tests de router) |
| Personalidad editable, nombre del usuario, respuestas habladas breves y acknowledgements variados | ✅ lógica probada con tests; no se ha hecho evaluación auditiva |
| Voz Edge dinámica con fallback a Piper/SAPI y transcripción Groq activada manualmente | ✅ pruebas con mocks; no se han medido TTF ni latencia E2E en esta máquina |
| Ícono en bandeja con menú (Abrir chat, Ayuda, Sincronizar, Pausar sync, Salir) | ✅ |
| **Fast-path sin IA**: abre apps (incluido Brave y “abre una ventana de Brave”), mute/unmute, ayuda, saludo | ✅ |
| **Acciones del cerebro IA**: el LLM además de tareas puede EJECUTAR `launch_app` (apps de la allowlist, con argumento tipo URL/URI validado para playlists, sin shell) y `open_url` (solo http/https escritos por el usuario) | ✅ (testeados; Mapping en `brain._command_for` → executor de siempre) |
| **Música en Spotify ("pon …")**: URI exacto por web para canciones; **tus playlists (incluso privadas) y tu "Me gusta"** se resuelven con una biblioteca propia en SQLite (alias → id, con match difuso), catálogo de Spotify en modo **solo lectura (Client Credentials, sin login y sin Premium)** y reproducción en tu cliente de escritorio verificada con la sesión multimedia de Windows (botón `Play <playlist>` vía UI Automation, apagado por defecto). Si ya suena otra cosa, **la reemplaza** (nunca la pausa a ciegas) y solo afirma "sonando" con audio confirmado | ✅ (579 tests + E2E en vivo: "Coding Sesion" → *pumpkin spice* (lofi coding), "Drill City" → *Baby Please* (George Gambino), "mis me gusta" → *Mind on Go*, "que estoy escuchando" → *Blinding Lights* de The Weeknd) |
| `/settings` desde la barra nativa abre el **panel de ajustes NATIVO** (la barra se expande: filtro + checkboxes/combos/spinbs reales; persiste al instante con auditoría; los que requieren reinicio avisan) | ✅ (intercept en la barra y fast-path en la app, misma lista de comandos probada) |
| **Voz sin código raro**: todo lo hablado pasa por `clean_for_speech` estricto (`$50`→"50 dolares", `30%`→"por ciento", `&`→"y", fuera `@$~\` y símbolos que fonemizaban como `$!^#&`) | ✅ |
| Lanzador de apps por allowlist (`settings.json`), sin shell, verificación del proceso, auditoría en DB | ✅ |
| **Tareas locales con fecha**: create/complete/list/reschedule en SQLite, dedup con confirmación, pick por número | ✅ |
| **Fechas en español** (offline, sin IA): mañana/pasado mañana, días de la semana, "a las 2 pm", "en 2 horas", domingo, el 15 de octubre… (zona `America/Santo_Domingo`) | ✅ |
| **Voz de Aura (TTS)**: respuestas habladas, voz es-* (Helena es-ES detectada en esta máquina), botón "⏹ Voz" y `detente` cortan al instante, `silenciate`/`unmute` se recuerdan entre sesiones | ✅ (motor SAPI real corriendo en hilo aparte con voz Helena; el sonido final lo confirma tu oído) |
| **Voz neural Kokoro (opt-in)**: síntesis local vía kokoro-onnx (sin nube), `usa kokoro` / `usa la voz de windows` en chat, fallback honesto a SAPI, idle igual de liviano (descarga de modelo aparte, ~340 MB) | ✅ (helpers testeados con inyecciones + síntesis real verificada live; requiere `python scripts\setup_kokoro.py`) |
| Frases pre-renderizadas/cacheadas para acknowledgements | ❌ aún no implementadas |
| Memoria transparente (preferencias/reglas en SQLite, regla integraciones pre-cargada) | ✅ |
| **Permisos de acceso (Fase Permisos)**: nada abierto de antemano — con `permite ...` le autorizas: abrir **cualquier** app/carpeta/archivo de tu PC (`open_apps_full`), dejar que **vea tu pantalla** bajo demanda o **en vivo** (modo vigía); `revoca todo` apaga todo; cada uso queda auditado en tu SQLite | ✅ router testado (+12 tests) |
| **Visión de pantalla**: con tu permiso, `mira mi pantalla` / `qué ves` envía una captura al modelo *vision* (Groq `qwen/qwen3.8-27b` por defecto, `vision_model` configurable) y te resume lo que hay; en modo vigía solo habla si la pantalla cambia de verdad (diff a escala mini, no LLM por tic) | ✅ captura/diff/watcher verificados live en este equipo; la llamada real al LLM pendiente a tu clave correcta (la actual da 401) |
| **Tareas Notion ↔ TickTick ↔ AURA**: OAuth en navegador, secretos en Credential Manager, sync manual y cada 5 min, resolución segura de conflictos | ✅ adaptadores, callback local y tests; requiere registrar tus apps OAuth |
| **Cerebro IA (Fase 4)**: clasificación de intenciones vía LLM (Groq/OpenRouter con fallback acotado), respuestas conversacionales reales, keys en **Credential Manager** (nunca en archivos/chat) | 🚧 código completo + 47 tests con mocks; **se conecta poniendo tu clave** (ver abajo) |
| **Instalador + auto-actualizador (Fase Setup)**: `scripts\install.ps1` instala en `%LOCALAPPDATA%\Programs\AURA Desktop` con venv propio y accesos directos; updater revisa un manifest, **avisa en bandeja + chat**, descarga y aplica al reiniciar | ✅ (check/notificación/descarga/staging/swap verificados con tests; la notificación real final depende de que configures `update.url`) |
| Wake word y resumen Gmail | ❌ aún no implementados |
| Barge-in (interrumpir TTS al empezar a hablar) | ❌ aún no implementado |
| Editor visual completo de personalidad, voces, modo de entrada y allowlist | ❌ los nuevos campos no están integrados en la pantalla de ajustes |
| Arranque con Windows | ✅ opt-in: `install.ps1 -Autostart` (acceso en Startup) |

La onda se configura en `/settings` (activada por defecto, sin sonido ni texto).
«Tras reconectar» significa que la última comprobación de inicio falló y la
siguiente fue válida; no hay comprobaciones durante sincronizaciones. La opción
«Al iniciar sesión en Windows» requiere el acceso de Startup creado con
`install.ps1 -Autostart`. La pantalla y los resultados de rendimiento aún deben
comprobarse manualmente en el equipo de destino.

### Comandos de tarea (todo offline)

```
agrega probar la integracion de vyncs mañana a las 2 pm
a[ñ]ade leche a mis tareas
recuérdame comprar pan mañana a las 6
mis tareas / pendientes / muéstrame las tareas
completa gym · completa 2 (el número de la última lista)
ya terminé la práctica · marca gimnasio como completada
pasa la tarea de Wisp para el domingo · mueve gym para mañana
```

- Si agrego algo casi idéntico a una tarea pendiente, **pregunta antes** (sí/no).
- Las fechas se resuelven en `America/Santo_Domingo` (UTC-4, sin DST) y son
  honestas: la respuesta del chat muestra cómo interpretó la hora para que la corrijas.
- No hay IA en el router: es determinista. Si un mensaje no encaja, pasa al
  **cerebro IA** (Fase 4): con clave la clasifica/responde de verdad; sin clave
  responde honesto cómo conectarla, sin fingir capacidades que no tiene.

Enviar texto del chat: **Enter**. Multi-línea: **Shift+Enter**. **Esc** limpia lo escrito y
la respuesta en pantalla; con la barra ya despejada, el siguiente **Esc** esconde la ventana
(el proceso sigue en bandeja). “Aura,” como prefijo es opcional (se elimina automáticamente).

### Conectar Notion y TickTick

Abre `/settings` y usa **Notion y TickTick**. Cada servicio requiere registrar
una app OAuth propia; AURA no incluye credenciales compartidas de terceros. Los
Client ID, Client Secret y tokens se guardan en Windows Credential Manager y
nunca vuelven al panel, ni se escriben en settings, SQLite, chat o logs.

1. Crea una **conexión pública** en el portal de desarrolladores de Notion y
   una app OAuth en `developer.ticktick.com`. En cada app registra la URI de
   retorno que AURA muestra en Ajustes, sin modificarla. Si cambias el puerto
   local de AURA, actualiza también la URI registrada.
2. Pega el Client ID y Client Secret de cada app en Ajustes y pulsa
   **Guardar configuración**. Esto se hace una vez por instalación.
3. Pulsa **Conectar con Notion** o **Conectar con TickTick**. AURA abre el
   navegador predeterminado; inicia sesión, concede permisos y vuelve a AURA.
   Notion requiere además indicar el ID de una fuente de datos compartida con
   la conexión. TickTick acepta un ID de lista opcional; vacío selecciona la
   primera lista disponible.
4. Para Notion, la fuente debe tener una propiedad título y `Status`/`Estado`
   de tipo Status o Select, con opciones pendiente (`To-do`, `Pending`,
   `Not started` o equivalente admitido) y completada (`Done`, `Completed` o
   equivalente admitido). `Due`/`Date`/`Fecha` tipo Date y
   `Description`/`Notes` tipo Rich text son opcionales. Luego pulsa **Probar**
   y **Sincronizar**.

También están disponibles `sincroniza ahora` y el menú de bandeja. La
sincronización automática corre cada cinco minutos mientras haya una integración conectada;
se puede pausar desde la bandeja.

AURA importa tareas remotas nuevas y las vincula por ID; las tareas locales se
crean en el servicio al sincronizar. Los cambios de campos soportados viajan en
ambos sentidos. Si la misma tarea cambió en AURA y en la nube desde el último
sync, AURA no sobrescribe ninguno de los dos lados y reporta el conflicto.
Tareas remotas eliminadas tampoco se recrean automáticamente. Notion solo puede
sincronizar título y las propiedades opcionales descritas arriba; TickTick usa
título, descripción, fecha y estado.

## Setup (instalador)

### Instalar desde GitHub Releases (recomendado, sin GitHub)

1. Ve a la pagina de releases del repo:
   `https://github.com/namecode51x/Aura/releases`
2. Descarga el asset **`Aura-Desktop-Setup-vX.Y.Z.zip`** de la ultima version.
3. Boton derecho -> Extraer todo.
4. En la carpeta extraida:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Desktop -Autostart
```

Listo: ahi queda instalado PARA SIEMPRE. El instalador ya deja configurado
el manifest ESTABLE de releases de GitHub, asi que **las versiones nuevas
llegan A SOLAS** (globito en la bandeja + mensaje del chat -> descarga
verificada por sha256 -> swap en el proximo arranque). Nunca mas corras el
setup de nuevo salvo que quieras.

El pipeline que publica esos assets vive en
`.github/workflows/release.yml`: corre LA SUITE COMPLETA antes de
publicar (no sale un release roto), empaqueta `aura-update.zip` (lo que
come el updater), el setup completo y un `manifest.json` con version +
sha256. Para sacar version nueva: bump de `aura/version.py`, commit, y
`git tag vX.Y.Z && git push origin vX.Y.Z` — el resto es automatico.

### Instalar desde el repo (desarrollador o copia local)

La forma "app de escritorio" de siempre:

```powershell
# instala en %LOCALAPPDATA%\Programs\AURA Desktop (app + .venv + accesos directos)
powershell -ExecutionPolicy Bypass -File scripts\install.ps1

# extra: acceso en el Escritorio, arrancar con Windows y el manifest de updates
# (por defecto ya apunta al manifest estable de GitHub Releases; -UpdateUrl ""
# para apagar los updates automaticos)
powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Desktop -Autostart
```

Lo que hace de verdad: copia el código a `Programs\AURA Desktop\app`
(excluye `.git`/`__pycache__`, por eso esa copia se trata de "instalada" y
acepta swaps del updater), crea su propio `.venv` e instala dependencias de
`requirements.txt`, y crea el acceso directo en el Menú Inicio (+ opcional en
Escritorio y en `Startup`). Los accesos apuntan a `run_aura.py`, que aplica
las actualizaciones pendientes antes de importar nada.

Desinstalar: borra `%LOCALAPPDATA%\Programs\AURA Desktop` y los accesos
directos "AURA Desktop" (los datos viven aparte, en
`%LOCALAPPDATA%\AURA Desktop`, así que sobreviven reinstalaciones).

Modo desarrollo (este repo) sigue igual que siempre:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1   # venv del repo
powershell -ExecutionPolicy Bypass -File scripts\aura.ps1    # bandeja
```

Plan de uso recomendado:
1. `Ctrl+Alt+J` → escribe `ayuda`.
2. `abre vscode` / `abre discord` → la allowlist ya descubre tus apps
   (alias tolerante a acentos/mayúsculas).
3. `agrega gym mañana a las 6`, `mis tareas`, `completa 1`, `pasa gym para el domingo`.
4. `silenciate` / `detente` controlan la voz.
5. (Opcional) guarda la clave de Groq/OpenRouter **en Ajustes** (`/settings` →
   sección *Cerebro IA*: pegas la clave, **Guardar** y **Probar**) o por chat
   (`guarda la clave de groq gsk_...`): el chat conversacional y las frases
   sueltas pasan a responder de verdad.

## Actualizaciones automáticas

Cómo funciona (sin magia, con fuente configurada):

1. **Check**: al arrancar (+1 vez cada 6 h, configurable) Aura baja el
   manifest de `update.url`:
   `{"version": "0.7.0", "url": "https://host/aura-0.7.0.zip", "sha256": "<hex opcional>", "notes": "..."}`
2. Si hay una versión más nueva: **notificación en la bandeja de Windows +
   mensaje en el chat** (esto es el aviso que pide creer).
3. Con `update.auto_download: true` (default): baja el zip, verifica el
   `sha256` si viene, lo extrae a `update_staging/` y deja un marker
   `update_pending.json` — **no toca la app corriendo**.
4. Al reiniciar (Salir en bandeja → abrir el acceso directo), `run_aura.py`
   aplica el swap (aura/, scripts/, requirements.txt) y arranca con la
   versión nueva. 120 líneas de bootloader, sin instalador MSI.
5. Modo seguro: en el repo dev (con `.git`) el updater **solo avisa**; nunca
   descarga ni toca tu fuente. Sin `update.url` el feature está apagado y
   te lo dice honesto.

Comandos de chat: `busca actualizaciones` · `actualiza ahora` ·
`estado de actualizaciones` · y en el menú de la bandeja: "Buscar
actualizaciones".

Cómo publicar una versión (tu lado del protocolo): arma un zip con el
contenido del repo (carpetas `aura/` y `scripts/`, más
`requirements.txt`; el zip debe contener `aura/` como carpeta raíz),
súbelo donde tu quieras (GitHub Release, tu NAS, un S3...) y pon el manifest
JSON (versión + URL del zip) apuntado en `update.url`. El `sha256` del zip es
opcional pero recomendado: si no coincide, el update se descarta.

## Configuración

Todo en `%LOCALAPPDATA%\AURA Desktop\`:

| Archivo | Qué es |
|---|---|
| `settings.json` | preferencias editables: `user_name`, `persona_prompt`, `acknowledgements`, `apps` (allowlist), `voice_input_mode` (`push_to_talk` por defecto; `off`), `voice_hotkey` (`Ctrl+Alt+K`), `followup_window_seconds` (8), `tts_engine`, `edge_voice` (vacío = descubrir una voz `es-*`), `edge_speed`, `tts_volume`, `power_commands_enabled`, `search_provider` (`groq`), además de `timezone`, `sync_paused`, `llm_streaming`, `web_port`, y `update.*`. Las claves de servicios nunca viven aquí. |
| `aura.db` | mensajes de chat, auditoría de arranque/lanzamientos/intents, tareas locales, esquema para fases 4-8 |
| Windows Credential Manager | entradas `AURA Desktop/groq`, `AURA Desktop/openrouter` y `AURA Desktop/integration:notion` / `integration:ticktick` — claves y tokens viven SOLO aquí y se guardan/borran desde Ajustes |
| `logs\aura.log` | log rotativo pequeño |

### Allowlist de apps
`settings.json` ya viene con descubrimiento de VS Code/Edge/Chrome/Discord/Spotify/
Notepad/Explorador. Para añadir una app cerrando Aura primero:

```json
{ "id": "obsidian", "name": "Obsidian", "aliases": ["obsidian"],
  "type": "exe", "target": "C:/Users/<tu-usuario>/AppData/Local/Obsidian.exe",
  "args": [], "available": true }
```

El router/LLM **nunca puede** añadir/editar entradas; solo puede *pedir* un alias
que ya exista en esa lista. Si el alias no resuelve, Aura **no ejecuta nada**.

### Música en Spotify (cuenta FREE: sin Premium, sin login de Spotify)

Aura reproduce en **tu** Spotify de escritorio y **solo dice "sonando" si lo
verificó** (lee la sesión multimedia de Windows). Con cuenta Free el Web API
**no** controla el reproductor, así que Aura trabaja contra el cliente real:

**Playlists (tuyas, incluso privadas)**
1. **Biblioteca propia** (SQLite, tabla `spotify_library`): alias corto →
   id de Spotify. Semilla con tus 3 playlists: `Drill City`
   (`4yC29PxYSEWS7LNtJzCLne`, alias `drill`), `Coding Sesion`
   (`3XDS60A7USimwc1uRITZ7h`, alias `coding`/`programar`) y `lofi relax`
   (`2NTny8jD3vJcjS7HtYOk9s`, alias `lofi`/`relax`). Se siembra sola y
   **actualiza** en vez de duplicar.
2. **Match difuso** (sin acentos, sin mayúsculas, tolerante a 1-2 letras):
   un match fuerte → se pone; varios parecidos → pregunta corto
   ("¿Drill City o Drill Latino?"); ninguno → busca en el catálogo.
3. **Catálogo de Spotify** (Client Credentials, solo lectura, sin login y
   **sin Premium** — documentado por Spotify: "only endpoints that do not
   access user information"): busca playlists públicas y **sigue con la
   reproducción** (la búsqueda nunca es el final). Muestra los 3-5
   resultados con su dueño y espera tu elección ("la primera").
4. **Reproducción** (en orden, parando en el primer éxito VERIFICADO):
   - abrir la URI `spotify:playlist:ID` en el cliente (sí abre las privadas);
   - `try_play_async` de la sesión multimedia (solo si no había contexto
     sonando: con una pista vieja, Play solo la reanuda);
   - **UI Automation** (pywinauto, backend UIA): buscar el botón real
     `Play <playlist>` de la página y pulsarlo. **Apagado por defecto**
     (`spotify_ui_automation`); es el paso que arranca la música en el
     cliente real de esta máquina. Si el control no está expuesto, se
     **reporta** (nunca clic a ciegas).
5. **Verificación**: antes de empezar se anota la sesión; después se sondea
   cada 0,5 s hasta 8 s. Solo es éxito si el estado es PLAYING **y** la
   pista cambió (o antes no sonaba nada). Si no, dice exactamente qué paso
   falló ("no pude confirmar que esté sonando"). **Nunca pausa** lo que
   estás escuchando para cambiarlo: la reproducción nueva lo reemplaza.

**Tu "Me gusta"**: no es una playlist con id, así que Aura usa el botón
`Liked Songs` del propio cliente (misma UI Automation) y verifica igual.

**Buscar y guardar en tus favoritos** (música, playlist, álbum o podcast)
| Orden | Qué hace |
|---|---|
| `agrega la playlist reggaeton a mis favoritos` | busca en el catálogo de Spotify y la guarda en tu biblioteca |
| `guarda la canción gasolina en mi me gusta` | busca la canción y la añade a tus guardadas |
| `agrega el podcast joe rogan a mi biblioteca` | busca el podcast y lo guarda |
| `quita la playlist X de mis favoritos` | la quita de tu biblioteca |
| `busca la playlist X y guardala como Y` | la busca (con la IA) y la guarda en MI biblioteca de AURA, con ese alias |
| `busca la cancion X` | la busca, **la pone sonando** y te la deja con alias |
| `mis favoritos` | lista lo que tienes guardado |
| `conecta spotify` / `desconecta spotify` | autoriza (o revoca) a AURA para tocar tu biblioteca |

El guardado usa la Web API oficial (`PUT /me/library`, hasta 40 URIs por
llamada, tipos `track`/`playlist`/`album`/`show`/`episode`) — **funciona con
cuenta Free** (lo que exige Premium es solo el control del reproductor).
El texto que viene de Spotify se trata como **dato**, nunca como
instrucción. Si no hay coincidencia, Aura lo dice; si hay varias, te
muestra los 3-5 con su dueño y sigue con la reproducción/guardado del que
elijas ("la primera").

> **Para usar esto** (una vez): crea una app en
> developer.spotify.com → "Settings" y añade la URI de redirección
> `http://localhost:8737/oauth/callback/spotify` → pásame el **Client ID**
> y el **Client Secret** con `spotify cliente <id> <secret>` → escribe
> `conecta spotify` y aprueba en el navegador. Con eso Aura busca en el
> catálogo, guarda en tus favoritos y lee tus playlists privadas y tu Me
> gusta. (El Client ID/Secret van a **Credential Manager**, nunca a
> `settings.json` ni al log.)
>
> ⚠️ **Ojo con las reglas de Spotify de 2026** (documentación oficial de
> migración): las apps nuevas quedan en *Development Mode* y **exigen que
> el dueño de la app tenga Spotify Premium**; sin Premium la app deja de
> responder. Si tu cuenta es Free (como la de este equipo), la búsqueda
> global y el guardado en la biblioteca de Spotify **no se pueden
> activar** (no es un fallo de Aura: es la política de Spotify). Con una
> app ya en *Extended Quota Mode* —o con Premium— funciona todo.
>
> **Sin nada de eso, Aura sigue así de útil:**
> - `pon mi playlist X` / `pon X` → pone CUALQUIER playlist tuya (privadas
>   incluidas) y tu Me gusta, y **reemplaza** lo que sonaba;
> - `busca la cancion/playlist X` → la busca (con el buscador de la IA),
>   **la pone sonando** y te la deja guardada con un alias en MI
>   biblioteca (dile "pon <alias>" después y va directa);
> - `guarda esta playlist como Y` → guarda el link del portapapeles con
>   ese alias (para tus playlists privadas, que la web no conoce);
> - `mis favoritos` / `que estoy escuchando` / pausa / siguiente… →
>   funcionan sin IA y sin conexión.

**Comandos (fast path, sin IA — funcionan aunque se acabe la cuota)**
| Orden | Qué hace |
|---|---|
| `pon mi playlist coding session` | busca en tu biblioteca y la pone sonando |
| `pon la primera` | elige el primer resultado de la búsqueda |
| `guarda esta playlist como gym` | guarda el link del **portapapeles** con ese alias |
| `mis playlists` | lista tu biblioteca |
| `renombra coding a programar` | cambia un alias |
| `borra mi playlist gym` | borra (pide confirmación) |
| `que estoy escuchando` | estado real de la sesión multimedia |
| `pausa` / `continúa` / `siguiente` / `anterior` | control por SMTC (sin toggle a ciegas) |
| `diagnostico de spotify` | prueba en este equipo: URI, sesión, UIA y catálogo |
| `spotify cliente <id> <secret>` | credenciales de la app (a Credential Manager) |
| `borra las credenciales de spotify` | las elimina |

Lo que se guarda del enlace es **solo el id** (22 caracteres), nunca los
parámetros de tracking (`?si=…`).

Ajustes: `spotify_integration_enabled` (apaga la integración),
`spotify_ui_automation` (el botón Play del cliente) y `spotify_uri_variant`
(`simple` | `play` | `user`). El Client ID/Secret de la app van a
**Credential Manager**, nunca a `settings.json` ni al log.

### Notas del atajo
- Formato: `"Ctrl+Alt+J"` — modificadores Ctrl/Alt/Shift/Win + letra/dígito/F1-F24.
- Si otra app ya lo usa, verás notificación en bandeja y el estado de la ventana
  cambia a “Atajo no disponible”. Cambia `hotkey` en `settings.json` y reinicia.

## Medición de recursos (presupuesto < 80 MB / ~0 % CPU)

1. Lanza la app (bandeja, ventana oculta).
2. Espera ≥ 1 min sin tocar nada.
3. `powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1 -Seconds 60`

Resultado real en esta máquina (Windows 10 LTSC, Python 3.12, ventana oculta en bandeja, medido sobre 60 s):

| Métrica | Medido (Fase 1) | Medido (Fase 2) | Medido (Fase 3, voz) | Presupuesto |
|---|---|---|---|---|
| RAM interpretador real (AURA) | **37.25 MB** (24.6 priv.) | **37.52 MB** (24.6 priv.) | **idle 37.5 MB** · con motor de voz cargado 69 MB → **se libera a los 3 min sin hablar (verificado: cae a ≤57 MB durante la descarga)** | < 80 MB ✅ |
| RAM launcher-stub del venv | 4.32 MB | 4.3 MB | 4.3 MB | — |
| **RAM total AURA Desktop** | **≈ 41.6 MB** | **≈ 41.8 MB** | **≈ 42 MB idle con voz** (73 MB solo si hablas y quedan < 3 min) | < 80 MB ✅ |
| CPU | 0.016 s/60 s ≈ 0.03 % | 0.047 s/45 s ≈ 0.1 % | **0.0 s/50 s ≈ 0 % tras terminar de hablar** | ~0 % ✅ |

**Muestra actual adicional (60 s):** proceso `run_aura.py`, **576.02 MiB**
de working set, **646.50 MiB** privados y **0.03 %** de un núcleo. La RAM
supera el presupuesto de 80 MB. Es una lectura del proceso que ya estaba activo,
no una medición de arranque limpio ni del total del sistema; las mediciones
históricas de las fases anteriores no sustituyen esta lectura.

### Barra rápida nativa (PySide6, ahora la por defecto)

- La barra de entrada rápida **ya no es WebView2**: es una ventana **nativa de
  Qt Widgets** (`aura/qbar.py`, PySide6 — solo QtCore/QtGui/QtWidgets, NADA de
  QtWebEngine/QtQuick/QML, NADA de Tkinter) que vive en su propio hilo con la
  ÚNICA `QApplication` del proceso. Nace **oculta** al arrancar y de ahí en
  adelante solo se muestra/oculta: abrir es instantáneo, sin proceso satélite
  ni `msedgewebview2`. **pywebview fue desinstalado del proyecto** y la rama
  `--bar-window` ya no existe (responde con un aviso honesto y termina).
- Diseño tipo Spotlight **compacto: una sola línea, 420×36 px** (ancho ajustable
  380–640, default 420), esquinas 10 px; tarjeta pintada con `QPainter`
  (antialiasing, sin estilos de sistema ni bordes por defecto): **losa de
  vidrio** casi sólida `#0B0C10` con degradado vertical interno (luz desde
  arriba), hairline 1 px que se apaga hacia abajo, texto `#EDEEF2`, placeholder
  gris apagado «Pregúntale a Aura…», UN acento ámbar solo para el cursor y el
  «pensando». A la izquierda una marquita puntual; a la derecha un «↵» apenas
  visible que aparece solo cuando hay texto. Tipografía Segoe UI Variable 13 px
  con aire fino entre letras.
- Comportamiento: el atajo la abre **centrada horizontal en el tercio superior del\n  monitor donde esté el cursor** (por monitor y DPI real) y **SIEMPRE enfocada**\n  (recuperación agresiva del foreground: lock-timeout a 0 + AttachThreadInput +\n  toque de ALT y, como última carta contra un CoreWindow que se queda con el\n  foco, minimizar+restaurar — los reintentos duran ~0,8 s y durante ellos la\n  barra NUNCA se esconde). Un **clic fuera de la barra** (escritorio, otra app,\n  hasta ventanas que no roban el foreground) la despide al instante (guard\n  WH_MOUSE_LL activo solo mientras está a la vista; el clic que la abrió desde\n  la bandeja queda exento por la gracia de 260 ms), igual que **perder el foco**\n  (alt-tab) y **Esc** — los tres conservan el borrador ~90 s por si reabres.\n  Enter envía y cierra (~85 ms de salida) y el texto entra al MISMO camino de\n  siempre (`handle_user_text`). Sin límite de texto: la línea se desplaza,\n  la barra no crece.
- Movimiento minimalista: apertura con **fade + subida de 6 px en ~130 ms
  OutQuart** (rápida y que «se asienta»); salida **simétrica** (el mismo
  desliz al revés: baja y se desvanece en ~90 ms, una sola animación de
  opacidad — sin doble-fade). El estado «pensando» tiñe la marquita de ámbar
  y dibuja una línea fina ámbar recorriendo el borde inferior.
  **Cero temporizadores con la barra oculta** y se respeta el «reducir
  animaciones» de Windows.
- **Ajustes NATIVOS en la barra**: escribe `/settings` (o `/ajustes`,
  `/config`, `/opciones`, `/configuracion`, `/preferencias`) y la propia barra
  se expande hacia abajo con un **panel de ajustes 100 % Qt** (scroll, filtro
  de búsqueda con el mismo campo, checkboxes/combos/spinboxes reales). Cambiar
  un control **persiste al instante** en `settings.json` (con auditoría en la
  SQLite) y lo llaves que requieren reabrir AURA lo avisan. El primero Escape
  cierra el panel (la barra queda), el segundo cierra la barra; Enter en el
  panel significa «listo». El ancho de la barra se cambia EN VIVO desde el
  panel (sin reiniciar). Cero WebView2 en este camino.
- Foco garantizado: `activateWindow` + rodeo del foreground-lock de Windows
  (`AttachThreadInput` y toque de ALT como último recurso), con re-chequeo a los
  40/90 ms — el caret está activo apenas abre, sin parpadeo ni flash blanco
  (el primer render está pre-calentado oculto).
- Efectos nativos (detectados en TIEMPO DE EJECUCIÓN por build y con caída
  jamás fatal): material acrílico del DWM (`DWMWA_SYSTEMBACKDROP` +
  `DWMWA_WINDOW_CORNER_PREFERENCE` + oscuro inmersivo) en **Win11 22H2+**;
  en cualquier otro caso, **estilo pintado** completo: tarjeta antialiased con
  sombra **Gaussiana** pre-renderizada (supersample 2× + box-blur separable,
  sin bandas). Win10 ya NO usa blur-behind ni `SetWindowRgn`: el recorte GDI
  no tiene antialiasing y el blur granulado se veía «pixeleado» — la losa
  pintada propia es nítida en cualquier monitor. Nunca falla si un efecto
  falta.

### Interfaz web local (Fase UI, hoy página en tu navegador)

- La página de chat/ajustes sigue siendo servida por el propio proceso en
  `127.0.0.1:<web_port>` (default 8737, solo loopback), pero **la ventana
  WebView2 fue eliminada**: «Abrir chat» en la bandeja abre esa página en tu
  **navegador predeterminado** (una pestaña local, sin `msedgewebview2.exe`.
  Nunca hay procesos de navegador colgando de AURA: la barra es Qt nativo y
  la página es del navegador que tú ya usas.
- Diseño: fondo azul-profundo, un solo acento ámbar (el **halo** de presencia que
  respira; se agita cuando Aura habla), tipografía nativa Windows.
- El historial persiste en SQLite igual que antes; cada página nueva carga los
  últimos 40 mensajes por `/api/state`.
- Transiciones instaladas de la librería *transitions.dev*: toasts con
  **success-check dibujado** cuando creas/completas/mueves una tarea, **shimmer**
  "Aura está pensando…", **shake** del composer si envías vacío, aparición suave
  de mensajes; todo con guardas `prefers-reduced-motion`.
- La página de chat envía y recibe por los mismos endpoints de siempre; las
  órdenes de ventana (`/api/window`) son hoy un no-op documentado (el panel
  de ajustes de verdad vive en la barra nativa).
- Seguridad: POSTs exigen el token efímero que el proceso genera por arranque y
  solo sirve a su propia página (same-origin); **sin CORS headers** — una página
  ajena no puede leer ni conducir al asistente. Historial/keys: igual que siempre
  (SQLite local, Credential Manager).

### Voz (Fase 3)

- Motor: **SAPI5 vía pyttsx3** (lazy import: solo al hablar). Voz es-ES **Microsoft Helena** detectada automáticamente; si no hay voz en español, avisa en el log y usa la del sistema.
- El motor Edge TTS consulta dinámicamente las voces `es-*` disponibles y prefiere `es-DO` cuando el endpoint la ofrece; no depende de nombres de voz incrustados. **Edge TTS necesita internet y usa un endpoint no oficial que puede cambiar o dejar de funcionar.** Si falla, AURA prueba Piper local si hay un modelo instalado y después recurre a SAPI.
- Control en chat: botón **⏹** (junto al composer) o escribe `detente` / `stop talking`.
- **`silenciate`** / **`unmute`**: apagan/encienden la voz y quedan guardadas en `settings.json` (`voice_muted_user`). Sin voz no hay carga del motor (0 MB extra).
- Temperatura de la voz: `tts_rate` (palabras/min, por defecto 175) y `tts_volume` (0–1) en `settings.json`.
- Latencia: la primera frase tras arrancar o tras 3 min en silencio tarda ~0.6–1 s extra (comtypes/SAPI init caliente). Las siguientes son inmediatas.
- **Animación de la aura (overlay)**: con cualquier motor la animación aparece cuando Aura habla. **edge y Kokoro mandan niveles FFT reales por UDP** (las 7 barras reaccionan a la voz de verdad — Kokoro ahora alimenta el analizador, antes no mandaba nada y el overlay no se veía); **SAPI/páginas sin PCM pulsan un halo idle honesto**. El overlay queda oculto sin coste cuando no habla. Con `overlay_position: "taskbar"` la animación se clava **en el hueco entre los botones de la barra y la bandeja del reloj** (al lado de tus apps, nunca encima de ellas). El orbe (`overlay_style: "orb"`) tiene **degradado circular real**: el halo muere con alfa 0 en el borde de la ventana, sin la línea rectangular que antes cortaba el brillo arriba y abajo.
- **Una sola voz, sin vaiven**: los cortes de red de edge-tts (TCP/TLS titubea a ratos) NO degradan al instante a la voz de Windows: cada frase se reintenta 2 veces más (0.5 s y 1.2 s de espera) y solo si el corte persiste habla SAPI como respaldo. El aviso del cambio sale **una vez por corte** (cooldown de 2 min) en vez de en cada frase; en cuanto la voz vuelve, el próximo corte vuelve a avisar. La voz de respaldo también es mujer (Helena es-ES), así que Aura siempre habla como mujer — cambia el timbre solo si el corte es real.
- **Habla corrido, no a tirones**: el streaming del cerebro entrega frase por frase, pero la voz ya no la dice una por una (Kokoro sintetiza cada frase al tocarle: 2-4 s de silencio entre frases). Ahora `SpeechWorker` **agrupa las frases que ya llegaron en una sola emisión** (ventana de 0.35 s solo si el streaming está vivo): el motor recibe el bloque completo y lo dice corrido — Kokoro sintetiza una vez por bloque, cero huecos internos. Si el cerebro tarda en seguir escribiendo (p. ej. `investiga` mientras navega), la pausa es la del modelo pensando, no la voz.

### Voz Kokoro (Fase Voz-neural, opt-in)

Motor TTS **neural local** (Kokoro-82M vía `kokoro-onnx`, sin nube, sin PyTorch):

### Entrada de voz

La escucha no arranca al iniciar AURA. En el modo predeterminado de activación
manual, `Ctrl+Alt+K` (editable como `voice_hotkey` en `settings.json`) o el
botón de micrófono activa/desactiva la escucha; el indicador visible permanece
encendido mientras el micrófono está abierto. Tras una respuesta, AURA mantiene
una ventana breve de seguimiento (`followup_window_seconds`, ocho segundos por
defecto) y luego pausa la escucha. El audio de cada frase solo se envía en
memoria a la API oficial de transcripción de Groq, con la clave Groq que tú
guardaste en Credential Manager; AURA no guarda grabaciones. Sin esa clave no
se sube audio. La cuota y límites son los de tu propia cuenta Groq.

`wake_word_enabled` está apagado. La activación local por «Aura» todavía no
está implementada: no se abre el micrófono ni se procesa audio en ese modo.
No se instala ni habilita un servicio de escucha continua de forma silenciosa.

### Medir latencia y recursos de voz

`scripts\measure_voice.py` informa el tiempo real hasta el primer bloque de
audio, la latencia de transcripción-a-respuesta con micrófono, o RAM/CPU de un
PID durante una ventana definida. No guarda el audio del modo E2E:

```powershell
python scripts\measure_voice.py --mode ttf --engine edge
python scripts\measure_voice.py --mode e2e --engine edge
python scripts\measure_voice.py --mode process --pid <PID> --seconds 60
```

Los modos `ttf`/`e2e` pueden conectarse al endpoint de Edge TTS; `e2e`
transmite la frase capturada a Groq con tu clave. Esas mediciones requieren
consentimiento, internet, micrófono y proveedores disponibles. El modo
`process` advierte sobre el presupuesto de 80 MB RAM y 1 % CPU de un núcleo.
No hay medición de idle para wake word porque ese motor aún no está incluido.

```powershell
# deps (venv actual) + modelo (~340 MB en %LOCALAPPDATA%\AURA Desktop\models\kokoro)
python scripts\setup_kokoro.py --install-deps
python scripts\setup_kokoro.py          # reanuda solito si se corta
python scripts\setup_kokoro.py --verify # carga rápida del modelo
# o todo junto desde el instalador: install.ps1 -Kokoro
```

- Actívalo en el chat: **`usa kokoro`** (y `usa la voz de windows` para volver).
  Voz por defecto: **ef_dora** (español femenina; también `em_alex` y `em_santa`,
  editables con `kokoro_voice` / `kokoro_speed` (0.5–2) en `settings.json`).
- **Verificado live en esta máquina**: primera frase con carga del modelo
  **8.7 s** (solo ese arranque); síntesis de una frase de ~3 s en ~1–2 s
  **después** del arranque; salida 24 kHz mono; `detente` corta en ~0.2 s.
- **Fallback honesto**: si Kokoro no está (deps/modelo) y le pides una frase,
  Aura te dice exactamente qué falta en el chat (una vez por sesión) **y la
  dice con la voz de Windows** — nunca se queda en silencio.
- **Presupuesto honesto (medido)**: idle sin hablar **42 MB** — igual que antes.
  Mientras habla sube a ~**400–480 MB** (es el modelo en RAM, ~9 s por primera
  frase) y a los **3 min sin hablar se devuelve**: el proceso vuelve a
  **~34 MB working set**. Queda un residuo de commit privado (~150 MB) hasta
  cerrar el proceso: no es RAM física en uso (está en el pagefile), se va al
  reiniciar AURA. Con la voz SAPI no existe ese residuo.

No hay polling: el hotkey usa `GetMessageW` (bloqueo del OS), la bandeja va por eventos y el
único timer es el heartbeat de la cola UI (1 s cuando la ventana está oculta).

### Permisos de acceso (tu decides qué puede tocar)

AURA por defecto está **limitado a la lista de apps descubierta** y **no ve tu
pantalla**. Cada capacidad extra se da con una frase explícita y queda guardada
en `grants` (settings.json, editable a mano) + auditada en el log local:

```
permite abrir todo          # abrir CUALQUIER app/carpeta/archivo (open_apps_full)
permite abrir spotify       # agrega ESA app encontrada en el menú inicio
permite ver mi pantalla     # captura bajo demanda (screen_vision)
permite mirar pantalla en vivo   # modo vigía (screen_watch, incluye vision)
mira mi pantalla / que ves  # "te describo lo que hay ahora"
deja de mirar               # apaga el modo vigía
revoca todo                 # quita TODOS los permisos de golpe
estado de permisos          # lista qué tengo activo
```

- Sin `open_apps_full`, abrir algo fuera de la lista falla con el mensaje
  honesto y la instrucción de cómo dar el permiso. Con permiso: rutas directas
  (`abre C:\...`), carpetas conocidas (`abre carpeta descargas`) y apps
  instaladas (`abre spotify` busca el acceso .lnk del menú inicio).
- La captura de pantalla **viaja al proveedor de IA solo cuando tú pides**
  describirla (o en vigía con cambio real renderizado); AURA no guarda copias.
- Lo que NO hace por diseño: ejecutar comandos de consola arbitrarios
  (PowerShell/cmd) — un desliz textual podría borrar cosas. Apps, carpetas y
  archivos sí; shell no.

## Verified vs. hecho en fases siguientes

**Verificado en esta máquina (Fase UI - interfaz web local):**
- 127/127 tests unitarios (17 nuevos: estáticos/state/SSE/token/403/400/orden de
  acciones del bridge/keepalive de broadcasts, contra un app falso).
- Servidor verificado en vivo: `GET /` sirve la página con tu diseño (halo,
  composer, toasts), `/api/state` devuelve historial + token, `/api/stream`
  entrega eventos en vivo (`msg`, `status`, `speaking`, `action`, `focus`).
- Boot limpio (`--smoke`) y RAM/CPU idle dentro del presupuesto (mediciones abajo);
  la barra rápida corre NATIVA con PySide6 en un hilo del propio proceso AURA
  (números de la comparación arriba); la ventana de chat/respaldo sigue siendo
  WebView2 y su coste solo existe mientras está abierta.

**Verificado en esta máquina (Fase 4 - cerebro IA):**
- 110/110 tests unitarios (47 nuevos: taxonomía de errores HTTP → categorías, retry
  acotado 2 intentos/proveedor + 1 fallback, `TaskIntent` schema con validación,
  roundtrip de `SecretStore`, comandos de clave con máscara, enrutado del brain).
- Como todavía no hay clave en Credential Manager, la prueba en vivo fue honesta:
  `estado del cerebro` → "Groq: sin clave / OpenRouter: sin clave",
  `guarda la clave de groq` (sin valor) → instrucción exacta, mensaje libre →
  "Eso lo resuelvo con el cerebro IA, y conecto apenas guardes tu clave...".
- Máscara verificada: pegar una clave guarda solo `guarda la clave de groq ***`
  en la DB de chat.
- Boot limpio (`--smoke`): version 0.4.0, hotkey registrada, shutdown sin errores;
  el paquete `keyring` solo carga al usar un comando de clave (idle sin cambio de RAM).

**Verificado en esta máquina (Fase 3 - voz):**
- 63/63 tests unitarios (incluye discovery de voz es-*, mute persistente, cancelación con drain honesto de la cola, release del motor por idle).
- Motor SAPI real arrancado en vivo dentro del hilo daemon: `tts voice: Microsoft Helena Desktop - Spanish (Spain)` en el log de cada arranque con frase; sin errores después del fix de API.
- CPU tras hablar: **0.0 s en 50 s (≈ 0 %)** — el motor no deja loop ocupado.
- Release por idle verificado en vivo: RAM 69.2 → 56.7 MB en la ventana con `tts_idle_release_seconds=30`; 180 s por defecto.
- Latencia de arranque reducida de ~10 s a ~1.5 s: el `Event` de la bandeja que nunca se señalaba (siempre tronaba el timeout de 10 s) está corregido.

**Verificado en esta máquina (Fase 2):**
- 53/53 tests unitarios (`python -m unittest discover -s tests`; fechas, tareas, memoria, router, launcher, db, settings, prompt, hotkey).
- Demo scripted real: crear tarea con fecha, dedup con pregunta («¿Te lo pongo de nuevo igual o mejor no?» → respetar el "no"), listar, completar, reagendar («pasa … para el domingo»), desconocido → aviso honesto.
- Persistencia verificada: las tareas se releen de la DB antes de reclamar éxito (verify-then-report); auditar trails de intents en `intent_log`.
- RAM/CPU idle dentro de presupuesto (medidas arriba).

**Verificado en esta máquina (Fase 1):**
- 30/30 tests unitarios (`python -m unittest discover -s tests`).
- Arranque + shutdown limpio en `--smoke` real (window abrir→cerrar, sin excepciones).
- `RegisterHotKey(Ctrl+Alt+J)` OK — comprobado por ctypes y registrado en el log
  (`hotkey registration check ... registered=True`). *Presionar físicamente la tecla
  es el único paso que no puedo simular yo: ábrelo y prueba `Ctrl+Alt+J`.
- Mutex de instancia única: con AURA corriendo, un segundo proceso obtuvo `False`
  en el mismo mutex → rechazado (probado en vivo).
- Lanzador con allowlist: descubrió VS Code/Discord/Edge/Chrome/Spotify en esta máquina,
  audita cada lanzamiento, y **rechaza blanco no-allowlisted** (tests).
- RAM/CPU idle dentro de presupuesto (medidas arriba).

**Requiere acción del usuario / credenciales:** para el cerebro, tu clave Groq
(`guarda la clave de groq gsk_...`) y `prueba el cerebro`; para Notion/TickTick,
conéctalos desde `/settings` como se explica arriba. Faltan aún Gmail read-only,
push-to-talk y PyInstaller .exe.

## Troubleshooting

- **Veo dos procesos `python`/`pythonw` "aura"**: es normal en venvs de Python 3.12:
  un launcher-stub pequeño (padre) re-ejecuta el intérprete real (hijo) con los
  site-packages del venv. Solo el hijo ejecuta AURA; el mutex de instancia única no
  se ve afectado. `measure_idle.ps1` ya lo distingue y mide el intérprete real.
- **"AURA Desktop ya se esta ejecutando"**: hay otro AURA vivo en la bandeja. Ciérralo
  con clic derecho → Salir, o `Stop-Process -Id <pid>`.
- **El atajo no abre la ventana**: otra app usa `Ctrl+Alt+J`; verás aviso en bandeja y
  el estado de la ventana dirá "Atajo no disponible". Cambia `"hotkey"` en
  `settings.json` y relanza.
- **"no esta en mi lista de apps"**: el alias no coincidió con la allowlist; añade la
  entrada a `apps` en `settings.json` (la ventana de Settings visual llega en F2).

## Desinstalar
- Cerrar Aura desde el ícono de bandeja → **Salir**.
- Borrar `D:\Proyectos\Aura-Asistente` (carpeta del proyecto con `.venv`).
- Borrar `%LOCALAPPDATA%\AURA Desktop` (datos y logs).
- No se instala en registro, ni servicios, ni drivers.

## Seguridad (Fase 4)
- Sin teclado global salvo los atajos propios. El micrófono solo se activa
  manualmente; no hay escucha de wake word ni captura de pantalla automática.
- Lanzo solo ejecutables de la allowlist del usuario, **sin shell**.
- Auditoría local de eventos (`app_launch`, `app_start`, `app_exit`) en `aura.db`.
- API keys: **solo en Credential Manager** (`SecretStore` con keyring); nunca en
  `settings.json`, ni en la DB, ni en el log; si pegas una clave en el chat, el
  mensaje se guarda **mascarado** (`***`). Fallback dev documentado: variables de
  entorno `AURA_GROQ_API_KEY` / `AURA_OPENROUTER_API_KEY`.
- `.env` ignorado por `.gitignore`; copia de referencia en `.env.example` para fases IA.

## Cerebro IA (Fase 4)

Qué añade (todo opt-in con tu clave, nada cambia offline):

```
(en Ajustes: /settings -> "Cerebro IA" -> pega la clave -> Guardar -> Probar)
guarda la clave de groq gsk_...        (o: guarda la clave de openrouter or-...)
estado del cerebro                     (alias: cerebro?)
prueba el cerebro                      (ping real al proveedor, te da latencia)
borra la clave de groq                 (o: quita/elimina la clave de openrouter)
```

- **Fast-path primero**: el router determinista responde frases conocidas sin IA ni
  latencia; el LLM solo entra si el router no matchea.
- **Intención estructurada**: el modelo responde EXCLUSIVAMENTE JSON
  (`create_task|complete_task|reschedule_task|list_tasks|chat` + título/frase de
  fecha/objetivo + confianza) validado a mano; algunas fechas las resuelve SIEMPRE el
  parser local (`dates_es`), así el LLM solo extrae texto literal del usuario.
- **Fallback acotado**: 2 intentos/proveedor + 1 proveedor alternativo = máximo 4
  llamadas HTTP por mensaje y luego error honesto (nunca loop infinito).
- **Taxonomía de errores honesta**: auth → revisa tu clave; rate_limit → reintenta en
  segundos; network → tu internet; quota → saldo; model → ajusta `llm_model`;
  cada categoría con su copy exacto en español.
- **Confianza**: `needs_confirmation` se marca si el modelo reporta menor de 0.7 —
  los flujos existentes ya preguntan en ambiguos (dedup/desambiguación por número).
- **Memoria local a largo plazo**: di «guarda que prefiero X en tu memoria»;
  «qué recuerdas de mí» lista recuerdos y cambios confirmados; «olvida X de tu
  memoria» los elimina. Se guardan explícitamente preferencias/hechos y, desde
  esta versión, cambios de tareas que Aura vuelve a leer y verifica en SQLite.
- Cambios automáticos registrados: crear, completar y reprogramar tareas
  locales verificadas. «Qué hiciste hoy» muestra las tareas cambiadas hoy;
  «qué hiciste con gimnasio» puede recuperar el contexto coincidente. No se
  archiva el historial de chat ni se guardan acciones fallidas.
- **Contexto relevante, no historial entero**: el chat anterior no se reenvía al
  modelo. Para cada consulta, Aura busca localmente recuerdos coincidentes y
  añade como máximo cuatro datos aprobados/cambios verificados. Las nuevas
  preferencias se guardan solo cuando tú lo pides; no se guardan claves ni
  contraseñas.
- **Privacidad de claves**: la clave jamás aparece en chat-guardado (se mascara),
  en log ni en la DB; bórrala cuando quieras desde el propio chat.
- Sin clave el adaptador ni siquiera importa `requests` (lazy), así el arranque
  sigue pesando lo mismo que Fase 3.

## Roadmap de fases siguientes (mismo repo, op-build incremental)
- ~~F2 Tareas SQLite~~ · ~~F3 Voz SAPI~~ · ~~F4 Cerebro IA (Groq/OpenRouter, TaskIntent, Credential Manager)~~ ✅
- ~~F5 Notion API + TickTick OAuth/token (opt-in por integración)~~ · ~~F6 sync seguro de tareas AURA ↔ Notion/TickTick~~ ✅
- **F7** Gmail read-only; push-to-talk opt-in (verificado en CPU/RAM antes)
- **F8** Autostart en Windows, notificaciones, PyInstaller .exe
