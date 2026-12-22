/**
 * Freno por origen, para lo que se puede llamar sin credencial.
 *
 * Vive en memoria del proceso, como `_avisar.js` y por lo mismo: no hay base de
 * datos. Varias instancias de Vercel cuentan por separado, así que no es un tope
 * exacto; alcanza para que probar claves o inundar un correo deje de ser gratis.
 */
const cuentas = new Map();
const VENTANA = 10 * 60 * 1000;          // diez minutos

/** De dónde viene el pedido. Vercel pisa esta cabecera: el visitante no la elige. */
export const origenDe = (req) =>
  String(req?.headers?.['x-forwarded-for'] || '').split(',')[0].trim() || 'desconocido';

/** Suma uno a la cuenta de esa clave y dice cuántos van en la ventana. */
export function contar(clave, ahora = Date.now()) {
  for (const [k, v] of cuentas) if (ahora - v.desde > VENTANA) cuentas.delete(k);
  const v = cuentas.get(clave) || { desde: ahora, n: 0 };
  v.n += 1;
  cuentas.set(clave, v);
  return v.n;
}

/** Cuántos van, sin sumar. */
export function van(clave, ahora = Date.now()) {
  const v = cuentas.get(clave);
  return v && ahora - v.desde <= VENTANA ? v.n : 0;
}

export function olvidar(clave) { cuentas.delete(clave); }
