# Aura Desktop

La aplicación de escritorio se desarrolla en esta carpeta con Electron, React,
Vite y TypeScript. La ventana se carga dentro de Electron; no abre una página ni
un navegador externo. El guardado de ajustes no incluye claves de API.

El panel usa una estética de centro de control propia: base azul noche,
jerarquía tipográfica clara, navegación lateral permanente, telemetría en vivo
y el núcleo de Aura como foco visual. El cian queda para estados activos y
acciones; el brillo y las animaciones son sutiles y respetan el modo de bajo
consumo y `prefers-reduced-motion`.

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
verificar el motor configurado y su animación. Si el motor TTS falla, Aura lo
indica en el chat e intenta responder con la voz de Windows.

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
dispositivo y overlay de voz. Las claves Groq/OpenRouter se cifran con `safeStorage` de Electron;
no se guardan en texto plano ni se incluyen en el proceso de preferencias.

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
Administrador de credenciales de Windows. Si hay varias listas, elige la que
Aura te presenta en el chat. **Desconectar** revoca el acceso local y elimina
las credenciales guardadas; no revoca la app desde los portales de los
proveedores.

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

## Verificación

```powershell
npm install
npm run typecheck
npm run build
npm run dev
```

En desarrollo, la app abre su ventana Electron y aparece en la bandeja. Abre
Chat, envía un mensaje y verifica el streaming y su persistencia al reiniciar.
Di «Aura, abre el panel de control» y comprueba la transcripción, la respuesta
hablada (si el micrófono, la voz y la clave están disponibles) y los cambios
del núcleo 3D. `Ctrl+Alt+J`, Escape y perder el foco cierran la barra con la
animación de salida.

Para las pruebas de fase 5, visita **Sistema** y **Clima**. Sistema requiere
Windows para validar el hardware local; Clima requiere además permiso de
ubicación e internet para la primera consulta.
