/**
 * Proyecciones: cuánto va a pasar, y cuánto creerle.
 *
 * Dos lecturas de la misma pregunta. «Mensual completa» es el tablero: elige el
 * modelo, lo prueba en meses que no vio y explica por qué. «Rápida» es la de
 * siempre, para días, semanas o trimestres. Acá sólo se elige cuál se ve.
 */
import { t } from '../i18n.js';
import { el, clear } from '../ui.js';
import { refrescar } from './pronostico/completa.js';
import { montar as montarRapida } from './pronostico/rapida.js';
import { globo, segmento } from './pronostico/comun.js';

let modo = 'completa';

export default {
  mount(host, { go }) { this.go = go; this.host = host; },

  async refresh() {
    const cuerpo = el('div', { class: 'pron' });
    const bajada = el('p', { class: 'page-lead' });
    const pintar = async () => {
      globo.ocultar();
      bajada.textContent = modo === 'rapida' ? t('proy.lead') : t('pron.lead');
      clear(cuerpo);
      if (modo === 'rapida') await montarRapida(cuerpo);
      else await refrescar(cuerpo, { go: this.go });
    };
    clear(this.host).append(
      el('div', { class: 'page-head pron-cabecera' },
        el('div', {}, el('h1', { text: t('proy.title') }), bajada),
        segmento([['completa', t('pron.modo_completa')], ['rapida', t('pron.modo_rapida')]], modo, (m) => { modo = m; pintar(); }, t('pron.modo'))),
      cuerpo);
    await pintar();
  },
};
