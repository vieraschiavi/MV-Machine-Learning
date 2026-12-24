/* Comportamiento del sitio: idioma, videos, planes, cobro y pedido de demo.
   Sin librerías ni empaquetador. Los textos están en textos.js y el gráfico de
   la portada en grafico.js. */

/* El cobro se arma en /api/crear-pago, del lado del servidor: la credencial de
   MercadoPago vive en una variable de entorno y nunca baja al navegador. */
var CONFIG = { contacto: "vieraschiavi@gmail.com" };
var IDIOMAS = ["es", "pt", "en"];
var IDIOMA_LARGO = { es: "Español", en: "English", pt: "Português" };
/* Los videos se sirven con caché de un año. Cuando se vuelven a filmar hay que
   subir este número (y el del HTML), o quien ya vino sigue viendo el viejo. */
var VERSION_VIDEO = "?v=3";
var DURACION = {
  recorrido:  { es: "1:31", pt: "1:34", en: "1:41" },
  proyeccion: { es: "1:00", pt: "1:01", en: "1:04" },
  tablero:    { es: "0:51", pt: "0:54", en: "0:54" }
};
var CUR = "es";
var CICLO = "mes";
var ORIG = {};

function todos(selector, raiz) {
  return Array.prototype.slice.call((raiz || document).querySelectorAll(selector));
}
function frase(clave) { return FRASES[CUR][clave]; }
function traducir(clave) {
  var dict = CUR === "es" ? ORIG : I18N[CUR];
  return dict[clave] != null ? dict[clave] : ORIG[clave];
}

/* ── idioma ─────────────────────────────────────────────────────────────── */
function guardarOriginales() {
  ORIG.titulo = document.title;
  todos("[data-i]").forEach(function (el) { ORIG[el.getAttribute("data-i")] = el.innerHTML; });
  todos("[data-alt]").forEach(function (el) { ORIG[el.getAttribute("data-alt")] = el.alt; });
}

function setLang(lang) {
  CUR = lang;
  document.documentElement.lang = lang;
  document.title = traducir("titulo");
  todos("[data-i]").forEach(function (el) { el.innerHTML = traducir(el.getAttribute("data-i")); });
  todos("[data-alt]").forEach(function (el) { el.alt = traducir(el.getAttribute("data-alt")); });
  todos("[data-captura]").forEach(function (el) {
    var ruta = "capturas/" + el.getAttribute("data-captura") + "-" + lang + ".webp";
    if (el.getAttribute("src") !== ruta) el.setAttribute("src", ruta);
  });
  todos("[data-num]").forEach(function (el) { el.textContent = numero(Number(el.getAttribute("data-num")), 2, lang); });
  todos(".lang button").forEach(function (b) {
    var es = b.getAttribute("data-lang") === lang;
    b.classList.toggle("on", es);
    b.setAttribute("aria-pressed", String(es));
  });
  try { localStorage.setItem("mvstudio_lang", lang); } catch (e) { /* sin almacenamiento, se elige de nuevo */ }
  pintarPrecios();
  cambiarVideos(lang);
  pintarProyeccion(lang);
}

/* ── videos ─────────────────────────────────────────────────────────────── */
/* Cada video existe en los tres idiomas, narrado y subtitulado, pero el
   navegador se queda con el que cargó primero. Elegir inglés y seguir
   escuchando la voz en castellano es peor que no tener el video en inglés:
   parece que el producto tampoco habla el idioma.

   Se cambia el archivo, no sólo los textos de alrededor. Y sólo cuando el
   idioma cambió de verdad: `load()` rebobina, y llamarlo de gusto le corta la
   reproducción a quien está mirando. */
function cambiarVideos(lang) {
  todos("[data-dura]").forEach(function (el) { el.textContent = DURACION[el.getAttribute("data-dura")][lang]; });
  todos("video[data-video]").forEach(function (v) {
    if (v.dataset.lang === lang) return;
    var base = "video/" + v.getAttribute("data-video") + "-" + lang;
    var andaba = !v.paused && !v.ended;
    v.dataset.lang = lang;
    v.poster = base + ".webp" + VERSION_VIDEO;
    todos("source", v).forEach(function (s) {
      var ext = s.type === "video/webm" ? "webm" : "mp4";
      s.setAttribute("src", base + "." + ext + VERSION_VIDEO);
    });
    todos("track", v).forEach(function (t) { t.remove(); });
    var pista = document.createElement("track");
    pista.kind = "subtitles";
    pista.srclang = lang;
    pista.label = IDIOMA_LARGO[lang];
    pista.setAttribute("default", "");
    pista.src = base + ".vtt" + VERSION_VIDEO;
    v.appendChild(pista);
    v.load();
    encenderSubtitulos(v);
    if (andaba) reproducir(v);
  });
}

/* El atributo `default` no alcanza en todos los navegadores. En la web casi
   nadie le da al sonido: sin subtítulo, el video es mudo en cualquier idioma. */
function encenderSubtitulos(v) {
  if (v.textTracks && v.textTracks.length) v.textTracks[0].mode = "showing";
}
function reproducir(v) {
  var p = v.play();
  if (p && p.catch) p.catch(function () { /* el navegador pide un clic: queda el botón de play */ });
}

function elegirVideo(solapa) {
  todos('[role="tab"]').forEach(function (t) {
    var es = t === solapa;
    var panel = document.getElementById(t.getAttribute("aria-controls"));
    t.setAttribute("aria-selected", String(es));
    t.tabIndex = es ? 0 : -1;
    panel.hidden = !es;
    if (!es) panel.querySelector("video").pause();
  });
}

function armarVideos() {
  var solapas = todos('[role="tab"]');
  solapas.forEach(function (t, i) {
    t.addEventListener("click", function () { elegirVideo(t); });
    t.addEventListener("keydown", function (ev) {
      var paso = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[ev.key];
      if (!paso) return;
      ev.preventDefault();
      var otra = solapas[(i + paso + solapas.length) % solapas.length];
      elegirVideo(otra);
      otra.focus();
    });
  });
  todos("video[data-video]").forEach(encenderSubtitulos);
}

/* ── planes ─────────────────────────────────────────────────────────────── */
function pintarPrecios() {
  var por = POR[CICLO];
  ["pro", "emp"].forEach(function (k) {
    var p = PRECIOS[CICLO][k];
    document.querySelector('[data-precio="' + k + '"]').innerHTML =
      "<small>US$ </small>" + p.usd + "<small>" + por.unidad[CUR] + "</small>";
    document.querySelector('[data-uyu="' + k + '"]').textContent = "≈ $U " + p.uyu + por.pesos[CUR];
    document.querySelector('[data-per="' + k + '"]').textContent = por[k][CUR];
  });
  todos(".ptoggle button").forEach(function (b) {
    var es = b.getAttribute("data-ciclo") === CICLO;
    b.classList.toggle("on", es);
    b.setAttribute("aria-pressed", String(es));
  });
}

/* El cobro lo arma el servidor. Si todavía no está configurado, en vez de dejar
   al visitante sin salida se abre un correo con el plan elegido. */
function comprar(a) {
  var plan = a.getAttribute("data-plan");
  var clave = (plan === "Empresa" ? "empresa" : "profesional") + (CICLO === "mes" ? "-mes" : "-anio");
  a.textContent = frase("pago");
  a.style.pointerEvents = "none";
  fetch("/api/crear-pago", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ plan: clave })
  }).then(function (r) {
    return r.json().then(function (d) { return { ok: r.ok, d: d }; });
  }).then(function (res) {
    if (res.ok && res.d.url) { window.location.href = res.d.url; return; }
    porCorreo(plan);
  }).catch(function () { porCorreo(plan); }).finally(function () {
    a.innerHTML = traducir(a.getAttribute("data-i"));
    a.style.pointerEvents = "";
  });
}

function porCorreo(plan) {
  var cuerpo = frase("hola") + plan + " (" + frase(CICLO) + ").";
  window.location.href = "mailto:" + CONFIG.contacto +
    "?subject=" + encodeURIComponent(frase("asunto") + ": " + plan) +
    "&body=" + encodeURIComponent(cuerpo);
}

/* ── pedido de demo ─────────────────────────────────────────────────────── */
/* El instalador no se descarga solo: quien quiere verlo lo pide y se agenda. */
function pedirDemo(form, boton, msg) {
  msg.className = "fmsg";
  msg.textContent = "";
  boton.disabled = true;
  boton.textContent = frase("fenv");
  fetch("/api/solicitar-demo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      nombre: form.nombre.value, empresa: form.empresa.value, pais: form.pais.value,
      correo: form.correo.value, telefono: form.telefono.value, mensaje: form.mensaje.value,
      web: form.web.value            /* el campo trampa viaja tal cual */
    })
  }).then(function (r) {
    return r.json().then(function (d) { return { ok: r.ok, d: d }; });
  }).then(function (res) {
    if (!res.ok) throw new Error(res.d && res.d.error);
    /* El formulario se reemplaza por la confirmación: dejarlo en pantalla
       invita a mandar el mismo pedido tres veces. */
    todos(".ff, .ff2, button, .dlmini", form).forEach(function (el) { el.style.display = "none"; });
    msg.className = "fmsg bien";
    msg.textContent = frase("fok");
  }).catch(function (err) {
    msg.className = "fmsg mal";
    msg.textContent = (err && err.message) || frase("ferr");
    boton.disabled = false;
    boton.innerHTML = traducir("dbtn");
  });
}

/* ── arranque ───────────────────────────────────────────────────────────── */
function armarMenu() {
  var boton = document.getElementById("menu");
  var enlaces = document.getElementById("enlaces");
  function abrir(si) {
    enlaces.classList.toggle("abierto", si);
    boton.setAttribute("aria-expanded", String(si));
  }
  boton.addEventListener("click", function () { abrir(!enlaces.classList.contains("abierto")); });
  enlaces.addEventListener("click", function () { abrir(false); });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") abrir(false); });
}

function idiomaInicial() {
  var guardado = null;
  try { guardado = localStorage.getItem("mvstudio_lang"); } catch (e) { /* se usa el del navegador */ }
  var nav = (navigator.language || "es").slice(0, 2).toLowerCase();
  return [guardado, nav].filter(function (l) { return IDIOMAS.indexOf(l) >= 0; })[0] || "es";
}

(function () {
  guardarOriginales();
  armarMenu();
  armarVideos();
  armarProyeccion();
  todos(".lang button").forEach(function (b) {
    b.addEventListener("click", function () { setLang(b.getAttribute("data-lang")); });
  });
  todos(".ptoggle button").forEach(function (b) {
    b.addEventListener("click", function () { CICLO = b.getAttribute("data-ciclo"); pintarPrecios(); });
  });
  todos(".js-pago").forEach(function (a) {
    a.addEventListener("click", function (ev) { ev.preventDefault(); comprar(a); });
  });
  var form = document.getElementById("formDemo");
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    pedirDemo(form, document.getElementById("btnDemo"), document.getElementById("msgDemo"));
  });
  setLang(idiomaInicial());
})();
