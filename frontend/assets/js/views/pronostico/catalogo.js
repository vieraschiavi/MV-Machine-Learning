/**
 * Qué se le pide al modelo semántico y cómo vuelve, sin tocar la pantalla: son
 * funciones puras para que las pruebas las corran contra la API de verdad.
 *
 * Una medida con `suma: false` (un margen, un conteo distinto) no se puede abrir
 * por dimensión y volver a juntar. De ahí salen las dos reglas de este archivo:
 * con ella no se preselecciona ninguna dimensión, y su columna viaja en `no_suman`.
 */
const SEP = '\u241F';                          // separador que no aparece en un nombre de tabla
/** Vienen hasta 8 sugeridas; todas juntas multiplican las filas y Power BI corta el resultado. */
const DIMENSIONES_DE_ENTRADA = 2;
/** Un año más de los 60 meses que se muestran: los primeros se usan para poder proyectar los siguientes. */
export const MESES_POR_DEFECTO = 72;

export const juntar = (tabla, nombre) => `${tabla}${SEP}${nombre}`;
const separar = (clave, campoNombre) => {
  const [tabla, nombre] = clave.split(SEP);
  return { tabla, [campoNombre]: nombre };
};
export const nombreDe = (clave) => separar(clave, 'nombre').nombre;
const esFecha = (c) => /date|fecha|time/i.test(String(c.tipo || ''));

const sugeridasDe = (modelo, clave, campoNombre) => (modelo.sugerido?.[clave] || []).map((d) => juntar(d.tabla, d[campoNombre]));

/** Las opciones visibles; las ocultas del modelo sólo aparecen si fueron sugeridas. */
export function opcionesDe(modelo) {
  const s = modelo.sugerido || {};
  const dimensiones = sugeridasDe(modelo, 'dimensiones', 'columna');
  const sugeridas = new Set([s.fecha && juntar(s.fecha.tabla, s.fecha.columna), s.medida && juntar(s.medida.tabla, s.medida.nombre),
    ...dimensiones, ...sugeridasDe(modelo, 'explicativas', 'nombre')].filter(Boolean));
  const visibles = (clave, filtro = () => true) => modelo.tablas.flatMap((x) => x[clave].filter(filtro)
    .filter((c) => !c.oculta || sugeridas.has(juntar(x.nombre, c.nombre)))
    .map((c) => [juntar(x.nombre, c.nombre), `${x.nombre} · ${c.nombre}`, x.nombre]));
  const fechas = visibles('columnas', esFecha);
  const columnas = visibles('columnas', (c) => !esFecha(c));
  return {
    fechas: fechas.length ? fechas : visibles('columnas'),
    columnas: [...columnas.filter(([v]) => dimensiones.includes(v)), ...columnas.filter(([v]) => !dimensiones.includes(v))],
    medidas: visibles('medidas'),
    noSuman: new Set(modelo.tablas.flatMap((x) => x.medidas.filter((m) => m.suma === false).map((m) => juntar(x.nombre, m.nombre)))),
  };
}

export const dimensionesDeEntrada = (modelo, op, medida) => new Set(op.noSuman.has(medida) ? []
  : sugeridasDe(modelo, 'dimensiones', 'columna').slice(0, DIMENSIONES_DE_ENTRADA));

export function eleccionInicial(modelo, op) {
  const s = modelo.sugerido || {};
  const medida = s.medida ? juntar(s.medida.tabla, s.medida.nombre) : (op.medidas[0]?.[0] ?? null);
  return {
    fecha: s.fecha ? juntar(s.fecha.tabla, s.fecha.columna) : (op.fechas[0]?.[0] ?? null),
    medida,
    dimensiones: dimensionesDeEntrada(modelo, op, medida),
    explicativas: new Set(sugeridasDe(modelo, 'explicativas', 'nombre')),
    meses: MESES_POR_DEFECTO,
  };
}

/** El total de una medida que no suma, abierta por dimensión, es un promedio simple. */
export const totalEsPromedio = (e, op) => op.noSuman.has(e.medida) && e.dimensiones.size > 0;

/** El cuerpo de `POST /api/modelo-semantico/consulta`; la primera medida es la que se proyecta. */
export const cuerpoConsulta = (e) => ({
  fecha: separar(e.fecha, 'columna'),
  medidas: [e.medida, ...e.explicativas].map((m) => separar(m, 'nombre')),
  dimensiones: [...e.dimensiones].map((d) => separar(d, 'columna')),
  meses: e.meses,
  filtros: [],
});

/**
 * Lo que necesita el paso siguiente, tal como estaba elegido al armar la consulta.
 * `columnas` trae los nombres con que sale cada una: `valor` es la medida elegida y
 * `explicativas` van en el orden en que se mandaron.
 */
export function consultaLista({ dax, columnas }, e, op) {
  const pares = [[columnas.valor, e.medida], ...[...e.explicativas].map((m, i) => [columnas.explicativas[i], m])];
  return {
    dax,
    nombres: [columnas.fecha, columnas.valor, ...columnas.dimensiones, ...columnas.explicativas],
    no_suman: pares.filter(([, medida]) => op.noSuman.has(medida)).map(([nombre]) => nombre),
  };
}
