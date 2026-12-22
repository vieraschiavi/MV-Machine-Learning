/**
 * MercadoPago avisa acá cuando un pago cambia de estado. Si quedó aprobado,
 * se emite la licencia y se le manda al comprador.
 *
 * Dos cuidados que no son opcionales:
 *
 * 1. **No se confía en lo que llega.** El aviso sólo trae un id; el estado del
 *    pago se consulta contra la API de MercadoPago con el token del servidor.
 *    Si se confiara en el cuerpo del aviso, cualquiera podría mandar un POST
 *    diciendo «pagado» y llevarse una licencia gratis.
 * 2. **La clave privada de licencias vive sólo en el servidor**, en
 *    `MV_LICENSE_PRIVATE_KEY`. Es la misma con la que se firman los
 *    instaladores, y con ella se emiten licencias sin límite.
 *
 * Variables de entorno:
 *   MP_ACCESS_TOKEN          credencial de MercadoPago
 *   MV_LICENSE_PRIVATE_KEY   clave privada Ed25519 (base64), la del repositorio
 *   RESEND_API_KEY           opcional: si está, la licencia se manda por correo
 *   CORREO_DESDE             remitente verificado, p. ej. "MV Software <ventas@…>"
 *   SITIO                    URL pública, para armar el enlace de descarga
 */
import { DIAS, emitirLicencia } from './_firmar.js';

const NIVEL = { 'profesional-mes': 'paid', 'profesional-anio': 'paid',
                'empresa-mes': 'paid', 'empresa-anio': 'paid' };

// Los mismos precios que fija `crear-pago.js`. El webhook verifica que el pago
// exista y esté aprobado —eso ya estaba—, pero emitía el plan que dice el
// `external_reference` sin mirar CUÁNTO se pagó. Es la comprobación estándar
// de cualquier integración de cobros: barata, y cubre el caso que no necesita
// un atacante —un precio que cambió con enlaces viejos dando vueltas—.
const PRECIO = { 'profesional-mes': 39, 'profesional-anio': 390,
                 'empresa-mes': 129, 'empresa-anio': 1290 };

// Un centavo de diferencia por redondeo del medio de pago no es un fraude.
const TOLERANCIA = 1;

async function enviarPorCorreo(destino, licencia, plan, sitio) {
  const key = process.env.RESEND_API_KEY;
  if (!key || !destino) return false;
  const r = await fetch('https://api.resend.com/emails', {
    method: 'POST',
    headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      from: process.env.CORREO_DESDE || 'MV Software <onboarding@resend.dev>',
      to: [destino],
      subject: 'Tu licencia de MV AutoML Studio',
      text: [
        'Gracias por tu compra.',
        '',
        `Plan: ${plan}`,
        '',
        '1 · Descargá el instalador desde este enlace, que es tuyo:',
        '',
        `${sitio}/api/descargar?lic=${encodeURIComponent(licencia)}`,
        '',
        '2 · Instalalo y abrilo. En la pantalla de inicio, pegá este código:',
        '',
        licencia,
        '',
        'Se activa al instante y no vence hasta el final del período contratado.',
        'Guardá este correo: el enlace de descarga sirve durante toda tu licencia,',
        'para cuando cambies de computadora o reinstales.',
        '',
        'Si tenés cualquier problema, respondé este correo.',
      ].join('\n'),
    }),
  });
  return r.ok;
}

/**
 * Los días del plan contados desde que se PAGÓ, no desde que llega el aviso.
 *
 * El aviso lo puede mandar cualquiera, y el comprador conoce el id de su pago:
 * contando desde hoy, reenviarlo cada mes renovaba la licencia para siempre con
 * un solo pago. `null` si el plan no existe, 0 si el período ya terminó.
 */
export function diasQueQuedan(diasDelPlan, aprobado, ahora = Date.now()) {
  if (!diasDelPlan) return null;
  const desde = Date.parse(aprobado || '');
  if (!Number.isFinite(desde)) return diasDelPlan;
  return Math.max(0, diasDelPlan - Math.max(0, ahora - desde) / 86400000);
}

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).end();

  const token = process.env.MP_ACCESS_TOKEN;
  const clave = process.env.MV_LICENSE_PRIVATE_KEY;
  if (!token || !clave) {
    console.error('Falta MP_ACCESS_TOKEN o MV_LICENSE_PRIVATE_KEY');
    return res.status(200).end();          // no se le pide a MercadoPago que reintente
  }

  const id = req.body?.data?.id || req.query['data.id'];
  // Va adentro de una URL que se pide con el token del servidor: sólo números.
  if (!/^\d{1,20}$/.test(String(id || ''))) return res.status(200).end();

  try {
    // El estado se consulta, no se cree: el aviso sólo dice qué mirar.
    const r = await fetch(`https://api.mercadopago.com/v1/payments/${id}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const pago = await r.json();
    if (!r.ok || pago.status !== 'approved') {
      console.log(`pago ${id}: ${pago.status || 'no se pudo consultar'}`);
      return res.status(200).end();
    }

    const plan = String(pago.external_reference || '').split(':')[0];
    const dias = diasQueQuedan(DIAS[plan], pago.date_approved);
    const nivel = NIVEL[plan];
    if (dias === 0) {
      console.log(`pago ${id}: el período que pagó ya terminó. No se emite licencia.`);
      return res.status(200).end();
    }
    if (!dias) {
      console.error(`pago ${id} aprobado pero con plan desconocido: ${plan}`);
      return res.status(200).end();
    }

    const esperado = PRECIO[plan];
    const pagado = Number(pago.transaction_amount);
    if (esperado && Number.isFinite(pagado) && pagado + TOLERANCIA < esperado) {
      console.error(`pago ${id}: se pagaron ${pagado} para el plan ${plan}, `
                    + `que cuesta ${esperado}. No se emite licencia.`);
      return res.status(200).end();
    }

    const correo = pago.payer?.email || '';
    const titular = pago.payer?.first_name
      ? `${pago.payer.first_name} ${pago.payer.last_name || ''}`.trim()
      : correo || 'Cliente';

    // El plan queda anotado en la licencia: Profesional y Empresa habilitan hoy
    // lo mismo, así que sin esto no habría forma de saber cuál se vendió.
    const licencia = emitirLicencia(nivel, titular, dias, clave, `plan:${plan} pago:${id}`);
    // `SITIO` es la fuente buena; el host del pedido es sólo un respaldo. Con
    // `?.` porque acá adentro una excepción cancela la emisión de la licencia:
    // el cliente pagó y se quedaría sin nada por armar mal un enlace.
    const sitio = process.env.SITIO || `https://${req.headers?.host || ''}`;
    const enviada = await enviarPorCorreo(correo, licencia, plan, sitio);

    // Queda en el registro de Vercel: si el correo no salió, la licencia se
    // puede recuperar de acá en vez de perderse.
    console.log(JSON.stringify({
      pago: id, plan, titular, correo, enviada, licencia,
    }));
    return res.status(200).end();
  } catch (err) {
    console.error('Error procesando el pago:', err);
    return res.status(200).end();
  }
}
