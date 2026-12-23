/**
 * Lo que cambia cuando lo proyectado no se suma (un margen, un precio): el motor da el
 * promedio de los meses, y un promedio no se apila. Funciones puras, sin pantalla.
 */
/** Un año de una venta se suma; un año de un margen se promedia. Lo mismo vale para 12 meses. */
export const seSuma = (r) => ['sum', 'count'].includes(r.meta.agregacion);
/** Cuánto pone cada parte de un año en su total: lo real y lo proyectado, que juntos lo dan. */
export function partesDelAnio(a, suma) {
  if (suma) return [a.real ?? 0, a.proyectado ?? 0];
  const n = (a.meses_reales + a.meses_proyectados) || 1;
  return [((a.real ?? 0) * a.meses_reales) / n, ((a.proyectado ?? 0) * a.meses_proyectados) / n];
}

/** Al pasar entre una columna que suma y otra que no (un margen), el resumen por mes cambia con ella. */
export const agregacionAl = (antes, ahora, actual, noSuman = []) => {
  if (noSuman.includes(ahora)) return actual === 'sum' ? 'avg' : actual;
  return noSuman.includes(antes) && actual === 'avg' ? 'sum' : actual;
};
