# Pronóstico mensual

Proyecta una medida mes a mes, de **12 a 60 meses**, desde cualquier dataset del programa o desde un modelo
semántico de Power BI, Fabric o Analysis Services. Muestra los **últimos 60 meses** (o los que haya) contra lo
que se habría proyectado en su momento, elige el modelo midiendo y explica en qué se apoyó.

Está en la pestaña **Proyecciones**. Sin elegir horizonte llega a diciembre del año siguiente al último dato.

## Qué promete y qué no

**Promete** probar varios métodos sobre tus datos, quedarse con lo que menos erró y decirte cuánto erró en meses que
no usó para elegir. **No promete** acertar: ningún programa conoce el futuro. Cuando los datos no dan, la confianza
sale BAJA o NO PROYECTABLE y el texto dice por qué.

| Confianza | Cuándo |
|---|---|
| ALTA | erró hasta 10 % en los meses ciegos y por lo menos 20 % menos que repetir el año anterior |
| MEDIA | erró hasta 20 % con alguna mejora contra repetir el año anterior, o tan poco (hasta 5 %) que con repetirlo alcanza |
| BAJA | erró más que eso, no le ganó a repetir el año anterior o no hay historia para medirlo a ciegas |
| NO PROYECTABLE | erró más de 20 % sin mejorar nada, o más de 40 % |

«Precisión» es 100 menos el WMAPE: el error total dividido el total real.

## Cómo elige el modelo

1. **Junta por mes y revisa.** Saca el mes en curso, que está incompleto. Marca los meses vacíos y los que parecen mal
   cargados: los corrige para entrenar y no los usa para medir. Deja afuera las variables que repiten lo que se
   proyecta, porque harían trampa.
2. **Compiten hasta ocho métodos:** repetir el año anterior (la vara), año anterior con ritmo, nivel con
   estacionalidad, suavizado exponencial, regresión estacional, Theta, árboles de decisión (LightGBM o XGBoost) y, en la
   búsqueda profunda, SARIMA.
3. **Ajusta los hiperparámetros solo.** Cada método prueba sus configuraciones, y los árboles 6, 14 o 40 según la
   profundidad. El presupuesto se cuenta en configuraciones y no en segundos: el mismo dato da el mismo modelo, sin
   depender de qué tan rápida sea la máquina.
4. **Mide hacia atrás.** Se para en distintos momentos del pasado, proyecta sin ver lo que siguió y compara. El error de
   cada método usa la configuración que eligieron los *otros* cortes: probar más no lo hace parecer mejor.
5. **Combina.** Promedia los métodos que erraron hasta 1,5 veces lo que el mejor. Usa uno solo si le gana al promedio
   por 25 % o más.
6. **Informa el error de los últimos 12 meses**, que no se usaron para elegir nada (6 si hay menos de 42 meses de
   historia; con menos de 36 no se reservan). Recién después repite todo con la historia completa para proyectar.

La banda es del 80 % y sale de los errores que cometió antes a esa misma distancia, no de una fórmula. Más allá de lo que
se pudo medir (36 meses como mucho) se sigue ensanchando y el mes se marca como **extrapolado**.

## Qué tan bueno es, medido

Con series mensuales **reales** de la competencia pública M3, proyectando los 18 meses siguientes a ciegas. MASE: menos
es mejor.

| 160 series al azar | MASE | sMAPE |
|---|---:|---:|
| ForecastPro (producto comercial) | 0,840 | 13,6 |
| **Este motor** | **0,848** | **13,7** |
| Motor anterior del programa (modo «Rápida») | 0,859 | 14,1 |
| Theta (ganador de la M3) | 0,868 | 14,5 |
| Box-Jenkins automático | 0,936 | 15,3 |
| Repetir el año anterior | 1,182 | 17,1 |

**En precisión pura empata con el motor anterior:** la diferencia es chica y en WMAPE mediano gana el anterior (8,6 contra
8,9). Lo que agrega es llegar a 5 años, medir a ciegas, explicar, abrir por segmento y usar otras variables. 19 de estas
160 series se habían usado para elegir la regla de combinar.

**Lo que informa se cumple.** En otras 80 series que no se usaron para nada:

| | Prometido | Pasó después |
|---|---:|---:|
| Meses adentro de la banda | 80 % | 86 % |
| Error (WMAPE mediano) | 8,7 % | 9,1 % |

| Confianza que dio | Series | Error que hubo después (mediana) |
|---|---:|---:|
| ALTA | 20 | 5,8 % |
| MEDIA | 32 | 8,5 % |
| BAJA | 18 | 17,6 % |
| NO PROYECTABLE | 10 | 28,6 % |

**Por qué combina y no corona a un campeón.** En las 150 series con las que se eligió la regla, combinar erró 6,3 % menos
que usar el ganador de las pruebas. En otras 180, que sólo se usaron para confirmarla, 1,6 % menos. La ventaja es chica; en
esas 180 el suavizado exponencial solo erró un 2 % menos que la combinación, pero no hay forma de saberlo de antemano en
cada serie.

Son series sin variables explicativas ni segmentos: ahí los árboles no tienen de dónde sacar ventaja. Los datos de la M3 no
se distribuyen con el programa.

## Cómo leer la pantalla

* **Indicadores:** últimos y próximos 12 meses, cierre de este año y del próximo, precisión, mejora contra repetir el año
  anterior y cuántos meses cayeron en la banda.
* **Real contra proyectado:** cada mes pasado muestra lo que se habría dicho de 1 a 3 meses antes. La columna «un año antes»
  es la prueba más dura: la de un presupuesto.
* **Modelo:** por qué ganó, cuánto erró cada uno y qué hiperparámetros se probaron.
* **SHAP:** cuánto empuja cada variable, en general y en cada mes proyectado. Explica los **árboles**, que pueden pesar
  poco en la combinación: el peso se muestra al lado.
* **Correlaciones:** sobre la variación contra el mismo mes del año anterior, con hasta 12 meses de adelanto. En niveles, dos
  series que crecen parecen relacionadas aunque no lo estén. Una correlación no prueba que una cosa cause la otra.
* **Segmentos:** cada uno elige su modelo y después se ajustan para sumar el total.

## Desde un modelo semántico

En **Proyecciones → Traer desde un modelo semántico**:

1. Subí el archivo: `.pbit`, `model.bim`, `.tmdl` o un `.zip` con el PBIP. Trae la definición, no los datos. El programa
   sugiere la fecha, la medida, las dimensiones y las explicativas.
2. Revisá el DAX. La medida se calcula con el mes entero en el filtro, así que sirve también para márgenes y clientes únicos.
3. Traé los datos con un token de Power BI, con una conexión guardada de Analysis Services, o copiando el DAX. El token se
   usa y se descarta: no se guarda ni queda en ningún registro.

Una medida que no se suma se proyecta en promedio. Si la abrís por dimensión, el total es un promedio simple de sus valores y
no el del modelo: para el total, traela sin dimensiones.

Para los datos hace falta permiso de lectura y compilación sobre el modelo, y que el administrador tenga habilitada la API
de consultas. Power BI corta en 100.000 filas o 1.000.000 de valores; si pasa, el programa avisa.

**Sin probar:** contra un Power BI, Fabric o Analysis Services reales. El DAX se comparó con pandas en un evaluador propio,
y la API contra respuestas simuladas.

## API

| Método y ruta | Qué hace |
|---|---|
| `GET /api/pronostico/columnas/{dataset}` | columnas que sirven y con qué conviene empezar |
| `POST /api/pronostico` | proyecta en segundo plano; el trabajo devuelve el `id` |
| `GET /api/pronostico` · `GET /api/pronostico/{id}` | los guardados (hasta 100 por espacio) · uno |
| `GET /api/pronostico/{id}/exportar?formato=excel\|powerbi` | el libro o el zip |
| `DELETE /api/pronostico/{id}` | lo borra |
| `POST /api/modelo-semantico/leer` · `/consulta` · `/traer` | catálogo · DAX · datos |

El resultado está descripto, y se valida, en `backend/app/core/pronostico/contrato.py`. La licencia demo usa siempre la
búsqueda rápida.

## Salidas

El mismo resultado que muestra la pantalla sale a tres lugares. Ninguno recalcula nada: si un número
no coincide con la pantalla, es un error.

### Excel

`salidas.a_excel(resultado, "pronostico.xlsx")`

| Hoja | Qué trae |
|---|---|
| **Resumen** | veredicto, ocho indicadores, el gráfico (real, proyectado antes de cada mes, futuro y banda) y los avisos |
| **Real vs proyectado** | mes a mes, con la diferencia en verde (hasta 5 %), ámbar (hasta 15 %) o rojo, si cayó en la banda y qué se habría dicho un año antes |
| **Futuro** | cada mes que viene, con mínimo, máximo, variación y si el error a esa distancia se pudo medir o es extrapolación |
| **Por año** | lo real más lo que falta proyectar, con gráfico |
| **Modelo elegido** | por qué ganó, de qué está hecho, todos los que compitieron y los hiperparámetros probados |
| **Variables** | en qué se apoya el modelo (SHAP), qué variables se adelantan y el cuadro de correlaciones |
| **Segmentos** | cada segmento con su error, su confianza y su proyección mensual |
| **Metodología** | cómo se midió, qué quiere decir cada métrica y hasta dónde sirve |

Los gráficos son de Excel, no imágenes: se editan y se copian a una presentación. Lo que no se pudo
calcular queda en blanco, nunca en cero. Un segmento que se llame `=1+1` se escribe como texto. En el
nivel demo el libro agrega la hoja «Version».

Los datos del gráfico están en la hoja oculta «Datos del grafico».

### Tablas para Power BI y Fabric

`salidas.para_powerbi(resultado, carpeta, formato="parquet")` o, en un zip,
`salidas.empaquetar_powerbi(resultado, "pronostico.zip")`.

| Tabla | Una fila por |
|---|---|
| `pronostico_mensual` | mes y segmento, más las filas «Total» |
| `pronostico_anual` | año |
| `pronostico_modelos` | modelo que compitió |
| `pronostico_hiperparametros` | hiperparámetro: del modelo elegido, del espacio explorado y de cada ensayo |
| `pronostico_variables` | variable: su aporte (SHAP), o por qué quedó afuera |
| `pronostico_correlaciones` | par de variables (formato largo, listo para una matriz) |
| `pronostico_segmentos` | segmento |
| `pronostico_validacion` | medición: resumen por ventana, cortes y meses hacia adelante |
| `pronostico_ficha` | dato suelto: modelo elegido, porqué, métricas, avisos |
| `pronostico_dim_fecha`, `pronostico_dim_segmento` | día y segmento: las dimensiones del modelo |

Las columnas y sus tipos son siempre los mismos, aunque una tabla venga vacía.

**«Total» no se suma dos veces.** `pronostico_mensual` trae el total además de los segmentos, porque el
total se proyecta y se mide aparte. Sumar la columna `real` a mano daría el doble. Usá las medidas de
`medidas_pronostico.dax`: sin segmento elegido leen la fila «Total»; con segmentos elegidos, los suman.
Los segmentos no tienen mínimo ni máximo: la banda se mide sólo para el total.

**El primer año.** Con más de 60 meses de historia, `pronostico_anual` informa el primer año entero y
`pronostico_mensual` sólo los meses que se muestran. Ese año sale con `en_mensual = false`.

**Un valor que no se suma** (un margen, un precio) se promedia: las medidas usan `AVERAGE` y, con varios
segmentos elegidos, dan un promedio simple entre ellos.

#### Publicarlo en Fabric

1. Subí la carpeta a `Files/mv/pronostico` del Lakehouse.
2. Corré `cargar_en_lakehouse.py` en un notebook. Crea o **reemplaza** las tablas `pronostico_*`; no toca
   ninguna otra.
3. En `Pronostico.SemanticModel/definition/expressions.tmdl`, poné el servidor SQL y el nombre de tu
   Lakehouse en lugar de `SERVIDOR_SQL_DEL_LAKEHOUSE` y `NOMBRE_DEL_LAKEHOUSE`.
4. Subí `Pronostico.SemanticModel` con la integración de Fabric con Git. Es Direct Lake: cuando vuelvas a
   cargar las tablas, toma los datos nuevos.

Sin Fabric, conectá Power BI Desktop a los archivos y creá las medidas en la tabla `pronostico_ficha`. En
`pronostico_mensual` las rechaza: una medida no puede llamarse como una columna de su tabla.

**Sin probar:** el modelo semántico y las medidas se verifican por estructura (que cada relación y cada
medida apunten a algo que existe), pero no se publicaron en un Fabric real ni se corrió la carga en Spark.

## Desde un notebook

### Sobre una tabla

```python
import sys; sys.path.append("/lakehouse/default/Files/mv-automl/backend")
from app import notebook as mv

datos = spark.sql("SELECT fecha, pais, ventas, inversion FROM VentasLH.ventas")
p = mv.proyectar(datos, fecha="fecha", valor="ventas", dimension="pais", explicativas=["inversion"])

p.resumen()        # veredicto, modelo, error y qué viene
p.tabla()          # los últimos 60 meses: real contra proyectado
p.futuro()         # los meses que vienen, con su banda
p.futuro("Uruguay")
p.modelos()        # todos los que compitieron
p.variables()      # en qué se apoyó el modelo

p.a_excel("/lakehouse/default/Files/mv/pronostico.xlsx")
p.para_powerbi("/lakehouse/default/Files/mv/pronostico")
p.guardar("/lakehouse/default/Files/mv/pronostico")      # mañana: mv.cargar_proyeccion(carpeta)
```

| Parámetro | Para qué |
|---|---|
| `horizonte` | meses a proyectar, de 12 a 60. Sin él, hasta diciembre del próximo año |
| `dimension` | proyecta además cada segmento |
| `explicativas` | columnas que pueden adelantar el resultado: precio, inversión, dólar |
| `agregacion` | `sum`, `avg`, `count`, `min` o `max` |
| `profundidad` | cuánto se busca: `rapida`, `normal` o `profunda` |
| `progreso=True` | imprime el avance en la celda |

La tabla puede venir por comprobante, por día o por mes, en Spark, pandas o Polars.

### Sobre cualquier modelo semántico

En un notebook de Fabric no hace falta bajar los datos: la medida se le pide al modelo.

```python
p = mv.proyectar_modelo_semantico(
    "Ventas LATAM", medida="Ventas netas", fecha="Calendario[Fecha]",
    dimension="Geografia[Pais]", explicativas=["Inversion en medios"],
    filtros={"Producto[Linea]": ["Cardio"]}, area="Comercial")
```

`fecha`, `dimension` y las claves de `filtros` se escriben `Tabla[Columna]`; `medida` y `explicativas` son
nombres de medidas. `area` es el área de trabajo, si no es la del notebook. Usa *semantic-link* (`sempy`),
que ya viene en Fabric; según Microsoft, `evaluate_measure` pide permiso de lectura y escritura sobre el
modelo.

**Una medida que no se suma no se junta por día.** El margen del mes no es la suma ni el promedio de los
márgenes de cada día, y un cliente que compró tres días es un cliente. Antes de proyectar se compara la
suma de los días contra el total que da el propio modelo:

* **coincide** (hasta 0,1 % de diferencia, por los redondeos): se trabaja con el detalle diario;
* **no coincide**: el valor de cada mes se le pide al modelo, con el mes entero en el filtro. Los años se
  informan como promedio y se proyecta sólo el total; para ver un segmento, filtralo:
  `filtros={"Geografia[Pais]": ["Uruguay"]}`.

En los dos casos el resultado lo dice en sus avisos.

`fecha` puede ser la columna de fecha del calendario o una de año y mes (`2024-01`, `202401`). Una de mes
solo («enero») no alcanza: no dice de qué año.

### Licencia

Los topes son los de siempre: filas por tabla en `proyectar`, y la salida a Power BI pide el mismo permiso
que aplicar un modelo. El Excel sale en todos los niveles; en demo, con su marca.

**Sin probar:** contra un modelo semántico real. Las pruebas usan un `sempy` de reemplazo que evalúa las
medidas sobre cada grupo, como lo haría DAX.
