/** Lo primero que se mira: veredicto, indicadores, real contra proyectado y las dos tablas. */
import { withWorkspace } from '../../api.js';
import { t } from '../../i18n.js';
import { el, clear, icon, table } from '../../ui.js';
import { CLASE_NIVEL, ICONO_NIVEL, con, conGlobo, entero, esNum, ficha, mes, mesLargo, muestra, nMeses, panel,
  porcentaje, queSeProyecta, segmento, sello, variacion } from './comun.js';
import { partesDelAnio, seSuma } from './cuentas.js';
import { CLAVE_VISTA, miniColumnas, miniPartes, porAnio, principal } from './graficos.js';

/* ── veredicto ───────────────────────────────────────────────────────────── */
export function veredicto(r, id) {
  const { calidad: c, meta: m } = r;
  const datos = [
    queSeProyecta(m.columna_valor, m.agregacion),
    con(t('pron.historia_de'), { desde: mes(r.serie.desde), hasta: mes(r.serie.hasta) }),
    con(t('pron.proyecta_hasta'), { hasta: mes(r.horizonte.hasta), m: nMeses(r.horizonte.meses) }),
  ];
  const bajar = (formato, texto) => el('a', { class: 'btn btn-sm', download: '',
    href: withWorkspace(`/api/pronostico/${encodeURIComponent(id)}/exportar?formato=${formato}`) }, icon('download', 14), texto);
  return el('section', { class: `card pron-veredicto ${CLASE_NIVEL[c.nivel]}` },
    el('div', { class: 'pron-veredicto-icono' }, icon(ICONO_NIVEL[c.nivel], 22)),
    el('div', { class: 'pron-veredicto-texto' },
      el('div', { class: 'row row-tight' }, el('h2', { text: m.titulo }), sello(c.clase, c.nivel)),
      el('p', { class: 'pron-veredicto-frase', text: c.texto }),
      c.quiebre ? el('p', { class: 'pron-quiebre', text: c.quiebre }) : null,
      el('p', { class: 'pron-meta', text: datos.join(' · ') })),
    el('div', { class: 'pron-veredicto-acciones' }, bajar('excel', 'Excel'), bajar('powerbi', 'Power BI')));
}

/* ── indicadores ─────────────────────────────────────────────────────────── */
function indicador({ nombre, clave, valor, completo, abajo, dibujo }) {
  return el('div', { class: 'pron-kpi' },
    el('div', { class: 'pron-kpi-nombre' }, clave ? muestra(clave) : null, el('span', { text: nombre })),
    el('div', { class: 'pron-kpi-valor', text: valor, title: completo || null }),
    el('div', { class: 'pron-kpi-abajo' }, ...[].concat(abajo)),
    el('div', { class: 'pron-kpi-dibujo' }, dibujo || null));
}

const mesesCiegos = (r) => r.historico.filter((p) => p.tramo === 'holdout').length;

function kpiAnio(r, f, clave, filaAnual) {
  const k = r.kpis;
  // Un año todo por delante se ve mejor mes a mes; uno empezado, como cuánto ya pasó.
  const meses = r.futuro.filter((p) => String(p.periodo).startsWith(String(filaAnual?.anio))).map((p) => p.valor);
  let partes = null;
  if (filaAnual) partes = meses.length === 12 ? miniColumnas(meses, 'proy') : miniPartes(partesDelAnio(filaAnual, seSuma(r)).map((v, i) => [v, ['real', 'proy'][i]]));
  const mezcla = [filaAnual ? con(t('pron.kpi_mezcla'), { r: filaAnual.meses_reales, p: filaAnual.meses_proyectados }) : null,
    seSuma(r) ? null : t('pron.promedio_mes')].filter(Boolean).join(' · ');
  return indicador({
    nombre: con(t(clave === 'cierre_anio' ? 'pron.kpi_cierre' : 'pron.kpi_proximo_anio'), { anio: k[`${clave}_etiqueta`] }),
    clave: 'futuro', valor: f.corto(k[clave]), completo: f.valor(k[clave]),
    abajo: [variacion(k[`${clave}_var_pct`], t('pron.contra_anio_anterior')), mezcla ? el('span', { class: 'pron-tenue', text: mezcla }) : null],
    dibujo: partes });
}

function kpiPrecision(r) {
  const k = r.kpis;
  const n = mesesCiegos(r);
  return indicador({ nombre: t('pron.kpi_precision'), valor: porcentaje(k.precision_pct),
    abajo: [el('span', { text: n ? con(t('pron.kpi_precision_sub'), { n }) : t('pron.sin_ciegos') }),
      esNum(k.sesgo_pct) ? el('span', { class: 'pron-tenue', text: con(t(k.sesgo_pct >= 0 ? 'pron.sesgo_mas' : 'pron.sesgo_menos'), { n: porcentaje(Math.abs(k.sesgo_pct)) }) }) : null],
    dibujo: esNum(k.precision_pct) ? el('div', { class: 'pron-medidor', 'aria-hidden': 'true' },
      el('i', { style: `width:${Math.max(0, Math.min(100, k.precision_pct))}%` })) : null });
}

function kpiMejora(r) {
  const v = r.kpis.mejora_vs_ingenuo_pct;
  const [h, g] = [r.validacion.holdout?.wmape, r.validacion.ingenuo_holdout?.wmape];
  const nivel = !esNum(v) ? null : (v > 0 ? 'ok' : 'revisar');
  const dibujo = esNum(h) && esNum(g) ? el('div', { class: 'pron-duelo', 'aria-hidden': 'true' },
    ...[[h, 'proy'], [g, 'ingenuo']].map(([x, c]) => el('i', { class: c, style: `width:${(x / Math.max(h, g, 0.01)) * 100}%` }))) : null;
  return indicador({ nombre: t('pron.kpi_mejora'), valor: porcentaje(v, { signo: true, max: 0 }),
    abajo: [nivel ? el('span', { class: `pron-var text-${CLASE_NIVEL[nivel]}` }, icon(ICONO_NIVEL[nivel], 12),
      el('span', { text: t(v > 0 ? 'pron.mejora_si' : 'pron.mejora_no') })) : null,
    esNum(h) && esNum(g) ? el('span', { class: 'pron-tenue', text: con(t('pron.erro_contra'), { a: porcentaje(h), b: porcentaje(g) }) }) : null],
    dibujo });
}

export function indicadores(r, f) {
  const k = r.kpis;
  const promedio = () => (seSuma(r) ? null : el('span', { class: 'pron-tenue', text: t('pron.promedio_mes') }));
  const deAnio = (etiqueta) => r.anual.find((a) => String(a.anio) === String(etiqueta).trim());
  return el('div', { class: 'pron-kpis' },
    indicador({ nombre: t('pron.kpi_ultimos'), clave: 'real', valor: f.corto(k.ultimos_12), completo: f.valor(k.ultimos_12),
      abajo: [variacion(k.ultimos_12_var_pct, t('pron.contra_12_previos')), promedio()],
      dibujo: miniColumnas(r.historico.slice(-12).map((p) => p.real), 'real') }),
    indicador({ nombre: t('pron.kpi_proximos'), clave: 'futuro', valor: f.corto(k.proximos_12), completo: f.valor(k.proximos_12),
      abajo: [variacion(k.proximos_12_var_pct, t('pron.contra_ultimos_12')), promedio()],
      dibujo: miniColumnas(r.futuro.slice(0, 12).map((p) => p.valor), 'proy') }),
    kpiAnio(r, f, 'cierre_anio', deAnio(k.cierre_anio_etiqueta)),
    kpiAnio(r, f, 'proximo_anio', deAnio(k.proximo_anio_etiqueta)),
    kpiPrecision(r), kpiMejora(r));
}

/* ── tablas ──────────────────────────────────────────────────────────────── */
/** El desvío como barrita a un lado u otro del cero, al lado de su número. */
function celdaDesvio(v, tope) {
  if (!esNum(v)) return el('span', { class: 'pron-tenue', text: '—' });
  const ancho = Math.min(50, (Math.abs(v) / tope) * 50);
  return el('div', { class: 'pron-desvio' }, el('span', { class: 'pron-desvio-barra', 'aria-hidden': 'true' },
    el('i', { style: `width:${ancho}%;${v >= 0 ? 'left:50%' : 'right:50%'}` })),
  el('span', { text: porcentaje(v, { signo: true, min: 1 }) }));
}

export function tablaHistorico(r, f, vista) {
  const clave = CLAVE_VISTA[vista];
  // El desvío del contrato es el de `proyectado`; para la vista a un año se calcula igual.
  const filas = r.historico.map((p) => {
    const proy = p[clave];
    const hay = esNum(proy) && esNum(p.real);
    return { ...p, proy, d: hay ? proy - p.real : null, dp: hay && p.real ? ((proy - p.real) / Math.abs(p.real)) * 100 : null };
  }).reverse();
  const tope = Math.max(...filas.map((p) => Math.abs(p.dp ?? 0)), 1);
  return table([
    { key: 'periodo', label: t('pron.periodo'), render: (v, p) => el('span', { class: 'pron-periodo' }, mes(v),
      p.tramo === 'holdout' ? el('span', { class: 'badge', text: t('pron.ciego'), title: t('pron.mes_ciego') }) : null,
      p.corregido ? el('span', { class: 'badge warn', text: t('pron.corregido'), title: t('pron.mes_corregido') }) : null) },
    { key: 'real', label: t('pron.real'), align: 'right', format: f.valor },
    { key: 'proy', label: t('pron.proyectado'), align: 'right', format: f.valor },
    { key: 'd', label: t('pron.desvio'), align: 'right', format: f.firmado },
    { key: 'dp', label: t('pron.desvio_pct'), align: 'right', render: (v) => celdaDesvio(v, tope) },
  ], filas, { compact: true, maxHeight: '430px' });
}

export const tablaFuturo = (r, f) => table([
  { key: 'periodo', label: t('pron.periodo'), render: (v) => el('span', { class: 'pron-sin-corte', text: mes(v) }) },
  { key: 'valor', label: t('pron.proyectado'), align: 'right', render: (v) => el('b', { text: f.valor(v) }) },
  { key: 'inferior', label: t('pron.minimo'), align: 'right', format: f.valor },
  { key: 'superior', label: t('pron.maximo'), align: 'right', format: f.valor },
  { key: 'anio_anterior', label: t('pron.anio_anterior'), align: 'right', format: f.valor },
  { key: 'variacion_pct', label: t('pron.variacion'), align: 'right', format: (v) => porcentaje(v, { signo: true, min: 1 }) },
  { key: 'respaldo', label: t('pron.respaldo'), render: (v) => conGlobo(el('span', { class: `badge ${v === 'extrapolado' ? 'warn' : ''}` },
    icon(v === 'extrapolado' ? 'warn' : 'check', 11), t(`pron.respaldo_${v}`)),
  () => ficha(t(`pron.respaldo_${v}`), [], t(v === 'extrapolado' ? 'pron.extrapolado_largo' : 'pron.medido_largo'))) },
], r.futuro, { compact: true, maxHeight: '360px' });

const tablaAnual = (r, f) => table([
  { key: 'anio', label: t('pron.anio'), format: String },
  { key: 'real', label: t('pron.real'), align: 'right', format: f.valor },
  { key: 'proyectado', label: t('pron.proyectado'), align: 'right', format: f.valor },
  { key: 'total', label: t(seSuma(r) ? 'pron.total' : 'pron.promedio'), align: 'right', format: f.valor },
  { key: 'variacion_pct', label: t('pron.variacion'), align: 'right', format: (v) => porcentaje(v, { signo: true }) },
  { key: 'inferior', label: t('pron.minimo'), align: 'right', format: f.valor },
  { key: 'superior', label: t('pron.maximo'), align: 'right', format: f.valor },
  { key: (a) => a.meses_reales, label: t('pron.meses_reales_corto'), align: 'right', format: entero },
  { key: (a) => a.meses_proyectados, label: t('pron.meses_proy_corto'), align: 'right', format: entero },
], r.anual, { compact: true });

/* ── real contra proyectado: el gráfico y la tabla comparten la vista ────── */
export function realContraProyectado(r, f, estado) {
  const hayAnio = r.historico.some((p) => esNum(p.proyectado_12));
  if (!hayAnio) estado.vista = 'corto';
  const grafico = el('div');
  const tabla = el('div');
  const pintar = () => {
    clear(grafico).append(...principal(r, f, estado.vista));
    clear(tabla).append(tablaHistorico(r, f, estado.vista));
  };
  pintar();
  const selector = hayAnio ? segmento([['corto', t('pron.vista_corto')], ['anio', t('pron.vista_anio')]], estado.vista,
    (v) => { estado.vista = v; pintar(); }, t('pron.vista_etiqueta')) : null;
  return {
    grafico: panel({ titulo: t('pron.g_principal'), leer: t('pron.g_principal_leer'), extra: selector, cuerpo: grafico }),
    tabla: panel({ titulo: t('pron.t_historico'), leer: t('pron.t_historico_leer'), cuerpo: tabla }),
  };
}

export const anioYFuturo = (r, f) => el('div', { class: 'pron-dos pron-dos-futuro' },
  panel({ titulo: t('pron.g_anual'), leer: t(seSuma(r) ? 'pron.g_anual_leer' : 'pron.g_anual_leer_promedio'), cuerpo: porAnio(r, f), numeros: () => tablaAnual(r, f) }),
  panel({ titulo: t('pron.t_futuro'), leer: con(t('pron.t_futuro_leer'), { hasta: mesLargo(r.horizonte.hasta) }), cuerpo: tablaFuturo(r, f) }));

