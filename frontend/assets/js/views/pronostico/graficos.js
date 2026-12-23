/** Los gráficos de la serie: real contra proyectado, comparación por año y miniaturas. */
import { t } from '../../i18n.js';
import { el } from '../../ui.js';
import { anio, con, esNum, ficha, leyenda, mesLargo, nMeses, nombreMes, nroMes, porcentaje, rayado,
  svgEl } from './comun.js';
import { partesDelAnio, seSuma } from './cuentas.js';
import { anchoTexto, banda, columna, ejeY, escala, explorar, lienzo, marcas, margenEje, texto,
  trazar } from './lienzo.js';

/** Qué columna del histórico es «lo que se había proyectado», según la vista elegida. */
export const CLAVE_VISTA = { corto: 'proyectado', anio: 'proyectado_12' };

/* ── real contra proyectado ──────────────────────────────────────────────── */
function fichaPasado(p, f, vista) {
  const proy = p[CLAVE_VISTA[vista]];
  const desvio = esNum(proy) && esNum(p.real) && p.real ? ((proy - p.real) / Math.abs(p.real)) * 100 : null;
  const conBanda = vista === 'corto' && esNum(p.inferior) && esNum(p.superior);
  const antes = vista === 'anio' ? t('pron.vista_anio')
    : (p.meses_antes ? con(t('pron.antes_n'), { m: nMeses(p.meses_antes) }) : t('pron.proyectado'));
  const pie = [p.tramo === 'holdout' ? t('pron.mes_ciego') : null, p.corregido ? t('pron.mes_corregido') : null]
    .filter(Boolean).join(' · ');
  return ficha(mesLargo(p.periodo), [
    ['real', f.valor(p.real), t('pron.real')],
    esNum(proy) ? ['pasado', f.valor(proy), antes] : null,
    desvio == null ? null : [null, porcentaje(desvio, { signo: true }), t('pron.desvio')],
    conBanda ? ['banda', `${f.valor(p.inferior)} – ${f.valor(p.superior)}`, t('pron.rango')] : null,
  ], pie || (esNum(proy) ? null : t('pron.sin_proyeccion')));
}

const fichaFuturo = (p, f) => ficha(mesLargo(p.periodo), [
  [p.respaldo === 'extrapolado' ? 'extra' : 'futuro', f.valor(p.valor), t('pron.proyectado')],
  ['banda', `${f.valor(p.inferior)} – ${f.valor(p.superior)}`, t('pron.rango')],
  esNum(p.anio_anterior) ? [null, f.valor(p.anio_anterior), t('pron.anio_anterior')] : null,
  esNum(p.variacion_pct) ? [null, porcentaje(p.variacion_pct, { signo: true }), t('pron.variacion')] : null,
], t(p.respaldo === 'extrapolado' ? 'pron.extrapolado_largo' : 'pron.medido_largo'));

/** Las franjas de fondo y su rótulo, que sólo se escribe si entra. */
function franjas(svg, zonas, y0, y1) {
  zonas.forEach(({ desde, hasta, clase, rotulo }) => {
    svg.appendChild(svgEl('rect', { class: clase, x: desde, y: y0, width: Math.max(hasta - desde, 0), height: y1 - y0 }));
    if (anchoTexto(rotulo, 11, 600) + 8 <= hasta - desde) {
      texto(svg, rotulo, desde + 5, y0 - 7, { clase: 'pron-rotulo' });
    }
  });
}

/** El eje de los años: una raya en cada enero y el año centrado en su tramo. */
function ejeAnios(svg, periodos, x, x1, y) {
  const paso = x(1) - x(0);
  const eneros = periodos.map((p, i) => [p, i]).filter(([p, i]) => i === 0 || nroMes(p) === 1);
  // Con muchos años en poco ancho se rotula uno cada tantos, contando desde el último.
  const cada = Math.ceil((anchoTexto('2026') + 7) / (paso * 12));
  eneros.forEach(([p, i], k) => {
    const desde = x(i) - (i ? paso / 2 : 0);
    const hasta = k + 1 < eneros.length ? x(eneros[k + 1][1]) - paso / 2 : x1 + paso / 2;
    if (i) svg.appendChild(svgEl('line', { class: 'pron-tilde', x1: desde, x2: desde, y1: y, y2: y + 6 }));
    if ((eneros.length - 1 - k) % cada === 0 && (hasta - desde) * cada > anchoTexto('2026') + 3) {
      texto(svg, String(anio(p)), (desde + hasta) / 2, y + 18, { ancla: 'middle', clase: 'pron-eje' });
    }
  });
  svg.appendChild(svgEl('line', { class: 'pron-base', x1: x(0), x2: x1, y1: y, y2: y }));
}

function dibujarPrincipal({ svg, w, h }, r, f, vista) {
  const H = r.historico;
  const F = r.futuro;
  const n = H.length;
  const clave = CLAVE_VISTA[vista];
  const conBanda = vista === 'corto';
  const valores = [...H.flatMap((p) => [p.real, p[clave], ...(conBanda ? [p.inferior, p.superior] : [])]),
    ...F.flatMap((p) => [p.valor, p.inferior, p.superior])].filter(esNum);
  const m = marcas(Math.min(...valores), Math.max(...valores), h < 320 ? 4 : 6);
  const ultimo = F.at(-1);
  const finTexto = f.corto(ultimo.valor);
  const x0 = margenEje(m.valores.map((v) => f.eje(v, m.paso)));
  const angosto = w < 560;                       // el rótulo del último valor se come un cuarto del dibujo
  const x1 = angosto ? w - 8 : w - Math.ceil(anchoTexto(finTexto, 12, 650)) - 12;
  const [yArriba, yAbajo] = [24, h - 26];
  const x = escala(0, n + F.length - 1, x0, x1);
  const y = escala(m.min, m.max, yAbajo, yArriba);
  const medio = (x(1) - x(0)) / 2;

  const ciegos = H.map((p, i) => (p.tramo === 'holdout' ? i : -1)).filter((i) => i >= 0);
  const extra = F.findIndex((p) => p.respaldo === 'extrapolado');
  franjas(svg, [
    ciegos.length ? { desde: x(ciegos[0]) - medio, hasta: x(ciegos.at(-1)) + medio, clase: 'pron-zona-ciega', rotulo: t('pron.zona_ciega') } : null,
    { desde: x(n - 1) + medio, hasta: extra < 0 ? x1 : x(n + extra) - medio, clase: 'pron-zona-futuro', rotulo: t('pron.zona_futuro') },
    extra < 0 ? null : { desde: x(n + extra) - medio, hasta: x1 + 2, clase: 'pron-zona-extra', rotulo: t('pron.zona_extra') },
  ].filter(Boolean), yArriba, yAbajo);
  ejeY(svg, y, m, f.eje, x0, x1);
  ejeAnios(svg, [...H, ...F].map((p) => p.periodo), x, x1, yAbajo);
  const xHoy = x(n - 1) + medio;
  svg.appendChild(svgEl('line', { class: 'pron-hoy', x1: xHoy, x2: xHoy, y1: yArriba - 16, y2: yAbajo }));

  const pt = (i, v) => (esNum(v) ? [x(i), y(v)] : null);
  if (conBanda) banda(svg, H.map((p, i) => (esNum(p.inferior) && esNum(p.superior) ? [x(i), y(p.superior), y(p.inferior)] : null)), 'pron-banda-pasada');
  const uReal = H.map((p) => p.real).findLastIndex(esNum);
  const enlace = uReal >= 0 ? pt(uReal, H[uReal].real) : null;
  banda(svg, [enlace ? [enlace[0], enlace[1], enlace[1]] : null,
    ...F.map((p, i) => [x(n + i), y(p.superior), y(p.inferior)])], 'pron-banda');
  trazar(svg, H.map((p, i) => pt(i, p[clave])), 'pron-l-pasado');
  const puntosF = F.map((p, i) => pt(n + i, p.valor));
  const corte = extra < 0 ? F.length : extra;
  trazar(svg, [enlace, ...puntosF.slice(0, corte)], 'pron-l-futuro');
  if (extra >= 0) trazar(svg, [corte ? puntosF[corte - 1] : enlace, ...puntosF.slice(corte)], 'pron-l-extra');
  trazar(svg, H.map((p, i) => pt(i, p.real)), 'pron-l-real');
  // Sólo los meses con error medido llevan punto: el tramo extrapolado es una línea de puntos y nada más.
  if (medio * 2 >= 7) puntosF.slice(0, corte).forEach((p) => svg.appendChild(svgEl('circle', { class: 'pron-punto-futuro', cx: p[0], cy: p[1], r: 2.6 })));
  H.forEach((p, i) => { if (p.corregido && esNum(p.real)) svg.appendChild(svgEl('rect', { class: 'pron-corregido', x: x(i) - 4, y: y(p.real) - 4, width: 8, height: 8, transform: `rotate(45 ${x(i)} ${y(p.real)})` })); });
  if (enlace) svg.appendChild(svgEl('circle', { class: 'pron-punto-real', cx: enlace[0], cy: enlace[1], r: 4.5 }));
  if (!angosto) texto(svg, finTexto, x1 + 8, y(ultimo.valor) + 4, { clase: 'pron-dato', px: 12 });

  const cursor = svgEl('line', { class: 'pron-cursor', y1: yArriba, y2: yAbajo });
  svg.appendChild(cursor);
  explorar({ svg }, [
    ...H.map((p, i) => ({ x: x(i), y: y(p.real ?? p[clave] ?? m.min), ficha: () => fichaPasado(p, f, vista) })),
    ...F.map((p, i) => ({ x: x(n + i), y: y(p.valor), ficha: () => fichaFuturo(p, f) })),
  ], { porX: true, alEnfocar: (p) => {
    cursor.classList.toggle('visible', Boolean(p));
    if (p) { cursor.setAttribute('x1', p.x); cursor.setAttribute('x2', p.x); }
  } });
}

export function principal(r, f, vista) {
  const hay = (clave) => r.historico.some((p) => esNum(p[clave]));
  return [
    leyenda([
      ['real', t('pron.real')],
      hay(CLAVE_VISTA[vista]) ? ['pasado', t(vista === 'anio' ? 'pron.leyenda_pasado_anio' : 'pron.leyenda_pasado')] : null,
      ['futuro', t('pron.leyenda_futuro')],
      ['banda', con(t('pron.leyenda_banda'), { n: porcentaje(r.kpis.banda_nivel_pct) })],
      r.historico.some((p) => p.tramo === 'holdout') ? ['ciego', t('pron.zona_ciega')] : null,
      r.futuro.some((p) => p.respaldo === 'extrapolado') ? ['extra', t('pron.zona_extra')] : null,
      r.historico.some((p) => p.corregido) ? ['corregido', t('pron.mes_corregido')] : null,
    ]),
    lienzo((c) => dibujarPrincipal(c, r, f, vista), {
      alto: (w) => (w < 560 ? 290 : (w < 900 ? 340 : 390)),
      etiqueta: `${t('pron.g_principal')}. ${t('pron.g_principal_leer')}`,
    }),
  ];
}

/* ── comparación por año ─────────────────────────────────────────────────── */
const fichaAnio = (a, f, suma) => ficha(String(a.anio), [
  [null, f.valor(a.total), t(suma ? 'pron.total' : 'pron.promedio')],
  esNum(a.real) ? ['real', f.valor(a.real), con(t('pron.meses_reales'), { m: nMeses(a.meses_reales) })] : null,
  esNum(a.proyectado) ? ['barra-proy', f.valor(a.proyectado), con(t('pron.meses_proyectados'), { m: nMeses(a.meses_proyectados) })] : null,
  esNum(a.inferior) && esNum(a.superior) ? [null, `${f.valor(a.inferior)} – ${f.valor(a.superior)}`, t('pron.rango')] : null,
  esNum(a.variacion_pct) ? [null, porcentaje(a.variacion_pct, { signo: true }), t('pron.contra_anio_anterior')] : null,
], a.completo ? null : t('pron.anio_incompleto'));

function dibujarAnual({ svg, w, h }, filas, f, suma) {
  const topes = filas.flatMap((a) => [a.total, a.superior, a.inferior]).filter(esNum);
  const m = marcas(Math.min(0, ...topes), Math.max(0, ...topes), 5);
  const x0 = margenEje(m.valores.map((v) => f.eje(v, m.paso)));
  const x1 = w - 4;
  const y = escala(m.min, m.max, h - 40, 20);
  ejeY(svg, y, m, f.eje, x0, x1, 0);
  const paso = (x1 - x0) / filas.length;
  const ancho = Math.min(30, paso * 0.62);
  const relleno = rayado(svg);
  const cabe = Math.max(...filas.map((a) => anchoTexto(f.corto(a.total), 11, 600))) + 6 <= paso;
  const puntos = filas.map((a, i) => {
    const cx = x0 + paso * (i + 0.5);
    const g = svgEl('g', { class: 'pron-marca' });
    const [real, proy] = partesDelAnio(a, suma);
    // Lo proyectado se apila sobre lo real si empujan para el mismo lado; si no, sale del cero.
    const apila = real !== 0 && Math.sign(real) === Math.sign(proy);
    if (real) g.appendChild(svgEl('path', { class: 'pron-col-real', d: columna(cx - ancho / 2, ancho, y(0), y(real), apila ? 0 : 4) }));
    if (proy) {
      const sentido = proy > 0 ? -1 : 1;
      const base = apila ? y(real) + 2 * sentido : y(0);
      const punta = y((apila ? real : 0) + proy);
      g.appendChild(svgEl('path', { class: 'pron-col-proy', style: `fill:${relleno}`,
        d: columna(cx - ancho / 2, ancho, base, (punta - base) * sentido < 1 ? base + sentido : punta) }));
    }
    if (esNum(a.inferior) && esNum(a.superior) && a.meses_proyectados) {
      const [ys, yi] = [y(a.superior), y(a.inferior)];
      g.appendChild(svgEl('path', { class: 'pron-bigote', d: `M${cx},${ys}V${yi}M${cx - 4},${ys}h8M${cx - 4},${yi}h8` }));
    }
    svg.appendChild(g);
    const conBigote = Boolean(a.meses_proyectados);
    const techo = Math.min(y(a.total), y(0), esNum(a.superior) && conBigote ? y(a.superior) : Infinity);
    const piso = Math.max(y(a.total), esNum(a.inferior) && conBigote ? y(a.inferior) : -Infinity);
    if (cabe) texto(svg, f.corto(a.total), cx, a.total < 0 ? piso + 14 : techo - 7, { ancla: 'middle', clase: 'pron-dato' });
    const corto = anchoTexto('2026') + 6 > paso;
    texto(svg, corto ? `’${String(a.anio).slice(2)}` : String(a.anio), cx, h - 22, { ancla: 'middle', clase: 'pron-eje' });
    if (!a.completo) {
      const cuantos = nMeses(a.meses_reales + a.meses_proyectados);
      texto(svg, cuantos, Math.min(cx, w - anchoTexto(cuantos, 10) / 2 - 4), h - 8, { ancla: 'middle', clase: 'pron-eje pron-tenue', px: 10 });
    }
    return { x: cx, y: techo, caja: [cx - paso / 2, 0, paso, h], nodo: g, ficha: () => fichaAnio(a, f, suma) };
  });
  explorar({ svg }, puntos);
}

export const porAnio = (r, f) => [
  leyenda([['barra-real', t('pron.real')], ['barra-proy', t('pron.proyectado')], ['bigote', t('pron.rango')]]),
  lienzo((c) => dibujarAnual(c, r.anual, f, seSuma(r)), { alto: 300, etiqueta: t('pron.g_anual') }),
];

/* ── miniaturas (acompañan un número que ya está escrito) ────────────────── */
export function miniColumnas(valores, clase) {
  const v = valores.filter(esNum);
  const caja = el('div', { class: `pron-mini ${clase}`, 'aria-hidden': 'true' });
  if (!v.length) return caja;
  // Desde cero: una columna recortada exagera la diferencia entre meses.
  const tope = Math.max(...v.map(Math.abs)) || 1;
  valores.forEach((x) => caja.appendChild(el('i', { style: `height:${esNum(x) ? Math.max(4, (Math.abs(x) / tope) * 100) : 0}%` })));
  return caja;
}

export function miniPartes(partes) {
  const total = partes.reduce((a, [v]) => a + (v || 0), 0) || 1;
  return el('div', { class: 'pron-partes', 'aria-hidden': 'true' }, ...partes.filter(([v]) => v > 0)
    .map(([v, clase]) => el('i', { class: clase, style: `flex:${(v / total).toFixed(4)}` })));
}

/** Real y proyectado de un segmento en una línea chica; la tabla ya trae los números. */
export function miniLinea(real, proyectado, w = 168, h = 34) {
  const todos = [...real, ...proyectado].filter(esNum);
  const svg = svgEl('svg', { class: 'pron-svg pron-linea-chica', width: w, height: h, viewBox: `0 0 ${w} ${h}`, 'aria-hidden': 'true' });
  if (!todos.length) return svg;
  const x = escala(0, Math.max(real.length - 1, 1), 3, w - 5);
  const y = escala(Math.min(...todos), Math.max(...todos), h - 4, 4);
  const pt = (v, i) => (esNum(v) ? [x(i), y(v)] : null);
  const u = real.findLastIndex(esNum);
  const linea = proyectado.map(pt);
  if (u >= 0 && !linea[u]) linea[u] = pt(real[u], u);
  trazar(svg, linea, 'pron-l-futuro');
  trazar(svg, real.map(pt), 'pron-l-real');
  if (u >= 0) svg.appendChild(svgEl('circle', { class: 'pron-punto-real', cx: x(u), cy: y(real[u]), r: 3 }));
  return svg;
}

/* ── índice estacional: los doce meses contra un mes promedio ────────────── */
export function indiceEstacional(indice) {
  const filas = indice.slice(0, 12).map((v, i) => ({ v: (v - 1) * 100, i }));
  const tope = Math.max(...filas.map((d) => Math.abs(d.v)), 1);
  return lienzo(({ svg, w, h }) => {
    const m = marcas(-tope, tope, 4);
    const fmt = (v) => porcentaje(v, { signo: true });
    const x0 = margenEje(m.valores.map(fmt));
    const y = escala(m.min, m.max, h - 24, 14);
    ejeY(svg, y, m, fmt, x0, w - 2, 0);
    const paso = (w - 2 - x0) / 12;
    const ancho = Math.min(24, paso * 0.66);
    explorar({ svg }, filas.map((d) => {
      const cx = x0 + paso * (d.i + 0.5);
      const c = svgEl('path', { class: `pron-marca ${d.v >= 0 ? 'pron-mas' : 'pron-menos'}`, d: columna(cx - ancho / 2, ancho, y(0), y(d.v), 3) });
      svg.appendChild(c);
      texto(svg, nombreMes(d.i, paso < 26 ? 'narrow' : 'short').replace('.', ''), cx, h - 7, { ancla: 'middle', clase: 'pron-eje' });
      return { x: cx, y: y(Math.max(d.v, 0)), caja: [cx - paso / 2, 0, paso, h], nodo: c,
        ficha: () => ficha(nombreMes(d.i, 'long'), [[null, fmt(d.v), t('pron.contra_mes_promedio')]]) };
    }));
  }, { alto: 230, etiqueta: t('pron.g_indice') });
}

