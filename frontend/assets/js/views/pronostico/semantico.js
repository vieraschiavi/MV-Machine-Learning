/**
 * Traer los datos de un modelo semántico en tres pasos: leer el archivo, elegir
 * fecha, medida y dimensiones, y ejecutar el DAX (por la API de Power BI, por un
 * conector guardado, o copiándolo). El token vive sólo en su campo de contraseña:
 * se vacía apenas se usa y no se guarda en ningún lado.
 */
import * as api from '../../api.js';
import * as store from '../../store.js';
import * as audio from '../../audio.js';
import { t } from '../../i18n.js';
import { el, clear, emptyState, fail, icon, jobPanel, note, toast } from '../../ui.js';
import { MESES_POR_DEFECTO, consultaLista, cuerpoConsulta, dimensionesDeEntrada, eleccionInicial, nombreDe, opcionesDe, totalEsPromedio } from './catalogo.js';
import { con, entero, segmento } from './comun.js';
import { campo, lista, varios } from './formulario.js';

const FORMATOS = '.pbit,.bim,.json,.zip,.tmdl';
const MESES_MIN = 12;
const MESES_MAX = 240;

const paso = (n, titulo, ...cuerpo) => el('div', { class: 'pron-paso' },
  el('div', { class: 'pron-paso-nro', text: String(n) }), el('div', { class: 'pron-paso-cuerpo' }, el('h4', { text: titulo }), ...cuerpo));

/* ── paso 1: el archivo ──────────────────────────────────────────────────── */
function pasoArchivo(alLeer) {
  const input = el('input', { type: 'file', class: 'hidden', accept: FORMATOS });
  const estado = el('div', { class: 'small muted mt-1', role: 'status' });
  const zona = el('button', { type: 'button', class: 'dropzone pron-zona' },
    el('div', { class: 'dropzone-title', text: t('pron.sem_archivo') }), el('div', { class: 'dropzone-sub', text: t('pron.sem_archivo_formatos') }));
  const enviar = async (archivo) => {
    if (!archivo) return;
    const cuerpo = new FormData();
    cuerpo.append('archivo', archivo);
    estado.textContent = `${t('common.loading')} · ${archivo.name}`;
    zona.disabled = true;
    try {
      const modelo = await api.post('/api/modelo-semantico/leer', cuerpo);
      const medidas = modelo.tablas.reduce((a, x) => a + x.medidas.length, 0);
      estado.textContent = `${modelo.nombre} · ${con(t('pron.sem_leido'), { t: modelo.tablas.length, m: medidas })}`;
      alLeer(modelo);
    } catch (err) { estado.textContent = ''; fail(err); } finally { zona.disabled = false; }
  };
  zona.onclick = () => input.click();
  input.onchange = () => { enviar(input.files[0]); input.value = ''; };
  ['dragenter', 'dragover'].forEach((e) => zona.addEventListener(e, (ev) => { ev.preventDefault(); zona.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((e) => zona.addEventListener(e, (ev) => { ev.preventDefault(); zona.classList.remove('over'); }));
  zona.addEventListener('drop', (ev) => enviar(ev.dataTransfer?.files?.[0]));
  return paso(1, t('pron.sem_paso1'), zona, input, estado);
}

/* ── paso 2: qué traer ───────────────────────────────────────────────────── */
function pasoEleccion(modelo, { alCambiar, alConsultar }) {
  const op = opcionesDe(modelo);
  const e = eleccionInicial(modelo, op);
  if (!op.fechas.length || !op.medidas.length) return paso(2, t('pron.sem_paso2'), note(t('pron.sem_sin_medidas'), 'warn'));
  let turno = 0;
  let dimensionesPropias = false;              // las eligió la persona: ya no se le cambian solas
  const aviso = el('div', { role: 'status' });
  // Lo que se armó con otra elección ya no vale: el paso 3 se va hasta volver a armarlo.
  const cambio = () => {
    turno += 1;
    clear(aviso);
    if (totalEsPromedio(e, op)) aviso.append(note(con(t('pron.sem_no_suma'), { medida: nombreDe(e.medida) }), 'warn'));
    alCambiar();
  };
  const meses = el('input', { type: 'number', min: MESES_MIN, max: MESES_MAX, value: e.meses });
  meses.onchange = () => {
    e.meses = Math.max(MESES_MIN, Math.min(MESES_MAX, Math.round(Number(meses.value)) || MESES_POR_DEFECTO));
    meses.value = String(e.meses);
    cambio();
  };
  const abren = el('div');
  const pintarDimensiones = () => clear(abren).append(campo(`${t('pron.sem_dimensiones')} (${t('common.optional')})`,
    varios(op.columnas, e.dimensiones, () => { dimensionesPropias = true; cambio(); }, t('pron.sem_dimensiones')), t('pron.sem_dimensiones_ayuda')));
  // La medida elegida no puede explicarse a sí misma: sale de la lista de las que explican.
  const explican = el('div');
  const pintarExplicativas = () => {
    e.explicativas.delete(e.medida);
    clear(explican).append(campo(`${t('pron.sem_explicativas')} (${t('common.optional')})`,
      varios(op.medidas.filter(([v]) => v !== e.medida), e.explicativas, cambio, t('pron.sem_explicativas'))));
  };
  const elegirMedida = (v) => {
    e.medida = v;
    if (!dimensionesPropias) { e.dimensiones = dimensionesDeEntrada(modelo, op, v); pintarDimensiones(); }
    pintarExplicativas();
    cambio();
  };
  pintarDimensiones();
  pintarExplicativas();
  const boton = el('button', { type: 'button', class: 'btn' }, t('pron.sem_ver_dax'));
  boton.onclick = async () => {
    const pedida = turno;
    boton.disabled = true;
    try {
      const r = await api.post('/api/modelo-semantico/consulta', cuerpoConsulta(e));
      if (pedida === turno) alConsultar(consultaLista(r, e, op));
    } catch (err) { fail(err); } finally { boton.disabled = false; }
  };
  return paso(2, t('pron.sem_paso2'),
    ...(modelo.avisos || []).map((a) => note(a, 'warn')),
    el('div', { class: 'grid grid-3' },
      campo(t('pron.sem_fecha'), lista(op.fechas, e.fecha, (v) => { e.fecha = v; cambio(); }, t('pron.sem_fecha'))),
      campo(t('pron.sem_medida'), lista(op.medidas, e.medida, elegirMedida, t('pron.sem_medida'))),
      campo(t('pron.sem_meses'), meses)),
    abren, aviso, explican, boton);
}

/* ── paso 3: el DAX y cómo ejecutarlo ────────────────────────────────────── */
async function copiar(texto) {
  try { await navigator.clipboard.writeText(texto); toast(t('common.copied'), 'ok'); } catch { toast(t('pron.sem_copiar_mano'), 'warn'); }
}

function viaRest() {
  const area = el('input', { type: 'text', autocomplete: 'off', placeholder: '00000000-0000-0000-0000-000000000000' });
  const modelo = el('input', { type: 'text', autocomplete: 'off', placeholder: '00000000-0000-0000-0000-000000000000' });
  const token = el('input', { type: 'password', autocomplete: 'off', spellcheck: 'false' });
  return {
    nodo: el('div', {}, el('div', { class: 'grid grid-3' }, campo(t('pron.sem_area'), area, t('pron.sem_area_ayuda')),
      campo(t('pron.sem_modelo'), modelo, t('pron.sem_modelo_ayuda')), campo(t('pron.sem_token'), token, t('pron.sem_token_ayuda')))),
    /** Devuelve lo cargado y vacía el token en el mismo paso. */
    tomar() {
      const datos = { via: 'rest', area_id: area.value.trim() || null, modelo_id: modelo.value.trim() || null, token: token.value || null, connector_id: null };
      token.value = '';
      return datos;
    },
    falta: () => (modelo.value.trim() && token.value ? null : t('pron.sem_falta_rest')),
  };
}

function viaConector(ir) {
  const nodo = el('div', {}, el('span', { class: 'spinner' }));
  let elegido = null;
  api.get('/api/connections').then(({ connections }) => {
    // Sólo Analysis Services ejecuta DAX: los conectores SQL no sirven para esta consulta.
    const utiles = connections.filter((x) => x.engine === 'aas');
    clear(nodo);
    if (!utiles.length) {
      nodo.append(note(t('pron.sem_sin_conector')), el('button', { type: 'button', class: 'btn btn-sm', text: t('nav.data'), onClick: () => ir('data') }));
      return;
    }
    elegido = utiles[0].id;
    nodo.append(campo(t('pron.sem_conector'), lista(utiles.map((x) => [x.id, x.label || x.database || x.host || x.id]), elegido, (v) => { elegido = v; }, t('pron.sem_conector'))));
  }).catch((err) => { clear(nodo).append(note(fail(err), 'bad')); });
  return { nodo, tomar: () => ({ via: 'conector', area_id: null, modelo_id: null, token: null, connector_id: elegido }), falta: () => (elegido ? null : t('pron.sem_sin_conector')) };
}

function pasoTraer(consulta, modelo, { ir, alTraer, ocupar }) {
  const nombre = el('input', { type: 'text', value: modelo.nombre || '' });
  const hueco = el('div');
  const job = jobPanel();
  job.root.classList.add('hidden');
  const traer = el('button', { type: 'button', class: 'btn btn-primary' }, icon('download', 15), t('pron.sem_traer'));
  let via = null;
  const elegir = (v) => {
    via = v === 'rest' ? viaRest() : viaConector(ir);
    clear(hueco).append(via.nodo);
  };
  elegir('rest');
  traer.onclick = async () => {
    const falta = via.falta();
    if (falta) { toast(falta, 'warn'); return; }
    traer.disabled = true;
    ocupar(true);
    job.root.classList.remove('hidden');
    job.reset();
    try {
      const r = await api.runJob('/api/modelo-semantico/traer', { ...via.tomar(), dax: consulta.dax,
        nombre: nombre.value.trim() || modelo.nombre, no_suman: consulta.no_suman }, (j) => job.update(j));
      audio.beep('done');
      toast(`${entero(r.filas)} ${t('common.rows')}`, 'ok', t('common.success'));
      await store.refreshDatasets();
      await store.elegirDataset(r.dataset_id);
      alTraer(r.dataset_id);
    } catch (err) { fail(err); } finally { traer.disabled = false; ocupar(false); }
  };
  return paso(3, t('pron.sem_paso3'),
    el('p', { class: 'hint', text: t('pron.sem_dax_ayuda') }),
    el('pre', { class: 'code pron-dax', tabindex: 0, text: consulta.dax }),
    el('div', { class: 'row mb-2 mt-1' }, el('button', { type: 'button', class: 'btn btn-sm', onClick: () => copiar(consulta.dax) }, t('pron.sem_copiar')),
      el('span', { class: 'small muted', text: con(t('pron.sem_columnas'), { columnas: consulta.nombres.join(' · ') }) })),
    el('div', { class: 'field' }, el('label', { text: t('pron.sem_via') }), segmento([['rest', t('pron.sem_via_rest')], ['conector', t('pron.sem_via_conector')]], 'rest', elegir, t('pron.sem_via'))),
    hueco, campo(t('pron.sem_nombre'), nombre), el('div', { class: 'row mb-1' }, traer), job.root);
}

export function modeloSemantico({ ir, alTraer, abierto = false }) {
  const p2 = el('div');
  const p3 = el('div');
  const alCambiar = () => clear(p3);
  const p1 = pasoArchivo((modelo) => {
    clear(p3);
    clear(p2).append(pasoEleccion(modelo, { alCambiar, alConsultar: (consulta) => clear(p3).append(pasoTraer(consulta, modelo, { ir, alTraer, ocupar })) }));
  });
  // Mientras se traen los datos, lo que los define no se puede cambiar.
  const ocupar = (si) => [p1, p2].forEach((n) => { n.inert = si; n.classList.toggle('pron-quieto', si); });
  return el('details', { class: 'pron-semantico', open: abierto },
    el('summary', {}, icon('db', 15), el('span', { text: t('pron.sem_titulo') })),
    el('p', { class: 'hint', text: t('pron.sem_lead') }), p1, p2, p3);
}

export const sinDatos = (acciones) => el('div', {}, emptyState(t('errors.no_dataset'), t('pron.sin_datos')), el('div', { class: 'card' }, modeloSemantico({ ...acciones, abierto: true })));
