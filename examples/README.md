# Datasets de ejemplo

Datos **sintéticos** que replican la estructura de casos reales de cobranzas,
sin ninguna cifra verdadera. Sirven para recorrer la plataforma completa.

| Archivo | Qué ejercita | Objetivo sugerido |
|---|---|---|
| `colocaciones_y_tasas.xlsx` | Serie mensual con el monto escrito como texto con puntos de miles (`391.311.281`): el ETL debe convertirlo sin corromperlo | `Tasa_Pct` (regresión) con `Periodo` como columna temporal |
| `cobranzas_panel.xlsx` | Panel mensual por **tramo de atraso** (`0-30`, `31-60`, …) y tipo de cliente, con 23 columnas; varias son componentes contables del total, así que la **auditoría de fuga** tiene trabajo de verdad | `TotalCobrado` (regresión, objetivo sesgado → smearing) |
| `gestiones_con_texto.csv` | Columna `NotaGestor` de texto libre: se vectoriza con TF-IDF y compite junto a las variables numéricas | `Pago30d` (clasificación binaria) |
| `ventas_mensuales.csv` | Ventas de 95 meses en cuatro países, con precio promedio y publicidad: la pantalla de **Proyecciones** de 12 a 60 meses, abierta por país | `Ventas` por `Fecha` |

`gestiones_con_texto.csv` lo produce [`generar_gestiones.py`](generar_gestiones.py),
que está acá para que se pueda auditar cómo se armó. La señal vive donde
viviría en la realidad: entrenando con el motor real, el AUC del holdout ciego
ronda **0,88** y las variables que más pesan son el contacto efectivo (≈18 %
de caída al permutar), los días de atraso (≈14 %) y las promesas cumplidas
(≈7 %). La nota del gestor entra al modelo como texto vectorizado y **aporta
poco** (≈1 %), que es justamente lo que se quiere mostrar: un texto que dijera
«confirma la transferencia» daría AUC 1,0 y no enseñaría nada, porque sería la
respuesta disfrazada de variable.

El panel lo produce [`generar_panel.py`](generar_panel.py). Está armado sobre
una cartera chica —el mes cierra alrededor de diez millones, no de
cuatrocientos— y agrupado por tramos de atraso en vez de estados internos:
así se lee sin conocer la nomenclatura de ninguna empresa y el gráfico queda
ordenado solo, de `0-30` a `+360`.

Las ventas las produce [`generar_ventas.py`](generar_ventas.py): tendencia,
estacionalidad y ruido por país, con una semilla fijada antes de mirar el
resultado. Son las que se ven en el video de Proyecciones y en el gráfico de la
portada del sitio ([`datos_sitio.py`](../scripts/datos_sitio.py)).

## Los mismos datos en inglés y en portugués

[`traducir.py`](traducir.py) escribe `gestiones_con_texto-en.csv`,
`gestiones_con_texto-pt.csv`, `cobranzas_panel-en.xlsx`,
`cobranzas_panel-pt.xlsx` y las dos versiones de `ventas_mensuales`. Existen por los videos del sitio: un KPI se llama
como la columna de la que sale, así que el video en inglés mostraba
`MontoACobrarVencido` mientras la voz hablaba en inglés — media pantalla
traducida no se lee como un producto internacional, se lee como una traducción
a medio hacer.

**Los números no se regeneran**: se toma el archivo en castellano y se le
cambian los nombres de columna, las categorías y las notas del gestor. Los tres
idiomas muestran exactamente las mismas cifras, y los tres videos se pueden
comparar cuadro a cuadro.

Con `cobranzas_panel.xlsx`, probá escribir el objetivo en el cartel:
*"cuánto voy a cobrar en total"* — y mirá qué bloquea y qué marca para revisar
la auditoría antes de entrenar.

## Portafolio y mercado

[`generar_portafolio.py`](generar_portafolio.py) escribe dos archivos
**inventados** de punta a punta (marcas, una molécula ficticia combinada con
genéricos reales, ventas y tasas):

| Archivo | Qué ejercita |
|---|---|
| `portafolio_sintetico.csv` | Ventas YTD de dos años por país, área terapéutica, marca y presentación (mono, dobles y triple): la matriz de contribución, el índice de mix y el siguiente motor |
| `estudios_mercado_sintetico.csv` | Embudo de hipertensión de tres países por sexo, con rango y fuente: el agente de mercado, el mercado latente y el lanzamiento |

Se recorren en la pestaña **Portafolio y mercado**
([guía](../docs/PORTAFOLIO_Y_MERCADO.md)).

## Relacionamiento con consentimiento

[`generar_relacionamiento.py`](generar_relacionamiento.py) escribe una base
**inventada**: ids seudónimos sin mail, teléfono ni nombre; marcas ficticias
(Vasotril y Glucofin bajo receta, Vitalix y Calcimar D de venta libre).

| Archivo | Qué ejercita |
|---|---|
| `relacionamiento_contactos.csv` | 1.500 contactos con país, ciudad, barrio, sexo, edad y los cuatro consentimientos |
| `relacionamiento_contenidos.csv` | 14 contenidos de los cinco tipos, con condición de venta y audiencia |
| `relacionamiento_interacciones.csv` | Seis meses de envíos, aperturas, clics, inscripciones, canjes, bajas y quejas (con un 1 % de envíos que no cumplen, para la auditoría) |
| `censo_sintetico.csv` | Población por ciudad, barrio, sexo, edad y nivel socioeconómico |
| `prevalencias_sinteticas.csv` | Prevalencia por país, área, sexo y edad, al estilo de una encuesta nacional de salud |
| `escucha_social_sintetica.csv` | Publicaciones inventadas con autores ficticios y URL de ejemplo, que el análisis descarta |

Se recorren en la pestaña **Relacionamiento**
([guía](../docs/RELACIONAMIENTO.md)).

## Notebook para Microsoft Fabric

[`fabric/mv_automl_en_fabric.ipynb`](fabric/mv_automl_en_fabric.ipynb) entrena
desde una celda de Python: lee una tabla del Lakehouse, entrena, guarda el
modelo y deja las cuatro tablas que Power BI consume. Corre también fuera de
Fabric —si no encuentra el Lakehouse arma una tabla de ejemplo y escribe en una
carpeta local—, así se prueba el circuito completo antes de tocar un dato de la
empresa. Una prueba automatizada lo ejecuta entero en cada corrida
(`backend/tests/test_notebook_de_ejemplo.py`), para que no envejezca en silencio.

El paso a paso, con permisos y autenticación, está en
[`docs/FABRIC_Y_POWERBI.md`](../docs/FABRIC_Y_POWERBI.md).
