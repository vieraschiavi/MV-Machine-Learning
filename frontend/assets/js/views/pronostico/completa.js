/**
 * La proyección mensual completa: formulario, trabajo en curso y tablero.
 *
 * El estado vive en el módulo y no en el DOM porque la vista se rehace entera al
 * cambiar de pestaña o de idioma: el resultado abierto y el trabajo que está
 * corriendo tienen que seguir ahí cuando la persona vuelve.
 */
import * as api from '../../api.js';
import * as store from '../../store.js';
import * as audio from '../../audio.js';
import { lang, t, when } from '../../i18n.js';
import { el, clear, confirmDialog, emptyState, fail, icon, jobPanel, note, toast } from '../../ui.js';
import { con, esNum, formatoDe, globo, porcentaje, sello } from './comun.js';
import { campo, campos, configuracionPara, lista, pedido, resumen } from './formulario.js';
import { modeloSemantico, sinDatos } from './semantico.js';
import { anioYFuturo, indicadores, realContraProyectado, veredicto } from './paneles.js';
import { avisos, porQueEsteModelo, queMueve, segmentos } from './paneles_modelo.js';
import { avanceEn, enIdioma } from '../../idioma_motor.js';

const estado = { workspace: null, cfg: null, id: null, resultado: null, trabajo: null, vista: 'corto', turno: 0 };
let vista = null;                              // los nodos de la última vez que se dibujó

/* ── tablero ─────────────────────────────────────────────────────────────── */
const seccion = (clave, titulo, leer, ...hijos) => el('section', { class: 'pron-seccion', id: `pron-${clave}` },
  titulo ? el('div', { class: 'pron-seccion-cabeza' }, el('h2', { text: titulo }), el('p', { class: 'pron-leer', text: leer })) : null, ...hijos.flat());

/** Los saltos a cada parte. No usan el hash: ese es el router de la aplicación. */
const indice = (partes) => el('nav', { class: 'pron-indice', 'aria-label': t('pron.indice') }, ...partes.map(([clave, texto]) => el('button', {
  type: 'button', text: texto, onClick: () => document.getElementById(`pron-${clave}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }) })));

export function tablero(r, id) {
  const reales = r.historico.map((p) => p.real).filter(esNum);
  const f = formatoDe([...reales, ...r.futuro.map((p) => p.valor).filter(esNum)], reales.every(Number.isInteger));
  const rp = realContraProyectado(r, f, estado);
  return el('div', { class: 'pron-tablero' },
    seccion('resumen', null, null, veredicto(r, id), indicadores(r, f)),
    indice([['resumen', t('pron.s_resumen')], ['serie', t('pron.s_serie')], ['modelo', t('pron.s_modelo')], ['mueve', t('pron.s_mueve')],
      ['segmentos', t('pron.s_segmentos')], ['avisos', t('pron.s_avisos')]]),
    seccion('serie', null, null, rp.grafico, anioYFuturo(r, f), rp.tabla),
    seccion('modelo', t('pron.s_modelo'), t('pron.s_modelo_leer'), porQueEsteModelo(r)),
    seccion('mueve', t('pron.s_mueve'), t('pron.s_mueve_leer'), queMueve(r, f)),
    seccion('segmentos', t('pron.s_segmentos'), t('pron.s_segmentos_leer'), segmentos(r, f)),
    seccion('avisos', t('pron.s_avisos'), t('pron.s_avisos_leer'), avisos(r)));
}

function mostrar(id, r) {
  Object.assign(estado, { id, resultado: r });
  globo.ocultar();
  clear(vista.salida).append(tablero(enIdioma(r, lang()), id));
  vista.salida.classList.remove('pron-viejo');
}

const vacio = () => clear(vista.salida).append(emptyState(t('pron.vacio'), t('pron.vacio_sub')));

/** La configuración con la que se hizo un resultado, para poder repetirla o cambiarla. */
const cfgDe = (r) => ({ dataset_id: r.meta.dataset_id, columna_tiempo: r.meta.columna_tiempo, columna_valor: r.meta.columna_valor,
  agregacion: r.meta.agregacion, dimension: r.meta.dimension, explicativas: r.meta.explicativas,
  horizonte: r.horizonte.meses, profundidad: r.meta.profundidad });

async function abrir(id) {
  const turno = ++estado.turno;
  vista.salida.classList.add('pron-viejo');
  try {
    const r = await api.get(`/api/pronostico/${encodeURIComponent(id)}`);
    if (turno !== estado.turno) return;
    estado.cfg = cfgDe(r);
    mostrar(id, r);
    vista.redibujarCampos();
  } catch (err) {
    if (turno !== estado.turno) return;
    vista.salida.classList.remove('pron-viejo');
    fail(err);
    if (!estado.resultado) vacio();
  }
}

/** Una guardada de otro dataset cambia también el dataset activo: el formulario tiene que ser el suyo. */
async function abrirGuardada(p) {
  const s = store.get();
  const deOtro = p.dataset_id !== s.datasetId && s.datasets.some((d) => d.id === p.dataset_id);
  await abrir(p.id);
  if (deOtro && estado.id === p.id) vista.elegirDataset(p.dataset_id);
  else cargarAnteriores();
}

/* ── el trabajo ──────────────────────────────────────────────────────────── */
function mostrarTrabajo() {
  clear(vista.trabajo);
  vista.boton.disabled = Boolean(estado.trabajo) || !vista.columnas;
  if (!estado.trabajo) return;
  if (!estado.resultado) clear(vista.salida);              // «todavía no hay» sobra mientras se está haciendo
  vista.trabajo.append(el('div', { class: 'card pron-trabajo', role: 'status' },
    el('div', { class: 'row mb-1' }, el('span', { class: 'spinner' }), el('b', { text: t('pron.trabajando') })),
    el('p', { class: 'hint', text: t('pron.trabajando_sub') }), estado.trabajo.panel.root));
  vista.salida.classList.add('pron-viejo');
}

async function proyectar() {
  if (estado.trabajo) return;
  const { cfg, workspace } = estado;
  const panel = jobPanel();
  estado.trabajo = { panel };
  estado.turno += 1;
  vista.formulario.open = false;                 // el avance queda a la vista, no debajo del formulario
  mostrarTrabajo();
  try {
    const { id } = await api.runJob('/api/pronostico', pedido(cfg), (j) => panel.update(avanceEn(j, lang())));
    const r = await api.get(`/api/pronostico/${encodeURIComponent(id)}`);
    if (workspace !== estado.workspace) return;            // cambió de workspace: ya no es de acá
    audio.beep('done');
    estado.trabajo = null;
    mostrarTrabajo();
    if (store.get().datasetId !== cfg.dataset_id) {        // eligió otro dataset mientras corría
      vista.salida.classList.remove('pron-viejo');
      toast(r.meta.titulo, 'ok', t('pron.lista_otra'));
      cargarAnteriores();
      return;
    }
    mostrar(id, r);
    vista.formulario.open = false;
    vista.redibujarCampos();
    cargarAnteriores();
  } catch (err) {
    if (workspace !== estado.workspace) return;
    estado.trabajo = null;
    mostrarTrabajo();
    vista.formulario.open = true;
    if (!estado.resultado) vacio();
    vista.salida.classList.remove('pron-viejo');
    vista.trabajo.append(el('div', { class: 'note bad', role: 'alert' }, el('b', { text: `${t('pron.fallo')} ` }),
      err.message === 'NETWORK' ? t('errors.network') : err.message));
    audio.beep('error');
  }
}

/* ── proyecciones guardadas ──────────────────────────────────────────────── */
function filaAnterior(p) {
  const fecha = Date.parse(p.generado);
  const borrar = el('button', { type: 'button', class: 'btn btn-sm btn-danger btn-icon', 'aria-label': `${t('common.delete')}: ${p.titulo}`, onClick: (e) => {
    e.stopPropagation();
    confirmDialog(con(t('pron.borrar_confirma'), { titulo: p.titulo }), async () => {
      try {
        await api.del(`/api/pronostico/${encodeURIComponent(p.id)}`);
        if (estado.id === p.id) { Object.assign(estado, { id: null, resultado: null }); vacio(); }
        cargarAnteriores();
      } catch (err) { fail(err); }
    });
  } }, icon('trash', 13));
  return el('div', { class: `item ${p.id === estado.id ? 'selected' : ''}`, role: 'button', tabindex: 0,
    onClick: () => abrirGuardada(p),
    onKeydown: (e) => { if (e.key === 'Enter' && e.target === e.currentTarget) abrirGuardada(p); } },
  el('div', { class: 'item-main' }, el('div', { class: 'item-title', text: p.titulo }),
    el('div', { class: 'item-meta', text: [Number.isNaN(fecha) ? p.generado : when(fecha / 1000), con(t('pron.precision_de'), { n: porcentaje(p.precision_pct) })].join(' · ') })),
  sello(p.clase), borrar);
}

/** La lista de guardadas; devuelve las del dataset activo, la más nueva primero. */
async function cargarAnteriores() {
  const { anteriores } = vista;
  let todas = [];
  try { todas = await api.get('/api/pronostico'); } catch (err) {
    clear(anteriores).append(note(con(t('pron.anteriores_error'), { detalle: err.message === 'NETWORK' ? t('errors.network') : err.message }), 'warn'));
    return [];
  }
  const orden = [...todas].sort((a, b) => String(b.generado).localeCompare(String(a.generado)));
  clear(anteriores);
  if (orden.length) anteriores.append(el('details', { class: 'pron-anteriores' }, el('summary', { text: con(t('pron.anteriores'), { n: orden.length }) }), el('div', { class: 'item-list' }, ...orden.map(filaAnterior))));
  return orden.filter((p) => p.dataset_id === store.get().datasetId);
}

/* ── columnas del dataset ────────────────────────────────────────────────── */
function sinSerie(c, elegirDataset) {
  const otras = c.otras_hojas || [];
  return [note(t('proy.sin_fecha'), 'warn'), otras.length ? el('div', {}, el('p', { class: 'small', text: t('proy.otra_hoja') }),
    el('div', { class: 'row' }, ...otras.map((o) => el('button', { type: 'button', class: 'btn btn-sm', text: o.sheet || o.name, onClick: () => elegirDataset(o.id) })))) : null].filter(Boolean);
}

const origenDe = (dsId) => store.get().datasets.find((d) => d.id === dsId)?.origin || {};

/**
 * Lo que avisó el origen al traer los datos (por ejemplo, que el resultado vino cortado y
 * faltan los últimos meses). Sale del dataset, así que sigue a la vista al volver otro día.
 */
function mostrarOrigen(dsId) {
  const avisos = origenDe(dsId).avisos || [];
  clear(vista.origen);
  if (avisos.length) vista.origen.append(el('div', { class: 'note warn pron-origen', role: 'alert' }, el('b', { text: t('pron.origen_avisos') }), ...avisos.map((a) => el('p', { text: a }))));
}

async function cargarDataset(dsId, elegirDataset) {
  const turno = ++estado.turno;
  mostrarOrigen(dsId);
  vista.columnas = null;
  vista.boton.disabled = true;
  clear(vista.campos).append(el('div', { class: 'row small muted' }, el('span', { class: 'spinner' }), t('common.loading')));
  let c = null;
  try { c = await api.get(`/api/pronostico/columnas/${encodeURIComponent(dsId)}`); } catch (err) {
    if (turno !== estado.turno) return;
    clear(vista.campos).append(note(fail(err), 'bad'), el('button', { type: 'button', class: 'btn btn-sm', onClick: () => cargarDataset(dsId, elegirDataset) }, icon('refresh', 13), t('pron.reintentar')));
    return;
  }
  if (turno !== estado.turno) return;
  // Sin columnas numéricas igual se puede proyectar cuántas filas hay por mes, salvo que otra hoja del libro tenga más.
  if (!c.fechas.length || (!c.numericas.length && c.otras_hojas?.length)) { clear(vista.campos).append(...sinSerie(c, elegirDataset)); vista.lineaResumen.textContent = ''; vacio(); return; }
  vista.columnas = { ...c, no_suman: origenDe(dsId).no_suman || [] };
  estado.cfg = configuracionPara(dsId, vista.columnas, estado.cfg);
  vista.redibujarCampos();
  mostrarTrabajo();
  const propias = await cargarAnteriores();
  if (turno !== estado.turno) return;
  const propio = estado.resultado?.meta.dataset_id === dsId;
  if (propio) { mostrar(estado.id, estado.resultado); vista.formulario.open = false; }
  if (estado.trabajo) { vista.salida.classList.toggle('pron-viejo', propio); return; }
  if (propio) return;
  Object.assign(estado, { id: null, resultado: null });
  if (!propias.length) { vacio(); return; }
  vista.formulario.open = false;
  await abrir(propias[0].id);
  cargarAnteriores();
}

/* ── armado ──────────────────────────────────────────────────────────────── */
function armarFormulario(host, { go }) {
  const s = store.get();
  const elegirDataset = (id) => { store.elegirDataset(id); selector.value = id; cargarDataset(id, elegirDataset); };
  const selector = lista(s.datasets.map((d) => [d.id, d.name]), s.datasetId, elegirDataset, t('nav.data'));
  const lineaResumen = el('span', { class: 'pron-form-resumen' });
  const boton = el('button', { type: 'button', class: 'btn btn-primary pron-proyectar', onClick: proyectar }, icon('proyeccion', 15), t('pron.proyectar'));
  const nodos = { campos: el('div'), salida: el('div', { class: 'pron-salida' }), trabajo: el('div'), origen: el('div'), anteriores: el('div'), boton, lineaResumen, elegirDataset, columnas: null };
  nodos.formulario = el('details', { class: 'card pron-form', open: true },
    el('summary', {}, el('span', { class: 'pron-form-titulo', text: t('pron.f_titulo') }), lineaResumen, el('span', { class: 'pron-form-cambiar', text: t('pron.f_cambiar') })),
    campo(t('nav.data'), selector), nodos.campos, el('div', { class: 'row pron-form-pie' }, boton, el('span', { class: 'hint', text: t('pron.f_pie') })),
    modeloSemantico({ ir: go, alTraer: () => refrescar(host, { go }) }), nodos.anteriores);
  // La línea que queda al plegar el formulario dice lo que está elegido en ese momento.
  const contar = () => { if (nodos.columnas) lineaResumen.textContent = resumen(estado.cfg, nodos.columnas); };
  nodos.redibujarCampos = () => {
    if (!nodos.columnas) return;
    estado.cfg = configuracionPara(store.get().datasetId, nodos.columnas, estado.cfg);
    clear(nodos.campos).append(campos(nodos.columnas, estado.cfg));
    contar();
  };
  nodos.formulario.addEventListener('toggle', contar);
  vista = nodos;
  host.append(nodos.origen, nodos.trabajo, nodos.formulario, nodos.salida);
  return cargarDataset(s.datasetId, elegirDataset);
}

export async function refrescar(host, acciones) {
  clear(host);
  if (estado.workspace !== api.workspaceName()) {          // cada workspace tiene lo suyo
    Object.assign(estado, { workspace: api.workspaceName(), cfg: null, id: null, resultado: null, trabajo: null });
  }
  const s = store.get();
  if (!s.datasets.length) { host.append(sinDatos({ ir: acciones.go, alTraer: () => refrescar(host, acciones) })); return; }
  await armarFormulario(host, acciones);
}
