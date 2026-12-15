# Aura Desktop

La aplicación de escritorio se desarrolla en esta carpeta con Electron, React,
Vite y TypeScript. La ventana se carga dentro de Electron; no abre una página ni
un navegador externo. El guardado de ajustes no incluye claves de API.

El panel usa una estética de centro de control propia: base azul noche,
jerarquía tipográfica clara, navegación lateral permanente, telemetría en vivo
y el núcleo de Aura como foco visual. El cian queda para estados activos y
acciones; el brillo y las animaciones son sutiles y respetan el modo de bajo
consumo y `prefers-reduced-motion`.

## Paleta de comandos y lanzadera

`Ctrl+K` dentro del panel abre la **paleta de comandos**: busca aplicaciones
instaladas, pantallas de Aura, sitios y comandos en un solo lugar. Se navega
con las flechas, se abre con Enter y se cierra con Escape.

La sección **Lanzadera** muestra el catálogo local de aplicaciones con tarjetas
de vidrio y una búsqueda propia. Las dos usan el mismo camino de siempre:

- `aura:get-launchpad` solo lee el catálogo (lista permitida + aplicaciones
  descubiertas en el equipo). No ejecuta nada.
- `aura:launch-app` reenvía el nombre al controlador de Python, que aplica el
  lanzador permitido, el catálogo local y la auditoría SQLite.
- `aura:palette-command` entrega el texto por el canal normal de comandos, con
  sus permisos y confirmaciones.
- `aura:open-section` solo acepta las pantallas conocidas de Aura.

El permiso `open_apps_full` sigue siendo el que decide si se puede salir del
catálogo local. La paleta no amplía permisos.

El estado de presencia (ACTIVA, ATENTA, DESCANSO, AUSENTE-TRABAJANDO) llega
desde el controlador y se muestra en el chip de la barra superior. Si la
presencia está apagada, el chip lo dice.

## Desarrollo

Desde `desktop/`:

```powershell
npm install
npm run dev
```

La ventana HUD debe abrirse como aplicación independiente y aparecer un icono
en la bandeja. El panel tiene animación de entrada y salida con brillo y línea
de escaneo. El botón **Minimizar** la oculta en la bandeja tras la animación;
Aura continúa activa en segundo plano y escuchando la palabra de activación.
`Ctrl+Alt+J` abre y cierra la barra rápida de comandos; no
alterna el panel. Escribe un comando y pulsa Enter para enviarlo a la interfaz,
o pulsa Escape para cerrar la barra. La salida de la barra ahora tiene una transición breve antes de ocultarse.

La barra conserva el diseño original de Aura: píldora compacta de 440 × 46 px,
estrella de marca, entrada de una sola línea y señal de Enter. En esta versión
solo cambia el acento ámbar por cian; conserva vidrio oscuro, posición centrada
en el tercio superior, enfoque automático y cierre al perder el foco.

Di «Aura, abre el panel de control» para abrir el HUD en una ventana normal. El
panel no se oculta al perder el foco: permanece abierto hasta que lo ocultes
explícitamente. Minimizar lo deja en la barra de tareas; el botón de cerrar lo
oculta a la bandeja. Pantalla completa solo se activa con su botón específico.
La navegación lateral se expande suavemente al pasar el cursor. «Salir de Aura»
en el menú de bandeja finaliza la aplicación.

La interfaz web anterior se retiró al completar esta fase; Aura ya no inicia un
servidor local ni abre una página en el navegador.

## Fase 1: recordatorios solicitados y zona horaria

Los recordatorios con hora solicitados por el usuario se guardan en SQLite y
siguen funcionando aunque la proactividad esté apagada, Aura esté en DESCANSO o
el usuario diga «calla». No se cancelan ni expiran por el ciclo de proactividad.
Al iniciar el controlador y al volver Windows de suspensión, Aura revisa los
vencimientos pendientes; un recordatorio ya confirmado por el sistema no se
duplica tras reiniciar. Si el sistema no acepta la notificación, el recordatorio
permanece pendiente para otro intento.

Comandos en español, tanto por texto como por voz: `mis recordatorios`, `pospón
10 minutos`, `hecho` y `cancela el recordatorio N`. `hecho` resuelve el
recordatorio vencido más reciente; los números corresponden al orden de la lista.
La confirmación de la zona horaria, en cambio, requiere escribir en el chat.

Aura habla solo si no está silenciada y el contexto permite interrumpir. En
pantalla completa, llamada, micrófono ocupado, sesión bloqueada, horas
silenciosas u otras condiciones que bloquean la voz, el aviso se muestra como
notificación de Windows con `silent: true`; Aura no reproduce un sonido para ese
recordatorio. Mantener la notificación visible no completa ni cancela el elemento:
usa `hecho` o cancélalo expresamente cuando lo hayas atendido.

En **Ajustes → Quién avisa los recordatorios** se elige **Conservar
comportamiento actual**, **Aura · aviso local** o **TickTick · aviso remoto**.
La primera opción conserva el comportamiento previo. Al guardar una opción
explícita, Aura sincroniza ese criterio con TickTick para evitar avisos
duplicados cuando una tarea está vinculada.

Di o escribe `zona horaria` para ver el identificador de Windows y la zona actual
de Aura. «Cambia la zona horaria de Aura a <zona IANA>» solo prepara una
solicitud; el cambio requiere escribir la frase exacta `CONFIRMO CAMBIAR LA ZONA
HORARIA A <zona IANA>` dentro de dos minutos. Hasta confirmarlo no cambia la zona
ni las fechas existentes. Al aprobarlo se conserva cada `due_utc`, se recalcula
su representación local y no se empujan fechas modificadas a TickTick.

Verificación de desarrollo (desde la raíz del repositorio; solo usa DB temporal
en las pruebas):

```powershell
python -m pytest tests/test_reminders.py tests/test_aura_commands_app.py tests/test_router.py tests/test_integrations.py tests/test_db.py -q
cd desktop
npm run typecheck
npm run build
```

El build y las pruebas con dobles no sustituyen una comprobación manual de la
notificación nativa de Windows, la ausencia de sonido, suspensión/reanudación ni
la cuenta TickTick del usuario. Esas comprobaciones en vivo siguen pendientes.
La suite Python completa reciente terminó con **1711 passed, 2 skipped y 287
subtests**; `npm run build` pasó los gates de seguridad Electron, TypeScript y
Vite. Una única medición final aislada en DESCANSO, con proactividad apagada y
SQLite temporal, registró **117,3 MB RSS / 72,6 MB privados / 0 % CPU** durante
15,1 s. El medidor usa el controlador Python bajo su harness, no la interfaz
Electron; no había medición base disponible para comparar.

## Fase 3: conversación, voz y núcleo visual

El panel Inicio muestra un núcleo SVG/CSS de bajo consumo que cambia entre
reposo, escucha, pensamiento y voz. En **Personalización avanzada → Voz y
rendimiento** se elige entre reactor, anillos y espectro circular, y se ajusta
la intensidad. El visualizador se pausa al ocultar la ventana y reacciona al
nivel capturado por el proceso del micrófono.
La sección Chat comparte historial e IA con los turnos hablados; presenta
respuestas en streaming y Markdown. La voz, memoria, comandos y persistencia
reutilizan el controlador existente, iniciado en un proceso Python separado
sin levantar el servidor web anterior.

Para tener conversación por voz, el entorno debe contar con Python y las
dependencias locales de Aura. El detector Vosk usa `sounddevice` y el modelo
español; configúralo con `python scripts\setup_wake_word.py` desde la raíz.
Si se usa otro intérprete, define `AURA_PYTHON`. Las respuestas del LLM
requieren que haya una clave configurada desde Personalización avanzada de la
aplicación.
Sin clave, Aura muestra la respuesta honesta del cerebro existente; no inventa
una respuesta de IA. La voz usa el motor y el estado de silencio que ya tenga
configurados Aura.

La escucha Vosk y el controlador de conversación son procesos separados de la
interfaz. El texto y la voz entran por la misma ruta del controlador, que
mantiene la protección existente para comandos sensibles.
En **Personalización avanzada → Voz y rendimiento** puedes seleccionar un
micrófono de entrada detectado por Windows y comprobar el nivel en vivo; los
dispositivos repetidos se distinguen por su índice. Guarda los ajustes para
reiniciar la captura con el dispositivo elegido. Aura muestra
la transcripción parcial mientras escucha, pero solo ejecuta una frase final
después de que Vosk detecte el silencio. La captura usa bloques de 100 ms y
remuestreo PCM16 sin depender de `audioop`, que ya no forma parte de Python 3.13+.
En **Personalización avanzada → Voz y rendimiento** puedes activar el overlay
flotante que aparece mientras Aura habla y usar **Probar voz y overlay** para
verificar el motor configurado y su animación. Es un indicador compacto,
anclado a la esquina inferior derecha, que no muestra la transcripción ni el
texto de la respuesta. El visualizador elegido en Ajustes se aplica al momento;
el color de acento, la intensidad y el modo de bajo consumo también se respetan.
El holograma muestra una asistente femenina estilizada con líneas finas, no una
cara fotorrealista. Si el motor TTS falla, Aura lo indica en el chat e intenta
responder con la voz de Windows.

## Fase 4: mapa y ubicación de Windows

La sección **Mapa** obtiene coordenadas con `System.Device.Location.GeoCoordinateWatcher`
en un proceso PowerShell de Windows. No depende de la geolocalización del
navegador. Si Windows deniega o desactiva la ubicación, la interfaz explica
cómo activarla, ofrece abrir `ms-settings:privacy-location` y vuelve a
intentarlo periódicamente. El proceso de ubicación solo se ejecuta mientras
el mapa está visible.

El mapa oscuro utiliza teselas raster públicas de CARTO sobre datos de
OpenStreetMap, sin clave API y con atribución visible. Leaflet administra
directamente la capa base para evitar incompatibilidades de ciclo de vida entre
Leaflet y el adaptador WebGL; el mapa mantiene zoom, marcador, precisión,
selección de locales e imágenes. El proveedor es público, sin SLA ni garantía
de disponibilidad y puede cambiar; requiere internet. Para una
posición precisa, Photon recibe coordenadas redondeadas a cuatro decimales
(unos 11 metros); si no hay conexión, Aura conserva las coordenadas y muestra
que la dirección no está disponible. Si Windows informa una precisión peor que
5 km, Aura no atribuye una ciudad a ese punto impreciso. En **Mapa** puedes fijar
Sosúa, Puerto Plata como respaldo local: Windows sigue teniendo prioridad cuando
reporta una posición más precisa, y puedes quitar el respaldo para volver al modo
automático. El punto manual representa la zona de la ciudad, no una dirección
exacta. Esta preferencia se guarda en la configuración local de Aura; no se envía
a un servicio de geolocalización por IP. Los proveedores de mapas y
geocodificación pueden inferir el área aproximada consultada. El comando heredado `/settings` ya no abre una
ventana adicional ni la interfaz antigua; informa que se debe usar el panel
principal.

**Explorar lugares** consulta OpenStreetMap mediante Overpass con coordenadas
redondeadas a cuatro decimales y muestra locales y servicios etiquetados en un
radio de 5 km. Al seleccionar un lugar se ven los datos disponibles (horario,
dirección, teléfono, web y servicios) y fotos relacionadas de Wikimedia
Commons, junto con autor y licencia cuando existen. La cobertura de fichas y
fotos depende de las contribuciones de cada zona; no todos los lugares tienen
fotografías. Las consultas de lugar y las búsquedas de imágenes se envían a
Overpass y Wikimedia Commons; Aura no abre un navegador para mostrar los
resultados.

### Avisos de directos de Twitch

En chat o por voz, «Aura, dime si Ibai está en directo» consulta Twitch Helix y
responde dentro de Aura sin abrir el navegador. «Aura, avísame cuando Ibai haga
directo» verifica el canal y lo vigila; Aura revisa el estado cada minuto y
avisa por voz, en el chat y en la bandeja al detectar que empieza. La lista se
guarda localmente y la vigilancia continúa mientras Aura esté abierta; al
cerrar Aura se pausa y se reanuda al volver a abrirla. Se requieren credenciales
de aplicación de Twitch guardadas en Aura. Para cancelar: «Aura, deja de vigilar
a Ibai».

Para probarlo, ejecuta `npm run dev`, abre **Mapa** y permite ubicación en
Windows. Si está desactivada, usa **Abrir configuración de ubicación**;
cuando la habilites, el mapa debe actualizarse automáticamente con marcador,
anillo de precisión, dirección y coordenadas.

## Fase 5: clima y telemetría

**Clima** consulta Open-Meteo con las coordenadas del servicio de ubicación de
Windows. Incluye condiciones actuales, sensación térmica, humedad, viento,
precipitación, próximas 12 horas y pronóstico de 7 días. Actualiza cada
10 minutos mientras la sección está visible y guarda el último resultado en
`weather-cache.json` dentro de los datos locales de la aplicación. Si la
conexión falla, marca el dato como **SIN CONEXIÓN** y muestra la última lectura
guardada compatible con la ubicación; nunca sustituye el pronóstico por datos
inventados. Si no hay ubicación, ofrece abrir el mapa o los permisos de
Windows.

**Sistema** lee CPU, memoria, unidad del sistema, batería y tráfico de red con
`systeminformation` desde el proceso principal. La lectura se actualiza cada
15 segundos en Inicio y cada 5 segundos en Sistema; al ocultar la app, detiene
los sondeos y el seguimiento de ubicación. El panel Inicio muestra la carga de
CPU y memoria medidas, no valores de demostración. La ubicación del usuario y
los datos meteorológicos se procesan localmente, salvo la consulta a
Open-Meteo; el mapa conserva sus proveedores descritos arriba.

El núcleo SVG/CSS evita WebGL y la carga diferida mantiene el mapa y sus
dependencias fuera del inicio. En **Personalización avanzada → Voz y orbe**
puedes elegir Reactor, Anillos, Espectro, Ondas (forma de onda horizontal en
el centro) u Orbe; las ondas y el orbe reaccionan al nivel de audio. El modo de
bajo consumo detiene las animaciones decorativas; el visualizador de audio solo
se actualiza mientras Aura escucha o habla, y se pausa al ocultar la ventana.

Para probar esta fase, inicia `npm run dev`, abre **Sistema** y confirma que
CPU, RAM, disco y red se actualizan con valores del PC. Abre **Clima** con la
ubicación de Windows habilitada y conexión a internet; deben aparecer
condiciones actuales, 12 horas y 7 días. Desconectar internet después de una
consulta debe mostrar la última lectura guardada con la etiqueta **SIN
CONEXIÓN**. Cambiar a otra sección o esconder la ventana detiene los sondeos.

### Identidad de voz local

En **Personalización avanzada → Identidad de voz**, crea primero una contraseña
propia de Aura (mínimo 8 caracteres) y registra cinco frases distintas de unos
cuatro segundos en un ambiente silencioso. Aura conserva el vector de voz y el
verificador de contraseña cifrados con `safeStorage`/DPAPI; no conserva audio ni
envía tu voz a servicios externos. La contraseña se deriva con scrypt y nunca se
guarda en texto plano.

Al hablarle, Aura procesa el comando solo si la muestra coincide con el perfil.
Si no coincide, pide una frase aleatoria; los 10 segundos de respuesta empiezan
cuando Aura termina de hablar. Si no verifica la voz, bloquea el panel y las
órdenes de Aura, y permite recuperarlos con la contraseña de Aura o con una
verificación de voz correcta. Tras cinco contraseñas incorrectas, pausa los
intentos durante un minuto. Esto **no bloquea ni desbloquea Windows**: para usar
Windows se mantiene su propio método de inicio de sesión.

Después de confirmar la voz o la contraseña, Aura te saluda «Bienvenido, señor
Justin» una vez por inicio. Solo te identifica después de una verificación real;
tener un perfil guardado no basta. El bloqueo de Aura cifrado sobrevive al
reinicio de la aplicación.

La identificación por voz es una comprobación de conveniencia, no un mecanismo
infalible de autenticación: la calidad del micrófono, el ruido, una imitación o
audio reproducido pueden causar errores. Conserva el PIN/contraseña de Windows
y elimina el perfil y la contraseña de Aura desde los ajustes si ya no quieres
usarlos. Los datos persisten para este usuario de Windows hasta que los elimines
o se pierdan sus datos locales; no se puede prometer que sobrevivan a reinstalar
Windows o perder el perfil del sistema.

## Fase 6: ajustes e instalador de Windows

La configuración persistente incluye nombre y palabra de activación, tono e
instrucciones de IA, voz, color, animaciones, bajo consumo, atajo, inicio con
Windows, comportamiento al cerrar, módulos, estado del micrófono y pista de
dispositivo, overlay de voz y recordatorios voluntarios de hidratación. Las
claves Groq/OpenRouter se cifran con `safeStorage` de Electron; no se guardan en
texto plano ni se incluyen en el proceso de preferencias.

### Recordatorios voluntarios de hidratación

En **Configuración → Hidratación** puedes activarlos explícitamente, definir tu
horario y elegir de 3 a 6 momentos sugeridos, distribuidos a lo largo del día
(no son alarmas repetidas cada cierto número de minutos). El ajuste está
apagado inicialmente; el horario predeterminado es 08:00–22:00 con cuatro
momentos sugeridos. Aura guarda localmente los check-ins que registras con el
botón **Anotar que bebí agua** o diciendo «tomé agua»; no mide el volumen que
bebiste ni te impone una cuota. Si anotas una toma en los últimos 75 minutos, el
aviso de ese momento se omite. También se omite si llevas 10 minutos ausente,
hay una aplicación a pantalla completa o ya pasó la ventana de 20 minutos; no
se acumulan avisos pendientes. Las notificaciones se entregan por el sistema de
Windows.

Comandos: «activa los recordatorios de agua», «pausa los recordatorios de
agua», «estado de mi hidratación» y «cambia mi horario de hidratación de 07:30
a 21:30». Para registrar una toma: «tomé agua». La pauta evita prescribir una
cantidad universal: [CDC](https://www.cdc.gov/healthy-weight-growth/water-healthy-drinks/index.html)
señala que las necesidades varían entre personas y circunstancias; el
[NHS](https://www.nhs.uk/live-well/eat-well/food-guidelines-and-food-labels/water-drinks-nutrition/)
describe sus cantidades generales como una guía. Estos avisos son un apoyo
conductual, no consejo médico; sigue las indicaciones individualizadas de tu
profesional de salud.

El instalador empaqueta workers Python autónomos, el modelo español Vosk y el
modelo Vosk de identidad de voz. En
Windows, desde `desktop/`:

El archivo de identidad de voz no incluye una licencia explícita del modelo.
Antes de publicar o compartir el instalador, confirma que tienes permiso para
redistribuir esos pesos.

```powershell
npm install
npm run typecheck
npm run build
npm run dist:win
```

`dist:win` requiere el entorno raíz `.venv` con PyInstaller y dependencias de
Aura, además del modelo Vosk en
`%LOCALAPPDATA%\AURA Desktop\models\vosk-model-small-es-0.42`. El instalador
NSIS x64 se genera como `desktop\release\AuraSetup.exe`; aparece como Aura e incluye accesos directos
de Inicio y Escritorio y conserva los datos locales al desinstalar.

Para validar la instalación, ejecuta `AuraSetup.exe`, inicia Aura desde
el acceso directo y confirma que abre su ventana y bandeja sin requerir Python
instalado, que `Ctrl+Alt+J` alterna la barra rápida, que el chat responde y que
la palabra de activación inicia la escucha local. Abre y oculta el panel desde
la bandeja y confirma sus animaciones de entrada y salida. En Configuración, cambia el
color o el tono y reinicia: los cambios deben persistir. Guarda una clave de
prueba y comprueba que la interfaz muestra el estado configurado sin volver a
mostrar el valor guardado.

### Widget multimedia

El panel Inicio muestra la sesión multimedia activa de Windows y ofrece
reproducir/pausar, pista anterior y siguiente. **Mostrar widget flotante** abre
una ventana independiente, sin pestaña ni botón propio en la barra de tareas,
siempre encima de las demás ventanas. También se abre desde la bandeja o diciendo
«Aura, abre el widget de música». Solo se oculta con su botón ×, la opción de la
bandeja o el comando explícito de ocultarlo. En Configuración eliges si se coloca
en el escritorio o junto a la barra de tareas; puedes moverlo arrastrando su
cabecera mientras está abierto.

El widget lee las sesiones multimedia de Windows, así que muestra Spotify,
YouTube en navegadores compatibles y otras aplicaciones que publiquen título y
artista en Windows. Las acciones afectan a esa sesión activa; una página o app
que no publique una sesión multimedia no puede identificarse desde Aura.

### Instalación manual de actualizaciones

El repositorio de Aura es privado; por seguridad, la aplicación instalada no
incluye credenciales de GitHub ni intenta descargar releases privadas. En
**Configuración → Actualizaciones de Aura** se indica que el canal es manual.
Descarga `AuraSetup.exe` desde la release privada mientras tengas acceso a
GitHub, cierra Aura y ejecuta el instalador. Los datos locales se conservan.

El workflow `.github/workflows/release-desktop.yml` publica el instalador y su
blockmap cuando se sube una etiqueta `desktop-v<versión>` que coincide con
`desktop/package.json`. Para preparar una versión nueva, incrementa el número
desde `desktop/` con `npm version patch --no-git-tag-version`, sube el cambio y
publica la etiqueta correspondiente. La release es privada y no funciona como
canal de autoactualización.

### Conectar Notion y TickTick

En **Personalización avanzada → Notion**, crea una integración interna en
`notion.so/profile/integrations`, pega el token y comparte con esa integración
las páginas y bases necesarias. Aura valida el token antes de guardarlo en el
Administrador de credenciales de Windows; el secreto no se incluye en el
historial del chat.

En **Personalización avanzada → TickTick**, registra una app en
`developer.ticktick.com`, añade y guarda en ESA app, antes de conectar, este URI
de retorno exacto: `http://localhost:8737/oauth/callback/ticktick`. Debe usar el
mismo Client ID de esa app, sin cambiar protocolo, host, puerto o ruta ni añadir
una barra final. Usa **Copiar URI de retorno** y confirma que quedó guardado en
la configuración de esa misma app; Aura no puede registrar el callback por ti.
El error “At least one redirect_uri must be registered with
the client” significa que TickTick no tiene un URI de retorno registrado para
ese Client ID; pegar el ID y el secreto en Aura no registra el URI. **Conectar
TickTick** abre la autorización oficial de TickTick. Si el proveedor rechaza
la solicitud, puedes cancelar la espera desde Aura, registrar el URI y volver
a intentarlo. El
estado OAuth se valida mediante `state`, y el intercambio y el guardado de
credenciales se hacen localmente; Aura solicita permisos para leer y modificar
tareas. La cuenta, los tokens y el secreto de cliente se guardan en el
Administrador de credenciales de Windows. Aura sincroniza la Bandeja y todas
las listas de tareas; si prefieres una sola, elígela en **Ajustes → TickTick**
(las tareas ya importadas se conservan). **Desconectar** revoca el acceso local
y elimina las credenciales guardadas; no revoca la app desde los portales de
los proveedores.

La conexión de Notion usa la API `2025-09-03`; su búsqueda de bases consulta
`data_source`, el tipo requerido desde la separación de bases y fuentes de
datos. Si Windows no puede guardar un token que Notion validó, Aura muestra ese
error por separado del rechazo de Notion.

### Conectar Gmail y Google Calendar

En **Personalización avanzada → Google · Gmail y Calendar**, crea un OAuth
Client de tipo **Desktop app** en Google Cloud y activa Gmail API y Google
Calendar API. Pega solo el Client ID; el flujo de Aura usa el navegador del
sistema, un puerto loopback temporal y PKCE. Google documenta el flujo de apps
de escritorio y PKCE en [OAuth 2.0 for Desktop Apps](https://developers.google.com/identity/protocols/oauth2/native-app).
La autorización de cada servicio pide únicamente `gmail.metadata` o
`calendar.readonly`.

Gmail entrega únicamente remitente, asunto y fecha de hasta ocho mensajes sin
leer; usa el alcance `gmail.metadata` y no solicita cuerpos. Calendar entrega
título e inicio/fin de hasta ocho eventos de las próximas 24 horas; no se
solicitan descripciones, asistentes ni enlaces. Estos campos se leen mediante
la [API de Gmail](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list)
y [Calendar events.list](https://developers.google.com/workspace/calendar/api/v3/reference/events/list).
El resumen detallado se construye localmente, no se manda al modelo y no se
guarda en el historial ni en la memoria de conversaciones. El resumen
programado muestra conteos y también evita la nube cuando hay datos Google
conectados. Google puede exigir verificación de la app OAuth por el alcance de
Gmail; el estado de verificación depende del proyecto de Google Cloud.

### Avisos locales de cambios de Microsoft Calendar

En **Personalización avanzada → Microsoft Calendar · Cambios**, registra una
aplicación pública en [Microsoft Entra](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade).
Si quieres admitir cuentas personales y organizacionales, elige ese tipo de
cuenta al registrarla. Agrega la plataforma **Aplicaciones móviles y de
escritorio**, el URI loopback `http://localhost` y el permiso delegado
`Calendars.Read`; no crees ni pegues un Client Secret. Pega el Client ID en
Aura y autoriza la cuenta en el navegador.

Aura consulta `me/calendarView/delta` cada cinco minutos para una ventana móvil
de siete días. La primera consulta establece el cursor y no genera una
notificación; las siguientes muestran un aviso genérico cuando detectan cambios.
Graph entrega temporalmente los objetos de eventos al equipo, pero Aura descarta
sus detalles, conserva solo el cursor Delta en el Administrador de credenciales
de Windows y no envía contenido a un modelo. No se crea una suscripción push ni
se expone un endpoint público; la detección puede tardar hasta cinco minutos.
La sincronización usa el [endpoint Delta oficial](https://learn.microsoft.com/en-us/graph/api/event-delta?view=graph-rest-1.0).

### Usar un modelo local

En **Configuración → Claves del cerebro**, selecciona **Modelo local · sin
envío a la nube**, indica una API compatible con OpenAI que escuche solo en
`localhost`/`127.0.0.1` con ruta `/v1`, y escribe el ID exacto del modelo que
expone. Aura no necesita clave para este proveedor y no hará fallback a Groq ni
OpenRouter si el servidor local no responde. Para volver a usar nube, elige
Groq u OpenRouter explícitamente y configura su clave en esta misma pantalla.

### Consultar directos de Twitch y Kick

En **Personalización avanzada → Estado de streamers**, crea una aplicación en
los portales de desarrolladores de Twitch y/o Kick y guarda el Client ID y el
Client Secret de cada una. Aura los almacena en el Administrador de
credenciales de Windows. Kick se consulta mediante su API pública oficial
(`id.kick.com` y `api.kick.com`); Twitch se consulta mediante Helix. La frase
«Aura, revisa si X streamer está en Twitch o Kick streameando» consulta ambas
plataformas y reporta por separado lo que pudo verificar. Si falta una de las
credenciales o una API no responde, Aura lo señala y no interpreta esa
plataforma como offline. La verificación de Kick usa el slug del canal; si el
nombre visible no coincide con su slug, di su usuario de Kick.

### Centro de automatización

Abre **Automatizaciones** desde la navegación principal para consultar rutinas,
crear una desde las skills seguras disponibles y revisar su vista previa antes
de guardarla. La vista previa valida los argumentos y muestra la acción,
frecuencia y dominios de red declarados; no ejecuta la skill. Las rutinas
recurren entre 1 hora y 30 días y su primera ejecución espera el intervalo
completo. Solo se ejecutan mientras Aura está en AUSENTE-TRABAJANDO.

Desde el centro puedes pausar o reanudar una rutina o toda la cola, revisar sus
ejecuciones recientes y eliminarla con confirmación nativa. Pausar la cola
bloquea nuevas ejecuciones, pero no cancela una acción que ya comenzó. El
controlador local vuelve a validar skills y argumentos; no se habilitan comandos
de shell ni acciones externas no autorizadas.

### Prueba inicial de Claude y Roblox Studio

La fase de viabilidad incluye dos comprobaciones locales y conservadoras:

- `aura.claude_ui_probe` identifica únicamente la ventana activa de Claude
  Desktop o una pestaña `claude.ai` en Chrome/Edge mediante UI Automation. No
  inspecciona otras pestañas, lee conversaciones ni escribe en la ventana. El
  estado de uso se devuelve siempre como
  `unknown`; Aura no debe enviar prompts automáticamente hasta verificar un
  indicador visible y estable en el cliente elegido.
- `roblox-plugin/AuraReadOnlyProbe.lua` es un plugin local de Studio que lee
  únicamente el script que el usuario seleccione y muestra un fragmento en un
  panel. No hace solicitudes de red, no modifica scripts y no guarda ni publica
  el place. Usa `ScriptEditorService:GetEditorSource`, una API oficial de plugin.

Para probar Claude desde la raíz del repositorio, enfoca primero el cliente
elegido y ejecuta `python -m aura.claude_ui_probe --client claude_web` o
`python -m aura.claude_ui_probe --client claude_desktop`. La salida no incluye
el título de ventana, la URL completa ni mensajes. `usage_state` seguirá siendo
`unknown` hasta validar un indicador visible. Requiere `pywinauto`; si no está
instalado, el probe devuelve `unavailable` y no selecciona ninguna ventana.

Para comprobar Studio, usa una copia local o un place de prueba. Habilita
**Plugin Debugging Enabled**, inserta un Script temporal en ServerStorage,
pega el contenido de `roblox-plugin/AuraReadOnlyProbe.lua`, selecciónalo y usa
**Plugins → Save as Local Plugin**. Después elimina el Script temporal del
place (Studio lo carga desde PluginDebugService), selecciona exactamente un
Script, LocalScript o ModuleScript y pulsa **Aura** → **Inspect selected
script**. La prueba solo confirma acceso de lectura; aún no habilita sesiones
autónomas ni cambios. Fuentes: [plugins locales](https://create.roblox.com/docs/studio/plugins)
y [ScriptEditorService](https://create.roblox.com/docs/reference/engine/classes/ScriptEditorService).

## Verificación

```powershell
npm install
npm run typecheck
npm run build
npm run dev
```

La prueba unitaria de identificación Claude se ejecuta con
`python -m unittest discover -s tests -p test_claude_ui_probe.py -v`.

En desarrollo, la app abre su ventana Electron y aparece en la bandeja. Abre
Chat, envía un mensaje y verifica el streaming y su persistencia al reiniciar.
Di «Aura, abre el panel de control» y comprueba la transcripción, la respuesta
hablada (si el micrófono, la voz y la clave están disponibles) y los cambios
del núcleo 3D. `Ctrl+Alt+J`, Escape y perder el foco cierran la barra con la
animación de salida.

Para las pruebas de fase 5, visita **Sistema** y **Clima**. Sistema requiere
Windows para validar el hardware local; Clima requiere además permiso de
ubicación e internet para la primera consulta.
En **Automatizaciones**, revisa una vista previa sin guardarla, crea una rutina
de prueba, comprueba que aparece en la lista, pausa y reanuda la rutina y la
cola global, y confirma que la eliminación solicita confirmación nativa.

### Gate manual de release en Windows

Los comandos de build y seguridad no sustituyen la comprobación del instalador
en una VM limpia. Antes de publicar, registrar el resultado de cada paso:

1. Ejecuta `npm run security:electron`, `npm run typecheck` y
   `npm run build`; para generar el instalador usa `npm run dist:win`.
2. Instala `AuraSetup.exe` en un perfil Windows limpio y verifica primer
   arranque, ventana, bandeja, atajo, chat, voz disponible y cierre completo.
3. Cambia una preferencia, reinicia Aura y confirma que se conserva; verifica
   que cerrar la ventana respeta la opción de mantenerla en la bandeja.
4. Actualiza desde la versión anterior y comprueba que preferencias, historial
   y base SQLite del usuario se conservan. Interrumpe una actualización de
   prueba y verifica que Aura vuelve a iniciar o informa claramente cómo
   recuperarse.
5. Si se prueban integraciones, usa cuentas autorizadas de prueba y confirma
   que desconectar la cuenta elimina o invalida sus credenciales locales.

Esta lista aún no se ha ejecutado en una VM limpia. El proyecto tampoco tiene
una suite E2E automatizada del renderer; los pasos manuales no reemplazan esa
cobertura.
