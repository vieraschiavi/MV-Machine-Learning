/**
 * Piezas chicas que comparten los módulos del tablero de pronóstico: formato de
 * números y meses, el panel con su «cómo se lee», el globo y las muestras de la
 * leyenda. Todo lo que viene del servidor entra al DOM como texto, nunca como HTML.
 */
import { t, lang, locale } from '../../i18n.js';
import { el, clear, icon } from '../../ui.js';

const NS = 'http://www.w3.org/2000/svg';
export const VACIO = '—';
export const esNum = (v) => typeof v === 'number' && Number.isFinite(v);

export function svgEl(tag, attrs = {}, ...hijos) {
  const n = document.createElementNS(NS, tag);
  Object.entries(attrs).forEach(([k, v]) => { if (v != null) n.setAttribute(k, v); });
  hijos.forEach((h) => { if (h != null) n.append(h); });
  return n;
}

/** Reemplaza {claves} en un texto traducido. */
export const con = (texto, valores = {}) => Object.entries(valores)
  .reduce((acc, [k, v]) => acc.split(`{${k}}`).join(String(v)), texto);

export const nMeses = (n) => con(t(n === 1 ? 'pron.un_mes' : 'pron.n_meses'), { n });

/* ── números ─────────────────────────────────────────────────────────────── */
const FORMATOS = new Map();
function formato(opciones) {
  const clave = `${locale()}|${JSON.stringify(opciones)}`;
  if (!FORMATOS.has(clave)) FORMATOS.set(clave, new Intl.NumberFormat(locale(), opciones));
  return FORMATOS.get(clave);
}

/** Los porcentajes del contrato vienen en puntos: 12.5 es 12,5 %. En castellano el signo va
 * separado, igual que en los textos que escribe el servidor. */
export const porcentaje = (v, { signo = false, min = 0, max = 1 } = {}) => (esNum(v)
  ? `${formato({ minimumFractionDigits: min, maximumFractionDigits: max,
    signDisplay: signo ? 'exceptZero' : 'auto' }).format(v)}${lang() === 'es' ? '\u00a0' : ''}%` : VACIO);

/** «suma de ventas»: cómo se juntaron las filas de cada mes. */
export const queSeProyecta = (columna, agregacion) => con(t(`pron.agg_${agregacion}`, '{valor}'), { valor: columna });

export const decimal = (v, d = 2, signo = false) => (esNum(v)
  ? formato({ minimumFractionDigits: d, maximumFractionDigits: d,
    signDisplay: signo ? 'exceptZero' : 'auto' }).format(v) : VACIO);

export const entero = (v) => decimal(v, 0);

/**
 * Un solo criterio de decimales por resultado: si la serie vale miles, los
 * decimales son ruido; si vale centésimos, sin ellos todo se lee «0».
 */
export function formatoDe(valores, enteros = false) {
  const tope = Math.max(0, ...valores.filter(esNum).map(Math.abs));
  const d = tope >= 1000 || (enteros && tope >= 10) ? 0 : (tope >= 100 ? 1 : (tope >= 1 ? 2 : 3));
  const compacto = (v, max) => formato({ notation: 'compact', maximumFractionDigits: max }).format(v);
  return {
    valor: (v) => decimal(v, d),
    firmado: (v) => decimal(v, d, true),
    corto: (v) => (esNum(v) && Math.abs(v) >= 1e6 ? compacto(v, 1) : decimal(v, d)),
    eje: (v, paso = 1) => {
      if (tope >= 1e6) return compacto(v, 1);
      return decimal(v, paso >= 1 ? 0 : Math.min(4, Math.ceil(-Math.log10(paso))));
    },
  };
}

/* ── meses («aaaa-mm-01») ────────────────────────────────────────────────── */
const aFecha = (p) => new Date(Date.UTC(Number(p.slice(0, 4)), Number(p.slice(5, 7)) - 1, 1));
const MESES = new Map();
function fechaCon(fecha, opciones) {
  const clave = `${locale()}|${JSON.stringify(opciones)}`;
  if (!MESES.has(clave)) {
    MESES.set(clave, new Intl.DateTimeFormat(locale(), { ...opciones, timeZone: 'UTC' }));
  }
  return MESES.get(clave).format(fecha);
}
export const esMes = (p) => typeof p === 'string' && /^\d{4}-\d{2}/.test(p);
export const mes = (p) => (esMes(p) ? fechaCon(aFecha(p), { month: 'short', year: 'numeric' }) : VACIO);
export const mesLargo = (p) => (esMes(p) ? fechaCon(aFecha(p), { month: 'long', year: 'numeric' }) : VACIO);
export const nombreMes = (i, month = 'short') => fechaCon(new Date(Date.UTC(2024, i, 1)), { month });
export const anio = (p) => Number(p.slice(0, 4));
export const nroMes = (p) => Number(p.slice(5, 7));
export function sumarMeses(p, n) {
  const f = aFecha(p);
  f.setUTCMonth(f.getUTCMonth() + n);
  return `${f.getUTCFullYear()}-${String(f.getUTCMonth() + 1).padStart(2, '0')}-01`;
}

/* ── iconos que ui.js no tiene ───────────────────────────────────────────── */
const TRAZOS = {
  sube: 'M12 19V5M6 11l6-6 6 6',
  baja: 'M12 5v14M6 13l6 6 6-6',
  igual: 'M5 12h14',
  mixta: 'M8 20V5M4 9l4-4 4 4M16 4v15M12 15l4 4 4-4',
};
export function flecha(nombre, tam = 13) {
  return svgEl('svg', { viewBox: '0 0 24 24', width: tam, height: tam, fill: 'none',
    stroke: 'currentColor', 'stroke-width': 2.2, 'stroke-linecap': 'round',
    'stroke-linejoin': 'round', 'aria-hidden': 'true' },
  svgEl('path', { d: TRAZOS[nombre] || TRAZOS.igual }));
}

/** Variación con flecha y signo. Sin verde ni rojo: que suba no siempre es bueno. */
export function variacion(v, texto = '') {
  const dir = !esNum(v) || Math.abs(v) < 0.05 ? 'igual' : (v > 0 ? 'sube' : 'baja');
  return el('span', { class: 'pron-var' }, esNum(v) ? flecha(dir) : null,
    el('b', { text: porcentaje(v, { signo: true }) }), texto ? el('span', { text: texto }) : null);
}

export const ICONO_NIVEL = { ok: 'check', revisar: 'warn', alerta: 'warn', info: 'info' };
export const CLASE_NIVEL = { ok: 'ok', revisar: 'warn', alerta: 'bad', info: '' };
const NIVEL_CLASE = { ALTA: 'ok', MEDIA: 'revisar', BAJA: 'alerta', NO_PROYECTABLE: 'alerta' };

/** La clase de calidad: siempre con ícono y palabra, nunca sólo el color. */
export function sello(clase, nivel = NIVEL_CLASE[clase]) {
  return el('span', { class: `badge ${CLASE_NIVEL[nivel] || ''} pron-sello` },
    icon(ICONO_NIVEL[nivel] || 'info', 12), t(`pron.clase_${String(clase).toLowerCase()}`, clase));
}

/* ── muestras de leyenda: la misma clase CSS que usa el gráfico ──────────── */
const RECTAS = { real: 'pron-l-real', pasado: 'pron-l-pasado', futuro: 'pron-l-futuro',
  extra: 'pron-l-extra', ingenuo: 'pron-l-ingenuo', modelo: 'pron-l-modelo', gris: 'pron-l-gris',
  tendencia: 'pron-l-tendencia' };
let serial = 0;
export function rayado(svg) {
  serial += 1;
  const id = `pron-rayas-${serial}`;
  svg.appendChild(svgEl('defs', {}, svgEl('pattern', { id, width: 5, height: 5,
    patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' },
  svgEl('rect', { width: 5, height: 5, class: 'pron-raya-fondo' }),
  svgEl('rect', { width: 2, height: 5, class: 'pron-raya' }))));
  return `url(#${id})`;
}
export function muestra(tipo) {
  const svg = svgEl('svg', { class: 'pron-muestra', width: 20, height: 12, 'aria-hidden': 'true' });
  if (RECTAS[tipo]) {
    svg.appendChild(svgEl('line', { class: RECTAS[tipo], x1: 1, x2: 19, y1: 6, y2: 6 }));
    if (tipo === 'futuro') svg.appendChild(svgEl('circle', { class: 'pron-punto-futuro', cx: 10, cy: 6, r: 2.6 }));
  } else if (tipo === 'bigote') {
    svg.appendChild(svgEl('path', { class: 'pron-bigote', d: 'M10,1V11M6,1h8M6,11h8' }));
  } else if (tipo === 'corregido') {
    svg.appendChild(svgEl('rect', { class: 'pron-corregido', x: 6.5, y: 2.5, width: 7, height: 7, transform: 'rotate(45 10 6)' }));
  } else if (tipo === 'ensayo' || tipo === 'ensayo-elegido') {
    svg.appendChild(svgEl('circle', { class: `pron-${tipo}`, cx: 10, cy: 6, r: tipo === 'ensayo' ? 4.5 : 5 }));
  } else {
    const r = svgEl('rect', { class: `pron-r-${tipo}`, x: 3, y: 1, width: 14, height: 10, rx: 2 });
    if (tipo === 'barra-proy') r.setAttribute('style', `fill:${rayado(svg)}`);
    svg.appendChild(r);
  }
  return svg;
}
export const leyenda = (items) => el('div', { class: 'pron-leyenda' },
  ...items.filter(Boolean).map(([tipo, texto]) => el('span', {}, muestra(tipo), texto)));

/* ── globo: uno solo para toda la página ─────────────────────────────────── */
let nodoGlobo = null;
export const globo = {
  mostrar(x, y, contenido) {
    if (!nodoGlobo) {
      nodoGlobo = el('div', { class: 'pron-globo', role: 'tooltip', 'aria-live': 'polite' });
      window.addEventListener('scroll', () => globo.ocultar(), { passive: true, capture: true });
      window.addEventListener('hashchange', () => globo.ocultar());
    }
    if (!nodoGlobo.isConnected) document.body.appendChild(nodoGlobo);
    clear(nodoGlobo).append(...[].concat(contenido).filter(Boolean));
    nodoGlobo.classList.add('visible');
    const { offsetWidth: w, offsetHeight: h } = nodoGlobo;
    const izq = x + 16 + w > window.innerWidth - 8 ? x - 16 - w : x + 16;
    nodoGlobo.style.left = `${Math.max(8, Math.min(izq, window.innerWidth - w - 8))}px`;
    nodoGlobo.style.top = `${Math.max(8, Math.min(y - h - 12, window.innerHeight - h - 8))}px`;
  },
  ocultar() { nodoGlobo?.classList.remove('visible'); },
};

/** El contenido de un globo: el número manda y el nombre acompaña. */
export function ficha(titulo, filas = [], pie = null) {
  return [
    el('div', { class: 'pron-globo-titulo', text: titulo }),
    ...filas.filter(Boolean).map(([tipo, valor, texto]) => el('div', { class: 'pron-globo-fila' },
      tipo ? muestra(tipo) : null, el('b', { text: valor }), el('span', { text: texto }))),
    pie ? el('div', { class: 'pron-globo-pie', text: pie }) : null,
  ];
}

/** Le pone globo a un nodo HTML: con el puntero y con el foco del teclado. */
export function conGlobo(nodo, contenido) {
  nodo.tabIndex = 0;
  nodo.addEventListener('pointermove', (e) => globo.mostrar(e.clientX, e.clientY, contenido()));
  nodo.addEventListener('pointerleave', () => globo.ocultar());
  nodo.addEventListener('focus', () => {
    const r = nodo.getBoundingClientRect();
    if (nodo.matches(':focus-visible')) globo.mostrar(r.left + r.width / 2, r.top, contenido());
  });
  nodo.addEventListener('blur', () => globo.ocultar());
  return nodo;
}

/* ── panel ───────────────────────────────────────────────────────────────── */
/** «Ver los números»: la tabla que respalda un gráfico, armada recién al abrirla. */
export function verNumeros(armar) {
  const d = el('details', { class: 'pron-numeros' }, el('summary', { text: t('pron.ver_numeros') }));
  d.addEventListener('toggle', () => {
    if (d.open && d.childElementCount === 1) d.appendChild(armar());
  });
  return d;
}

export function panel({ titulo, leer, extra = null, cuerpo = [], numeros = null, clase = '' }) {
  return el('section', { class: `card pron-panel ${clase}`.trim() },
    el('div', { class: 'pron-panel-cabeza' },
      el('div', { class: 'pron-panel-titulo' }, el('h3', { text: titulo }),
        el('p', { class: 'pron-leer', text: leer })),
      extra),
    ...[].concat(cuerpo),
    numeros ? verNumeros(numeros) : null);
}

/** Botones de opción excluyente (`.seg`), con el estado dicho también a lectores de pantalla. */
export function segmento(opciones, valor, alElegir, etiqueta = '') {
  const caja = el('div', { class: 'seg', role: 'group', 'aria-label': etiqueta });
  opciones.forEach(([v, texto]) => {
    const b = el('button', { type: 'button', text: texto, 'aria-pressed': String(v === valor),
      class: v === valor ? 'active' : '' });
    b.onclick = () => {
      [...caja.children].forEach((x) => {
        x.classList.toggle('active', x === b);
        x.setAttribute('aria-pressed', String(x === b));
      });
      alElegir(v);
    };
    caja.appendChild(b);
  });
  return caja;
}

export const chipsParametros = (h) => {
  const pares = Object.entries(h || {});
  return el('div', { class: 'pron-chips' }, ...pares.map(([k, v]) => el('code', {
    text: `${k} = ${esNum(v) ? formato({ maximumSignificantDigits: 4 }).format(v) : String(v ?? VACIO)}` })));
};
