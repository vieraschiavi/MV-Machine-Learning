# MV AutoML Studio

**De cualquier dataset a un modelo validado, sin escribir código.**

Traés un Excel, un CSV o una consulta contra tu servidor SQL; la plataforma
perfila los datos, propone y ejecuta el ETL, entrena y compara modelos para la
variable objetivo que le digas en tus palabras, y devuelve el informe en Excel.
Interfaz en **español, inglés y portugués**, con lectura en voz alta de los
resultados.

---

## Arranque

```bash
git clone https://github.com/vieraschiavi/mv-machine-learning.git
cd mv-machine-learning
./scripts/run.sh            # Windows: scripts\run.bat
```

Se abre en `http://127.0.0.1:8000`. La primera corrida crea el entorno virtual e
instala las dependencias; las siguientes arrancan en segundos.

Manual, si preferís controlar el entorno:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn backend.app.main:app --port 8000
```

Requiere Python 3.11 o superior. No hace falta Node ni compilar nada: la
interfaz son módulos ES nativos.

---

## Qué hace

### 1. Datos, sin límite de tamaño

* **Archivos**: CSV, TXT, TSV, Excel (`xlsx`, `xlsm`, `xls`, `ods`), Parquet y
  JSON. **No hay tope de filas ni de megas**: el archivo se sube por streaming,
  se convierte a Parquet por bloques y se consulta con DuckDB fuera de memoria.
  El límite es el disco, no la RAM.
* **Servidores SQL**: Microsoft Fabric (endpoint SQL, con identidad de Entra
  ID), SQL Server, PostgreSQL, MySQL/MariaDB, SQLite, DuckDB y cualquier otro
  motor vía URL de SQLAlchemy (Oracle, Snowflake, BigQuery, Redshift…). Explorás esquemas y tablas, escribís el `SELECT`, ves la vista
  previa y extraés. Con **varias tablas marcadas** se extraen de una vez: un
  dataset por tabla, y una sin permiso no frena las demás.
* **Azure Analysis Services (el MDW) y modelos de Power BI Premium**: habla
  DAX, no SQL, así que se lee con `EVALUATE` (o `DEFINE … EVALUATE`) en sólo
  lectura. «Explorar tablas» lista los modelos del servidor y las tablas del
  elegido. Usa el conector de Microsoft (ADOMD.NET, con usuario corporativo,
  ventana de Microsoft con MFA o token) que trae Adium All in One: funciona con
  MV AutoML Studio abierto desde la suite (`backend/app/core/conector_aas.py`).
  Desde la suite, además, lo traído en «Conectar una fuente» —una o varias
  fuentes a la vez— entra directo como datasets, sin pasar por un Excel. **El conector es de sólo lectura**, y eso se decide por
  lista blanca: la consulta tiene que empezar con `SELECT` (o con un `WITH` que
  termine en `SELECT`). Enumerar los verbos que escriben no alcanzaba —`VACUUM
  INTO` copiaba la base entera a un archivo sin ser un `INSERT` ni un `UPDATE`—.
* El encoding, el separador y el símbolo decimal se detectan solos, y se
  detectan bien: un archivo con montos `$ 1.711,20` no se parte por la coma.

### 2. ETL automático, explicado y auditable

La plataforma analiza el dataset real y **propone un plan**, paso por paso, con
el motivo de cada uno:

* columnas constantes, identificadores y columnas casi vacías (un monto
  entero único **no** es un identificador: la clave es entera *y densa*);
* texto que en realidad es numérico (`$ 1.234,56` → `1234.56`, con la convención
  decimal deducida de la forma de los valores);
* texto que en realidad es fecha, del que se derivan año, mes, día, día de
  semana y semana;
* faltantes: imputación con marca de qué valor faltaba;
* categorías raras agrupadas, filas duplicadas, valores atípicos;
* **auditoría de fuga de información**: columnas que contienen la respuesta se
  bloquean *antes* de entrenar, no después de ver un AUC sospechoso.

Nada se ejecuta hasta que lo aprobás. Podés desactivar cualquier paso. El plan
se compila a **una sola sentencia SQL que la interfaz te muestra**.

### 2 bis. Texto libre como feature

Una columna de observaciones o comentarios se detecta sola, se vectoriza con
TF-IDF + SVD **ajustado únicamente sobre la ventana de entrenamiento**, y sus
componentes compiten junto a las variables numéricas y categóricas del mismo
modelo. El ETL la declara y la protege. A diferencia de dashAI, el texto no es
una tarea aparte: convive con el resto de la tabla.

### 2 ter. Workspaces aislados con catálogo SQLite

Cada workspace separa datasets, modelos, conexiones, exportaciones e historial
de trabajos; se cambia desde la barra superior y viaja en cada request
(`X-Workspace`). Un catálogo **SQLite** por workspace indexa los artefactos y
persiste el historial de trabajos entre reinicios; si se pierde, se
reconstruye solo desde el disco.

### 2 quáter. Ingeniería de datos

Las cuatro preguntas que hay que contestar antes de modelar y que ninguna
pantalla contestaba, todas medidas sobre los datos y no supuestas:

* **Claves.** Qué identifica una fila: clave simple, compuesta (entidad +
  período) y candidatas a foránea. Un importe con decimales no repite en 3.000
  filas y **no** es una clave: se descarta midiendo si los valores son enteros,
  no por el tipo declarado.
* **Tiempo.** Cobertura, huecos, frescura y tendencia, con la **granularidad
  medida**: un panel con una fila por mes tiene el 97 % del calendario vacío
  contado en días, y decirle «faltan 1.030 días» es cierto e inútil.
* **Cruces.** Qué tabla se puede unir con cuál, por el **solapamiento real de
  valores** y no porque dos columnas se llamen igual, con la cardinalidad
  (1:1, 1:N, N:1, N:N) y el aviso cuando el cruce multiplica filas.
* **Contrato de datos.** Diccionario, `CREATE TABLE` para SQL Server,
  PostgreSQL, MySQL/MariaDB o DuckDB, verificaciones SQL que devuelven cero
  cuando está todo bien, y el modelo `dbt` con sus tests.

Está incluido: no es un módulo aparte ni se cobra por separado. El detalle está
en [`docs/INGENIERIA_DE_DATOS.md`](docs/INGENIERIA_DE_DATOS.md).

### 3. Decís qué querés predecir, en tus palabras

Escribís *"si el cliente va a pagar en los próximos 30 días"* y la plataforma
identifica la columna objetivo, detecta si el problema es de clasificación
binaria, multiclase o regresión, y te muestra cómo se relaciona cada variable
con el objetivo. Funciona **con o sin IA configurada**: sin clave usa una
heurística propia que entiende los tres idiomas.

### 4. AutoML con validación honesta

Compiten **15 familias registradas** — LightGBM, XGBoost, CatBoost,
HistGradientBoosting, Random Forest, Extra Trees, Gradient Boosting clásico,
AdaBoost, árbol de decisión, lineal, Elastic Net, SGD, KNN, MLP y Naive
Bayes — con búsqueda de hiperparámetros (Optuna) sujeta a un presupuesto de
tiempo que fijás vos. El catálogo es **extensible al estilo de dashAI**:
cada familia es un archivo en `backend/app/core/zoo/` y agregar un modelo no
toca el motor; toda familia registrada hereda el protocolo de validación, la
calibración y la comparación contra la combinación. Además:

* **depuración automática de features**, aceptada sólo si no empeora la métrica;
* **calibración isotónica**, aplicada sólo si mejora el error de calibración;
* **combinación vs mejor individual**, comparados y reportados los dos;
* **regresión sesgada**: se modela en logaritmo con corrección de smearing de
  Duan, para que el total predicho cierre contra el total real.

El protocolo es de tres ventanas:

```
ENTRENAMIENTO → ajusta      SELECCIÓN → elige      HOLDOUT CIEGO → reporta
```

El holdout no participa de ninguna decisión. **El número que se reporta es el del
holdout**, porque reportar la ventana con la que se eligió el modelo siempre da
mejor de lo que el modelo realmente es. La diferencia entre las dos se muestra
como *degradación*, y si es grande la plataforma lo dice.

Con una columna temporal declarada, las tres ventanas son consecutivas en el
tiempo: nunca se entrena con el futuro para predecir el pasado.

### 5. Resultados que se pueden leer

Métricas con su explicación en lenguaje llano, comparativa de todos los modelos,
concentración por decil, lift, captura acumulada, curva ROC, curva de
calibración, matriz de confusión, real contra predicho, residuos. Y el análisis
de variables por tres vías: importancia nativa, **caída de la métrica al
permutar sobre el holdout** y SHAP con la dirección del efecto.

### 6. Motor de IA a elección

ChatGPT (OpenAI), Claude (Anthropic), Grok (xAI), Gemini (Google), Copilot
(GitHub Models) o cualquier servicio compatible con OpenAI (Azure, OpenRouter,
Ollama, LM Studio). Para cada uno:

* **Actualizar** trae el catálogo real de modelos desde el proveedor;
* elegís el modelo de la lista;
* **Verificar** hace una llamada de verdad y confirma clave, modelo y red.

La clave se guarda sólo en tu equipo, con permisos restringidos, y nunca vuelve
al navegador. **La IA es opcional**: sin ninguna clave, el ETL, el AutoML y la
exportación funcionan completos; sólo se pierde la interpretación en lenguaje
natural.

### 7. Exportación

* **Excel corporativo** de ocho hojas: Resumen Ejecutivo, Comparativa de
  Modelos, Análisis de Variables, Diagnóstico Holdout, Calidad de Datos,
  Análisis Estadístico, Plan de ETL y Datos.
* **CSV** con separador, decimal y codificación configurables.
* **Parquet** para volúmenes grandes.

CSV y Parquet no tienen tope de filas. En Excel, si el listado supera el millón
de filas se parte en hojas sucesivas y la plataforma lo advierte.

### 7 bis. Modo notebook: Fabric, Jupyter, Databricks

El mismo motor se importa desde una celda de Python, sin levantar el servidor y
sin subir ningún archivo: donde ya hay un DataFrame, hay entrenamiento.

```python
from app import notebook as mv

datos = spark.sql("SELECT * FROM ventas_clientes").toPandas()   # Fabric
modelo = mv.entrenar(datos, objetivo="compro", excluir=["cliente_id"])
print(modelo.resumen()["veredicto"])
modelo.para_powerbi("/lakehouse/default/Files/mv/powerbi", datos=datos)
```

Acepta DataFrames de pandas, Spark, Polars y tablas de PyArrow. Guarda el modelo
en una carpeta y lo vuelve a cargar para puntuar datos nuevos sin reentrenar, y
deja cuatro tablas —predicciones, métricas, importancias y resumen— que Power BI
lee directo del Lakehouse (cinco, con la de deriva, si se le pasan datos). Los topes de la licencia rigen igual que en la
interfaz: el notebook no es una puerta de atrás.

El paso a paso está en [`docs/FABRIC_Y_POWERBI.md`](docs/FABRIC_Y_POWERBI.md) y
el notebook listo para importar en
[`examples/fabric/`](examples/fabric/mv_automl_en_fabric.ipynb).

### 7 ter. Monitoreo de deriva: saber cuándo el modelo se puso viejo

Un modelo no se rompe con un error: se pone viejo en silencio. Cambian los
clientes, el canal o los precios, y sigue devolviendo probabilidades con el
mismo aspecto aunque ya no valgan. Al entrenar, el programa guarda **dentro del
modelo** una foto de los datos (cada variable sobre la ventana de
entrenamiento, la predicción sobre el holdout). Después, contra cualquier
dataset nuevo, mide el **PSI** (índice de estabilidad poblacional, el estándar
de riesgo crediticio) de cada variable y de la predicción:

| PSI | Lectura |
|---|---|
| menor a 0,10 | estable |
| 0,10 a 0,25 | vigilar |
| 0,25 o más | la población cambió: reentrenar |

El veredicto **pesa lo que importa**: si se mueve una variable que el modelo
casi no usa, se vigila; si se mueve una de las que lo sostienen, o la
predicción misma, toca reentrenar. Los vacíos cuentan como tramo propio, las
categorías que no existían se informan y los identificadores (un número de
factura nuevo no es un cambio de población) no se miden.

Está en los cuatro lugares donde se usa el modelo: el botón **Controlar
deriva** en Resultados, `POST /api/automl/monitor`, `modelo.deriva(datos)` en el
notebook y la tabla `deriva` que `para_powerbi` deja para el semáforo del
tablero. Los modelos entrenados antes de esta versión no tienen la foto:
reentrenarlos una vez la activa.

### 7 quáter. Portafolio y mercado: contribución, mercado latente y lanzamientos

Dos piezas para la planificación comercial de un portafolio (pensado para
laboratorios, sirve para cualquier negocio con familias de productos):

* **Matriz de contribución y mix** — la lámina de «motores de crecimiento por
  mercado», calculada: contribución de cada país, molécula o marca (alta, media,
  baja), índice de evolución del mix (monoterapia → dobles → triple), lectura
  estratégica (escala, dirección, diversidad) y la banda **proteger · acelerar ·
  desarrollar**, con el **siguiente motor** de cada mercado. Por área
  terapéutica, con selector.
* **Agente de mercado** — proyecta con un embudo epidemiológico por país y
  segmento: tratados, diagnosticados sin tratamiento y gente con la enfermedad
  que **no consulta** (el mercado latente que no aparece en ninguna base). Los
  supuestos salen de estudios de mercado; a falta de ellos, el motor de IA
  propone una primera versión con la casuística del área terapéutica, marcada
  «a validar». Devuelve rango P10–P90, tornado de supuestos, curva de
  lanzamiento y el contraste contra las ventas reales.

Está en la pestaña **Portafolio y mercado**, en `mv.contribucion` /
`mv.mercado` desde un notebook, y sale a Power BI con tablas, tema, medidas DAX
y la matriz de burbujas para Deneb
([guía](docs/PORTAFOLIO_Y_MERCADO.md)).

### 7 quinquies. Relacionamiento con consentimiento

Una base propia de pacientes, cuidadores y médicos con el **siguiente mejor
contenido** para cada persona —el mismo tipo de recomendador que un
marketplace— pero sólo entre lo que la ley y la persona permiten: consentimiento
por finalidad (contacto, comercial, salud, personalización), nada de inferir
enfermedades y ninguna promoción de productos bajo receta al público. Suma
embudo, KPIs por contenido, auditoría de cumplimiento, la cobertura de la base
contra censo y encuestas de salud (por ciudad, barrio, sexo, edad y nivel
socioeconómico de la zona) y la escucha social agregada con alerta para
farmacovigilancia. Sale a Power BI y a un modelo estrella para el Lakehouse de
Fabric que se cruza con Analysis Services
([guía técnica](docs/RELACIONAMIENTO.md)).

### 7 sexies. Pronóstico mensual, de 1 a 5 años, desde cualquier modelo semántico

Los últimos 60 meses reales contra lo que se habría proyectado, y de 12 a 60 meses
hacia adelante. Compiten hasta ocho métodos, los hiperparámetros se ajustan solos y
el error que se informa sale de los últimos 12 meses, que no se usan para elegir
nada. Explica el resultado con KPIs, SHAP, correlaciones, estacionalidad y el
detalle de cada modelo probado, y cuando los datos no alcanzan lo dice.

Sirve sobre cualquier dataset o sobre un modelo de Power BI, Fabric o Analysis
Services: lee el `.pbit`, `.bim`, TMDL o PBIP, arma el DAX y trae la serie. Sale a
Excel con gráficos, a Power BI con medidas y modelo semántico, y desde un notebook
con `mv.proyectar` ([guía y mediciones](docs/PRONOSTICO.md)).

### 8. Tres idiomas y sistema de audio

Español, inglés y portugués, con los tres diccionarios verificados por una
prueba automatizada para que ninguno se desincronice. El audio incluye lectura
en voz alta de los resultados con la voz del idioma activo, señales sonoras de
la interfaz y dictado por voz para escribir el objetivo. Todo se sintetiza en el
navegador: no hay servicio externo ni archivos de sonido.

### 9. Dashboards automáticos

Para cualquier dataset (archivo o SQL) la plataforma detecta sola las métricas,
dimensiones y columna de tiempo, arma KPIs con variación contra el período
anterior, gráficos interactivos (línea temporal, barras por dimensión,
histogramas) y una tabla, todo con **filtros** por rango de fechas y por
categoría. Si el dataset tiene predicciones del modelo (`prob_*`,
`prediccion`), se suman como métricas. El tablero completo, ya filtrado, se
exporta a **Excel** (una hoja por gráfico más los datos) o **CSV**. Los filtros
se compilan a SQL parametrizado: no hay inyección posible.

### 10. Preguntas en lenguaje natural

Un espacio de NLP para preguntarle al dataset en tus palabras («¿cuánto se
cobró por sucursal en 2025?»). Con un proveedor de IA configurado, la pregunta
se traduce a SQL de sólo lectura, **se ejecuta de verdad** sobre DuckDB y la
respuesta se narra a partir del resultado real — nunca de memoria del modelo.
Sin IA hay un traductor local que resuelve las preguntas frecuentes
(agregaciones, «por» dimensión, filtros de año, top N). La respuesta muestra el
SQL usado, las filas y se puede escuchar en voz alta.

### 11. Versiones: demo, profesional y owner

Licencias firmadas con **Ed25519**: el binario sólo trae la clave pública, los
tokens se emiten con la privada (secreto del repositorio, nunca en el código).

| | Demo | Profesional | Owner |
|---|---|---|---|
| Filas por dataset | 50.000 | sin límite | sin límite |
| Conectores SQL / IA / texto libre | — | sí | sí |
| Familias de modelos | 3 | todas | todas |
| Diagnóstico y emisión de licencias | — | — | sí |

La demo no degrada números: los resultados son reales, con marca de agua en el
Excel. Activar una licencia convierte la demo en profesional sin reinstalar.

### 12. Instalador de escritorio (Windows)

`desktop/` empaqueta el motor con **Electron + PyInstaller**: un instalador
NSIS que **permite elegir la carpeta de instalación** (no fuerza `C:`), crea
íconos en el escritorio y el menú de inicio, y corre todo local con un token de
sesión entre la ventana y el backend. El workflow
`.github/workflows/desktop.yml` compila en Windows real, corre una prueba de
humo sobre el `.exe` congelado (subida, entrenamiento, AUC verificado) y
publica dos instaladores: la **demo** como release público y la versión
**owner** como *draft* que sólo ven los colaboradores del repositorio. Con los
secretos `MV_LICENSE_PRIVATE_KEY` / `MV_LICENSE_PUBLIC_KEY` las licencias son
estables entre builds; sin ellos se genera un par efímero y el workflow lo
advierte.

La carpeta `instalador-owner/` trae los dos caminos para probar la versión
completa sin entrar a GitHub: `Bajar-OWNER.bat`, que se la pide al sitio con la
licencia de dueño —`/api/descargar` entrega la compilación owner cuando la
licencia es de nivel `owner`—, y `Activar-OWNER.bat`, que convierte una
instalación de cliente que ya esté hecha. El `.exe` no está en el repositorio:
pesa unos 375 MB y GitHub rechaza cualquier archivo de más de 100 MB.

Qué falta configurar para vender se ve en el panel (tarjeta **Configuración del
sitio**) o en `GET /api/estado`, que además puede usar cada credencial contra su
servicio en vez de mirar si la variable está escrita. Los nombres de todas las
variables están en `.env.example`; los valores van en Vercel y en GitHub, nunca
en el repositorio.

### 13. Web de venta

`web/` es el sitio estático de venta que se publica en Vercel, en **castellano,
portugués e inglés**. La portada muestra una **proyección real del motor** sobre
ventas sintéticas, con el plazo a elección; siguen la pantalla de Proyecciones y
su comparación con 160 series públicas, tres videos del programa andando
(`web/video/`, cómo se filman en [`docs/VIDEOS.md`](docs/VIDEOS.md)), el producto
con capturas reales, el método, los planes con interruptor **mensual / anual**
(Demo US$0 · Profesional US$39/mes · Empresa US$129/mes, con equivalencia en
pesos uruguayos), el pedido de demo y las preguntas frecuentes.

No tiene build: `index.html` trae el español y `textos.js` las traducciones y los
precios; `sitio.js` es el comportamiento, `grafico.js` el gráfico y
`datos-proyeccion.js` sus números, que escribe `python scripts/datos_sitio.py`.

El despliegue va por git: `vercel.json` en la raíz apunta a `web/` como
directorio de salida, así que cada push a `main` publica el sitio. El cobro lo
arma `api/crear-pago`; si no está configurado, el botón de compra abre un correo
con el plan y el ciclo elegidos.

---

## Estructura

```
backend/app/
  main.py            aplicación FastAPI y servido de la interfaz
  config.py          rutas y límites, configurables por entorno
  api/               datasets, connections, etl, automl, ai, exports, jobs,
                     dashboards, licenses, workspaces
  core/              storage, profiling, etl, features, automl, explain,
                     metrics, registry, connectors, exporter, ai, jobs,
                     dashboards, ask, licensing, security, deriva, zoo/
  tests/             más de 1.200 pruebas
frontend/
  index.html         una página, sin build
  assets/css/        sistema de diseño con tema claro y oscuro
  assets/js/         módulos ES: i18n, api, audio, ui, charts, store, vistas
  assets/i18n/       es.json · en.json · pt.json
docs/
  ARQUITECTURA.md    cómo está armado y por qué
  MODELOS_ADJUNTOS.md qué se tomó de los motores ProbPago y V50
scripts/
  run.sh · run.bat   arranque con instalación automática
desktop/
  electron/          ventana, arranque del backend, token de sesión
  backend_entry.py   entrada PyInstaller · mv-backend.spec
  electron-builder.yml  instalador NSIS con elección de carpeta e íconos
web/
  index.html         sitio de venta en tres idiomas (Vercel), sin build
  sitio.css · sitio.js · textos.js   diseño, comportamiento y traducciones
  grafico.js · datos-proyeccion.js   el gráfico de la portada y sus números
  capturas/          pantallas del programa por idioma
  fuentes/           tipografía servida desde el mismo sitio
  video/             grabaciones del programa real, con narración y subtítulos
```

---

## Pruebas

```bash
pip install pytest
pytest                       # más de 1.200 pruebas
ruff check backend           # lint
```

La suite cubre ingesta y detección de formato, perfilado, ETL y auditoría de
fuga, métricas, AutoML en los tres tipos de tarea, registro y scoring,
conectores SQL, proveedores de IA, exportación, la API completa de extremo a
extremo y la consistencia de los tres idiomas. No sale a internet en ningún
momento.

Hay además una prueba de humo en navegador real
(`node scripts/browser-smoke.cjs`, con el servidor levantado) que recorre las
nueve vistas en los tres idiomas verificando que no haya errores de consola. No
corre en CI a propósito: depende del entorno, y una prueba así vuelve rojo el
pipeline por motivos que no son del código.

---

## Documentación

* [Guía para gerentes y técnicos](docs/presentacion/MV-AutoML-Studio-Guia.docx)
  ([versión web](docs/presentacion/MV-AutoML-Studio-Guia.html)) — qué hace el
  programa, cómo llega a cada usuario, cómo se valida y qué falta. Se genera
  con `node docs/presentacion/generar.js` desde `contenido.js`.
* [Arquitectura](docs/ARQUITECTURA.md) — cómo está armado, por qué no hay
  límite de tamaño y qué hace cada módulo.
* [Modelos adjuntos](docs/MODELOS_ADJUNTOS.md) — qué se tomó de los motores
  ProbPago v12/v13 y MV AutoML V50, qué no, y por qué.
* [dashAI](docs/DASHAI.md) — qué se tomó de su código real (registro de
  componentes, catálogo sklearn, texto) y qué se hizo distinto a propósito.
* [`examples/`](examples/README.md) — datasets sintéticos listos para recorrer
  la plataforma, incluida una columna de texto libre y un panel de cobranzas
  con fuga contable para que la auditoría trabaje.
* [Fabric y Power BI](docs/FABRIC_Y_POWERBI.md) — usar el motor desde un
  notebook de Microsoft Fabric, conectar el programa al endpoint SQL con
  identidad de Entra ID y dejar la salida lista para el tablero. Incluye lo que
  se probó y lo que no.
* [Guía del agente de mercado](docs/agente/Agente-de-Mercado.docx)
  ([versión web](docs/agente/Agente-de-Mercado.html)) — para gerentes y
  técnicos: el embudo, el mercado latente, de dónde salen los números y cuánto
  creerle. Se genera con
  `node docs/presentacion/generar.js --contenido docs/agente/contenido.js`.
* [Relacionamiento con consentimiento](docs/relacionamiento/Relacionamiento-con-Consentimiento.docx)
  ([versión web](docs/relacionamiento/Relacionamiento-con-Consentimiento.html)) —
  para gerentes, técnicos y legal: de dónde salen los datos, qué se puede decir
  a quién y por qué canal, cómo se pide el consentimiento y cómo se mide.
  Detalle técnico en [RELACIONAMIENTO.md](docs/RELACIONAMIENTO.md).
  Para presentar: [presentación gerencial](docs/relacionamiento/Relacionamiento-Presentacion-Gerencial.pptx) ([PDF](docs/relacionamiento/Relacionamiento-Presentacion-Gerencial.pdf)).
* [Portafolio y mercado](docs/PORTAFOLIO_Y_MERCADO.md) — matriz de
  contribución y mix, agente de mercado (actual y latente) y cómo armar en
  Power BI la página con el formato de la lámina de contribución.
* [Pronóstico mensual](docs/PRONOSTICO.md) — cómo elige el modelo, cuánto erró
  contra una competencia pública, cómo leer la pantalla y cómo conectarlo a un
  modelo semántico.
* [Puesta en producción](docs/PRODUCCION.md) — paso a paso por plataforma para
  dejar el cobro, las licencias y el panel andando, sin correr un solo comando.
* [Análisis del negocio](docs/MV-AutoML-Studio-Analisis.xlsx) — calificación por
  etapa, modelo de rentabilidad neta a 24 meses (con y sin publicidad,
  descontando comisiones e impuestos de Uruguay) y mapa de competencia en
  Uruguay, LATAM y el mundo. Los supuestos son editables y todo recalcula.
