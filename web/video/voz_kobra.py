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
    uv pip install --python .venv-voz/bin/python "setuptools<81" chatterbox-tts==0.1.7
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
from pathlib import Path

AQUI = Path(__file__).resolve().parent

MUESTRA_URL = ("https://raw.githubusercontent.com/vieraschiavi/Kobra/"
               "d0359384647e9c220fb2ae144783d0f95e651883/"
               "landing/video/MVKobraAI_Copiloto_Demo.mp4")
MUESTRA_MD5 = "5038525eb092abf1ede4643fc4dbd9c8"

# Los de Kobra: algo más de expresión que una llamada y un ritmo de conversación.
# La muestra habla castellano: en los otros idiomas, con menos `cfg` arrastra
# menos el acento y no se apura tanto.
EXPRESION = 0.45
CFG = {"es": 0.4, "en": 0.2, "pt": 0.2}
TEMPERATURA = 0.7
SEMILLA = 42
INTENTOS = 4

# Caracteres por segundo de alguien que explica conversando. Una misma voz le
# salía al modelo a 11 en una frase y a 21 en la siguiente: cada una suena bien
# sola, pero seguidas se nota que nadie habla así.
RITMO_MIN, RITMO_IDEAL, RITMO_MAX = 12.0, 15.0, 18.0
# Aun así, en inglés la misma voz llega a decir 26 por segundo, que no se sigue.
# Lo que pase del tope se estira sin cambiar el tono, hasta donde no se nota.
RITMO_TOPE = {"es": 20.0, "en": 17.0, "pt": 18.0}
TEMPO_MIN = 0.8
MAX_CARACTERES = 200          # una frase entera suena mejor que partida en dos
AIRE_ENTRE_TROZOS = 0.18

# El modelo arma la voz de a fragmentos de 40 ms.
FRAGMENTOS_POR_SEGUNDO = 25
APAGADO = 0.15                # lo que suele tardar en apagarse la última palabra
APAGADO_MAX = 0.4             # y lo que tarda como mucho
PAUSA_MAX = 0.5               # la pausa más larga adentro de una frase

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
           "AutoML": "Auto M L", "CSV": "see ess vee", "SQL": "sequel"},
}

_modelo = None


def semilla_de(texto: str, lang: str) -> int:
    """La toma elegida para esta frase, o la de siempre.

    A veces una palabra sale mal dicha («gatos» por «datos») aunque el ritmo sea
    bueno. Para ésas se prueba con otra semilla y se anota en `tomas.json`, con el
    texto como clave: si la frase cambia, la elección deja de valer sola.
    """
    elegidas = json.loads((AQUI / "tomas.json").read_text(encoding="utf-8"))
    return elegidas.get(lang, {}).get(texto, SEMILLA)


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
    (dura de menos). Hablando se dicen unos 14 caracteres por segundo, y al doble
    todavía se entiende: eso es apuro, que se corrige después, no un corte.
    """
    esperado = len(texto) / 14.0
    if len(texto) >= 40 and segundos < esperado * 0.5:
        return False
    return segundos <= esperado * 2.0 + 1.5


def mejor_toma(texto: str, ensayar):
    """La primera toma con buen ritmo; si no hay, la que más se le acerque.

    `ensayar(intento)` devuelve cuánto va a durar y una función que la graba. El
    modelo es azaroso y la misma frase sale distinta con otra semilla, pero lo
    caro es grabar: se graba sólo la elegida.
    """
    tomas = []
    for intento in range(INTENTOS):
        segundos, grabar = ensayar(intento)
        if segundos <= 0 or not toma_creible(segundos, texto):
            continue
        ritmo = len(texto) / segundos
        if RITMO_MIN <= ritmo <= RITMO_MAX:
            return grabar()
        tomas.append((abs(ritmo - RITMO_IDEAL), intento, grabar))
    if not tomas:
        raise RuntimeError(f"ninguna de {INTENTOS} tomas salió bien: {texto[:60]}…")
    return min(tomas, key=lambda t: t[:2])[2]()


def _con_sonido(audio, sr: int):
    import numpy as np

    paso = max(1, int(sr * VENTANA_S))
    n = len(audio) // paso
    rms = np.sqrt((audio[: n * paso].reshape(n, paso) ** 2).mean(axis=1))
    return 20 * np.log10(rms + 1e-9) > UMBRAL_DB, paso


def cortar_al_terminar(audio, sr: int, fin: float):
    """Deja la frase hasta donde termina de sonar su última palabra.

    Cuando ya dijo todo, el modelo a veces sigue: medio segundo de murmullo o casi
    dos de sílabas inventadas. `fin` es el segundo en que llegó al final del texto;
    la palabra se apaga un instante después, en el primer silencio.
    """
    sonido, paso = _con_sonido(audio, sr)
    desde = int(fin / VENTANA_S)
    hasta = min(len(sonido), desde + int(APAGADO_MAX / VENTANA_S))
    while desde < hasta and sonido[desde]:
        desde += 1
    return audio[: desde * paso]


def acortar_pausas(audio, sr: int):
    """Ninguna pausa dentro de una frase dura más que `PAUSA_MAX`."""
    import numpy as np

    sonido, paso = _con_sonido(audio, sr)
    tope, seguidas = int(PAUSA_MAX / VENTANA_S), 0
    quedan = []
    for i, suena in enumerate(sonido):
        seguidas = 0 if suena else seguidas + 1
        if seguidas <= tope:
            quedan.append(audio[i * paso: (i + 1) * paso])
    return np.concatenate([*quedan, audio[len(sonido) * paso:]])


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


def tempo_para(segundos: float, texto: str, lang: str) -> float:
    """Por cuánto hay que multiplicar la velocidad para que se pueda seguir."""
    ritmo = len(texto) / segundos
    return min(1.0, max(TEMPO_MIN, RITMO_TOPE[lang] / ritmo))


def _motor(ffmpeg: str):
    """El modelo con la voz ya puesta. Se prepara una vez: cargarlo y analizar
    la muestra lleva más que decir una frase corta."""
    global _modelo
    if _modelo is None:
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        _modelo = ChatterboxMultilingualTTS.from_pretrained(device="cpu")
        _modelo.prepare_conditionals(str(muestra(ffmpeg)), exaggeration=EXPRESION)
    return _modelo


def _ensayar(motor, texto: str, lang: str, semilla: int):
    """Decide cómo se dice la frase, sin generar el sonido todavía.

    Es `generate()` de Chatterbox partido en sus dos mitades: la primera elige los
    fragmentos de voz —y con eso ya se sabe cuánto dura—, la segunda los hace
    sonar, y es la que más tarda.
    """
    import torch
    from chatterbox.mtl_tts import drop_invalid_tokens, punc_norm

    hp = motor.t3.hp
    letras = motor.tokenizer.text_to_tokens(punc_norm(texto), language_id=lang)
    letras = torch.nn.functional.pad(letras, (1, 0), value=hp.start_text_token)
    letras = torch.nn.functional.pad(letras, (0, 1), value=hp.stop_text_token)
    torch.manual_seed(semilla)
    with torch.inference_mode():
        voz = motor.t3.inference(
            t3_cond=motor.conds.t3, text_tokens=torch.cat([letras, letras]),
            max_new_tokens=1000, temperature=TEMPERATURA, cfg_weight=CFG[lang],
            repetition_penalty=2.0, min_p=0.05, top_p=1.0)
    lectura = motor.t3.patched_model.alignment_stream_analyzer
    if not lectura.complete:                     # se cortó antes de decir todo
        return 0.0, None
    fin = lectura.completed_at / FRAGMENTOS_POR_SEGUNDO
    sobra = lectura.completed_at + round((APAGADO_MAX + 0.2) * FRAGMENTOS_POR_SEGUNDO)
    voz = drop_invalid_tokens(voz[0][:sobra])

    def grabar():
        torch.manual_seed(semilla)
        with torch.inference_mode():
            onda, _ = motor.s3gen.inference(speech_tokens=voz, ref_dict=motor.conds.gen)
        audio = motor.watermarker.apply_watermark(
            onda.squeeze(0).cpu().numpy(), sample_rate=motor.sr)
        frase = sacar_silencios(cortar_al_terminar(audio, motor.sr, fin), motor.sr)
        return acortar_pausas(frase, motor.sr)

    return fin + APAGADO, grabar


def hablar(texto: str, destino: Path, lang: str, ffmpeg: str) -> None:
    """Escribe en `destino` (mp3) la frase dicha con la voz de Kobra."""
    import numpy as np
    import soundfile as sf

    motor = _motor(ffmpeg)
    sr = motor.sr
    semilla = semilla_de(texto, lang)
    aire = np.zeros(int(sr * AIRE_ENTRE_TROZOS), dtype="float32")
    dicho = para_la_voz(texto, lang)
    partes = []
    for trozo in partir(dicho):
        audio = mejor_toma(
            trozo, lambda n, t=trozo: _ensayar(motor, t, lang, semilla + n))
        partes += [audio, aire]
    frase = nivelar(np.concatenate(partes[:-1]), sr)
    tempo = tempo_para(len(frase) / sr, dicho, lang)
    wav = destino.with_suffix(".wav")
    sf.write(wav, frase, sr)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(wav),
                    "-filter:a", f"atempo={tempo:.3f}",
                    "-codec:a", "libmp3lame", "-b:a", "128k", str(destino)], check=True)
    wav.unlink()
