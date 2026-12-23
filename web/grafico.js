/* El gráfico de la portada: la salida real del motor (datos-proyeccion.js).
   A la izquierda lo que pasó, a la derecha lo que viene. Se dibuja a mano en
   SVG para no pedirle nada a nadie. */
var REGION = { es: "es-UY", pt: "pt-BR", en: "en-US" };
/* Cuánta historia acompaña a cada plazo: con toda, un año adelante se ve chico. */
var HISTORIA = { 12: 36, 24: 48, 60: 60 };
/* En el celular entra la mitad: se recorta el pasado, no lo que viene. */
var HISTORIA_ANGOSTA = { 12: 18, 24: 24, 60: 36 };
var ANGOSTO = 600;
var G = { lang: "es", meses: 24, puntos: [], cortes: {}, x: null, y: null, alto: 0, elegido: -1 };
var MARGEN = { arriba: 30, derecha: 14, abajo: 28, izquierda: 34 };

function numero(v, decimales, lang) {
  return new Intl.NumberFormat(REGION[lang], { minimumFractionDigits: decimales, maximumFractionDigits: decimales }).format(v);
}
function millones(miles, decimales) { return numero(miles / 1000, decimales, G.lang) + FRASES[G.lang].millones; }
function porciento(v, decimales, conSigno) {
  return (conSigno && v > 0 ? "+" : "") + numero(v, decimales, G.lang) + (G.lang === "en" ? "%" : " %");
}
function nombreMes(mes) {
  var p = mes.split("-");
  return new Intl.DateTimeFormat(REGION[G.lang], { month: "short", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(Number(p[0]), Number(p[1]) - 1, 15)));
}

/* La serie que se ve con el plazo elegido, en una sola lista de meses. */
function armarPuntos(meses, ancho) {
  var pasado = PROYECCION.historico.slice(-(ancho < ANGOSTO ? HISTORIA_ANGOSTA : HISTORIA)[meses]);
  var viene = PROYECCION.futuro.slice(0, meses);
  G.puntos = pasado.concat(viene);
  G.cortes = {
    hoy: pasado.length - 1,
    ciego: pasado.findIndex(function (p) { return p.ciego != null; }),
    lejos: pasado.length + viene.findIndex(function (p) { return !p.medido; })
  };
  if (viene.every(function (p) { return p.medido; })) G.cortes.lejos = -1;
}

function escalas(ancho, alto) {
  var bajos = G.puntos.map(function (p) { return p.min != null ? p.min : Math.min(p.real, p.ciego || p.real); });
  var altos = G.puntos.map(function (p) { return p.max != null ? p.max : Math.max(p.real, p.ciego || p.real); });
  var desde = Math.floor(Math.min.apply(null, bajos) / 1000) * 1000;
  var hasta = Math.ceil(Math.max.apply(null, altos) / 500) * 500;
  var util = { ancho: ancho - MARGEN.izquierda - MARGEN.derecha, alto: alto - MARGEN.arriba - MARGEN.abajo };
  G.alto = alto;
  G.x = function (i) { return MARGEN.izquierda + util.ancho * i / (G.puntos.length - 1); };
  G.y = function (v) { return MARGEN.arriba + util.alto * (1 - (v - desde) / (hasta - desde)); };
  return { desde: desde, hasta: hasta };
}

function camino(pares) {
  return pares.map(function (p, i) { return (i ? "L" : "M") + G.x(p[0]).toFixed(1) + " " + G.y(p[1]).toFixed(1); }).join("");
}
function valorDe(p) { return p.valor != null ? p.valor : p.real; }
/* La línea de lo que viene arranca en el último mes real: sin ese punto queda
   un hueco justo donde el ojo pasa de una a otra. */
function tramo(desde, hasta, aCiegas) {
  return camino(G.puntos.slice(desde, hasta + 1).map(function (p, i) { return [desde + i, aCiegas ? p.ciego : valorDe(p)]; }));
}

function dibujarEjes(e, ancho) {
  var s = "", piso = G.alto - MARGEN.abajo;
  for (var v = e.desde; v <= e.hasta; v += 1000) {
    s += '<line class="malla" x1="' + MARGEN.izquierda + '" x2="' + (ancho - MARGEN.derecha) + '" y1="' + G.y(v) + '" y2="' + G.y(v) + '"/>' +
         '<text x="' + (MARGEN.izquierda - 10) + '" y="' + (G.y(v) + 4) + '" text-anchor="end">' + v / 1000 + "</text>";
  }
  var ultimo = -99;
  G.puntos.forEach(function (p, i) {
    if (p.mes.slice(5) !== "01" || G.x(i) - ultimo < 46 || G.x(i) > ancho - 30) return;
    ultimo = G.x(i);
    s += '<text x="' + G.x(i).toFixed(1) + '" y="' + (piso + 20) + '" text-anchor="middle">' + p.mes.slice(0, 4) + "</text>";
  });
  return s;
}

function dibujarSeries() {
  var c = G.cortes, n = G.puntos.length - 1, fin = c.lejos < 0 ? n : c.lejos - 1;
  var arriba = [[c.hoy, G.puntos[c.hoy].real]], abajo = [];
  for (var i = c.hoy + 1; i <= n; i++) { arriba.push([i, G.puntos[i].max]); abajo.unshift([i, G.puntos[i].min]); }
  return '<path class="franja" d="' + camino(arriba) + camino(abajo).replace("M", "L") + 'Z"/>' +
    '<path class="l-ciego" d="' + tramo(c.ciego, c.hoy, true) + '"/>' +
    '<path class="l-real" d="' + tramo(0, c.hoy) + '"/>' +
    '<path class="l-viene" d="' + tramo(c.hoy, fin) + '"/>' +
    (c.lejos < 0 ? "" : '<path class="l-viene l-lejos" d="' + tramo(fin, n) + '"/>');
}

function dibujar() {
  var caja = document.getElementById("lienzo");
  var ancho = caja.clientWidth, alto = caja.clientHeight;
  if (!ancho || !alto) return;
  armarPuntos(G.meses, ancho);
  var e = escalas(ancho, alto), c = G.cortes, piso = alto - MARGEN.abajo;
  caja.innerHTML = '<svg viewBox="0 0 ' + ancho + " " + alto + '" aria-hidden="true">' + dibujarEjes(e, ancho) +
    '<rect class="a-ciegas" x="' + G.x(c.ciego) + '" y="' + MARGEN.arriba + '" width="' + (G.x(c.hoy) - G.x(c.ciego)) + '" height="' + (piso - MARGEN.arriba) + '"/>' +
    (G.x(c.hoy) - G.x(c.ciego) < 130 ? "" : '<text class="nota" x="' + (G.x(c.ciego) + 10) + '" y="' + (MARGEN.arriba + 20) + '">' + FRASES[G.lang].tapados + "</text>") +
    '<g class="trazo">' + dibujarSeries() + "</g>" +
    '<line class="hoy" x1="' + G.x(c.hoy) + '" x2="' + G.x(c.hoy) + '" y1="' + (MARGEN.arriba - 8) + '" y2="' + piso + '"/>' +
    '<text class="rotulo" x="' + G.x(c.hoy) + '" y="' + (MARGEN.arriba - 14) + '" text-anchor="middle">' + FRASES[G.lang].hoy + "</text>" +
    '<g id="mira"></g></svg><div class="globo" id="globo" hidden></div>';
  G.elegido = -1;
}

function filaGlobo(nombre, valor) { return "<div><span>" + nombre + "</span><span>" + valor + "</span></div>"; }

function mostrarMes(i) {
  var caja = document.getElementById("lienzo"), globo = document.getElementById("globo");
  if (!globo) return;
  i = Math.max(0, Math.min(G.puntos.length - 1, i));
  G.elegido = i;
  var p = G.puntos[i], f = FRASES[G.lang], x = G.x(i), y = G.y(valorDe(p)), futuro = p.valor != null;
  document.getElementById("mira").innerHTML =
    '<line class="mira" x1="' + x + '" x2="' + x + '" y1="' + MARGEN.arriba + '" y2="' + (G.alto - MARGEN.abajo) + '"/>' +
    '<circle class="punto" cx="' + x + '" cy="' + y + '" r="5.5" fill="var(' + (futuro ? "--viene-n" : "--real-n") + ')"/>';
  globo.innerHTML = "<b>" + nombreMes(p.mes) + "</b>" +
    (futuro ? filaGlobo(f.viene, millones(p.valor, 2)) + filaGlobo(f.margen, numero(p.min / 1000, 1, G.lang) + " – " + millones(p.max, 1)) +
              (p.medido ? "" : "<div>" + f.lejos + "</div>")
            : filaGlobo(f.real, millones(p.real, 2)) + (p.ciego != null ? filaGlobo(f.ciego, millones(p.ciego, 2)) : ""));
  globo.hidden = false;
  var lado = x + 16 + globo.offsetWidth > caja.clientWidth ? x - 16 - globo.offsetWidth : x + 16;
  globo.style.transform = "translate(" + Math.max(0, lado) + "px," + Math.max(0, Math.min(y - 40, G.alto - globo.offsetHeight - 30)) + "px)";
}

function ocultarMes() {
  G.elegido = -1;
  var globo = document.getElementById("globo"), mira = document.getElementById("mira");
  if (globo) globo.hidden = true;
  if (mira) mira.innerHTML = "";
}

function pintarTabla() {
  var f = FRASES[G.lang], todosLosMeses = PROYECCION.historico.concat(PROYECCION.futuro);
  var celda = function (v) { return "<td>" + (v == null ? "" : numero(v / 1000, 2, G.lang)) + "</td>"; };
  document.getElementById("tabla").innerHTML = "<table><thead><tr>" +
    [f.mesCol, f.real, f.ciego, f.viene, f.margen].map(function (t) { return '<th scope="col">' + t + "</th>"; }).join("") + "</tr></thead><tbody>" +
    todosLosMeses.map(function (p) {
      return "<tr><td>" + nombreMes(p.mes) + "</td>" + celda(p.real) + celda(p.ciego) + celda(p.valor) + "<td>" +
        (p.min == null ? "" : numero(p.min / 1000, 2, G.lang) + " – " + numero(p.max / 1000, 2, G.lang)) + "</td></tr>";
    }).join("") + "</tbody></table>";
}

function pintarProyeccion(lang) {
  var r = PROYECCION.resumen;
  G.lang = lang;
  document.getElementById("k-proximos").textContent = millones(r.proximos12, 1);
  document.getElementById("k-variacion").textContent = porciento(r.variacion, 1, true);
  document.getElementById("k-error").textContent = porciento(r.error, 1);
  document.getElementById("k-repetir").textContent = porciento(r.errorRepetir, 1);
  pintarTabla();
  dibujar();
}

function armarProyeccion() {
  var caja = document.getElementById("lienzo"), botones = document.querySelectorAll("#plazos button");
  botones.forEach(function (b) {
    b.addEventListener("click", function () {
      G.meses = Number(b.getAttribute("data-meses"));
      botones.forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
      dibujar();
    });
  });
  function seguir(ev) {
    var x = ev.clientX - caja.getBoundingClientRect().left;
    var paso = G.x(1) - G.x(0);
    mostrarMes(Math.round((x - MARGEN.izquierda) / paso));
  }
  caja.addEventListener("pointermove", seguir);
  caja.addEventListener("pointerdown", seguir);
  /* Con el dedo, levantarlo también es «salir»: si se ocultara ahí, el globo no
     se llegaría a leer. En ese caso se va al tocar en otro lado. */
  caja.addEventListener("pointerleave", function (ev) { if (ev.pointerType === "mouse") ocultarMes(); });
  document.addEventListener("pointerdown", function (ev) { if (!caja.contains(ev.target)) ocultarMes(); });
  caja.addEventListener("blur", ocultarMes);
  caja.addEventListener("keydown", function (ev) {
    var paso = { ArrowLeft: -1, ArrowRight: 1 }[ev.key];
    if (!paso) return;
    ev.preventDefault();
    mostrarMes(G.elegido < 0 ? G.cortes.hoy : G.elegido + paso);
  });
  var espera = null;
  window.addEventListener("resize", function () {
    clearTimeout(espera);
    espera = setTimeout(function () { caja.classList.remove("entra"); dibujar(); }, 120);
  });
  setTimeout(function () { caja.classList.remove("entra"); }, 2200);
}
