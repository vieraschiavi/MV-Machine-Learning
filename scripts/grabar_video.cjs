/**
 * Graba los videos del sitio recorriendo el programa de verdad.
 *
 * Existe porque la primera versión de estos videos se hizo a mano y no quedó
 * guión: cuando se corrigió el mapa de correlaciones en el programa, el video
 * siguió mostrando la versión rota y nadie tenía cómo rehacerlo. Un video que
 * no se puede regenerar envejece mal — muestra un producto que ya no existe.
 *
 * Qué hace:
 *   1. se conecta a un backend ya levantado, con un dataset y un modelo
 *      entrenado (los prepara `preparar()` si faltan);
 *   2. abre el programa en Chromium y lo recorre siguiendo los tiempos de
 *      `web/video/guiones.js`, para que la imagen acompañe a la narración;
 *   3. monta el audio ya sintetizado en `web/video/.audio/` y escribe el mp4
 *      y el webm en `web/video/`.
 *
 * Uso:
 *   MV_PORT=8912 MV_API_TOKEN=... node scripts/grabar_video.cjs recorrido es
 *   MV_PORT=8912 MV_API_TOKEN=... node scripts/grabar_video.cjs tablero en
 *   MV_PORT=8912 MV_API_TOKEN=... node scripts/grabar_video.cjs proyeccion pt
 *
 * El audio NO se sintetiza acá: eso lo hace `web/video/generar_voz.py`. Si se
 * cambia el texto de la narración hay que correr ese primero.
 */
const { chromium } = require('playwright');
const { execFileSync, spawnSync } = require('node:child_process');

/** ffmpeg explica sus fallas por stderr; sin esto llegan como un array de bytes. */
function ffmpeg(args) {
  try {
    return execFileSync(FFMPEG, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  } catch (e) {
    const detalle = (e.stderr || Buffer.alloc(0)).toString('utf8').trim().split('\n');
    throw new Error(`ffmpeg falló:\n${detalle.slice(-15).join('\n')}`);
  }
}
const fs = require('node:fs');
const path = require('node:path');

const RAIZ = path.resolve(__dirname, '..');
const DIR_VIDEO = path.join(RAIZ, 'web', 'video');
const AUDIO = path.join(DIR_VIDEO, '.audio');
const PORT = process.env.MV_PORT || '8912';
const TOKEN = process.env.MV_API_TOKEN || 'tok-video';
const BASE = `http://127.0.0.1:${PORT}`;
const NOMBRE = (process.argv[2] || 'recorrido').toLowerCase();
const IDIOMA = (process.argv[3] || 'es').toLowerCase();
const ANCHO = 1440;
const ALTO = 810;

// Chromium y ffmpeg vienen con Playwright; en este contenedor no están en PATH.
const buscar = (patron) => {
  const raiz = process.env.PLAYWRIGHT_BROWSERS_PATH || '/opt/pw-browsers';
  const dir = fs.readdirSync(raiz).find((d) => d.startsWith(patron));
  return dir ? path.join(raiz, dir) : null;
};
const CHROME = process.env.CHROME_BIN
  || path.join(buscar('chromium-') || '', 'chrome-linux', 'chrome');
// El ffmpeg que trae Playwright está compilado con `--disable-everything`: sólo
// sabe grabar webm mudo. No tiene ni códecs de audio ni los filtros para montar
// la narración, así que se prefiere uno completo. El de `imageio-ffmpeg` (que ya
// viene con las dependencias de Python) es una compilación estática entera.
const ffmpegCompleto = () => {
  const candidatos = [
    process.env.FFMPEG_BIN,
    ...['/usr/local/lib/python3.11/dist-packages', '/usr/lib/python3/dist-packages']
      .map((d) => path.join(d, 'imageio_ffmpeg', 'binaries'))
      .flatMap((d) => {
        try { return fs.readdirSync(d).map((f) => path.join(d, f)); } catch { return []; }
      })
      .filter((f) => path.basename(f).startsWith('ffmpeg-linux')),
    '/usr/bin/ffmpeg', '/usr/local/bin/ffmpeg',
  ].filter(Boolean);
  for (const c of candidatos) {
    if (!fs.existsSync(c)) continue;
    try {
      const filtros = execFileSync(c, ['-hide_banner', '-filters'], { stdio: ['ignore', 'pipe', 'ignore'] });
      if (/\badelay\b/.test(filtros.toString())) return c;   // el recortado no lo tiene
    } catch { /* no sirve, se prueba el siguiente */ }
  }
  throw new Error('no hay un ffmpeg completo: hace falta uno con adelay/amix y códecs de audio');
};
const FFMPEG = ffmpegCompleto();

/** Los tiempos de la narración salen del guión, no de números sueltos acá. */
function guion(video, idioma) {
  const src = fs.readFileSync(path.join(DIR_VIDEO, 'guiones.js'), 'utf8');
  const window = {};
  new Function('window', src)(window);
  const tramos = window.NARRACION?.[video]?.[idioma];
  if (!tramos) throw new Error(`no hay guión para ${video}/${idioma}`);
  return tramos;
}

const api = async (ruta, opciones = {}) => {
  const r = await fetch(BASE + ruta, {
    ...opciones,
    headers: { 'X-MV-Token': TOKEN, ...(opciones.headers || {}) },
  });
  if (!r.ok) throw new Error(`${ruta} respondió ${r.status}`);
  return r.json();
};

// El dataset del video también habla el idioma del video.
//
// Los KPIs y los ejes se llaman como las columnas: filmando el archivo en
// castellano, el video en inglés mostraba `MontoDeuda` y `PromesasCumplidas`
// mientras la voz hablaba en inglés. Los números son los mismos en los tres
// —`examples/traducir.py` sólo renombra— así que los videos se pueden comparar
// cuadro a cuadro.
const DATOS = {
  es: { archivo: 'gestiones_con_texto.csv', nombre: 'gestiones_con_texto',
        objetivo: 'Pago30d', clave: 'IdGestion', texto: 'NotaGestor',
        escribir: 'si el cliente va a pagar en los proximos 30 dias',
        panel: 'cobranzas_panel.xlsx', panelNombre: 'cobranzas_panel',
        pregunta: 'cual es el total cobrado',
        ventas: { archivo: 'ventas_mensuales.csv', nombre: 'ventas_mensuales',
                  tiempo: 'Fecha', valor: 'Ventas', pais: 'Pais',
                  mueven: ['PrecioPromedio', 'Publicidad'] } },
  en: { archivo: 'gestiones_con_texto-en.csv', nombre: 'collection_actions',
        objetivo: 'PaidIn30d', clave: 'ActionId', texto: 'AgentNote',
        escribir: 'whether the customer will pay in the next 30 days',
        panel: 'cobranzas_panel-en.xlsx', panelNombre: 'collections_panel',
        pregunta: 'what is the total collected',
        ventas: { archivo: 'ventas_mensuales-en.csv', nombre: 'monthly_sales',
                  tiempo: 'Date', valor: 'Sales', pais: 'Country',
                  mueven: ['AveragePrice', 'Advertising'] } },
  pt: { archivo: 'gestiones_con_texto-pt.csv', nombre: 'acoes_de_cobranca',
        objetivo: 'Pagou30d', clave: 'IdAcao', texto: 'NotaOperador',
        escribir: 'se o cliente vai pagar nos proximos 30 dias',
        panel: 'cobranzas_panel-pt.xlsx', panelNombre: 'painel_de_cobrancas',
        pregunta: 'qual e o total recebido',
        ventas: { archivo: 'ventas_mensuales-pt.csv', nombre: 'vendas_mensais',
                  tiempo: 'Data', valor: 'Vendas', pais: 'Pais',
                  mueven: ['PrecoMedio', 'Publicidade'] } },
};

/** Sube un archivo de `examples/` si ese dataset todavía no está cargado. */
async function dataset(archivo, nombre) {
  const { datasets = [] } = await api('/api/datasets');
  // Por nombre exacto: con una coincidencia parcial los tres idiomas se
  // quedaban con el primero que se hubiera cargado, y el video en inglés
  // terminaba filmando el dataset en castellano.
  const ya = datasets.find((d) => d.name === nombre);
  if (ya) return ya;
  const cuerpo = fs.readFileSync(path.join(RAIZ, 'examples', archivo));
  const q = new URLSearchParams({ filename: archivo, name: nombre });
  const r = await api(`/api/datasets/upload-stream?${q}`, { method: 'POST', body: cuerpo });
  console.log(`dataset cargado: ${r.dataset.id} (${nombre})`);
  return r.dataset;
}

/** Espera a que termine un trabajo del programa. */
async function terminar(trabajo, etiqueta) {
  process.stdout.write(etiqueta);
  for (let i = 0; i < 180; i++) {
    const st = await api(`/api/jobs/${trabajo.id}`);
    if (st.status === 'terminado') { console.log(' · listo'); return; }
    if (st.status === 'error') throw new Error(st.error);
    process.stdout.write('.');
    await new Promise((r) => setTimeout(r, 2000));
  }
  throw new Error(`${etiqueta}: no terminó a tiempo`);
}

/** Las ventas mensuales con una proyección a cinco años ya guardada. */
async function prepararVentas({ ventas: v }) {
  const ds = await dataset(v.archivo, v.nombre);
  const guardadas = await api('/api/pronostico');
  if (!guardadas.some((g) => g.dataset_id === ds.id)) {
    await terminar(await api('/api/pronostico', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: ds.id, columna_tiempo: v.tiempo, columna_valor: v.valor, agregacion: 'sum',
        dimension: v.pais, explicativas: v.mueven, horizonte: 60, profundidad: 'normal',
      }),
    }), 'proyectando');
  }
  return ds;
}

/** Deja el programa con un dataset y un modelo entrenado para poder filmarlo. */
async function preparar() {
  const cfg = DATOS[IDIOMA] || DATOS.es;
  if (NOMBRE === 'tablero') return dataset(cfg.panel, cfg.panelNombre);
  if (NOMBRE === 'proyeccion') return prepararVentas(cfg);
  await prepararVentas(cfg);          // el recorrido termina mirando para adelante
  const ds = await dataset(cfg.archivo, cfg.nombre);
  const { models = [] } = await api('/api/automl/models').catch(() => ({ models: [] }));
  if (!models.some((m) => m.dataset_id === ds.id)) {
    const job = await api('/api/automl/train', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: ds.id, target: cfg.objetivo, budget_seconds: 45, max_models: 3,
        shap: true, permutation_importance: true, exclude: [cfg.clave],
      }),
    });
    await terminar(job, 'entrenando');
  }
  return ds;
}

/** Qué se hace en pantalla en cada video, atado a los segundos del guion. */
function escenas(tramos) {
  return ({ tablero: escenasTablero, proyeccion: escenasProyeccion }[NOMBRE] || escenasRecorrido)(tramos);
}

/**
 * Lleva algo a la vista deslizando la pantalla, que se sigue mejor que un salto.
 * Frena antes del borde: arriba quedan fijas la barra y el índice del tablero, y
 * sin ese aire tapaban el título de la tarjeta que la voz está nombrando.
 */
const TAPADO_ARRIBA = 118;
const deslizar = (selector) => async (p) => {
  await p.locator(selector).first().evaluate((e, tapado) => {
    window.scrollTo({ top: e.getBoundingClientRect().top + window.scrollY - tapado, behavior: 'smooth' });
  }, TAPADO_ARRIBA);
};
const subir = async (p) => { await p.evaluate(() => window.scrollTo({ top: 0, behavior: 'smooth' })); };

/** Pasa el dataset activo al de las ventas, como si se eligiera en la barra. */
const elegirVentas = async (p) => {
  const { datasets } = await api('/api/datasets');
  const { id } = datasets.find((d) => d.name === (DATOS[IDIOMA] || DATOS.es).ventas.nombre);
  await p.evaluate(async (ds) => (await import('/assets/js/store.js')).elegirDataset(ds), id);
};

/** Proyecciones: se elige, se calcula de verdad y se recorre el tablero. */
function escenasProyeccion(tramos) {
  const seg = (i) => tramos[i].t;
  const tarjeta = (parte, n) => `.view.active #pron-${parte} .pron-panel >> nth=${n}`;
  return [
    { en: 0, hacer: async (p) => {
        const plegado = p.locator('.view.active .pron-form:not([open]) > summary');
        if (await plegado.count()) await plegado.click();
      } },
    // Se pasa el puntero por lo que la voz nombra: la columna, y por qué se abre.
    { en: seg(1) + 0.6, hacer: async (p) => {
        await p.locator('.view.active .pron-form select').nth(1).hover();
        await p.waitForTimeout(2300);
        await p.locator('.view.active .pron-form select').nth(4).hover();
      } },
    { en: seg(2), hacer: async (p) => {
        const plazos = p.locator('.view.active .pron-horizonte .pron-opcion');
        await plazos.first().click();
        await p.waitForTimeout(1300);
        await plazos.last().click();
      } },
    { en: seg(3), hacer: async (p) => { await p.locator('.view.active .pron-proyectar').click(); } },
    // El cálculo tarda más que la frase que lo explica. Se filma entero y
    // después se acelera hasta que entre: lo que se ve es lo que hace el
    // programa, sólo que más rápido.
    { en: seg(4), acelerar: seg(5) - 0.5 - seg(4), hacer: async (p) => {
        await p.waitForSelector('.view.active .pron-trabajo', { state: 'detached', timeout: 240000 });
        await p.waitForSelector('.view.active .pron-salida:not(.pron-viejo) .pron-tablero', { timeout: 20000 });
      } },
    { en: seg(5) - 0.4, hacer: subir },
    { en: seg(6) - 0.4, hacer: async (p) => {
        await deslizar('.view.active #pron-serie')(p);
        await p.waitForTimeout(2600);
        // El puntero recorre lo que viene, para que se lea un mes con su margen.
        const g = await p.locator('.view.active #pron-serie svg').first().boundingBox();
        for (const x of [0.42, 0.56, 0.66, 0.76]) {
          await p.mouse.move(g.x + g.width * x, g.y + g.height * 0.5);
          await p.waitForTimeout(550);
        }
      } },
    { en: seg(7) - 0.4, hacer: deslizar(tarjeta('serie', 3)) },
    { en: seg(8) - 0.4, hacer: deslizar(tarjeta('modelo', 2)) },
    { en: seg(9) - 0.4, hacer: deslizar('.view.active #pron-mueve') },
    { en: seg(10) - 0.4, hacer: deslizar('.view.active #pron-segmentos') },
    { en: seg(11) - 0.4, hacer: deslizar('.view.active #pron-avisos') },
    { en: seg(12) - 0.4, hacer: async (p) => {
        await subir(p);
        await p.waitForTimeout(1200);
        await p.locator('.view.active .pron-veredicto a').first().click({ timeout: 5000 });
      } },
  ];
}

/** El tablero: se arma solo, se filtra, se exporta y se le pregunta. */
function escenasTablero(tramos) {
  const seg = (i) => tramos[i].t;
  const cfg = DATOS[IDIOMA] || DATOS.es;
  return [
    { en: 0, hacer: async (p) => {
        await p.evaluate(() => { location.hash = '#/dashboard'; });
        // El tablero se calcula al entrar: sin esperar a que aparezca un KPI,
        // los primeros segundos del video son un cartel de «Cargando».
        await p.waitForSelector('.view.active .stat-value', { timeout: 30000 }).catch(() => {});
      } },
    { en: seg(2), hacer: async (p) => { await p.mouse.wheel(0, 300); } },
    // El puntero va de un monto al porcentaje: es la diferencia que explica la voz.
    { en: seg(3), hacer: async (p) => {
        const valores = p.locator('.view.active .stat-value');
        await valores.nth(1).hover();
        await p.waitForTimeout(3000);
        await valores.last().hover();
      } },
    // El clic cae cuando la voz dice «los filtros recalculan»: antes, el cartel de
    // «Cargando» tapaba los indicadores que se estaban explicando. Si el recálculo
    // demora se acelera, para que la frase caiga sobre los números ya filtrados.
    { en: seg(4) - 1.5, acelerar: 2.4, hacer: async (p) => {
        await subir(p);
        const select = p.locator('.view.active select').nth(2);
        if (await select.count()) {
          const opciones = await select.locator('option').allTextContents();
          if (opciones.length > 1) await select.selectOption({ index: 1 });
        }
        const aplicar = p.locator('.view.active .btn-primary').first();
        await aplicar.click({ timeout: 5000 });
        await p.waitForSelector('.view.active .stat-value', { state: 'detached', timeout: 2000 }).catch(() => {});
        await p.waitForSelector('.view.active .stat-value', { timeout: 60000 });
      } },
    { en: seg(5), hacer: async (p) => { await p.mouse.wheel(0, 1400); } },
    { en: seg(6) - 1, hacer: async (p) => {
        const caja = p.locator('.view.active input[type="text"]').last();
        if (!(await caja.count())) return;
        await caja.scrollIntoViewIfNeeded();
        await caja.click();
        // Se escribe con pausas: una pregunta que aparece de golpe no se lee
        // como alguien preguntando.
        await caja.type(cfg.pregunta, { delay: 55 });
        await p.keyboard.press('Enter');
      } },
  ];
}

/** El recorrido: una pantalla por frase, en el segundo en que se dice.
 *
 * Antes eran ocho frases largas para ocho pantallas: la voz seguía hablando
 * treinta segundos de algo que la imagen ya había dejado atrás. Ahora hay una
 * escena por tramo del guion, y los segundos de cada tramo los calculó
 * `cronometrar.py` midiendo el audio de verdad, no a ojo.
 */
function escenasRecorrido(tramos) {
  const seg = (i) => tramos[i].t;
  const cfg = DATOS[IDIOMA] || DATOS.es;
  const ir = (hash) => async (p) => { await p.evaluate((h) => { location.hash = h; }, hash); };
  const bajar = (px) => async (p) => { await p.mouse.wheel(0, px); };
  const arriba = async (p) => { await p.evaluate(() => window.scrollTo({ top: 0 })); };
  // Las pestañas de Exploración: calidad, columnas, datos, correlaciones.
  //
  // Todos los selectores van colgados de `.view.active`: las vistas que ya se
  // visitaron quedan en el documento, ocultas. Un `.tab` suelto podía ser el de
  // Resultados y un `.stat-value` suelto era el del Panel —oculto, así que la
  // espera se agotaba entera antes de seguir.
  const pestania = (n, espera) => async (p) => {
    await p.waitForSelector('.view.active .tab', { timeout: 8000 });
    await p.locator('.view.active .tab').nth(n).click();
    if (espera) await p.waitForSelector(espera, { timeout: 30000 });
  };

  return [
    { en: 0,       hacer: ir('#/overview') },
    { en: seg(1),  hacer: ir('#/data') },
    // «tres mil filas leídas»: se lleva a la vista la ficha del dataset, que es
    // donde está ese número. Bajando una cantidad fija de píxeles la voz decía
    // las filas sobre la mitad del formulario de conexión SQL.
    { en: seg(2),  hacer: async (p) => {
        const ficha = p.locator('.view.active .item').first();
        await ficha.scrollIntoViewIfNeeded({ timeout: 4000 })
          .catch(() => p.mouse.wheel(0, 420));
      } },
    // Un segundo de adelanto alcanza: el perfil viene calculado del
    // precalentamiento. Con dos, en inglés y portugués —donde la frase anterior
    // dura menos— la pantalla se iba mientras la voz todavía contaba las filas.
    { en: seg(3) - 1, hacer: async (p) => {
        await ir('#/explore')(p);
        await pestania(0)(p);
      } },
    { en: seg(4),  hacer: bajar(360) },
    { en: seg(5) - 1, hacer: async (p) => { await arriba(p); await pestania(1)(p); } },
    // «las notas escritas a mano»: la tarjeta de esa columna, buscada por su
    // nombre. Con un scroll a ciegas la voz hablaba de las notas mientras en
    // pantalla estaba el importe adeudado.
    { en: seg(6),  hacer: async (p) => {
        const tarjeta = p.locator(`.view.active .card:has(h3.mono:text-is("${cfg.texto}"))`);
        await tarjeta.scrollIntoViewIfNeeded({ timeout: 4000 })
          .catch(() => p.mouse.wheel(0, 420));
      } },
    // El mapa ya viene calculado del precalentamiento, así que no hace falta
    // adelantarse tres segundos: adelantarse tanto se comía el final del tramo
    // anterior, que hablaba de otra pantalla. Igual se espera al dibujo.
    { en: seg(7) - 1, hacer: async (p) => {
        await arriba(p);
        await pestania(3, '.view.active svg rect')(p);
      } },
    { en: seg(8) - 2, hacer: async (p) => {
        await ir('#/ingenieria')(p);
        await p.waitForSelector('.view.active .card', { timeout: 6000 });
      } },
    // Se escribe el objetivo con pausas entre letras: un texto que aparece de
    // golpe no se lee como alguien escribiendo.
    { en: seg(9),  hacer: async (p) => {
        await ir('#/model')(p);
        const caja = p.locator('.view.active textarea').first();
        await caja.waitFor({ timeout: 20000 });
        await caja.click();
        await caja.fill('');
        await caja.type(cfg.escribir, { delay: 45 });
      } },
    { en: seg(10), hacer: async (p) => {
        await p.locator('[data-rol="identificar"]').click({ timeout: 5000 });
        await p.waitForSelector('.view.active .badge', { timeout: 6000 }).catch(() => {});
      } },
    { en: seg(11), hacer: bajar(120) },
    // El plan de ETL se propone con un clic y tarda un poco: se pide antes de
    // que la voz lo nombre y se espera a que estén los pasos en pantalla.
    { en: seg(12), hacer: async (p) => {
        await ir('#/etl')(p);
        await p.mouse.wheel(0, 200);
      } },
    // Las familias de modelos y el botón de entrenar están al final de la
    // pantalla: hay que bajar de verdad, no un scroll simbólico.
    { en: seg(13), hacer: async (p) => {
        await ir('#/model')(p);
        // La vista se rearma al entrar y termina subiendo al tope: sin esperar
        // a que ese render acabe, el scroll de abajo no llega a ningún lado.
        await p.waitForTimeout(900);
        // Se lleva el botón de entrenar a la vista en vez de bajar a ciegas: la
        // pantalla de modelado cambia de alto según el dataset, y con un scroll
        // de tantos píxeles la voz decía «entrena» sobre otra cosa. El botón se
        // busca por su rol y no por «el último primario», que cambiaba de
        // elemento según lo que hubiera en pantalla y fallaba en silencio.
        const entrenar = p.locator('[data-rol="entrenar"]');
        await entrenar.scrollIntoViewIfNeeded({ timeout: 4000 });
        await p.waitForTimeout(400);
        await entrenar.click({ timeout: 4000 });
      } },
    { en: seg(14) - 2, hacer: async (p) => {
        await ir('#/results')(p);
        // Con el número en pantalla cuando la voz lo menciona, no dos segundos
        // después: se espera al valor, no a un tiempo fijo.
        await p.waitForSelector('.view.active >> text=/0[.,]8/', { timeout: 6000 }).catch(() => {});
      } },
    { en: seg(15), hacer: bajar(260) },
    // Resultados también tiene pestañas: el peso de cada variable vive en la
    // tercera. Haciendo scroll nomás, la voz explicaba las variables sobre la
    // tabla de métricas.
    { en: seg(16) - 1, hacer: async (p) => {
        await arriba(p);
        await p.locator('.view.active .tab').nth(2).click({ timeout: 8000 }).catch(() => {});
      } },
    { en: seg(17), hacer: bajar(320) },
    { en: seg(18) - 1, hacer: ir('#/export') },
    // El cierre mira para adelante: el gráfico con lo que pasó y lo que viene.
    { en: seg(19) - 0.6, hacer: async (p) => {
        await elegirVentas(p);
        await ir('#/proyeccion')(p);
        await p.waitForSelector('.view.active #pron-serie svg', { timeout: 8000 });
        await p.waitForTimeout(1800);
        await deslizar('.view.active #pron-serie')(p);
      } },
  ];
}

/**
 * El puntero. Chromium manejado por programa no lo dibuja, así que en los videos
 * las cosas se abrían solas y no se entendía dónde se había hecho clic.
 */
const PUNTERO = `(() => {
  const armar = () => {
    if (document.getElementById('mv-puntero')) return;
    const n = document.createElement('div');
    n.id = 'mv-puntero';
    n.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;'
      + 'transition:transform .45s cubic-bezier(.3,.7,.2,1);transform:translate(1080px,560px)';
    n.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2l15 11.2-6.6.9L16 21.4l-3 1.4-3.5-7.4L4 20z" fill="#fff" stroke="#0b1424" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(n);
    addEventListener('mousemove', (e) => { n.style.transform = 'translate(' + e.clientX + 'px,' + e.clientY + 'px)'; }, true);
    addEventListener('mousedown', (e) => {
      const o = document.createElement('div');
      o.style.cssText = 'position:fixed;z-index:2147483646;pointer-events:none;width:44px;height:44px;border-radius:50%;'
        + 'border:3px solid #f2b441;left:' + (e.clientX - 22) + 'px;top:' + (e.clientY - 22) + 'px';
      document.documentElement.appendChild(o);
      o.animate([{ transform: 'scale(.3)', opacity: 1 }, { transform: 'scale(1.25)', opacity: 0 }], { duration: 650, easing: 'ease-out' }).onfinish = () => o.remove();
    }, true);
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', armar); else armar();
})()`;

/** Las pantallas que cada video necesita ya calculadas cuando arranca el reloj. */
const PRECALENTAR = {
  tablero: [['#/dashboard', '.view.active .stat-value']],
  proyeccion: [['#/proyeccion', '.view.active .pron-tablero']],
  recorrido: [
    ['#/explore', '.view.active .tab'],
    ['#/ingenieria', '.view.active .card'],
    ['#/model', '.view.active textarea'],
    ['#/results', '.view.active .card'],
  ],
};

/** En qué pantalla empieza cada video. */
const INICIO = { recorrido: '#/overview', tablero: '#/dashboard', proyeccion: '#/proyeccion' };

/** Lo que en el recorrido tarda la primera vez: se calcula fuera de cámara. */
async function calcularLoLento(p) {
  // El plan de ETL es lo más caro de todo: audita columna por columna contra el
  // objetivo y tarda más de veinte segundos. Se pide acá, y la vista lo vuelve
  // a mostrar sola cuando se entra de nuevo, así que en cámara es instantáneo.
  await p.evaluate(() => { location.hash = '#/etl'; });
  await p.locator('.view.active .btn-primary').first().click({ timeout: 10000 })
    .catch(() => {});
  await p.waitForSelector('.view.active .step-row', { timeout: 90000 }).catch(() => {});
  // Las correlaciones son el cálculo más caro: se pide una vez acá.
  await p.evaluate(() => { location.hash = '#/explore'; });
  await p.waitForSelector('.view.active .tab', { timeout: 20000 }).catch(() => {});
  await p.locator('.view.active .tab').nth(3).click().catch(() => {});
  await p.waitForSelector('.view.active svg rect', { timeout: 40000 }).catch(() => {});
  // Se vuelve a la primera pestaña: si Exploración queda abierta en
  // Correlaciones, la escena que debía mostrar la calidad de los datos mostraba
  // el mapa —la vista recuerda la pestaña— y el recorrido arrancaba corrido.
  await p.locator('.view.active .tab').first().click().catch(() => {});
  await p.waitForTimeout(600);
}

/**
 * Los filtros que dejan la imagen lista: se saca lo filmado antes de arrancar y,
 * si hubo una espera, ese pedazo se acelera hasta que dure lo que dice el guion.
 *
 * Se hace corriendo la marca de tiempo de cada cuadro. Partir la imagen en tres
 * y volver a unirla daba lo mismo, pero guardaba el video entero sin comprimir
 * en memoria: más de cuatro gigas por video.
 */
function filtroDeImagen(recorte, espera, duracion) {
  const pasos = [`[0:v]trim=start=${recorte.toFixed(3)}`, 'setpts=PTS-STARTPTS'];
  if (espera) {
    const desde = espera.desde - recorte;
    const hasta = espera.hasta - recorte;
    const ritmo = espera.dura / (hasta - desde);
    const sobra = (hasta - desde) - espera.dura;
    pasos.push(`setpts='if(lt(T,${desde.toFixed(3)}),PTS,if(lt(T,${hasta.toFixed(3)}),`
      + `(${desde.toFixed(3)}+(T-${desde.toFixed(3)})*${ritmo.toFixed(5)})/TB,(T-${sobra.toFixed(3)})/TB))'`, 'fps=25');
  }
  return `${pasos.join(',')},trim=duration=${duracion}[v]`;
}

const audioDe = (i) => path.join(AUDIO, `${NOMBRE}-${IDIOMA}-${String(i).padStart(2, '0')}.mp3`);

/** Segundos que dura un audio, leídos de lo que ffmpeg cuenta del archivo. */
function segundosDe(archivo) {
  const { stderr } = spawnSync(FFMPEG, ['-hide_banner', '-i', archivo], { encoding: 'utf8' });
  const m = /Duration: (\d+):(\d+):([\d.]+)/.exec(stderr);
  if (!m) throw new Error(`no pude medir ${archivo}`);
  return Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]);
}

// Lo que la última pantalla queda a la vista cuando la voz ya terminó: alcanza
// para leerla sin que parezca que el video se colgó en silencio.
const COLA = 3.5;

/** Hasta dónde llega el video: el final de la última frase y un respiro. */
function largoDelVideo(tramos) {
  const ultimo = tramos.length - 1;
  return Math.ceil(tramos[ultimo].t + segundosDe(audioDe(ultimo)) + COLA);
}

/** Une los tramos de audio en una sola pista, cada uno en su segundo. */
function pistaDeAudio(tramos, duracion, salida) {
  const partes = tramos
    .map((tr, i) => ({ tr, i, f: audioDe(i) }))
    .filter((x) => fs.existsSync(x.f));
  if (!partes.length) throw new Error(`no hay audio en ${AUDIO} para ${IDIOMA}`);

  const entradas = partes.flatMap((x) => ['-i', x.f]);
  const retrasos = partes
    .map((x, k) => `[${k}:a]adelay=${Math.round(x.tr.t * 1000)}|${Math.round(x.tr.t * 1000)}[a${k}]`)
    .join(';');
  const mezcla = partes.map((_, k) => `[a${k}]`).join('');
  ffmpeg([
    '-y', ...entradas,
    '-filter_complex',
    `${retrasos};${mezcla}amix=inputs=${partes.length}:normalize=0:dropout_transition=0[out]`,
    '-map', '[out]', '-t', String(duracion), '-ac', '2', '-ar', '48000', salida,
  ], { stdio: 'pipe' });
  return salida;
}

(async () => {
  if (!fs.existsSync(CHROME)) throw new Error(`no encuentro Chromium en ${CHROME}`);
  console.log(`ffmpeg: ${FFMPEG}`);
  const tramos = guion(NOMBRE, IDIOMA);
  const duracion = largoDelVideo(tramos);
  console.log(`${NOMBRE}-${IDIOMA}: ${tramos.length} tramos, ${duracion} s`);

  const ds = await preparar();
  // El dataset activo lo decide el servidor: si antes se filmó otro video, sigue
  // siendo el de aquél.
  if (ds) {
    await api('/api/datasets/active', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dataset_id: ds.id }) });
  }

  const tmp = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'mv-video-'));
  const navegador = await chromium.launch({ executablePath: CHROME });
  // Playwright empieza a grabar cuando se crea el contexto, pero el recorrido
  // empieza recién cuando la aplicación cargó. Esos segundos de diferencia son
  // los que descolocaban todo el video: el audio se monta contando desde el
  // primer cuadro y las escenas se movían contando desde que la app estuvo
  // lista, así que la imagen iba varios segundos atrás de la voz durante todo
  // el recorrido. Se mide la diferencia y se recorta.
  const nacimiento = Date.now();
  const ctx = await navegador.newContext({
    viewport: { width: ANCHO, height: ALTO },
    deviceScaleFactor: 1,
    recordVideo: { dir: tmp, size: { width: ANCHO, height: ALTO } },
  });
  const p = await ctx.newPage();
  await p.addInitScript(PUNTERO);

  // El token viaja como lo inyecta Electron (`window.mvDesktop`), que es de
  // donde lo lee el cliente HTTP del programa. El idioma se fija antes de
  // cargar para que la interfaz ya arranque en el idioma del video.
  await p.addInitScript(([tok, idioma, objetivo]) => {
    window.mvDesktop = { token: tok };
    localStorage.setItem('mv.lang', idioma);
    localStorage.setItem('mv.theme', 'dark');
    // El plan de ETL audita contra la variable objetivo: sin ella, la pantalla
    // que muestra qué columnas se descartan sale vacía.
    if (objetivo) localStorage.setItem('mv.target', objetivo);
  }, [TOKEN, IDIOMA, NOMBRE === 'recorrido' ? (DATOS[IDIOMA] || DATOS.es).objetivo : '']);
  await p.goto(`${BASE}/`, { waitUntil: 'networkidle' });
  await p.waitForTimeout(1500);

  // Precalentamiento, fuera de cámara.
  //
  // El perfil, el mapa de correlaciones y los informes se calculan la primera
  // vez que se abre la pantalla, y eso tarda unos segundos. Filmando en frío,
  // la voz decía «la plataforma te dice qué tiene adentro» sobre un cartel de
  // «Cargando». Se visitan antes de arrancar el reloj y el recorte de arriba
  // los deja fuera del video: cuando el recorrido empieza, todo está pintado.
  for (const [hash, listo] of PRECALENTAR[NOMBRE]) {
    await p.evaluate((h) => { location.hash = h; }, hash);
    await p.waitForSelector(listo, { timeout: 40000 }).catch(() => {});
    await p.waitForTimeout(2500);
  }
  if (NOMBRE === 'recorrido') await calcularLoLento(p);
  await p.evaluate((h) => { location.hash = h; window.scrollTo({ top: 0 }); }, INICIO[NOMBRE]);
  await p.waitForTimeout(1200);

  let arranque = Date.now();
  let espera = null;
  const recorte = (arranque - nacimiento) / 1000;
  console.log(`la app estuvo lista a los ${recorte.toFixed(1)} s de grabación: se recorta`);
  const esperarHasta = async (s) => {
    const falta = arranque + s * 1000 - Date.now();
    if (falta > 0) await p.waitForTimeout(falta);
  };
  // Las escenas NO se esperan.
  //
  // Esperándolas, una que tardaba en encontrar un elemento corría a todas las
  // que venían atrás: el plan de ETL tardaba veinte segundos y el final del
  // recorrido entero quedaba desfasado de la voz. Cada escena arranca en su
  // segundo exacto y lo que tarde es problema de ella; el reloj no la espera.
  // Es el mismo criterio que hace que el audio quede sincronizado: manda el
  // guion, no lo que tarde la aplicación.
  for (const escena of escenas(tramos)) {
    await esperarHasta(escena.en);
    const t0 = Date.now();
    if (escena.acelerar) {
      // La única escena que sí se espera, una por video. El reloj del guion se corre lo que
      // sobró, y ese pedazo de imagen se acelera al montar.
      await escena.hacer(p);
      const tardo = Math.max((Date.now() - t0) / 1000, escena.acelerar);
      await p.waitForTimeout(Math.max(0, t0 + tardo * 1000 - Date.now()));
      espera = { desde: (t0 - nacimiento) / 1000, hasta: (t0 - nacimiento) / 1000 + tardo, dura: escena.acelerar };
      arranque += (tardo - escena.acelerar) * 1000;
      console.log(`  la espera de ${tardo.toFixed(1)} s entra en ${escena.acelerar.toFixed(1)} s`);
      continue;
    }
    escena.hacer(p)
      .then(() => {
        const tardo = (Date.now() - t0) / 1000;
        if (tardo > 1.5) console.warn(`  escena de ${escena.en.toFixed(1)}s: tardó ${tardo.toFixed(1)}s`);
      })
      .catch((e) => console.warn(`escena en ${escena.en}s: ${e.message}`));
  }
  await esperarHasta(duracion);

  await ctx.close();          // recién acá Playwright termina de escribir el webm
  await navegador.close();

  const crudo = fs.readdirSync(tmp).find((f) => f.endsWith('.webm'));
  if (!crudo) throw new Error('Playwright no dejó ningún video');
  const mudo = path.join(tmp, crudo);
  const voz = pistaDeAudio(tramos, duracion, path.join(tmp, 'voz.m4a'));

  const mp4 = path.join(DIR_VIDEO, `${NOMBRE}-${IDIOMA}.mp4`);
  const webm = path.join(DIR_VIDEO, `${NOMBRE}-${IDIOMA}.webm`);
  // `-shortest` con `apad` acotado: sin el tope, el silencio de relleno es
  // infinito y la codificación no termina nunca.
  const comun = ['-y', '-i', mudo, '-i', voz,
    '-filter_complex', `${filtroDeImagen(recorte, espera, duracion)};[1:a]apad=whole_dur=${duracion}[a]`,
    '-map', '[v]', '-map', '[a]', '-t', String(duracion)];
  ffmpeg([...comun, '-c:v', 'libx264', '-preset', 'slow', '-crf', '26',
    '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', mp4]);
  ffmpeg([...comun, '-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '37',
    '-deadline', 'good', '-cpu-used', '3', '-row-mt', '1', '-c:a', 'libopus', '-b:a', '96k', webm]);

  fs.rmSync(tmp, { recursive: true, force: true });
  for (const f of [mp4, webm]) {
    console.log(`${path.basename(f)}: ${(fs.statSync(f).size / 1048576).toFixed(1)} MB`);
  }
})();
