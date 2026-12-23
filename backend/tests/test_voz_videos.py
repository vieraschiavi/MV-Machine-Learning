"""La voz de los videos: que sea una sola, la de Kobra, y que diga el guion.

No sintetiza nada: el modelo pesa gigas y tarda. Prueba lo que rodea a la
síntesis, que es donde un error pasa callado: un audio viejo que queda en su
lugar, otra voz que se cuela, un silencio de más.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

VIDEO = Path(__file__).resolve().parents[2] / "web" / "video"
sys.path.insert(0, str(VIDEO))

import generar_voz  # noqa: E402
import voz_kobra  # noqa: E402

SR = 24000


def _tono(segundos: float) -> np.ndarray:
    return 0.3 * np.sin(2 * np.pi * 200 * np.arange(int(SR * segundos)) / SR)


def _silencio(segundos: float) -> np.ndarray:
    return np.zeros(int(SR * segundos))


@pytest.fixture
def estudio(tmp_path, monkeypatch):
    """Un generador con carpeta propia y una voz falsa que anota lo que dice."""
    dichas: list[tuple[str, str]] = []

    def voz(nombre):
        def hablar(texto, destino, lang):
            dichas.append((nombre, texto))
            destino.write_bytes(nombre.encode())
            return True
        return hablar

    monkeypatch.setattr(generar_voz, "AQUI", tmp_path)
    monkeypatch.setattr(generar_voz, "MOTORES", {"kobra": voz("kobra"), "edge": voz("edge")})
    monkeypatch.delenv("MV_VOZ", raising=False)
    return dichas


# ── qué voz habla ───────────────────────────────────────────────────────────
def test_la_voz_por_defecto_es_la_de_kobra(monkeypatch):
    monkeypatch.delenv("MV_VOZ", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "clave-de-mentira-larga")
    assert generar_voz.motor_elegido() == "kobra"


def test_una_voz_que_no_existe_se_rechaza(monkeypatch):
    monkeypatch.setenv("MV_VOZ", "robot")
    with pytest.raises(SystemExit, match="robot"):
        generar_voz.motor_elegido()


def test_sin_el_motor_instalado_avisa_en_vez_de_usar_otra_voz(tmp_path, monkeypatch):
    monkeypatch.setattr(voz_kobra, "disponible", lambda: False)
    with pytest.raises(SystemExit, match="voz_kobra.py"):
        generar_voz.hablar_kobra("Hola.", tmp_path / "a.mp3", "es")


def test_si_la_voz_falla_se_corta(estudio, monkeypatch):
    monkeypatch.setitem(generar_voz.MOTORES, "kobra", lambda *a: False)
    with pytest.raises(SystemExit, match="kobra"):
        generar_voz.clip("recorrido", "es", 0, "Hola.")
    assert estudio == []


# ── el audio guardado ───────────────────────────────────────────────────────
def test_la_misma_frase_no_se_sintetiza_dos_veces(estudio):
    generar_voz.clip("recorrido", "es", 0, "Hola.")
    generar_voz.clip("recorrido", "es", 0, "Hola.")
    assert estudio == [("kobra", "Hola.")]


def test_cambiar_el_texto_o_la_voz_obliga_a_decirla_de_nuevo(estudio, monkeypatch):
    generar_voz.clip("recorrido", "es", 0, "Hola.")
    generar_voz.clip("recorrido", "es", 0, "Chau.")
    monkeypatch.setenv("MV_VOZ", "edge")
    mp3 = generar_voz.clip("recorrido", "es", 0, "Chau.")
    assert estudio == [("kobra", "Hola."), ("kobra", "Chau."), ("edge", "Chau.")]
    assert mp3.read_bytes() == b"edge"


# ── cómo se dice ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("lang", ["es", "en", "pt"])
def test_ninguna_sigla_del_guion_queda_sin_deletrear(lang):
    guiones = generar_voz.leer_guiones()
    for video in guiones.values():
        for paso in video[lang]:
            dicho = voz_kobra.para_la_voz(paso["text"], lang)
            for sigla in ("AutoML", "CSV", "SQL"):
                assert sigla not in dicho, dicho


def test_la_pronunciacion_no_toca_palabras_que_contienen_la_sigla():
    assert voz_kobra.para_la_voz("Un CSV, no CSVX.", "es") == "Un ce ese ve, no CSVX."


def test_partir_corta_entre_oraciones_y_no_pierde_texto():
    texto = "Una frase corta. Otra frase corta. Y una más."
    trozos = voz_kobra.partir(texto, tope=35)
    assert trozos == ["Una frase corta. Otra frase corta.", "Y una más."]
    assert voz_kobra.partir("") == []


def test_una_toma_elegida_vale_solo_para_su_frase(tmp_path, monkeypatch):
    (tmp_path / "tomas.json").write_text('{"es": {"Hola.": 7}}', encoding="utf-8")
    monkeypatch.setattr(voz_kobra, "AQUI", tmp_path)
    assert voz_kobra.semilla_de("Hola.", "es") == 7
    assert voz_kobra.semilla_de("Hola.", "pt") == voz_kobra.SEMILLA
    assert voz_kobra.semilla_de("Chau.", "es") == voz_kobra.SEMILLA


def test_las_tomas_elegidas_son_de_frases_que_siguen_en_el_guion():
    elegidas = json.loads((VIDEO / "tomas.json").read_text(encoding="utf-8"))
    guiones = generar_voz.leer_guiones()
    for lang, frases in elegidas.items():
        vigentes = {paso["text"] for video in guiones.values() for paso in video[lang]}
        assert set(frases) <= vigentes, f"sobran tomas en {lang}: {set(frases) - vigentes}"


# ── ritmo ───────────────────────────────────────────────────────────────────
def test_una_frase_con_ritmo_normal_no_se_toca():
    assert voz_kobra.tempo_para(4.0, "a" * 60, "en") == 1.0


def test_una_frase_apurada_se_estira_hasta_el_tope_de_su_idioma():
    assert voz_kobra.tempo_para(3.0, "a" * 60, "en") == pytest.approx(17 / 20)
    assert voz_kobra.tempo_para(3.0, "a" * 60, "pt") == pytest.approx(18 / 20)
    assert voz_kobra.tempo_para(3.0, "a" * 60, "es") == 1.0


def test_nunca_se_estira_tanto_que_se_note():
    assert voz_kobra.tempo_para(1.0, "a" * 60, "en") == voz_kobra.TEMPO_MIN


@pytest.mark.parametrize("ajuste", [voz_kobra.CFG, voz_kobra.RITMO_TOPE])
def test_los_ajustes_por_idioma_cubren_los_del_guion(ajuste):
    idiomas = {lang for video in generar_voz.leer_guiones().values() for lang in video}
    assert set(ajuste) == idiomas


# ── tomas rotas y silencios ─────────────────────────────────────────────────
@pytest.mark.parametrize("segundos, sirve", [(4.0, True), (1.0, False), (20.0, False)])
def test_toma_creible(segundos, sirve):
    texto = "Cada indicador compara contra el mes anterior y el año."
    assert voz_kobra.toma_creible(segundos, texto) is sirve


FRASE = "Cada indicador compara contra el mes anterior y contra el año."


def _tomas(*segundos):
    """Un ensayo que en cada intento dura distinto, y la lista de lo que se grabó."""
    grabadas = []

    def ensayar(intento):
        return segundos[intento], lambda: grabadas.append(intento) or segundos[intento]
    return ensayar, grabadas


def test_se_graba_solo_la_primera_toma_con_ritmo_de_conversacion():
    ensayar, grabadas = _tomas(2.9, 4.0, 4.2, 4.2)       # la primera sale apurada
    assert voz_kobra.mejor_toma(FRASE, ensayar) == 4.0
    assert grabadas == [1]


def test_si_ninguna_tiene_buen_ritmo_graba_la_mas_cercana():
    ensayar, grabadas = _tomas(7.5, 6.0, 2.8, 9.0)
    assert voz_kobra.mejor_toma(FRASE, ensayar) == 6.0
    assert grabadas == [1]


def test_si_todas_salen_rotas_avisa():
    ensayar, grabadas = _tomas(0.0, 0.5, 30.0, 0.8)
    with pytest.raises(RuntimeError, match="ninguna"):
        voz_kobra.mejor_toma(FRASE, ensayar)
    assert grabadas == []


def test_se_saca_el_aire_de_las_puntas_y_no_el_del_medio():
    audio = np.concatenate([_silencio(0.8), _tono(1), _silencio(0.3), _tono(1), _silencio(1.2)])
    limpio = voz_kobra.sacar_silencios(audio, SR)
    esperado = 2.3 + voz_kobra.MARGEN_INICIO + voz_kobra.MARGEN_FIN
    assert len(limpio) / SR == pytest.approx(esperado, abs=0.05)


@pytest.mark.parametrize("inventado", [0.3, 1.7])
def test_se_corta_lo_que_el_modelo_inventa_despues_de_terminar(inventado):
    audio = np.concatenate([_tono(2), _silencio(0.3), _tono(inventado)])
    assert len(voz_kobra.cortar_al_terminar(audio, SR, 1.8)) / SR == pytest.approx(2.0, abs=0.03)


def test_no_se_corta_una_palabra_que_viene_despues_de_una_pausa():
    audio = np.concatenate([_tono(2), _silencio(0.45), _tono(0.6)])
    assert len(voz_kobra.cortar_al_terminar(audio, SR, 2.9)) / SR == pytest.approx(3.05, abs=0.03)


def test_una_pausa_larga_se_acorta_y_una_normal_queda_igual():
    larga = np.concatenate([_tono(1), _silencio(0.9), _tono(1)])
    assert len(voz_kobra.acortar_pausas(larga, SR)) / SR == pytest.approx(2.5, abs=0.03)
    normal = np.concatenate([_tono(1), _silencio(0.3), _tono(1)])
    assert len(voz_kobra.acortar_pausas(normal, SR)) == len(normal)


def test_todas_las_frases_quedan_al_mismo_volumen_y_sin_saturar():
    fuerte = np.concatenate([_tono(1), _silencio(0.5)])
    volumenes = [np.abs(voz_kobra.nivelar(fuerte * g, SR)).max() for g in (0.2, 1.0, 2.5)]
    assert volumenes == pytest.approx([volumenes[0]] * 3)
    chasquido = np.concatenate([_tono(1) * 0.1, [1.0]])
    assert np.abs(voz_kobra.nivelar(chasquido, SR)).max() <= voz_kobra.PICO_MAX + 1e-9


def test_un_audio_mudo_no_rompe_nada():
    mudo = _silencio(1)
    assert np.array_equal(voz_kobra.nivelar(mudo, SR), mudo)
    assert len(voz_kobra.sacar_silencios(mudo, SR)) == len(mudo)
