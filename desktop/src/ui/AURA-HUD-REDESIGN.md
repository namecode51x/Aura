# Aura · rediseño del centro de control (capas v2 y v3)

## Capa v3: vidrio y HUD (2026-12)

La capa v2 dejó la interfaz plana y ocultó piezas del HUD. La v3 recupera el
estilo tecnológico pedido, sin tocar la lógica:

- `aura-tokens.css` define la escala única: superficies, radios, espaciado en
  múltiplos de 4, tipografía, tiempos y variables de vidrio.
- `aura-glass.css` contiene una sola clase de vidrio (`.glass-panel`) con
  `backdrop-filter`, borde con luz superior y sombra interior. Las tarjetas del
  panel la reutilizan.
- Se restauran las coordenadas, la scanline, los índices y el pie técnico; ya
  no se ocultan con `display: none`.
- Ventana principal: `backgroundMaterial: 'acrylic'` y `roundedCorners` en
  Windows; el fondo del panel es semitransparente para que el material se vea.
  En Windows 10 el vidrio es solo interno (CSS).
- Límite de rendimiento: como máximo tres capas con desenfoque visibles a la
  vez; `contain: paint` en las tarjetas; el desenfoque se apaga con bajo
  consumo y con `prefers-reduced-motion`.
- Para revertir la v3: quita los imports de `aura-tokens.css` y
  `aura-glass.css` en `desktop/src/main.tsx`.

## Capa v2: futurista, limpia y legible

## Capa v2: futurista, limpia y legible

- `aura-v2.css` (navegación e inicio) y `aura-v2-views.css` (vistas y widgets) se importan al final desde `main.tsx`.
- En el inicio, el núcleo de Aura va antes de las métricas y los módulos secundarios quedan plegados (`details.dashboard-more` en `DashboardOperations.tsx`).
- El acento sigue usando `--cyan`, el color elegido en Personalizar.
- Para revertir: quitar los dos imports y devolver `{children}` y la sección de módulos a su posición anterior.
- Pendiente: revisión visual en la app en ejecución. Donde difiera, la capa v2 prevalece sobre la dirección base descrita abajo.

## Dirección visual base

La interfaz combina un HUD técnico sobrio con navy casi negro, una malla/mesh azul de baja intensidad y cian eléctrico para actividad y foco. El ámbar se reserva para atención; el rojo, para errores. Se evitan el glassmorphism dominante, las sombras pesadas y las métricas inventadas. Esta es una implementación nativa del cliente Electron existente, no una maqueta aislada.

Referencias visuales indicadas para el trabajo: [Jarvis UI](https://skillsui.app/skills/jarvis) y [mesh-gradient-dark-blue-clean](https://raw.githubusercontent.com/MengTo/Skills/main/agent-skills/web-design/mesh-gradient-dark-blue-clean/demo/PROMPT.md).

## Jerarquía de información

1. **Salud del sistema:** CPU y RAM en primer plano, con núcleos y memoria utilizada/total como contexto. La conectividad y los errores se muestran como estado; CPU incorpora una comparación con la lectura previa cuando existe histórico.
2. **Agente principal:** fase actual de Aura —en espera, escuchando, procesando o respondiendo— y estado de llamada cuando está activa. No se simulan agentes secundarios: esta compilación utiliza un único runtime principal.
3. **Cola de tareas:** cantidad de tareas pendientes, total disponible y variación desde la lectura anterior. Incluye error, carga, estado vacío y avisos para tareas que requieren reintento.

En el segundo nivel se agrupan logs de sesión, uso del proveedor, acceso local, integraciones, TTS y memoria de conversación. Los accesos a chat, tareas, sistema y ajustes conducen a vistas que ya existen en Aura.

## Tokens principales

| Uso | Valor / regla |
|---|---|
| Fondo | `#060A12` (near-black navy) |
| Superficies | navy entre `#080E18` y `#122235`, con bordes fríos de baja opacidad |
| Acento | cian `#62E8FF`; reservado para foco, acciones primarias y actividad |
| Atención / error | ámbar `#F2BD72` / rojo `#F07B83` |
| Tipografía UI | Segoe UI Variable / Segoe UI |
| Telemetría | Cascadia Mono / Consolas, cifras tabulares |
| Tarjetas | radios de 11–13 px, borde fino, profundidad contenida |
| Movimiento | feedback/transiciones de 150–220 ms; se respeta `prefers-reduced-motion` |

Los tokens y overrides ejecutables viven en `premium-operations.css`, importado después de `premium-theme.css`; así el tema base queda intacto y la dirección visual nueva permanece en una capa única y fácil de ajustar.

## Módulos y datos

`DashboardOperations.tsx` agrupa las tres métricas prioritarias y ocho tarjetas secundarias. Consume estado, preferencias, identidad de voz, métricas de sistema e integración de tareas desde la API existente (`window.aura`) y el store conversacional. Los módulos incluyen estados de carga, vacío, error, desconectado, ejecución y atención cuando esos estados corresponden al dato disponible.

El cliente todavía no expone uso de tokens/costo por petición ni agentes secundarios. Por eso el dashboard los identifica como no medidos/no configurados en vez de producir cifras o actividad ficticia. La tarjeta de memoria cuenta los mensajes visibles de la sesión actual (hasta 100), no el archivo histórico de conversaciones.

## Rendimiento, voz y comandos

Los logs no suscriben el dashboard completo a cada fragmento de texto: el subcomponente de actividad lee el stream de forma aislada cada 240 ms. `Reactor.tsx` actualiza directamente los nodos SVG que responden al audio, sin repintar el componente React a 10 Hz; el muestreo se detiene con la ventana oculta, `lowPower` o `prefers-reduced-motion`. El holograma anterior se sustituyó por un núcleo orbital cian con pulsos reactivos, sin filtros de blur SVG y con gradientes únicos por instancia.

La orden “abre panel de control” se resuelve localmente con `showControlPanel()` y no se envía al worker de conversación, para que no se interprete como una acción sobre Windows.

## Piezas modificadas

- `App.tsx`: conecta el dashboard y sus destinos de navegación al estado actual de Aura.
- `DashboardOperations.tsx`: tarjetas prioritarias, integraciones, cola, logs, seguridad, TTS y contexto.
- `QuickBar.tsx`: metadatos y comando compacto, autofocus, envío por Enter, cierre por Escape, estado de envío y error accesible.
- `SpeakingOverlay.tsx`: conserva el flujo de eventos de voz y preferencias; `premium-theme.css` ajusta la presentación del widget de 430 × 176.
- `premium-theme.css`: tema base existente, conservado sin cambios.
- `premium-operations.css`: tokens, mesh discreta, estados, breakpoints, foco visible y soporte de movimiento reducido; se importa después de los estilos base desde `main.tsx`.

## Validación

Validado con `npm run build` desde `desktop` (typecheck de renderer y Electron y producción de bundles de main, preload y renderer). No se modificaron contratos de IPC para inventar telemetría.
