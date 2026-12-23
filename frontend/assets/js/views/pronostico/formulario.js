/**
 * El formulario del pronóstico mensual. Llega con lo sugerido por el servidor ya
 * puesto: apretar el botón alcanza. No calcula nada; arma la configuración.
 */
import { lang, t } from '../../i18n.js';
import { el, clear, icon } from '../../ui.js';
import { agregacionAl } from './cuentas.js';
import { traducir } from '../../idioma_motor.js';
import { con, esMes, mes, mesLargo, nMeses, queSeProyecta, segmento, sumarMeses } from './comun.js';

const PROFUNDIDADES = ['rapida', 'normal', 'profunda'];
const CHIPS_A_LA_VISTA = 14;

export const campo = (etiqueta, control, ayuda = null) => el('div', { class: 'field' },
  el('label', { text: etiqueta }), control, ayuda ? el('div', { class: 'hint', text: ayuda }) : null);

/** Lista desplegable; `opciones` son [valor, texto] o [valor, texto, grupo]. */
export function lista(opciones, valor, alCambiar, etiqueta = '') {
  const s = el('select', { 'aria-label': etiqueta });
  const grupos = new Map();
  opciones.forEach(([v, texto, grupo]) => {
    const o = el('option', { value: v, text: texto, selected: v === valor });
    if (!grupo) { s.appendChild(o); return; }
    if (!grupos.has(grupo)) grupos.set(grupo, s.appendChild(el('optgroup', { label: grupo })));
    grupos.get(grupo).appendChild(o);
  });
  s.onchange = () => alCambiar(s.value);
  return s;
}

/**
 * Selección múltiple con fichas que se prenden y se apagan. Con muchas opciones
 * quedan a la vista las elegidas y el resto se agrega desde una lista.
 */
export function varios(opciones, elegidas, alCambiar, etiqueta) {
  const caja = el('div', { class: 'pron-varios', role: 'group', 'aria-label': etiqueta });
  const cambiar = (v) => {
    if (elegidas.has(v)) elegidas.delete(v); else elegidas.add(v);
    alCambiar?.(elegidas);
    pintar();
  };
  const ficha = ([v, texto]) => el('button', { type: 'button', class: `pron-opcion ${elegidas.has(v) ? 'activa' : ''}`,
    'aria-pressed': String(elegidas.has(v)), onClick: () => cambiar(v) }, icon(elegidas.has(v) ? 'check' : 'plus', 11), texto);
  function pintar() {
    clear(caja);
    if (!opciones.length) { caja.appendChild(el('span', { class: 'pron-tenue small', text: t('pron.sin_opciones') })); return; }
    const largas = opciones.length > CHIPS_A_LA_VISTA;
    caja.append(...opciones.filter(([v]) => !largas || elegidas.has(v)).map(ficha));
    if (!largas) return;
    const libres = opciones.filter(([v]) => !elegidas.has(v));
    caja.appendChild(lista([['', t('pron.agregar')], ...libres], '', (v) => { if (v) cambiar(v); }, etiqueta));
  }
  pintar();
  return caja;
}

/* ── configuración inicial: lo elegido antes, si sigue valiendo; si no, lo sugerido ── */
export function configuracionPara(dsId, c, previa) {
  const s = c.sugerido || {};
  const p = previa?.dataset_id === dsId ? previa : {};
  const nombres = c.categoricas.map((d) => d.nombre);
  const de = (opciones, ...candidatos) => candidatos.find((v) => opciones.includes(v));
  const valor = de(c.numericas, p.columna_valor, s.valor) ?? c.numericas[0] ?? null;
  const dimension = p.dimension === undefined ? s.dimension : p.dimension;
  return {
    dataset_id: dsId,
    columna_tiempo: de(c.fechas, p.columna_tiempo, s.tiempo) ?? c.fechas[0] ?? null,
    columna_valor: valor,
    agregacion: valor === null ? 'count' : de(c.agregaciones, p.agregacion, s.agregacion) ?? c.agregaciones[0],
    dimension: nombres.includes(dimension) ? dimension : null,
    explicativas: new Set([...(p.explicativas ?? s.explicativas ?? [])].filter((v) => v !== valor && c.numericas.includes(v))),
    horizonte: acotar(p.horizonte ?? c.horizonte.por_defecto, c.horizonte),
    profundidad: PROFUNDIDADES.includes(p.profundidad) ? p.profundidad : 'normal',
  };
}
export const acotar = (n, h) => Math.max(h.minimo, Math.min(h.maximo, Math.round(Number(n)) || h.por_defecto));

/** El cuerpo que espera `POST /api/pronostico`. */
export const pedido = (cfg) => ({ ...cfg, explicativas: [...cfg.explicativas] });

/* ── hasta cuándo ────────────────────────────────────────────────────────── */
function hastaCuando(c, cfg) {
  const h = c.horizonte;
  // Las fechas del servidor son las de la columna sugerida: con otra, sólo se habla de meses.
  const conFecha = esMes(c.hasta) && cfg.columna_tiempo === c.sugerido?.tiempo;
  const botones = el('div', { class: 'pron-varios', role: 'group', 'aria-label': t('pron.f_horizonte') });
  const rango = el('input', { type: 'range', min: h.minimo, max: h.maximo, step: 1, 'aria-label': t('pron.f_meses') });
  const numero = el('input', { type: 'number', min: h.minimo, max: h.maximo, step: 1, class: 'pron-numero', 'aria-label': t('pron.f_meses') });
  const lectura = el('div', { class: 'hint' });
  const fichas = h.opciones.map((o) => {
    const b = el('button', { type: 'button', class: 'pron-opcion',
      text: conFecha ? traducir(o.etiqueta, lang()) : nMeses(o.meses), onClick: () => poner(o.meses) });
    return [o.meses, b];
  });
  botones.append(...fichas.map(([, b]) => b));
  function poner(n) {
    cfg.horizonte = acotar(n, h);
    rango.value = String(cfg.horizonte);
    numero.value = String(cfg.horizonte);
    fichas.forEach(([m, b]) => {
      b.classList.toggle('activa', m === cfg.horizonte);
      b.setAttribute('aria-pressed', String(m === cfg.horizonte));
    });
    lectura.textContent = conFecha
      ? con(t('pron.f_hasta_lectura'), { m: nMeses(cfg.horizonte), hasta: mesLargo(sumarMeses(c.hasta, cfg.horizonte)) })
      : con(t('pron.f_meses_lectura'), { m: nMeses(cfg.horizonte) });
  }
  rango.oninput = () => poner(rango.value);
  numero.onchange = () => poner(numero.value);
  poner(cfg.horizonte);
  return el('div', { class: 'field pron-horizonte' }, el('label', { text: t('pron.f_horizonte') }), botones,
    el('div', { class: 'pron-libre' }, rango, numero, el('span', { class: 'small muted', text: t('pron.meses') })), lectura);
}

/* ── los campos ──────────────────────────────────────────────────────────── */
export function campos(c, cfg) {
  const raiz = el('div');
  // Una tabla sin números sólo se puede contar: una fila por visita, por reclamo, por pedido.
  const contar = !c.numericas.length;
  const cuenta = ['count', t('proy.agg_count')];
  const pintar = () => {
    const cuantos = (d) => (Array.isArray(d.valores) ? d.valores.length : d.valores);
    clear(raiz).append(
      el('div', { class: 'grid grid-4' },
        campo(t('proy.columna_valor'), lista(contar ? [cuenta] : c.numericas.map((v) => [v, v]), contar ? 'count' : cfg.columna_valor, (v) => {
          if (contar) return;
          cfg.agregacion = agregacionAl(cfg.columna_valor, v, cfg.agregacion, c.no_suman);
          cfg.columna_valor = v; cfg.explicativas.delete(v); pintar(); }, t('proy.columna_valor'))),
        campo(t('proy.agregacion'), lista(contar ? [cuenta] : c.agregaciones.map((a) => [a, t(`proy.agg_${a}`, a)]), cfg.agregacion, (v) => { cfg.agregacion = v; }, t('proy.agregacion'))),
        campo(t('proy.columna_tiempo'), lista(c.fechas.map((v) => [v, v]), cfg.columna_tiempo, (v) => { cfg.columna_tiempo = v; pintar(); }, t('proy.columna_tiempo'))),
        campo(`${t('pron.f_dimension')} (${t('common.optional')})`, lista([['', t('pron.f_dimension_no')],
          ...c.categoricas.map((d) => [d.nombre, `${d.nombre} · ${con(t('pron.n_valores'), { n: cuantos(d) })}`])], cfg.dimension || '', (v) => { cfg.dimension = v || null; }, t('pron.f_dimension')))),
      el('div', { class: 'pron-form-dos' }, hastaCuando(c, cfg),
        el('div', {},
          campo(`${t('pron.f_explicativas')} (${t('common.optional')})`, varios(c.numericas.filter((v) => v !== cfg.columna_valor).map((v) => [v, v]), cfg.explicativas, null, t('pron.f_explicativas')), t('pron.f_explicativas_ayuda')),
          el('div', { class: 'field' }, el('label', { text: t('pron.f_profundidad') }),
            segmento(PROFUNDIDADES.map((p) => [p, t(`pron.prof_${p}`)]), cfg.profundidad, (v) => { cfg.profundidad = v; }, t('pron.f_profundidad')),
            el('div', { class: 'hint', text: t('pron.f_profundidad_ayuda') })))));
  };
  pintar();
  return raiz;
}

/** Una línea con lo que se está por proyectar (o lo que se proyectó). */
export const resumen = (cfg, c) => [
  queSeProyecta(cfg.columna_valor, cfg.agregacion),
  cfg.dimension ? con(t('pron.por_dimension'), { dimension: cfg.dimension }) : null,
  nMeses(cfg.horizonte),
  c?.desde && c?.hasta ? `${mes(c.desde)} – ${mes(c.hasta)}` : null,
].filter(Boolean).join(' · ');
