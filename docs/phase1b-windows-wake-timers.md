# Temporizadores de activación de Windows — investigación Fase 1B

Consulta: 11 de diciembre de 2026.

## Hallazgos oficiales

Microsoft documenta los wake-up events para reanudar desde suspensión clásica S3 e hibernación S4 con un waitable timer creado por `CreateWaitableTimer` y configurado con `SetWaitableTimer(..., fResume=TRUE)`. La documentación advierte que los equipos pueden no soportar la reanudación solicitada; la llamada puede no producir soporte efectivo. En Modern Standby (S0 Low Power Idle) aplica un modelo distinto. Un wake automático tampoco enciende necesariamente la pantalla y Windows puede volver a dormir tras el temporizador de inactividad no atendida.

`SetWaitableTimer` usa instantes absolutos basados en UTC. En Windows 8 y posteriores, intervalos relativos no incluyen el tiempo que el equipo estuvo en estados de baja energía. El parámetro `fResume` solicita reanudar el sistema, pero puede devolverse `ERROR_NOT_SUPPORTED` en equipos sin soporte.

La guía de Microsoft para Alarmas y temporizadores de Clock indica que estos pueden funcionar aunque la app esté cerrada o el dispositivo bloqueado, pero el equipo debe permanecer despierto para mostrar notificaciones; recomienda ajustar las opciones de suspensión y mantener volumen suficiente.

## Decisión de implementación

Aura Fase 1B no habilitará ni creará wake timers. Se informará que las alarmas locales requieren PC despierta/encendida y Aura abierta. Una posible integración futura deberá ser opt-in, detectar soporte por equipo, explicar el impacto de energía y ofrecer una prueba reversible.

## Fuentes

- Microsoft Learn, “System Wake-up Events”: https://learn.microsoft.com/en-us/windows/win32/power/system-wake-up-events
- Microsoft Learn, “SetWaitableTimer function”: https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-setwaitabletimer
- Microsoft Support, “How to use alarms and timers in the Clock app in Windows”: https://support.microsoft.com/en-us/windows/apps/how-to-use-alarms-and-timers-in-the-clock-app-in-windows
