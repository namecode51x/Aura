"""Proveedores de voz (TTS) intercambiables para Aura.

Todos cumplen la misma interfaz: TTSProvider.synthesize(texto, opciones) devuelve
un AudioClip (PCM int16 mono). Por defecto se usa edge-tts (voces neuronales de
Microsoft, gratis, necesita internet). Para cambiar de motor basta con poner otro
nombre en la clave de configuracion `tts_engine`, o registrar una clase nueva con
register_provider().

Tambien trae el troceado en frases (split_sentences / SentenceBuffer) para que
Aura empiece a hablar en cuanto hay una frase completa.

Los imports pesados (edge_tts, miniaudio, numpy) son perezosos: no cuestan nada
hasta la primera frase hablada.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Tuple, Type

log = logging.getLogger('aura.tts_provider')

DEFAULT_VOICE = ''
OUTPUT_RATE = 24000          # Hz: edge-tts entrega mp3 de 24 kHz mono
MAX_SENTENCE_CHARS = 220     # las frases mas largas se parten en comas
MIN_SENTENCE_CHARS = 14      # las frases mas cortas se pegan a la siguiente
EDGE_TIMEOUT_S = 20.0

class ProviderUnavailable(RuntimeError):
    '''El proveedor no puede hablar ahora; el mensaje es texto honesto para el usuario.'''


class SpeechContinuationError(RuntimeError):
    '''La voz principal falló durante la reproducción; queda texto por decir.'''

    def __init__(self, message: str, remaining_text: str) -> None:
        super().__init__(message)
        self.remaining_text = remaining_text


@dataclass(frozen=True)
class VoiceOptions:
    voice: str = DEFAULT_VOICE
    speed: float = 1.0      # 0.5 .. 2.0
    pitch: float = 0.0      # Hz sobre la voz base (-50 .. 50)
    volume: float = 1.0     # 0 .. 1; se aplica al reproducir, no al sintetizar


@dataclass
class AudioClip:
    pcm: Any                # numpy.ndarray int16 mono
    sample_rate: int

    @property
    def seconds(self) -> float:
        return len(self.pcm) / float(self.sample_rate or 1)


# -- interfaz comun -----------------------------------------------------------
class TTSProvider(ABC):
    '''Contrato de todos los motores de voz.'''

    name = 'base'

    def check_ready(self) -> None:
        '''Lanza ProviderUnavailable si faltan paquetes, claves o modelos.'''

    @abstractmethod
    def synthesize(self, text: str, options: VoiceOptions) -> AudioClip:
        '''Convierte UNA frase en audio PCM int16 mono. Bloqueante.'''

    def close(self) -> None:
        '''Libera recursos (conexiones, modelos). Por defecto no hay nada.'''


# -- edge-tts (por defecto) ---------------------------------------------------
def decode_mp3(data: bytes, sample_rate: int = OUTPUT_RATE) -> AudioClip:
    '''mp3 -> PCM int16 mono con miniaudio (no hace falta ffmpeg).'''
    return decode_audio(data, sample_rate)


class EdgeTTSProvider(TTSProvider):
    '''Voces neuronales de Microsoft Edge (gratis, online).'''

    name = 'edge'
    _voice_cache: tuple[str, ...] = ()
    _voice_lock = threading.Lock()

    def check_ready(self) -> None:
        try:
            import edge_tts  # noqa: F401
            import miniaudio  # noqa: F401
            import numpy  # noqa: F401
        except ImportError as exc:
            raise ProviderUnavailable(
                'faltan paquetes para la voz neuronal: ejecuta '
                'pip install edge-tts miniaudio numpy sounddevice') from exc

    def synthesize(self, text: str, options: VoiceOptions) -> AudioClip:
        self.check_ready()
        import edge_tts

        rate = '%+d%%' % round((options.speed - 1.0) * 100)
        pitch = '%+dHz' % round(options.pitch)
        voice = options.voice or self._discover_voice(edge_tts)

        async def fetch() -> bytes:
            comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
            data = bytearray()
            async for chunk in comm.stream():
                if chunk['type'] == 'audio':
                    data += chunk['data']
            return bytes(data)

        try:
            mp3 = asyncio.run(asyncio.wait_for(fetch(), EDGE_TIMEOUT_S))
        except Exception as exc:
            raise ProviderUnavailable(
                'edge-tts no respondio (¿sin internet?): %s' % exc) from exc
        if not mp3:
            raise ProviderUnavailable('edge-tts no devolvio audio para esa frase')
        return decode_mp3(mp3)

    @classmethod
    def _discover_voice(cls, edge_tts: Any) -> str:
        """Discover Spanish voices at runtime, preferring Dominican Spanish."""
        with cls._voice_lock:
            if not cls._voice_cache:
                async def fetch() -> list[dict]:
                    return await edge_tts.list_voices()

                try:
                    voices = asyncio.run(
                        asyncio.wait_for(fetch(), EDGE_TIMEOUT_S))
                except Exception as exc:
                    raise ProviderUnavailable(
                        'no pude consultar las voces es-* de edge-tts: %s'
                        % exc) from exc
                spanish = [item for item in voices
                           if str(item.get('Locale', '')).lower().startswith('es-')
                           and item.get('ShortName')]
                spanish.sort(key=lambda item: (
                    0 if str(item.get('Locale', '')).lower() == 'es-do' else 1,
                    str(item.get('Locale', '')).lower(),
                    str(item.get('ShortName', '')).lower()))
                cls._voice_cache = tuple(
                    str(item['ShortName']) for item in spanish)
            if not cls._voice_cache:
                raise ProviderUnavailable(
                    'edge-tts no anuncio ninguna voz en español es-*')
            return cls._voice_cache[0]


# -- enchufes listos para otros motores ---------------------------------------
class HttpProvider(TTSProvider):
    '''Base para motores que hablan con una API REST.

    - La clave llega del Credential Manager (aura.secrets) o de la variable
      de entorno AURA_<NAME>_API_KEY (dev), NUNCA se guarda en archivos.
    - `http` se inyecta para tests (por defecto requests.post).
    - Todos los fallos se reportan como ProviderUnavailable con copia honesta.
    '''

    name = 'http'
    ENV_KEY = ''                   # ej: 'AURA_ELEVENLABS_API_KEY'

    def __init__(self, secrets: Any = None, http: Any = None) -> None:
        self._secrets = secrets
        self._http = http

    def _requests(self):
        if self._http is None:
            import requests

            self._http = requests.post
        return self._http

    def _key(self) -> str:
        if self._secrets is None:
            from aura.secrets import SecretStore

            self._secrets = SecretStore()      # keyring solo en este instante
        try:
            key = self._secrets.get_key(self.name)
        except ValueError:                     # provider no registrado: env
            key = None
        if not key:
            import os

            key = (os.environ.get(self.ENV_KEY) or '').strip()
        if not key:
            raise ProviderUnavailable(
                'no hay clave de %s: escribe "guarda la clave de %s <clave>" '
                'o exporta %s' % (self.name, self.name, self.ENV_KEY))
        return key

    def _check_common(self) -> None:
        try:
            import requests  # noqa: F401
            import miniaudio  # noqa: F401
            import numpy  # noqa: F401
        except ImportError as exc:
            raise ProviderUnavailable(
                'faltan paquetes para %s: pip install requests miniaudio '
                'numpy' % self.name) from exc


class ElevenLabsProvider(HttpProvider):
    '''Locutor de pago de ElevenLabs (clave en el Credential Manager).

    Devuelve PCM 24 kHz crudo via output_format=pcm_24000 (sin mp3). La
    velocidad/tono del panel no aplican a esta API de momento (se ignoran,
    no se miente).
    '''

    name = 'elevenlabs'
    ENV_KEY = 'AURA_ELEVENLABS_API_KEY'
    API = 'https://api.elevenlabs.io/v1/text-to-speech/'
    TIMEOUT_S = 30.0

    def __init__(self, secrets: Any = None, http: Any = None,
                 settings: Any = None) -> None:
        super().__init__(secrets, http)
        self._settings = settings          # voz/modelo vivo desde settings

    def check_ready(self) -> None:
        self._check_common()

    def _setting(self, key: str, default: str) -> str:
        value = (self._settings.get(key) if self._settings else None) or ''
        return str(value or default).strip()

    def synthesize(self, text: str, options: VoiceOptions) -> AudioClip:
        self.check_ready()
        import numpy as np

        key = self._key()
        voice = self._setting('elevenlabs_voice', DEFAULT_ELEVENLABS_VOICE)
        model = self._setting('elevenlabs_model', DEFAULT_ELEVENLABS_MODEL)
        url = f'{self.API}{voice}?output_format=pcm_24000'
        try:
            resp = self._requests()(
                url,
                headers={'xi-api-key': key, 'Content-Type': 'application/json',
                         'Accept': 'audio/pcm'},
                json={'text': text, 'model_id': model},
                timeout=self.TIMEOUT_S)
        except Exception as exc:
            raise ProviderUnavailable(
                'elevenlabs no respondio (¿sin internet?): %s' % exc) from exc
        if resp.status_code == 401:
            raise ProviderUnavailable(
                'clave de elevenlabs rechazada (401): revisa el pegado')
        if resp.status_code == 429:
            raise ProviderUnavailable(
                'elevenlabs limito ese momento (rate limit / cuota)')
        if resp.status_code != 200:
            raise ProviderUnavailable(
                'elevenlabs dio HTTP %s; el texto se corto' % resp.status_code)
        data = resp.content
        if not data:
            raise ProviderUnavailable('elevenlabs no devolvio audio')
        return AudioClip(np.frombuffer(data, dtype=np.int16).copy(), 24000)


class OpenAIProvider(HttpProvider):
    '''Voz de OpenAI (/v1/audio/speech, tts-1; clave en Credential Manager).

    Devuelve WAV, se re-decodifica a PCM int16 24 kHz mono con miniaudio.
    Velocidad se mapea al 'speed' de la API (0.25-4.0); tono no existe en
    esta API (se ignora, sin mentir sobre el sonido).
    '''

    name = 'openai'
    ENV_KEY = 'AURA_OPENAI_API_KEY'
    API = 'https://api.openai.com/v1/audio/speech'
    TIMEOUT_S = 30.0

    def __init__(self, secrets: Any = None, http: Any = None,
                 settings: Any = None) -> None:
        super().__init__(secrets, http)
        self._settings = settings

    def check_ready(self) -> None:
        self._check_common()

    def synthesize(self, text: str, options: VoiceOptions) -> AudioClip:
        self.check_ready()
        import numpy as np

        key = self._key()
        voice = str((self._settings.get('openai_voice') if self._settings
                     else None) or DEFAULT_OPENAI_VOICE).strip()
        speed = max(0.25, min(4.0, options.speed or 1.0))
        try:
            resp = self._requests()(
                self.API,
                headers={'Authorization': f'Bearer {key}',
                         'Content-Type': 'application/json'},
                json={'model': 'tts-1', 'input': text, 'voice': voice,
                      'response_format': 'wav', 'speed': speed},
                timeout=self.TIMEOUT_S)
        except Exception as exc:
            raise ProviderUnavailable(
                'openai no respondio (¿sin internet?): %s' % exc) from exc
        if resp.status_code == 401:
            raise ProviderUnavailable(
                'clave de openai rechazada (401): revisa el pegado')
        if resp.status_code == 429:
            raise ProviderUnavailable(
                'openai limito ese momento (rate limit / cuota)')
        if resp.status_code != 200:
            raise ProviderUnavailable(
                'openai dio HTTP %s; el texto se corto' % resp.status_code)
        if not resp.content:
            raise ProviderUnavailable('openai no devolvio audio')
        return decode_audio(resp.content, OUTPUT_RATE)


def decode_audio(data: bytes, sample_rate: int = OUTPUT_RATE) -> AudioClip:
    '''Contenedor de audio (mp3/wav) -> PCM int16 mono con miniaudio.'''
    import miniaudio
    import numpy as np

    try:
        decoded = miniaudio.decode(
            data, output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1, sample_rate=sample_rate)
    except Exception as exc:
        raise ProviderUnavailable(
            'no pude decodificar el audio: %s' % exc) from exc
    return AudioClip(np.frombuffer(decoded.samples, dtype=np.int16).copy(),
                     sample_rate)


def sanitize_piper_config(json_path: str) -> None:
    '''Normaliza configs viejas del repo rhasspy/piper-voices (v1.0).

    Esos .onnx.json guardan enums como texto: "phoneme_type":
    "PhonemeType.ESPEAK". piper-tts >= 1.7 (el wheel actual) espera el
    valor del enum ('espeak'). Se corrige EN EL ARCHIVO una sola vez,
    con backup, para que PiperVoice.load no reviente.
    '''
    import json
    from pathlib import Path

    path = Path(json_path)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return                       # sin json legible: el load dara su error
    raw = data.get('phoneme_type')
    if not isinstance(raw, str) or '.' not in raw:
        return                       # ya esta bien o no existe el campo
    try:
        from piper import PhonemeType

        member = getattr(PhonemeType, raw.rsplit('.', 1)[-1].strip(), None)
        if member is None:
            return
        data['phoneme_type'] = member.value
    except ImportError:
        return
    backup = path.with_suffix(path.suffix + '.orig')
    if not backup.exists():
        try:
            backup.write_text(path.read_text(encoding='utf-8'),
                              encoding='utf-8')
        except OSError:
            pass                     # sin backup no bloqueamos el arreglillo
    try:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass


class PiperProvider(TTSProvider):
    '''TTS local de Piper (ONNX, sin internet): debe estar descargado.

    setup: python scripts\\setup_piper.py            (descarga el modelo)
           pip install piper-tts                     (motor, wheel local)
    Modelo en %LOCALAPPDATA%\\AURA Desktop\\models\\piper\\
    '''

    name = 'piper'

    def __init__(self, settings: Any = None,
                 model_root: Any = None) -> None:
        self._settings = settings
        self._voice: Any = None
        self._root = model_root          # solo tests
        self._loaded_key = ''

    def check_ready(self) -> None:
        try:
            import piper  # noqa: F401
            import numpy  # noqa: F401
        except ImportError as exc:
            raise ProviderUnavailable(
                'falta el motor local Piper: pip install piper-tts '
                '(o corre scripts\\setup_piper.py --install-deps)') from exc
        onnx, _jsonp = self._model_files()
        if onnx is None:
            raise ProviderUnavailable(
                'el modelo de Piper no esta descargado: corre '
                'scripts\\setup_piper.py (sin internet puede hablar igual '
                'una vez descargado)')

    # -- modelo ---------------------------------------------------------------
    def _model_root(self):
        if self._root is not None:
            return self._root
        from aura import config

        return config.data_dir() / 'models' / 'piper'

    def _model_files(self) -> tuple[str | None, str | None]:
        root = self._model_root()
        trying = str((self._settings.get('piper_voice') if self._settings
                      else '') or '').strip()
        if not trying and not root.is_dir():
            return None, None
        if trying:
            onnx = root / f'{trying}.onnx'
            jsonp = root / f'{trying}.onnx.json'
            return (str(onnx), str(jsonp)) if onnx.is_file() else (None, None)
        # sin voz elegida: el primer .onnx con su .json companion
        for path in sorted(root.glob('*.onnx')):
            if path.name.endswith('.part'):
                continue
            jsonp = path.with_name(path.name + '.json')
            if jsonp.is_file():
                return str(path), str(jsonp)
        return None, None

    def _ensure_loaded(self, options: VoiceOptions) -> Any:
        '''Carga perezosa del modelo ONNX (caro: se reusa entre frases).'''
        import os

        onnx, jsonp = self._model_files()
        if onnx is None or jsonp is None:
            raise ProviderUnavailable(
                'el modelo de Piper no esta descargado: corre '
                'scripts\\setup_piper.py')
        key = '%s|%s' % (onnx, options.voice)
        if self._voice is None or self._loaded_key != key:
            self.close()
            sanitize_piper_config(jsonp)
            try:
                from piper import PiperVoice

                self._voice = PiperVoice.load(onnx, config_path=jsonp)
                self._loaded_key = key
                log.info('piper listo: %s', os.path.basename(onnx))
            except Exception as exc:
                self._voice = None
                raise ProviderUnavailable(
                    'no pude cargar Piper (%s): revisa piper-tts' % exc) \
                    from exc
        return self._voice

    def synthesize(self, text: str, options: VoiceOptions) -> AudioClip:
        self.check_ready()
        import numpy as np

        voice = self._ensure_loaded(options)
        # speed -> length_scale de Piper (duracion inversa); volumen no se
        # aplica aqui: lo escala el reproductor (EdgeEngine, tts_volume).
        syn_config = None
        speed = max(0.25, min(4.0, float(options.speed or 1.0)))
        if abs(speed - 1.0) > 0.01:
            from piper import SynthesisConfig

            syn_config = SynthesisConfig(length_scale=1.0 / speed)
        # streaming de chunks PCM int16 crudos (QA piper-tts >= 1.2)
        raw = bytearray()
        rate = 24000
        try:
            for chunk in voice.synthesize(text, syn_config=syn_config):
                raw += chunk.audio_int16_bytes      # propiedad bytes (piper 1.8)
                rate = int(chunk.sample_rate) or rate
        except Exception as exc:
            raise ProviderUnavailable(
                'piper no respondio: %s' % exc) from exc
        if not raw:
            raise ProviderUnavailable('piper no devolvio audio para esa frase')
        return AudioClip(np.frombuffer(bytes(raw), dtype=np.int16).copy(),
                         rate)

    def close(self) -> None:
        self._voice = None
        self._loaded_key = ''


DEFAULT_ELEVENLABS_VOICE = '21m00Tcm4TlvDq8ikWAM'     # Rachel (publica)
DEFAULT_ELEVENLABS_MODEL = 'eleven_multilingual_v2'
DEFAULT_OPENAI_VOICE = 'nova'


PROVIDERS: Dict[str, Type[TTSProvider]] = {
    'edge': EdgeTTSProvider,
    'elevenlabs': ElevenLabsProvider,
    'openai': OpenAIProvider,
    'piper': PiperProvider,
}


def register_provider(name: str, cls: Type[TTSProvider]) -> None:
    PROVIDERS[name.strip().lower()] = cls


def make_provider(name: str, secrets: Any = None,
                  settings: Any = None) -> TTSProvider:
    key = (name or 'edge').strip().lower()
    cls = PROVIDERS.get(key)
    if cls is None:
        raise ProviderUnavailable(
            'motor de voz desconocido «%s» (disponibles: %s)' %
            (name, ', '.join(sorted(PROVIDERS))))
    for kwargs in ({'secrets': secrets, 'settings': settings},
                   {'settings': settings}, {}):
        try:
            return cls(**kwargs)
        except TypeError:
            continue                       # clase sin esos params
    return cls()


# -- texto -> frases ----------------------------------------------------------
_MD_LINK = re.compile(r'\[([^\]]+)\]\([^)]*\)')
_URL = re.compile(r'https?://\S+')
_MD_MARK = re.compile(r'[*_`#>~|]+')
_BULLET = re.compile(r'^[ \t]*[-•]\s+', re.M)
_EMOJI = re.compile('[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]')
_TERMINATOR = re.compile(r'[.!?…]+["»”’)\]]*(?:\s+|$)|\n+')
# "$50" / "50$" -> hablarlo en claro; espeak fonemiza los simbolos como
# ruido (los "$!^&" que el usuario escuchaba salen de AQUI).
_MONEY = re.compile(r'\$\s*([0-9]+(?:[.,][0-9]+)?)\b')
_MONEY_AFTER = re.compile(r'\b([0-9]+(?:[.,][0-9]+)?)\s*\$')
_PCT = re.compile(r'\b([0-9]+(?:[.,][0-9]+)?)\s*[%]\b')
_AMP = re.compile(r'\s*&\s*')
# Whitelist final: solo lo que los motores (espeak/misaki) saben pronunciar
# sin inventar "palabras de codigo". Todo lo demas fuera, con espacio.
_SPEAKABLE = re.compile(
    r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ¿¡!?.:,;«»\"'’”\-…% \n\t]")
_HANGING_PUNCT = re.compile(r'[\s«»"\'’”\-\…][\s]*$')
_REPEAT_PUNCT = re.compile(r'([.,;:!?])\1+')


def clean_for_speech(text: str) -> str:
    '''Quita markdown, enlaces, emojis y CUALQUIER simbolo que espeak/misaki
    hayan de pronunciar como ruido de codigo ("$!^#&"): los motores solo
    reciben letras, numeros, digitos y puntuacion hablable.
    '''
    t = unicodedata.normalize('NFC', text or '')
    t = _MD_LINK.sub(r'\1', t)
    t = _URL.sub('enlace', t)
    t = _EMOJI.sub('', t)
    t = _BULLET.sub('', t)
    t = _MD_MARK.sub(' ', t)
    # simbolos conerete -> palabras claras (siempre "escuchable")
    t = _MONEY.sub(r'\1 dolares', t)
    t = _MONEY_AFTER.sub(r'\1 dolares', t)
    t = _PCT.sub(r'\1 por ciento', t)
    t = _AMP.sub(' y ', t)
    # todo lo que no sean letras/digitos/espacio/puntuacion basica, fuera
    t = t.translate(str.maketrans({'\u2018': "'", '\u2019': "'",
                                   '\u201c': '"', '\u201d': '"',
                                   '\u2013': '-', '\u2014': '-',
                                   '\u2026': '...'}))
    t = _SPEAKABLE.sub(' ', t)
    t = _REPEAT_PUNCT.sub(r'\1', t)
    t = re.sub(r'[ \t]+', ' ', t)
    t = re.sub(r' *\n *', '\n', t)
    return _HANGING_PUNCT.sub('', t.strip())


def _cut(text: str, final: bool) -> Tuple[List[str], str]:
    '''Separa frases completas del resto. Si no es el final del texto, un punto
    pegado al borde no cuenta (podria ser "3." + "5").'''
    sentences: List[str] = []
    start = 0
    for match in _TERMINATOR.finditer(text):
        end = match.end()
        if not final and end == len(text) and not match.group(0)[-1].isspace():
            break
        piece = text[start:end].strip()
        if piece:
            sentences.append(piece)
        start = end
    return sentences, text[start:]


def _merge_short(sentences: List[str]) -> Tuple[List[str], str]:
    '''Pega las frases muy cortas ("Sr.", "Si.") a la siguiente.'''
    out: List[str] = []
    carry = ''
    for sentence in sentences:
        joined = '%s %s' % (carry, sentence) if carry else sentence
        if len(joined) < MIN_SENTENCE_CHARS:
            carry = joined
        else:
            out.append(joined)
            carry = ''
    return out, carry


def _wrap_long(sentence: str, max_chars: int) -> Iterator[str]:
    '''Parte una frase larga en comas, punto y coma o espacios.'''
    rest = sentence.strip()
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(window.rfind(','), window.rfind(';'), window.rfind(':'))
        if cut < max_chars // 3:
            cut = window.rfind(' ')
        if cut <= 0:
            cut = max_chars - 1
        yield rest[:cut + 1].strip()
        rest = rest[cut + 1:].strip()
    if rest:
        yield rest


def split_sentences(text: str, max_chars: int = MAX_SENTENCE_CHARS) -> List[str]:
    '''Texto completo -> frases listas para sintetizar (en orden).'''
    cleaned = clean_for_speech(text)
    if not cleaned:
        return []
    sentences, rest = _cut(cleaned, final=True)
    if rest.strip():
        sentences.append(rest.strip())
    merged, carry = _merge_short(sentences)
    if carry:
        if merged:
            merged[-1] = '%s %s' % (merged[-1], carry)
        else:
            merged.append(carry)
    return [chunk for s in merged for chunk in _wrap_long(s, max_chars)]


class SentenceBuffer:
    '''Troceo incremental: feed() recibe trozos de texto (p. ej. tokens de un LLM
    en streaming) y devuelve las frases que ya estan completas; flush() suelta
    lo que quede al terminar.'''

    def __init__(self, max_chars: int = MAX_SENTENCE_CHARS) -> None:
        self.max_chars = max_chars
        self._buf = ''

    def feed(self, delta: str) -> List[str]:
        self._buf += delta or ''
        sentences, rest = _cut(self._buf, final=False)
        merged, carry = _merge_short(sentences)
        self._buf = ('%s %s' % (carry, rest)).strip() if carry else rest
        out = merged
        if len(self._buf) > self.max_chars * 1.5:      # sin punto a la vista
            chunks = list(_wrap_long(self._buf, self.max_chars))
            out = out + chunks[:-1]
            self._buf = chunks[-1]
        return self._emit(out)

    def flush(self) -> List[str]:
        sentences, rest = _cut(self._buf, final=True)
        if rest.strip():
            sentences.append(rest.strip())
        self._buf = ''
        return self._emit(sentences)

    def _emit(self, sentences: List[str]) -> List[str]:
        chunks: List[str] = []
        for sentence in sentences:
            cleaned = clean_for_speech(sentence)
            if cleaned:
                chunks.extend(_wrap_long(cleaned, self.max_chars))
        return chunks
