# Los videos del sitio, en tres idiomas

Tres videos —`recorrido`, `proyeccion` y `tablero`—, cada uno en castellano,
inglés y portugués, con **narración e imagen en el mismo idioma** y subtítulos propios.
Todo se regenera con comandos; no hay ningún paso a mano.

## La cadena

```
web/video/guiones.js          el texto de cada frase
        │
        ├─▶ cronometrar.py         sintetiza, mide y escribe el segundo real de
        │                          cada frase — y los subtítulos
        │
        ├─▶ scripts/grabar_video.cjs   recorre el programa de verdad y filma
        │
        └─▶ generar_voz.py         monta la voz sobre un video ya grabado
```

Una sola fuente para las tres cosas. El subtítulo no puede decir algo distinto
de lo que se escucha porque sale del mismo archivo, y hay una prueba que lo
comprueba (`backend/tests/test_sitio.py`).

## La voz

La de los videos de **MV Kobra AI**, la misma en los tres idiomas, para que los
productos de la casa suenen a uno solo. Es la locución del video del Copiloto,
reproducida con Chatterbox (licencia MIT) en la propia máquina: no hay clave, no
se paga por carácter y el texto no sale a ningún servicio. En castellano
pronuncia la «ll» y la «y» como en el Río de la Plata.

La muestra se baja del repositorio de Kobra, clavada en un commit y con su
huella; los pasos para instalar el motor están arriba de todo en
`web/video/voz_kobra.py`. Sin tarjeta gráfica tarda alrededor de un minuto por
frase, y sólo se vuelve a decir lo que cambió.

La muestra habla castellano. En inglés y en portugués la misma voz se apura, así
que esos idiomas llevan otro ajuste y un tope de velocidad; lo que lo pasa se
estira sin cambiar el tono.

A veces una palabra sale mal dicha aunque el ritmo sea bueno («gatos» por
«datos»). Conviene escuchar todo antes de filmar. Para repetir una sola frase se
anota otra semilla en `web/video/tomas.json`, con el texto como clave:

```json
{ "es": { "Con un clic, prueba distintos métodos sobre tus datos.": 142 } }
```

y se borra su `.mp3` de `web/video/.audio/`. Si después cambia el texto, la
elección deja de valer sola.

Con `MV_VOZ` se puede pedir otra (`edge`, `piper` o `elevenlabs`). Si la voz
elegida falla, el proceso se corta: nunca sigue con otra a mitad de un video.

## Regenerar todo

```bash
# 1. backend levantado, con token
MV_API_TOKEN=tok-video ./scripts/run.sh

# 2. después de tocar cualquier texto de guiones.js
.venv-voz/bin/python web/video/cronometrar.py

# 3. filmar (tres videos × tres idiomas)
MV_API_TOKEN=tok-video node scripts/grabar_video.cjs recorrido es
MV_API_TOKEN=tok-video node scripts/grabar_video.cjs proyeccion en

# 4. con los tres videos de un idioma filmados: las tapas y las pantallas de la página
MV_API_TOKEN=tok-video node scripts/capturas_sitio.cjs es
```

**Un servidor por idioma, y una sola grabación por servidor a la vez.** El dataset
activo lo guarda el servidor: dos grabaciones contra el mismo se lo cambian una a
la otra, y el video sale con los datos equivocados sin que nada falle.

**Al volver a filmar hay que subir la versión.** Vercel sirve `/video/` con caché
de un año, así que quien ya vino al sitio seguiría viendo el video viejo. El
número está en `web/sitio.js` (`VERSION_VIDEO`) y en los `?v=` de
`web/index.html`; una prueba revisa que coincidan. Si cambió la duración, también
la tabla `DURACION`.

`generar_voz.py` sirve para volver a montar la voz sobre un video ya filmado sin
regrabar la imagen. `recuperar_voz.py` rescata la narración de un video anterior
cuando no se puede sintetizar.

## Por qué el audio y la imagen van juntos

Varias cosas los desincronizaban, y están resueltas en el código:

**Los tiempos estaban escritos a ojo.** Cuánto dura una frase depende del
idioma, de la voz y de dónde respira el sintetizador; adivinarlo deja a la voz
hablando de una pantalla que la imagen ya dejó atrás. `cronometrar.py` sintetiza
cada frase, la mide y escribe el segundo en que arranca la siguiente. El
grabador usa esos mismos segundos para mover la pantalla.

**El reloj del grabador no era el del video.** Playwright empieza a grabar
cuando se crea el contexto, pero el recorrido arranca recién cuando la
aplicación cargó. Esos segundos de diferencia corrían el video entero contra el
audio, que se monta contando desde el primer cuadro. Ahora se miden y se
recortan.

**Las pantallas que calculan algo llegaban tarde.** El perfil, el mapa de
correlaciones y el plan de ETL tardan la primera vez que se abren —el plan, más
de veinte segundos—, así que la voz explicaba un cartel de «Cargando». Se
visitan antes de arrancar el reloj, en el tramo que después se recorta.

**Una escena lenta corría a todas las demás.** El bucle esperaba a que cada
escena terminara. Ahora cada una arranca en su segundo exacto y lo que tarde es
problema de ella: manda el guion, no lo que tarde la aplicación.

**La proyección se calcula en cámara, acelerada.** El programa tarda unos veinte
segundos en probar los métodos y la frase dura seis. Es la única escena que el
grabador espera hasta el final: filma el cálculo entero, corre el reloj del guion
lo que sobró y acelera ese pedazo al montar. Se ve el avance de verdad, no un
corte. La página lo avisa: lo único editado son las esperas.

**Las escenas se agarran del contenido, no de una cantidad de píxeles.** Bajar
«420 píxeles» deja la pantalla donde el alto del momento la deje: la voz decía
«las notas escritas a mano» sobre la tarjeta del importe adeudado. Ahora cada
escena lleva a la vista lo que la frase nombra —la ficha del dataset, la tarjeta
de esa columna— y el scroll a ciegas quedó sólo como respaldo.

**Los selectores cuelgan de `.view.active`.** Las pantallas ya visitadas quedan
en el documento, ocultas. Un `.tab` suelto podía ser el de Resultados, y la
espera del primer indicador del tablero encontraba el del Panel —oculto, así que
se agotaban los treinta segundos enteros antes de seguir.

**Adelantarse a una pantalla le come el final a la frase anterior.** Las escenas
que abren algo que tarda arrancan unos segundos antes; con tres segundos de
adelanto, la frase que todavía se escuchaba terminaba sobre la pantalla
siguiente. Con todo precalentado alcanza con uno.

## Otras decisiones que no son obvias

**Se ve el puntero.** Playwright no filma el mouse: los clics parecían ocurrir
solos. El grabador dibuja uno que sigue al movimiento real y marca cada clic con
un anillo.

**Los números del video son los de la portada.** El video de Proyecciones y el
gráfico de `web/index.html` salen del mismo archivo, `ventas_mensuales.csv`
(sintético), a 60 meses. El del sitio lo escribe `scripts/datos_sitio.py`.

**El dataset del video también habla el idioma del video.** Un KPI se llama como
la columna de la que sale, así que filmando el archivo en castellano el video en
inglés mostraba `MontoACobrarVencido` mientras la voz hablaba en inglés.
`examples/traducir.py` escribe los mismos datos con los nombres traducidos
—sólo renombra, no regenera— y el grabador elige el archivo según el idioma.

**La narración no nombra lo técnico.** El número del holdout se ve en pantalla;
la voz no dice «AUC» ni «holdout». Quien mira el video decide si le sirve el
producto, no si entiende la sigla: «cuanto más cerca de uno, mejor separa a los
que pagan de los que no» explica lo mismo y lo entiende cualquiera.

**El audio se cachea por voz y por texto, no por número de tramo.** Al lado de
cada mp3 quedan los dos. Sin el texto, cambiar una frase dejaba el audio viejo en
su lugar y el video seguía diciendo lo de antes mientras el subtítulo mostraba lo
nuevo; sin la voz, cambiar de voz no cambiaba nada.

**Las frases llegan sin aire en las puntas.** Cada audio traía su propio silencio
y a eso se le sumaba la pausa del guion: entre frase y frase quedaban casi dos
segundos, que se oían como demora. Ahora se recorta y la pausa la decide un solo
número, `PAUSA` en `cronometrar.py`.

**La página tiene que cambiar el archivo, no sólo los textos.** Los seis videos
existían desde hacía semanas, pero `setLang()` llamaba a una función
`cambiarVideos()` que no estaba definida en ninguna parte: el visitante que
elegía inglés seguía escuchando la narración en castellano. El HTML no se
compila, así que nadie se enteró. Ahora hay una prueba que revisa que ninguna
página llame a una función que no existe.

**Los subtítulos van encendidos.** En la web el navegador no deja arrancar un
video con sonido sin un click, así que la mayoría lo mira mudo. Sin subtítulo
encendido, la grabación no dice una sola palabra en ningún idioma.

**El ffmpeg de Playwright no sirve para montar la voz.** Viene compilado con
`--disable-everything`: no tiene códecs de audio ni los filtros `adelay`/`amix`.
El grabador busca uno completo —el de `imageio-ffmpeg`, que ya viene con las
dependencias de Python— y verifica que tenga `adelay` antes de usarlo.

**edge-tts necesita que le pasen el proxy.** Detrás de un proxy que intercepta
el tráfico, sin configurarlo la conexión se intenta directa y el error llega
como «certificado inválido» — que hace buscar el problema en los certificados
cuando lo único que faltaba era decirle por dónde salir. Sale de `HTTPS_PROXY`.
