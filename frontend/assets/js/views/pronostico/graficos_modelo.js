/** Los gráficos que muestran cómo se midió y se eligió el modelo. */
import { t } from '../../i18n.js';
import { con, esNum, ficha, leyenda, mes, mesLargo, nMeses, porcentaje, svgEl } from './comun.js';
import { anchoTexto, ejeY, escala, explorar, lienzo, marcas, margenEje, recortar, texto,
  trazar } from './lienzo.js';

const pct = (v) => porcentaje(v);

/**
 * El error del modelo contra el de repetir el año anterior, sobre un eje común.
 * Arranca en cero: acá lo que se compara es el tamaño del error.
 */
function dibujarErrores({ svg, w, h }, filas, { rotuloX, tituloFicha, pieFicha, ciegoDesde = -1, notaX = '' }) {
  const valores = filas.flatMap((p) => [p.wmape, p.wmape_ingenuo]).filter(esNum);
  const m = marcas(0, Math.max(...valores, 1), 4);
  const x0 = margenEje(m.valores.map(pct));
  const yAbajo = h - (notaX ? 40 : 26);
  const y = escala(m.min, m.max, yAbajo, 22);
  const margen = filas.length > 1 ? 10 : (w - x0) / 2;
  const x = escala(0, Math.max(filas.length - 1, 1), x0 + margen, w - 14);
  if (ciegoDesde >= 0) {
    const desde = ciegoDesde ? (x(ciegoDesde) + x(ciegoDesde - 1)) / 2 : x0;
    svg.appendChild(svgEl('rect', { class: 'pron-zona-ciega', x: desde, y: 22, width: w - desde, height: yAbajo - 22 }));
    if (anchoTexto(t('pron.zona_ciega'), 11, 600) + 8 < w - desde) texto(svg, t('pron.zona_ciega'), desde + 5, 15, { clase: 'pron-rotulo' });
  }
  ejeY(svg, y, m, pct, x0, w, 0);
  const largo = Math.max(...filas.map((p) => anchoTexto(rotuloX(p)))) + 12;
  const cada = Math.max(1, Math.ceil((largo * filas.length) / Math.max(w - x0, 1)));
  filas.forEach((p, i) => {
    if ((filas.length - 1 - i) % cada) return;
    const fin = i === filas.length - 1 && filas.length > 1;
    texto(svg, rotuloX(p), fin ? w : x(i), yAbajo + 17, { ancla: fin ? 'end' : 'middle', clase: 'pron-eje' });
  });
  if (notaX) texto(svg, notaX, (x0 + w) / 2, h - 4, { ancla: 'middle', clase: 'pron-eje pron-tenue' });
  const pt = (i, v) => (esNum(v) ? [x(i), y(v)] : null);
  trazar(svg, filas.map((p, i) => pt(i, p.wmape_ingenuo)), 'pron-l-ingenuo');
  trazar(svg, filas.map((p, i) => pt(i, p.wmape)), 'pron-l-modelo');
  if (x(1) - x(0) > 14) filas.forEach((p, i) => { if (esNum(p.wmape)) svg.appendChild(svgEl('circle', { class: 'pron-punto-modelo', cx: x(i), cy: y(p.wmape), r: 3 })); });
  const cursor = svgEl('line', { class: 'pron-cursor', y1: 22, y2: yAbajo });
  svg.appendChild(cursor);
  explorar({ svg }, filas.map((p, i) => ({ x: x(i), y: y(p.wmape ?? 0), ficha: () => ficha(tituloFicha(p), [
    ['modelo', pct(p.wmape), t('pron.error_modelo')],
    ['ingenuo', pct(p.wmape_ingenuo), t('pron.error_ingenuo')],
  ], pieFicha(p)) })), { porX: true, alEnfocar: (p) => {
    cursor.classList.toggle('visible', Boolean(p));
    if (p) { cursor.setAttribute('x1', p.x); cursor.setAttribute('x2', p.x); }
  } });
}

const leyendaErrores = () => leyenda([['modelo', t('pron.error_modelo')], ['ingenuo', t('pron.error_ingenuo')]]);

export const errorPorAnticipacion = (filas) => [leyendaErrores(), lienzo((c) => dibujarErrores(c, filas, {
  rotuloX: (p) => String(p.meses_adelante), notaX: t('pron.meses_adelante'),
  tituloFicha: (p) => con(t('pron.n_adelante'), { m: nMeses(p.meses_adelante) }),
  pieFicha: (p) => con(t('pron.medido_n'), { n: p.n }),
}), { alto: 250, etiqueta: t('pron.g_horizonte') })];

export const errorPorCorte = (cortes) => [leyendaErrores(), lienzo((c) => dibujarErrores(c, cortes, {
  rotuloX: (p) => mes(p.corte), ciegoDesde: cortes.findIndex((p) => p.tramo === 'holdout'),
  tituloFicha: (p) => con(t('pron.parado_en'), { mes: mesLargo(p.corte) }),
  pieFicha: (p) => t(p.tramo === 'holdout' ? 'pron.corte_ciego' : 'pron.corte_seleccion'),
}), { alto: 250, etiqueta: t('pron.g_cortes') })];

/* ── búsqueda de hiperparámetros: una fila por modelo, un punto por prueba ── */
/** Reparte los puntos en vertical para que no se tapen (enjambre). */
export function repartir(puntos, r, limite) {
  const puestos = [];
  return [...puntos].sort((a, b) => a.x - b.x).map((p) => {
    for (let k = 0; k <= limite * 2; k += 1) {
      const dy = (k % 2 ? 1 : -1) * Math.ceil(k / 2) * (r * 0.9);
      const libre = puestos.every((q) => Math.abs(q.x - p.x) >= r * 2 || Math.hypot(q.x - p.x, q.dy - dy) >= r * 2 - 0.5);
      if (libre && Math.abs(dy) <= limite) { const q = { ...p, dy }; puestos.push(q); return q; }
    }
    // No entra sin taparse: va donde menos tapa, en vez de apilarse todo en el medio.
    const lejos = (dy) => Math.min(...puestos.map((q) => Math.hypot(q.x - p.x, q.dy - dy)));
    const pasos = Array.from({ length: 13 }, (_, i) => limite * (i / 6 - 1));
    const q = { ...p, dy: pasos.reduce((a, b) => (lejos(b) > lejos(a) + 0.01 ? b : a), 0) };
    puestos.push(q);
    return q;
  });
}

const resumenParametros = (h) => Object.entries(h || {}).slice(0, 6)
  .map(([k, v]) => [null, typeof v === 'number' ? String(Number(v.toPrecision(4))) : String(v), k]);

export function ensayos(lista) {
  const medidos = lista.filter((e) => esNum(e.wmape));
  const modelos = [...new Set(medidos.map((e) => e.modelo))];
  const alto = (w) => 30 + modelos.length * (modelos.length === 1 ? 130 : 66) + (w < 560 ? modelos.length * 14 : 0);
  return [
    leyenda([['ensayo', t('pron.ensayo')], ['ensayo-elegido', t('pron.ensayo_elegido')]]),
    lienzo(({ svg, w, h }) => {
      const angosto = w < 560;
      const x0 = angosto ? 6 : Math.min(190, Math.max(...modelos.map((m) => anchoTexto(m, 12))) + 14);
      const errores = medidos.map((e) => e.wmape);
      const m = marcas(Math.min(...errores), Math.max(...errores), angosto ? 4 : 6);
      const x = escala(m.min, m.max, x0 + 10, w - Math.max(16, anchoTexto(pct(m.max)) / 2 + 3));
      const fila = (h - 26) / modelos.length;
      m.valores.forEach((v) => {
        svg.appendChild(svgEl('line', { class: 'pron-malla', x1: x(v), x2: x(v), y1: 4, y2: h - 26 }));
        texto(svg, pct(v), x(v), h - 8, { ancla: 'middle', clase: 'pron-eje' });
      });
      const puntos = modelos.flatMap((modelo, i) => {
        const cy = fila * (i + 0.5) + (angosto ? 8 : 0);
        texto(svg, angosto ? modelo : recortar(modelo, x0 - 12, 12), angosto ? 4 : x0 - 8, angosto ? fila * i + 14 : cy + 4,
          { ancla: angosto ? 'start' : 'end', clase: 'pron-fila', px: 12 });
        const propios = medidos.filter((e) => e.modelo === modelo).map((e) => ({ e, x: x(e.wmape) }));
        const radio = propios.length > 24 ? 3.6 : 5;
        // El elegido va último: queda dibujado encima de los demás.
        const puestos = repartir(propios, radio + 0.5, fila / 2 - (angosto ? 16 : 8)).sort((a, b) => a.e.elegido - b.e.elegido);
        return puestos.map((p) => {
          const c = svgEl('circle', { class: `pron-marca ${p.e.elegido ? 'pron-ensayo-elegido' : 'pron-ensayo'}`, cx: p.x, cy: cy + p.dy, r: p.e.elegido ? 7 : radio });
          svg.appendChild(c);
          return { x: p.x, y: cy + p.dy, nodo: c, ficha: () => ficha(modelo, [
            [null, pct(p.e.wmape), t('pron.error_seleccion')], ...resumenParametros(p.e.hiperparametros),
          ], p.e.elegido ? t('pron.ensayo_elegido') : con(t('pron.ensayo_n'), { n: p.e.n })) };
        });
      });
      explorar({ svg }, puntos);
    }, { alto, etiqueta: t('pron.g_ensayos') }),
  ];
}
