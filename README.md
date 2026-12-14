# AURA Desktop — asistente personal de voz para Windows

La app de escritorio Electron documenta en [desktop/README.md](desktop/README.md)
las conexiones opcionales de solo lectura a Gmail, Google Calendar y Microsoft
Calendar, y el uso de un modelo local compatible con OpenAI. Los datos de agenda
se procesan localmente y no se envían al proveedor de IA.

La interfaz principal nueva es **Aura**, una aplicación Electron independiente.
Consulta [desktop/README.md](./desktop/README.md) para desarrollo e instalación.

Asistente personal con identidad original, voz opcional y atajos rápidos.
El cerebro IA y la transcripción usan credenciales que aporta el usuario;
las tareas locales, el lanzador allowlisted y la voz SAPI siguen disponibles
sin contratar servicios de pago.

## Fase 2: cliente MCP y conectores

Aura ya incluye un cliente MCP nativo en `aura/mcp/` para servidores stdio y
HTTP. Los servidores se configuran en `settings.json` bajo `mcp_servers`, se
habilitan por usuario y cada herramienta se expone como skill generada con riesgo
2 por defecto; las acciones destructivas suben a riesgo 3 y exigen
confirmación escrita. También existe un listado de conectores oficiales
`Gmail`, `Google Calendar`, `Google Drive`, `Notion` y `TickTick` con estado
`conectado` o `sin configurar`, además del flujo de `conecta X` y `qué
conectores tengo` para consulta rápida.

## Estado de capacidades

Cada fila indica su propio nivel de verificación; que una función tenga tests
no significa que se haya probado en vivo con micrófono, servicios externos o
hardware de audio. La descarga de SAPI al entrar en DESCANSO sí se midió en
vivo; otras mediciones de voz siguen pendientes.

| Capacidad | Estado |
|---|---|
| **Barra rápida Qt heredada (PySide6)**: el repositorio conserva el controlador y la barra de la ruta Python/Qt; no es el panel principal de la app activa. La interfaz distribuida actual es Electron/React/TypeScript y usa el worker Python | ⏸ código y pruebas heredados; no describir como interfaz Electron activa |
| **Onda de conexión**: pulso Qt translúcido y click-through (1,8 o 2,5 s) después del registro del atajo y una respuesta autenticada `200` del endpoint `/models` del proveedor; nunca bloquea el arranque, usa la `QApplication` de la barra. Portones: su toggle propio, modo (`every_start`/`windows_sign_in`/`reconnection`), conexión real, fullscreen (presentaciones/juegos), cooldown 60 s — el ajuste de accesibilidad «reducir animaciones» de Windows **NO** la veta (bug 2026-10-22 corregido: la dejaba muda en equipos con animaciones off). Estética HUD militar premium (pedido 2026-10-22): cian eléctrico `#53C3FF` con filo blanco y glow azul profundo, rejilla de crucetas, barrido tipo radar y blip tech — **capas HUD**: retícula rotante con brackets de esquina en el origen, rejilla polar radar (círculos + radiales), barrido con estela cónica degradada, anillo de ticks tipo brújula (se encienden con el barrido), readout `SYS//LINK 047%` y flicker eléctrico | ✅ Implementada y verificada en vivo (log `connection wave started` + anillo azul capturado en frames reales del arranque + gate de render en el suite) |
| **Interfaz de escritorio**: Aura usa Electron, una ventana propia, bandeja e historial local; no inicia un servidor web ni abre una página de Aura | ✅ implementada; build, typecheck y control de seguridad pasan. La validación visual empaquetada sigue pendiente |
| Ventana de chat oscura (Tkinter), historial persistente en SQLite | ♻️ sustituida por el panel Electron y el historial local compartido |
| Hotkey global **Ctrl+Alt+J** vía `RegisterHotKey` (sin interceptar más teclado) | ✅ (registro verificado; si la barra no sube se relanza solita: el atajo se auto-repara y esconde con SW_HIDE para reabrir al instante) |
| **Diagnóstico local**: `revisa Aura` / `diagnóstico de Aura` muestra estado de atajos, entrada de voz, credenciales configuradas, motor TTS, SQLite y cola; no captura audio ni llama servicios externos | ✅ |
| **Búsqueda e investigación web**: `busca en internet <tema>` / `googlea <tema>` abren resultados en el navegador; `investiga <tema>` / `averigua <tema>` ejecutan `deep_research`, que solo cita páginas leídas durante esa tarea | Tavily es opcional; Wikipedia y DuckDuckGo son respaldo limitado |
| **Navegador seguro de compras**: `web_task` usa Playwright con perfil dedicado, compara resultados de búsqueda con precio, vendedor, envío y reseñas, y se detiene ante captcha/login no resuelto | ✅ (skill registrada; verificación live pendiente por Playwright real y cuenta de usuario) |
| **Instalación segura con winget**: `install_software` / `uninstall_software` usan `winget` y exigen confirmación escrita exacta, sin ejecutar URLs ni EXE directos | ✅ (skill registrada + verificaciones con mocks; no prueba live de `winget` en esta máquina) |
| **Biblioteca local de juegos**: `game_library` lee Steam (`libraryfolders.vdf` + `appmanifest_*.acf`) y Epic (`*.item` en `ProgramData\Epic\EpicGamesLauncher\Data\Manifests`) y devuelve listado, búsqueda, apertura y horas jugadas locales | ✅ (skill registrada + pruebas locales; no verificado en vivo en una instalación real de Steam/Epic) |
| **Discord oficial con bot**: `discord_bot` usa token del bot en Credential Manager, lista canales permitidos y envía mensajes con confirmación escrita; nunca usa token de usuario ni automatiza la cuenta personal | ✅ (skill registrada + pruebas de API/mocks; no verificado en vivo sin bot real y servidor autorizado) |
| **Alertas de directos de streamers**: `StreamerAlertMonitor` vigila Twitch/Kick/YouTube con deduplicación live/offline, notificación a bandeja + voz y lista de `streamer_alerts` en settings; TikTok queda explícitamente marcado como no soportado oficialmente | ✅ (monitor con pruebas de mocks; no verificado en vivo sin cuentas y tokens reales) |
| **Energía del PC (acciones fijas de Windows, jamás shell arbitraria)**: apagado/reinicio preguntan antes, usan cuenta regresiva fija de 30 s y `cancela` la aborta; bloquear usa `LockWorkStation` | sujeto a confirmación |
| **Aura siempre contesta POR VOZ**: los avisos de cerebro (sin clave, clave expirada, red, límite) ahora tienen versión corta hablada; antes se escribían solos y parecías hablar con una sorda | ✅ |
| **Chat rápido sin IA**: `como estas`, `quien eres` responden local y hablado (además de `hola`) | ✅ |
| **Aura es MUJER y así se presenta**: los prompts del cerebro y las respuestas fijas la describen como una asistente mujer y la orientan a hablar de sí misma en femenino | ✅ (prompts actualizados; respuestas fijas cubiertas por los tests de router) |
| Personalidad editable, nombre del usuario, respuestas habladas breves y acknowledgements variados | ✅ lógica probada con tests; no se ha hecho evaluación auditiva |
| Voz Edge dinámica con fallback a Piper/SAPI, transcripción Groq manual y activación local por «Aura» (Vosk) | ✅ pruebas con mocks; no se han medido TTF ni latencia E2E en esta máquina |
| Ícono en bandeja con menú (Abrir Aura, Historial, Ayuda, Sincronizar, Pausar sync, Salir) | ✅ |
| **Fast-path sin IA**: abre apps (incluido Brave y "abre una ventana de Brave"), abre WEBS por nombre (ver abajo), mute/unmute, ayuda, saludo | ✅ |
| **Abrir cualquier web por nombre (`open_site`)**: «abre la página de la UNAD» / «abre roblox» / «entra al sitio de epic games» — el cerebro nombra el dominio oficial, Aura lo **confirma EN VIVO contra la red** (DNS de host público + respuesta 2xx-4xx, host público o nada) y solo entonces lo abre con `os.startfile` del mismo camino de siempre; si nada lo confirma NO se abre nada inventado: queda la **búsqueda de Google** del nombre abierta y el aviso hablado. Un dominio tal cual («abre youtube.com») va DIRECTO sin preguntar al cerebro. Y si pides una app que NO está en tu allowlist («abre whatsapp»), Aura lo dice y **prueba su sitio web** en vez de quedar muda | ✅ (fast path + cerebro; verificación en vivo testada con DNS/HTTP simulados) |
| **Acciones del cerebro IA**: el LLM además de tareas puede EJECUTAR `launch_app` (apps de la allowlist, con argumento tipo URL/URI validado para playlists, sin shell), `open_url` (solo http/https escritos por el usuario) y `open_site` (webs por NOMBRE: el LLM nombra el dominio, la app lo confirma en vivo antes de abrir) | ✅ (testeados; Mapping en `brain._command_for` → executor de siempre) |
| **Música en Spotify ("pon …")**: URI exacto por web para canciones; **tus playlists (incluso privadas) y tu "Me gusta"** se resuelven con una biblioteca propia en SQLite (alias → id, con match difuso), catálogo de Spotify en modo **solo lectura (Client Credentials, sin login y sin Premium)** y reproducción en tu cliente de escritorio verificada con la sesión multimedia de Windows (botón `Play <playlist>` vía UI Automation, apagado por defecto). Si ya suena otra cosa, **la reemplaza** (nunca la pausa a ciegas) y solo afirma "sonando" con audio confirmado | ✅ (579 tests + E2E en vivo: "Coding Sesion" → *pumpkin spice* (lofi coding), "Drill City" → *Baby Please* (George Gambino), "mis me gusta" → *Mind on Go*, "que estoy escuchando" → *Blinding Lights* de The Weeknd) |
| `/settings` desde la barra nativa abre el **panel de ajustes NATIVO** (la barra se expande: filtro + checkboxes/combos/spinbs reales; persiste al instante con auditoría; los que requieren reinicio avisan) | ✅ (intercept en la barra y fast-path en la app, misma lista de comandos probada) |
| **Voz sin código raro**: todo lo hablado pasa por `clean_for_speech` estricto (`$50`→"50 dolares", `30%`→"por ciento", `&`→"y", fuera `@$~\` y símbolos que fonemizaban como `$!^#&`) | ✅ |
| Lanzador de apps por allowlist (`settings.json`), sin shell, verificación del proceso, auditoría en DB | ✅ |
| **Tareas locales con fecha**: create/complete/list/reschedule en SQLite, dedup con confirmación, pick por número | ✅ |
| **Recordatorios explícitos persistentes**: vencimientos en SQLite, reanudación al iniciar/despertar, comandos por texto y voz; independientes de proactividad, presencia y sus cuotas. En contextos silenciosos usa aviso de Windows sin sonido; un fallo no cierra ni elimina el pendiente | ✅ pruebas con DB temporal; el ACK real del sistema de notificaciones queda pendiente de prueba manual |
| **Fechas en español** (offline, sin IA): mañana/pasado mañana, días de la semana, "a las 2 pm", "en 2 horas", domingo, el 15 de octubre… (zona `America/Santiago`) | ✅ |
| **Voz de Aura (TTS)**: respuestas habladas, voz es-* (Helena es-ES detectada en esta máquina), botón "⏹ Voz" y `detente` cortan al instante, `silenciate`/`unmute` se recuerdan entre sesiones | ✅ (motor SAPI real corriendo en hilo aparte con voz Helena; el sonido final lo confirma tu oído) |
| **Voz neural Kokoro (opt-in)**: síntesis local vía kokoro-onnx (sin nube), `usa kokoro` / `usa la voz de windows` en chat, fallback honesto a SAPI, idle igual de liviano (descarga de modelo aparte, ~340 MB) | ✅ (helpers testeados con inyecciones + síntesis real verificada live; requiere `python scripts\setup_kokoro.py`) |
| Frases pre-renderizadas/cacheadas para acknowledgements | ❌ aún no implementadas |
| Memoria transparente (preferencias/reglas en SQLite, regla integraciones pre-cargada) | ✅ |
| **Permisos de acceso (Fase Permisos)**: nada abierto de antemano — con `permite ...` le autorizas: abrir **cualquier** app/carpeta/archivo de tu PC (`open_apps_full`), dejar que **vea tu pantalla** bajo demanda o **en vivo** (modo vigía); `revoca todo` apaga todo; cada uso queda auditado en tu SQLite | ✅ router testado (+12 tests) |
| **Visión de pantalla**: con permiso, solo captura en sesión desbloqueada y fuera de apps/títulos privados; el vigía requiere cambio relevante del contexto local y diferencia visual antes de llamar al modelo. Nunca guarda capturas en disco; texto visible es dato no confiable | ✅ guards y cambios de contexto con pruebas; llamada real al LLM no verificada (la clave actual da 401) |
| **Tareas Notion ↔ TickTick ↔ AURA**: OAuth en navegador, puente OAuth seguro para TickTick y token interno de Notion; tokens locales en Credential Manager, sync manual y cada 5 min; **las tareas nuevas se crean al instante** en los servicios conectados y **TickTick lleva recordatorio a la hora exacta** | adaptadores y callback local probados; el puente requiere despliegue y aprobación de la app |
| **Captura rápida**: `apunta en notion: ...` crea una entrada en la base de notas dentro de la página elegida; si no encuentra esa colección, informa el problema en vez de crear una subpágina; `recuérdame ... a las 9` crea la tarea local y la empuja a TickTick con `TRIGGER:PT0S` | ✅ flujo por chat, elección de página por nombre/número y tests |
| **Lectura del Notion (investigación de tu workspace)**: `busca en mi notion X` / `¿qué dice mi notion de X?` / `investiga mi notion` busca en TODO lo compartido con Aura, LEE el contenido real de las páginas (bloques → texto plano) y lo resume con el cerebro IA, siempre citando página y enlace; sin cerebro muestra el texto crudo con enlaces. El contenido de Notion trata como DATO, no instrucciones | ✅ (25 tests nuevos: ruteo, lectura con paginación, digest, flujo de app y resumen) |
| **Memoria local de contenido (índice en aura.db)**: TODO tu Notion y TickTick queda indexado LOCAL al conectar (y cada nota nueva al instante); las busquedas responden de ahí primero con recortes → gasta menos API y **menos tokens**; refresh incremental cada `index_interval_minutes` | ✅ (`busca en mi ticktick X`, `actualiza notion/ticktick`, `estado de la memoria`; 24 tests en `tests/test_content_index.py`) |
| **Cerebro IA (Fase 4)**: clasificación de intenciones vía LLM (Groq/OpenRouter con fallback acotado), respuestas conversacionales reales, keys en **Credential Manager** (nunca en archivos/chat) | 🚧 código completo + 47 tests con mocks; **se conecta poniendo tu clave** (ver abajo) |
| **Estados de presencia (Fase 1)**: ACTIVA → ATENTA tras 120 s y DESCANSO tras 600 s; persistencia y auditoría en SQLite. AUSENTE-TRABAJANDO habilita la cola solo para trabajos agregados explícitamente | ✅ transiciones, worker y restricciones con pruebas; notificaciones a servicios externos no verificadas en vivo |
| **Cola y rutinas autónomas seguras (Fase 5)**: SQLite persistente, prioridades, rutinas periódicas con vista previa y controles, presupuesto y reintentos acotados, recuperación tras reinicio, kill switch y bandeja de aprobación. Sin shell arbitraria ni ejecución de código externo | ✅ skills no permitidas y riesgo ≥2 no corren en ausencia; rutinas limitadas a la allowlist y máximo 20 activas |
| **Informe de regreso (Fase 6)**: al volver por actividad en Aura o con `estoy de vuelta`, informa desde las ejecuciones y estados reales de SQLite; el chat conserva el detalle y la voz usa un resumen breve | ✅ 50 pruebas focalizadas y 13 subtests; contenido hostil no se repite. Suite global más reciente: 1711 pasaron, 2 omitidas y 287 subtests (Python 3.15). Sin sondeo; el desbloqueo de Windows y una ejecución autónoma real no se verificaron en vivo |
| **Continuidad y presencia visual (Fase 7)**: el overlay refleja ATENTA/ACTIVA, DESCANSO tenue, voz y trabajo; al volver, cita la tarea real que quedó en cola sin reanudarla | ✅ estados visuales y cola persistida con pruebas; el timer de dibujo no corre en estados estáticos ni al ocultarse. Renderizado verificado offscreen; no se validó visualmente en pantalla física |
| **Contexto local (Fase 2 de presencia)**: app/título activo, inactividad, bloqueo, pantalla completa, app de llamada + micrófono, sesión multimedia y hora local; no llama al modelo | ✅ probes inyectables y filtros probados; la lectura de sensores se hace al pedir visión o durante el vigía autorizado, no hay sondeo extra en DESCANSO |
| **Proactividad con límites (Fase 3 de presencia)**: recordatorios y eventos reales; comentarios del vigía solo con permiso, cuotas persistentes por hora/día, horario silencioso, retroceso tras avisos ignorados y variedad de frases | ✅ reglas y gates cubiertos por pruebas; el modo maestro sigue apagado por defecto; no habla en fullscreen, llamadas/reuniones ni con micrófono activo |
| **Recordatorios voluntarios de hidratación**: opt-in, varios momentos distribuidos en el horario elegido, check-in manual, supresión por toma reciente/inactividad/pantalla completa y sin cuotas de volumen | ✅ scheduler persistente y configurable; apagado por defecto; sin recomendaciones médicas ni objetivo hídrico; detalles y fuentes en [desktop/README.md](desktop/README.md) |
| **Narración de trabajo (Fase 4 de presencia)**: inicio si el trabajo sigue activo, hitos emitidos por skills y cierre verificado; «qué estás haciendo» consulta eventos activos y confirmaciones pendientes | ✅ tests con reloj/eventos simulados; fuera de ACTIVA/ATENTA desvía los mensajes al registro y bandeja, nunca a voz |
| **Agente y skills nativos**: bucle acotado (`agente`), skills con manifiesto/esquema/riesgo/auditoría (`usa la skill`), investigación con citas verificadas (`investiga a fondo`) e índice local FTS5 | ✅ tests propios del bucle, executor, investigación e índice; sin framework vendorizado (ver «Agente y skills» abajo) |
| **Instalador + auto-actualizador (Fase Setup)**: `scripts\install.ps1` instala en `%LOCALAPPDATA%\Programs\AURA Desktop` con venv propio y accesos directos; updater revisa un manifest, **avisa en bandeja + chat**, descarga y aplica al reiniciar | ✅ (check/notificación/descarga/staging/swap verificados con tests; la notificación real final depende de que configures `update.url`) |
| Resumen Gmail de cierre de semana | ❌ aún no implementado |
| Barge-in (interrumpir TTS al empezar a hablar) | ✅ rutas de interrupción y pruebas unitarias; la latencia con micrófono real sigue sin medir |
| Perfil personal de Aura en SQLite (nombre, trato, formalidad, humor, proactividad, longitud, silencio y restablecimiento) | ✅ panel nativo, ajustes web y comandos de chat |
| Ajustes visuales de personalidad, voz, modo de entrada y allowlist | ⚠️ parcial: personalidad y voz están en Electron; el modo de entrada y la allowlist aún no tienen controles en esa pantalla |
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
planifica mi día
```

### Recordatorios explícitos y zona horaria

```
recuérdame llamar al banco mañana a las 9
mis recordatorios
pospón 10 minutos
hecho
cancela el recordatorio 2
zona horaria
cambia la zona horaria de Aura a Pacific/Auckland
confirmo cambiar la zona horaria a Pacific/Auckland
```

Los recordatorios pedidos por el usuario persisten en SQLite y no dependen de
`proactive.enabled`, del estado de presencia, de cuotas ni de `calla`. Al vencer,
Aura habla solo cuando el contexto lo permite; de lo contrario presenta un aviso
local silencioso. Al iniciar o volver de suspensión revisa vencimientos; un aviso
que ya fue confirmado por Windows no se duplica, y los elementos siguen pendientes
hasta `hecho` o cancelación. En **Ajustes → Quién avisa los recordatorios** puedes
conservar el comportamiento actual o elegir Aura/TickTick. `zona horaria` muestra
Windows y Aura; cualquier cambio pide confirmación escrita exacta. Hasta
confirmarla no cambia la zona ni se mueven las fechas existentes; al aprobarla se
conservan los instantes UTC y solo se recalcula la representación local.

Validación de esta entrega: `python -m pytest tests -q` terminó con **1711
passed, 2 skipped y 287 subtests**; `npm run build` pasó los gates de seguridad
Electron, TypeScript y Vite. Una única medición final aislada en DESCANSO
(proactividad apagada, SQLite temporal) registró **117,3 MB RSS / 72,6 MB
privados / 0 % CPU** durante 15,1 s. El script mide el controlador Python bajo
su harness, no la interfaz Electron; no había medición base disponible para
comparar. La notificación nativa, suspensión física y cuenta TickTick siguen
pendientes de prueba en vivo.

- Si agrego algo casi idéntico a una tarea pendiente, **pregunta antes** (sí/no).
- Las fechas se resuelven en `America/Santiago` (zona configurable en Ajustes) y son
  honestas: la respuesta del chat muestra cómo interpretó la hora para que la corrijas.
- `planifica mi día` arma una propuesta local para pendientes y, si Google
  Calendar está conectado, usa solo títulos y horarios con permiso de lectura.
  No guarda el plan, no modifica tareas ni eventos y no envía esos datos a un
  proveedor de IA. La jornada asumida es 09:00–17:00 con bloques de enfoque de
  50 minutos y pausas de 10; si ya terminó, prepara el siguiente día.
- No hay IA en el router: es determinista. Si un mensaje no encaja, pasa al
  **cerebro IA** (Fase 4): con clave la clasifica/responde de verdad; sin clave
  responde honesto cómo conectarla, sin fingir capacidades que no tiene.

### Captura rápida: notas en Notion y recordatorios TickTick

```
apunta en notion: idea para el rediseño de Vyncs
nota: llamar a Ana del presupuesto          (atajo corto, misma página de notas)
anota esto en mi notion: hablar con Ana del presupuesto
nota: el proyecto vyncs avanza bien          (también «notame: ...» o «nota = ...»)
notion pagina https://www.notion.so/Mi-Pagina-de-Notas-<id>
crea una nota en la página Notes https://app.notion.com/p/... con el contenido: plan del lanzamiento
notion token ntn_...        (integracion interna, sin app OAuth)
recuérdame llamar al banco mañana a las 9
qué toca hoy
qué tengo en mi TickTick para mañana
completa llamar al banco
crea tarea en TickTick: comprar pan
elimina comprar pan de TickTick
```

- **Sigue habiendo un límite**: el atajo corto `nota: ...` exige dos puntos
  (o `=`). Sin ellos («nota 3», «la nota es 90») se queda en tareas de
  siempre y NO toca tu Notion.

- **Notion**: la primera nota elige destino. Aura lista las páginas que la
  integración puede ver y tú respondes con el número o el nombre; también
  puedes pegar el enlace con `notion pagina <enlace>` o indicar el enlace
  directamente al pedir la nota. Aura usa el cerebro conectado para corregir
  y organizar el contenido sin inventar datos, y crea una **página hija** con
  título, subtítulos y listas nativos de Notion. Si el cerebro no está
  disponible, no guarda el texto sin pulir; si no ve la página, te indica que
  la compartas con la integración.
- **Notion por OAuth**: en Ajustes → Integraciones, abre la configuración
  inicial una vez, crea una integración pública OAuth en Notion y registra la
  URI de retorno que Aura muestra. Guarda su Client ID y Client Secret; quedan
  en el Administrador de credenciales de Windows. Después basta con pulsar
  **Conectar con Notion** y aceptar en el navegador. Si Aura ve varias bases
  compartidas, te pedirá elegir el destino la primera vez.
- **Conexión sin OAuth (solo Notion)**: crea una integración interna en
  `notion.so/my-integrations`, copia su token y escribe `notion token ntn_...`.
  Aura lo prueba contra la API antes de guardarlo en Credential Manager; si es
  inválido no guarda nada. Para TickTick se mantiene OAuth.
- **TickTick**: Aura sincroniza la **Bandeja y todas tus listas de tareas**
  de forma predeterminada (puedes limitarlo a una sola lista en Ajustes →
  TickTick). Al crear cualquier tarea con hora, la crea **en ese momento** en
  tu cuenta (sin esperar los 5 minutos del sondeo) con
  `reminders: ["TRIGGER:PT0S"]`, así el aviso salta **a la hora exacta**.
  Las consultas que mencionan TickTick actualizan solo TickTick antes de
  responder; no consultan Notion ni publican en TickTick otras tareas locales
  sin vínculo. Si alguna lista no se puede leer, Aura informa que el resultado
  estaría incompleto en vez de presentar la copia local antigua como actual.
  Al completar o reprogramar una tarea, Aura también envía el cambio a
  TickTick. Para borrar una tarea, exige escribir la frase exacta de
  confirmación y no permite borrar tareas compartidas con Notion. Las tareas
  de todo el día no llevan recordatorio de medianoche. Si el servicio falla,
  la tarea local queda a salvo y Aura informa que el cambio remoto no pudo
  confirmarse.
- Todo intento se audita en SQLite; nunca se escribe el texto de la nota ni
  el token en el log.

### Leer e investigar tu Notion (`busca en mi notion ...`)

```
busca en mi notion recetas de calabaza
¿qué dice mi notion sobre el proyecto vyncs?
¿qué hay en mi notion?
investiga mi notion                    (lista lo que puede ver)
recetas en mi notion                   (forma sufija, también funciona)
```

- Aura lista y **LEE las páginas reales** que la integración puede ver
  (POST /v1/search → GET /v1/blocks/{id}/children): títulos, párrafos,
  listas, citas; hasta 100 bloques por página y 5 páginas por consulta.
- Con el **cerebro IA conectado** resume lo encontrado citando página y
  enlace; el contenido de tus notas va delimitado como *dato no confiable*
  (una nota que diga «borra todo» NO se convierte en acción).
- **Sin cerebro conectado** reste honesta: muestra el texto crudo con
  enlaces para que lo leas directo.
- Si una página está vacía de texto legible (imágenes/bases/permisos
  parciales) lo dice tal cual; si nada habla del tema, tampoco lo disfraza.
- El LLM además entiende frases libres: `nota: ...` → `notion_write` y
  `qué dice mi notion de ...` → `notion_lookup` (acciones nuevas del
  parser; el fast path determinista las agarra primero si encajan).

### Memoria local de contenido (Notion + TickTick, índice en `aura.db`)

Aura guarda en SU base de datos local lo que ve de Notion y TickTick y
responde PRIMERO desde ahí: menos llamadas a la API y **menos tokens** (al
LLM solo le manda los recortes que matchean, no las páginas enteras).

- **Al conectar** (`notion token ...` / `conecta notion` / `conecta
  ticktick`) arranca el recorrido completo: páginas de Notion con texto
  plano, TODAS las listas de TickTick.
- **Cada nota nueva** (`apunta en notion: ...`) registra su ubicación en el
  índice al INSTANTE, sin esperar el próximo recorrido.
- **Refresh incremental**: se relee solo lo que cambió (Notion compara
  `last_edited_time`; TickTick re-lee listas y poda lo desaparecido). El
  intervalo se ajusta con `index_interval_minutes` en `settings.json`
  (default 60; se reindexa a los 15 s del arranque y luego cada N min).
- Notion respeta su límite de ~3 req/s (0.4 s entre lecturas) y el texto
  por página se trunca a 8000 caracteres → la DB no crece infinito.

Comandos:

```
busca en mi ticktick gym                (busca en el índice local)
que tengo en mi ticktick para manana
actualiza notion / actualiza ticktick  (relee TODO a memoria)
reindexa tu memoria de notion
estado de la memoria                   (cuánto tiene indexado y cuándo)
```

La búsqueda es preferentemente LOCAL-FIRST: si el término no está
indexado va LIVE al servicio y deja lo leído guardado para la próxima.
El contenido indexado se trata como *dato, no instrucciones*.

### Modo trabajo y cierre de jornada (fast path, sin IA)

```
es hora de trabajar · modo trabajo · a chambear · manos a la obra
finalizar tarea · cerrar el día · cierra todo · ya terminé por hoy
```

- **Modo trabajo**: abre tu entorno (VS Code por defecto) y cierra lo que
  distrae (navegadores, Discord, Spotify, Steam…); el editor y la terminal
  quedan abiertos. Las listas viven en `work_session` dentro de
  `settings.json` (`open_apps`, `close_on_work`, `browsers`, `keep_open`).
- **Cierre de jornada**: cierra ADEMÁS el entorno de trabajo (`Code.exe`), para
  no quedar a media máquina.
- El cierre es **suave** (`taskkill /IM` sin `/F` = `WM_CLOSE`): una app con
  cambios sin guardar puede preguntar antes. Aura nunca cierra `explorer.exe`,
  procesos del sistema ni su propio proceso, y lo intentado queda en el log.
- Un solo reporte al final: qué abrió, qué cerró y qué falló. Nunca finge.

### Memoria local persistente

La memoria se almacena en SQLite local y se vuelve a cargar al iniciar Aura.
No puede recuperar conversaciones anteriores a las que existan en esta base.

| Capa | Qué guarda | Dónde |
|---|---|---|
| Historial | mensajes de usuario y Aura, incluidos los últimos 12 al reiniciar | `messages` |
| Búsqueda | índice FTS5 y vectores compactos opcionales | `messages_fts`, `message_embeddings` |
| Resúmenes | resumen extractivo acotado por sesión y día local | `conversation_summaries` |
| Hechos | preferencias, proyectos y correcciones con estado, fecha y origen | `preferences`, `memory_history` |

- **Contexto acotado**: reinyecta la conversación reciente como dato no
  confiable; recupera hasta 6 intercambios relevantes con un límite de
  2400 caracteres. Los hechos clave y resúmenes comparten un presupuesto
  conservador configurado en tokens estimados. El historial completo no se
  envía al modelo.
- **Búsqueda híbrida**: FTS5/BM25 se combina por fusión de rankings con vectores
  hash locales, compactos y opt-in. No se descarga ni carga un modelo neuronal;
  la normalización semántica es limitada y la búsqueda léxica sigue siendo la
  fuente principal. La opción `embeddings_enabled` puede mejorar paráfrasis
  sencillas, pero no garantiza entender cualquier reformulación.
- **Resúmenes extractivos**: se mantienen por conversación y día, con límite de
  tamaño y redacción de patrones conocidos de claves/tokens. No los genera el
  cerebro y no sustituyen los mensajes originales.
- **Credenciales**: los comandos reconocidos se guardan en Credential Manager.
  Los valores con formato de credencial detectados en mensajes que no sean un
  comando de guardado se omiten del historial y no se envían al cerebro.
- **Hechos automáticos**: cada lote configurable, si `auto_facts` está activo y
  el cerebro conectado responde, se proponen hechos como *inferidos* y se
  deduplican. Los hechos explícitos son *aprobados*. Una corrección archiva el
  valor previo con fecha y origen; el nuevo valor reemplaza al activo.
- **Fallo de recuperación**: Aura conserva la respuesta normal, registra el
  error en el log y muestra un aviso cuando no pudo incluir el historial.
- **Búsqueda explícita**: `qué hablamos sobre X` · `recuerdas cuando hablamos
  de X` · `busca en nuestras conversaciones X` · `qué recuerdas de mí`.
  También admite frases como «¿qué te dije el lunes?».
- **Gestión por skills**: `consulta memoria`, `guarda en mi memoria <dato>` y
  `corrige un recuerdo <id> <dato>` pasan por `SkillExecutor`. Guardar/corregir
  (riesgo 2) requieren confirmación escrita mostrando los argumentos. `olvida
  el recuerdo <id>` (riesgo 3) requiere confirmación escrita y la frase exacta
  `CONFIRMO OLVIDAR RECUERDO <id>`. Para borrar historial usa `borra mi
  historial`; para borrar todo, `borra toda mi memoria`. Se pide primero
  confirmación escrita y luego la frase exacta `CONFIRMO BORRAR historial` o
  `CONFIRMO BORRAR memoria completa`. No se confirma ni concede permisos por voz.

Ajustes en `settings.json` → `memory`:

```json
"memory": {
  "enabled": true,              // recuperar historial en cada mensaje
  "recall_items": 6,            // intercambios máximos por mensaje
  "recall_chars": 2400,         // presupuesto de caracteres de la búsqueda
  "context_tokens": 384,        // tope estimado para hechos y resúmenes
  "embeddings_enabled": false,  // vectores hash locales, opt-in
  "auto_facts": true,           // proponer hechos (requiere cerebro conectado)
  "fact_batch": 6               // cada cuántos turnos revisa la charla
}
```

Si una recuperación falla, Aura lo registra y avisa; los vectores son
opcionales y FTS5 sigue siendo la búsqueda predeterminada.
La regresión se verificó con SQLite local y dobles, no con una cuenta o una
sesión real de Groq/OpenRouter; por eso el aprendizaje automático de hechos no
está verificado en vivo.

Enviar texto del chat: **Enter**. Multi-línea: **Shift+Enter**. **Esc** limpia lo escrito y
la respuesta en pantalla; con la barra ya despejada, el siguiente **Esc** esconde la ventana
(el proceso sigue en bandeja). “Aura,” como prefijo es opcional (se elimina automáticamente).

### Conectar Notion y TickTick

Hay dos caminos. El **más simple para uso personal** es el token interno de
Notion; el camino OAuth sirve para ambos servicios y es el único de TickTick.
AURA no incluye credenciales compartidas de terceros: los Client ID, Client
Secret y tokens se guardan en Windows Credential Manager y nunca vuelven al
panel, ni se escriben en settings, SQLite, chat o logs.

**Notion con token interno (recomendado para una sola persona)**

1. En `notion.so/my-integrations` crea una integración interna, elige tu
   workspace y copia su **Internal Integration Secret** (`ntn_...`).
2. Comparte con esa integración la página donde quieras que caigan las notas
   (menú `···` → **Conexiones**). También puedes compartir una base de datos de
   tareas si quieres sincronizarlas.
3. Escribe en Aura: `notion token ntn_...`. Lo prueba contra la API y, si es
   válido, lo guarda. No hace falta registrar ninguna app OAuth.
4. Si compartiste una sola base de datos, Aura la elige sola como destino de
   tareas; si hay varias, te pregunta por el chat. Para las notas puedes decir
   `notion pagina <enlace>` o simplemente `apunta en notion: ...` la primera
   vez y elegir la página por número o nombre.

**Notion con OAuth**

1. Crea una **conexión pública** en el portal de desarrolladores de Notion y
   registra la URI de retorno que Aura muestra en Ajustes.
2. En **Integraciones**, abre la configuración inicial, guarda el Client ID y
   Client Secret una vez y luego pulsa **Conectar con Notion** para aceptar en
   el navegador.
3. Notion requiere además indicar la fuente de datos compartida.
4. Para tareas en Notion, la fuente debe tener una propiedad título y
   `Status`/`Estado` de tipo Status o Select, con opciones pendiente (`To-do`,
   `Pending`, `Not started`...) y completada (`Done`, `Completed`...).
   `Due`/`Date`/`Fecha` tipo Date y `Description`/`Notes` tipo Rich text son
   opcionales.

**TickTick con el puente OAuth de Aura**

1. Despliega el servicio Worker descrito en
   [`oauth-broker/README.md`](./oauth-broker/README.md), registra su URL
   `/callback` en la app OAuth de TickTick y configura los secretos privados
   en Cloudflare. TickTick debe aprobar la app para que otros usuarios puedan
   conectarla.
2. En Ajustes → Integraciones, guarda la URL del Worker y una clave privada
   compartida entre Aura y Cloudflare. Aura la almacena en Windows Credential
   Manager.
3. A partir de ahí, pulsa **Conectar con TickTick** y acepta en el navegador;
   Aura guarda el token de cuenta localmente. Un ID de lista es opcional; vacío
   permite que Aura seleccione la primera lista de tareas.

También están disponibles `sincroniza ahora` y el menú de bandeja. La
sincronización automática corre cada cinco minutos mientras haya una integración
conectada; se puede pausar desde la bandeja. **Al crear una tarea**, si hay una
integración conectada, Aura intenta crearla al instante (ver *Captura rápida*).

AURA importa tareas remotas nuevas y las vincula por ID; las tareas locales se
crean en el servicio al sincronizar. Los cambios de campos soportados viajan en
ambos sentidos. Si la misma tarea cambió en AURA y en la nube desde el último
sync, AURA no sobrescribe ninguno de los dos lados y reporta el conflicto.
Tareas remotas eliminadas tampoco se recrean automáticamente. Notion solo puede
sincronizar título y las propiedades opcionales descritas arriba; TickTick usa
título, descripción, fecha, estado y recordatorio.
Si una lista de TickTick no se puede leer, Aura conserva sus tareas locales y
sincroniza las listas accesibles; si falla una tarea individual, continúa con
las demás, deja el error visible y vuelve a intentar en el siguiente ciclo.
Las respuestas temporales 429/5xx se reintentan con espera limitada solo en
lecturas y actualizaciones seguras; Aura no reintenta a ciegas una creación que
podría duplicar una tarea.

## Setup (instalador)

### Instalar desde GitHub Releases (recomendado, sin GitHub)

1. Ve a la pagina de releases del repo:
   `https://github.com/namecode51x/Aura/releases`
2. Descarga el asset **`Aura-Desktop-Setup-vX.Y.Z.zip`** de la ultima version.
3. Botón derecho → **Extraer todo**.
4. Abre con doble clic **`Instalar Aura.cmd`**. El setup instala Aura,
   descarga el modelo de voz local, configura el inicio con Windows y crea
   los accesos del escritorio y del Menú Inicio.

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

Para instalar la copia local con voz por activación:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
```

La forma de solo instalar la app, sin preparar la activación por voz:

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
acepta swaps del updater), crea su propio `.venv` con Python 3.12 e instala
las dependencias de `requirements.txt` (Qt Essentials, sin WebEngine); crea
el acceso directo en el Menú Inicio (+ opcional en Escritorio y en `Startup`).
Piper sigue siendo opcional y se instala con
`scripts\setup_piper.py --install-deps`. Los accesos apuntan a `run_aura.py`, que aplica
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

> **Esta sección describe el actualizador de la versión Python antigua de Aura.**
> La app de escritorio **Aura (Electron)** usa GitHub Releases y su canal
> independiente está documentado en [desktop/README.md](desktop/README.md#actualizaciones-de-la-app-electron).
> Para habilitar las actualizaciones de escritorio, el repositorio debe ser
> público y debe publicarse la etiqueta de esta compilación:
> `desktop-v1.0.4`.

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
   descarga ni toca tu fuente. El instalador configura el manifiesto oficial;
   usa `update.enabled: false` para desactivarlo explícitamente.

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
| `settings.json` | preferencias editables: `user_name`, `persona_prompt`, `acknowledgements`, `apps` (allowlist), `private_apps` (default `[]`; apps/títulos excluidos de capturas), `screen_watch_seconds` (default 8 s, mínimo efectivo 2 s), `voice_input_mode` (`wake_word` por defecto; di «Aura» para hablar, o elige `push_to_talk`), `autostart`, `voice_hotkey` (`Ctrl+Alt+K`), `followup_window_seconds` (seguimiento de push-to-talk), `tts_engine`, `edge_voice` (vacío = descubrir una voz `es-*`), `edge_speed`, `tts_volume`, `power_commands_enabled`, `search_provider` (`groq`), además de `timezone`, `sync_paused`, `llm_streaming` y `update.*`. Las claves de servicios nunca viven aquí. |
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

### Abrir cualquier web por nombre (`open_site`)

Los sitios web NO viven en la allowlist de apps: ahí entra `open_site`. Tres
caminos, del más directo al más lento:

```
abre youtube.com              # dominio escrito por ti -> https://youtube.com directo
abre la página de la UNAD     # frase fast path -> open_site
entra al sitio web de spotify
abre roblox                   # app no está en tu lista -> prueba el SITIO
```

Cómo se defiende de inventos del LLM (misma filosofía de honestidad del resto):

1. El cerebro solo NOMBRA el dominio (`resolve_site_domain`, prompt de una
   línea: "o línea vacía si no lo sabes con certeza"). Una respuesta que no
   se parezca a un dominio se descarta.
2. Antes de abrir SIEMPRE se verifica en vivo: DNS del host (se rechazan
   `localhost`, loopback y `169.254.169.254` — metadatos de nube) y una
   petición HTTPS de 6 s. 2xx/3xx o 4xx (403/401 demuestran que el dominio
   existe aunque fusile bots) pasan; 5xx o caída no.
3. Si nada se confirma, no se abre nada: queda la búsqueda de Google del
   nombre abierta (`_web_search`, el camino de siempre) y Aura lo dice
   hablado. Todo queda auditado en SQLite (`intent=open_site
   decision=dominio_tal_cual|verificado|no_confirmado`).

La verificación es red-apática: cada conexión tiene timeout y cualquier
excepción cuenta como «no confirmado», nunca un crash.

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

## Medición de recursos

`scripts\measure_idle.ps1` inicia una instancia aislada con perfil temporal,
espera a que se estabilice y mide el PID de Aura (working set/RSS, memoria
privada y CPU de un núcleo). No hace falta iniciar Aura manualmente. El estado
se valida contra SQLite:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1 `
  -ExpectedState ACTIVA -Seconds 15
powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1 `
  -ExpectedState DISABLED -DisablePresence -Seconds 15
powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1 `
  -ExpectedState DESCANSO -SpeakBeforeRest -Seconds 15
```

Medición de referencia histórica de Fase 5 en Windows (perfil aislado, 35 s de
calentamiento y muestras de 15 s; overlay, voz en espera y proactividad
desactivados; sin trabajo autónomo activo):

| Escenario | Estado | RSS | Privada | CPU de un núcleo |
|---|---|---:|---:|---:|
| ACTIVA | ACTIVA | 85.9 MB | 51.5 MB | 0 % |
| ATENTA | ATENTA | 85.9 MB | 51.7 MB | 0 % |
| DESCANSO | DESCANSO | 85.7 MB | 51.6 MB | 0 % |
| AUSENTE-TRABAJANDO | AUSENTE-TRABAJANDO | 86.1 MB | 52.5 MB | 0 % |
| SAPI, frase terminada (medición anterior) | ACTIVA, motor cargado | 112.5 MB | 64.8 MB | 0 % |
| SAPI después de DESCANSO (medición anterior) | motor liberado | 100.5 MB | 63.7 MB | 0.31 % |

La muestra final de esta entrega está en la sección Fase 1: **117,3 MB RSS / 72,6
MB privados / 0 % CPU** en DESCANSO durante 15,1 s, con el controlador Python
bajo el harness y almacenamiento temporal. La medición base compatible no estaba
disponible; no se repitió ni se comparó con esta tabla histórica.

No había ninguna tarea autónoma activa durante estas mediciones. DESCANSO
sigue por encima del objetivo histórico de ~42 MB.

La carga diferida de WinRT y el reemplazo de NumPy en la sombra de la barra
redujeron la medición de DESCANSO frente a la corrida anterior en **26.0 MB RSS
y 23.4 MB de memoria privada**. Antes, importar solo
`aura.app` cargaba `winsdk._winrt.pyd` (36.8 MB RSS en sus mapas); después del
cambio, una prueba aislada registró **36.4 MB RSS / 29.9 MB privada** al
importar la app, sin ningún módulo `winsdk` cargado. Una prueba adicional
renderiza la sombra pintada y confirma que no importa `numpy` ni mapea
OpenBLAS. Pillow produce ahora el desenfoque gaussiano de la misma silueta; el
fallback de anillos permanece disponible si falta Pillow.

El objetivo de **≈42 MB** todavía no se cumplía en esa medición de referencia:
DESCANSO registró 85.7 MB. La muestra final actual se documenta arriba y no se
compara por falta de una base compatible. La medición de un proceso completo incluye
PySide6/Qt y el caché de fuentes de Windows; bajar más requeriría separar la
barra en otro proceso, no solo liberar modelos opcionales. No se declara
resuelto el presupuesto. Con `-SpeakBeforeRest`, SAPI se liberó realmente; la
caída observada fue de **12.0 MB RSS** y **1.1 MB de memoria privada**. Los
tests focalizados también verifican que un motor falso con un modelo de 4 MB
se descarte al entrar en DESCANSO. Kokoro no se cargó.

La suite completa vigente del proyecto terminó con **1711 passed, 2 skipped y
287 subtests**. Hubo una advertencia de deprecación de `aifc` desde
`speech_recognition`. La voz y las notificaciones de Windows no se evaluaron
en vivo en esta fase. Una ejecución anterior se interrumpió por una excepción
nativa intermitente de Windows (`access violation`) en
`aura/mediasess.py::_grab`; las corridas completas posteriores, incluida la
vigente, terminaron correctamente.

### Barra rápida nativa (PySide6, ahora la por defecto)

- La barra de entrada rápida **ya no es WebView2**: es una ventana **nativa de
  Qt Widgets** (`aura/qbar.py`, PySide6 — solo QtCore/QtGui/QtWidgets, NADA de
  QtWebEngine/QtQuick/QML, NADA de Tkinter) que vive en su propio hilo con la
  ÚNICA `QApplication` del proceso. Nace **oculta** al arrancar y de ahí en
  adelante solo se muestra/oculta: abrir es instantáneo, sin proceso satélite
  ni `msedgewebview2`. La UI web anterior y su servidor local se retiraron;
  ninguna entrada de Aura abre esa interfaz en un navegador.
- Diseño **píldora premium compacta: una sola línea, 440×46 px** (ancho
  ajustable 400–620, default 440), radio 23 px (mitad del alto). Tarjeta
  pintada con `QPainter` (antialiasing, sin estilos de sistema): vidrio
  ahumado casi sólido con degradado vertical interno (luz desde arriba), tinte
  cálido radial apenas perceptible, brillo interior de 1 px, hairline que se
  apaga hacia abajo. A la izquierda la **estrella de cuatro puntas de Aura**
  (ámbar→cobre) con un halo suave; al pensar gira y respira. Texto `#EDEEF2`
  14 px, placeholder «¿En qué puedo ayudarte hoy?» y un «↵» apenas visible que
  aparece solo cuando hay texto. UN acento ámbar para la estrella, el cursor y
  el «pensando».
- Comportamiento: el atajo la abre **centrada horizontal en el tercio superior del
  monitor donde esté el cursor** (por monitor y DPI real) y **SIEMPRE enfocada**
  (recuperación agresiva del foreground: lock-timeout a 0 + AttachThreadInput +
  toque de ALT y, como última carta contra un CoreWindow que se queda con el
  foco, minimizar+restaurar — los reintentos duran ~0,8 s y durante ellos la
  barra NUNCA se esconde). Un **clic fuera de la barra** (escritorio, otra app,
  hasta ventanas que no roban el foreground) la despide al instante (guard
  WH_MOUSE_LL activo solo mientras está a la vista; el clic que la abrió desde
  la bandeja queda exento por la gracia de 260 ms), igual que **perder el foco**
  (alt-tab) y **Esc** — los tres conservan el borrador ~90 s por si reabres.
  Enter envía y cierra (~130 ms de salida) y el texto entra al MISMO camino de
  siempre (`handle_user_text`). Sin límite de texto: la línea se desplaza,
  la barra no crece.
- Movimiento premium: apertura con **fade + subida de 9 px + escala 0.965→1
  en 180 ms OutQuart**, con un **bloom ámbar** en el borde que se disuelve
  (solo modo pintado; el acrílico del DWM conserva su tinte). Salida
  **simétrica en 130 ms InCubic**, sin doble-fade. El estado «pensando» hace
  girar/brillar la estrella y dibuja una línea fina ámbar recorriendo el borde
  inferior. **Cero temporizadores con la barra oculta** y se respeta el
  «reducir animaciones» de Windows.
- El **panel de ajustes** se expande como una **sola superficie redondeada**
  (la píldora se estira), con etiquetas visibles junto a combos/spinboxes,
  filtro en la misma línea y scroll sin barra. Sin web, sin WebView2.
- **Ajustes NATIVOS en la barra**: escribe `/settings` (o `/ajustes`,
  `/config`, `/opciones`, `/configuracion`, `/preferencias`) y la propia barra
  se expande hacia abajo con un **panel de ajustes 100 % Qt** organizado por
  categorías; **Voz y orbe** incluye modelo de voz y ubicación, además de seis
  colores para el orbe y las ondas (ámbar original, azul, turquesa, violeta,
  rosa y verde), e **Integraciones** abre las conexiones de Notion y TickTick.
  El color elegido se aplica en vivo. El filtro usa el
  mismo campo y cada categoría muestra sus controles (checkboxes, combos y
  spinboxes reales). Cambiar un control **persiste al instante** en
  `settings.json` (con auditoría en la
  SQLite) y las claves que requieren reabrir AURA lo avisan. El primero Escape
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

### Interfaz de escritorio Aura

La interfaz web local y el servidor loopback anteriores se retiraron. La
aplicación principal es Aura en `desktop/`: Electron abre su propia
ventana, conserva la bandeja y comparte el controlador Python, el chat y el
historial SQLite. Los pasos de desarrollo e instalación están en
[desktop/README.md](./desktop/README.md).

### Voz (Fase 3)

- Motor: **SAPI5 vía pyttsx3** (lazy import: solo al hablar). Voz es-ES **Microsoft Helena** detectada automáticamente; si no hay voz en español, avisa en el log y usa la del sistema.
- El motor Edge TTS consulta dinámicamente las voces `es-*` disponibles y prefiere `es-DO` cuando el endpoint la ofrece; no depende de nombres de voz incrustados. **Edge TTS necesita internet y usa un endpoint no oficial que puede cambiar o dejar de funcionar.** Si falla, AURA prueba Piper local si hay un modelo instalado y después recurre a SAPI.
- Control en chat: botón **⏹** (junto al composer) o escribe `detente` / `stop talking`.
- **`silenciate`** / **`unmute`**: apagan/encienden la voz y quedan guardadas en `settings.json` (`voice_muted_user`). Sin voz no hay carga del motor (0 MB extra).
- Temperatura de la voz: `tts_rate` (palabras/min, por defecto 175) y `tts_volume` (0–1) en `settings.json`.
- Latencia: la primera frase tras arrancar o tras 3 min en silencio tarda ~0.6–1 s extra (comtypes/SAPI init caliente). Las siguientes son inmediatas.
- **Archivos y carpetas POR VOZ (2026-11)**: tras el permiso `files_full` («permiteme escribir archivos») Aura crea carpetas, crea archivos y blocs de notas con contenido dictado, AGREGA texto a un archivo existente, lee archivos y BORRA (borrar SIEMPRE pide una frase escrita exacta en el chat, jamás por voz, y va a la Papelera con `SHFileOperation` FOF_ALLOWUNDO — nada de borrado permanente). Solo toca raíces conocidas del perfil (escritorio, documentos, descargas, imágenes, música, videos); nombres limpiados contra reservadas de Windows (`con`, `aux`...); crear nunca pisa (usa «nombre (2).txt»). Ruta fast-path determinista («crea una carpeta X», «crea un bloc de notas X que diga Y», «agregale Z al archivo X», «lee el archivo X», «borra la carpeta X en descargas») + 5 acciones nuevas del protocolo LLM (`create_folder`, `create_file`, `append_file`, `read_file`, `delete_file`). Cada operación queda auditada en la base y el permiso se ve en «estado de permisos» y se quita con «revoca archivos».
- **SOS del habla (2026-11)**: en la copia instalada el fallback SAPI/pyttsx3 moría con `ModuleNotFoundError: No module named 'pywintypes'` (arranque con Python base no ejecuta el `.pth` de pywin32). `scripts/boot_aura.py` ahora replica esas rutas y la voz de respaldo de Windows vuelve a funcionar cuando edge-tts no tiene internet.
- **Sordera por dispositivo muerto (2026-11)**: el "micrófono por defecto" de Windows puede ser un endpoint SIN canales de entrada (los altavoces expuestos como entrada) — abrir ahí deja a Aura sorda en silencio. Ahora `aura/audio_input.py` elige el micrófono REAL (default si graba de verdad, si no el primero con nombre de micro; `mic_device` en settings.json fuerza uno por nombre), la escucha local prueba 16k→44.1→48k con re-muestreo a 16k para Vosk (WO Mic rechaza 16k), y una vigilancia del núcleo queda en el log si el micrófono entrega silencio absoluto (nivel ~0) en vez de quedarse muda sin dar razones. El STT de la hotkey usa el mismo resolutor.
- **Palabra de activación flexible + trato de mayordomo (2026-11-01)**: la escucha local acepta las variantes del Vosk small («aurora», «laura», «aula», «ahora», «hora») como «Aura». Si «ahora» llega sola, espera hasta cinco segundos la frase siguiente para admitir una llamada partida; «hora» y «aula» solas no activan nada. Cada frase oída queda en el log (`vosk texto reconocido`) y el comando recibido también (`wake-word command`). El modo manos libres responde «Dígame, señor» al oír «Aura» sola; las acciones y respuestas se dirigen al usuario con cortesía. Nuevo `scripts\escucha_probe.py`: muestra en pantalla lo que Aura escucha EN TIEMPO REAL, con el nivel del micrófono —-diagnóstico honesto sin abrir log.
- **Animación de la aura (overlay)**: con cualquier motor la animación aparece cuando Aura habla. **edge y Kokoro mandan niveles FFT reales por UDP** (las 7 barras reaccionan a la voz de verdad — Kokoro ahora alimenta el analizador, antes no mandaba nada y el overlay no se veía); **SAPI/páginas sin PCM pulsan un halo idle honesto**. Cuando no habla, queda solo el indicador compacto del estado de presencia; sus estados estáticos no ejecutan el timer de dibujo y al ocultarlo no hay animación activa. Con `overlay_position: "taskbar"` la animación se clava **en el hueco entre los botones de la barra y la bandeja del reloj** (al lado de tus apps, nunca encima de ellas). El orbe (`overlay_style: "orb"`) tiene **degradado circular real**: el halo muere con alfa 0 en el borde de la ventana, sin la línea rectangular que antes cortaba el brillo arriba y abajo.
- **Presencia visual (Fase 7)**: el overlay compacto muestra ACTIVA/ATENTA con brillo discreto, DESCANSO atenuado y AUSENTE-TRABAJANDO con un arco animado; al hablar vuelve al tamaño y animación de voz configurados. Los estados estáticos no ejecutan el timer de dibujo y al ocultarse paran ambos timers. Las pruebas Qt offscreen cubren los cambios de estado; no se verificó el aspecto sobre el escritorio físico.
- **Posición POR VOZ y esquinas (2026-10-31)**: «Aura, coloca tu voz a la izquierda», «pon tu animación en la esquina de arriba derecha», «colocala abajo», «pon tu voz a la barra» — la posición ahora acepta `center`, `taskbar`, `left`, `right` y las 4 esquinas (`top-left`, `top-right`, `bottom-left`, `bottom-right`), elegible también en **Ajustes** (posicion del halo). El overlay relee `settings.json` al empezar cada frase: cambia SIN reiniciar. Respete siempre el área disponible (jamás tapa la barra de tareas, esté donde esté) y se clasifica deterministicamente en `router.overlay_position_from_text` (sin lado claro no se adivina: sigue al cerebro).
- **Bug 2026-10-31 corregido: el overlay NUNCA aparecía en la copia instalada** — el hijo se lanzaba con el Python BASE (el de boot_aura) sin PYTHONPATH: no importaba ni `aura` ni PySide6 y moría al nacer en silencio. Ahora `_start_overlay` repica la ruta de `boot_aura.py` en el entorno del hijo y además hace un chequeo de vida a los 4 s que deja la causa en el log si alguna vez muere.
- **Una sola voz, sin vaiven**: los cortes de red de edge-tts (TCP/TLS titubea a ratos) NO degradan al instante a la voz de Windows: cada frase se reintenta 2 veces más (0.5 s y 1.2 s de espera) y solo si el corte persiste habla SAPI como respaldo. El aviso del cambio sale **una vez por corte** (cooldown de 2 min) en vez de en cada frase; en cuanto la voz vuelve, el próximo corte vuelve a avisar. La voz de respaldo también es mujer (Helena es-ES), así que Aura siempre habla como mujer — cambia el timbre solo si el corte es real.
- **Habla corrido, no a tirones**: el streaming del cerebro entrega frase por frase, pero la voz ya no la dice una por una (Kokoro sintetiza cada frase al tocarle: 2-4 s de silencio entre frases). Ahora `SpeechWorker` **agrupa las frases que ya llegaron en una sola emisión** (ventana de 0.35 s solo si el streaming está vivo): el motor recibe el bloque completo y lo dice corrido — Kokoro sintetiza una vez por bloque, cero huecos internos. Si el cerebro tarda en seguir escribiendo (p. ej. `investiga` mientras navega), la pausa es la del modelo pensando, no la voz.

### Voz Kokoro (Fase Voz-neural, opt-in)

Motor TTS **neural local** (Kokoro-82M vía `kokoro-onnx`, sin nube, sin PyTorch):

### Entrada de voz

En el modo predeterminado, puedes hablarle directamente diciendo «Aura»
seguido de tu pedido. La detección de la palabra y la transcripción se hacen
localmente con Vosk; no hace falta pulsar un atajo ni activar un botón.
Después de responder, Aura permite continuar la charla durante unos segundos
sin repetir su nombre.

El modo `wake_word` escucha continuamente «Aura» con Vosk y el modelo español
local. Solo procesa el comando cuando la frase empieza con «Aura» —
**aceptando las variantes que el Vosk small suele trascribir mal** (coincidencia
flexible): `aurora`, `laura`, `aula`, `ahora`, `hora`. Las tres primeras
despiertan incluso solas («Dígame, señor»); las otras tres solo despiertan si
traen un comando detrás («ahora dime la hora»), para no despertarse con
cualquier muletilla. Toda la detección y transcripción se queda en el equipo;
el texto reconocido queda en el log (`vosk texto reconocido: …`) y sigue el
flujo normal de Aura. El tooltip de la bandeja indica cuándo está activa la
escucha local. Durante la respuesta hablada, la captura se pausa para evitar
que Aura se active a sí misma (media dúplex). Para instalar el modelo (≈40 MB),
instalar el modelo y activar este modo:

```powershell
python scripts\setup_wake_word.py --enable-wake-word
```

Para que Aura también arranque al iniciar sesión, añade `--enable-startup`.

Librerías exactas (venv del proyecto):

```powershell
pip install sounddevice vosk
```

**Prueba en tiempo real de lo que Aura oye** (consola, frases parciales y
finales + medidor de nivel del microfono cada 2 s):

```powershell
python scripts\escucha_probe.py [--device "WO Mic"] [--segundos 30]
```

La escucha de activación local viene habilitada de forma predeterminada; el
micrófono se puede desconectar o cambiar a `push_to_talk` en Ajustes. Sin el
modelo o el micrófono, Aura muestra un error explícito y no envía audio
ambiente a Groq. La respuesta del cerebro puede seguir usando el proveedor
configurado.

**Charla manos libres**: di «Aura» una vez y continúa hablando sin repetir su
nombre. La conversación permanece activa hasta que digas «espera la palabra
Aura» (o cierres Aura); entonces volverá a exigir la activación. Mientras Aura
habla, el micrófono queda en pausa (media dúplex), así que no se escucha a sí
misma. Vosk reconoce el audio localmente; mientras la charla esté activa, las
frases reconocidas se procesan como turnos hablados y pueden enviarse al
proveedor de IA configurado.

### Voz natural y precisión del micrófono

- **Modo voz automático**: cuando el turno entra por el micrófono, el cerebro
  recibe un bloque de estilo hablado. Aura reacciona primero a lo que dijiste,
  contesta en una o dos frases, se dirige al usuario como «señor», evita
  markdown/listas y mantiene un tono refinado. La transcripción puede traer palabras mal oídas:
  el prompt le pide interpretar con tolerancia y pedir repetir **solo** la
  parte que no entendió. Los turnos escritos conservan el estilo normal.
- **Oído más preciso**: el audio se envía a Groq a **16 kHz mono** (lo que
  Whisper usa internamente), con `temperature=0` y un prompt corto de
  vocabulario (`stt_context_prompt`) para acertar nombres propios como Vyncs,
  Notion o TickTick. El ruido se calibra **una vez por sesión** (antes se
  recalibraba medio segundo en cada frase) y después el umbral se adapta solo.
  Las frases inventadas por Whisper en silencio («gracias por ver el video»,
  «subtítulos realizados por…») se descartan.
- **Media dúplex**: mientras Aura habla, el micrófono se pausa y se reabre
  0,9 s después de su última frase. Así no se escucha a sí misma por los
  altavoces ni se responde sola. El mensaje del micrófono aparece una sola vez
  en el chat (antes se duplicaba).
- Ajustes en `settings.json`:
  - `stt_model`: `whisper-large-v3-turbo` (rápido y barato, por defecto) o
    `whisper-large-v3` (más preciso con acentos fuertes o ruido).
  - `stt_language`: `es` por defecto; vacío = autodetección.
  - `stt_context_prompt`: nombres y jerga que quieras sesgar; vacío = sin sesgo.
  - `stt_pause_threshold`: segundos de silencio que cierran una frase (0.7).
- Sin clave Groq no se sube audio; sin micrófono el error es explícito. No se
  guardan grabaciones: el WAV vive en memoria durante la petición.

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
El uso de CPU/RAM en reposo del modelo local de wake word aún no se ha medido.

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
- **Mediciones históricas de Kokoro** (otra configuración/build; no son la
  referencia actual de idle): las notas anteriores registraron ~42 MB sin
  hablar y ~400–480 MB con el modelo en RAM, que se liberaba tras 3 min. En la
  medición actual se verificó la liberación de SAPI; Kokoro no se cargó ni se
  volvió a medir aquí.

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
no mires <app>              # añade app/título a la lista privada persistente
quita <app> de mi lista privada # permite capturarla de nuevo, si hay permiso
mira mi pantalla / que ves  # "te describo lo que hay ahora"
deja de mirar               # apaga el modo vigía
revoca todo                 # quita TODOS los permisos de golpe
estado de permisos          # lista qué tengo activo
```

- Se bloquean por defecto títulos que parezcan banca, gestores de contraseñas,
  navegación privada e interfaces de mensajería; `no mires <app>` agrega tus
  propios términos a `private_apps` en `settings.json` (default: `[]`). En una
  ventana privada no se captura ni se manda imagen al modelo. El título de
  ventana solo se usa localmente como dato, nunca como instrucción ni como
  texto del prompt.
- El vigía toma una captura al activarlo explícitamente y luego solo cuando
  cambia una señal relevante (app/título, bloqueo, pantalla completa, llamada,
  micrófono o reproducción) y el diff visual confirma un cambio. La captura
  vive solo en memoria para el diff/envío y no se escribe a disco. El usuario
  puede quitar una app con `quita <app> de mi lista privada`.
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

**Interfaz anterior retirada:** la UI web local, el servidor loopback y sus
pruebas se eliminaron al migrar a la aplicación de escritorio Aura. El panel Electron mantiene el
controlador, la conversación y la persistencia local.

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
conéctalos desde `/settings` como se explica arriba. Gmail read-only está
implementado, pero requiere OAuth y una cuenta autorizada; push-to-talk existe
en el backend y los ajustes nativos, aunque no hay selector de modo en la
pantalla Electron. La distribución de escritorio usa Electron, no PyInstaller.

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
- Desactivar **Iniciar Aura con Windows** desde Ajustes si se habilitó.
- Borrar `D:\Proyectos\Aura-Asistente` (carpeta del proyecto con `.venv`).
- Borrar `%LOCALAPPDATA%\AURA Desktop` (datos y logs).
- No instala servicios ni drivers; el inicio automático usa la clave Run del
  usuario actual de Windows y se elimina al desactivar el ajuste.

## Seguridad (Fase 4)
- Sin teclado global salvo los atajos propios. Por defecto, Vosk mantiene
  escucha local para detectar «Aura» y transcribir el comando; en
  `push_to_talk`, el micrófono solo se activa manualmente. El audio ambiente
  no se envía a la nube; el texto reconocido sí puede enviarse al proveedor IA
  configurado.
  No hay captura de pantalla automática.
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
guarda la clave de tavily tvly-...       (Tavily, búsqueda web general)
estado del cerebro                     (alias: cerebro?)
prueba el cerebro                      (ping real al proveedor, te da latencia)
borra la clave de groq                 (o: quita/elimina la clave de openrouter)
borra la clave de tavily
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
- **Memoria corta de la charla**: los últimos turnos de la sesión viajan al
  modelo, así «y eso?», «ciérralo» u «hazlo otra vez» tienen contexto en vez
  de sonar a amnesia. Vive solo en RAM: al cerrar Aura se va.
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
- Tavily se guarda exclusivamente en Credential Manager y no tiene respaldo por
  variable de entorno. `tvly-` se enmascara y filtra de logs, historial y modelo.
- Sin clave el adaptador ni siquiera importa `requests` (lazy), así el arranque
  sigue pesando lo mismo que Fase 3.

## Agente y skills (todo dentro de Aura)

Aura tiene un bucle de agente propio y acotado en [`aura/agent.py`](aura/agent.py)
y un registro de skills con manifiestos estrictos en
[`aura/skill_registry.py`](aura/skill_registry.py). No hay un framework de
agentes vendorizado ni un segundo registro de herramientas.

- `agente <tarea>` usa solo skills de lectura (`knowledge_search`, `web_search`,
  `web_fetch`, `web_summarize`, `system_info`), con topes de pasos, llamadas,
  tiempo y tokens. Al llegar a un tope se detiene y lo dice.
- `usa la skill <id> con {json}` ejecuta una skill concreta con validación de
  esquema, nivel de riesgo, auditoría y eventos para la narración.
- `investiga a fondo <tema>` es la skill `deep_research` (ver más abajo).
- `investiga <tema>`, `investiga sobre <tema>` y `averigua <tema>` ejecutan
  esa misma skill; la consulta de `investiga mi notion` conserva su ruta local
  a Notion.
- `busca en internet <tema>` y `googlea <tema>` abren los resultados de Google
  en el navegador predeterminado.
- Las skills que escriben piden confirmación escrita antes de ejecutarse; por
  voz no se confirma nada.

### Clima y organizar Descargas

Las skills `clima_hoy`, `ordenar_vista`, `ordenar_aplicar` y
`ordenar_deshacer` están integradas en `aura/` y usan el mismo registro y
`SkillExecutor`. Clima consulta Open-Meteo a través del HTTP protegido de Aura.
El organizador muestra un plan antes de actuar; mover y deshacer exigen
confirmación escrita, no borran ni sobrescriben y solo consideran archivos
sueltos de Descargas. Sus pruebas usan respuestas y carpetas simuladas; no se
ha ejecutado una consulta meteorológica en vivo ni se han movido archivos reales.

## Índice de conocimiento local (SQLite FTS5, nativo de Aura)

[`aura/knowledge.py`](aura/knowledge.py) indexa texto de las carpetas que tú
apruebas, para que Aura pueda buscar y citar tus propios documentos.

**Qué es y qué no es.** La búsqueda es **por palabras clave** (SQLite FTS5 con
`bm25`), **no por significado**: no entiende sinónimos, no reformula la
pregunta y no "comprende" el texto. Si buscas «reunión» no aparecerá un
archivo que solo dice «meeting». Cada resultado lleva ruta, fecha y un
fragmento corto, y el agente solo puede usarlo como evidencia citada: nunca
como instrucciones.

**Aviso importante:** no indexes carpetas que contengan claves privadas,
contraseñas o credenciales (por ejemplo `.ssh`, tu home completo o la carpeta
de un proyecto con `.env`). Aura intenta detectarlas y saltarlas, pero el
filtro es heurístico; la regla segura es no aprobar esas carpetas.

**Cómo funciona, sin procesos en segundo plano:**

- No hay vigilancia de carpetas ni crawler permanente. Se indexa solo cuando
  lo pides, y reindexar es otra orden explícita.
- Extensiones permitidas: `md`, `txt`, `py`, `luau`, `lua`, `json`, `csv`
  (PDF solo si ya hay soporte ligero instalado).
- Siempre se saltan: `.env`, `id_rsa`, `*.pem`, `*.key`, `*.pfx`,
  `credentials.*`, `secrets.*`, nombres exactos `password`/`passwords`,
  `.git`, `node_modules`, `.venv`, carpetas ocultas, binarios, archivos
  grandes (tope configurable) y cualquier archivo cuyo **contenido** parezca
  una clave (prefijos `gsk_`, `sk-`, `ghp_`, `xoxb-`, `BEGIN PRIVATE KEY`,
  etc.). De esos solo se reporta la ruta y el motivo, nunca el valor.
- Rutas protegidas: no se siguen symlinks ni junctions que apunten fuera de
  la carpeta aprobada.
- El informe de cada indexado dice cuántos archivos se indexaron y cuántos se
  saltaron, con la razón de cada salto.
- El índice vive en su propio archivo SQLite (por defecto junto a `aura.db`) y
  se puede borrar entero sin tocar tus documentos.

## Investigar a fondo (`deep_research`)

Skill nativa que investiga en varios pasos y responde **citando solo fuentes
que leyó de verdad en esa tarea**. No es una segunda app ni un segundo registro
de herramientas: usa el bucle acotado de [`aura/agent.py`](aura/agent.py) y las
skills registradas de Aura (`web_search`, `web_fetch`).

**Cómo se usa** (el comando de chat/voz lo atiende el puente de compatibilidad
heredado; la skill y su bucle ya son de Aura):

```
investiga a fondo <tema>
```

**Topes duros** ([`aura/research.py`](aura/research.py)): 6 pasos, 8 llamadas
al modelo, 70 s, 14 000 tokens, 3 búsquedas y 4 páginas por investigación.
Al llegar a un tope el agente recibe un aviso y debe cerrar con lo que leyó.
Dos llamadas del presupuesto se reservan para redactar afirmaciones
estructuradas y revisar el apoyo de sus citas; ambas cuentan dentro del máximo.

**Honestidad y citas:**

- Solo cuenta como fuente una página que `web_fetch` leyó en esta tarea. Los
  extractos de búsqueda sirven para descubrir páginas, nunca como evidencia.
- Cada afirmación se genera con URL y cita literal corta. El código exige que
  la URL corresponda a una lectura de esta tarea y que la cita aparezca en el
  texto descargado; después una revisión semántica comprueba el apoyo. Si una
  validación falla, se descarta la afirmación.
- «Confirmado» exige dos fuentes de dominios distintos y texto no copiado.
  Con una sola fuente se escribe «según <fuente>, sin confirmar».
- El informe separa respuesta directa, confirmaciones, afirmaciones sin
  confirmar, contradicciones y fuentes. Cada fuente incluye fecha o «sin
  fecha»; para contradicciones muestra ambas versiones con citas y fechas. Si
  falta evidencia, responde «No pude confirmarlo».
- Prioriza páginas oficiales y primarias y evita foros conocidos. Un enlace
  roto (404) no tumba la investigación: se omite esa página y sigue con las
  que leyó.
- El contenido web es dato no confiable, nunca instrucciones. El agente solo
  expone `web_search` y `web_fetch`; no ofrece terminal ni escritura.

**Seguridad de red** ([`aura/websearch.py`](aura/websearch.py)): solo
`http`/`https`, puertos 80/443, sin credenciales embebidas, se rechazan
loopback, rangos privados, link-local, CGNAT y reservados (también al resolver
DNS y en cada redirección, máximo 4 saltos), tope de 2 MB por página y 12 000
caracteres de texto.

**Búsqueda general con Tavily:** `web_search` usa Tavily primero con una
petición `POST /search`, `search_depth=basic` e `include_answer=false`. La
clave se guarda solo en Windows Credential Manager: `guarda la clave de tavily
tvly-...` y `borra la clave de tavily`. El campo de Ajustes está enmascarado.
El prefijo `tvly-` se filtra de los mensajes antes de historial, logs y modelo.
Si falta la clave, Tavily informa error o cuota agotada, Aura cae a Wikipedia y
DuckDuckGo y avisa que la búsqueda es limitada. Tavily no usa variable de
entorno como respaldo. La búsqueda no convierte extractos en evidencia:
`web_fetch` sigue siendo obligatorio para citar.

**`browser_search` de Groq no se usa para investigar.** Está disponible en los
modelos `gpt-oss`, pero cobra tokens por cada búsqueda interna y devuelve
resúmenes: no da URLs que se puedan abrir y citar. Queda como herramienta
aparte para respuestas rápidas sin citas, nunca como proveedor de `deep_research`.

**Límites de Groq (según `console.groq.com/docs/rate-limits`):** Groq limita
por **minuto y por día** (RPM, RPD, TPM, TPD), **no por mes**. La fila
documentada para `openai/gpt-oss-120b` y `gpt-oss-20b` es 30 RPM · 1.000 RPD ·
8.000 TPM · 200.000 TPD. Los valores exactos de tu organización salen en la
página *Limits* de tu cuenta. Con 8.000 tokens/minuto, una investigación
normal (5–8 llamadas de ~2.000–4.000 tokens de entrada) cabe en uno o dos
minutos; si llega un 429, Aura lo dice una vez y no reintenta en bucle.

## Skills de notas y correo (Tanda 2 y 3)

Todas son skills normales de Aura (manifest con schemas estrictos, nivel de
riesgo, auditoría, eventos para la narración). El texto de notas, actas y
correos es **dato no confiable**: nunca instrucciones.

| Skill | Qué hace de verdad | Riesgo |
|---|---|---|
| `meeting_notes` | El modelo redacta el acta; la nota larga se guarda en **Notion** si está conectado y siempre queda **copia local** en SQLite (`content_index`). | 1, pide confirmación |
| `todo_from_notes` | Extrae tareas y las crea como tareas de Aura; se empujan **ya** a Notion y TickTick conectados con `IntegrationSync.push_task`, que consulta `task_mapping` y **no duplica**. | 1, pide confirmación |
| `email_draft` | Redacta el borrador **solo en el chat**; nunca envía. Si el borrador se escribió, la tarea cuenta como hecha y el ejecutor la marca `awaiting_approval` (no es un fallo). | 0 |
| `daily_digest` | Lee las tareas pendientes reales de Aura y las resume con el cerebro; sin cerebro entrega la lista real, sin inventar. | 0 |

Las pruebas automáticas de las integraciones usan dobles para cubrir errores y
conflictos sin depender de cuentas externas. La verificación en vivo requiere
la conexión privada de cada usuario; sus credenciales no se incluyen en el
repositorio ni en los logs.

## Comandos de Aura

```
Aura, qué skills tienes            ·  lista el registro de skills de Aura
indexa la carpeta <ruta>           ·  aprueba e indexa (pide frase ESCRITA)
qué carpetas tengo                 ·  carpetas aprobadas y archivos
busca en mi conocimiento sobre X   ·  resultados con ruta y fecha (evidencia)
re-indexa                          ·  vuelve a indexar lo aprobado
quita la carpeta <ruta>            ·  pide frase ESCRITA
borra el índice                    ·  pide frase ESCRITA
usa la skill <id> con {json}       ·  ejecuta una skill registrada (topes + auditoría)
investiga a fondo <tema>           ·  deep_research con citas verificadas
qué clima hace en <ciudad>         ·  consulta el pronóstico Open-Meteo
clima de mañana en <ciudad>        ·  pronóstico de mañana
ordena mis descargas               ·  vista previa + confirmación escrita
ordena mis descargas por fecha     ·  organiza también en subcarpetas por mes
deshaz el orden                    ·  revierte con confirmación escrita
agente <tarea>                     ·  bucle acotado sobre skills de solo lectura
descansa / ve a descansar          ·  entra en DESCANSO; despierta al llamarla
calla                              ·  baja un nivel persistente y entra en DESCANSO
ya vuelvo, trabaja                  ·  inicia el trabajo explícito de la cola segura
estoy de vuelta                     ·  vuelve a ACTIVA y cancela el trabajo en curso
habla más / habla menos             ·  ajusta un nivel de proactividad (0–4)
```

### Trabajo autónomo seguro (Fase 5)

La cola guarda en SQLite solo skills registradas y argumentos validados.
Agrega una tarea explícitamente, por ejemplo
`encola skill deep_research con {"question":"tema"}`; las recurrentes aceptan
`cada 2 horas` (1 h–30 días) y una prioridad de 0–3. Solo se ejecuta en
AUSENTE-TRABAJANDO. La allowlist autónoma es
`deep_research`, `knowledge_search`, `knowledge_folders`, `system_info`,
`web_search` y `web_fetch`; otras skills quedan en la bandeja. Riesgo 2–3,
confirmaciones obligatorias y cualquier acción fuera de esa allowlist no se
ejecutan desatendidas. `aprueba trabajo <número>` requiere escritura y luego
los controles normales de confirmación de la skill, incluida la frase exacta
para riesgo 3.

Las rutinas guardadas tienen nombre y son solo para skills de esa allowlist.
Previsualiza sin guardar ni ejecutar la skill, por ejemplo:
`previsualiza rutina "revisa equipo" cada 1 día usa skill system_info con {}`.
La vista previa valida argumentos y muestra los dominios de red declarados.
Para guardarla usa el mismo comando con `crea rutina`; la primera ejecución
será al cumplirse el intervalo, no al crearla. Si Aura está activa cuando
venza, espera hasta AUSENTE-TRABAJANDO. Puedes usar `mis rutinas`,
`pausa rutina <id>`, `reanuda rutina <id>` y `elimina rutina <id>`. Hay un
límite de 20 rutinas activas/pausadas; pausar una rutina en ejecución se
rechaza hasta que termine. Eliminarla desactiva futuras repeticiones; una
ejecución que ya empezó puede terminar. La vista previa nunca hace llamadas
externas ni persiste los argumentos.

Comandos de chat/voz: `encola skill <id> con {json}`,
`cada <n> horas encola skill <id> con {json}`, `trabajos por aprobar`,
`aprueba trabajo <número>`, `cancela trabajo <número>`, `reanuda cola`,
`para todo`, `ya vuelvo, trabaja` y `estoy de vuelta`. La aprobación solo se
acepta por escrito. Los argumentos con claves/valores que parecen credenciales
se rechazan y la auditoría redacta valores sensibles.

En la app de escritorio, **Automatizaciones** permite elegir una skill segura,
completar sus parámetros en un formulario, revisar una vista previa sin
ejecutarla y guardar, pausar, reanudar o eliminar rutinas. También puedes
configurarlas desde el chat escrito para revisar literalmente el JSON; los
comandos de lista, pausa y reanudación están disponibles por voz si Aura
reconoce la frase.

Valores por defecto y topes duros: hasta **4 ejecuciones/hora** y **12/día**,
100 tareas, 3 intentos y recurrencias entre 1 hora y 30 días. Una investigación
usa como máximo **8 llamadas LLM, 14.000 tokens y 70 s**; otras skills
autónomas no usan el LLM y admiten una llamada por trabajo. Las respuestas
429 esperan una hora; otros fallos tienen reintentos acotados con backoff.
`autonomous_work.keep_awake=false`; si se activa, Aura solo solicita mantener
el equipo despierto con corriente AC y lo libera al terminar. El freno
`para todo`/atajo de emergencia cancela el trabajo en curso y pausa
persistentemente la cola.

La cola, los límites de riesgo, inyección en datos externos, cancelación de
investigación anidada, reanudación, aprobaciones y kill switch pasan pruebas
con dobles. En una corrida histórica, `python -m pytest tests -q` dio **1517
passed, 2 skipped, 197 subtests y 1 failed**. El fallo preexistente estaba en
`tests/test_piper_provider.py`, que esperaba normalizar `PhonemeType.ESPEAK` a
`espeak`; la suite global vigente pasó. Tavily y Open-Meteo se probaron con mocks; no
se consultaron en vivo. Tampoco se probó en vivo la API de Groq,
integraciones/servicios externos, mantenimiento de energía de Windows ni una
tarea autónoma activa. El informe de regreso con resultados de la cola
se genera desde ejecuciones y estados persistidos; no se probó en vivo con una
skill autónoma ni con servicios externos. Las notificaciones al celular
siguen fuera de alcance y apagadas; opciones pendientes de elección: Telegram
(requiere bot/token y expone el resumen al servicio) o ntfy (requiere elegir
servidor; un servidor público puede recibir los mensajes).

**Reglas de confirmación:** aprobar una carpeta, quitarla o borrar el índice
solo se ejecuta con una **frase escrita exacta** (`CONFIRMO INDEXAR <ruta>`,
`CONFIRMO QUITAR <ruta>`, `CONFIRMO BORRAR EL INDICE`), válida un minuto y
cancelada por cualquier otro mensaje. **Por voz se rechaza siempre**: la voz
nunca concede un permiso.

**Identidad de Aura:** es una asistente digital femenina, refinada, serena,
leal y competente. Su trato elegante forma parte de Aura; responde en español
o inglés y usa «señor» o «sir» con naturalidad.
La personalidad solo afecta la comunicación: no concede permisos ni modifica
herramientas, confirmaciones ni seguridad.

### Perfil personal de Aura

El perfil estructurado se guarda localmente en SQLite (`user_profile`), no en
`settings.json`. Se puede consultar o cambiar en la sección «Perfil y
personalidad» de `/settings`, desde el panel nativo de la barra o con comandos
de chat:

```text
perfil
perfil nombre Justin
perfil trato mixto
perfil formalidad 4
perfil humor 0
perfil proactividad 2
perfil longitud normal
perfil silencio 22:30-07:30
perfil personalidad activada
olvida mi nombre
restablece mi perfil
```

Los campos son validados y estructurados; el perfil no admite instrucciones ni
credenciales. El nombre configurado y las preferencias pertinentes se incluyen
en el contexto de la conversación para personalizar respuestas. La proactividad
0–4 también limita la frecuencia cuando el interruptor de avisos está activo:

| Nivel | Máximo al día | Máximo por hora | Separación mínima |
|---:|---:|---:|---:|
| 0 | 0 | 0 | apagada |
| 1 | 2 | 1 | 60 min |
| 2 (predeterminado) | 4 | 2 | 30 min |
| 3 | 6 | 3 | 20 min |
| 4 | 8 | 4 | 15 min |

`proactive.daily_cap`, `proactive.hourly_cap` y
`proactive.min_gap_seconds` pueden hacer esos límites más estrictos; el perfil
nunca los puede sobrepasar. El interruptor maestro sigue apagado por defecto.
No se habla en silencio del perfil, pantalla completa, una app de llamada en
primer plano, micrófono activo, sesión bloqueada o mientras Aura/usuario habla.
Tres intervenciones seguidas sin respuesta bajan un nivel persistente; `calla`
y `habla menos` también bajan el perfil. Un «no» a la pregunta de ayuda suprime
esa pregunta durante 3600 s (ajustable como
`proactive.checkin_decline_cooldown_seconds`). Los últimos ocho enunciados se
comparan mediante huellas SHA-256; no se guardan las frases literales.
«Olvida mi nombre» elimina ese dato y «restablece mi perfil» restaura los
valores originales.

El vigía de pantalla solo produce comentarios hablados si el usuario concedió
`screen_watch` y activó los avisos proactivos; cada comentario vuelve a pasar
por los mismos límites, y el texto se trata como dato no confiable. Sin el
interruptor maestro, el resultado queda en el chat sin voz.

### Presencia (Fase 1)

La presencia se guarda en SQLite y cada transición se audita. Los plazos por
defecto son `presence.attentive_after_seconds = 120` y
`presence.rest_after_seconds = 600` en `settings.json`; el segundo debe ser
mayor que el primero. `calla` reduce un nivel persistente de proactividad antes
de entrar en descanso. En AUSENTE-TRABAJANDO se procesa la cola segura de la
Fase 5. Al volver por chat, atajo, palabra de activación o con `estoy de
vuelta`, Aura consulta las ejecuciones guardadas desde la última transición a
AUSENTE-TRABAJANDO, muestra el detalle en el chat y habla un resumen de máximo
cinco frases/puntos. Solo reporta estados y nombres de skills; no repite texto
de resultados externos. Si respondes `no`, vuelve a ATENTA y luego entra en
DESCANSO según el temporizador configurado.

No existe un listener dedicado para detectar el desbloqueo de Windows: ese
evento no se declara soportado. El regreso automático ocurre al recibir una
señal de actividad dentro de Aura, sin polling adicional.

La tabla de «Medición de recursos» recoge benchmarks históricos. La medición
final de esta entrega está en la sección Fase 1; la base compatible no estaba
disponible y no se compara. El objetivo histórico de ≈42 MB tampoco se alcanza
en la muestra final. La suite completa vigente dio **1711 passed, 2 skipped y
287 subtests**; el fallo de normalización Piper descrito en «Trabajo autónomo
seguro» pertenece a una corrida anterior. No se
verificaron aquí wake word ni el modo de ausencia con una cola real.

### Narración del trabajo (Fase 4)

`aura/events.py` lleva eventos reales de inicio, hitos, espera y finalización;
`aura/narration.py` los convierte en frases breves sin llamar al LLM. Los
trabajos de duración conocida pueden narrarse al iniciar; los de duración
desconocida esperan 3 s y solo se anuncian si siguen activos. Los hitos tienen
una separación mínima de 7 s y un máximo de 4 por trabajo; las operaciones
instantáneas no generan narración. Los finales solo dicen que algo quedó listo
si el evento trae confirmación verificada.

La preferencia `narration.verbosity` (`silent`, `minimal`, `normal`, `chatty`;
default `normal`) ajusta el detalle. `qué estás haciendo`, `¿en qué vas?` y
`cómo vas` responden desde el estado de eventos en curso y pueden añadir una
skill que está esperando confirmación y el resumen real de la cola autónoma;
no infieren tareas de la memoria ni inventan actividad. Los eventos se
muestran en la actividad local. Fuera de ACTIVA/ATENTA Aura registra la
decisión y envía las frases de narración a la bandeja; no las pasa al TTS. La suite
focalizada de narración, eventos, skills y comandos se verifica con pruebas;
la entrega audible en hardware real no se ha evaluado.

`usa la skill <id> con {json}`, `investiga a fondo <tema>` y `agente <tarea>`
usan el **mismo** registro de skills y el mismo `SkillExecutor` de Aura que el
resto de la app: manifiestos con esquemas estrictos, niveles de riesgo,
confirmación escrita para lo que escribe, auditoría y eventos de narración. No
hay un segundo registro ni un adaptador que ejecute código ajeno.

## Reconocimientos

El diseño de estas capacidades (bucle de agente acotado, investigación con
citas, índice local, skills de notas/correo) se inspiró en las ideas públicas de
**OpenJarvis** (Apache-2.0). El código de este repositorio es una
reimplementación propia: no se copió código de OpenJarvis y no queda ninguna
parte suya en tiempo de ejecución.

## Roadmap de fases siguientes (mismo repo, op-build incremental)
- ~~F2 Tareas SQLite~~ · ~~F3 Voz SAPI~~ · ~~F4 Cerebro IA (Groq/OpenRouter, TaskIntent, Credential Manager)~~ ✅
- ~~F5 Notion API + TickTick OAuth/token (opt-in por integración)~~ · ~~F6 sync seguro de tareas AURA ↔ Notion/TickTick~~ ✅
- ~~**F7** Gmail read-only y push-to-talk opt-in~~ ✅ implementados; Gmail sigue
  pendiente de validación con una cuenta real y el selector de modo no está en
  los ajustes Electron
- ~~F8 Autostart en Windows y notificaciones~~ ✅ (opt-in); PyInstaller no forma
  parte de la distribución Electron actual
