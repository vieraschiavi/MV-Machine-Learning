"""Sintetiza la narración de los videos y la monta sobre el video mudo.

La voz es **la de los videos de MV Kobra AI** (ver `voz_kobra.py`): rioplatense,
la misma en los tres idiomas, sintetizada en la propia máquina y sin clave.

Hay otras tres, que sólo se usan si se piden con `MV_VOZ`:

* `edge` — `es-UY-MateoNeural`, `en-US-GuyNeural` y `pt-BR-AntonioNeural`, las de
  los videos de MV Cliente IA. Gratis, por WebSocket, sale por el proxy si lo hay.
* `piper` — local y offline, la de los videos de MV Agéndate IA.
* `elevenlabs` — con `ELEVENLABS_API_KEY` y `ELEVENLABS_VOICE_ID`. Se paga por
  carácter.

Si la voz pedida falla, el proceso se corta. Antes pasaba solo al motor siguiente,
y un video podía quedar narrado por dos personas distintas sin que nada avisara.

El guion sale de `guiones.js`, que es también lo que muestra la web: no hay
forma de que el audio diga una cosa y la página otra. De paso se escriben los
subtítulos, con la duración real de cada frase ya medida.

Uso:
    python web/video/generar_voz.py              # todos los idiomas
    python web/video/generar_voz.py es           # sólo uno
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

import generar_subtitulos
import voz_kobra

AQUI = Path(__file__).resolve().parent
IDIOMAS = ("es", "en", "pt")
VIDEOS = ("recorrido", "tablero", "proyeccion")

# edge-tts: las voces de los videos de MV Cliente IA (es-UY = rioplatense)
EDGE = {
    "es": "es-UY-MateoNeural",
    "en": "en-US-GuyNeural",
    "pt": "pt-BR-AntonioNeural",
}
# Piper local: las voces de MV Agéndate IA y Project Management MV
PIPER = {
    "es": "es_AR-daniela-high",
    "en": "en_US-amy-medium",
    "pt": "pt_BR-faber-medium",
}
PIPER_URL = ("https://huggingface.co/rhasspy/piper-voices/resolve/main/"
             "{lang}/{lang}_{pais}/{nombre}/{calidad}/{voz}.onnx")


def ffmpeg() -> str:
    """El ffmpeg del sistema, o el que trae imageio-ffmpeg."""
    for cmd in ("ffmpeg", "/usr/bin/ffmpeg"):
        if subprocess.run(["which", cmd], capture_output=True).returncode == 0:
            return cmd
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def leer_guiones() -> dict:
    """`window.NARRACION = {...};` → dict. Misma fuente que lee la web."""
    js = (AQUI / "guiones.js").read_text(encoding="utf-8")
    m = re.search(r"^window\.NARRACION\s*=\s*(\{.*?^\});", js, re.S | re.M)
    if not m:
        raise SystemExit("No encontré window.NARRACION en guiones.js")
    return json.loads(m.group(1))


# ── motores ──────────────────────────────────────────────────────────────────
def voz_elevenlabs(texto: str, destino: Path, api_key: str, voice_id: str) -> bool:
    import httpx

    r = httpx.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        headers={"xi-api-key": api_key, "accept": "audio/mpeg"},
        json={"text": texto, "model_id": "eleven_multilingual_v2",
              "voice_settings": {"stability": 0.45, "similarity_boost": 0.8}},
        timeout=90)
    if r.status_code != 200:
        print(f"  ElevenLabs respondió {r.status_code}: {r.text[:120]}")
        return False
    destino.write_bytes(r.content)
    return True


def voz_edge(texto: str, destino: Path, lang: str) -> bool:
    """La voz de los videos de MV Cliente IA. Habla por WebSocket.

    El proxy sale del entorno. Sin eso, detrás de un proxy que intercepta el
    tráfico la conexión se intenta directa, la corta el intermediario y el error
    llega como «certificado inválido» — que hace buscar el problema en los
    certificados cuando lo único que faltaba era decirle por dónde salir.
    """
    import asyncio
    import ssl

    try:
        import aiohttp
        import edge_tts
    except ImportError:
        return False

    proxy = (os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
             or os.getenv("HTTP_PROXY") or os.getenv("http_proxy") or None)

    async def hablar() -> None:
        ctx = ssl.create_default_context(cafile=os.getenv("SSL_CERT_FILE") or None)
        com = edge_tts.Communicate(texto, EDGE[lang], proxy=proxy,
                                   connector=aiohttp.TCPConnector(ssl=ctx))
        await com.save(str(destino))

    try:
        asyncio.run(hablar())
        return destino.exists() and destino.stat().st_size > 500
    except Exception as exc:
        print(f"  edge-tts no pudo ({type(exc).__name__})")
        return False


def modelo_piper(lang: str) -> Path:
    voz = PIPER[lang]
    carpeta = AQUI / ".voces"
    carpeta.mkdir(exist_ok=True)
    onnx = carpeta / f"{voz}.onnx"
    if onnx.exists():
        return onnx
    idioma, pais = voz.split("-")[0].split("_")
    url = PIPER_URL.format(lang=idioma, pais=pais, nombre=voz.split("-")[1],
                           calidad=voz.split("-")[2], voz=voz)
    print(f"  bajando la voz {voz}…")
    import httpx
    for sufijo in ("", ".json"):
        with httpx.stream("GET", url + sufijo, follow_redirects=True, timeout=300) as r:
            r.raise_for_status()
            with open(str(onnx) + sufijo, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    return onnx


def voz_piper(texto: str, destino: Path, lang: str) -> bool:
    from piper import PiperVoice

    voz = PiperVoice.load(str(modelo_piper(lang)))
    wav = destino.with_suffix(".wav")
    with wave.open(str(wav), "wb") as w:
        voz.synthesize_wav(texto, w)
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(wav),
                    "-codec:a", "libmp3lame", "-b:a", "128k", str(destino)], check=True)
    wav.unlink()
    return True


def hablar_kobra(texto: str, destino: Path, lang: str) -> bool:
    if not voz_kobra.disponible():
        raise SystemExit("falta instalar la voz de Kobra: los pasos están en "
                         "web/video/voz_kobra.py (o elegí otra con MV_VOZ)")
    voz_kobra.hablar(texto, destino, lang, ffmpeg())
    return True


def hablar_elevenlabs(texto: str, destino: Path, lang: str) -> bool:
    key = os.getenv("ELEVENLABS_API_KEY", "")
    voice = (os.getenv("ELEVENLABS_VOICE_ID", "")
             or os.getenv("ELEVENLABS_VOICE_ID_GESTOR", ""))
    if not key or not voice:
        raise SystemExit("faltan ELEVENLABS_API_KEY y ELEVENLABS_VOICE_ID")
    return voz_elevenlabs(texto, destino, key, voice)


MOTORES = {"kobra": hablar_kobra, "edge": voz_edge, "piper": voz_piper,
           "elevenlabs": hablar_elevenlabs}


def motor_elegido() -> str:
    """La voz que narra todo: la de Kobra, salvo que se pida otra."""
    motor = os.getenv("MV_VOZ", "").strip().lower() or "kobra"
    if motor not in MOTORES:
        raise SystemExit(f"MV_VOZ={motor}: tiene que ser una de {', '.join(MOTORES)}")
    return motor


def clip(nombre: str, lang: str, i: int, texto: str) -> Path:
    """El mp3 de un tramo, sintetizado si hace falta.

    Al lado del audio quedan la voz y el texto que lo generaron. Sin el texto,
    cambiar una frase del guion dejaba el audio viejo en su lugar —el nombre del
    archivo sólo depende del número de tramo— y el video seguía diciendo lo de
    antes. Sin la voz, cambiar de voz no cambiaba nada de lo ya sintetizado.
    """
    carpeta = AQUI / ".audio"
    carpeta.mkdir(exist_ok=True)
    mp3 = carpeta / f"{nombre}-{lang}-{i:02d}.mp3"
    marca = mp3.with_suffix(".txt")
    motor = motor_elegido()
    firma = f"{motor}\n{texto}"
    if mp3.exists() and marca.exists() and marca.read_text(encoding="utf-8") == firma:
        return mp3
    if not MOTORES[motor](texto, mp3, lang):
        raise SystemExit(f"la voz «{motor}» no pudo decir: {texto[:60]}…")
    marca.write_text(firma, encoding="utf-8")
    return mp3


def duracion(archivo: Path) -> float:
    """Segundos del archivo. Se lee del propio ffmpeg: ffprobe puede no estar
    (el binario que trae imageio-ffmpeg viene solo)."""
    out = subprocess.run([ffmpeg(), "-i", str(archivo)],
                         capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d\.\d+)", out.stderr)
    if not m:
        return 0.0
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


# ── montaje ──────────────────────────────────────────────────────────────────
def montar(video: Path, tramos: list[tuple[float, Path]], salida: Path,
           largo: float) -> None:
    """Pone cada tramo en su segundo y mezcla la pista sobre el video.

    El video no se recodifica (`-c:v copy`): sólo se le agrega la pista de
    audio, así no se pierde calidad ni se tarda de más.
    """
    entradas, filtros, etiquetas = ["-i", str(video)], [], []
    for i, (t, mp3) in enumerate(tramos):
        entradas += ["-i", str(mp3)]
        filtros.append(f"[{i + 1}:a]adelay={int(t * 1000)}|{int(t * 1000)}[a{i}]")
        etiquetas.append(f"[a{i}]")
    # El silencio de relleno lleva duración exacta. Sin relleno, la imagen se
    # corta en cuanto se acaba la última frase y se pierde el final del
    # recorrido; con `apad` a secas el silencio es infinito y, como el video no
    # se recodifica, ni «-shortest» lo detiene: ffmpeg se queda dando vueltas.
    filtros.append(f"{''.join(etiquetas)}amix=inputs={len(tramos)}:"
                   f"dropout_transition=0:normalize=0,"
                   f"apad=whole_dur={largo:.3f}[out]")
    cmd = [ffmpeg(), "-y", "-loglevel", "error", *entradas,
           "-filter_complex", ";".join(filtros), "-map", "0:v", "-map", "[out]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-t", f"{largo:.3f}",
           str(salida)]
    subprocess.run(cmd, check=True)


def main(idiomas: tuple[str, ...]) -> None:
    guiones = leer_guiones()
    print("voz:", motor_elegido())

    for nombre in VIDEOS:
        for lang in idiomas:
            mudo = AQUI / f"{nombre}-{lang}.mp4"
            if not mudo.exists():
                print(f"· falta {mudo.name}, se saltea")
                continue
            print(f"· {nombre} [{lang}]")
            tramos = [(tramo["t"], clip(nombre, lang, i, tramo["text"]))
                      for i, tramo in enumerate(guiones[nombre][lang])]
            largo = duracion(mudo)
            # Los subtítulos se escriben acá porque acá se sabe cuánto dura
            # realmente cada frase: mirando sólo el guion habría que suponerlo.
            generar_subtitulos.escribir(
                nombre, lang, guiones[nombre][lang],
                [duracion(mp3) for _, mp3 in tramos], largo)
            ultimo = tramos[-1][0] + duracion(tramos[-1][1])
            if ultimo > largo + 1.5:
                print(f"  aviso: la narración termina en {ultimo:.1f} s y el video "
                      f"dura {largo:.1f} s — se corta al final del video")
            montar(mudo, tramos, AQUI / f"{nombre}-{lang}.con-voz.mp4", largo)
            (AQUI / f"{nombre}-{lang}.con-voz.mp4").replace(mudo)
            # el webm se rearma desde el mp4 ya narrado
            subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(mudo),
                            "-c:v", "libvpx-vp9", "-crf", "34", "-b:v", "0",
                            "-c:a", "libopus", "-b:a", "96k",
                            str(AQUI / f"{nombre}-{lang}.webm")], check=True)
            print(f"  listo: {mudo.name} ({mudo.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    pedidos = tuple(a for a in sys.argv[1:] if a in IDIOMAS) or IDIOMAS
    main(pedidos)
