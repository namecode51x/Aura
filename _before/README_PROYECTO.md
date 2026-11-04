# AURA - Asistente de IA Completo

## Visión General
AURA es un asistente de inteligencia artificial completo que combina un motor de inferencia Groq/OpenRouter con un framework OpenJarvis vendorizado, proporcionando capacidades avanzadas de agente, memoria persistente, herramientas nativas y modo mayordomo formal.

## Estado Actual ✅

- **Vendorización**: OpenJarvis vendorizado en `vendor/openjarvis` con 1427 archivos Python y extensión Rust compilada
- **Motor de Inferencia**: Usa claves Groq/OpenRouter ya administradas por AURA
- **Rust Extensión**: Compilada y disponible (`openjarvis_rust`), habilitando memoria persistente y optimizaciones
- **Tests**: 989 pruebas pasaron (incluyendo bridge, commands y app)

## Arquitectura

```
AURA Core
│
├── jarvis/engine.py - AuraCloudEngine usando Groq/OpenRouter keys
├── jarvis/bridge.py - Parser de comandos determinista
├── jarvis/commands.py - Patrones de voz/chat para OpenJarvis
├── jarvis/tools.py - 5 herramientas nativas de AURA
├── jarvis/app.py - Aplicación principal con hooks
└── jarvis/engine.py - Motor de inferencia con memoria Rust
```

## Integración con OpenJarvis

### Motor de Inferencia
- `AuraCloudEngine` en `aura/jarvis/engine.py`
- Usa exactamente las claves Groq/OpenRouter que ya administra AURA
- No duplica credenciales, reutiliza las existentes

### Rust Bridge
- Extensión compilada `openjarvis_rust`
- Habilita memoria persistente, herramientas nativas y optimizaciones
- Store de hechos extraíbles y recuperables

### Skills (20 instaladas)
Catálogo de skills disponible incluyendo:
- backup-files, calendar-prep, code-lint, code-test-gen
- compare-docs, daily-digest, dependency-audit
- email-draft, file-deduplicator, file-organizer
- knowledge-extract, meeting-notes, pdf-summarize
- security-scan, todo-from-notes, translate-doc
- topic-research, web-summarize

## Las 5 Herramientas Nativas de AURA

### 1. aura_tasks
Gestiona tareas locales en SQLite.
- `list` - Lista pendientes
- `add` - Crea una tarea con título y fecha opcional
- `complete` - Marca una tarea como hecha por título

### 2. aura_memory
Busca y guarda recuerdos duraderos.
- `search` - Busca en la memoria local por texto
- `remember` - Guarda un nuevo recuerdo

### 3. aura_launch_app
Abre aplicaciones del PC.
- Parámetro: `app` (nombre de la aplicación)
- Ejemplo: `«jarvis, abre Spotify»`

### 4. aura_speak
Hace que AURA hable por voz.
- Modo mayordomo por defecto: prepends frases formales
- Frases: "Si, senor", "De inmediato, senor", "La tarea esta hecha, senor"
- Sobreescritable via hooks.speak

### 5. aura_system
Devuelve estado del equipo.
- Fecha/hora local con zona horaria
- Información del sistema operativo
- Estado de batería (si está disponible)
- Espacio libre en disco

## Modo Mayordomo

AURA puede hablar en estilo mayordomo formal cuando se activa.

**Frases predeterminadas:**
- "Si, senor"
- "De inmediato, senor"
- "Como usted prefiera, senor"
- "La tarea esta hecha, senor"
- "Un momento mientras lo arreglo, senor"
- "Desea algo mas, senor?"
- "Como usted mande, senor"

**Funcionamiento:**
- Cada llamada a `aura_speak` prepends automáticamente una frase mayordomo
- Si el usuario provee `hooks.speak` personalizado, se usa esa función
- El modo se activa cuando no hay hooks personalizados instalados

**Ejemplo:**
```
Input:  "Organiza tus descargas"
Output: "Si, senor. Organiza tus descargas"

Input:  "Indexa la carpeta D:\Proyectos"
Output: "La tarea esta hecha, senor. Indexa la carpeta D:\Proyectos"
```

## Comandos de Voz/Chat

### Modo Agente
- `«jarvis, <tarea>»` - Modo agente con herramientas reales
- `«investiga a fondo <tema>»` - Investigación profunda multi-paso

### Skills
- `«qué skills tienes»` - Catálogo de skills disponibles
- `«usa la skill <nombre> con <args>»` - Ejecutar skill específica

### Conocimiento Local
- `«indexa la carpeta <path> en mi conocimiento»` - Indexar para búsqueda local
- `«busca en mi conocimiento sobre <tema>»` - Recuperar de memoria

### Permisos
- `«permite a jarvis usar la terminal»` - Dar permiso de terminal
- `«permite a jarvis escribir archivos»` - Dar permiso de archivos
- `«revoca los permisos de jarvis»` - Revocar permisos

### Diagnóstico
- `«estado de jarvis»` - Estado actual de Jarvis
- `«lista los agentes»` - Agentes disponibles
- `«permisos de jarvis»` - Estado de permisos

## Flujo de Trabajo

1. **Usuario habla**: `«jarvis, organiza mis descargas»`
2. **Parser** (`commands.py`): Reconoce patrón, devuelve `JarvisCommand(AGENT, payload="organiza tus descargas")`
3. **Bridge**: Ejecuta en modo agente con herramientas reales
4. **Tools disponibles**: aura_tasks, aura_memory, aura_launch_app, aura_speak, aura_system
5. **Resultado**: AURA ejecuta la tarea y responde (posiblemente en modo mayordomo)

## Requisitos del Sistema

- Python 3.10+ (compatibilidad OpenJarvis)
- OpenJarvis vendorizado en `vendor/openjarvis/src`
- Dependencias: click, croniter, datasets, ddgs, httpx, openai, psutil, etc.
- Rust toolchain para la extensión compilada (versión local 1.99.1)
- Claves Groq/OpenRouter para el motor de inferencia

## Desarrollo

### Instalación
```bash
# Desde la raíz del proyecto
cd D:/Proyectos/Aura-Asistente

# Instalar openjarvis desde el vendor
.venv/Scripts/python -m pip install -e vendor/openjarvis --no-build-isolation

# O usando la ruta del source
import sys
sys.path.insert(0, 'vendor/openjarvis/src')
import openjarvis
```

### Agregar nuevas tools
1. Crear clase `BaseTool` subclase en `tools.py`
2. Decorar con `@ToolRegistry.register("nombre_tool")`
3. Implementar propiedad `spec` y método `execute(**params)`
4. Agregar a lista `AURA_NATIVE_TOOLS` si es nativo de AURA

### Configurar hooks
```python
from aura.jarvis.tools import AuraHooks, set_hooks

def mis_hooks():
    return AuraHooks(
        list_tasks=lambda: [...],
        speak=lambda text: f"Custom: {text}",
    )

set_hooks(mis_hooks())
```

## Próximos Pasos Sugeridos

1. **Probar agente completo**: `«jarvis, organiza mis descargas»` con clave Groq
2. **Indexar carpetas importantes**: `«indexa la carpeta D:\Proyectos en mi conocimiento»`
3. **Configurar permisos**: `«permite a jarvis usar la terminal»` desde el chat
4. **Probar modo mayordomo**: Verificar que AURA hable con estilo formal
5. **Probar skills**: `«qué skills tienes»` para ver catálogo completo

## Contacto y Soporte

- Proyecto: AURA-Asistente en `D:/Proyectos/Aura-Asistente`
- Framework: OpenJarvis vendorizado
- Motor: Groq/OpenRouter
- Rust: Compilado localmente
- Tests: 989 pruebas pasando

---

*Generado el 30 de octubre de 2026 por Codebuff*