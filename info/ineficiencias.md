# Ineficiencias de mercado y capital pequeño

Análisis de la tesis «las instituciones no pueden operar cripto, así que hay más
ineficiencias para el retail». Qué parte es falsa, qué parte es cierta y por qué
motivo distinto del que se suele dar, y qué se hace con ello en esta aplicación.

Fecha: 18-dic-2026. Repositorio: `develop` @ 1.346.1.

---

## 1. La premisa, tal como se cuenta, es falsa

«Los traders institucionales no tienen permitido operar criptomonedas por el
riesgo de la volatilidad.» Eso no describe el mercado de 2026:

- Los **ETF de contado** acumulan del orden de **100.000–120.000 millones de
  dólares** bajo gestión, con un solo emisor cerca del 57–59 % de esa cifra.
- El **CME** lleva años siendo una de las mayores sedes de derivados de bitcoin.
  Su interés abierto arrancó 2026 cerca de **175.000 BTC**.
- El **basis trade** —ETF de contado largo contra futuro de CME corto— es una
  operativa institucional de manual, no una rareza.
- Las mesas que de verdad hacen mercado en los pares grandes son firmas
  institucionales especializadas.

Operar BTC o ETH creyendo que no hay instituciones al otro lado es **la lectura
más cara posible** de este reel. Esos son hoy de los mercados más arbitrados del
mundo, y el `edge_test` de este motor existe precisamente para falsar esa
suposición antes de construir nada encima.

## 2. La tesis corregida: no es prohibición, es CAPACIDAD

La conclusión del reel es correcta; el mecanismo que propone, no. La restricción
institucional real no es «no pueden», es **«no les cabe»**:

| restricción | qué excluye de verdad |
|---|---|
| **Tamaño** | Un fondo de 10.000 M no puede desplegar en un activo con 5 M de volumen diario. No está prohibido: es que la posición no tendría salida. |
| **Custodia y cumplimiento** | Custodios aprobados, nada de DeFi, nada de sedes sin estatus regulatorio, nada que pueda calificarse de valor. Eso excluye toda la cola larga. |
| **Operativa** | Un escritorio 24/7 es caro de dotar. Fines de semana y festivos van con menos gente. |

De ahí sale la única ventaja estructural real del capital pequeño, y es una frase
que ya estaba escrita en `carry_test.py` antes de ver este reel:

> «la ventaja estructural de operar capital pequeño es precisamente poder entrar
> donde un fondo no entra, y un estudio dimensionado a 10 millones respondería a
> otra pregunta.»

**La consecuencia incómoda:** una ventaja que existe *porque* es demasiado pequeña
para una institución es, por construcción, demasiado pequeña para escalar. No es
un defecto del análisis; es la naturaleza del edge. Quien lo explote tiene que
aceptar que su techo es bajo y que crecer lo destruye.

## 3. Lo que dice la literatura, con números

La parte de la tesis que **sí** se sostiene está documentada:

- Ordenando por quintiles de iliquidez, **13 de 14 anomalías rinden más en el
  grupo de baja liquidez**, y nueve de esos resultados son significativos. La
  conclusión de los autores: el *mispricing* es más pronunciado cuando el activo
  pierde liquidez.
- Un modelo de cuatro factores para cripto encuentra efecto **tamaño**, efecto
  **reversión** y una **prima por iliquidez** significativa, y propone añadir
  reversión e iliquidez a los tres factores habituales.
- Un estudio sobre **3.956 monedas (2014–2022)** reproduce las anomalías y
  después les aplica restricciones económicas. Dos hallazgos que cambian la
  decisión: las anomalías de tamaño y volumen **nacen en micro-caps de
  importancia económica desdeñable**, y los alfas de la segunda mitad del periodo
  son entre un **9 % y un 76 % menores** que los de la primera.
- Un estudio de aprendizaje automático concluye que la predictibilidad viene de
  un puñado de características simples —precio, alfa pasado, iliquidez, momento—,
  que el retorno anormal sale de la **pata larga**, y que las estrategias
  «requieren tomar posiciones enormes en cripto pequeñas e ilíquidas».
- **El momento es la excepción**: se puede perseguir incluso en las monedas más
  grandes.
- Y hay un trabajo directamente aplicable a lo que ya tenemos construido:
  **«Retail weekends, institutional weekdays»**, sobre asimetrías de liquidez y
  retorno entre fin de semana y días laborables.

*Cautela sobre las fuentes: varias son resúmenes o abstracts, con periodos
muestrales y definiciones de iliquidez distintas. Sirven para orientar dónde
mirar, no como cifras que citar sin verificar el artículo completo.*

## 4. Catálogo de ineficiencias, y qué hay ya para medirlas

### A · Capacidad e iliquidez — el núcleo

| ineficiencia | en la aplicación | qué falta |
|---|---|---|
| Prima de iliquidez y efecto tamaño | `crypto_factors.py` tiene CSMB (tamaño) | el factor **iliquidez** y el de **reversión** que propone el modelo de cuatro factores |
| Techo de ejecutabilidad | `market_impact.py` ya calcula `max_executable_usd` y `estimate_capacity` | **nada: está hecho y no se usa donde importa** |
| Alfa que sobrevive a su propio coste | `factor_study` mide alfa; `execution_cost` mide impacto | **los dos existen y NO se hablan** (verificado: ninguno se menciona en el otro) |

### B · Estructura temporal — lo más barato de explotar hoy

| ineficiencia | en la aplicación | qué falta |
|---|---|---|
| Fin de semana retail / entre semana institucional | `seasonality.py`, rejilla 7×24 con contraste global y corrección por multiplicidad | **nada: es medirlo**. La rejilla ya separa día de la semana y hora |
| Liquidaciones de financiación (00/08/16 UTC) | `economic_calendar.py` las deriva; `event_study.py` las contrasta | datos reales |
| Vencimientos de opciones (viernes 08:00 UTC) | ídem, con distinción semanal/mensual/trimestral | datos reales |
| Cuándo NO ejecutar | `execution_window.py` + panel | datos reales |

### C · Microestructura

| ineficiencia | en la aplicación | qué falta |
|---|---|---|
| Profundidad y su asimetría | `derivatives_store.py` archiva profundidad con `covered` y `reach_pct` | `fapi.binance.com` en la lista de permitidos |
| Cascadas de liquidación (índice de fragilidad) | — | archivar liquidaciones; el canal es **cota inferior** (§8.3) |
| Base y carry | `carry_test.py` con su nulo de aleatorización de signo | datos reales |
| Interés abierto, ratio long/short, taker buy/sell | declaradas en `MISSING_HISTORY` | archivarlas; **sin histórico no hay feature** |

### D · Información

| ineficiencia | en la aplicación | qué falta |
|---|---|---|
| Eventos macro programados | `economic_calendar` + `event_study` | el FOMC, IPC y PCE **no son derivables por regla** y están declarados ausentes |
| Adelanto-retardo entre activos | `lead_lag.py` | — |
| Fragmentación entre sedes | — | **no existe**: exigiría varios feeds simultáneos |

### E · Lo que parece ineficiencia y no lo es

- **Predicción de dirección en BTC/ETH a corto plazo.** Es el mercado más
  arbitrado del conjunto. `edge_test` existe para decir que no, y la literatura
  coincide: el momento funciona en monedas grandes, la predicción direccional a
  horizonte corto no.
- **Anomalías en micro-caps.** Rinden más, sí, y nacen en monedas «de importancia
  económica desdeñable»: la estrategia pide posiciones que ese mercado no admite.
  Es una ineficiencia real e **inexplotable**, que es la peor clase porque se
  mide bien y no se cobra.
- **Un alfa sin su coste.** Un alfa de 30 puntos básicos es un negocio a 10.000
  USD y una pérdida a 1.000.000 en un activo estrecho, y es exactamente el mismo
  alfa.

## 5. Un apunte de 2026 que abre una puerta concreta

El interés abierto del CME ha caído **más de la mitad desde su pico de diciembre
de 2024**, al nivel más bajo desde noviembre de 2023, y Binance le ha arrebatado
el primer puesto en futuros de bitcoin. Parte de esa caída es de fondos cerrando
el futuro corto que emparejaban con su ETF: **el basis trade perdió rentabilidad**
al cambiar los tipos del Tesoro.

Si el capital de arbitraje institucional se ha retirado de la base, la ineficiencia
de financiación **puede haberse ensanchado**. Es una hipótesis falsable con lo que
ya está construido: `carry_test` mide exactamente eso, con su nulo de
aleatorización de signo y las cuatro comisiones. No es una conclusión — es la
primera cosa que yo miraría cuando haya datos.

## 6. Las tres integraciones, por orden de valor

### 1ª · Alfa ajustada por capacidad *(la que operacionaliza la tesis)*

Unir `crypto_factors.factor_alpha` con `market_impact`: para cada activo o
estrategia, devolver **el alfa neta del coste de ejecución al tamaño real** y el
**techo de capital** por encima del cual deja de haber alfa.

Las dos mitades están construidas, probadas y **no se mencionan la una a la otra**.
Es la integración con mejor relación valor/coste de todo este documento, y es
literalmente la tesis del reel convertida en número: *dónde tengo ventaja
precisamente porque soy pequeño, y a partir de qué tamaño la pierdo.*

La salida que hace falta es una sola curva: alfa neta en función del nocional, con
el punto donde cruza cero.

> **Hecho en la 1.348.** `domain/services/capacity_alpha.py` (forma cerrada del
> techo: `A* = (ADV/f)·(α/(T·γ·σ))²`), caso de uso `capacity_alpha`, endpoint
> `GET /api/strategies/<id>/capacity-alpha/`, comando `manage.py capacity_alpha` y
> sección en el dossier. Al unir las dos mitades salieron dos defectos que las
> tenían separadas sin que se notara: `factor_study --strategy` nunca llegaba a
> medir (buscaba una serie que el gating no guarda) y `factor_alpha` emparejaba
> por posición; y la capacidad de las estrategias intradía se calculaba con el
> volumen de UNA vela como si fuera el diario.

### 2ª · Fin de semana retail / entre semana institucional

La rejilla 7×24 de `seasonality.py` ya separa día de la semana y hora, con
contraste global antes que las casillas y Benjamini-Hochberg entre ellas. Medir
esta asimetría concreta es **ejecutar lo que ya hay** sobre datos reales y
comparar los bloques de fin de semana contra los de entre semana.

Es la ineficiencia más barata de verificar de todo el catálogo, y tiene respaldo
en la literatura.

### 3ª · Los factores que faltan: iliquidez y reversión

El modelo de cuatro factores añade iliquidez y reversión a los tres que ya
implementa `crypto_factors.py`. Añadirlos es trabajo acotado y bien definido, y
convierte el estudio de factores en el instrumento correcto para medir
precisamente la prima que esta tesis afirma.

Con una advertencia que va en la salida: si la prima de iliquidez solo aparece en
el quintil más ilíquido, lo que se ha encontrado es una ineficiencia inexplotable,
y el informe tiene que decirlo en vez de presentarla como un hallazgo.

## 7. Cómo nos beneficiamos, en concreto

No con una estrategia nueva. Con tres números que hoy no existen:

1. **El techo.** A partir de qué nocional cada ventaja desaparece. Convierte «esto
   funciona» en «esto funciona hasta aquí», que es la única forma de operar una
   ventaja de capacidad sin destruirla.
2. **El reparto temporal.** Qué horas y qué días concentran la ineficiencia, para
   ejecutar donde el libro aguanta y evitar donde se estrecha. La mitad de esto ya
   está en la ventana de ejecución.
3. **La fecha de caducidad.** Los alfas cayeron entre un 9 % y un 76 % entre la
   primera y la segunda mitad del periodo estudiado. Cualquier ventaja que se
   encuentre hay que **volver a medirla**, y para eso está el detector de rupturas
   con su umbral calibrado.

El riesgo de esta tesis no es que sea falsa: es que es **lo bastante cierta como
para justificar operar sin medir**. Las anomalías existen, rinden más donde hay
menos liquidez, y se concentran justo donde no se puede desplegar capital. La
diferencia entre aprovecharlas y perder dinero con ellas es exactamente la
contabilidad de capacidad que este documento propone construir.

---

## Fuentes

- [Liquidity in the cryptocurrency market and commonalities across anomalies](https://sciencedirect.com/science/article/pii/S1057521922000679)
- [Cryptocurrency anomalies and economic constraints](https://www.sciencedirect.com/science/article/abs/pii/S1057521924001509)
- [Unravelling cross-sectional patterns in cryptocurrencies: a four-factor asset pricing model](https://www.emerald.com/cafr/article/27/4/493/1271913/Unravelling-cross-sectional-patterns-in)
- [Machine learning and the cross-section of cryptocurrency returns](https://www.sciencedirect.com/science/article/abs/pii/S1057521924001765)
- [Retail weekends, institutional weekdays: Liquidity and return asymmetries in cryptocurrency markets](https://www.sciencedirect.com/science/article/abs/pii/S1062976926001407)
- [2026 Institutional Crypto Outlook](https://www.theblock.co/post/382743/2026-institutional-crypto-outlook)
- [Bitcoin ETFs and Institutional Adoption: How $100B in AUM Changed Market Structure](https://www.spark.money/research/bitcoin-etf-institutional-adoption-analysis)
- [Bitcoin CME Open Interest Falls Over 50% From 2024 Peak](https://www.cryptotimes.io/2026/12/02/bitcoin-cme-open-interest-falls-over-50-from-2024-peak-glassnode/)
