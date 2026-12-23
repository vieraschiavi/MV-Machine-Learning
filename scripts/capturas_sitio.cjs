#!/usr/bin/env node
/**
 * Imágenes del sitio: pantallas del programa, tapas de los videos y miniatura.
 *
 *   node scripts/capturas_sitio.cjs es          # pantallas y tapas de un idioma
 *   node scripts/capturas_sitio.cjs miniatura   # web/og.png, desde la portada
 *
 * Las pantallas salen del programa andando, con los mismos datos sintéticos que
 * los videos: se corre después de `grabar_video.cjs` en los tres videos de ese
 * idioma, contra el mismo servidor (MV_PORT, MV_API_TOKEN), que ya tiene los
 * datos cargados, un modelo entrenado y una proyección guardada.
 */
const { chromium } = require('playwright');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const WEB = path.resolve(__dirname, '..', 'web');
const DESTINO = path.join(WEB, 'capturas');
const BASE = `http://127.0.0.1:${process.env.MV_PORT || '8912'}`;
const TOKEN = process.env.MV_API_TOKEN || 'tok-video';
const FFMPEG = process.env.FFMPEG_BIN || 'ffmpeg';

// Se recorta la zona de trabajo, sin el menú: a 700 píxeles de ancho en la
// página, la ventana entera deja la letra ilegible.
const RECORTE = { x: 262, width: 904, height: 565 };
const VENTANA = { width: 1180, height: 760 };
const NITIDEZ = 1600 / RECORTE.width;

const DATOS = {
  es: { ventas: 'ventas_mensuales', gestiones: 'gestiones_con_texto', panel: 'cobranzas_panel', objetivo: 'Pago30d' },
  en: { ventas: 'monthly_sales', gestiones: 'collection_actions', panel: 'collections_panel', objetivo: 'PaidIn30d' },
  pt: { ventas: 'vendas_mensais', gestiones: 'acoes_de_cobranca', panel: 'painel_de_cobrancas', objetivo: 'Pagou30d' },
};

/** Pantalla, con qué datos, qué hay que esperar y desde dónde se recorta. */
const PANTALLAS = [
  { nombre: 'proyeccion', datos: 'ventas', hash: '#/proyeccion', listo: '#pron-serie svg', desde: '#pron-serie .card', aire: 14 },
  { nombre: 'explica', datos: 'ventas', hash: '#/proyeccion', listo: '#pron-mueve svg', desde: '#pron-mueve .grid, #pron-mueve .card', aire: 14 },
  { nombre: 'datos', datos: 'gestiones', hash: '#/etl', listo: '.view.active .btn-primary', antes: pedirPlan, desde: '.view.active .step-row', aire: 74 },
  { nombre: 'modelo', datos: 'gestiones', hash: '#/results', listo: '.view.active .card', desde: '.view.active .card', aire: 14 },
  { nombre: 'tablero', datos: 'panel', hash: '#/dashboard', listo: '.view.active .stat-value', desde: '.view.active .stat-value', aire: 60 },
];

/** Segundo de cada video que hace de tapa, por número de frase del guion. */
const TAPAS = { recorrido: 15, tablero: 1, proyeccion: 6 };

async function pedirPlan(p) {
  await p.locator('.view.active .btn-primary').first().click();
  await p.waitForSelector('.view.active .step-row', { timeout: 90000 });
}

function aWebp(origen, destino, calidad, extra = []) {
  execFileSync(FFMPEG, ['-y', '-v', 'error', ...extra, '-i', origen, '-frames:v', '1',
    '-c:v', 'libwebp', '-quality', String(calidad), destino]);
  console.log(`${path.relative(WEB, destino)}: ${(fs.statSync(destino).size / 1024).toFixed(0)} KB`);
}

async function activar(ds) {
  const r = await fetch(`${BASE}/api/datasets/active`, { method: 'PUT',
    headers: { 'X-MV-Token': TOKEN, 'Content-Type': 'application/json' }, body: JSON.stringify({ dataset_id: ds }) });
  if (!r.ok) throw new Error(`no se pudo elegir el dataset: ${r.status}`);
}

async function abrir(navegador, idioma, pantalla) {
  const p = await navegador.newPage({ viewport: VENTANA, deviceScaleFactor: NITIDEZ });
  await p.addInitScript(([tok, lang, objetivo]) => {
    window.mvDesktop = { token: tok };
    localStorage.setItem('mv.lang', lang);
    localStorage.setItem('mv.theme', 'light');
    if (objetivo) localStorage.setItem('mv.target', objetivo);
  }, [TOKEN, idioma, pantalla.datos === 'gestiones' ? DATOS[idioma].objetivo : '']);
  await p.goto(`${BASE}/${pantalla.hash}`, { waitUntil: 'networkidle' });
  await p.waitForSelector(pantalla.listo, { timeout: 40000 });
  if (pantalla.antes) await pantalla.antes(p);
  await p.waitForTimeout(1200);
  return p;
}

async function pantallas(navegador, idioma) {
  const r = await fetch(`${BASE}/api/datasets`, { headers: { 'X-MV-Token': TOKEN } });
  if (!r.ok) throw new Error(`el servidor contestó ${r.status}`);
  const { datasets } = await r.json();
  for (const pantalla of PANTALLAS) {
    const nombre = DATOS[idioma][pantalla.datos];
    const ds = datasets.find((d) => d.name === nombre);
    if (!ds) throw new Error(`falta el dataset ${nombre}: grabá primero los videos en ${idioma}`);
    await activar(ds.id);
    const p = await abrir(navegador, idioma, pantalla);
    // La barra de arriba queda fija: se recorta por debajo de ella.
    const y = await p.locator(pantalla.desde).first().evaluate((e, aire) => {
      const tapado = 110;
      window.scrollTo(0, e.getBoundingClientRect().top + window.scrollY - tapado - aire);
      return new Promise((ok) => requestAnimationFrame(() => ok(Math.max(56, e.getBoundingClientRect().top - aire))));
    }, pantalla.aire);
    await p.waitForTimeout(400);
    const png = path.join(DESTINO, `${pantalla.nombre}-${idioma}.png`);
    await p.screenshot({ path: png, clip: { ...RECORTE, y: Math.min(y, VENTANA.height - RECORTE.height) } });
    aWebp(png, png.replace(/png$/, 'webp'), 82);
    fs.unlinkSync(png);
    await p.close();
  }
}

function tapas(idioma) {
  global.window = {};
  require(path.join(WEB, 'video', 'guiones.js'));
  for (const [video, frase] of Object.entries(TAPAS)) {
    const tramos = global.window.NARRACION[video][idioma];
    const fin = tramos[frase + 1] ? tramos[frase + 1].t : tramos[frase].t + 4;
    const segundo = tramos[frase].t + (fin - tramos[frase].t) * 0.6;
    aWebp(path.join(WEB, 'video', `${video}-${idioma}.mp4`), path.join(WEB, 'video', `${video}-${idioma}.webp`), 80,
      ['-ss', segundo.toFixed(2)]);
  }
}

/** La miniatura de WhatsApp y LinkedIn: el título y el gráfico de la portada. */
async function miniatura(navegador) {
  const p = await navegador.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
  await p.addInitScript(() => localStorage.setItem('mvstudio_lang', 'es'));
  await p.goto(process.env.SITIO || 'http://127.0.0.1:8790/', { waitUntil: 'networkidle' });
  await p.addStyleTag({ content: `
    .barra, .portada .bajada, .ctas, .nota, .plazos, .lecturas, .origen, .claves, .vista-cabeza { display: none !important; }
    .portada { height: 630px; padding: 46px 0 0 !important; } .portada-texto { display: block; }
    .portada h1 { font-size: 66px; max-width: 1000px; } .vista { margin-top: 10px; } .lienzo { height: 400px; }
    .portada::before { content: "MV AutoML Studio"; display: block; font: 650 24px Archivo; color: #f2b441; padding: 0 48px 14px; }` });
  await p.evaluate(() => window.dispatchEvent(new Event('resize')));
  await p.waitForTimeout(2600);
  await p.screenshot({ path: path.join(WEB, 'og.png'), clip: { x: 0, y: 0, width: 1200, height: 630 } });
  console.log(`og.png: ${(fs.statSync(path.join(WEB, 'og.png')).size / 1024).toFixed(0)} KB`);
}

(async () => {
  const que = process.argv[2];
  if (que !== 'miniatura' && !DATOS[que]) throw new Error('uso: capturas_sitio.cjs es|en|pt|miniatura');
  fs.mkdirSync(DESTINO, { recursive: true });
  const navegador = await chromium.launch(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : {});
  try {
    if (que === 'miniatura') { await miniatura(navegador); return; }
    await pantallas(navegador, que);
    tapas(que);
  } finally {
    await navegador.close();
  }
})().catch((e) => { console.error(e.message); process.exitCode = 1; });
