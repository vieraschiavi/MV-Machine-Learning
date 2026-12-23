/** Los gráficos de «qué mueve la proyección»: SHAP, correlaciones y descomposición. */
import { t } from '../../i18n.js';
import { el } from '../../ui.js';
import { VACIO, con, decimal, esNum, ficha, leyenda, mesLargo, nMeses, porcentaje, svgEl } from './comun.js';
import { anchoTexto, barra, columna, ejeY, escala, explorar, lienzo, marcas, margenEje, recortar, texto,
  trazar } from './lienzo.js';
import { repartir } from './graficos_modelo.js';

const puntos1 = (v) => porcentaje(v, { signo: true });
/** Cuánto margen piden los nombres de fila; en angosto van arriba de cada barra. */
const margenNombres = (nombres, w, tope = 210) => (w < 560 ? 0
  : Math.min(tope, Math.max(...nombres.map((n) => anchoTexto(n, 12)), 40) + 14));

/* ── enjambre: cada punto es un mes; el color es el valor de la variable ─── */
export const colorValor = (v) => (esNum(v)
  ? `color-mix(in oklab, var(--pron-alto) ${Math.round(Math.max(0, Math.min(1, v)) * 100)}%, var(--pron-bajo))` : 'var(--pron-neutro)');
const palabraValor = (v) => (esNum(v) ? t(v >= 2 / 3 ? 'pron.valor_alto' : (v <= 1 / 3 ? 'pron.valor_bajo' : 'pron.valor_medio')) : VACIO);

export function enjambre(variables, muestra) {
  const nombres = variables.map((v) => v.variable).filter((n) => muestra.some((p) => p.variable === n));
  const alto = (w) => 34 + nombres.length * (w < 560 ? 64 : 46);
  return [
    el('div', { class: 'pron-escala' }, el('span', { text: t('pron.valor_bajo') }),
      el('i', { class: 'pron-rampa-valor' }), el('span', { text: t('pron.valor_alto') })),
    lienzo(({ svg, w, h }) => {
      const x0 = margenNombres(nombres, w);
      const impactos = muestra.map((p) => p.impacto);
      const m = marcas(Math.min(0, ...impactos), Math.max(0, ...impactos), w < 560 ? 4 : 6);
      const x = escala(m.min, m.max, x0 + 20, w - Math.max(22, anchoTexto(puntos1(m.max)) / 2 + 3));
      const fila = (h - 28) / nombres.length;
      m.valores.forEach((v) => {
        svg.appendChild(svgEl('line', { class: v === 0 ? 'pron-base' : 'pron-malla', x1: x(v), x2: x(v), y1: 2, y2: h - 26 }));
        texto(svg, puntos1(v), x(v), h - 9, { ancla: 'middle', clase: 'pron-eje' });
      });
      const marcasDe = nombres.flatMap((nombre, i) => {
        const cy = fila * (i + 0.5) + (x0 ? 0 : 8);
        texto(svg, recortar(nombre, x0 ? x0 - 12 : w - 10, 12), x0 ? x0 - 6 : 2, x0 ? cy + 4 : fila * i + 13, { ancla: x0 ? 'end' : 'start', clase: 'pron-fila', px: 12 });
        const propios = muestra.filter((p) => p.variable === nombre).map((p) => ({ p, x: x(p.impacto) }));
        return repartir(propios, 3.6, fila / 2 - (x0 ? 5 : 12)).map(({ p, x: cx, dy }) => {
          const c = svgEl('circle', { class: 'pron-marca pron-abeja', cx, cy: cy + dy, r: 3.6, style: `fill:${colorValor(p.valor)}` });
          svg.appendChild(c);
          return { x: cx, y: cy + dy, nodo: c, ficha: () => ficha(nombre, [
            [null, puntos1(p.impacto), t('pron.impacto')], [null, palabraValor(p.valor), t('pron.valor_variable')]]) };
        });
      });
      explorar({ svg }, marcasDe);
    }, { alto, etiqueta: t('pron.g_enjambre') }),
  ];
}

/* ── cascada: de la base al resultado de un mes ──────────────────────────── */
export function cascada(m, f) {
  const suma = m.base + m.contribuciones.reduce((a, c) => a + c.valor, 0);
  const resto = m.resultado - suma;
  const pasos = [...m.contribuciones,
    ...(Math.abs(resto) > Math.abs(m.resultado) * 0.005 ? [{ variable: t('pron.resto'), valor: resto }] : [])];
  let nivel = m.base;
  const filas = [{ nombre: t('pron.base'), desde: 0, hasta: m.base, tipo: 'total' },
    ...pasos.map((c) => { const d = nivel; nivel += c.valor; return { nombre: c.variable, desde: d, hasta: nivel, valor: c.valor }; }),
    { nombre: t('pron.resultado'), desde: 0, hasta: m.resultado, tipo: 'total' }];
  return [leyenda([['mas', t('pron.suma')], ['menos', t('pron.resta')]]), lienzo(({ svg, w, h }) => {
    const x0 = margenNombres(filas.map((d) => d.nombre), w);
    // El eje no arranca en cero: lo que se lee son los escalones, no el largo de la base.
    const limites = filas.slice(1, -1).flatMap((d) => [d.desde, d.hasta]).concat(m.base, m.resultado);
    const [lo, hi] = [Math.min(...limites), Math.max(...limites)];
    const aire = (hi - lo || Math.abs(hi) || 1) * 0.12;
    const rotulo = Math.max(...filas.map((d) => anchoTexto(d.tipo ? f.valor(d.hasta) : f.firmado(d.valor), 11, 600))) + 18;
    const x = escala(lo - aire, hi, x0 + 4, w - rotulo);
    const fila = h / filas.length;
    explorar({ svg }, filas.map((d, i) => {
      const alto = Math.min(18, fila - 8);
      const cy = fila * i + (x0 ? (fila - alto) / 2 : fila - alto - 3);
      const xb = x(d.hasta);
      const xa = d.tipo ? xb : x(d.desde);
      // Base y resultado van como un punto: con el eje recortado, una barra mentiría su largo.
      const b = d.tipo ? svgEl('circle', { class: 'pron-marca pron-escalon-total', cx: xb, cy: cy + alto / 2, r: 6 })
        : svgEl('path', { class: `pron-marca ${d.valor >= 0 ? 'pron-mas' : 'pron-menos'}`, d: barra(xa, Math.abs(xb - xa) < 1.5 ? xa + 1.5 : xb, cy, alto, 3) });
      if (i + 1 < filas.length) svg.appendChild(svgEl('line', { class: 'pron-union', x1: xb, x2: xb, y1: cy + alto, y2: fila * (i + 1) + (x0 ? (fila - alto) / 2 : fila - alto - 3) }));
      svg.appendChild(b);
      texto(svg, recortar(d.nombre, x0 ? x0 - 12 : w - 8, 12), x0 ? x0 - 6 : 2, x0 ? cy + alto / 2 + 4 : fila * i + 12,
        { ancla: x0 ? 'end' : 'start', clase: d.tipo ? 'pron-dato' : 'pron-fila', px: 12 });
      texto(svg, d.tipo ? f.valor(d.hasta) : f.firmado(d.valor), Math.max(xa, xb) + (d.tipo ? 12 : 6), cy + alto / 2 + 4, { clase: 'pron-dato' });
      return { x: (xa + xb) / 2, y: cy, caja: [0, fila * i, w, fila], nodo: b, ficha: () => ficha(d.nombre, d.tipo
        ? [[null, f.valor(d.hasta), mesLargo(m.periodo)]]
        : [[d.valor >= 0 ? 'mas' : 'menos', f.firmado(d.valor), t(d.valor >= 0 ? 'pron.suma' : 'pron.resta')], [null, f.valor(d.hasta), t('pron.acumulado')]]) };
    }));
  }, { alto: (w) => filas.length * (w < 560 ? 42 : 30), etiqueta: `${t('pron.g_cascada')}: ${mesLargo(m.periodo)}` })];
}

/* ── mapa de calor de correlaciones ──────────────────────────────────────── */
const colorCorrelacion = (v) => `color-mix(in oklab, var(${v >= 0 ? '--pron-mas' : '--pron-menos'}) ${Math.round(Math.min(Math.abs(v), 1) * 88)}%, var(--pron-cero))`;

export function mapaCalor(nombres, matriz) {
  const n = nombres.length;
  const medidas = (w) => {
    const izq = Math.min(w * (n > 10 ? 0.3 : 0.36), Math.max(...nombres.map((s) => anchoTexto(s, 11))) + 34);
    const celda = Math.max(10, Math.min(54, (w - izq) / n));
    return { izq, celda };
  };
  const caja = lienzo(({ svg, w }) => {
    const { izq, celda } = medidas(w);
    const puntos = [];
    nombres.forEach((nombre, i) => {
      const y = 24 + i * celda;
      // Columnas numeradas: el número de la fila es el de la columna y no hay texto girado.
      texto(svg, recortar(nombre, izq - 32, 11), izq - 24, y + celda / 2 + 4, { ancla: 'end', clase: 'pron-fila' });
      texto(svg, String(i + 1), izq - 8, y + celda / 2 + 4, { ancla: 'end', clase: 'pron-eje pron-tenue' });
      if (celda >= 17 || i % 2 === 0) texto(svg, String(i + 1), izq + (i + 0.5) * celda, 15, { ancla: 'middle', clase: 'pron-eje pron-tenue' });
      nombres.forEach((otro, j) => {
        const v = matriz[i][j];
        const x = izq + j * celda;
        const r = svgEl('rect', { class: `pron-marca ${esNum(v) ? 'pron-celda' : 'pron-celda-vacia'}`, x: x + 1, y: y + 1, width: celda - 2, height: celda - 2, rx: 3, style: esNum(v) ? `fill:${colorCorrelacion(v)}` : null });
        svg.appendChild(r);
        if (celda >= 34) texto(svg, decimal(v, 2), x + celda / 2, y + celda / 2 + 4, { ancla: 'middle', clase: esNum(v) && Math.abs(v) > 0.6 ? 'pron-celda-clara' : 'pron-celda-texto' });
        puntos.push({ x: x + celda / 2, y: y + celda / 2, caja: [x, y, celda, celda], nodo: r, ficha: () => ficha(`${nombre} · ${otro}`, [[null, decimal(v, 2, true), t('pron.correlacion')]]) });
      });
    });
    explorar({ svg }, puntos);
  }, { alto: (w) => 28 + n * medidas(w).celda, etiqueta: t('pron.g_calor') });
  return [el('div', { class: 'pron-escala' }, el('span', { text: '−1' }), el('i', { class: 'pron-rampa-corr' }), el('span', { text: '+1' })), caja];
}

/* ── correlación con el objetivo, con cuántos meses de anticipación ──────── */
export const rezagoTexto = (n) => (n === 0 ? t('pron.mismo_mes') : con(t('pron.hace_n'), { m: nMeses(n) }));

export function conObjetivo(filas) {
  const alto = (w) => 26 + filas.length * (w < 560 ? 44 : 32);
  return [
    leyenda([['mas', t('pron.corr_mas')], ['menos', t('pron.corr_menos')], ['hueca', t('pron.no_significativa')]]),
    lienzo(({ svg, w, h }) => {
      const nombres = filas.map((d) => `${d.variable} · ${rezagoTexto(d.rezago)}`);
      const x0 = margenNombres(nombres, w, 230);
      const x = escala(-1, 1, x0 + 22, w - 22);
      const fila = (h - 24) / filas.length;
      [-1, -0.5, 0, 0.5, 1].forEach((v) => {
        svg.appendChild(svgEl('line', { class: v ? 'pron-malla' : 'pron-base', x1: x(v), x2: x(v), y1: 0, y2: h - 24 }));
        texto(svg, decimal(v, v % 1 ? 1 : 0, true), x(v), h - 8, { ancla: 'middle', clase: 'pron-eje' });
      });
      explorar({ svg }, filas.map((d, i) => {
        const alto1 = Math.min(16, fila - 10);
        const cy = fila * i + (x0 ? (fila - alto1) / 2 : fila - alto1 - 4);
        const v = d.correlacion;
        const b = svgEl('path', { class: `pron-marca ${v >= 0 ? 'pron-mas' : 'pron-menos'}${d.significativa ? '' : ' pron-hueca'}`, d: barra(x(0), x(v), cy, alto1, 3) });
        svg.appendChild(b);
        texto(svg, recortar(nombres[i], x0 ? x0 - 12 : w - 8, 12), x0 ? x0 - 6 : 2, x0 ? cy + alto1 / 2 + 4 : fila * i + 13, { ancla: x0 ? 'end' : 'start', clase: 'pron-fila', px: 12 });
        const adentro = Math.abs(v) > 0.82;
        texto(svg, decimal(v, 2, true), x(v) + (v >= 0 ? 1 : -1) * (adentro ? -6 : 6), cy + alto1 / 2 + 4, { ancla: (v >= 0) !== adentro ? 'start' : 'end', clase: adentro && d.significativa ? 'pron-celda-clara' : 'pron-dato' });
        return { x: x(v), y: cy, caja: [0, fila * i, w, fila], nodo: b, ficha: () => ficha(nombres[i], [
          [v >= 0 ? 'mas' : 'menos', decimal(v, 2, true), t('pron.correlacion')], [null, String(d.n), t('pron.meses_comparados')],
        ], t(d.significativa ? 'pron.significativa' : 'pron.no_significativa')) };
      }));
    }, { alto, etiqueta: t('pron.g_objetivo') }),
  ];
}

/* ── autocorrelación ─────────────────────────────────────────────────────── */
export function autocorrelacion(filas, ruido) {
  return [
    leyenda([['acf', t('pron.acf_fuerte')], ['acf-ruido', t('pron.acf_ruido')], ['ciego', t('pron.banda_ruido')]]),
    lienzo(({ svg, w, h }) => {
      const m = marcas(Math.min(-ruido, ...filas.map((d) => d.valor)), Math.max(ruido, 1), 4);
      const fmt = (v) => decimal(v, 1);
      const x0 = margenEje(m.valores.map(fmt));
      const y = escala(m.min, m.max, h - 40, 8);
      if (ruido > 0) svg.appendChild(svgEl('rect', { class: 'pron-zona-ciega', x: x0, width: w - x0, y: y(ruido), height: y(-ruido) - y(ruido) }));
      ejeY(svg, y, m, fmt, x0, w, 0);
      const paso = (w - 6 - x0) / filas.length;
      const ancho = Math.min(18, paso * 0.62);
      const cada = Math.max(1, Math.ceil(22 / paso));
      explorar({ svg }, filas.map((d, i) => {
        const cx = x0 + paso * (i + 0.5);
        const fuerte = Math.abs(d.valor) > ruido;
        const c = svgEl('path', { class: `pron-marca ${fuerte ? 'pron-r-acf' : 'pron-r-acf-ruido'}`, d: columna(cx - ancho / 2, ancho, y(0), y(d.valor), 3) });
        svg.appendChild(c);
        if (d.rezago % 12 === 0 || (cada === 1) || (d.rezago % 3 === 0 && paso * 3 > 24)) texto(svg, String(d.rezago), cx, h - 24, { ancla: 'middle', clase: d.rezago % 12 === 0 ? 'pron-dato' : 'pron-eje' });
        return { x: cx, y: y(Math.max(d.valor, 0)), caja: [cx - paso / 2, 0, paso, h], nodo: c, ficha: () => ficha(rezagoTexto(d.rezago), [
          [null, decimal(d.valor, 2, true), t('pron.correlacion')]], t(fuerte ? 'pron.acf_fuerte' : 'pron.acf_ruido')) };
      }));
      texto(svg, t('pron.meses_atras'), (x0 + w) / 2, h - 5, { ancla: 'middle', clase: 'pron-eje pron-tenue' });
    }, { alto: 230, etiqueta: t('pron.g_acf') }),
  ];
}

/* ── descomposición: tres paneles con el mismo eje de tiempo ─────────────── */
export function descomposicion(d, historico, f) {
  const reales = new Map(historico.map((p) => [p.periodo, p.real]));
  const real = d.periodos.map((p) => reales.get(p) ?? null);
  const partes = [
    { nombre: t('pron.tendencia'), valores: d.tendencia, fondo: real, tipo: 'linea' },
    { nombre: t('pron.estacionalidad'), valores: d.estacionalidad, tipo: 'linea' },
    { nombre: t('pron.residuo'), valores: d.residuo, tipo: 'columnas' }];
  return [
    leyenda([['tendencia', t('pron.tendencia')], ['gris', t('pron.real')]]),
    lienzo(({ svg, w, h }) => {
      const alto = (h - 24) / 3;
      const juegos = partes.map((p) => {
        const v = [...p.valores, ...(p.fondo || [])].filter(esNum);
        return marcas(p.fondo ? Math.min(...v) : Math.min(0, ...v), p.fondo ? Math.max(...v) : Math.max(0, ...v), 2);
      });
      const x0 = margenEje(juegos.flatMap((m) => m.valores.map((v) => f.eje(v, m.paso))));
      const n = d.periodos.length;
      const x = escala(0, Math.max(n - 1, 1), x0 + 4, w - 6);
      partes.forEach((p, k) => {
        const arriba = alto * k + 28;
        const y = escala(juegos[k].min, juegos[k].max, alto * (k + 1) - 4, arriba);
        texto(svg, p.nombre, x0, arriba - 11, { clase: 'pron-dato', px: 12 });
        ejeY(svg, y, juegos[k], f.eje, x0, w, p.fondo ? null : 0);
        const pt = (v, i) => (esNum(v) ? [x(i), y(v)] : null);
        if (p.tipo === 'columnas') {
          const ancho = Math.max(2, Math.min(10, (x(1) - x(0)) * 0.6));
          p.valores.forEach((v, i) => { if (esNum(v)) svg.appendChild(svgEl('path', { class: 'pron-r-acf-ruido', d: columna(x(i) - ancho / 2, ancho, y(0), y(v), 1.5) })); });
        } else {
          if (p.fondo) trazar(svg, p.fondo.map(pt), 'pron-l-gris');
          trazar(svg, p.valores.map(pt), 'pron-l-tendencia');
        }
      });
      const eneros = d.periodos.map((p, i) => [p, i]).filter(([p]) => p.slice(5, 7) === '01');
      const cada = eneros.length > 1 && x(eneros[1][1]) - x(eneros[0][1]) < 34 ? 2 : 1;
      eneros.forEach(([p, i], k) => { if (k % cada === 0) texto(svg, p.slice(0, 4), x(i), h - 4, { ancla: 'middle', clase: 'pron-eje' }); });
      const cursor = svgEl('line', { class: 'pron-cursor', y1: 14, y2: h - 20 });
      svg.appendChild(cursor);
      explorar({ svg }, d.periodos.map((p, i) => ({ x: x(i), y: alto, ficha: () => ficha(mesLargo(p), [
        ['gris', f.valor(real[i]), t('pron.real')], ['tendencia', f.valor(d.tendencia[i]), t('pron.tendencia')],
        [null, f.firmado(d.estacionalidad[i]), t('pron.estacionalidad')], [null, f.firmado(d.residuo[i]), t('pron.residuo')]]) })),
      { porX: true, alEnfocar: (p) => {
        cursor.classList.toggle('visible', Boolean(p));
        if (p) { cursor.setAttribute('x1', p.x); cursor.setAttribute('x2', p.x); }
      } });
    }, { alto: (w) => (w < 560 ? 420 : 460), etiqueta: t('pron.g_descomposicion') }),
  ];
}
