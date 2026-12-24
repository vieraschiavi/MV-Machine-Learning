// MV AutoML Studio · Narración de los videos de la web, en los tres idiomas.
//
// Fuente única: `generar_voz.py` lee este mismo archivo para sintetizar el
// audio, así que lo que se escucha y lo que dice la web no se pueden
// desincronizar. Mismo criterio que `dashboard_estatico/guiones.js` de Kobra.
//
// Cada tramo lleva `t`: el segundo del video en el que empieza a hablar. Los
// tramos se sintetizan por separado y se montan en esa posición, así una frase
// que quede larga no corre a las demás.
//
// Es un .js y no un .json a propósito: la página se puede abrir con doble clic
// (protocolo file://), donde `fetch` de un archivo local lo bloquea CORS.
window.NARRACION = {
  "recorrido": {
    "es": [
      {
        "t": 0.6,
        "text": "MV AutoML Studio. De una planilla a un modelo que predice, sin escribir una sola línea de código."
      },
      {
        "t": 7.4,
        "text": "Empezás trayendo los datos. Un Excel, un CSV, o directo de tu servidor."
      },
      {
        "t": 12.8,
        "text": "Soltás el archivo y listo: tres mil filas leídas."
      },
      {
        "t": 16.4,
        "text": "La plataforma sola te dice qué tiene adentro."
      },
      {
        "t": 19.3,
        "text": "Cuánto falta, qué se repite, qué columna no sirve para nada."
      },
      {
        "t": 23.3,
        "text": "Y columna por columna: los importes, los días de atraso, el canal por el que se llamó."
      },
      {
        "t": 29.0,
        "text": "Hasta las notas escritas a mano las lee y las suma al análisis."
      },
      {
        "t": 32.9,
        "text": "Acá se ve qué se mueve junto con qué. Cuanto más fuerte el color, más se acompañan."
      },
      {
        "t": 38.0,
        "text": "También te dice qué identifica a cada fila y si falta algún período."
      },
      {
        "t": 42.0,
        "text": "Ahora le decís qué querés saber, con tus palabras: si el cliente va a pagar."
      },
      {
        "t": 46.5,
        "text": "Lo entiende, encuentra la columna y arma el plan."
      },
      {
        "t": 49.9,
        "text": "Reconoce que es una pregunta de sí o no, y te dice con cuánta confianza."
      },
      {
        "t": 54.6,
        "text": "Después prepara los datos y saca lo que ya tiene la respuesta adentro."
      },
      {
        "t": 58.6,
        "text": "Entrena. Prueba familias de modelos distintas y se queda con la mejor."
      },
      {
        "t": 63.1,
        "text": "El resultado se mide sobre datos que el modelo nunca vio. Es el número que vale."
      },
      {
        "t": 67.6,
        "text": "Cuanto más cerca de uno, mejor separa a los que pagan de los que no."
      },
      {
        "t": 71.8,
        "text": "Y te explica por qué: qué pesa y para qué lado empuja."
      },
      {
        "t": 75.5,
        "text": "Hablar con la persona es lo que más pesa. Cuanto más vieja la deuda, menos se cobra."
      },
      {
        "t": 80.5,
        "text": "Todo baja a Excel, listo para usar."
      },
      {
        "t": 83.2,
        "text": "Y si tus datos tienen fecha, también proyecta lo que viene, con su margen."
      }
    ],
    "en": [
      {
        "t": 0.6,
        "text": "MV AutoML Studio. From a spreadsheet to a model that predicts, without writing a single line of code."
      },
      {
        "t": 7.3,
        "text": "You start by bringing in the data. An Excel file, a CSV, or straight from your server."
      },
      {
        "t": 13.4,
        "text": "Drop the file and that's it: three thousand rows read."
      },
      {
        "t": 17.1,
        "text": "The platform tells you on its own what's inside."
      },
      {
        "t": 20.5,
        "text": "How much is missing, what repeats, which column is of no use at all."
      },
      {
        "t": 25.0,
        "text": "And column by column: the amounts, the days overdue, the channel used to call."
      },
      {
        "t": 30.1,
        "text": "It even reads the notes typed by hand and adds them to the analysis."
      },
      {
        "t": 34.7,
        "text": "Here you see what moves together with what. The stronger the colour, the closer they move."
      },
      {
        "t": 40.6,
        "text": "It also tells you what identifies each row and whether any period is missing."
      },
      {
        "t": 45.5,
        "text": "Now you say what you want to know, in your own words: whether the customer will pay."
      },
      {
        "t": 51.0,
        "text": "It understands, finds the column and builds the plan."
      },
      {
        "t": 54.6,
        "text": "It recognises it's a yes-or-no question, and tells you how confident it is."
      },
      {
        "t": 59.6,
        "text": "Then it prepares the data and removes whatever already carries the answer inside."
      },
      {
        "t": 64.6,
        "text": "It trains. It tries different families of models and keeps the best one."
      },
      {
        "t": 69.4,
        "text": "The result is measured on data the model never saw. That's the number that counts."
      },
      {
        "t": 74.7,
        "text": "The closer to one, the better it separates those who pay from those who don't."
      },
      {
        "t": 79.5,
        "text": "And it explains why: what weighs, and which way it pushes."
      },
      {
        "t": 83.6,
        "text": "Talking to the person is what weighs the most. The older the debt, the less gets collected."
      },
      {
        "t": 89.0,
        "text": "Everything goes down to Excel, ready to use."
      },
      {
        "t": 92.1,
        "text": "And if your data has dates, it also projects what comes next, with its margin."
      }
    ],
    "pt": [
      {
        "t": 0.6,
        "text": "MV AutoML Studio. De uma planilha a um modelo que prevê, sem escrever uma única linha de código."
      },
      {
        "t": 7.5,
        "text": "Você começa trazendo os dados. Um Excel, um CSV, ou direto do seu servidor."
      },
      {
        "t": 12.6,
        "text": "Solta o arquivo e pronto: três mil linhas lidas."
      },
      {
        "t": 16.1,
        "text": "A plataforma sozinha diz o que tem lá dentro."
      },
      {
        "t": 19.2,
        "text": "Quanto falta, o que se repete, qual coluna não serve para nada."
      },
      {
        "t": 23.5,
        "text": "E coluna por coluna: os valores, os dias de atraso, o canal pelo qual se ligou."
      },
      {
        "t": 28.4,
        "text": "Até as anotações escritas à mão ela lê e soma à análise."
      },
      {
        "t": 32.6,
        "text": "Aqui se vê o que anda junto com o quê. Quanto mais forte a cor, mais se acompanham."
      },
      {
        "t": 37.8,
        "text": "Também diz o que identifica cada linha e se falta algum período."
      },
      {
        "t": 41.9,
        "text": "Agora você diz o que quer saber, com as suas palavras: se o cliente vai pagar."
      },
      {
        "t": 46.8,
        "text": "Ela entende, encontra a coluna e monta o plano."
      },
      {
        "t": 50.1,
        "text": "Reconhece que é uma pergunta de sim ou não, e diz com quanta confiança."
      },
      {
        "t": 54.6,
        "text": "Depois prepara os dados e tira o que já tem a resposta dentro."
      },
      {
        "t": 58.6,
        "text": "Treina. Testa famílias de modelos diferentes e fica com a melhor."
      },
      {
        "t": 63.0,
        "text": "O resultado é medido sobre dados que o modelo nunca viu. É o número que vale."
      },
      {
        "t": 68.0,
        "text": "Quanto mais perto de um, melhor separa quem paga de quem não paga."
      },
      {
        "t": 72.4,
        "text": "E explica por quê: o que pesa e para que lado empurra."
      },
      {
        "t": 76.0,
        "text": "Falar com a pessoa é o que mais pesa. Quanto mais velha a dívida, menos se recebe."
      },
      {
        "t": 81.5,
        "text": "Tudo vai para o Excel, pronto para usar."
      },
      {
        "t": 84.4,
        "text": "E se os seus dados têm data, ela também projeta o que vem pela frente, com a sua margem."
      }
    ]
  },
  "tablero": {
    "es": [
      {
        "t": 0.6,
        "text": "El tablero se arma solo con cualquier dataset o consulta SQL."
      },
      {
        "t": 4.6,
        "text": "La plataforma detecta las métricas, las dimensiones y la columna de tiempo, y decide qué vale la pena mostrar."
      },
      {
        "t": 11.1,
        "text": "Cada indicador compara contra el mes anterior, contra el mismo mes del año pasado y el acumulado del año contra el anterior. En verde lo que crece, en rojo lo que cae."
      },
      {
        "t": 21.0,
        "text": "Y respeta la unidad: los montos varían en porcentaje, y lo que ya es un porcentaje varía en puntos porcentuales."
      },
      {
        "t": 27.6,
        "text": "Los filtros recalculan todo: indicadores, series, barras y tabla."
      },
      {
        "t": 32.2,
        "text": "El tablero completo se exporta a Excel o CSV con los filtros puestos, una hoja por gráfico."
      },
      {
        "t": 38.1,
        "text": "Y se le puede preguntar en castellano. Traduce la pregunta a SQL, la ejecuta de verdad sobre los datos y responde con el resultado real, no de memoria."
      }
    ],
    "en": [
      {
        "t": 0.6,
        "text": "The dashboard builds itself from any dataset or SQL query."
      },
      {
        "t": 4.7,
        "text": "The platform detects the metrics, the dimensions and the time column, and decides what is worth showing."
      },
      {
        "t": 11.4,
        "text": "Every indicator compares against the previous month, against the same month last year, and year to date against the previous one. Green when it grows, red when it falls."
      },
      {
        "t": 21.9,
        "text": "And it respects the unit: amounts vary in percent, and what already is a percentage varies in percentage points."
      },
      {
        "t": 29.0,
        "text": "Filters recalculate everything: indicators, series, bars and table."
      },
      {
        "t": 34.0,
        "text": "The whole dashboard exports to Excel or CSV with the filters applied, one sheet per chart."
      },
      {
        "t": 40.3,
        "text": "And you can ask it in plain language. It translates the question into SQL, actually runs it against the data and answers from the real result, not from memory."
      }
    ],
    "pt": [
      {
        "t": 0.6,
        "text": "O painel se monta sozinho com qualquer conjunto de dados ou consulta SQL."
      },
      {
        "t": 5.7,
        "text": "A plataforma detecta as métricas, as dimensões e a coluna de tempo, e decide o que vale a pena mostrar."
      },
      {
        "t": 12.1,
        "text": "Cada indicador compara contra o mês anterior, contra o mesmo mês do ano passado e o acumulado do ano contra o anterior. Em verde o que cresce, em vermelho o que cai."
      },
      {
        "t": 22.8,
        "text": "E respeita a unidade: os valores variam em porcentagem, e o que já é uma porcentagem varia em pontos percentuais."
      },
      {
        "t": 29.6,
        "text": "Os filtros recalculam tudo: indicadores, séries, barras e tabela."
      },
      {
        "t": 34.8,
        "text": "O painel completo é exportado para Excel ou CSV com os filtros aplicados, uma aba por gráfico."
      },
      {
        "t": 41.1,
        "text": "E dá para perguntar em linguagem comum. Traduz a pergunta para SQL, executa de verdade sobre os dados e responde com o resultado real, não de memória."
      }
    ]
  },
  "proyeccion": {
    "es": [
      {
        "t": 0.6,
        "text": "Ahora mirá para adelante: cuánto podés vender el año que viene, y cuánto creerle a ese número."
      },
      {
        "t": 6.1,
        "text": "Elegís qué proyectar. Acá, las ventas de cada mes, abiertas por país."
      },
      {
        "t": 10.9,
        "text": "Y hasta cuándo: de uno a cinco años."
      },
      {
        "t": 13.7,
        "text": "Con un clic, prueba distintos métodos sobre tus datos."
      },
      {
        "t": 17.2,
        "text": "Vuelve a varios momentos del pasado, proyecta sin ver lo que vino después, y se pone nota."
      },
      {
        "t": 22.4,
        "text": "Primero, la respuesta: para qué sirve, cuánto viene, y cuánto se equivocó en meses que no había visto."
      },
      {
        "t": 29.0,
        "text": "En azul, lo que pasó. En naranja, lo que viene, con el margen de cuánto puede moverse."
      },
      {
        "t": 34.8,
        "text": "Mes a mes, lo que pasó al lado de lo que habría proyectado."
      },
      {
        "t": 38.4,
        "text": "Te muestra todos los métodos que compitieron, y cuánto se equivocó cada uno."
      },
      {
        "t": 42.7,
        "text": "Qué empuja el número para arriba, y qué lo tira para abajo."
      },
      {
        "t": 46.2,
        "text": "La misma proyección, abierta por país."
      },
      {
        "t": 49.2,
        "text": "Y si los datos no dan para proyectar, también te lo dice."
      },
      {
        "t": 52.6,
        "text": "Todo baja a Excel, con sus gráficos, listo para la reunión."
      }
    ],
    "en": [
      {
        "t": 0.6,
        "text": "Now look ahead: how much you could sell next year, and how far to trust that number."
      },
      {
        "t": 6.1,
        "text": "You choose what to project. Here, monthly sales, broken down by country."
      },
      {
        "t": 10.9,
        "text": "And how far: from one year to five."
      },
      {
        "t": 13.5,
        "text": "With one click, it tries different methods on your data."
      },
      {
        "t": 17.3,
        "text": "It goes back to several points in the past, projects without seeing what came next, and grades itself."
      },
      {
        "t": 23.9,
        "text": "First, the answer: what it is good for, how much is coming, and how far off it was on months it had not seen."
      },
      {
        "t": 30.9,
        "text": "In blue, what happened. In orange, what is coming, with the margin it can move within."
      },
      {
        "t": 36.5,
        "text": "Month by month, what happened next to what it would have projected."
      },
      {
        "t": 40.6,
        "text": "It shows every method that competed, and how far off each one was."
      },
      {
        "t": 45.0,
        "text": "What pushes the number up, and what pulls it down."
      },
      {
        "t": 48.5,
        "text": "The same projection, broken down by country."
      },
      {
        "t": 51.7,
        "text": "And if the data is not enough to project, it tells you that too."
      },
      {
        "t": 56.0,
        "text": "Everything goes down to Excel, charts included, ready for the meeting."
      }
    ],
    "pt": [
      {
        "t": 0.6,
        "text": "Agora olhe para a frente: quanto você pode vender no ano que vem, e o quanto confiar nesse número."
      },
      {
        "t": 6.6,
        "text": "Você escolhe o que projetar. Aqui, as vendas de cada mês, abertas por país."
      },
      {
        "t": 11.4,
        "text": "E até quando: de um a cinco anos."
      },
      {
        "t": 14.0,
        "text": "Com um clique, ele testa métodos diferentes sobre os seus dados."
      },
      {
        "t": 18.1,
        "text": "Ele volta a vários momentos do passado, projeta sem ver o que veio depois, e se dá uma nota."
      },
      {
        "t": 23.8,
        "text": "Primeiro, a resposta: para que serve, quanto vem, e quanto errou em meses que não tinha visto."
      },
      {
        "t": 29.6,
        "text": "Em azul, o que aconteceu. Em laranja, o que vem, com a margem de quanto pode variar."
      },
      {
        "t": 34.8,
        "text": "Mês a mês, o que aconteceu ao lado do que ele teria projetado."
      },
      {
        "t": 39.0,
        "text": "Mostra todos os métodos que competiram, e quanto errou cada um."
      },
      {
        "t": 43.1,
        "text": "O que empurra o número para cima, e o que puxa para baixo."
      },
      {
        "t": 47.1,
        "text": "A mesma projeção, aberta por país."
      },
      {
        "t": 49.7,
        "text": "E se os dados não bastam para projetar, ele também avisa."
      },
      {
        "t": 53.9,
        "text": "Tudo vai para o Excel, com os gráficos, pronto para a reunião."
      }
    ]
  }
};
