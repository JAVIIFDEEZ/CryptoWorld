"""
methodology.py — Qué significa cada cifra propia, y dónde deja de valer.

Por qué esto es código y no un documento suelto
───────────────────────────────────────────────
Una nota metodológica en un PDF envejece mal: el código cambia, el umbral se
recalibra y el documento sigue diciendo lo de antes. Aquí las notas viven junto a
la implementación, se sirven por la misma API y se prueban con la misma suite,
así que una métrica que cambia de definición sin actualizar su nota rompe un
test en lugar de mentirle a quien la lee.

Qué lleva cada entrada
──────────────────────
Tres campos y ninguno es decorativo:

  · **qué mide** — la definición operativa, no el nombre bonito.
  · **supuestos** — lo que tiene que ser cierto para que el número signifique lo
    que parece.
  · **límites** — cuándo NO vale. Es el campo que casi nadie publica y el único
    que distingue una nota metodológica de un folleto.

La regla que gobierna todas ellas
─────────────────────────────────
Ninguna cifra que esta plataforma muestre puede estar (a) dentro de muestra,
(b) bruta de costes o (c) sin deflactar por el número de configuraciones
probadas. Cuando una métrica incumple alguna, se dice en sus límites en lugar de
retirarla en silencio: un número retirado no enseña nada, uno acotado sí.

Capa de dominio: datos y texto, sin Django ni cálculo.
"""

from __future__ import annotations

# Versión de la nota. Cambia cuando cambia una definición, no cuando se corrige
# una errata: quien citó una cifra tiene que poder saber contra qué definición
# la citó.
METHODOLOGY_VERSION = "2026.12"

NOTES: tuple[dict, ...] = (
    {
        "key": "fitness",
        "title": "Fitness del generador",
        "what": (
            "Ratio de Sharpe fuera de muestra en validación hacia delante, NETO de "
            "comisiones y deslizamiento, penalizado por la brecha entre dentro y "
            "fuera de muestra, por rotación y por complejidad del genoma."),
        "assumptions": (
            "Que los costes configurados se parecen a los reales del usuario, y "
            "que el activo tiene profundidad suficiente para que el tamaño "
            "operado no mueva el precio."),
        "limits": (
            "NO es el rendimiento esperado. Es la función que ordena candidatas "
            "dentro de una búsqueda, y está optimizada por un algoritmo genético: "
            "el valor de la ganadora está sesgado al alza por selección, que es "
            "precisamente lo que el Sharpe deflactado corrige después. Leer el "
            "fitness como una previsión de rentabilidad es el error más común."),
    },
    {
        "key": "deflated_sharpe",
        "title": "Sharpe deflactado (DSR)",
        "what": (
            "Probabilidad de que el Sharpe observado sea superior al mejor que "
            "produciría el azar habiendo probado el mismo número de "
            "configuraciones, con la varianza observada entre ellas."),
        "assumptions": (
            "Que el número de pruebas registrado es el real. Por eso cada "
            "ejecución del generador queda registrada aunque no produzca ninguna "
            "estrategia: contar solo las búsquedas fructíferas subestimaría N y "
            "haría el deflactado demasiado generoso."),
        "limits": (
            "Corrige la multiplicidad de ESTA plataforma, no la del usuario. Si "
            "alguien consulta veinte activos y se queda con el mejor, ha hecho "
            "veinte pruebas más que el DSR no ve."),
    },
    {
        "key": "pbo",
        "title": "Probabilidad de sobreajuste (PBO)",
        "what": (
            "Frecuencia con la que la configuración óptima dentro de muestra cae "
            "por debajo de la mediana fuera de muestra, sobre particiones "
            "combinatorias de la serie."),
        "assumptions": (
            "Que la matriz de rendimientos viene de las configuraciones realmente "
            "evaluadas por la búsqueda."),
        "limits": (
            "Alimentado con vecinos perturbados de una sola campeona mide "
            "estabilidad paramétrica, no sobreajuste de selección, y sale casi "
            "siempre bien. Ese uso existía y se renombró a «sensibilidad "
            "paramétrica», que es lo que era."),
    },
    {
        "key": "purged_cv",
        "title": "Validación purgada con embargo",
        "what": (
            "Partición hacia delante que elimina del entrenamiento las muestras "
            "cuya etiqueta se resuelve dentro del tramo de prueba, más un margen "
            "adicional por correlación serial."),
        "assumptions": (
            "Que el horizonte declarado es el real: es a la vez lo que se predice "
            "y lo que se purga, y no son dos parámetros sino uno."),
        "limits": (
            "Respetar el orden temporal no basta y esa confusión estuvo en este "
            "motor: medido sobre ocho series de ruido puro, la falta de purga "
            "inflaba la precisión publicada en 0,76 puntos porcentuales."),
    },
    {
        "key": "edge_ml",
        "title": "Edge del modelo de dirección",
        "what": (
            "Precisión fuera de muestra menos la de predecir siempre la clase "
            "mayoritaria, con intervalo de Wilson al 95 %."),
        "assumptions": (
            "Clases razonablemente equilibradas y muestra fuera de muestra "
            "suficiente para que el intervalo signifique algo."),
        "limits": (
            "El veredicto exige que el intervalo excluya el cero, no que la "
            "magnitud supere un umbral. Con unos cientos de observaciones el "
            "error estándar ronda los dos puntos, así que un edge del 4 % no "
            "llega a dos desviaciones típicas: el umbral fijo anterior no medía "
            "señal. Y un edge direccional de 1-2 % —el único realista en cripto "
            "líquido— necesita del orden de 4.000 a 15.000 observaciones para "
            "detectarse; por debajo de eso, «sin edge» significa «esta muestra no "
            "puede responder», que no es lo mismo."),
    },
    {
        "key": "feature_importance",
        "title": "Importancia de variables",
        "what": (
            "Caída de precisión fuera de muestra al permutar cada grupo de "
            "variables en los tramos purgados, con error estándar entre tramos y "
            "corrección por multiplicidad."),
        "assumptions": (
            "Que las variables muy correlacionadas se miden agrupadas: por "
            "separado se sustituyen entre sí y todas parecen inútiles."),
        "limits": (
            "Con 3-6 tramos el contraste tiene poca potencia. Un grupo no "
            "significativo significa «no se ha demostrado que aporte», nunca «se "
            "ha demostrado que no aporta». La métrica anterior —impureza del "
            "bosque— era dentro de muestra y estaba sesgada por cardinalidad."),
    },
    {
        "key": "option_moments",
        "title": "Momentos implícitos de la superficie de opciones",
        "what": (
            "Varianza implícita libre de modelo (la integral del VIX sobre precios "
            "de opciones fuera del dinero ponderados por 1/K²), risk reversal y "
            "butterfly a 25 delta, y prima de riesgo de varianza contra la "
            "volatilidad realizada. Del vencimiento cotizado más cercano a 30 días."),
        "assumptions": (
            "Que la cadena tiene al menos cinco strikes con precio fuera del dinero "
            "y que el vencimiento está a más de cinco días — por debajo, la "
            "implícita se vuelve errática y ensucia la serie."),
        "limits": (
            "La truncación de las colas SIEMPRE infravalora la varianza: la fórmula "
            "es una integral sobre strikes infinitos aproximada con los que existen, "
            "y el integrando es positivo, así que cortarlo solo puede restar. En "
            "cripto las cadenas son más estrechas que en renta variable y el sesgo "
            "es mayor; la salida reporta hasta dónde llega la cadena en σ para "
            "poder juzgarlo. La varianza es libre de modelo PERO el delta con el "
            "que se localizan las alas de 25 no lo es: no se observa, se calcula "
            "con Black-76. Y la volatilidad de la volatilidad no sale de una foto: "
            "necesita serie, y una cadena de opciones no se reconstruye hacia atrás. "
            "La prima de varianza no es un carry cosechable — paga el riesgo de "
            "cola, que en cripto es una pérdida enorme tras muchas ganancias "
            "pequeñas."),
    },
    {
        "key": "conformal",
        "title": "Umbral conformal de la predicción",
        "what": (
            "Umbral que decide si se proclama dirección, derivado de la tasa de "
            "error tolerada (10 %) en lugar de elegido. Devuelve un conjunto de "
            "etiquetas: una (dirección), dos (el modelo no distingue) o ninguna "
            "(la vela es atípica para lo que el modelo vio al calibrarse)."),
        "assumptions": (
            "Se calibra en la primera mitad del tramo fuera de muestra y se mide "
            "la cobertura en la segunda, para que el umbral no se evalúe sobre los "
            "puntos que lo fijaron."),
        "limits": (
            "La garantía clásica de la predicción conformal es de muestra finita "
            "PERO exige intercambiabilidad, y una serie de precios no la cumple: "
            "hay dependencia temporal y cambios de régimen. Lo que se afirma aquí "
            "es la garantía de LARGO PLAZO del nivel adaptativo, que es más débil "
            "y es la verdadera. Y la cobertura sola engaña: el 90 % se consigue "
            "devolviendo siempre las dos etiquetas, así que hay que leerla junto al "
            "tamaño medio del conjunto. Sustituye a una banda fija del 0,05 que, "
            "medida sobre ruido puro, proclamaba dirección en el 68,8 % de las velas "
            "fallando el 50,6 %; el umbral conformal proclama en el 15,3 %."),
    },
    {
        "key": "factor_alpha",
        "title": "Alfa frente a los tres factores de cripto",
        "what": (
            "Intercepto de la regresión de los retornos de la estrategia sobre "
            "mercado (CMKT), tamaño (CSMB) y momento (CMOM), con errores estándar "
            "de Newey-West. Es el retorno que no explica ninguna de las tres "
            "exposiciones."),
        "assumptions": (
            "Que el universo tiene al menos diez activos por periodo —con menos, "
            "un quintil son dos monedas y el factor es ruido— y que las variables "
            "de ordenación describen la semana anterior a la que se mide."),
        "limits": (
            "El tamaño se aproxima con volumen en dólares y no con capitalización: "
            "la capitalización solo existe como foto actual y usarla para ordenar "
            "el pasado sería lookahead. El universo se elige con la capitalización "
            "de hoy, así que los factores están medidos sobre SUPERVIVIENTES y su "
            "rendimiento está sesgado al alza. Y un alfa estadísticamente "
            "significativo con magnitud económica nula no cuenta: una estrategia "
            "que ES una combinación de los factores deja residuos minúsculos, el "
            "error estándar se va a cero y el estadístico t se dispara sobre un "
            "alfa de 0,00 % — se exige además un 1 % anual como mínimo. "
            "Referencia: Liu, Tsyvinski y Wu (2022), Journal of Finance 77(2)."),
    },
    {
        "key": "execution_cost",
        "title": "Coste de ejecución por tamaño",
        "what": (
            "Impacto esperado de una orden según el modelo de raíz cuadrada, "
            "calibrado con el volumen medio diario en USD y la volatilidad "
            "diaria observados."),
        "assumptions": (
            "Condiciones de mercado típicas y un único parámetro libre (gamma), "
            "que se declara en la respuesta en lugar de calibrarse sobre el mismo "
            "histórico con el que se valida la estrategia."),
        "limits": (
            "NO es una lectura del libro de órdenes. La plataforma consulta "
            "profundidad en vivo pero no la archiva, así que no hay serie con la "
            "que medir el coste real hacia atrás ni con la que contrastar este "
            "modelo. En estrés el coste real será mayor."),
    },
    {
        "key": "edge_test",
        "title": "Test de potencia: dirección frente a volatilidad",
        "what": (
            "Corre las dos preguntas sobre la misma serie con la misma validación "
            "purgada y dice cuál puede responder la muestra disponible."),
        "assumptions": (
            "Para la volatilidad, que la hipótesis nula es la media constante del "
            "entrenamiento y no la persistencia."),
        "limits": (
            "El criterio de partida —batir a la persistencia— se descartó al "
            "calibrar sobre series con la respuesta conocida, porque falla en las "
            "dos direcciones: una serie homocedástica, impredecible por "
            "construcción, lo cumple con R² relativo +0,45, y series GARCH con "
            "correlación de 0,7 no lo cumplen en 7 de 9 casos. Y el HAR con el que "
            "se juzga NO era un HAR hasta 1.340: sus escalas se aplicaban como "
            "VELAS, así que con datos horarios los componentes diario, semanal y "
            "mensual eran 1 h, 5 h y 22 h — los tres dentro del mismo día. Ahora "
            "son escalas de calendario (1, 7 y 30 días, el análogo 24/7 de las "
            "sesiones de Corsi) y el componente mensual consume 720 velas antes "
            "de existir, así que hace falta bastante más muestra."),
    },
    {
        "key": "incubation",
        "title": "Puerta de incubación",
        "what": (
            "Periodo mínimo de funcionamiento en simulado, con un número mínimo de "
            "operaciones, sin degradación y —el criterio que de verdad manda— con "
            "EVIDENCIA ESTADÍSTICA de ventaja: un Sharpe probabilístico (PSR) de al "
            "menos el 95 % sobre la curva de patrimonio remuestreada a diaria. El "
            "MinTRL acompaña al veredicto como plazo: cuántos días de curva harían "
            "falta al ritmo actual."),
        "assumptions": (
            "Que el periodo incubado es posterior a la fijación de la estrategia. Y "
            "que la curva se evalúa a cadencia DIARIA: las instantáneas nativas son "
            "cada quince minutos y están autocorreladas cuando hay posición abierta, "
            "mientras que el PSR supone independencia. Medido con Sharpe real cero, "
            "la serie cruda dejaba pasar hasta el 33 % de las carteras y la diaria "
            "el 5 %."),
        "limits": (
            "Es el único filtro que el sobreajuste no puede burlar, porque no hay "
            "nada que ajustar sobre datos que aún no han ocurrido. A cambio es "
            "lento, y no dice nada sobre regímenes que no hayan ocurrido durante la "
            "incubación. Durante un tiempo esta puerta exigió solo catorce días y "
            "CINCO operaciones sin pedir rentabilidad, y dejaba pasar el 100 % de "
            "las carteras con Sharpe real cero; ahora pasa el 5 %, que es el nivel "
            "nominal. El coste medido de esa exigencia: con un Sharpe real de 2,0 "
            "pasa el 28 % de las carteras a los 90 días y el 67 % al año. Falla "
            "CERRADO: sin curva archivada no se abre, porque la ausencia de "
            "evidencia no es evidencia."),
    },
    {
        "key": "risk_gate",
        "title": "Controles de riesgo del OMS",
        "what": (
            "Límite de pérdida diaria y de concentración, evaluados antes de "
            "enviar cualquier compra, tanto en el espejo de paper a real como en "
            "la compra manual."),
        "assumptions": (
            "Que la política del usuario está configurada; sin límite fijado no "
            "hay nada que hacer cumplir."),
        "limits": (
            "Un control que no puede evaluarse NO autoriza: si la comprobación "
            "falla, la compra se bloquea. Antes devolvía «adelante», es decir "
            "fallaba abierto justo cuando el sistema estaba roto. Las ventas no "
            "pasan por el control y nunca se bloquean: reducir exposición tiene "
            "que poder hacerse siempre."),
    },
    {
        "key": "correlation_break",
        "title": "Ruptura de correlación (CUSUM)",
        "what": (
            "Suma acumulada de desviaciones estandarizadas de la correlación "
            "móvil entre dos activos, transformada con Fisher y calculada sobre "
            "retornos divididos por su volatilidad local. Avisa cuando la suma "
            "supera un umbral que NO se elige: es el estadístico de orden "
            "⌈(R+1)(1−α)⌉ del máximo alcanzado en réplicas de un nulo de "
            "correlación constante construido sobre el propio histórico."),
        "assumptions": (
            "Que el tramo de referencia estaba tranquilo de verdad. La media y la "
            "desviación con las que se mide todo salen de ahí, y si la "
            "correlación ya derivaba despacio durante la referencia, esa deriva "
            "infla la desviación y el detector pierde potencia. Se puede "
            "comprobar: `sigma0_z` muy por encima de 1/√(ventana−3) dice que el "
            "tramo tranquilo no lo era. Y que la referencia cubre al menos doce "
            "ventanas INDEPENDIENTES, no doce observaciones."),
        "limits": (
            "El umbral controla la falsa alarma de forma APROXIMADA. Medido sobre "
            "series sintéticas con correlación constante, la tasa observada fue de "
            "alrededor del 7 % contra un 5 % nominal, y el exceso no baja al subir "
            "las réplicas del nulo: viene del propio nulo remuestreado, que se "
            "queda algo corto de cola. Se queda del lado generoso, que para un "
            "vigilante de riesgo es el lado correcto, pero no es el 5 % exacto; "
            "quien necesite un 5 % efectivo ha de pedir α≈0,035. El detector ve "
            "desplazamientos de NIVEL persistentes y no ve un cambio de varianza "
            "con la misma media, ni una relación que se vuelve no lineal "
            "conservando su correlación, ni un cambio más corto que su propio "
            "retardo. Y el retardo es real: una caída de 0,80 a 0,30 se detectó "
            "en unas 33 barras y una de 0,80 a 0,65 en unas 121, con el 90 % de "
            "detección. Un veredicto ESTABLE sobre un tramo vigilado corto no "
            "dice que la correlación aguante: dice que aún no había datos para "
            "verlo. El punto de cambio que se informa es un estimador que llega "
            "unas barras TARDE, no una cota del momento del suceso."),
    },
    {
        "key": "event_study",
        "title": "Estudio de eventos del calendario",
        "what": (
            "Dos medidas alrededor de cada evento programado: el retorno anormal "
            "acumulado frente a la media de una ventana de estimación separada por "
            "un hueco, y la razón entre la volatilidad realizada en la ventana de "
            "reacción y la de esa misma referencia. El contraste es una permutación "
            "de etiquetas entre los eventos y un grupo de control formado por "
            "instantes de la MISMA hora y el MISMO día de la semana sin evento."),
        "assumptions": (
            "Que el grupo de control es comparable. Es el supuesto que sostiene "
            "todo y el que casi nadie declara: si el control no conserva la casilla "
            "del calendario, cualquier efecto de día u hora se atribuye al evento. "
            "Medido: sobre una serie con un efecto fuerte de viernes por la mañana "
            "y NINGÚN efecto de vencimiento, un control de instantes uniformes da "
            "un falso positivo en 7 de 8 muestras y el control emparejado en 1 de "
            "8. Y que el número de eventos da para concluir: cuatro halvings no "
            "permiten ningún contraste."),
        "limits": (
            "Un efecto detectado NO es una estrategia. Dice que alrededor del "
            "evento pasa algo medible, no que se pueda capturar después de "
            "comisiones y deslizamiento — y el evento es justo el momento en que el "
            "diferencial se abre y la profundidad desaparece, así que el coste de "
            "ejecución ahí es varias veces el normal. Hay familias cuyo efecto NO "
            "es identificable en absoluto: si la familia ocupa todas las casillas "
            "de su hora, «¿mueve el evento?» y «¿se mueve el mercado a esa hora?» "
            "son la misma pregunta, y el informe lo declara en vez de devolver un "
            "«sin efecto» que sería un artefacto. Los eventos macro afectan a todos "
            "los activos a la vez, así que promediar entre activos no reduce la "
            "varianza: un estudio sobre diez activos y un calendario tiene la "
            "potencia de uno sobre un activo."),
    },
    {
        "key": "calendar_features",
        "title": "Variables de calendario",
        "what": (
            "Distancia a los próximos eventos programados de importancia alta, la "
            "distancia desde el último y si la vela cae dentro de su ventana de "
            "reacción, todo normalizado y con tope."),
        "assumptions": (
            "Que el evento estaba ANUNCIADO antes de la vela. Es la única familia "
            "de variables exógenas de esta plataforma a la que se le permite mirar "
            "hacia delante, porque las fechas se publican con antelación, y por eso "
            "mismo la más fácil de contaminar: solo entran eventos cuyo anuncio es "
            "anterior o igual a la vela."),
        "limits": (
            "Solo instantes, nunca CONTENIDO. La sorpresa frente al consenso no "
            "aparece y no es un olvido: no existe hasta que el evento ocurre, así "
            "que en una vela anterior sería lookahead. Y el calendario cubre lo "
            "derivable por regla —liquidaciones de financiación, vencimientos, "
            "cierres de periodo, nómina no agrícola y halvings ocurridos—; el FOMC, "
            "el IPC, el PCE, el PIB y el BCE NO están, porque sus fechas no salen "
            "de ninguna regla y ponerlas a ojo produciría un estudio sobre días en "
            "los que no pasó nada."),
    },
    {
        "key": "correlation_map",
        "title": "Mapa de correlaciones y apuestas efectivas",
        "what": (
            "Matriz de correlaciones de la cesta sobre retornos desvolatilizados, "
            "ORDENADA por conglomerados —el mismo recorrido de hojas que la paridad "
            "de riesgo jerárquica— y resumida en dos cifras del espectro: la "
            "fracción de varianza que explica un único factor común y el número "
            "efectivo de apuestas, que es la exponencial de la entropía del "
            "espectro normalizado."),
        "assumptions": (
            "Que las series están unidas por marca temporal y no emparejadas por "
            "posición: dos series desfasadas una barra no dan una correlación mal "
            "estimada, dan otra cantidad. Y que se lee como una estimación con "
            "error: con ventana 90 el error típico de cada celda es de 0,11 en el "
            "espacio de Fisher, así que dos celdas que difieren en menos que eso "
            "son la misma celda pintada distinta."),
        "limits": (
            "Las marcas de «cambió más que el ruido» NO llevan corrección por "
            "multiplicidad: son n(n−1)/2 comparaciones y con veinte activos son "
            "190, de las que unas diez saldrán marcadas sin que nada haya cambiado. "
            "Sirven para dirigir la mirada; para AFIRMAR que una correlación se ha "
            "roto está el detector de rupturas, que calibra su umbral contra el "
            "nulo de cada pareja. Medido: la tasa de celdas marcadas sobre series "
            "con correlación constante es del 4,1 %, coherente con el umbral de dos "
            "errores típicos. Y la correlación es lineal y contemporánea: no ve una "
            "relación no lineal ni una con retardo, que es lo que mide el estudio "
            "de adelanto-retardo."),
    },
    {
        "key": "seasonality",
        "title": "Rejilla de hora de la semana",
        "what": (
            "Movimiento absoluto medio y retorno medio en cada una de las 168 "
            "casillas de 7 días × 24 horas UTC, contrastados contra un nulo por "
            "PERMUTACIÓN DE BLOQUES de longitud coprima con 168 — que rompe la "
            "alineación con la rejilla y conserva el agrupamiento de volatilidad "
            "dentro de cada bloque."),
        "assumptions": (
            "Que hay semanas suficientes para que cada casilla tenga observaciones: "
            "por debajo de doce por casilla el ruido de la casilla domina cualquier "
            "efecto y no se emite veredicto. Y que se respeta el orden del "
            "procedimiento: PRIMERO un contraste global y solo si pasa las casillas "
            "una por una. Son 168 contrastes y al 5 % por casilla ocho saldrían "
            "significativas sin que haya nada."),
        "limits": (
            "La rejilla es en UTC y fija, así que no se mueve con el horario de "
            "verano: una casilla que corresponda a la apertura de un mercado "
            "concreto se reparte entre dos casillas contiguas durante ocho meses al "
            "año y el efecto aparece diluido en las dos. Los p-valores por casilla "
            "usan los momentos del nulo empírico y la COLA DE LA NORMAL, porque un "
            "recuento sobre R réplicas no baja de 1/(R+1) y con 168 casillas el "
            "umbral de Benjamini-Hochberg es más pequeño que eso; es una "
            "aproximación defendible por el teorema central del límite, no una "
            "medición exacta. Y una casilla activa NO es una oportunidad: más "
            "movimiento con dirección impredecible es más deslizamiento y más stops "
            "saltados por ruido, así que el uso correcto es evitarla."),
    },
    {
        "key": "execution_window",
        "title": "Ventana de ejecución",
        "what": (
            "Un veredicto sobre si el momento actual es caro para ejecutar, y cuál "
            "es el tramo más barato de las próximas horas. Compone tres cosas: la "
            "casilla de la rejilla de hora de la semana, los eventos programados "
            "derivables por regla con su ventana de contagio, y el coste estimado al "
            "tamaño pedido."),
        "assumptions": (
            "Que el patrón semanal del pasado sigue vigente. La estructura de "
            "sesiones cambia cuando cambia quién opera, así que una rejilla "
            "estimada sobre años describe un promedio y no el mes que viene. Y que "
            "el veredicto solo usa el componente horario cuando HAY base: si el "
            "estudio de estacionalidad no encontró estructura, la hora no entra y la "
            "salida lo declara en vez de pintar un semáforo sobre un número sin "
            "significado."),
        "limits": (
            "Es un FILTRO DE EJECUCIÓN, no una señal. No dice qué comprar ni hacia "
            "dónde va el precio, y una hora tranquila no es una hora en la que suba: "
            "es una en la que cuesta menos entrar. La puntuación por hora es una "
            "ORDENACIÓN para decidir cuándo mirar, no un contraste estadístico — lo "
            "que sí lleva contraste es la rejilla, y el campo `established` dice si "
            "la casilla actual sobrevivió a su corrección por multiplicidad o es "
            "solo una pista. El calendario únicamente cubre lo derivable por regla, "
            "así que la ausencia de eventos en la lista NO significa que no haya nada "
            "previsto: el FOMC, el IPC y las decisiones regulatorias no están. Y el "
            "coste es de un modelo calibrado con volumen y volatilidad, no una "
            "lectura del libro: en el momento de un evento el libro real es peor que "
            "el que el modelo supone."),
    },
    {
        "key": "alpha_capacity",
        "title": "Techo de capacidad del alfa",
        "what": (
            "El tamaño de cartera a partir del cual el coste de ejecución se come la "
            "ventaja. Une las dos mitades que este motor medía por separado y nunca "
            "había juntado: el alfa frente a los tres factores de cripto y el coste "
            "de ejecutarla. Devuelve la alfa neta en función del nocional y el punto "
            "donde cruza cero. Es la tesis del capital pequeño convertida en número: "
            "una ventaja que existe porque el activo es demasiado estrecho para un "
            "fondo es, por construcción, una ventaja con techo."),
        "assumptions": (
            "Que la rotación medida sobre el pasado se mantiene, y que el volumen "
            "medio diario de cada pata no cae cuando uno empieza a operar en ella. "
            "Las dos cosas fallan a la vez justo cuando importa: en un activo "
            "estrecho, el propio flujo mueve el volumen. El coste se calcula POR "
            "PATA y con su propio volumen, no con un promedio del universo, porque "
            "el alfa de una cartera larga-corta por quintiles vive en los activos "
            "pequeños y el peaje también: un volumen agregado subestimaría el coste "
            "a la mitad o menos. Y dentro de cada pata el impacto se evalúa sobre el "
            "nocional POR ACTIVO, porque repartir un millón entre veinte monedas son "
            "veinte órdenes de cincuenta mil y el modelo es cóncavo."),
        "limits": (
            "El techo sale de un MODELO de impacto —raíz cuadrada, calibrado con "
            "volumen y volatilidad— y no de haber mirado la profundidad del libro; "
            "su parámetro `gamma` es libre y no está calibrado contra ejecuciones "
            "propias. En un momento de estrés el coste real es mayor y el techo, por "
            "tanto, más bajo. El alfa de partida es una ESTIMACIÓN con su error, y el "
            "techo hereda esa incertidumbre AL CUADRADO porque Q* = (alfa/K)²: "
            "duplicar el alfa estimada cuadruplica el techo, así que la cifra se lee "
            "como un orden de magnitud y no como una frontera. Se publican DOS "
            "techos, que responden a preguntas distintas —si la orden se puede "
            "llenar en un día, y si todavía gana dinero— y se dice cuál ata, porque "
            "confundirlos lleva a operar un tamaño ejecutable que ya no es rentable. "
            "Una rotación medida de cero no significa que operar sea gratis: "
            "significa que la medición, basada en cambios de pertenencia al quintil, "
            "no capta el coste de establecer la posición ni el de devolver los pesos "
            "a su objetivo, y entonces la salida avisa de que el techo está "
            "sobreestimado. Y si el estudio de factores dijo SIN_ALFA no se devuelve "
            "techo: dimensionar una ventaja que no pasó su contraste produce una "
            "cifra creíble sobre nada."),
    },
    {
        "key": "capacity_alpha",
        "title": "Alfa ajustada por capacidad y techo de patrimonio",
        "what": (
            "El alfa de la estrategia frente a los tres factores de cripto, menos "
            "el impacto de ejecución que pagaría a cada patrimonio según el modelo "
            "de raíz cuadrada: alfa − rotación anual × γ·σ·√(f·A/ADV). El TECHO es "
            "el patrimonio en el que esa resta llega a cero, o aquel en el que cada "
            "orden pasaría del límite de participación sobre el volumen diario, el "
            "que llegue antes. El techo PRUDENTE repite el cálculo con el extremo "
            "inferior del intervalo al 95 % del alfa."),
        "assumptions": (
            "Que la estrategia re-ejecutada sobre el almacén se comporta como la "
            "que se aprobó (mismo motor, mismos costes, el funding si el almacén lo "
            "tiene); que el volumen medio y la volatilidad de los últimos 30 días "
            "describen la liquidez en la que se va a operar; y que cada semana de la "
            "estrategia se empareja con la semana del factor por su etiqueta, no "
            "por su posición."),
        "limits": (
            "Hereda todos los límites del alfa frente a factores: universo de "
            "supervivientes, tamaño aproximado con volumen y un mínimo económico "
            "del 1 % anual. Si el alfa no supera ese contraste NO se publica ningún "
            "techo, porque el techo de un alfa indistinguible de cero es un número "
            "sin significado. El techo depende del CUADRADO del alfa, así que hereda "
            "su incertidumbre amplificada: un alfa con t = 2 puede tener un techo "
            "prudente cuatro veces menor que el central. El coste es un modelo, no "
            "una lectura del libro, y la liquidez de un activo pequeño cambia más "
            "deprisa que la ventana de 30 días. Una estrategia intradía rara vez "
            "tiene 20 semanas de historia en el almacén, y entonces el estudio se "
            "niega en vez de regresar unas pocas semanas."),
    },
)

# La regla que gobierna todo lo anterior, en una frase que se pueda citar.
GOLDEN_RULE = (
    "Ninguna cifra mostrada puede estar dentro de muestra, bruta de costes o sin "
    "deflactar por el número de configuraciones probadas. Si una lo está, se dice "
    "en sus límites en vez de retirarla en silencio."
)

# Lo que esta plataforma NO afirma. Va en la nota porque la ausencia de una
# promesa es tan informativa como la promesa, y porque es lo que separa esto de
# todo el segmento.
DISCLAIMERS: tuple[str, ...] = (
    "No se predice la dirección del precio con ventaja demostrada. La muestra "
    "disponible no alcanza para detectar el tamaño de efecto que existiría en un "
    "mercado líquido, y decirlo es más honesto que enseñar un veredicto.",
    "Todo rendimiento mostrado es simulado salvo el que proviene de órdenes "
    "reales registradas, que va etiquetado como tal.",
    "El número de configuraciones probadas acompaña a toda cifra de estrategia. "
    "Un Sharpe sin ese número no es interpretable.",
)


def note_for(key: str) -> dict | None:
    """La nota de una métrica concreta, o None si no existe."""
    for note in NOTES:
        if note["key"] == key:
            return dict(note)
    return None


def all_notes() -> list[dict]:
    """Todas las notas, en el orden en que se publican."""
    return [dict(note) for note in NOTES]
