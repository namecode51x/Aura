"""Prueba REAL de la herramienta integrada browser_search de Groq.

- Lee la clave del mismo sitio que la app: Credential Manager (service
  "AURA Desktop"), con la variable de entorno como respaldo (resolve_key).
- NO imprime la clave ni la escribe en logs.
- Pregunta benigna; comprueba una vez sin streaming y una con streaming
  usando EXACTAMENTE la ruta que ya usa aura (LLMClient.streamer).
- Inspecciona si la respuesta trae URLs recuperables (annotations /
  executed_tools / texto) para decidir si puede alimentar web_fetch.
"""

from __future__ import annotations

import json
import os
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura import config, llm, secrets  # noqa: E402

QUESTION = ("¿Cuál fue la fecha de lanzamiento del telescopio James Webb "
            "y quién lo construyó?")


def native_call(client: llm.LLMClient, model: str) -> dict:
    """Una llamada nativa con browser_search para inspeccionar el payload."""
    transport = client._transport or None
    import requests

    provider = llm.PROVIDERS["groq"]
    key = llm.resolve_key(client._secrets, "groq")
    if not key:
        print("SIN CLAVE (ni Credential Manager ni entorno); no se prueba.")
        return {}
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": QUESTION}],
        "temperature": 1.0,
        "max_completion_tokens": 1200,
        "top_p": 1,
        "stream": False,
        "tool_choice": "required",
        "tools": [{"type": "browser_search"}],
    }
    response = requests.post(
        f"{provider.base_url}/chat/completions",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"},
        json=payload, timeout=60.0)
    print(f"HTTP {response.status_code} (nativa, model={model})")
    usage = response.json().get("usage") or {}
    print("usage nativa:", json.dumps({k: v for k, v in usage.items()
                                     if isinstance(v, (int, float))},
                                     ensure_ascii=False))
    message = ((response.json().get("choices") or [{}])[0]).get("message",
                                                               {})
    text = str(message.get("content") or "")
    print("RESPUESTA (primeros 600 chars):")
    print(text[:600])
    # Citas canónicas dentro del mensaje:
    annotations = message.get("annotations")
    executed = message.get("executed_tools")
    print("tiene annotations:", annotations is not None)
    if annotations:
        print("annotations:", json.dumps(annotations, ensure_ascii=False)[:800])
    print("tiene executed_tools:", executed is not None)
    if executed:
        blob = json.dumps(executed, ensure_ascii=False)
        output = ""
        if (isinstance(executed, list) and executed
                and isinstance(executed[0], dict)):
            output = str(executed[0].get("output") or "")
        print("output completo del tool (", len(output), "chars ):")
        print(output)
        from collections import Counter
        # ¿Hay URLs de verdad por RESULTADO? (no solo la de la búsqueda)
        urls = re.findall(r"https?://[^\s\"')+\u3011]+", output)
        hosts = Counter(urlparse(u).netloc for u in urls)
        print("URLs totales:", len(urls), "por host:", dict(hosts))
    return usage


def starred_stream(client: llm.LLMClient) -> None:
    """La ruta de Aura: streamer(..., browser_search=True)."""
    try:
        streamer = client.streamer([{"role": "user", "content": QUESTION}],
                                   max_tokens=1000, timeout=60.0,
                                   browser_search=True)
        chunks = 0
        for _ in streamer:
            chunks += 1
        print("STREAM:", chunks, "trozos; provider =",
              streamer.meta.get("provider"))
        print("STREAM (primeros 400 chars):", streamer.partial[:400])
    except llm.LLMError as exc:
        print("STREAM falló:", exc.category, "-", exc)


def main() -> None:
    store = secrets.SecretStore()
    status = store.status()
    print("claves detectadas (booleans):", status)
    print("clave en Credential Manager:", status.get("groq"))
    env_key = (os.environ.get("AURA_GROQ_API_KEY") or "").strip()
    print("clave en entorno como respaldo:", bool(env_key))
    client = llm.LLMClient(store, config.Settings())
    print("proveedores listos:", client.configured_providers())
    native_call(client, llm.PROVIDERS["groq"].default_model)
    starred_stream(client)


if __name__ == "__main__":
    main()
