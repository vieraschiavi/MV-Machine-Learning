/**
 * El lienzo de los gráficos del pronóstico.
 *
 * Se dibuja a la medida real del panel —una unidad es un píxel— y se vuelve a
 * dibujar cuando el panel cambia de ancho. Así la letra mide lo mismo en un
 * monitor y en un teléfono, y cada gráfico decide cuántas etiquetas le entran.
 */
import { el, clear } from '../../ui.js';
import { globo, svgEl } from './comun.js';

export function lienzo(dibujar, { alto = 240, etiqueta = '' } = {}) {
  const caja = el('div', { class: 'pron-lienzo' });
  let ancho = 0;
  const pintar = () => {
    const w = Math.floor(caja.clientWidth);
    if (w < 60 || w === ancho) return;
    ancho = w;
    const h = typeof alto === 'function' ? alto(w) : alto;
    const svg = svgEl('svg', { class: 'pron-svg', width: w, height: h, viewBox: `0 0 ${w} ${h}`,
      role: 'img', 'aria-label': etiqueta });
    clear(caja).appendChild(svg);
    dibujar({ svg, w, h });
  };
  new ResizeObserver(pintar).observe(caja);
  return caja;
}

/* ── medidas de texto ────────────────────────────────────────────────────── */
let regla = null;
export function anchoTexto(texto, px = 11, peso = 400) {
  if (!regla) regla = document.createElement('canvas').getContext('2d');
  regla.font = `${peso} ${px}px ${getComputedStyle(document.body).fontFamily}`;
  // Los ejes usan cifras de ancho fijo: un 1 ocupa lo mismo que un 0.
  return regla.measureText(String(texto).replace(/\d/g, '0')).width;
}
export function recortar(texto, maximo, px = 11) {
  let s = String(texto);
  if (anchoTexto(s, px) <= maximo) return s;
  while (s.length > 1 && anchoTexto(`${s}…`, px) > maximo) s = s.slice(0, -1);
  return `${s.trimEnd()}…`;
}

/* ── escalas ─────────────────────────────────────────────────────────────── */
export function escala(d0, d1, r0, r1) {
  const k = (r1 - r0) / ((d1 - d0) || 1);
  return (v) => r0 + (v - d0) * k;
}

/** Marcas redondas (1, 2, 2,5 o 5 por potencia de diez) que cubren el rango. */
export function marcas(min, max, n = 5) {
  if (min === max) { const d = Math.abs(min) || 1; return marcas(min - d / 2, max + d / 2, n); }
  const bruto = (max - min) / n;
  const base = 10 ** Math.floor(Math.log10(bruto));
  const paso = base * [1, 2, 2.5, 5, 10].find((k) => k * base >= bruto - 1e-12);
  const desde = Math.floor(min / paso + 1e-9) * paso;
  const hasta = Math.ceil(max / paso - 1e-9) * paso;
  const cuantas = Math.round((hasta - desde) / paso);
  return { min: desde, max: hasta, paso,
    valores: Array.from({ length: cuantas + 1 }, (_, i) => Number((desde + i * paso).toPrecision(12))) };
}

export function texto(svg, contenido, x, y, { ancla = 'start', clase = '', px = 11, rotar = null } = {}) {
  const n = svgEl('text', { x, y, 'text-anchor': ancla, class: clase, 'font-size': px,
    transform: rotar == null ? null : `rotate(${rotar} ${x} ${y})` });
  n.textContent = contenido;
  svg.appendChild(n);
  return n;
}

/** Eje vertical: líneas finas y su valor. Devuelve cuánto margen izquierdo ocupa. */
export const margenEje = (rotulos, px = 11) => Math.ceil(Math.max(...rotulos.map((r) => anchoTexto(r, px)), 8)) + 10;
export function ejeY(svg, y, m, fmt, x0, x1, base = null) {
  m.valores.forEach((v) => {
    svg.appendChild(svgEl('line', { class: v === base ? 'pron-base' : 'pron-malla', x1: x0, x2: x1, y1: y(v), y2: y(v) }));
    texto(svg, fmt(v, m.paso), x0 - 8, y(v) + 4, { ancla: 'end', clase: 'pron-eje' });
  });
}

/* ── trazos que respetan los huecos ──────────────────────────────────────── */
export function tramos(puntos) {
  const out = [];
  let actual = [];
  puntos.forEach((p) => {
    if (p) { actual.push(p); return; }
    if (actual.length) out.push(actual);
    actual = [];
  });
  if (actual.length) out.push(actual);
  return out;
}
const f1 = (n) => n.toFixed(1);
export function trazar(svg, puntos, clase) {
  const d = tramos(puntos).map((tr) => (tr.length === 1 ? `M${f1(tr[0][0])},${f1(tr[0][1])}h0.01`
    : `M${tr.map((p) => `${f1(p[0])},${f1(p[1])}`).join('L')}`)).join('');
  if (d) svg.appendChild(svgEl('path', { class: clase, d }));
}
/** Banda entre dos líneas; cada punto es [x, yArriba, yAbajo] o null. */
export function banda(svg, puntos, clase) {
  tramos(puntos).filter((tr) => tr.length > 1).forEach((tr) => {
    const ida = tr.map((p) => `${f1(p[0])},${f1(p[1])}`);
    const vuelta = [...tr].reverse().map((p) => `${f1(p[0])},${f1(p[2])}`);
    svg.appendChild(svgEl('path', { class: clase, d: `M${[...ida, ...vuelta].join('L')}Z` }));
  });
}

/** Columna con la punta redondeada y la base recta. `y0` es la base. */
export function columna(x, ancho, y0, y1, radio = 4) {
  const r = Math.min(radio, ancho / 2, Math.abs(y0 - y1));
  const s = y1 <= y0 ? 1 : -1;
  return `M${f1(x)},${f1(y0)}V${f1(y1 + s * r)}Q${f1(x)},${f1(y1)} ${f1(x + r)},${f1(y1)}`
    + `H${f1(x + ancho - r)}Q${f1(x + ancho)},${f1(y1)} ${f1(x + ancho)},${f1(y1 + s * r)}V${f1(y0)}Z`;
}
/** Barra horizontal con la punta redondeada; crece desde `x0`. */
export function barra(x0, x1, y, alto, radio = 4) {
  const r = Math.min(radio, alto / 2, Math.abs(x1 - x0));
  const s = x1 >= x0 ? 1 : -1;
  return `M${f1(x0)},${f1(y)}H${f1(x1 - s * r)}Q${f1(x1)},${f1(y)} ${f1(x1)},${f1(y + r)}`
    + `V${f1(y + alto - r)}Q${f1(x1)},${f1(y + alto)} ${f1(x1 - s * r)},${f1(y + alto)}H${f1(x0)}Z`;
}

/* ── exploración con puntero, dedo y teclado ─────────────────────────────── */
/**
 * `marcasDe` son los puntos que se pueden mirar: {x, y, ficha(), caja?, nodo?}.
 * Con `porX` gana el más cercano en horizontal (cursor); si no, el que contiene
 * al puntero o el más cercano a menos de 26 px.
 */
export function explorar({ svg }, puntos, { porX = false, alEnfocar = null } = {}) {
  if (!puntos.length) return;
  let activo = -1;
  const enfocar = (i, clienteX = null, clienteY = null) => {
    if (activo >= 0) puntos[activo].nodo?.classList.remove('activa');
    activo = i;
    if (i < 0) { globo.ocultar(); alEnfocar?.(null); return; }
    const p = puntos[i];
    p.nodo?.classList.add('activa');
    alEnfocar?.(p);
    const r = svg.getBoundingClientRect();
    globo.mostrar(clienteX ?? r.left + p.x, clienteY ?? r.top + p.y, p.ficha());
  };
  const buscar = (x, y) => {
    let mejor = -1;
    let distancia = porX ? Infinity : 26;
    puntos.forEach((p, i) => {
      const c = p.caja;
      const adentro = c && x >= c[0] && x <= c[0] + c[2] && y >= c[1] && y <= c[1] + c[3];
      const d = porX ? Math.abs(p.x - x) : (adentro ? -1 : Math.hypot(p.x - x, p.y - y));
      if (d < distancia) { distancia = d; mejor = i; }
    });
    return mejor;
  };
  const mover = (e) => {
    const r = svg.getBoundingClientRect();
    enfocar(buscar(e.clientX - r.left, e.clientY - r.top), e.clientX, e.clientY);
  };
  svg.addEventListener('pointermove', mover);
  svg.addEventListener('pointerdown', mover);
  svg.addEventListener('pointerleave', () => enfocar(-1));
  svg.addEventListener('blur', () => enfocar(-1));
  svg.setAttribute('tabindex', '0');
  svg.addEventListener('keydown', (e) => {
    const n = puntos.length;
    const destino = { ArrowRight: activo + 1, ArrowDown: activo + 1, ArrowLeft: activo - 1,
      ArrowUp: activo - 1, Home: 0, End: n - 1 }[e.key];
    if (e.key === 'Escape') { enfocar(-1); return; }
    if (destino == null) return;
    e.preventDefault();
    enfocar(Math.max(0, Math.min(n - 1, destino)));
  });
}
