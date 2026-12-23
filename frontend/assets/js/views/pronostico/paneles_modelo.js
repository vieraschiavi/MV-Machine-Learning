/** Lo que explica el modelo: por qué se eligió, qué lo mueve, los segmentos y los avisos. */
import { t } from '../../i18n.js';
import { el, clear, icon, note, table } from '../../ui.js';
import { CLASE_NIVEL, ICONO_NIVEL, VACIO, chipsParametros, con, conGlobo, decimal, entero, esNum, ficha, flecha,
  mes, mesLargo, nombreMes, panel, porcentaje, sello, variacion } from './comun.js';
import { indiceEstacional, miniLinea } from './graficos.js';
import { ensayos, errorPorAnticipacion, errorPorCorte } from './graficos_modelo.js';
import { autocorrelacion, cascada, conObjetivo, descomposicion, enjambre, mapaCalor,
  rezagoTexto } from './graficos_explica.js';

const MUESTRA_CORRELACIONES = 14;
const PESO_BAJO = 25;

/* ── por qué este modelo ─────────────────────────────────────────────────── */
function elegido(r) {
  const m = r.modelo;
  return panel({ titulo: t('pron.p_elegido'), leer: t('pron.p_elegido_leer'), cuerpo: [
    el('p', { class: 'pron-elegido', text: m.elegido }),
    el('p', { class: 'pron-porque', text: m.porque }),
    el('div', { class: 'row row-tight mb-2' }, el('span', { class: 'badge', text: m.politica }),
      el('span', { class: `badge ${m.estable ? 'ok' : 'warn'}` }, icon(m.estable ? 'check' : 'warn', 11), t(m.estable ? 'pron.estable' : 'pron.inestable'))),
    el('ul', { class: 'pron-componentes' }, ...m.componentes.map((c) => el('li', {},
      el('div', { class: 'pron-componente' }, el('b', { text: c.modelo }), el('span', { text: porcentaje(c.peso_pct) })),
      el('div', { class: 'pron-medidor', 'aria-hidden': 'true' }, el('i', { style: `width:${Math.max(0, Math.min(100, c.peso_pct))}%` })),
      chipsParametros(c.hiperparametros)))),
  ] });
}

function medicion(r) {
  const v = r.validacion;
  const filas = [
    { nombre: t('pron.med_seleccion'), que: t('pron.med_seleccion_que'), m: v.seleccion, g: v.ingenuo_seleccion },
    { nombre: t('pron.med_ciego'), que: t('pron.med_ciego_que'), m: v.holdout, g: v.ingenuo_holdout },
  ];
  const datos = [
    [t('pron.d_direccion'), porcentaje(v.direccion_pct), t('pron.d_direccion_que')],
    [t('pron.d_cobertura'), porcentaje(r.kpis.cobertura_banda_pct), con(t('pron.d_cobertura_que'), { n: porcentaje(r.kpis.banda_nivel_pct) })],
    [t('pron.d_brecha'), porcentaje(v.brecha_pct, { signo: true }), t('pron.d_brecha_que')],
    [t('pron.d_piso'), porcentaje(r.calidad.piso_ruido_pct), t('pron.d_piso_que')],
  ];
  return panel({ titulo: t('pron.p_medicion'), leer: t('pron.p_medicion_leer'), cuerpo: [
    table([
      { key: 'nombre', label: t('pron.med_tramo'), render: (x, d) => el('div', { class: 'pron-nota-tramo' }, el('b', { text: x }), el('div', { class: 'pron-tenue small', text: d.m ? `${d.que} · ${con(t('pron.medido_n'), { n: entero(d.m.n) })}` : d.que })) },
      { key: (d) => d.m?.wmape, label: t('pron.error'), align: 'right', render: (x) => el('b', { text: porcentaje(x, { min: 1 }) }) },
      { key: (d) => d.g?.wmape, label: t('pron.error_ingenuo_corto'), align: 'right', format: (x) => porcentaje(x, { min: 1 }) },
      { key: (d) => d.m?.mase, label: 'MASE', align: 'right', format: (x) => decimal(x, 2) },
      { key: (d) => d.m?.sesgo, label: t('pron.sesgo'), align: 'right', format: (x) => porcentaje(x, { signo: true, min: 1 }) },
      { key: (d) => d.m?.r2, label: 'R²', align: 'right', format: (x) => decimal(x, 2) },
    ], filas, { compact: true }),
    el('dl', { class: 'pron-datos' }, ...datos.map(([k, x, que]) => el('div', {}, el('dt', { text: k }), el('dd', { text: x }), el('p', { text: que })))),
  ] });
}

const ESTADO_ICONO = { elegido: ['check', 'ok'], componente: ['plus', 'accent'], descartado: ['x', ''], no_evaluado: ['info', ''] };
function ranking(r) {
  const tope = Math.max(...r.ranking.flatMap((m) => [m.seleccion_wmape, m.holdout_wmape]).filter(esNum), 1);
  const conBarra = (v, clase) => (esNum(v) ? el('div', { class: 'pron-celda-barra' }, el('span', { text: porcentaje(v, { min: 1 }) }),
    el('span', { class: 'pron-celda-pista', 'aria-hidden': 'true' }, el('i', { class: clase, style: `width:${(v / tope) * 100}%` }))) : VACIO);
  const tabla = table([
    { key: 'modelo', label: t('pron.modelo'), render: (v, m) => el('div', { class: 'pron-modelo' }, el('b', { text: v }), chipsParametros(m.hiperparametros)) },
    { key: 'estado', label: t('pron.estado'), render: (v) => el('span', { class: `badge ${ESTADO_ICONO[v]?.[1] || ''}` }, icon(ESTADO_ICONO[v]?.[0] || 'info', 11), t(`pron.estado_${v}`, v)) },
    { key: 'seleccion_wmape', label: t('pron.error_seleccion'), align: 'right', render: (v) => conBarra(v, 'gris') },
    { key: 'holdout_wmape', label: t('pron.error_ciego'), align: 'right', render: (v) => conBarra(v, 'proy') },
    { key: 'holdout_mase', label: 'MASE', align: 'right', format: (v) => decimal(v, 2) },
    { key: 'sesgo', label: t('pron.sesgo'), align: 'right', format: (v) => porcentaje(v, { signo: true, min: 1 }) },
    { key: 'configuraciones', label: t('pron.pruebas'), align: 'right', format: entero },
    { key: 'motivo', label: t('pron.motivo') },
  ], r.ranking, { compact: true });
  tabla.classList.add('pron-ranking');
  [...tabla.querySelectorAll('tbody tr')].forEach((tr, i) => { if (r.ranking[i].estado === 'elegido') tr.classList.add('elegido'); });
  return panel({ titulo: t('pron.p_ranking'), leer: t('pron.p_ranking_leer'), cuerpo: tabla });
}

function busqueda(r) {
  const b = r.busqueda;
  const medidos = b.ensayos.some((e) => esNum(e.wmape));
  const tablaEnsayos = () => table([
    { key: 'modelo', label: t('pron.modelo') }, { key: 'n', label: t('pron.prueba'), align: 'right' },
    { key: 'wmape', label: t('pron.error'), align: 'right', format: (v) => porcentaje(v, { min: 1 }) },
    { key: 'hiperparametros', label: t('pron.parametros'), render: chipsParametros },
    { key: 'elegido', label: '', render: (v) => (v ? el('span', { class: 'badge ok' }, icon('check', 11), t('pron.estado_elegido')) : '') },
  ], [...b.ensayos].sort((x, y) => (x.wmape ?? Infinity) - (y.wmape ?? Infinity)), { compact: true, maxHeight: '320px' });
  return el('div', { class: 'pron-dos' },
    panel({ titulo: t('pron.g_ensayos'), leer: con(t('pron.g_ensayos_leer'), { n: entero(b.probadas) }),
      cuerpo: medidos ? ensayos(b.ensayos) : note(t('pron.sin_ensayos')), numeros: medidos ? tablaEnsayos : null }),
    panel({ titulo: t('pron.p_espacio'), leer: con(t('pron.p_espacio_leer'), { n: b.semilla }), cuerpo: b.espacio.length ? table([
      { key: 'modelo', label: t('pron.modelo') }, { key: 'parametro', label: t('pron.parametro'), mono: true }, { key: 'valores', label: t('pron.valores') },
    ], b.espacio, { compact: true, maxHeight: '480px' }) : note(t('pron.sin_espacio')) }));
}

export function porQueEsteModelo(r) {
  const errores = (filas, clave, rotulo) => () => table([
    { key: clave, label: rotulo, format: clave === 'corte' ? mes : String },
    { key: 'wmape', label: t('pron.error_modelo'), align: 'right', format: (v) => porcentaje(v, { min: 1 }) },
    { key: 'wmape_ingenuo', label: t('pron.error_ingenuo'), align: 'right', format: (v) => porcentaje(v, { min: 1 }) },
    ...(clave === 'corte' ? [{ key: 'tramo', label: t('pron.med_tramo'), format: (v) => t(v === 'holdout' ? 'pron.med_ciego' : 'pron.med_seleccion') }]
      : [{ key: 'n', label: t('pron.mediciones'), align: 'right' }]),
  ], filas, { compact: true, maxHeight: '320px' });
  const v = r.validacion;
  const hayH = v.por_horizonte.some((p) => esNum(p.wmape));
  const hayC = v.cortes.some((p) => esNum(p.wmape));
  return [
    el('div', { class: 'pron-dos' }, elegido(r), medicion(r)),
    ranking(r),
    el('div', { class: 'pron-dos' },
      panel({ titulo: t('pron.g_horizonte'), leer: t('pron.g_horizonte_leer'), cuerpo: hayH ? errorPorAnticipacion(v.por_horizonte) : note(t('pron.sin_medicion')),
        numeros: hayH ? errores(v.por_horizonte, 'meses_adelante', t('pron.meses_adelante')) : null }),
      panel({ titulo: t('pron.g_cortes'), leer: t('pron.g_cortes_leer'), cuerpo: hayC ? errorPorCorte(v.cortes) : note(t('pron.sin_medicion')),
        numeros: hayC ? errores(v.cortes, 'corte', t('pron.corte')) : null })),
    busqueda(r),
  ];
}

/* ── qué mueve la proyección ─────────────────────────────────────────────── */
const DIRECCION = { sube: 'sube', baja: 'baja', mixta: 'mixta' };
function alcanceShap(e) {
  const peso = e.peso_en_el_modelo_pct;
  const texto = peso <= 0 ? t('pron.shap_no_entra') : (peso >= 99.95 ? t('pron.shap_todo') : t('pron.shap_parte'));
  return el('div', { class: `note ${peso < PESO_BAJO ? 'warn' : 'accent'} pron-alcance` }, icon(peso < PESO_BAJO ? 'warn' : 'info', 15),
    el('span', { text: con(texto, { metodo: e.metodo, sobre: e.sobre, n: porcentaje(peso), resto: porcentaje(100 - peso) }) }));
}

function importancia(e) {
  const tope = Math.max(...e.variables.map((v) => v.importancia_pct), 1);
  return panel({ titulo: t('pron.g_shap'), leer: t('pron.g_shap_leer'), cuerpo: el('ul', { class: 'pron-importancia' },
    ...e.variables.map((v) => conGlobo(el('li', {},
      el('div', { class: 'pron-imp-nombre' }, el('b', { text: v.variable }), el('span', { class: 'pron-dir' }, flecha(DIRECCION[v.direccion], 12), t(`pron.dir_${v.direccion}`))),
      el('div', { class: 'pron-imp-fila' }, el('span', { class: 'pron-celda-pista' }, el('i', { class: 'mas', style: `width:${(v.importancia_pct / tope) * 100}%` })),
        el('span', { class: 'num', text: porcentaje(v.importancia_pct, { min: 1 }) }))),
    () => ficha(v.variable, [[null, porcentaje(v.importancia_pct), t('pron.importancia')],
      esNum(v.correlacion) ? [null, decimal(v.correlacion, 2, true), t('pron.correlacion')] : null], v.que_es)))),
  numeros: () => table([
    { key: 'variable', label: t('pron.variable') }, { key: 'que_es', label: t('pron.que_es') },
    { key: 'importancia_pct', label: t('pron.importancia'), align: 'right', format: (v) => porcentaje(v, { min: 1 }) },
    { key: 'direccion', label: t('pron.direccion'), format: (v) => t(`pron.dir_${v}`) },
    { key: 'correlacion', label: t('pron.correlacion'), align: 'right', format: (v) => decimal(v, 2, true) },
  ], e.variables, { compact: true }) });
}

function panelCascada(e, f) {
  if (!e.por_mes.length) return null;
  const hueco = el('div');
  const pintar = (p) => clear(hueco).append(...cascada(e.por_mes.find((m) => m.periodo === p), f));
  const selector = el('select', { class: 'pron-select-mes', 'aria-label': t('pron.periodo') },
    ...e.por_mes.map((m) => el('option', { value: m.periodo, text: mesLargo(m.periodo) })));
  selector.onchange = () => pintar(selector.value);
  pintar(e.por_mes[0].periodo);
  return panel({ titulo: t('pron.g_cascada'), leer: con(t('pron.g_cascada_leer'), { sobre: e.sobre }), extra: selector, cuerpo: hueco });
}

function explicacionShap(r, f) {
  const e = r.explicacion;
  if (!e) return [note(t('pron.sin_explicacion'))];
  return [alcanceShap(e), el('div', { class: e.puntos.length ? 'pron-dos' : '' }, importancia(e),
    e.puntos.length ? panel({ titulo: t('pron.g_enjambre'), leer: t('pron.g_enjambre_leer'), cuerpo: enjambre(e.variables, e.puntos) }) : null),
  panelCascada(e, f)];
}

function correlaciones(r) {
  const c = r.correlaciones;
  const filas = [...c.con_objetivo].sort((a, b) => Math.abs(b.correlacion) - Math.abs(a.correlacion));
  const tablaObjetivo = () => table([
    { key: 'variable', label: t('pron.variable') }, { key: 'rezago', label: t('pron.anticipacion'), format: rezagoTexto },
    { key: 'correlacion', label: t('pron.correlacion'), align: 'right', format: (v) => decimal(v, 2, true) },
    { key: 'n', label: t('pron.meses_comparados'), align: 'right' },
    { key: 'significativa', label: t('pron.lectura'), format: (v) => t(v ? 'pron.significativa' : 'pron.no_significativa') },
  ], filas, { compact: true, maxHeight: '320px' });
  const tablaMatriz = () => table([{ key: 'nombre', label: t('pron.variable') },
    ...c.variables.map((v, j) => ({ key: (d) => d.fila[j], label: v, align: 'right', format: (x) => decimal(x, 2) }))],
  c.variables.map((nombre, i) => ({ nombre, fila: c.matriz[i] })), { compact: true });
  return el('div', { class: 'pron-dos' },
    panel({ titulo: t('pron.g_calor'), leer: t('pron.g_calor_leer'), cuerpo: c.variables.length > 1 ? mapaCalor(c.variables, c.matriz) : note(t('pron.sin_correlaciones')),
      numeros: c.variables.length > 1 ? tablaMatriz : null }),
    panel({ titulo: t('pron.g_objetivo'), leer: con(t('pron.g_objetivo_leer'), { valor: r.meta.columna_valor }),
      cuerpo: filas.length ? conObjetivo(filas.slice(0, MUESTRA_CORRELACIONES)) : note(t('pron.sin_externas')), numeros: filas.length ? tablaObjetivo : null }));
}

function serieAdentro(r, f) {
  const d = r.descomposicion;
  const c = r.correlaciones;
  const fuerza = (nombre, v) => el('div', { class: 'pron-fuerza' }, el('span', { text: nombre }), el('b', { text: porcentaje(v, { max: 0 }) }),
    el('div', { class: 'pron-medidor', 'aria-hidden': 'true' }, el('i', { style: `width:${Math.max(0, Math.min(100, v))}%` })));
  const tablaIndice = () => table([
    { key: (x) => x[0], label: t('pron.periodo') }, { key: (x) => x[1], label: t('pron.contra_mes_promedio'), align: 'right', format: (v) => porcentaje((v - 1) * 100, { signo: true, min: 1 }) },
  ], d.indice_estacional.map((v, i) => [nombreMes(i, 'long'), v]), { compact: true, maxHeight: '320px' });
  const tablaAcf = () => table([
    { key: 'rezago', label: t('pron.meses_atras'), format: String }, { key: 'valor', label: t('pron.correlacion'), align: 'right', format: (v) => decimal(v, 2, true) },
    { key: (x) => Math.abs(x.valor) > c.banda_ruido, label: t('pron.lectura'), format: (v) => t(v ? 'pron.acf_fuerte' : 'pron.acf_ruido') },
  ], c.autocorrelacion, { compact: true, maxHeight: '320px' });
  const tablaPartes = () => table([
    { key: (x) => x[0], label: t('pron.periodo'), format: mes }, { key: (x) => x[1], label: t('pron.tendencia'), align: 'right', format: f.valor },
    { key: (x) => x[2], label: t('pron.estacionalidad'), align: 'right', format: f.firmado }, { key: (x) => x[3], label: t('pron.residuo'), align: 'right', format: f.firmado },
  ], d.periodos.map((p, i) => [p, d.tendencia[i], d.estacionalidad[i], d.residuo[i]]).reverse(), { compact: true, maxHeight: '320px' });
  const pares = [
    d ? panel({ titulo: t('pron.g_indice'), leer: t('pron.g_indice_leer'), cuerpo: indiceEstacional(d.indice_estacional), numeros: tablaIndice }) : null,
    c.autocorrelacion.length ? panel({ titulo: t('pron.g_acf'), leer: t('pron.g_acf_leer'), cuerpo: autocorrelacion(c.autocorrelacion, c.banda_ruido), numeros: tablaAcf }) : null].filter(Boolean);
  return [pares.length ? el('div', { class: pares.length > 1 ? 'pron-dos' : '' }, ...pares) : null,
    d ? panel({ titulo: t('pron.g_descomposicion'), leer: t('pron.g_descomposicion_leer'), cuerpo: [descomposicion(d, r.historico, f),
      el('div', { class: 'pron-fuerzas' }, fuerza(t('pron.fuerza_tendencia'), d.fuerza_tendencia_pct), fuerza(t('pron.fuerza_estacional'), d.fuerza_estacional_pct)),
      el('p', { class: 'hint', text: t('pron.fuerza_leer') })], numeros: tablaPartes }) : note(t('pron.sin_descomposicion'))];
}

export const queMueve = (r, f) => [...explicacionShap(r, f), correlaciones(r), ...serieAdentro(r, f)];

/* ── segmentos ───────────────────────────────────────────────────────────── */
export function segmentos(r, f) {
  if (!r.segmentos.length) return [note(t(r.meta.dimension ? 'pron.sin_segmentos' : 'pron.sin_dimension'))];
  const tabla = table([
    { key: 'segmento', label: r.meta.dimension || t('pron.segmento'), render: (v) => el('b', { text: v }) },
    { key: 'real', label: t('pron.historia_y_proyeccion'), render: (v, s) => conGlobo(el('span', { class: 'pron-chico' }, miniLinea(s.real, s.proyectado)),
      () => ficha(s.segmento, [['real', f.valor(s.ultimos_12), t('pron.kpi_ultimos')], ['futuro', f.valor(s.proximos_12), t('pron.kpi_proximos')]])) },
    { key: 'ultimos_12', label: t('pron.kpi_ultimos'), align: 'right', format: f.valor },
    { key: 'proximos_12', label: t('pron.kpi_proximos'), align: 'right', format: f.valor },
    { key: 'variacion_pct', label: t('pron.variacion'), align: 'right', render: (v) => variacion(v) },
    { key: 'participacion_pct', label: t('pron.participacion'), align: 'right', format: (v) => porcentaje(v) },
    { key: 'wmape', label: t('pron.error'), align: 'right', format: (v) => porcentaje(v, { min: 1 }) },
    { key: 'skill_pct', label: t('pron.mejora'), align: 'right', format: (v) => porcentaje(v, { signo: true, max: 0 }) },
    { key: 'clase', label: t('pron.calidad'), render: (v) => sello(v) },
    { key: 'modelo', label: t('pron.modelo') },
  ], r.segmentos, { maxHeight: '620px' });
  tabla.classList.add('pron-segmentos');
  return [panel({ titulo: con(t('pron.p_segmentos'), { dimension: r.meta.dimension || '' }).trim(), leer: t('pron.p_segmentos_leer'), cuerpo: tabla })];
}

/* ── avisos, variables afuera y ficha técnica ────────────────────────────── */
export function avisos(r) {
  const m = r.meta;
  const lista = r.avisos.length ? el('ul', { class: 'pron-avisos' }, ...r.avisos.map((a) => el('li', { class: CLASE_NIVEL[a.nivel] },
    icon(ICONO_NIVEL[a.nivel] || 'info', 15), el('span', {}, el('b', { text: `${t(`pron.nivel_${a.nivel}`)}. ` }), a.texto)))) : note(t('pron.sin_avisos'));
  const generado = new Date(m.generado);
  const dato = (k, v) => [el('dt', { text: k }), el('dd', { text: v })];
  return [el('div', { class: 'pron-dos' },
    panel({ titulo: t('pron.p_avisos'), leer: t('pron.p_avisos_leer'), cuerpo: lista }),
    panel({ titulo: t('pron.p_excluidas'), leer: t('pron.p_excluidas_leer'), cuerpo: r.variables_excluidas.length ? table([
      { key: 'variable', label: t('pron.variable') }, { key: 'motivo', label: t('pron.motivo') }], r.variables_excluidas, { compact: true }) : note(t('pron.sin_excluidas')) })),
  el('details', { class: 'card pron-ficha' }, el('summary', { text: t('pron.ficha') }), el('dl', { class: 'kv' },
    ...dato(t('proy.columna_tiempo'), m.columna_tiempo), ...dato(t('proy.columna_valor'), m.columna_valor),
    ...dato(t('proy.agregacion'), t(`proy.agg_${m.agregacion}`, m.agregacion)), ...dato(t('pron.f_dimension'), m.dimension || VACIO),
    ...dato(t('pron.f_explicativas'), m.explicativas.join(', ') || VACIO), ...dato(t('pron.f_profundidad'), t(`pron.prof_${m.profundidad}`, m.profundidad)),
    ...dato(t('pron.meses_disponibles'), entero(r.serie.meses_disponibles)), ...dato(t('pron.probadas'), entero(r.busqueda.probadas)),
    ...dato(t('pron.semilla'), String(m.semilla)), ...dato(t('pron.duracion'), `${decimal(m.segundos, 1)} s`),
    ...dato(t('pron.generado'), Number.isNaN(generado.getTime()) ? m.generado : generado.toLocaleString(document.documentElement.lang))))];
}
