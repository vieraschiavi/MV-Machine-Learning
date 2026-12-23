"""La voz de los videos de MV Kobra AI, para que los productos suenen a una sola.

Es la locución del video del Copiloto, reproducida con Chatterbox (Resemble AI,
licencia MIT): corre en la propia máquina, no cuesta por carácter y no manda el
texto a ningún servicio. Habla los tres idiomas con el mismo timbre.

La muestra de voz no se copia a este repositorio: se baja del de Kobra, clavada
en un commit y con su huella, así si allá cambia el video acá no cambia la voz
sin que nadie lo decida. Los ajustes de estilo son los de Kobra
(`marketing/audio_suite.py`), que salieron de una muestra aprobada por el dueño.

Hace falta instalar el motor una vez, en un entorno aparte porque fija su propia
versión de torch:

    uv venv --python 3.11 .venv-voz
    uv pip install --python .venv-voz/bin/python torch==2.6.0 torchaudio==2.6.0 \\
        --index-url https://download.pytorch.org/whl/cpu
    uv pip install --python .venv-voz/bin/python "setuptools<81" chatterbox-tts
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
from pathlib import Path

AQUI = Path(__file__).resolve().parent

MUESTRA_URL = ("https://raw.githubusercontent.com/vieraschiavi/Kobra/"
               "d0359384647e9c220fb2ae144783d0f95e651883/"
               "landing/video/MVKobraAI_Copiloto_Demo.mp4")
MUESTRA_MD5 = "5038525eb092abf1ede4643fc4dbd9c8"

# Los de Kobra: algo más de expresión que una llamada y un ritmo de conversación,
# que evita tener que estirar el audio después.
EXPRESION = 0.45
CFG = 0.4
TEMPERATURA = 0.7
SEMILLA = 42
INTENTOS = 4

# Caracteres por segundo de alguien que explica conversando. Una misma voz le
# salía al modelo a 11 en una frase y a 21 en la siguiente: cada una suena bien
# sola, pero seguidas se nota que nadie habla así.
RITMO_MIN, RITMO_IDEAL, RITMO_MAX = 12.0, 15.0, 18.0
MAX_CARACTERES = 200          # una frase entera suena mejor que partida en dos
AIRE_ENTRE_TROZOS = 0.18

# Medir la señal en ventanas de 20 ms: suficiente para encontrar un silencio.
VENTANA_S = 0.02
UMBRAL_DB = -40.0
MARGEN_INICIO = 0.04
MARGEN_FIN = 0.12

# El modelo lleva cada frase al mismo pico, no al mismo volumen: entre una y otra
# había hasta 4 dB, y en un video se oye como si se alejara del micrófono.
VOLUMEN_DB = -18.0
PICO_MAX = 0.95

# Cómo se DICEN las siglas. Sólo cambia lo que oye el sintetizador: el subtítulo
# muestra el guion tal cual.
PRONUNCIACION = {
    "es": {"MV AutoML Studio": "eme ve auto eme ele estudio",
           "AutoML": "auto eme ele", "CSV": "ce ese ve", "SQL": "ese cu ele"},
    "pt": {"MV AutoML Studio": "eme vê auto eme ele estúdio",
           "AutoML": "auto eme ele", "CSV": "cê esse vê", "SQL": "esse quê ele"},
    "en": {"MV AutoML Studio": "M V Auto M L Studio",
           "AutoML": "Auto M L", "CSV": "C S V", "SQL": "S Q L"},
}

_modelo = None


def disponible() -> bool:
    """¿Está instalado el motor? No carga el modelo, que tarda."""
    return importlib.util.find_spec("chatterbox") is not None


def para_la_voz(texto: str, lang: str) -> str:
    """El texto como lo tiene que pronunciar el sintetizador.

    Reemplaza palabras enteras y las más largas primero, para que
    «MV AutoML Studio» gane antes que «AutoML» suelto.
    """
    tabla = PRONUNCIACION.get(lang, {})
    for escrito in sorted(tabla, key=len, reverse=True):
        texto = re.sub(rf"(?<!\w){re.escape(escrito)}(?!\w)", tabla[escrito], texto)
    return texto


def partir(texto: str, tope: int = MAX_CARACTERES) -> list[str]:
    """Trozos de a lo sumo `tope` caracteres, cortando entre oraciones.

    Con entradas largas el modelo pierde la entonación y a veces se traba.
    """
    trozos, actual = [], ""
    for oracion in re.split(r"(?<=[.!?…])\s+", texto.strip()):
        if actual and len(actual) + 1 + len(oracion) > tope:
            trozos.append(actual)
            actual = oracion
        else:
            actual = f"{actual} {oracion}".strip()
    return [*trozos, actual] if actual else trozos


def toma_creible(segundos: float, texto: str) -> bool:
    """¿La duración corresponde al texto que se pidió?

    El modelo a veces repite sílabas (dura de más) o corta antes de terminar
    (dura de menos). Hablando se dicen unos 14 caracteres por segundo.
    """
    esperado = len(texto) / 14.0
    if len(texto) >= 40 and segundos < esperado * 0.6:
        return False
    return segundos <= esperado * 2.0 + 1.5


def mejor_toma(texto: str, grabar, sr: int):
    """La primera toma con buen ritmo; si no hay, la que más se le acerque.

    `grabar(intento)` devuelve el audio de cada intento: el modelo es azaroso y
    la misma frase sale distinta con otra semilla.
    """
    tomas = []
    for intento in range(INTENTOS):
        audio = grabar(intento)
        segundos = len(audio) / sr
        if not segundos or not toma_creible(segundos, texto):
            continue
        ritmo = len(texto) / segundos
        if RITMO_MIN <= ritmo <= RITMO_MAX:
            return audio
        tomas.append((abs(ritmo - RITMO_IDEAL), intento, audio))
    if not tomas:
        raise RuntimeError(f"ninguna de {INTENTOS} tomas salió bien: {texto[:60]}…")
    return min(tomas, key=lambda t: t[:2])[2]


def _con_sonido(audio, sr: int):
    import numpy as np

    paso = max(1, int(sr * VENTANA_S))
    n = len(audio) // paso
    rms = np.sqrt((audio[: n * paso].reshape(n, paso) ** 2).mean(axis=1))
    return 20 * np.log10(rms + 1e-9) > UMBRAL_DB, paso


def sacar_murmullo(audio, sr: int, hueco_s: float = 0.35, cola_max_s: float = 0.9):
    """Corta el sonido suelto que el modelo a veces agrega al terminar.

    El patrón es siempre el mismo: la frase termina, hay un hueco, y viene un
    sonido corto. Una frase de verdad no deja su última palabra tan lejos.
    """
    import numpy as np

    sonido, paso = _con_sonido(audio, sr)
    indices = np.flatnonzero(sonido)
    if not len(indices):
        return audio
    fin = inicio = int(indices[-1]) + 1
    while inicio > 0 and sonido[inicio - 1]:
        inicio -= 1
    hueco = inicio
    while hueco > 0 and not sonido[hueco - 1]:
        hueco -= 1
    es_cola = (fin - inicio) * VENTANA_S < cola_max_s
    es_hueco = hueco > 0 and (inicio - hueco) * VENTANA_S >= hueco_s
    return audio[: hueco * paso] if es_cola and es_hueco else audio


def sacar_silencios(audio, sr: int):
    """Deja la frase sin aire de más en las puntas.

    El silencio entre frases lo decide `cronometrar.py`. El que trae el modelo se
    suma a ése y es lo que se escucha como demora.
    """
    import numpy as np

    sonido, paso = _con_sonido(audio, sr)
    indices = np.flatnonzero(sonido)
    if not len(indices):
        return audio
    desde = max(0, int(indices[0]) * paso - int(sr * MARGEN_INICIO))
    hasta = min(len(audio), (int(indices[-1]) + 1) * paso + int(sr * MARGEN_FIN))
    return audio[desde:hasta]


def nivelar(audio, sr: int):
    """Todas las frases al mismo volumen, medido sólo donde hay voz."""
    import numpy as np

    sonido, paso = _con_sonido(audio, sr)
    if not sonido.any():
        return audio
    voz = audio[: len(sonido) * paso].reshape(-1, paso)[sonido]
    ganancia = 10 ** (VOLUMEN_DB / 20) / np.sqrt((voz ** 2).mean())
    return audio * min(ganancia, PICO_MAX / np.abs(audio).max())


def muestra(ffmpeg: str) -> Path:
    """La muestra de voz en WAV, bajada del repositorio de Kobra la primera vez."""
    carpeta = AQUI / ".voces"
    carpeta.mkdir(exist_ok=True)
    wav = carpeta / f"kobra-{MUESTRA_MD5[:8]}.wav"
    if wav.exists():
        return wav
    import requests

    r = requests.get(MUESTRA_URL, timeout=120)
    r.raise_for_status()
    if hashlib.md5(r.content, usedforsecurity=False).hexdigest() != MUESTRA_MD5:
        raise RuntimeError("la muestra de voz bajada no es la esperada")
    mp4 = wav.with_suffix(".mp4")
    mp4.write_bytes(r.content)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(mp4),
                    "-vn", "-ac", "1", "-ar", "24000", str(wav)], check=True)
    mp4.unlink()
    return wav


def _motor(ffmpeg: str):
    """El modelo con la voz ya puesta. Se prepara una vez: cargarlo y analizar
    la muestra lleva más que decir una frase corta."""
    global _modelo
    if _modelo is None:
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        _modelo = ChatterboxMultilingualTTS.from_pretrained(device="cpu")
        _modelo.prepare_conditionals(str(muestra(ffmpeg)), exaggeration=EXPRESION)
    return _modelo


def _grabar(motor, texto: str, lang: str, semilla: int):
    """Un trozo dicho una vez, sin murmullo ni aire en las puntas."""
    import torch

    torch.manual_seed(semilla)
    onda = motor.generate(texto, language_id=lang, exaggeration=EXPRESION,
                          cfg_weight=CFG, temperature=TEMPERATURA)
    audio = onda.squeeze(0).cpu().numpy()
    return sacar_silencios(sacar_murmullo(audio, motor.sr), motor.sr)


def hablar(texto: str, destino: Path, lang: str, ffmpeg: str,
           semilla: int = SEMILLA) -> None:
    """Escribe en `destino` (mp3) la frase dicha con la voz de Kobra."""
    import numpy as np
    import soundfile as sf

    motor = _motor(ffmpeg)
    sr = motor.sr
    aire = np.zeros(int(sr * AIRE_ENTRE_TROZOS), dtype="float32")
    partes = []
    for trozo in partir(para_la_voz(texto, lang)):
        audio = mejor_toma(
            trozo, lambda n, t=trozo: _grabar(motor, t, lang, semilla + n), sr)
        partes += [audio, aire]
    wav = destino.with_suffix(".wav")
    sf.write(wav, nivelar(np.concatenate(partes[:-1]), sr), sr)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(wav),
                    "-codec:a", "libmp3lame", "-b:a", "128k", str(destino)], check=True)
    wav.unlink()
