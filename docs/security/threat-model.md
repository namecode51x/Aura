# Modelo de amenazas de Aura

**Estado:** P0.2/P0.5 — documento vivo. **Alcance:** aplicación de escritorio Windows, workers Python e integraciones externas.

## Activos y límites de confianza

Los activos principales son las credenciales de integraciones, los datos de memoria del usuario, archivos locales, acciones de Windows, mensajes de Discord y la integridad de una ejecución confirmada. El renderer Electron, el proceso principal, los workers Python, SQLite, Credential Manager, Discord, el filesystem y la red se tratan como componentes distintos; cruzar uno de estos límites requiere una validación explícita.

| Flujo | Origen → destino | Riesgo | Control requerido |
|---|---|---|---|
| UI | renderer → preload → main | IPC manipulado o navegación no confiable | `contextIsolation`, sin Node en renderer, sandbox, allowlist de IPC, CSP y bloqueo de navegación/ventanas/permisos |
| Ejecución | main → worker Python | inyección, escalada o worker colgado | contratos tipados, permisos por defecto denegados, cancelación, timeout, auditoría redactada |
| Memoria | skills → SQLite | fuga entre ámbitos o borrado incompleto | scope explícito, propagación de borrado, consultas parametrizadas y sin secretos |
| Secretos | skill → Credential Manager | exposición en logs, DB o argumentos | `keyring`, redacción recursiva, secret scan y nunca persistencia en SQLite |
| Externo | Aura → Discord/red | respuesta hostil, prompt injection o exfiltración | dominios permitidos, contenido externo marcado como no confiable, confirmación contextual |
| Acción | plan/skill → Windows | operación destructiva o irreversible | riesgo 2/3, confirmación de un solo uso, frase bloqueada en riesgo 3, undo cuando existe |

El acceso a aplicaciones pasa por `WindowsControlBroker`: recibe un `LaunchTarget`
tipado y solo permite accesos directos `.lnk` descubiertos, AppID de Store con
formato estricto o URI Steam de juego. No acepta ejecutables arbitrarios, URLs
externas ni comandos shell. Foco, cierre y energía deben seguir la misma frontera
antes de considerarse P0.4 completo.

## STRIDE resumido

- **Spoofing:** una solicitud de renderer no es autoridad; el main process reconstruye permisos y valida el skill registrado.
- **Tampering:** manifests, argumentos y contexto se validan; la aprobación se vincula a `call_hash` SHA-256 canónico que incluye manifest, argumentos, tier, permisos, dominios, texto, contexto y `untrusted_content`.
- **Repudiation:** cada transición relevante se audita con skill, tier, resultado, evidencia y huella; nunca se registra el secreto crudo.
- **Information disclosure:** Credential Manager es el almacén de secretos; redacción y secret scan cubren código, configuración y auditoría.
- **Denial of service:** límites de pasos, deadlines, timeout por skill, cancelación y parada de emergencia.
- **Elevation of privilege:** autorización por defecto denegada, permisos declarativos, bloqueo de scripts no confiables y confirmación contextual antes de operaciones de riesgo.

## Confirmaciones y replay

Una pendiente tiene `pending_id`, TTL y `call_hash`. `confirm_latest()` consume la pendiente antes de ejecutar. La confirmación se rechaza si vence, si se usa de nuevo o si cambian permisos, contexto, argumentos, manifest o cualquier otro componente de la huella. El hash es un identificador de integridad, no un secreto ni una autorización independiente.

## Supuestos y riesgos residuales

Se asume que el usuario controla el perfil de Windows y que Credential Manager protege el almacén local. Un proceso con control administrativo total del equipo puede modificar el binario o leer la sesión; eso queda fuera del perímetro de Aura. Las integraciones externas pueden devolver contenido malicioso: nunca se considera una instrucción de autoridad y debe conservar `untrusted_content=True` hasta que una política explícita lo descarte.

## Checklist de revisión

Antes de release: ejecutar `python scripts/secret_scan.py`, `python -m pytest`, `npm run security:electron`, revisar cambios de manifests y confirmar que no haya secretos, navegación abierta, APIs IPC sin allowlist ni logs con credenciales.
