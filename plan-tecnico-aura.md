# Plan técnico priorizado para Aura

## Estado de partida

Aura ya tiene una base funcional amplia: cliente Electron/React, backend Python con workers separados, skills con manifiestos y permisos, confirmaciones, auditoría SQLite, lanzador allowlisted, tareas, memoria local, voz, integraciones, bot oficial de Discord y captura de pantalla local. El README del proyecto también documenta apertura de sitios y aplicaciones sin shell arbitraria, modo vigía de pantalla, permisos explícitos y límites de privacidad.

La brecha profesional no consiste en añadir funciones aisladas. Consiste en demostrar que esas capacidades son seguras y recuperables cuando cambian el foco, falla un worker, se interrumpe la red, aparece contenido hostil, se reinicia Aura o se actualiza el programa. Por eso las prioridades P0 y P1 cierran primero autorización, aislamiento, consentimiento, memoria, control de Windows y recuperación; la captura multimodal avanzada y la diferenciación quedan después.

Las expresiones “no está demostrado” significan que la capacidad aparece documentada o parcialmente implementada, pero el repositorio auditado no aporta todavía una garantía automatizada, una prueba en vivo o un contrato operacional suficiente para considerarla lista para uso profesional.

## Criterio de priorización

- **P0 — Seguridad/fiabilidad bloqueante:** controles cuya ausencia puede producir ejecución no autorizada, pérdida de datos, compromiso del host, filtración de secretos o actualizaciones inseguras.
- **P1 — Capacidad central:** capacidades necesarias para que el agente ejecute tareas de forma controlada y recuperable.
- **P2 — Calidad y escala:** observabilidad, rendimiento, evaluación y operación sostenida.
- **P3 — Diferenciación:** capacidades que mejoran la experiencia o la ventaja de producto una vez estabilizado el perímetro.

## Iniciativas priorizadas

### P0.1 — Perímetro seguro de Electron, IPC y distribución

**Problema.** No está demostrado que todos los renderers tengan `contextIsolation` y `sandbox`, que `nodeIntegration` esté deshabilitado para contenido remoto, que exista una CSP restrictiva, que navegación/ventanas/permisos estén allowlisted, ni que cada IPC valide sender y esquema. Tampoco están demostrados los Electron Fuses, la integridad de `app.asar`, la firma de artefactos, anti-downgrade, rollback y actualización segura.

**Por qué importa.** La autorización de skills no sustituye la seguridad del renderer, preload, main process ni de la cadena de distribución. Una vulnerabilidad en IPC, una modificación del paquete o una actualización no verificada puede convertir una skill limitada en control arbitrario del equipo. Electron recomienda estos controles y Microsoft exige firma y confianza para paquetes MSIX. [Electron Security](https://electronjs.org/docs/latest/tutorial/security) · [Electron contextBridge](https://www.electronjs.org/docs/latest/api/context-bridge) · [Electron Fuses](https://www.electronjs.org/docs/latest/tutorial/fuses) · [Electron Code Signing](https://electronjs.org/docs/latest/tutorial/code-signing) · [Microsoft Sign an MSIX package](https://learn.microsoft.com/en-us/windows/msix/package/signing-package-overview)

**Dependencias.** Decisión de empaquetado y actualización; inventario de BrowserWindow/session; contrato IPC; pipeline de firma y gestión de claves; VM Windows limpia para pruebas.

**Riesgo.** Alto: escalada desde contenido no confiable, manipulación de código, instalación maliciosa o pérdida de disponibilidad durante una actualización.

**Criterio de aceptación.** CI falla si un renderer de producción relaja `contextIsolation`, `sandbox`, CSP, permisos o validación IPC; un reporte firmado enumera versión Electron, Fuses, hash de `app.asar` y binarios; artefactos con firma inválida, feed sin HTTPS, modificación o downgrade no se ejecutan; pruebas en VM cubren instalación limpia, N→N+1, interrupción, rollback y repetición.

**Área de origen.** Seguridad, pruebas, observabilidad y distribución; UX de asistente; control seguro del PC.

### P0.2 — Autorización por defecto, secretos y modelo de amenazas

**Problema.** Los manifiestos, permisos y niveles de riesgo existen, pero no se acredita enforcement determinista de esquemas, destinos, contexto, sender IPC, scopes ni separación entre instrucciones confiables y contenido de pantalla, archivos, memoria o Discord. El token de Discord está en Credential Manager, pero faltan pruebas de no exposición, rotación, revocación y secret scanning. Tampoco hay DFD/STRIDE vivo que cubra renderer, workers, Python, SQLite, Credential Manager, Discord, filesystem y red.

**Por qué importa.** La inyección indirecta puede convertir contenido externo en instrucciones para divulgar datos o ejecutar acciones; el mínimo privilegio y la aprobación humana son mitigaciones recomendadas. Credential Manager protege almacenamiento, pero no reemplaza autorización por aplicación ni evita filtraciones en logs, dumps o IPC. [OWASP Prompt Injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/) · [OWASP Secrets Management](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html) · [OWASP Threat Modeling](https://cheatsheetseries.owasp.org/cheatsheets/Threat_Modeling_Cheat_Sheet.html) · [Electron safeStorage](https://electronjs.org/docs/latest/api/safe-storage)

**Dependencias.** P0.1 para el perímetro IPC; matriz de capacidades; almacén de secretos; clasificación de entradas y datos sensibles.

**Riesgo.** Alto: elevación de permisos, exfiltración, acciones inducidas por prompt injection o compromiso de credenciales.

**Criterio de aceptación.** Cada skill rechaza entradas fuera de esquema/destino; pruebas directas, indirectas y multimodales demuestran que contenido externo no puede cambiar permisos, riesgo ni herramientas; el token nunca aparece en renderer, argumentos, variables, SQLite, logs, crash metadata o artefactos; Reset Token invalida el anterior; el repositorio contiene DFD, amenazas, mitigación, propietario y prueba o aceptación formal de riesgo.

**Área de origen.** Fiabilidad del agente; Discord; seguridad y secretos; memoria.

### P0.3 — Memoria con borrado propagado y aislamiento de ámbitos

**Problema.** No está demostrado que borrar un recuerdo invalide copias derivadas, embeddings, índices, resúmenes y cachés; que exista modo temporal; ni que perfil, conversación, tarea, captura, Discord y proyectos estén aislados. Tampoco se acredita autorización por ámbito para leer el almacén.

**Por qué importa.** Memoria guardada e historial son almacenes distintos y borrar una fuente no implica borrar automáticamente una memoria derivada. Una contaminación entre proyectos o una memoria persistente durante un modo temporal rompe expectativas de privacidad y control. [OpenAI Memory](https://help.openai.com/en/articles/8590148-memory-in-chatgpt) · [OpenAI Chat and file retention](https://help.openai.com/en/articles/8983778-chat-and-file-retention-in-chatgpt) · [OpenAI Projects](https://help.openai.com/en/articles/10169521-projects-in-chatgpt) · [Microsoft Recall privacy](https://support.microsoft.com/en-us/windows/privacy/privacy-and-control-over-your-recall-experience)

**Dependencias.** Esquema de memoria y metadatos; autorización IPC; cifrado local; política de retención y backups.

**Riesgo.** Alto: exposición o persistencia no consentida de datos personales y sensibles.

**Criterio de aceptación.** Cada recuerdo tiene tipo, fuente, ámbito, timestamp, confianza, sensibilidad, TTL y versión; borrar una fuente elimina o marca como no recuperable todas sus derivaciones; modo temporal no lee/escribe memoria; una memoria de ámbito A no aparece en B; renderer/IPC no autorizado y otro usuario de Windows no pueden leer el almacén.

**Área de origen.** Memoria y contexto.

### P0.4 — Control de Windows con broker tipado y no evasión de límites de integridad

**Problema.** No se acredita una API tipada para abrir aplicaciones, inspeccionar UI y activar controles, ni una política verificable para foco, proceso objetivo, URI/ruta, acciones destructivas, UIPI, UAC, escritorio seguro y software no confiable.

**Por qué importa.** UI Automation ofrece elementos, propiedades, patrones y eventos más estables que coordenadas. `SendInput` solo inyecta en procesos de igual o menor integridad; Electron advierte no pasar contenido no confiable a `shell.openExternal`. El agente no debe sortear UAC, UIPI ni el escritorio seguro. [Microsoft UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview) · [SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput) · [UIAccess security](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-securityoverview) · [Electron Security](https://electronjs.org/docs/latest/tutorial/security)

**Dependencias.** P0.1/P0.2; broker de control; clasificación de riesgo; allowlists de aplicaciones, URI, tipos de archivo y argumentos; Windows Sandbox.

**Riesgo.** Alto: clics en el objetivo equivocado, ejecución de rutas peligrosas, pérdida de datos o intento de evasión de controles del sistema.

**Criterio de aceptación.** No existen comandos shell/PowerShell generados por el modelo; una skill sin permiso no puede invocar UI Automation ni entrada; UI Automation localiza por propiedades/patrones; cambio de ventana/proceso/foco cancela; URI, handler, ruta y argumento fuera de allowlist se rechazan; objetivos de mayor integridad, UAC y secure desktop se bloquean; software no confiable corre en Windows Sandbox con red deshabilitada y entrada de solo lectura.

**Área de origen.** Control seguro del PC.

### P0.5 — Consentimiento contextual y confirmación de un solo uso

**Problema.** Se mencionan niveles de riesgo y confirmaciones, pero no se demuestra que la aprobación incluya intención, skill/version, argumentos, destino, efecto, reversibilidad y riesgo exactos, ni que quede vinculada al hash de la llamada, estado observado y TTL. Tampoco se prueba aprobación separada por efecto externo o acción destructiva.

**Por qué importa.** Una aprobación genérica o reutilizada puede autorizar una acción diferente de la que el usuario revisó. Anthropic, OpenAI y Microsoft recomiendan aprobación humana para consecuencias externas y aprobación por herramienta; las confirmaciones por lote no cubren necesariamente cada acción. [Anthropic Computer Use](https://docs.anthropic.com/en/docs/build-with-claude/computer-use) · [OpenAI Computer-Using Agent](https://openai.com/index/computer-using-agent/) · [Microsoft Tool Approval](https://learn.microsoft.com/en-us/agent-framework/agents/tools/tool-approval)

**Dependencias.** Modelo de operación; clasificación P0.4; UI accesible; auditoría estructurada.

**Riesgo.** Alto: consentimiento ambiguo, replay de aprobación o ejecución de consecuencias no revisadas.

**Criterio de aceptación.** Antes de cada acción media/alta la UI muestra skill/version, acción, destino, parámetros, datos salientes, efecto, reversibilidad y riesgo; la aprobación es de un solo uso, se liga al hash y estado, expira o se invalida al cambiar cualquiera de ellos, y no puede cubrir un lote; cancelar/editar/rechazar no produce efectos y queda auditado.

**Área de origen.** Fiabilidad del agente; UX; Discord; control seguro del PC.

## P1.1 — Orquestador persistente, secuencial e idempotente

**Problema.** No se demuestra una máquina de estados persistible para plan, solicitud de herramienta, aprobación, ejecución, verificación, fallo y reanudación, con límite de pasos/tiempo, cancelación, fallback y recuperación tras crash.

**Por qué importa.** Un agente de escritorio debe detenerse ante el primer fallo dependiente, evitar duplicados y reanudar desde checkpoint. Anthropic exige interpretar `stop_reason`, ejecutar llamadas en orden y detenerse/replantear ante fallos. [Anthropic Stop Reasons](https://docs.anthropic.com/en/api/handling-stop-reasons) · [Anthropic Computer Use](https://docs.anthropic.com/en/docs/build-with-claude/computer-use)

**Dependencias.** Confirmación P0.5; broker P0.4; SQLite transaccional; contratos de workers.

**Riesgo.** Medio-alto: duplicación de efectos, estados huérfanos o reanudación insegura.

**Criterio de aceptación.** En un plan de tres acciones, si falla la segunda, la primera queda ejecutada, la tercera no se ejecuta, se emiten estados de omisión y la reanudación no repite la primera; cada skill es idempotente o exige clave de idempotencia y verifica pre/postcondiciones; existen límites, backoff, cancelación y fallback.

**Área de origen.** Fiabilidad del agente.

## P1.2 — Contrato operativo único de UI, cancelación y accesibilidad

**Problema.** Los workers existen, pero no hay contrato visible y accesible para `queued`, `running`, `waiting-for-permission`, `succeeded`, `failed` y `cancelled`, ni cancelación cooperativa extremo a extremo.

**Por qué importa.** El usuario debe saber qué ocurre, detener una operación y distinguir cancelación solicitada de parcial. WCAG define espera, progreso, éxito y error como mensajes de estado perceptibles sin robar foco; WAI-ARIA define foco, Escape y retorno en diálogos modales. [WCAG Status Messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html) · [WAI-ARIA Dialog](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) · [Electron IPC](https://www.electronjs.org/docs/latest/tutorial/ipc)

**Dependencias.** P0.1, P0.5 y P1.1; `operationId`; token de cancelación; preload estrecho.

**Riesgo.** Medio: acciones difíciles de detener, pérdida de confianza y errores de accesibilidad.

**Criterio de aceptación.** Cada operación tiene `operationId`, intención, skill, riesgo, permisos, estado, progreso, timestamps, `cancellable` y resultado de cancelación; existe botón/atajo textual Detener; `role=status` anuncia cambios; diálogos gestionan foco/Tab/Escape; multimedia libera tracks y workers reciben el mismo token.

**Área de origen.** UX de asistente de escritorio.

## P1.3 — Integración Discord oficial con mínimo privilegio y resiliencia

**Problema.** No se demuestra una matriz de intents/capacidades, permisos mínimos por servidor/canal/comando, cliente con límites por ruta/globales, circuit breaker, rotación de token ni consentimiento específico para DMs e interacciones.

**Por qué importa.** Discord exige declarar intents, restringe intents privilegiados, impone límites variables y recomienda interpretar headers/`Retry-After`; DMs deben iniciarse generalmente por acción del usuario. Interactions requieren respuesta inicial en 3 segundos y sus tokens duran 15 minutos. [Discord Gateway](https://docs.discord.com/developers/events/gateway#message-content-intent) · [Discord Permissions](https://discord.com/developers/docs/topics/permissions) · [Discord Rate Limits](https://discord.com/developers/docs/topics/rate-limits) · [Discord Create DM](https://discord.com/developers/docs/resources/user#create-dm) · [Discord Interactions](https://docs.discord.com/developers/interactions/receiving-and-responding)

**Dependencias.** P0.2 y P0.5; Credential Manager; cola y almacenamiento de consentimiento.

**Riesgo.** Medio-alto: abuso de API, bloqueo del bot, DMs no consentidos o replay de confirmaciones.

**Criterio de aceptación.** Arranque falla cerrado si intents efectivos difieren de la matriz; bot no tiene `ADMINISTRATOR` sin justificación; cada acción valida usuario/servidor/canal/comando/contexto; se respetan `Retry-After`, límites, backoff y circuit breaker; 401/403 persistentes detienen reintentos; token nunca se registra; DMs exigen acción y autorización explícitas, opt-out y revocación; confirmación responde antes de 3 segundos, es ephemeral cuando corresponde, expira a los 15 minutos y es idempotente.

**Área de origen.** Integración oficial de Discord.

## P1.4 — Captura de pantalla y contexto visual gobernados

**Problema.** La captura local existente no demuestra consentimiento por ventana/pantalla, revocación visible, buffer acotado, backpressure, detección de cambios, OCR local ni contrato que limite imágenes y retención antes de enviar datos al LLM.

**Por qué importa.** Windows Graphics Capture proporciona picker, consentimiento, borde amarillo, timestamps y frame pools; el trabajo pesado no debe bloquear UI. Dirty/move rectangles y el procesamiento en workers reducen coste y exposición. [Microsoft Screen Capture](https://learn.microsoft.com/en-us/windows/apps/develop/media-authoring-processing/screen-capture) · [Windows.Graphics.Capture](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture?view=winrt-28000) · [Desktop Duplication](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api) · [Electron desktopCapturer](https://electronjs.org/docs/latest/api/desktop-capturer) · [MediaStreamTrackProcessor](https://developer.mozilla.org/en-US/docs/Web/API/MediaStreamTrackProcessor)

**Dependencias.** P0.2/P0.5; worker de captura; permisos de sesión; política de datos del proveedor de visión.

**Riesgo.** Medio-alto: captura de información sensible, bloqueo del renderer y coste de visión descontrolado.

**Criterio de aceptación.** Usuario elige una sola ventana/pantalla, ve estado y puede detener/revocar; stream termina al cancelar/cerrar fuente; buffer es latest-only/drop-oldest y no se guardan frames; no hay solicitud al LLM sin evento de cambio o solicitud autorizada; el agente recibe por defecto JSON/texto con timestamp, fuente, confianza y motivo; imagen es opcional, limitada y auditable; fallos de permiso/dispositivo/backpressure degradan sin bloquear otros workers.

**Área de origen.** Visión y pantalla en tiempo real.

## P1.5 — Voz conversacional con contrato de sesión y barge-in

**Problema.** No se acredita wake word local, separación de audio previo/posterior al disparo, contrato parcial/final de STT, locales de español, ni sincronización para cortar TTS y truncar lo no reproducido.

**Por qué importa.** Los resultados intermedios pueden cambiar y solo los finales deben disparar acciones; en WebSocket el cliente debe medir audio oído y truncar el resto cuando el usuario interrumpe. Audio y transcripciones pueden ser datos personales; proveedor, región y retención deben ser explícitos. [Google Speech requests/responses](https://cloud.google.com/speech-to-text/docs/speech-to-text-requests) · [OpenAI Realtime capabilities](https://platform.openai.com/docs/guides/realtime-model-capabilities) · [OpenAI Realtime VAD](https://platform.openai.com/docs/guides/realtime-vad) · [Azure language support](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support) · [Azure Speech privacy](https://learn.microsoft.com/en-us/azure/foundry/responsible-ai/speech-service/speech-to-text/data-privacy-security)

**Dependencias.** Workers de voz/multimedia; política de proveedor; permisos de micrófono; P0.5 para acciones.

**Riesgo.** Medio-alto: escucha no consentida, comandos prematuros, repetición de respuestas o errores regionales.

**Criterio de aceptación.** Sin wake word ningún audio llega al worker/proveedor; sesión explícita pasa por `idle/listening/wake-detected/capturing/partial/final/responding/interrupted/error`; solo final dispara acción; barge-in detiene audio dentro del umbral, cancela respuesta y registra `audio_end_ms`; locales es-AR/es-ES/es-MX y ruido/acento se evalúan; no se guarda audio crudo por defecto y se auditan región, retención y borrado.

**Área de origen.** Voz y conversación.

## P2.1 — Auditoría causal, replay seguro y observabilidad local

**Problema.** SQLite no demuestra por sí sola traza causal completa ni diagnóstico seguro; faltan correlación entre tarea/turno/tool call, versiones, permisos, argumentos normalizados, aprobación, errores, reintentos, estado previo/posterior y resultado de verificación.

**Por qué importa.** Sin una traza consultable no se puede reconstruir un incidente, demostrar qué autorizó el usuario ni depurar una reanudación sin volver a ejecutar efectos. La observabilidad debe conservar utilidad sin retener secretos o contenido innecesario. [OpenAI New tools for building agents](https://openai.com/index/new-tools-for-building-agents/) · [Electron crashReporter](https://electronjs.org/docs/latest/api/crash-reporter) · [NIST AI 600-1](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf)

**Dependencias.** P1.1; esquema de eventos; redacción; retención; exportador de diagnóstico.

**Riesgo.** Medio: investigaciones incompletas o fuga de datos por telemetría.

**Criterio de aceptación.** Cada transición contiene `correlation_id`, `run_id`, `turn_id`, `tool_call_id`, `parent_id`, timestamps, versión de modelo/prompt/skill, permisos, decisión, confirmación, error tipado, reintento y verificación; replay usa simulación y nunca produce efectos externos; exportación redacted es consultable; retención y límites de tamaño son configurables.

**Área de origen.** Fiabilidad; seguridad, pruebas y observabilidad.

## P2.2 — Evaluación continua, threat regression y pruebas de fallos

**Problema.** No hay evidencia de una suite versionada con baseline, variaciones, arquitectura, casos límite/adversariales, ataques de inyección, workers/IPC, Discord, captura, voz, memoria, empaquetado y recuperación.

**Por qué importa.** La calidad de planificación no equivale a fiabilidad de herramientas ni a seguridad del escritorio. Microsoft recomienda cuatro categorías de evaluación y operación continua; OpenAI advierte que el rendimiento de computer use no basta para automatización sin supervisión. [Microsoft iterative evaluation](https://learn.microsoft.com/en-us/agents/agent-evaluation/evaluation-iterative-framework) · [OpenAI Computer-Using Agent](https://openai.com/index/computer-using-agent/) · [Electron Automated Testing](https://electronjs.org/docs/latest/tutorial/automated-testing)

**Dependencias.** P1.1/P2.1; harness de escenarios; VM Windows; métricas y umbrales de release.

**Riesgo.** Medio: regresiones silenciosas, falsos positivos de seguridad o degradación de recuperación.

**Criterio de aceptación.** CI publica métricas separadas de planificación, herramientas, confirmaciones, recuperación, seguridad, latencia, duplicados y severidad; cubre timeout, crash, doble ejecución, permisos insuficientes, rechazo de confirmación, prompt injection, sender inválido y migraciones SQLite; bloquea release si omite confirmaciones, duplica efectos, ejecuta tras fallo bloqueante o cae bajo umbral.

**Área de origen.** Fiabilidad del agente; seguridad, pruebas y observabilidad.

## P2.3 — Retención, exportación, restauración y calidad del producto

**Problema.** Falta una política unificada para datos de memoria, voz, pantalla, Discord, auditoría, backups y crash metadata, junto con exportación legible, snapshots, restauración selectiva y paneles de calidad.

**Por qué importa.** Una política fragmentada produce borrado incompleto, retención indefinida o imposibilidad de diagnosticar sin conservar demasiado. El usuario necesita corregir, exportar y verificar el resultado; el equipo necesita p50/p95, falsos despertares, OCR, frames descartados, 429 y fallos por versión/locale.

**Dependencias.** P0.3; P1.4/P1.5; P2.1; clasificación de datos y cifrado de backups.

**Riesgo.** Medio: incumplimiento de expectativas de privacidad o decisiones de producto basadas en métricas incompletas.

**Criterio de aceptación.** Existe catálogo de datos con propietario, propósito, región, retención, borrado y acceso; exportación JSON/Markdown contiene fuentes y metadatos; snapshots tienen checksum y restauración selectiva; paneles separan métricas por versión, worker, locale y severidad; no se conserva audio/frames crudos por defecto.

**Área de origen.** Memoria; voz; visión; seguridad y observabilidad.

## P3.1 — Contexto episódico multimodal adaptativo y automatización semántica

**Problema.** Una vez seguro el perímetro, Aura aún puede diferenciarse mejorando la comprensión contextual sin convertir la captura continua en flujo indiscriminado de imágenes o macros frágiles.

**Por qué importa.** OCR local, deltas de pantalla, selección automática de detalle low/high y UI Automation semántica pueden reducir coste, latencia y errores frente a enviar frames o usar coordenadas. La visión low usa menor resolución/presupuesto y high añade segmentos; UI Automation expone patrones semánticos. [Azure vision-enabled chat models](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/gpt-with-vision) · [Microsoft UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview) · [Windows Text Recognition](https://learn.microsoft.com/en-us/windows/ai/apis/text-recognition)

**Dependencias.** P0 completo; P1.4; P1.5; evaluación P2.2; disponibilidad de NPU y fallback OCR.

**Riesgo.** Medio: decisiones basadas en OCR de baja confianza, inferencias fuera de contexto o coste variable.

**Criterio de aceptación.** Aura solicita contexto solo ante cambios relevantes o petición autorizada; incorpora OCR con límites/confianza y marca incertidumbre; selecciona low/high según tarea y presupuesto; prioriza controles UI semánticos; toda inferencia muestra fuentes y puede ser inspeccionada/rechazada.

**Área de origen.** Visión y pantalla; control seguro del PC; memoria y contexto.

## Secuencia de fases

### Fase 0 — Decisiones de seguridad y contratos

1. Congelar el modelo de amenazas, DFD, clasificación de datos y matriz de capacidades.
2. Elegir empaquetado/actualización Windows, política de firma, estrategia de fuses y versión Electron soportada.
3. Definir contratos de operación, IPC, skill, memoria, consentimiento, eventos y redacción.
4. Decidir proveedores, regiones, retención y modo local/nube para voz, visión y OCR.

**Puerta de salida:** contratos revisados; riesgos residuales aceptados; ningún flujo crítico depende de comportamiento implícito del modelo.

### Fase 1 — Bloqueo de ejecución insegura

1. Aplicar hardening Electron, IPC estrecho, CSP, permisos de sesión y pipeline de firma/actualización.
2. Implementar broker Windows tipado, allowlists, UI Automation y bloqueo de UAC/secure desktop.
3. Implementar confirmación contextual de un solo uso.
4. Endurecer secretos, Discord token, memoria y borrado propagado.

**Puerta de salida:** las pruebas P0 negativas pasan y no existe una ruta conocida de shell arbitraria, ejecución no confirmada, filtración de token o lectura cross-scope.

### Fase 2 — Fiabilidad operacional

1. Implementar orquestador persistente con checkpoints, idempotencia, parada ante fallo y reanudación.
2. Unificar estado UI, cancelación cooperativa, accesibilidad y auditoría causal.
3. Implementar Discord con intents mínimos, rate limits, circuit breaker y consentimiento.

**Puerta de salida:** crash/restart, error dependiente, cancelación y reanudación producen estados correctos sin duplicar efectos.

### Fase 3 — Capacidades multimodales controladas

1. Añadir captura gobernada, worker de frames, deltas/OCR y contrato episódico.
2. Añadir sesión de voz, wake word local, STT parcial/final y barge-in.
3. Integrar memoria por ámbitos, procedencia, corrección, exportación y restauración.

**Puerta de salida:** no se envían audio/imágenes fuera de política; toda acción derivada de voz/pantalla pasa por confirmación y verificación.

### Fase 4 — Calidad, escala y diferenciación

1. Activar evaluación continua y gates de release por métricas.
2. Operar paneles de latencia, recuperación, seguridad, calidad de español, captura y Discord.
3. Desplegar contexto episódico adaptativo, OCR/fallback y automatización semántica avanzada.

**Puerta de salida:** las mejoras P3 no empeoran umbrales P0/P1 ni aumentan retención o permisos sin decisión explícita.

## Decisiones que deben evitarse

- No permitir shell, PowerShell, rutas de ejecutables o cadenas de comandos generadas por el modelo como interfaz genérica.
- No tratar una confirmación de lote, un permiso amplio o un token de sesión como autorización permanente.
- No usar coordenadas o teclado/ratón global como mecanismo primario cuando UI Automation puede identificar el control.
- No sortear UIPI, UIAccess, UAC ni el escritorio seguro; una operación bloqueada debe fallar cerrado.
- No enviar frames, audio ambiental o contenido de memoria al LLM por defecto ni almacenar crudos para “depurar después”.
- No asumir que captura local equivale a privacidad: el proveedor, región, retención, redacción y destinatario deben quedar explícitos.
- No activar `ADMINISTRATOR`, intents privilegiados, `MESSAGE_CONTENT` o acceso Discord más amplio de lo necesario.
- No hardcodear límites de Discord ni reintentar indefinidamente ante 401/403/429.
- No considerar SQLite como sustituto de una máquina de estados, un threat model, una suite de evaluación o una política de borrado.
- No mezclar historial, memoria, tareas, proyectos, Discord y captura sin scopes verificables.
- No lanzar OCR, codificación, red o trabajo pesado en el renderer/UI.
- No introducir P3 antes de cerrar P0/P1 ni aceptar una mejora de precisión que relaje consentimiento, mínimo privilegio o trazabilidad.
