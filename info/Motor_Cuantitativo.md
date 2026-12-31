# Motor cuantitativo — CAPAS 1, 2 y 3

**Capa 1** (G1, G8, G9): control de multiplicidad, registro de experimentos y
honestidad de presentación.
**Capa 2** (G2, G4.1, G5): validación cruzada combinatoria purgada, relleno a la
apertura siguiente, cascada de retests, SPP e incubación.
**Capa 3** (G3, G6, G7): etiquetado triple-barrera con meta-etiquetado, HRP para
la cartera, y detección de régimen con estabilidad temporal.
**Integración** (G3 al sizing, G4 impacto y capacidad, G9d significancia): el
meta-modelo decide el tamaño de la posición, cada finalista reporta cuánto dinero
admite su edge, y ninguna métrica se muestra ya sin su incertidumbre.

---

# G1 — Control de multiplicidad

**Brecha corregida:** los controles anti-sobreajuste del generador (PBO y
Deflated Sharpe) estaban mal alimentados, y el número real de pruebas no
entraba en ninguna fórmula.

---

## El problema

El *False Strategy Theorem* (Bailey & López de Prado) dice que el máximo Sharpe
entre N pruebas crece con N **aunque ninguna estrategia tenga edge**. Por eso un
Sharpe reportado sin decir cuántas configuraciones se probaron no significa
nada: el Deflated Sharpe Ratio existe precisamente para corregir el umbral por
`E[max SR₀]`, que depende de N y de la varianza entre los Sharpe de esas pruebas.

El motor implementaba la matemática correctamente, pero la alimentaba mal.
`_neighborhood_matrix` construía la matriz de PBO/DSR con **8-16 vecinos
«jitter» de la campeona ya elegida** — perturbaciones ±10 % de una única
estrategia. Al ser casi clones entre sí:

```
V[{SRₙ}] → 0   ⟹   E[max SR₀] → 0   ⟹   DSR = Φ(algo grande) ≈ 1
```

El DSR salía ≈1 para casi cualquier finalista, y el PBO medía estabilidad
paramétrica local en lugar de sobreajuste de selección. Mientras tanto,
`evaluations` —el N real, disponible en `evolve`— se registraba en el informe y
no entraba en ningún cálculo.

Hay un test que fija este comportamiento para que no vuelva:
`test_near_identical_trials_make_dsr_meaningless` demuestra que con clones el
DSR aprueba (>0.95) un Sharpe que no lo merece, y
`test_diverse_real_trials_discriminate` que con pruebas reales ya no.

---

## Lo implementado

### 1. Registro de las pruebas reales (`TrialRegistry`)

`generate_strategies.py` guarda ahora la serie de retornos de cada genoma
distinto que la búsqueda evalúa. Dos decisiones importan:

- **Muestreo de reservorio, no top-M.** Quedarse con las mejores subestimaría
  `V[{SRₙ}]`, que es justo el término que eleva el umbral: se reproduciría el
  mismo sesgo optimista con otra forma. El reservorio (algoritmo R) da una
  muestra uniforme de todo lo evaluado con memoria acotada (300 series).
- **El recuento va aparte del reservorio.** La deflación usa el número real de
  pruebas —que puede ser de miles—; el reservorio solo aporta la varianza.

Reevaluar un genoma ya visto no cuenta: el GA cachea por hash y una
reevaluación no es una prueba nueva.

### 2. Deflación por el N real

`deflated_sharpe_ratio(returns, trials, n_trials=None)` acepta ahora un recuento
explícito. Omitirlo conserva el comportamiento anterior, de modo que el Camino A
(las 5 estrategias con Optuna, que ya alimentaba bien sus trials) no cambia.

Los genomas que **nunca llegan a operar** quedan fuera de la varianza: su serie
es constante y no tienen Sharpe. Contarlos como un 0 sería inventarse un dato y
ensancharía la dispersión artificialmente, elevando el umbral y castigando de
más a la campeona. Siguen contando en N — la búsqueda gastó esa evaluación.

### 3. N efectivo por agrupamiento

`effective_number_of_trials` agrupa por correlación (enlace simple, |ρ| ≥ 0.9)
las series de las pruebas. Un GA produce muchos genomas casi idénticos;
contarlos como pruebas independientes deflactaría de más y penalizaría a una
campeona legítima por el mero hecho de que la búsqueda exploró a fondo un
vecindario.

### 4. La curva E[max SR₀] frente a N

`expected_max_sharpe_curve` devuelve la curva en escala logarítmica, la posición
de esta ejecución sobre ella y, si procede, a partir de cuántas pruebas el azar
iguala el Sharpe observado. Se muestra en el generador
(`MultipleTestingCard.tsx`) con un veredicto explícito: *supera al azar* / *no se
distingue del azar*.

### 5. El jitter, renombrado a lo que es

Lo que antes alimentaba al PBO es ahora `parameter_sensitivity`: dispersión del
Sharpe entre vecinos, fracción de vecinos en positivo y degradación del vecino
mediano. Es un test de robustez legítimo —el *randomize parameters* de
StrategyQuant— pero mide estabilidad paramétrica, no sobreajuste de selección.

`gate_spec` declara siempre de dónde salen sus números en
`overfitting.source`: `search_trials` (modo válido) o `parameter_jitter`
(repliegue cuando se usa suelto, con aviso explícito de lo que mide y de que el
DSR resultante es optimista por construcción).

---

## Impacto medido

Ejecución del generador sobre la serie sintética de los tests (reversión a la
media, 1 000 velas, preset pequeño):

| | Antes | Después |
|---|---|---|
| Fuente de PBO/DSR | 6 vecinos jitter | 90 genomas evaluados |
| N que deflacta | 6 | 90 (53 independientes) |
| Umbral `E[max SR₀]` | ≈0 | 0.5046 |
| Sharpe/periodo de la campeona | 0.3072 | 0.3072 |
| **DSR** | **≈1** | **0.0** |

El veredicto es internamente coherente: el **mejor** Sharpe observado entre los
90 trials fue 0.4019, por debajo del 0.5046 que predice el azar con 90 intentos.
En esa serie y con ese presupuesto de búsqueda, lo encontrado no se distingue de
haber buscado mucho — y ahora el motor lo dice.

---

## Decisiones de producto

- **El DSR se reporta, no bloquea.** El gating sigue decidiéndose por los checks
  de siempre (trades, lookahead, eficiencia WF, PBO, Monte Carlo). Convertirlo en
  gate duro con el N real dejaría el libro vacío de golpe; primero conviene ver
  los números sobre activos reales. Cuando se decida, es añadir un umbral a
  `GatingThresholds`.
- **N es el de la ejecución en curso**, no acumulado entre corridas. Es
  reproducible y no cambia de valor al re-ejecutar. Acumular por activo es lo que
  pide el *False Strategy Theorem* en sentido estricto y queda para G8, junto con
  el registro persistente de experimentos.

---

---

# G8 — Registro de experimentos

**Brecha:** el número de configuraciones probadas sobre un activo se perdía al
terminar cada ejecución. Solo sobrevivían las estrategias que salieron bien, lo
que subestima la multiplicidad — el sesgo de selección clásico: si únicamente se
recuerdan las búsquedas que dieron algo, el N que deflacta el Sharpe es siempre
menor que el real.

## Lo implementado

`StrategyExperimentRun`, modelo **append-only**: se registra TODA ejecución del
generador, produjera estrategias o ninguna. `save()` rechaza modificar una fila
ya escrita — un registro de experimentos que se puede reescribir no sirve de
nada, y hay un test que lo comprueba.

**Es a nivel de ejecución, no de genoma**, y es una desviación deliberada del
informe original. Un preset profundo evalúa miles de specs y la reoptimización
nocturna corre sobre muchos activos: una fila por genoma serían millones de
registros al mes. El dato de gobernanza —cuántas configuraciones se han probado
sobre este activo— se conserva **exactamente** sumando `evaluations`, y los
genomas que sobrevivieron ya viven en `StrategyDefinition`.

Cada registro guarda lo necesario para reproducir la búsqueda: semilla, preset,
optimizador, rango de datos y **huella del catálogo de bloques**
(`catalog_version()`). Esa huella se deriva del contenido —bloques disponibles,
rangos de parámetros y operadores—, no de un número que haya que acordarse de
subir a mano. Añadir un indicador o mover el rango de una ventana cambia el
espacio de búsqueda y hace que dos ejecuciones con la misma semilla dejen de ser
comparables; la huella lo delata en lugar de que pase inadvertido.

El acumulado se **reporta, no deflacta**: el DSR sigue usando el N de la corrida
en curso para que el resultado sea reproducible y no cambie de valor al
re-ejecutar. Saber que un activo lleva 40.000 configuraciones probadas es
información de gobernanza, y se muestra como tal en la tarjeta del generador.

El registro va **antes** de persistir finalistas y envuelto en su propio manejo
de error: una búsqueda que no produjo nada es justo la que no debe perderse, y
un fallo al registrar no puede tumbar una generación por lo demás válida.

---

# G9 — Honestidad de presentación

## (a) y (b) — El Camino A corría sin costes

La suite de las 5 estrategias (`run_robust_backtest`) ejecutaba **toda** su
cadena en bruto: `optimize_parameters`, `walk_forward_analysis`,
`permutation_test` y el backtest final. Sus métricas y su veredicto salían de una
simulación donde operar es gratis.

Lo grave no era solo el número final: Optuna **optimizaba** sin costes, así que
elegía parámetros que no habrían ganado de haberse pagado la ejecución — la
rotación alta sale gratis en la búsqueda y sangra en producción.

Ahora `RobustnessConfig` lleva `commission_bps` y `slippage_bps` (10+5 por
defecto, los mismos que el generador) y los propaga a las cuatro funciones. Hay
un test que lo comprueba de la única forma que vale: la misma suite con costes
altos **no puede** rendir igual que sin ellos.

El titular pasa a ser un bloque `headline` explícito con el Sharpe fuera de
muestra, el deflactado, el número de configuraciones probadas y el umbral que
produce el azar. El in-sample sigue disponible, pero etiquetado como lo que es:
la cota superior optimista, porque los parámetros se eligieron sobre esa misma
serie. Se añade `disclaimer` de resultados simulados a la respuesta.

## (c) — «Validada» ahora significa algo

`_persist` marcaba `status="validated"` a todo el ranking sin mirar el holdout.
La etiqueta afirmaba más de lo que el dato sostenía: pasar el gating es superar
controles sobre la **misma zona** en la que se buscó.

`_status_for` exige ahora holdout positivo con operaciones. Una finalista que
pasa el gating pero pierde fuera no es un fracaso — es una **candidata**:
robusta en la búsqueda, aún sin confirmar. Sin operaciones en el holdout tampoco
hay evidencia, así que tampoco valida.

Se aplica igual en la reoptimización nocturna, que usaba su propio
`status="validated"` fijo.

**Solo afecta a lo nuevo.** Las `StrategyDefinition` ya guardadas se quedan como
están: reclasificarlas podría desactivar de golpe estrategias en uso y romper el
establo nocturno, que filtra por `status="validated"`.

### Consecuencia esperada

Menos estrategias llegarán a `validated`. Eso es el objetivo, no un efecto
secundario, pero conviene vigilar el establo nocturno: si el filtro de frescura
deja de encontrar campeonas validadas, generará huecos que intentará rellenar
cada noche. Si eso ocurre, la palanca correcta es revisar el criterio de
holdout, no relajar la etiqueta.

---

---

# G2 — Validación cruzada combinatoria purgada (CPCV)

**Brecha:** el walk-forward recorre **un solo camino** histórico. El pasado
ocurrió en un orden, se mide ese orden, y el resultado es un punto con varianza
enorme: basta con dónde caigan los tramos buenos para cambiar el veredicto.

## Un hallazgo que cambia qué significa «purgar» aquí

El informe pedía *purging* al modo de López de Prado: quitar del
**entrenamiento** las muestras cuyas etiquetas solapan con el test, porque el
modelo se ajusta sobre el train y ese solape es la fuga.

Al leer `walk_forward_oos` aparece que **en este motor no se ajusta nada**. El
spec ya viene fijo del GA («walk-forward del spec FIJO, sin re-optimizar»), y
cada tramo se backtestea aislado empezando en plano. Se verificó que ningún
consumidor reoptimiza: ni `gate_spec`, ni `evaluate_fitness`, ni
`run_spec_robustness`, ni `compare_strategies`.

Consecuencia: **purgar el train no cerraría ninguna fuga**. Solo cambiaría el
Sharpe in-sample y, con él, el ratio de eficiencia y las decisiones de gating
que dependen de él. Sería ceremonia — la apariencia de un rigor que no aporta.

Lo que **sí** es una fuente real de contaminación en esta arquitectura es la
frontera entre bloques: las primeras velas de un bloque tienen los indicadores
a medio calentar y cualquier lectura ahí se calcula sobre una ventana
incompleta. Eso es lo que se implementa:

- **Aislamiento entre bloques** (la purga efectiva): cada bloque se backtestea
  sin prefijo de datos de bloques vecinos, de modo que ninguno ve información
  de otro. Un test lo comprueba: el Sharpe de un bloque no cambia según qué
  bloques lo acompañen.
- **Embargo** (`embargo_pct`, 2 % por defecto): se descartan las primeras velas
  de cada bloque, las del calentamiento y las contiguas al corte.

El resultado lo declara en `purge_note`, para que ninguna superficie presente
esto como algo que no es.

## Lo implementado

- `combinatorial_paths` (dominio, aritmética pura): recibe las series de
  retorno de N bloques y agrega **todas** las combinaciones de k como camino →
  distribución de Sharpe con mediana, percentiles, rango y % de caminos
  positivos. `max_paths` acota la explosión combinatoria.
- `purged_cpcv` (specs): trocea el histórico, aplica el embargo, backtestea
  cada bloque **una sola vez** y delega la combinatoria.

Esa economía —N backtests en lugar de C(N,k)— existe precisamente porque la
estrategia es fija. En el CPCV original hay que reentrenar por combinación, y
por eso es caro. Con N=8 el coste es comparable al del walk-forward actual.

## Impacto medido

Misma serie sintética y mismo preset que en G1, campeona que pasa el gating:

| | Valor |
|---|---|
| Walk-forward (un camino), Sharpe OOS | **6.598** |
| CPCV, mediana sobre 15 caminos | **2.725** |
| CPCV, percentil 5 | 1.187 |
| CPCV, rango | 0.26 … 6.11 |
| Sharpe por bloque | 0.448 · 3.097 · 6.177 · 6.020 · 5.890 · 0.037 |

El walk-forward daba **2,4 veces** la expectativa central real, y la razón se ve
en los bloques: los tramos flojos (0.448 y 0.037) están al principio y al final
del histórico. El walk-forward clásico deja los primeros siempre en el
entrenamiento, así que **nunca los mide como fuera de muestra**. El CPCV sí, y
por eso encuentra el suelo.

## Decisiones

- **CPCV solo en el gating de finalistas.** No toca el fitness ni la eficiencia
  walk-forward, así que la evolución del GA se comporta igual y el cambio es
  acotado y revisable. Llevarlo al fitness redefiniría el objetivo de la
  búsqueda y obligaría a repensar `overfit_gap` y el check `wf_efficiency`, que
  dependen del esquema IS/OOS actual.
- **Se reporta, no bloquea** — mismo criterio que con el DSR. Convertirlo en
  check es añadir `cpcv_p5` a `checks` con su umbral en `GatingThresholds`,
  donde ya están los parámetros (`cpcv_blocks`, `cpcv_k`, `cpcv_embargo_pct`).

---

# G4.1 — Relleno a la apertura siguiente

**Brecha:** el motor decidía con el cierre de la vela `i` y ejecutaba a **ese
mismo cierre**. Eso supone observar el cierre y operar a ese precio con latencia
cero, que no existe.

Es un optimismo que el detector de lookahead **no puede capturar**, y conviene
entender por qué: las señales del compilador sí son causales (cruces `i-1/i`,
canales desplazados con `_shift1`), y el detector verifica justamente eso. La
fuga no estaba en la señal, estaba en el **precio al que se rellenaba**.

## Lo implementado

Una señal de la vela `i` encola una orden que se rellena a la **apertura de la
vela `i+1`**. La apertura se propaga desde el DataFrame (antes `simulate` solo
recibía `close`, `high` y `low`); sin ella, el repliegue usa el cierre de la
vela siguiente — sigue siendo honesto, solo menos preciso.

Dos excepciones, y por qué lo son:

- **Stops y objetivos** se rellenan a su propio precio dentro de la vela que los
  toca. Son órdenes en reposo en el mercado, no decisiones que se toman al ver
  un cierre.
- **La salida por tiempo** (`max_bars`) se rellena a la apertura de la vela en
  que vence: al abrirla ya se sabe que la posición ha cumplido su plazo, sin
  necesidad de ver su cierre. Antes salía al cierre, que daba una vela extra de
  información.

Consecuencia deliberada: **una señal en la última vela no se ejecuta**, porque
no existe la vela siguiente. Un test lo fija.

`fill_next_bar=False` conserva la convención histórica y existe solo para el
test de equivalencia con el motor anterior; no debe usarse para medir
rendimiento.

## Impacto medido

Cinco estrategias semilla sobre la serie sintética, con costes 10+5 bps:

| Estrategia | Cierre `i` (antes) | Apertura `i+1` | Δ |
|---|---|---|---|
| seed_spec[0] | −83.85 % | −83.93 % | −0.08 pp |
| seed_spec[1] | 1423.45 % | 1427.50 % | +4.05 pp |
| seed_spec[2] | 222.69 % | 219.68 % | −3.01 pp |
| seed_spec[3] | 1363.56 % | 1352.01 % | −11.55 pp |
| seed_spec[4] | −91.90 % | −92.03 % | −0.13 pp |

**El efecto es pequeño, y hay que decir por qué.** En cripto el mercado es
continuo 24/7: la apertura de una vela prácticamente coincide con el cierre de
la anterior, así que el desplazamiento apenas mueve el precio de relleno. En un
mercado con sesiones —acciones, futuros— el hueco de apertura es real y el
mismo cambio tendría mucho más recorrido.

Lo que se corrige, por tanto, no es una inflación grande de rentabilidad: es una
**suposición estructural** que no se sostiene (ejecutar sin latencia al precio
que acabas de observar) y que se volvería material en cuanto el motor tocara
otro mercado o marcos temporales más cortos, donde el hueco pesa más.

---

# G5 — Cascada de retests

**Brecha:** StrategyQuant retiene una estrategia solo si sobrevive a una
cascada de perturbaciones. El motor tenía el retest más valioso (matriz
walk-forward) y el Monte Carlo de operaciones, pero le faltaban tres que son
baratos y atacan formas de sobreajuste que ningún walk-forward detecta.

## Las cuatro pruebas

Cada una responde a una pregunta distinta sobre de dónde venía el resultado:

| Prueba | Pregunta |
|---|---|
| **Ruido en los precios** | ¿Dependía de las velas **exactas** que ocurrieron? |
| **Arranque desplazado** | ¿Dependía de dónde se cortó el histórico? |
| **Operaciones omitidas** | ¿Dependía de capturarlas **todas**? |
| **Parámetros perturbados** | ¿Dependía del parámetro exacto? |

- **`noise_test`** perturba el OHLC con ruido proporcional al ATR y reevalúa. El
  pasado es *una* realización de un proceso, no la única que podía haber
  ocurrido: una estrategia con edge tolera que las velas hubieran sido algo
  distintas, y una ajustada a la curva se desploma porque vivía de máximos y
  mínimos concretos. Es el *randomize history* de StrategyQuant, el retest más
  citado. El ruido respeta la coherencia de la vela — tras perturbar se
  recomponen `high` y `low` como envolvente del cuerpo, así que ninguna queda
  con máximo por debajo del cierre.
- **`starting_bar_test`** recorta el arranque en distintos desplazamientos. Una
  estrategia sólida rinde parecido empiece donde empiece.
- **`skip_trades_test`** descarta al azar un porcentaje de las operaciones. En
  real se fallan ejecuciones: hay desconexiones, órdenes rechazadas y momentos
  en que no se estaba mirando. Si el beneficio se concentra en unos pocos
  aciertos, la distribución se hunde. Un test lo demuestra con el caso puro: un
  único ganador dominante entre cuarenta pérdidas: el backtest completo gana,
  pero el percentil 5 pierde.
- **`parameter_sensitivity`** ya existía desde G1 — es el jitter que antes
  alimentaba mal al PBO, reutilizado aquí para lo que sí mide.

## Dos decisiones de criterio

**Una prueba que no pudo ejecutarse NO cuenta como fallo.** Si la serie es corta
o hay muy pocas operaciones, la prueba no llega a correr; condenar por ello
sería confundir ausencia de evidencia con evidencia de fragilidad. La tarjeta lo
muestra como «sin datos» en gris, nunca en verde — pintarlo de aprobado sería
justo el adorno que este panel existe para evitar.

**Se aplica al ranking, no a cada intento del gating.** Son unos 15 backtests
extra por estrategia y solo tiene sentido gastarlos en las que ya han pasado
todo lo demás. Se reporta y no recorta el cupo; convertirlo en filtro es usar el
booleano `survived`.

---

## SPP — System Parameter Permutation

Un optimizador devuelve el mejor resultado de entre los que probó, y ese máximo
está contaminado por la suerte de la muestra. La **mediana sobre todo el espacio
de parámetros** no lo está: nadie la eligió por buena. La brecha entre ambos
(`optimism_gap`) mide directamente cuánto del resultado venía de haber acertado
la configuración en lugar del edge.

Rejilla uniforme acotada por `max_combos`, con submuestreo regular para que
truncar no deje el análisis en una esquina del espacio. Se aplica al Camino A,
donde hay un espacio de parámetros declarado; para specs componibles el
equivalente práctico es `parameter_sensitivity`, que ya da la mediana de vecinos.

## Incubación antes del capital real

Un backtest, por bien validado que esté, mide el pasado. La única evidencia que
el sobreajuste **no puede falsear** es la que llega después de fijar la
estrategia, sobre datos que no existían cuando se tomó la decisión.

`POST /api/strategies/paper/<id>/live/` exige ahora haber superado la
incubación: un mínimo de días en simulado, operaciones suficientes y sin
degradación. Se responde **409** con el detalle de lo que falta — un «no» sin
explicación empuja a buscar cómo saltárselo, mientras que «te faltan 6 días y 2
operaciones» lo convierte en un plazo.

Desactivar nunca se bloquea: cortar la exposición siempre está permitido.

Es también la frontera de cumplimiento: poner capital real detrás de una
estrategia sin evidencia prospectiva es exactamente lo que un supervisor
señalaría.

---

# CAPA 3 — Método avanzado y cartera

# G3 — Etiquetado triple-barrera y meta-etiquetado

**Brecha:** la «etiqueta» implícita era la regla de salida del spec. Una regla
fija responde a la pregunta equivocada: lo que hay que saber de una entrada no
es cuándo se cumple otra condición técnica, sino **qué pasó primero** —
objetivo, stop, u horizonte agotado.

`domain/services/labeling.py` implementa:

- **Triple-barrera** con barreras escaladas por la volatilidad **estimada hasta
  t₀**, nunca la posterior: un objetivo del 3 % significa cosas distintas en un
  mercado tranquilo y en uno convulso, y usar la volatilidad realizada después
  sería mirar el futuro. Un test lo fija comprobando que un salto en la vela `i`
  no aparece en la σ de la vela `i`.
- Convención conservadora **también aquí**: si en una vela se tocan las dos
  barreras, gana el stop. No se puede saber cuál llegó antes dentro de la vela,
  y suponer lo favorable es el sesgo que hace que un backtest prometa lo que la
  ejecución no da.
- **Meta-etiquetado**: el primario decide la dirección, el meta-modelo aprende
  *cuándo el primario acierta*. Es un problema mucho más fácil que predecir el
  mercado, y su probabilidad sirve directamente de tamaño.
- **Pesos por unicidad media**: dos operaciones sobre las mismas velas comparten
  los mismos retornos y no son dos observaciones independientes. Ponderar por
  unicidad corrige el no-IID.
- **`bet_size`**: por debajo del suelo de convicción el tamaño es cero — no
  operar es una decisión, y la más rentable sin ventaja. Por encima escala
  linealmente y se acota; Kelly completo apuesta demasiado cuando la
  probabilidad está mal estimada, que es siempre.

# G6 — Hierarchical Risk Parity

**Brecha:** `decorrelate_finalists` filtraba clones pero no asignaba pesos. La
cartera era equiponderada, lo que da el mismo capital a una estrategia tranquila
que a otra que triplica su volatilidad, y trata tres clones del mismo edge como
tres apuestas distintas.

Markowitz no es la alternativa: **invierte la matriz de covarianzas**, y con
activos correlacionados esa matriz está mal condicionada, de modo que al
invertirla los errores de estimación se amplifican en vez de atenuarse. El
resultado son carteras concentradas que brillan dentro de muestra y se
desmoronan fuera.

HRP no invierte nada: clustering jerárquico sobre `d = √(0.5(1−ρ))`,
cuasi-diagonalización y bisección recursiva por varianza inversa. Se implementa
con enlace simple propio en lugar de arrastrar `scipy.cluster.hierarchy`, que
para cien líneas no aporta.

Los pesos se **redondean preservando la suma**: son instrucciones de asignación,
no estadísticos, y unos pesos que suman 1.0001 son un error. El panel de cartera
muestra la volatilidad HRP frente a la equiponderada y las «estrategias
efectivas» (1/HHI): cuántas aporta realmente el libro.

# G7 — Régimen y estabilidad temporal

**Brecha:** el filtro ADX estático no dice en qué régimen vive el edge, y nada
comprobaba si el beneficio estaba repartido o concentrado.

- **`detect_regimes`** clasifica cada vela en calma / normal / turbulento por
  volatilidad realizada, con umbrales relativos al propio activo —«turbulento»
  significa turbulento *para este activo*— e **histéresis**, sin la cual una
  serie que roza la frontera parpadea de etiqueta y el régimen deja de
  significar nada. `current_regime` es la versión operativa, que estima con
  datos hasta la vela.

  **Es un clasificador por cuantiles, no un HMM, y es deliberado.** Un HMM de
  dos o tres estados sobre una sola serie de retornos añade un ajuste por máxima
  verosimilitud —más parámetros que estimar, más superficie de sobreajuste—
  para producir una clasificación que en la práctica sigue de cerca a los
  cuantiles de volatilidad. En un motor cuyo problema documentado es el
  sobreajuste, añadir parámetros para llegar al mismo sitio no es una mejora.

- **`temporal_stability`** parte la serie en periodos y mide qué fracción del
  beneficio aporta el mejor. Una estrategia cuyo beneficio entero sale de un
  décimo del histórico no tiene edge: tuvo una racha. Ningún walk-forward que
  promedie tramos lo delata, porque el promedio es justo lo que lo esconde. Es
  la **quinta prueba** de la cascada de retests.

- **`performance_by_regime`** reparte el rendimiento por régimen. No condena a
  nadie: un edge que solo vive en mercados turbulentos sigue siendo un edge, y
  saberlo lo convierte en una decisión de cartera en lugar de una sorpresa.

---

---

# G3 (integración) — El meta-modelo llega al tamaño

La capa 3 dejó el etiquetado y el meta-etiquetado en el dominio, pero sin
conectar: el `bet_size` existía y nadie lo llamaba. Esto lo cierra.

`domain/services/meta_model.py` entrena el meta-modelo sobre las etiquetas
triple-barrera y produce la probabilidad de que el primario acierte; el motor de
ejecución gana un modo de sizing **`conviction`**, donde la fracción del equity
la decide esa probabilidad vela a vela.

## Por qué esto no es «otro modelo de predicción»

Predecir la dirección del mercado es difícil y los clasificadores fracasan
haciéndolo. Predecir si **una señal concreta** va a funcionar es un problema
mucho más acotado: el primario ya ha filtrado el universo a un puñado de
situaciones con estructura común, y sobre ese subconjunto hay regularidades
aprendibles.

Y la separación trae una garantía que conviene explicitar: el meta-modelo **solo
puede reducir** la exposición, nunca invertir la señal. Un error suyo cuesta
operar de menos, no operar al revés — un modo de fallo mucho más benigno que el
de un clasificador direccional.

## Rigor del entrenamiento

- **Partición temporal, jamás aleatoria.** Un `train_test_split` mezclado
  entrena con el futuro y da precisiones espectaculares que no existen. Hay un
  test que fija que el tramo de evaluación es siempre el final.
- **Purga del solape** entre train y test. Aquí **sí** aplica el purging del
  libro —a diferencia del walk-forward del motor, donde el spec viene fijo—
  porque aquí sí se está ajustando un modelo.
- **Pesos por unicidad**: las etiquetas triple-barrera se solapan y no son
  observaciones independientes.
- **Se declara inútil cuando lo es.** Si el meta-modelo no supera al primario
  por un margen mínimo, devuelve `usable: False`, y el sizing degrada a tamaño
  pleno. Operar todas las señales es preferible a filtrar con ruido, y devolver
  un número que aparenta convicción sería peor que no devolver nada.

En el motor, convicción cero **no abre posición**: no operar es una decisión, no
un caso degenerado. Una vela sin convicción asignada degrada a la fracción por
defecto en lugar de anular la operación.

---

# G4 (resto) — Impacto de mercado y capacidad

**Brecha:** todo backtest supone que las órdenes se ejecutan al precio
observado. Eso es cierto mientras la orden sea pequeña frente al mercado, y deja
de serlo exactamente cuando la estrategia empieza a gestionar dinero de verdad.
Una estrategia con Sharpe 3 sobre 10 000 € puede tener Sharpe 0 sobre 10
millones sin que nada haya cambiado salvo el tamaño.

`domain/services/market_impact.py` implementa el modelo de **raíz cuadrada**
(Almgren, Kyle, Torre):

```
impacto (bps) = γ · σ · √(Q / ADV)
```

La raíz importa en las dos direcciones: doblar el tamaño no dobla el coste, pero
el coste **nunca deja de crecer** — no existe un tamaño «gratis» a partir del
cual la ejecución sea neutra. Un test lo fija comprobando que cuadruplicar el
tamaño duplica exactamente el impacto.

`estimate_capacity` recorre niveles de patrimonio y devuelve el mayor que
conserva al menos la mitad del Sharpe original con una participación por debajo
del límite. Esa cifra —la **capacidad**— es una propiedad tan real de la
estrategia como su Sharpe, y la que ningún backtest retail reporta. Se expone en
el gating de cada finalista.

Dos decisiones:

- **`gamma` es explícito y configurable, no calibrado.** Calibrarlo sobre el
  mismo histórico con el que se valida la estrategia añadiría un grado de
  libertad más al problema que todo este motor intenta contener.
- **Sin volumen o volatilidad, la capacidad es `None`** con su explicación. Un
  número inventado sería peor que la ausencia de número.

---

---

# G9 (d) — Significancia junto a cada métrica

**Brecha:** «Sharpe 1.8» no es una afirmación completa. Un Sharpe de 1.8 medido
sobre 60 velas es compatible con que el Sharpe verdadero sea 0; sobre 3 000 no
lo es. Reportar solo la magnitud invita a leer como sólido lo que es ruido — el
mismo error de fondo que corregía el Deflated Sharpe, pero a nivel de cada
métrica en lugar de la selección.

`domain/services/significance.py` implementa:

- **Error estándar del Sharpe (Lo, 2002)**, corregido por asimetría y curtosis.
  Los dos términos importan y explican por qué los retornos financieros engañan:
  la **asimetría negativa** —ganancias pequeñas y pérdidas grandes, el perfil de
  vender volatilidad— *aumenta* el error, igual que las **colas gordas**, que en
  cripto son la norma. Asumir normalidad subestima la incertidumbre justo en las
  estrategias que más lo necesitan; hay un test que lo fija comparando una serie
  simétrica con otra de igual Sharpe y cola izquierda pesada.
- **Intervalo de confianza** del Sharpe anualizado, con el dato accionable:
  `excludes_zero`. Si el intervalo incluye el cero, la magnitud no permite
  descartar que no haya edge en absoluto.
- **Probabilistic Sharpe Ratio**: probabilidad de que el Sharpe verdadero supere
  un umbral. Es la misma familia que el DSR — el DSR es un PSR cuyo umbral se ha
  elevado para absorber el nº de pruebas. Este mide la incertidumbre de **una
  serie**; aquel, la del **proceso de selección**.
- **`min_track_record_length`**: cuántas observaciones harían falta para afirmar
  el edge con 95 %. Convierte «¿es fiable?» en «¿cuánto histórico falta?», que
  es accionable en vez de un veredicto seco.

Se expone en el gating de cada finalista y en el titular del Camino A. Una serie
constante —una estrategia que no opera— devuelve `None`, no un cero: sobre algo
que no varía no hay magnitud ni incertidumbre que reportar, y un cero sugeriría
una certeza que no existe.

En el generador, `CapacityCard` muestra capacidad y significancia juntas, porque
las dos matizan el mismo titular.

---

# G3 (cierre) — El sizing por convicción entra en el generador

El modo `conviction` existía en el motor y estaba probado, pero ningún preset lo
usaba. Un modo de sizing que nadie invoca no es una capacidad: es código
correcto y muerto. `meta_sizing.py` lo conecta con specs reales.

El spec compilado decide **dónde** entrar. Sobre esas mismas señales se etiqueta
con la triple barrera, se entrena el meta-modelo y su probabilidad se traduce en
fracción de capital. Por debajo del suelo de convicción el tamaño es cero: la
señal se deja pasar, porque no operar es una decisión.

## Tres decisiones de rigor

**El mapa de convicción se indexa por la vela de RELLENO, no por la de la
señal.** El motor ejecuta en la apertura de `s+1` y es ahí donde consulta el
tamaño; las features, en cambio, se leen en `s`. Indexar ambas cosas igual sería
decidir el tamaño con el cierre de la vela en cuya apertura se opera — una fuga
que el detector de lookahead **no** captura, porque las señales sí son causales.

**Los eventos son todas las velas con señal, no solo los trades ejecutados.**
Restringirse a lo que el backtest pudo tomar (estaba plano) encoge la muestra y
la sesga hacia los tramos de baja densidad de señal. Que las etiquetas se
solapen no es problema: para eso están los pesos por unicidad.

**La medición es fuera de muestra.** El overlay se evalúa en el tramo que el
meta-modelo no vio al entrenar, comparando el mismo spec con y sin convicción.
Entrenar y medir sobre todo el histórico daría siempre mejora, y sería falsa.

## Impacto medido

Sobre una serie con dos regímenes alternos —donde genuinamente hay algo que
aprender— y costes de 15 bps por lado:

| | Tamaño plano | Por convicción |
|---|---|---|
| Sharpe (fuera de muestra) | 0.05 | **1.47** |
| Retorno | −12.7 % | +4.3 % |
| Caída máxima | 55.9 % | **0.9 %** |
| Exposición | 41.6 % | 13.0 % |

Opera 40 de 296 señales con un tamaño medio del 4 % del capital. Sobre ruido
puro **no encuentra edge, y no debe**: en ese caso devuelve `applied: false` con
el motivo, y `MetaSizingCard` lo muestra tal cual. Filtrar con ruido es peor que
no filtrar.

El modo de fallo es deliberadamente benigno: el meta-modelo solo puede encoger
la apuesta, nunca invertir la señal ni apalancarla. Equivocarse cuesta operar de
menos.

---

# G3 (cierre) — La triple barrera como política de salida

`labeling.py` sabía etiquetar con triple barrera; el motor no sabía operarla. Se
añade `atr_target_mult` —objetivo en múltiplos del ATR de la barra de entrada—
simétrico al `atr_stop_mult` que ya existía. Con `max_bars`, los tres lados
quedan expresados en el vocabulario del motor:

```
risk = {atr_stop_mult: 1.5, atr_target_mult: 3.0, max_bars: 20}
```

**Por qué así y no como un motor de salidas aparte.** De esta forma hereda la
gestión intrabar, la convención conservadora de stop-primero y el desglose por
motivo de salida — y, sobre todo, el GA puede evolucionarla como cualquier otro
bloque, porque validación y jitter son genéricos sobre `RISK_RANGES`.

Entre objetivo fijo y objetivo por ATR manda el **más cercano**, simétrico al
criterio del stop (allí manda el más alto): en ambos casos gana la barrera que
el precio toca antes, que es la que de verdad cierra la operación.

El generador produce barreras asimétricas al alza (objetivo entre 1.2× y 2.5×
el stop): 2σ arriba y 1σ abajo es lo que hace rentable una tasa de acierto por
debajo del 50 %.

**No cambia la semántica de nada guardado**: un spec sin el campo se comporta
exactamente igual que antes.

---

# G4 (cierre) — Funding de perpetuos y universo point-in-time

Los dos errores que quedaban comparten la propiedad que los hace peligrosos:
**van siempre en la misma dirección**, hacia arriba.

## Funding

Un backtest de perpetuos sin funding no mide la estrategia: mide una versión de
ella que nadie puede operar. Y el error no es constante — crece con el tiempo
que la posición permanece abierta, que es justo lo que distingue una estrategia
de tendencia de una de scalping.

Se guarda el **histórico completo**, no una media, por dos razones:

- El funding es fuertemente autocorrelacionado: se agrupa en rachas largas del
  mismo signo. Aplicar su media anula justo lo que lo hace peligroso.
- Su signo se correlaciona con el sentimiento: es más caro estar largo
  precisamente cuando todo el mundo quiere estarlo. Promediar borra esa
  coincidencia, que es la que más daña a las estrategias de momento.

El coste viaja como **columna del DataFrame**, no como parámetro, para que
acompañe siempre a los datos a los que pertenece: así ningún tramo puede
backtestearse sin él por descuido. Sin histórico **no se añade la columna** en
lugar de rellenarla con ceros — una columna de ceros afirma que el funding fue
nulo, y lo que ocurre es que no se sabe.

Se reporta aparte de la comisión (`funding_drag_pct` vs `cost_drag_pct`): uno
escala con el nº de operaciones y el otro con el tiempo en mercado, y sumarlos
impide saber cuál está matando la estrategia.

## Universo point-in-time

Cualquier estudio «sobre el universo» se construye por defecto con la lista de
activos de hoy, que contiene únicamente a los que sobrevivieron. El sesgo no es
pequeño ni acotado: la mortalidad en cripto es alta, la supervivencia está
correlacionada con el rendimiento —la variable que se mide— y las muertes se
concentran en los tramos bajistas, donde una estrategia tiene que demostrar que
aguanta. El efecto crece hacia atrás: cuanto más largo el histórico, más
cadáveres faltan.

`universe.py` reconstruye los constituyentes de cualquier fecha y cuantifica el
sesgo. Dos cifras, no una:

- **`missing_pct`** — cuántos de los que cotizaban entonces han desaparecido. Son
  los que un estudio ingenuo omite, y son sistemáticamente los peores.
- **`phantom_pct`** — el problema inverso y menos comentado: activos que hoy
  existen pero entonces no cotizaban, y que un universo estático mete en una
  época a la que no pertenecen.

`coverage` declara el universo **NO fiable** cuando las fechas no están, en vez
de presentar como corrección lo que sería la lista de supervivientes con otro
nombre. Aparece en el informe de salud del histórico porque es un problema **de
datos**: ninguna corrección estadística arregla un histórico al que le faltan
los muertos.

`SyncAssetLifecycleUseCase` puebla el dato desde el catálogo del exchange y
admite lo que no sabe: la fecha de baja es la de **detección**, no la real.
Llega tarde, nunca pronto, así que el sesgo residual va en contra de la
estrategia y no a su favor.

---

# Ampliación del vocabulario — acción del precio

Hasta aquí, todo lo hecho mejoraba **cómo se valida** una estrategia. Esto
cambia **qué estrategias puede encontrar**.

## El problema

El catálogo describía el mercado únicamente con **niveles**: un RSI vale 32, una
media vale 104, el ADX supera 25. Las cuatro condiciones existentes —umbral,
cruce, estado y pendiente— son todas comparaciones entre números.

Hay una familia entera de información que ese vocabulario **no puede
expresar**, porque no es un nivel sino un **suceso con estructura**:

- que una vela se trague el cuerpo de la anterior,
- que el precio perfore un mínimo y vuelva dentro en la misma vela,
- que quede un hueco sin negociar entre dos velas no adyacentes,
- que un rango estrecho sea barrido por un lado y resuelto por el otro.

Ninguna combinación de osciladores reproduce eso. No es que al generador le
costara encontrarlas: es que **no estaban en su idioma**, y por tanto eran
inalcanzables por mucho cómputo que se le echara.

## Lo implementado

`price_patterns.py` — 20 detectores, cada uno un array booleano por vela:

| Familia | Patrones |
|---|---|
| Velas japonesas | envolvente alcista/bajista, martillo, estrella fugaz, doji, vela interior, vela envolvente |
| Estructura | FVG alcista/bajista, bloque de órdenes alcista/bajista |
| Liquidez | barrida bajo mínimos, barrida sobre máximos, CRT |
| Secuencia | Power of Three / AMD alcista y bajista |
| Sesión | ruptura del rango de apertura (ORB) arriba y abajo |
| Fibonacci | zona de descuento y zona de premium |

Y un quinto tipo de condición en la gramática:

```json
{"type": "pattern", "pattern": "SWEEP_LOW", "params": {"window": 20}, "lookback": 4}
```

El GA los sortea (20 % de las condiciones nuevas), los muta —incluida una
mutación dirigida que cambia *qué* patrón se busca conservando el resto del
genoma—, los valida, los describe en español y los incluye en la huella del
catálogo.

## Cuatro decisiones que sostienen esto

**Causalidad estricta, comprobada patrón a patrón.** Es fácil escribir un
detector que use la vela siguiente para «confirmar» —así se explican en casi
toda la literatura— y el backtest resultante es ficción. El test parametrizado
trunca la serie sobre los 20 y exige que el pasado no cambie. Donde un patrón
necesita confirmación, la señal se emite **en la vela que la aporta**: el FVG se
marca en la tercera vela, no en la del medio; el bloque de órdenes en la vuelta,
no en el bloque.

**Umbrales proporcionales, nunca fijos.** Qué es un cuerpo «pequeño» o una mecha
«larga» se mide contra el rango de la propia vela. Un 0,1 % significa cosas
distintas en BTC y en una altcoin, y distintas en 2021 y en 2024.

**Ventana de vigencia (`lookback`).** Sin ella, la Y de dos sucesos puntuales es
casi siempre falsa: no coinciden en la misma vela. El generador habría
descartado la familia entera **por estéril en vez de por mala**, que es un fallo
distinto y peor. Con la ventana puede expresar secuencias reales — «hubo barrida
y ahora envolvente».

**Ninguna afirmación sobre por qué funcionarían.** Los conceptos vienen del
price action moderno, pero se implementan por su definición mecánica, que es
objetiva y comprobable. Pasan por el mismo gating que todo lo demás y no reciben
ninguna cuota que los proteja. Si no tienen edge, mueren igual que un RSI mal
puesto.

## Coste, medido

Tres detectores nacieron 40× más lentos que el resto (Power of Three 37 ms,
Fibonacci 17 ms, barridas 8,5 ms) por usar bucles de Python. Dentro del GA
—miles de genomas × varios tramos walk-forward— eso son horas. Reescritos con
ventanas móviles vectorizadas: **PO3 de 37 a 2,1 ms, Fibonacci de 17 a 1,0 ms,
barridas de 8,5 a 0,3 ms**. Una generación completa con el preset rápido pasó de
24,0 s a 23,4 s: la ampliación **no cuesta tiempo medible**.

Un bloque que el generador no puede permitirse evaluar es un bloque que no
existe, así que esto no era una optimización opcional.

## Verificación en caliente

Sobre una serie sintética, 4 de las 6 mejores candidatas incorporaron patrones
por su cuenta:

```
ENTRAR si PRICE cruza arriba DONCH_UPPER(23) Y hay toma del rango de la vela
previa (CRT) en las últimas 7 velas; SALIR si PRICE cruza abajo DONCH_LOWER(10)

ENTRAR si hay estrella fugaz (rechazo por arriba) O CCI(26) > -70.97
(solo si ADX≥18.9); SALIR si PRICE cruza abajo DONCH_LOWER(10)
```

---

# Ampliación de la gramática — negación y confirmación parcial

Los patrones añadieron **vocabulario**. Esto añade **sintaxis**: dos formas de
combinar que multiplican por 32 lo que el generador puede expresar con las
mismas piezas.

## Negación

La ausencia de un estado es información tan legítima como su presencia. «El
precio **no** está en zona de premium», «**no** ha habido barrida en 5 velas» —
inexpresable hasta ahora salvo que existiera por casualidad un indicador espejo,
y para la mayoría de las condiciones no existe.

Con `"negate": true`, cada condición de estado cuenta por dos.

**Qué NO se puede negar, y por qué.** Un `cross` es un suceso puntual: el
complemento de «hubo un cruce en esta vela» es cierto el 99 % del tiempo. Sería
una condición siempre verdadera disfrazada, y dentro de un Y reduciría **en
silencio** un bloque de tres condiciones a uno de dos — un fallo que no se ve
por ningún lado. Los patrones son sucesos también, así que solo se negan con
ventana ≥ 3, donde «no ha habido barrida en N velas» pasa a describir un régimen
tranquilo en vez del complemento trivial de un instante.

## Confirmación parcial: `k de n`

«Al menos 2 de estas 3» no se puede escribir encadenando Y y O sin anidar. Era
una familia entera **inalcanzable**, no difícil de alcanzar — y es una de las
formas más habituales de construir sistemas reales, donde se exige que varias
señales independientes coincidan sin exigirlas todas.

`K_OF_N` generaliza las otras dos: con k=n es AND, con k=1 es OR. Solo se admite
con 3+ condiciones y con k estrictamente entre 1 y n; en los extremos sería otra
forma de escribir lo mismo, y **varios specs distintos para la misma estrategia
rompen el hash**, que es de lo que depende el control de diversidad del GA.

## Cuánto crece el espacio, contado

Contando **formas** de condición (sin los parámetros continuos, idénticos antes
y después):

| | Formas de condición | Bloques legales | Specs |
|---|---|---|---|
| Antes de todo | 1 312 | 7,6 × 10⁸ | 5,7 × 10¹⁷ |
| + patrones | 1 472 | 1,1 × 10⁹ | 1,1 × 10¹⁸ |
| + negación y `k de n` | **2 292** | **6,0 × 10⁹** | **3,6 × 10¹⁹** |

**×64 el espacio total**: ×2 de los patrones y **×32 de la sintaxis**. La
sintaxis rinde más que el vocabulario porque multiplica sobre *todas* las piezas
existentes, no solo sobre las nuevas.

## El embudo, medido

Antes de tocar el rendimiento conviene saber **dónde se pierden** las
estrategias. Ejecución instrumentada del preset equilibrado sobre 1 500 velas:

```
24  candidatas pasan por el gating   (2 rondas × 12 intentos)
 5  superan TODOS los controles      ← holdout, CPCV y retests ya pagados
 3  descartadas por correlación
 2  llegan al informe
```

`top_k` es 5 y no era el cuello de botella. **El filtro de correlación tiraba el
60 % de lo validado.**

El libro decorrelacionado es lo correcto para el *ranking*: cinco formas del
mismo edge no diversifican nada. Pero correlacionar con otra no invalida una
estrategia — significa que explotan la misma fuente de retorno. Y entre dos
estrategias del mismo edge, cuál se prefiere depende de la caída máxima, del
número de operaciones o de la rotación: **es una decisión del usuario, no un
descarte que el motor deba hacer en silencio**.

Ahora las correlacionadas viajan como `variants` de la cabeza de libro, **con
sus métricas completas**: si el usuario prefiere una, ya está validada y no hay
que recalcular nada. El resumen añade `strategies_found` (ranking + variantes),
porque `passed_gating` contaba solo el libro y subestimaba lo encontrado.

En la ejecución medida, eso pasa de **2 estrategias entregadas a 5**.

## Qué NO basta con esto

Un espacio 64 veces mayor no da 64 veces más estrategias por sí solo: el GA
recorre una fracción minúscula en cualquier caso. Lo que cambia es **qué es
alcanzable**, no cuánto se alcanza por ejecución. Ambas cosas hacen falta, y la
segunda es cuestión de presupuesto de cómputo y de los topes del embudo
(`max_gating_attempts`, `top_k`), no de gramática.

Los operadores de mutación acompañan a la sintaxis (`_mutate_negate`,
`_mutate_k`, y `_mutate_flip_combine` recorriendo AND ↔ OR ↔ `k de n`): sin
ellos, ambas formas solo podrían llegar del sorteo inicial y nunca desaparecer,
con lo que media ampliación quedaría accesible únicamente por azar.

---

# La muestra — por qué el generador no encontraba casi nada

Todo lo anterior mejora **cómo se valida** y **qué se puede expresar**. Esto
corrige algo más elemental: durante todo ese tiempo, el motor estaba juzgando
con datos insuficientes y presentando el resultado como si fuera un veredicto
sobre el mercado.

## La causa: una constante

El generador pedía **730 velas para todos los marcos**. Ese número se eligió
cuando solo existían gráficos diarios (730 = 2 años). El mismo número en otros
marcos es otra cosa completamente:

| Marco | 730 velas son… | Cada tramo walk-forward |
|---|---|---|
| 1d | 730 días | 116 días |
| 4h | 122 días | 19 días |
| **1h** | **30 días** | **4,8 días** |

Sobre 1 h, el motor evaluaba 1477 configuraciones contra **un mes de datos**,
partido en cinco tramos de cinco días. Una estrategia que opera dos veces por
semana deja **una operación por tramo**.

## Por qué eso invalida todo lo que viene después

No es que el gating fuera demasiado estricto. Es que **no había nada que medir**:

- El **Sharpe de un tramo con dos operaciones** no es una medida ruidosa: no es
  una medida. Su error estándar supera varias veces a su magnitud.
- El **Monte Carlo** remuestrea la secuencia de operaciones. Con 14 trades, su
  percentil 5 no distingue una estrategia mala de una con mala suerte — y
  `mc_p5_positive` era exactamente el check que rechazaba el 100 % de las
  candidatas.
- El **control de multiplicidad** decía «el azar produce 0,160 con 1477 pruebas
  y tu campeona da 0,065». Correcto, y con 30 días de datos, inevitable.

## La atribución falsa

La pantalla decía: *«Ninguna estrategia superó el gating… es el resultado
esperado cuando el mercado/marco no ofrece un edge robusto»*.

Con 30 días de datos **eso es falso**. No se descubrió nada sobre el mercado; se
descubrió que faltaban datos. Informar mal es peor que no informar: lleva a
descartar un activo por una conclusión que el motor no estaba en condiciones de
sacar.

`generation_power` separa las dos causas y habla en **operaciones**, que es la
unidad que decide si un Sharpe significa algo. Sobre el caso real:

> Este veredicto **NO es concluyente sobre el mercado**. El histórico cubre solo
> 30 días; cada tramo contiene ~2,8 operaciones: el Sharpe de un tramo así no es
> una medida ruidosa, es que no es una medida; 14 operaciones en total: con menos
> de 30, el percentil 5 del Monte Carlo no distingue una estrategia mala de una
> con mala suerte.

---

# Búsqueda en dos fases — años de datos sin años de cómputo

Arreglar el número de velas chocaba de frente con el coste. El del GA es
**lineal en velas**, medido:

| Velas | Evolución exhaustiva (1477 genomas) |
|---|---|
| 584 | 3,9 min |
| 1 500 | 8,7 min |
| 4 000 | 20,1 min |
| 8 000 | 37,2 min |

Tres años de gráficos horarios (26 000 velas) llevarían la búsqueda a más de dos
horas. Y sin tres años, lo que se encuentre está ajustado a un solo régimen.
Ambas cosas no pueden ser ciertas a la vez… salvo separando dos preguntas que se
respondían con el mismo cálculo.

## La observación

El fitness del GA solo tiene que **ORDENAR** genomas entre sí. No necesita ser
una estimación insesgada del rendimiento — de eso se encarga el gating, que sí
corre sobre el histórico completo. Y para ordenar bien basta una muestra
representativa.

## Por qué no vale cualquier submuestra

- **Un tramo contiguo** haría que el GA optimizara para un solo régimen: el
  mismo sesgo que se quiere evitar, ahora deliberado.
- **Velas sueltas al azar** destruyen la serie temporal. Los indicadores tienen
  memoria y las operaciones duran varias velas.

La forma correcta es **muestreo por bloques**: tramos contiguos repartidos por
todo el histórico. Dentro de cada bloque la serie es real; entre bloques hay
saltos, y por eso **jamás se concatenan los precios** —eso inventaría el
movimiento más grande de la serie en cada costura— sino los **retornos** de
backtestear cada bloque por separado.

## Tres reglas que sostienen la validez

1. **Calentamiento por bloque**, que no puntúa. Sin él, el arranque de cada
   bloque mediría cómo se ceba una media de 200 velas, no la estrategia.
2. **La muestra es fija durante toda la ejecución.** Si cambiara entre genomas,
   se compararían estrategias medidas sobre datos distintos y el ranking sería
   ruido con aspecto de selección.
3. **Cobertura verificada, no supuesta** (`coverage_ratio`).

## Y una comprobación que puede desmentirlo

El informe incluye `search_sampling.rank_agreement`: la **correlación de rangos
(Spearman)** entre el fitness de la muestra y el Sharpe fuera de muestra del
histórico completo, medida sobre las finalistas. Si los dos órdenes no se
parecen, el muestreo está buscando a ciegas — y el informe lo dice en lugar de
presentar el atajo como si estuviera demostrado.

Se usa Spearman y no Pearson a propósito: lo que importa es el orden, no que las
magnitudes coincidan. De hecho no deben coincidir, porque son medidas distintas
sobre datos distintos.

## El resultado de esa comprobación: NEGATIVO

Sobre una serie sintética de 12 000 velas con regímenes alternos y 40 genomas:

| | |
|---|---|
| Ahorro de cómputo | **×7,1** (556 ms vs 3930 ms por genoma) |
| Proyección a 1477 genomas | 13,7 min vs 97 min |
| **Correlación de rangos** | **−0,384** |
| Coincidencia del top-10 | 3/10 |

**El muestreo ordenaba casi al revés que el histórico completo.** El ahorro era
real; la validez, no.

La causa resultó ser un error de escala en el propio fitness: `target_trades=25`
se aplicaba sobre el 15 % de las velas, lo que equivale a exigir ~167 operaciones
sobre el histórico entero. Casi todo genoma caía en la penalización, el fitness
pasaba a medir *quién opera más* — y eso anticorrelaciona con la calidad, porque
las estrategias que sobre-operan sangran en comisiones cuando se las mide entero.
Los umbrales de operaciones se escalan ahora con la fracción muestreada.

**La búsqueda en dos fases queda APAGADA por defecto** (`search_blocks=0`) hasta
que la comprobación la respalde. Encender un atajo cuya validación falla sería
exactamente lo que el resto de este motor existe para impedir. El código, sus
tests y la comprobación quedan listos para activarla cuando la evidencia lo
permita.

## Lo que desbloquearía

Con el coste de la búsqueda desacoplado de la longitud de la serie, el techo de
velas dejaría de estar dictado por la evolución:

| Marco | Hoy (tope de coste) | Con la fase 2 activa |
|---|---|---|
| 15m | 42 días | 146 días |
| 1h | 167 días | 583 días |
| 4h | 667 días | 1000 días |

Ese salto sigue pendiente de que la comprobación autorice el atajo.

---

## Lo que NO cubre

- **Cobertura real del universo.** El código está y las tareas periódicas
  (`sync_funding_history` cada 6 h, `sync_asset_lifecycle` diaria) lo pueblan,
  pero hasta que hayan corrido sobre datos reales `coverage` seguirá —
  correctamente — declarando el universo no fiable. Es una espera de datos, no
  una carencia de método.
- **Bajas históricas anteriores al despliegue.** La detección por ausencia solo
  registra lo que muere a partir de ahora. Reconstruir las bajas pasadas exige
  una fuente externa de delistings que el sistema no tiene.
- **Cortos.** El motor sigue siendo long-only, así que el funding se cobra
  siempre en el lado que paga cuando el rate es positivo. La lógica respeta el
  signo, pero el caso corto no está ejercitado.

---

## Verificación

```bash
cd backend
pytest tests/unit/domain/test_multiple_testing_control.py   # 19 tests · G1
pytest tests/unit/domain/test_trial_registry.py             # 10 tests · G1
pytest tests/integration/test_experiment_registry.py        # 10 tests · G8+G9
pytest tests/unit/domain/test_robustness_headline.py        #  6 tests · G9
pytest tests/unit/domain/test_purged_cpcv.py                # 14 tests · G2
pytest tests/unit/domain/test_backtest_execution.py         # 16 tests · G4.1
pytest tests/unit/domain/test_retest_cascade.py             # 15 tests · G5
pytest tests/unit/domain/test_spp.py                        #  6 tests · G5
pytest tests/integration/test_incubation.py                 #  9 tests · G5
pytest tests/unit/domain/test_labeling.py                   # 19 tests · G3
pytest tests/unit/domain/test_hrp.py                        # 14 tests · G6
pytest tests/unit/domain/test_regime.py                     # 12 tests · G7
pytest tests/unit/domain/test_meta_model.py                 # 13 tests · G3 int.
pytest tests/unit/domain/test_market_impact.py              # 18 tests · G4
pytest tests/unit/domain/test_significance.py               # 16 tests · G9d
pytest tests/unit/domain/test_meta_sizing.py                # 13 tests · G3 cierre
pytest tests/unit/domain/test_triple_barrier_exit.py        # 10 tests · G3 cierre
pytest tests/unit/domain/test_funding.py                    # 14 tests · G4 cierre
pytest tests/unit/domain/test_universe.py                   # 16 tests · G4 cierre
pytest tests/integration/test_funding_store.py              # 17 tests · G4 cierre
pytest tests/unit/domain/test_price_patterns.py             # 86 tests · acción del precio
pytest tests/unit/domain/test_pattern_conditions.py         # 19 tests · acción del precio
pytest tests/unit/domain/test_grammar_expansion.py          # 18 tests · negación y k de n
pytest tests/unit/domain/test_strategy_variants.py          #  8 tests · variantes del libro
pytest tests/unit/domain/test_generation_power.py           # 16 tests · potencia de la muestra
pytest tests/unit/domain/test_block_sampling.py             # 15 tests · búsqueda en dos fases
```

---

# Detección de rupturas — cuándo dejar de creerse una correlación

`backend/src/core/domain/services/structural_break.py`
· `backend/src/core/application/use_cases/correlation_watch.py`
· `python manage.py correlation_watch BTC ETH SOL`

## El problema

Una cartera de cripto se justifica con un número que casi nadie vuelve a mirar
después de construirla: la correlación entre sus patas. Y es justo el número que
se mueve. En los episodios que importan las correlaciones de este mercado se van
hacia uno, y la cartera que parecía repartida en cinco riesgos resulta ser una
posición apalancada en uno solo. El daño no llega cuando cambia la correlación:
llega cuando alguien se entera tres meses después.

El detector es un CUSUM de dos colas —acumula desviaciones estandarizadas
respecto a un nivel de referencia y salta al superar un umbral—, que es el
detector óptimo para un cambio de nivel persistente. Y esa es exactamente la
forma de una ruptura de régimen: no un pico aislado sino un desplazamiento que se
queda.

Corre entero sobre el almacén propio de velas: no pide nada a ningún exchange, así
que funciona con la red caída y no consume cuota.

## El punto que decide si sirve: el umbral no se elige

Un CUSUM con umbral puesto a ojo hace una de dos cosas, y las dos son inútiles.
Medido sobre las mismas series sintéticas con correlación **constante**:

| umbral fijo | falsa alarma |
|---|---|
| 5 | 96,5 % |
| 10 | 85,0 % |
| 25 | 42,5 % |
| 50 | 9,0 % |

No hay un valor que sirva, porque el umbral correcto depende de la volatilidad de
la propia serie. Así que se calibra contra el nulo de cada pareja: se generan
réplicas bajo «la correlación no ha cambiado», se recalcula el estadístico sobre
cada una y se toma el estadístico de orden ⌈(R+1)(1−α)⌉ del máximo por réplica.
El umbral que sale tiene una lectura comprobable: *bajo el nulo, la probabilidad
de al menos una alarma en toda la ventana vigilada es α*.

## Tres defectos que la calibración encontró, y que una revisión de código no

Los tres estaban en la primera versión, y los tres producían un detector que
corría, devolvía veredictos y no significaba nada.

1. **La holgura estaba puesta a media sigma «porque parece razonable».** Sobre el
   producto cruzado por barra, pasar de una correlación de 0,80 a 0,30 —una
   ruptura brutal— es un desplazamiento de solo 0,42 sigmas: la holgura se lo
   comía entero. Detectaba **8 de 60** rupturas evidentes. Ahora la holgura se
   deriva de la caída de correlación que se quiere cazar, que es lo que quien
   decide sabe expresar.
2. **Sin desvolatilizar, la falsa alarma medida era del 12,3 %** contra un 5 %
   prometido. La correlación de una ventana se estima con más ruido cuando la
   ventana es convulsa, así que un tramo tranquilo fijaba una sigma pequeña y
   cualquier racha de volatilidad posterior movía el estadístico sin que la
   correlación hubiera cambiado: el detector avisaba de tormentas, no de
   rupturas. Dividir cada pata por su volatilidad local lo baja a ~7 % y además
   **gana** potencia, porque es el estimador más eficiente bajo
   heterocedasticidad.
3. **Devolvía una «cota inferior» del momento de la ruptura que era falsa.**
   Medida contra rupturas plantadas acertaba **0 de 10**. Se sustituyó por el
   estimador de punto de cambio del propio CUSUM —su último reinicio a cero—, que
   se sitúa unas 5 barras *después* del suceso para una caída grande y unas 30
   para una pequeña. Es un estimador que llega tarde, no una cota, y así se
   informa.

Un cuarto, encontrado por los tests: el mínimo de histórico se contaba en
observaciones de la correlación y no en **ventanas independientes**. Con 300
retornos salían 171 correlaciones y una referencia de 68 — que con ventana 30 son
2,3 ventanas independientes, el mismo dato contado treinta veces. El módulo
emitía veredicto sobre eso. Ahora exige 12 ventanas independientes o dice
`SIN_DATOS`.

## Lo que se mide, y lo que cuesta

| | falsa alarma (correlación constante) |
|---|---|
| nominal | 5 % |
| retornos homocedásticos | 6,7 % |
| volatilidad agrupada (caso realista) | 6–8 % |
| volatilidad agrupada, sin desvolatilizar | 12,3 % |

| ruptura plantada | detección | retardo (mediana) |
|---|---|---|
| 0,80 → 0,30 | 100 % | 33 barras |
| 0,80 → 0,50 | 100 % | 50 barras |
| 0,80 → 0,65 | 90 % | 121 barras |

**El exceso sobre el 5 % no se arregla con más réplicas.** Medido a 200, 400,
1.000 y 2.000 réplicas la tasa se queda plana (6,0 %, 6,0 %, 6,5 %, 7,0 %), así
que no viene del ruido de Monte Carlo del cuantil sino del nulo remuestreado, que se queda
algo corto de cola. Subir las réplicas cuesta tiempo y no compra exactitud; el
valor por defecto se queda en 400 y quien necesite un 5 % efectivo pide α≈0,035.

## Las parejas son contrastes múltiples, y el informe lo trata como tal

Con n activos hay n(n−1)/2 parejas. El veredicto agregado comparaba las roturas
observadas con la media esperada por azar, y con seis parejas al 5 % **una sola
rotura salía `ROTO`** — cuando una rotura entre seis contrastes al 5 % ocurre el
26 % de las veces sin que nada haya cambiado. Era el error de pruebas múltiples
que el propio informe decía vigilar.

Ahora se contrasta contra la **cola binomial**: la probabilidad de ver al menos
esas roturas si ninguna fuera real. Una de seis da 26 % → `INDICIOS`; dos de seis
dan 3,3 % → `ROTO`. Y `--family-wise` reparte el α entre todas las parejas
(Bonferroni), con lo que el 5 % pasa a ser la falsa alarma de la cartera completa
y una sola rotura sí es significativa. No es el comportamiento por defecto porque
cuesta potencia: con quince parejas cada una se juzgaría al 0,33 %.

## Qué NO cubre

El CUSUM detecta un desplazamiento de **nivel** persistente. No ve un cambio de
varianza con la misma media, ni una relación que se vuelve no lineal conservando
su correlación, ni un cambio que dura menos que el retardo de detección — para ese
último el estadístico sube, la holgura lo devuelve a cero y no queda rastro. Es
una elección: un detector sensible a picos aislados avisaría de cada noticia.

Y el retardo es real. Un veredicto `ESTABLE` sobre un tramo vigilado corto no dice
que la correlación aguante: dice que todavía no había datos para verlo. El informe
imprime las dos cosas.

## Verificación

```bash
pytest tests/unit/domain/test_structural_break.py       # 39 tests · dominio
pytest tests/integration/test_correlation_watch.py      # 24 tests · almacén y comando
```

El test que justifica el fichero de integración es el de la **unión por marca
temporal**. `load_dataframe` devuelve las últimas N velas de cada símbolo por
separado, y en este mismo almacén hay un `find_gaps` porque faltan velas.
Emparejar por posición dos series con huecos distintos desfasa una respecto a la
otra, y una correlación sobre series desfasadas una barra no es una correlación
mal estimada: es otra cantidad.

---

# Calendario económico y estudio de eventos

`backend/src/core/domain/services/economic_calendar.py`
· `backend/src/core/domain/services/event_study.py`
· `backend/src/core/application/use_cases/calendar_study.py`
· `python manage.py calendar_study BTC`

## Por qué un calendario no es una tabla de fechas

El instante de un evento programado es **la única variable exógena que se conoce
con antelación**. El funding se conoce cuando se liquida, el flujo de ballenas
cuando ocurre; la fecha de la próxima nómina no agrícola se sabe con un año de
adelanto. Eso convierte al calendario en la única familia que se puede usar
mirando hacia delante sin cometer lookahead — y por eso mismo en la más peligrosa,
porque la frontera es fina.

La distinción que lo gobierna todo son los **tres sellos temporales** de cada
evento:

| sello | qué es | se puede usar en la vela `t`… |
|---|---|---|
| `announced_at` | cuándo se supo que ocurriría | es el filtro: si `> t`, el evento no existe para esa fila |
| `scheduled_at` | cuándo está previsto | sí, aunque hable del futuro |
| contenido / sorpresa | el dato frente al consenso | **no**, hasta que ocurre |

Confundir el tercero con el segundo produce un modelo espectacular e inoperable.

## Lo que se deriva sin red, y lo que no se inventa

Aquí hay una línea que no se cruza: **no se inventan fechas.** Un calendario con
reuniones del FOMC puestas a ojo produciría un estudio sobre días en los que no
pasó nada, y el ruido resultante se leería como «lo macro no mueve cripto»: una
conclusión falsa sacada de datos falsos.

**Derivable por regla** (tres años de velas horarias):

| familia | eventos en 3 años |
|---|---|
| liquidación de financiación (00/08/16 UTC) | 3.285 |
| vencimiento de opciones semanal (viernes 08:00 UTC) | 120 |
| nómina no agrícola (primer viernes, 08:30 Nueva York) | 36 |
| vencimiento mensual / cierre de mes | 24 / 24 |
| vencimiento trimestral / cierre de trimestre | 12 / 12 |
| halvings de Bitcoin ocurridos | 4 en toda la historia |

El horario de verano importa y está tratado: 08:30 de Nueva York son **13:30 UTC
en invierno y 12:30 en verano**, y tratarlo como una hora UTC fija desplazaría el
evento exactamente una vela horaria durante ocho meses al año.

**No derivable**, y declarado como ausente en `UNDERIVABLE`: FOMC, IPC, PCE, PIB,
BCE y decisiones regulatorias. Sus fechas las publica cada organismo.

## El test que justifica el módulo entero

Un estudio de eventos es trivial de escribir y casi imposible de creer. El fallo
que mata a casi todos es que **la referencia ingenua está contaminada por la
estructura del calendario**: los vencimientos son todos viernes a las 08:00, así
que cualquier efecto de «viernes por la mañana» —que existe— aparece como efecto
del evento.

Medido sobre una serie sintética con un efecto fuerte de viernes por la mañana y
**ningún** efecto de vencimiento:

| control | se deja engañar |
|---|---|
| instantes sorteados uniformemente | **7 de 8** muestras |
| emparejado por hora y día de la semana | **1 de 8** |

La razón de volatilidad observada en los vencimientos era de ~2,5× en las ocho.
El control correcto son los demás viernes a las 08:00, que llevan el mismo efecto
dentro, así que lo único que queda en juego es el evento.

## Tres correcciones que la calibración encontró

Ninguna se habría visto leyendo el código; todas se midieron.

1. **El control se sorteaba sin reemplazo.** La corrección de población finita
   —sortear 36 de 120 multiplica la varianza por 0,7— estrechaba el nulo y la tasa
   de falso positivo medida subió al **21 %** contra un 5 % prometido.
2. **Se comparaba contra un remuestreo del control.** Eso deja el nulo centrado en
   la media del control, que tiene su propio error de orden σ/√n_control: con 36
   eventos y 120 controles el descentramiento es de media desviación típica del
   estadístico observado. Falso positivo al **17 %**. Sustituido por una
   **permutación de etiquetas**, que está exactamente calibrada: **3 de 72**, un
   4,2 % contra el 5 % nominal.
3. **`SIN_POTENCIA` ocultaba los estadísticos.** Devolver el veredicto sin los
   números obligaba a suponer que no se había medido nada.

## Lo que se mide

| efecto plantado en el vencimiento mensual | veredicto |
|---|---|
| volatilidad ×1,2 | `MUEVE_VOLATILIDAD` |
| volatilidad ×1,5 y ×2,0 | `MUEVE_AMBOS` |
| deriva 0,20 %/vela | `MUEVE_DIRECCION` |
| deriva 0,05 %/vela | `SIN_EFECTO_DETECTABLE` — y es correcto: el efecto mínimo detectable con 36 eventos es 0,78 % y lo plantado sumaba 0,35 % |

Ese último caso es el que justifica publicar la potencia siempre. «No se detecta»
y «no lo hay» no son lo mismo, y con 36 eventos la diferencia es enorme.

## La no identificabilidad, que es un resultado y no un error

Si una familia ocupa **todas** las casillas de su hora, no hay control posible:
«¿mueve el evento?» y «¿se mueve el mercado a esa hora de ese día?» son la misma
pregunta y ninguna metodología las separa. El módulo lo declara
(`NO_IDENTIFICABLE`) en vez de devolver un «sin efecto» que sería un artefacto.

Ocurre de dos formas, las dos medidas:

- Las liquidaciones de financiación caen cada 8 h. Con la ventana de reacción de 6
  velas que usan las demás familias, las ventanas tejen todo el histórico y **no
  queda ni un instante normal**. Por eso el calendario declara `post=2` para esa
  familia: con dos velas cabe un hueco y el control son las 04:00/12:00/20:00.
- Desplazar un vencimiento semanal un número entero de semanas aterriza sobre
  otro vencimiento semanal.

Los ajustes de cada familia viven en `FAMILY_STUDY_HINTS`, junto al generador que
la produce, porque el modo de control correcto es una **propiedad de su estructura
temporal** y no una preferencia de quien lanza el comando.

## Qué NO cubre

Un efecto detectado **no es una estrategia**. Dice que alrededor del evento pasa
algo medible; no dice que se pueda capturar después de comisiones y
deslizamiento — y el evento es justo el momento en que el diferencial se abre y la
profundidad desaparece, así que el coste de ejecución ahí es varias veces el
normal. El uso inmediato y menos vistoso es el contrario: **saber cuándo no
ejecutar**.

Y los eventos macro afectan a todos los activos a la vez, así que promediar entre
activos no reduce la varianza: un estudio sobre diez activos y un calendario tiene
la potencia de uno sobre un activo, no la de diez.

## Verificación

```bash
pytest tests/unit/domain/test_event_study.py          # 31 tests · el contraste
pytest tests/unit/domain/test_economic_calendar.py    # 26 tests · calendario y PIT
pytest tests/integration/test_calendar_study.py       # 20 tests · almacén y comando
```

---

# Mapa de correlaciones — un degradado que no dice más de lo que sabe

`backend/src/core/domain/services/correlation_heatmap.py`
· `backend/src/core/application/use_cases/correlation_map.py`
· `GET /api/market/correlation-map/`
· `frontend/src/components/market/CorrelationHeatmap.tsx`

## Los tres defectos del mapa de calor de siempre

Un mapa de calor de correlaciones es la pieza más fácil de convertir en adorno
peligroso, y casi todos tienen los mismos tres problemas, que empujan a la misma
conclusión equivocada:

1. **Ordenado alfabéticamente.** El orden esconde la estructura. Una cartera con
   dos bloques claros parece ruido uniforme si ADA va antes que BTC por el
   abecedario. Aquí el orden lo da la aglomeración por conglomerados — el mismo
   recorrido de hojas que ya usaba la paridad de riesgo jerárquica, expuesto como
   `hrp.seriation_order` en vez de duplicado.
2. **Sin error de estimación.** Con ventana 90 el error típico de cada celda es de
   **0,11** en el espacio de Fisher. Pintar 0,62 y 0,58 con colores distintos es
   mentir con un gradiente. El error se calcula, se publica y sale en el titular,
   no en una nota al pie.
3. **Solo el nivel, nunca el cambio.** El nivel es lo que se miró al construir la
   cartera; lo que la rompe es que el nivel se mueva. Se devuelven las dos capas, y
   la referencia **no se solapa** con la ventana pintada: dos matrices que
   comparten datos darían un cambio artificialmente pequeño.

## El número que sustituye a mirar la cuadrícula

Una matriz no se lee de un vistazo, así que se reduce a dos cifras del espectro:

- **Cuota del primer autovalor** — qué fracción de la varianza explica un único
  factor común. Si es el 75 %, la cartera es una posición apalancada en ese factor
  con adornos.
- **Número efectivo de apuestas** — `exp(−Σ pᵢ·ln pᵢ)` sobre el espectro
  normalizado. Con *n* activos independientes vale *n*; con *n* que se mueven igual,
  vale 1. No depende de ningún umbral, así que es comparable entre carteras de
  tamaños distintos.

Verificado sobre datos sintéticos:

| cesta | cuota del primer factor | apuestas efectivas | veredicto |
|---|---|---|---|
| 5 activos, un factor con carga 0,97 | 0,94 | 1,4 de 5 | `CONCENTRADO` |
| 5 activos, dos bloques (3 + 2) | 0,54 | 2,9 de 5 | `INTERMEDIO` |
| 5 activos independientes | 0,24 | 4,9 de 5 | `REPARTIDO` |

Y el caso que importa, un colapso de diversificación plantado (ρ de 0,2 a 0,85 en
la última ventana): correlación media **0,04 → 0,74**, apuestas efectivas
**9,4 → 2,8**, y las 45 de 45 parejas marcadas como cambio mayor que el ruido.

## Las marcas de cambio se acompañan de cuántas son falsas

El umbral es de dos errores típicos de la diferencia, en el espacio de Fisher
porque ahí el error no depende del nivel. Medido sobre series con correlación
**constante**: **4,1 %** de las parejas marcadas, coherente con la tasa nominal.

Pero son n(n−1)/2 comparaciones **sin corrección por multiplicidad**, y eso no se
esconde: la interfaz imprime al lado cuántas marcas se esperan por azar —con doce
activos, tres de sesenta y seis—. La marca dirige la mirada; para **afirmar** que
una correlación se ha roto está el detector de rupturas, que sí calibra su umbral
contra el nulo de cada pareja.

## Qué NO cubre

La correlación es lineal y contemporánea. No ve una relación que se vuelve no
lineal conservando su correlación, ni una que actúa con retardo: dos activos con
correlación cero a la misma vela pueden tener una relación fuerte con una hora de
desfase, y eso lo mide el estudio de adelanto-retardo, no este mapa.

## Verificación

```bash
pytest tests/unit/domain/test_correlation_heatmap.py     # 20 tests · dominio
pytest tests/integration/test_correlation_map_api.py     # 13 tests · unión y endpoint
npx vitest run src/components/market/CorrelationHeatmap  # 10 tests · presentación
```

---

# Rejilla de hora de la semana — 168 casillas y la disciplina para no contar cuentos

`backend/src/core/domain/services/seasonality.py`
· `python manage.py seasonality BTC`

## De dónde sale la pregunta

Del estudio de eventos. Allí el hallazgo incómodo fue que un efecto de «viernes por
la mañana» se disfraza de efecto del vencimiento si el control no conserva la
casilla del calendario: la volatilidad observada salía 2,5× la normal y no había
ningún efecto del evento. Ese confusor quedó **controlado** pero nunca **medido**.
Esto lo mide.

Cripto opera 24/7, lo cual se suele leer como «no hay sesiones» — y es lo contrario
de lo que pasa: los solapes de Asia, Europa y Estados Unidos siguen ahí, solo que
nadie cierra.

## El problema: 168 contrastes

Al 5 % por casilla, **ocho salen significativas sin que haya nada**, y con 168
números delante es psicológicamente imposible no encontrarles una historia. El
procedimiento lo impide por construcción:

1. **Contraste global primero.** Si no pasa, las casillas **no se miran**.
2. Si pasa, las casillas con Benjamini-Hochberg, diciendo cuántas sobreviven de
   cuántas se probaron.

## Tres defectos que solo la calibración encontró

Los tres producían un módulo que corría y no significaba nada.

### 1. El nulo por rotación circular era degenerado

La primera versión rotaba la serie entera y la volvía a cruzar con las mismas
etiquetas, con el argumento —correcto— de que eso conserva **exactamente** toda la
dependencia temporal. El argumento es bueno y el nulo es inservible: la rejilla
tiene periodo 168 y un histórico de semanas completas tiene longitud **múltiplo de
168**, así que rotar mapea cada casilla entera sobre otra casilla. El conjunto de
medias por casilla es idéntico, la dispersión no cambia, y **el nulo es la
observación**.

Medido: con la actividad duplicada en cuatro casillas, el contraste del máximo daba
**p = 0,57**. Sustituido por permutación de bloques de longitud **coprima con 168**
(25, no 24): cada bloque aterriza en un desfase distinto y dentro del bloque el
agrupamiento sigue intacto.

### 2. El p-valor por casilla no podía cruzar su propio umbral

Un p-valor contado sobre *R* réplicas no baja de 1/(*R*+1). Con 300 réplicas son
**0,0033**, y el umbral de Benjamini-Hochberg para la primera de 168 casillas es
0,10/168 = **0,0006**. **Ninguna casilla podía pasar nunca**, por grande que fuera
el efecto — y se comprobó: con la actividad duplicada en cuatro casillas,
sobrevivían cero.

Las salidas eran subir a más de 1.680 réplicas, que multiplica el coste por seis
para ganar solo resolución en la cola, o estimar la cola. Se estima: **los momentos
del nulo salen de las réplicas y la cola de la normal**, lo cual es defendible
porque la media de una casilla es la de decenas de observaciones — y queda
declarado como aproximación en la salida.

### 3. Un solo estadístico global era ciego a lo concentrado

La dispersión promedia sobre las 168 casillas, así que tiene potencia contra una
estructura **repartida** y casi ninguna contra una **concentrada**: con la actividad
duplicada en cuatro casillas daba p = 0,04, al borde de no detectar un efecto del
doble. Se añadió el **máximo**, que es lo contrario, y el nivel se reparte entre los
cuatro contrastes que hay de verdad (dos estadísticos × dos preguntas). Sin
repartirlo, el «global» eran cuatro oportunidades de disparar al 5 % y la tasa real
rondaba el 20 %.

## Lo que se mide

| escenario | resultado |
|---|---|
| 20 series con agrupamiento de volatilidad y **sin** estructura horaria | global se dispara **0/20**; casillas marcadas **0 de 3.360** |
| actividad ×2 en 4 casillas (vie 12–15 UTC) | `CON_ESTRUCTURA`, p<0,004 en los dos estadísticos, **4 casillas y las 4 son las plantadas** |
| actividad +25 % en 84 casillas (horario diurno) | `CON_ESTRUCTURA` por dispersión; 12 casillas sobreviven — infrapotenciado por casilla, y así se dice |
| una casilla anormalmente **tranquila** | también se detecta: el contraste es a dos colas |

## Qué NO cubre

La rejilla es en UTC y **fija**: no se mueve con el horario de verano, así que una
casilla que corresponda a la apertura de un mercado concreto se reparte entre dos
casillas contiguas durante ocho meses al año y el efecto aparece diluido en las dos.
Es una limitación conocida, no un error: corregirla exigiría elegir a qué mercado se
ancla la rejilla.

Y una casilla activa **no es una oportunidad**: más movimiento con dirección
impredecible significa más deslizamiento y más stops saltados por ruido, así que el
uso correcto es evitarla. La dirección se mide aparte y casi nunca sale — si una
hora subiera de forma sistemática, se descontaría.

## Verificación

```bash
pytest tests/unit/domain/test_seasonality.py           # 21 tests · el contraste
pytest tests/integration/test_seasonality_command.py   # 13 tests · almacén y comando
```

---

# Ventana de ejecución — la otra mitad del problema

`backend/src/core/domain/services/execution_window.py`
· `backend/src/core/application/use_cases/execution_window.py`
· `GET /api/market/execution-window/`
· `frontend/src/components/market/ExecutionWindowPanel.tsx`

## La pregunta que nadie le responde al que opera con su dinero

Todo el motor de esta plataforma trabaja sobre **qué** comprar. Esto es la otra
mitad, la que decide cuánto de ese edge llega a la cuenta: **cuándo pulsar el
botón**. Una ventaja de 30 puntos básicos se la come un diferencial abierto y un
libro fino, y ni el diferencial ni la profundidad son constantes a lo largo de la
semana.

No es una intuición. El sector institucional lo tiene medido y lo vende: Talos
calibra su modelo de impacto sobre más de 50.000 órdenes padre y 50 millones de
órdenes hijas, y expone una herramienta de **pre-trade** para evaluar el impacto
esperado antes de mandar la orden. El análisis académico de 1.940 pares en 38
mercados sitúa el pico de actividad, volatilidad e iliquidez entre las **16:00 y
17:00 UTC**. Y las liquidaciones de financiación de los perpetuos —00:00, 08:00 y
16:00 UTC— mueven el precio al liquidarse, que es exactamente la familia que
nuestro calendario deriva por regla.

La conclusión del sector es la misma que ya estaba escrita en `seasonality`: *el
tiempo se usa como filtro de ejecución, no como señal de entrada.*

## Lo que entra, y por qué eso

| componente | qué aporta |
|---|---|
| casilla de la rejilla semanal | si esta hora es sistemáticamente más convulsa, el deslizamiento esperado es mayor |
| eventos programados | un vencimiento o una liquidación a dos horas vista es actividad **conocida de antemano** |
| coste a tu tamaño | lo mismo cuesta distinto a 1.000 y a 1.000.000 USD |

## Los veredictos

| veredicto | cuándo |
|---|---|
| `ESPERAR` | evento de importancia alta dentro de su ventana de contagio (2 h) |
| `DESFAVORABLE` | hora activa (≥1,25× el movimiento medio) **o** evento de importancia media a ≤1 h |
| `EL_TAMANO_MANDA` | impacto ≥50 bps: lo que hay que cambiar es el tamaño, no la hora |
| `FAVORABLE` | hora tranquila (≤0,85×) y sin eventos encima |
| `SIN_BASE_HORARIA` | el estudio de estacionalidad no encontró estructura: **la hora no entra en el veredicto** |

Ese último es el que importa. Si la rejilla no detectó estructura de hora de la
semana, el componente horario **no se usa** y la salida lo dice, en lugar de pintar
un semáforo sobre un número que no significa nada. El panel pinta la rejilla en
gris y lo declara.

## Un defecto que los tests encontraron

Con un **vencimiento mensual a sesenta minutos** el veredicto salía `NEUTRAL`,
porque solo se miraban los eventos de importancia ALTA. Un vencimiento a una hora
ensancha el diferencial de verdad. Ahora los de importancia media tienen su propia
ventana de contagio (1 h) y su propia señal, con menos peso que los grandes.

## Lo que la salida se obliga a declarar

- **La puntuación por hora es una ordenación, no un contraste.** No afirma que una
  hora sea significativamente peor que otra. Lo que sí lleva contraste es la
  rejilla, y el campo `established` dice si la casilla actual sobrevivió a su
  corrección por multiplicidad o es solo una pista — son 168 casillas y al 5 % ocho
  saldrían por azar.
- **El recargo por evento se suma, no multiplica.** Multiplicarlo haría que una
  hora ya activa con un evento pareciera catastrófica y el recargo dejaría de ser
  legible.
- **La ventana propuesta salta la hora en curso**, que ya está empezada. Sin eso, la
  herramienta recomendaría esperar a un momento ya pasado.
- **El calendario solo cubre lo derivable por regla.** La ausencia de eventos en la
  lista NO significa que no haya nada previsto: el FOMC, el IPC y las decisiones
  regulatorias no están, y el panel lo imprime.

## Qué NO dice

Es un **filtro de ejecución, no una señal**. No dice qué comprar ni hacia dónde va
el precio, y una hora tranquila no es una hora en la que suba: es una en la que
cuesta menos entrar. Leerlo como un indicador de dirección es leer lo contrario de
lo que mide — y hay un test que comprueba que ni el veredicto ni las razones
contienen «comprar», «vender», «subirá», «alcista» ni «bajista» en ninguna rama.

## Verificación

```bash
pytest tests/unit/domain/test_execution_window.py         # 28 tests · dominio
pytest tests/integration/test_execution_window_api.py     # 15 tests · endpoint y caché
npx vitest run src/components/market/ExecutionWindowPanel # 14 tests · presentación
```

Fuentes consultadas para situar el estado del arte:
[Talos — Does timing matter when trading BTC?](https://www.talos.com/insights/does-timing-matter-when-trading-btc)
· [Optimal trade execution in cryptocurrency markets](https://link.springer.com/article/10.1007/s42521-023-00103-y)
· [Crypto trading hours y sesiones](https://coinbureau.com/education/crypto-trading-hours)

---

# La puerta del dinero real — cinco operaciones no son evidencia

`backend/src/core/domain/services/incubation.py`
· `POST /api/strategies/paper/<id>/live/`
· `frontend/src/components/generator/PaperTradingPanel.tsx`

## El hallazgo

La única puerta de esta plataforma al otro lado de la cual hay dinero exigía:

| criterio | valor |
|---|---|
| días en simulado | 14 |
| operaciones | **5** |
| rentabilidad | **no requerida** |

Y el instrumento que responde a la pregunta correcta ya estaba escrito en este
mismo motor, **sin usarse aquí**: el Sharpe probabilístico (`significance.py:130`)
da la probabilidad de que el Sharpe verdadero supere un umbral corrigiendo por
asimetría y curtosis, y el MinTRL traduce el «todavía no» en «te faltan N días».

El razonamiento que sostenía la puerta —«el sobreajuste no puede falsear datos que
aún no han ocurrido»— es correcto en especie y falso en grado: con cinco
operaciones, una moneda al aire deja un historial positivo la mitad de las veces.
Medido: **la puerta anterior dejaba pasar el 100 %** de las carteras con Sharpe
real cero que simplemente hubieran existido dos semanas.

Era la única inconsistencia grave del proyecto: rigor en todas partes menos donde
se mueve el dinero.

## Lo que cuesta, medido

La puerta pasa a exigir **PSR ≥ 0,95** y a publicar el MinTRL como plazo.

| Sharpe real | 30 d | 90 d | 180 d | 365 d |
|---|---|---|---|---|
| **0,0** (sin ventaja) | 8 % | 8 % | 6 % | **4 %** |
| 1,0 | 16 % | 16 % | 18 % | 26 % |
| 2,0 | 22 % | 28 % | 42 % | 67 % |
| 3,0 | 28 % | 46 % | 73 % | 92 % |

El 4–8 % con Sharpe cero es el nivel nominal del contraste: **veinte veces mejor
que el 100 % anterior**. Y es atravesable: con un Sharpe real de 3,0 y un año de
curva pasa el 92 %. La asimetría justifica la exigencia — un falso positivo es
dinero real detrás de una estrategia sin ventaja; un falso negativo es esperar.

## Por qué la curva se remuestrea a diaria

Las instantáneas de patrimonio se graban en cada evaluación de la estrategia, o sea
**cada quince minutos**. Alimentar el PSR con esa serie cruda lo vuelve
sobreconfiado: el patrimonio de una posición abierta sobre un precio con tendencia
está autocorrelacionado y el PSR supone independencia.

Medido sobre curvas con Sharpe real **cero**, tasa de paso con PSR ≥ 0,95:

| autocorrelación φ | serie cruda (15 min) | remuestreada a diaria |
|---|---|---|
| 0,0 | 3,5 % | 5,0 % |
| 0,3 | **11,0 %** | 5,0 % |
| 0,6 | **20,5 %** | 5,0 % |
| 0,9 | **33,0 %** | 6,5 % |

Con la curva cruda, un tercio de las carteras sin ventaja pasarían. Así que se
remuestrea, y no es una preferencia de estilo.

Dos detalles del remuestreo que también importan: se toma el **último** patrimonio
de cada día UTC y no la media —el patrimonio es un nivel, no un flujo, y
promediarlo suavizaría la varianza e inflaría el Sharpe—, y los días sin
instantánea **no se rellenan**, porque rellenar con el valor anterior inventaría
retornos de cero que bajarían la varianza.

## Falla cerrado

Una cartera con 400 días, 500 operaciones y un P&L enorme pero **sin curva
archivada** no pasa. La ausencia de evidencia no es evidencia, y es la misma regla
que gobierna los controles de riesgo del OMS: un control que falla abierto es peor
que no tenerlo, porque da apariencia de protección exactamente cuando no protege.

## Un defecto que la calibración encontró

El MinTRL **diverge** cuando el Sharpe observado roza el umbral, y la primera
versión producía mensajes como «te faltan **12.643 días**» (34 años). Es
aritméticamente cierto y comunicativamente desastroso: un número absurdo hace que
se deje de creer también los que no lo son.

Por encima de un horizonte de 365 días el plazo deja de publicarse como cifra y se
dice lo que de verdad implica: *a este ritmo no converge, y lo que lo cambiaría es
un Sharpe mayor, no esperar más.* Verificado: 0 de 400 carteras publican un plazo
mayor que el horizonte.

## El «no» tenía que explicarse

El backend respondía con un 409 lleno de detalle y el frontend lo descartaba en un
`catch { /* ignora */ }`: el usuario pulsaba «Activar», no ocurría nada y nadie le
decía por qué. Un «no» sin explicación es exactamente lo que empuja a buscar la
forma de rodear la puerta — y con la puerta endurecida eso pasaría mucho más a
menudo.

Ahora el panel muestra qué falta, la probabilidad de ventaja frente a la exigida y
el plazo cuando existe. `readIncubationBlock` **nunca devuelve `null`**: cualquier
fallo, incluso uno que no sea de incubación, produce un mensaje legible.

## Verificación

```bash
pytest tests/unit/domain/test_incubation_statistical.py   # 19 tests · el contraste
pytest tests/integration/test_incubation.py              # 11 tests · la puerta real
npx vitest run src/components/generator/PaperTradingPanel # 12 tests · el «no» legible
```

---

## 1.348.0 · El techo de capacidad (consolidado en 1.349.0 — ver más abajo)

### La pregunta que ninguna de las dos mitades respondía

Este motor sabía medir dos cosas por separado y no las había juntado nunca:

- `crypto_factors.factor_alpha` dice si una estrategia tiene **alfa** frente a los
  tres factores de cripto, con errores estándar de Newey-West y el doble criterio
  de significancia estadística y relevancia económica.
- `market_impact` dice lo que **cuesta ejecutar** a cada tamaño, con el modelo de
  raíz cuadrada calibrado sobre volumen y volatilidad.

Ninguno de los dos mencionaba al otro. Y la pregunta que de verdad decide si una
ventaja es un negocio no la responde ninguno por separado: **¿a partir de qué
nocional el coste se come el alfa?**

Es la tesis del capital pequeño convertida en número. Una ventaja que existe
*porque* el activo es demasiado estrecho para un fondo es, por construcción, una
ventaja con techo. Saber dónde está ese techo es la diferencia entre explotarla y
destruirla al crecer.

### La decisión que hace que el número signifique algo

El coste se calcula **por pata y con su propio volumen**, no con un promedio del
universo. Una cartera larga-corta por quintiles tiene su alfa concentrada en la
pata de los activos pequeños — es lo que mide `CSMB` — pero **el peaje se
concentra en esa misma pata**, porque son los activos con menos volumen.

Medido sobre dos patas con 300 k y 50 M de volumen medio diario, mismo peso y
misma rotación:

| | volumen medio diario | cuota del coste |
|---|---|---|
| pata ilíquida | 300.000 USD | **96,3 %** |
| pata líquida | 50.000.000 USD | 3,7 % |

Usar un volumen agregado del universo **subestima el coste a la mitad o menos**,
porque el modelo es cóncavo y el dinero se pierde en la cola, no en el centro de
la distribución. Hay un test que fija justo eso.

Y dentro de cada pata el impacto se evalúa sobre el nocional **por activo**:
repartir un millón entre veinte monedas son veinte órdenes de cincuenta mil, no
una de un millón.

### La rotación, que antes había que suponer

Lo que más mueve el resultado no es `gamma`: es cuántas veces al año se paga el
peaje. Ahora se **mide** sobre la pertenencia real a los quintiles, periodo a
periodo, en vez de suponerla. Sobre un panel de 30 activos y 60 semanas:

| ordenación | rotación medida | techo con alfa del 30 % |
|---|---|---|
| por tamaño | 5–20 % | 1.065.866 USD |
| por momento | 79–81 % | 196.954 USD |

Una moneda pequeña sigue siendo pequeña, así que la pertenencia por tamaño apenas
se mueve; el momento renueva la pata casi entera cada semana. **Suponer una sola
rotación para las dos habría errado el techo por un factor de cinco.**

### Los dos techos, y por qué los dos

- **Techo de ejecutabilidad**: hasta dónde se llena la orden en un día sin mover
  el mercado. Es una restricción de *fontanería*.
- **Techo de rentabilidad**: hasta dónde la ventaja sigue siendo positiva después
  de pagar por tomarla. Es una restricción *económica*.

No son el mismo número y cualquiera puede ser el que ata. Con las patas del
ejemplo, el cruce está hacia un alfa del 60 %:

| alfa bruta anual | techo rentable | techo ejecutable | ata |
|---|---|---|---|
| 5 % | 11.096 | 480.000 | rentabilidad |
| 15 % | 99.868 | 480.000 | rentabilidad |
| 30 % | 399.472 | 480.000 | rentabilidad |
| 60 % | 1.597.888 | 480.000 | **ejecutabilidad** |

Confundirlos lleva a operar un tamaño que se puede llenar y ya no gana dinero.

### Tres cosas que fallaron y se corrigieron midiendo

**1. El techo absurdo.** Sobre el panel real salió un techo de rentabilidad de
**3.011.730.849 USD** con el de ejecutabilidad en 32.132. La aritmética era
correcta: el alfa supuesta era grande frente a un coste modelado pequeño. Pero es
el mismo error que el «te faltan 12.643 días» de la puerta de incubación — una
cifra absurda hace que se deje de creer también las que no lo son. Ahora el techo
de rentabilidad se marca `profitability_ceiling_informative: false` cuando queda
más de diez veces por encima del ejecutable, y la nota dice explícitamente que esa
cifra **no describe una frontera alcanzable**.

**2. La rotación de cero.** La pata ilíquida midió 0 % de rotación, así que no
aportaba coste, todo el peaje lo ponía la líquida y el techo se disparaba. Una
rotación nula **no significa que operar sea gratis**: significa que la medición,
basada en cambios de pertenencia al quintil, no capta el coste de establecer la
posición ni el de devolver los pesos a su objetivo. Ahora se avisa de que el techo
está **SOBREESTIMADO** y se nombra la pata.

**3. Una nota que afirmaba algo falso.** Decía que la pata que más cuesta «es
donde está el alfa y también donde está el peaje». En una ordenación por tamaño el
alfa vive en la pata pequeña y el coste puede concentrarse en la grande si la
pequeña apenas rota. Eran dos cosas distintas presentadas como una. La nota ahora
nombra la pata dominante en coste **sin afirmar que ahí esté el alfa**.

### Falla cerrado sobre el veredicto de alfa

Si `factor_alpha` devolvió `SIN_ALFA`, **no se devuelve techo**. Un techo
calculado sobre un alfa que no ha pasado su propio contraste es un número con tres
decimales sobre nada, y es justo la clase de cifra que convence: «esta estrategia
aguanta hasta 240.000 USD» se lee como una propiedad medida aunque el alfa de
partida fuera ruido. El orden correcto es primero demostrar el alfa y después
preguntarse hasta dónde escala.

### Lo que este techo NO es

- Sale de un **modelo** de impacto, no de haber mirado la profundidad del libro.
  `gamma` es un parámetro libre, sin calibrar contra ejecuciones propias.
- Supone que el volumen de cada pata **no cae** cuando uno empieza a operar en
  ella. En un activo estrecho, el propio flujo mueve el volumen: el supuesto falla
  justo cuando importa.
- El alfa de partida es una estimación con su error, y el techo hereda esa
  incertidumbre **al cuadrado**, porque `Q* = (alfa/K)²`. Duplicar el alfa
  estimada cuadruplica el techo. Un alfa con un t de 2,0 arrastra un intervalo que
  al cuadrado abarca casi un orden de magnitud, así que **la cifra se lee como un
  orden de magnitud, no como una frontera**.

### Cómo se ejecuta

```bash
python manage.py alpha_capacity --sort size            # patas medidas, sin techo
python manage.py alpha_capacity --sort mom --alpha 30  # «si tuviera un 30 %...»
python manage.py alpha_capacity --alpha 30 --json      # el informe completo
```

Sin `--alpha` enseña las patas medidas pero **no** calcula techo, porque no hay
ventaja que dimensionar. Con `--alpha` responde la pregunta inversa, que es la
útil al explorar, y la salida va marcada como **hipotética**.

```bash
pytest tests/unit/domain/test_alpha_capacity.py          # 38 tests · el modelo
pytest tests/integration/test_alpha_capacity_command.py  # 10 tests · contra el almacén
```

---

## 1.348.0 · El broker estaba muerto y 2.298 tests decían que todo iba bien

Al correr la suite completa cayó un test que no tenía nada que ver con el trabajo
del día: `test_health_returns_200` devolvía `degraded`. No era un fallo del cambio.

### Qué pasaba

`requirements.txt` fija `celery==5.4.0` y `redis==5.0.8`, pero **no fijaba
`kombu`**. Celery 5.4.0 admite `kombu >=5.3.4,<6.0`, así que una instalación
limpia de hoy resuelve **kombu 5.7.0**, cuyo transporte de Redis exige
`redis-py >= 6.1.0`. Resultado:

```
VersionMismatch: Redis transport requires redis-py versions 6.1.0 or later.
You have 5.0.8
```

`pip` no se quejó. La incompatibilidad solo aparece **al conectar**, no al
instalar, que es la peor forma de romperse. Y el efecto era total: el broker no
conectaba, **las 16 tareas periódicas no arrancaban** y `/api/health/` quedaba en
`degraded`. No hay fichero de bloqueo y CI hace `pip install -r requirements.txt`
en limpio, así que **CI estaba roto por lo mismo**, y un despliegue también lo
habría estado.

Arreglo: `kombu==5.3.7`, contemporánea de celery 5.4.0 y compatible con el
`redis-py` fijado.

### Por qué 2.298 tests no lo vieron

Porque **ninguno abría una conexión real al broker**. El resto de la suite usa
`CELERY_TASK_ALWAYS_EAGER` o parchea las tareas, así que el broker podía estar
muerto sin que se notara en ningún sitio salvo en el endpoint de salud — que lo
detectó por casualidad, al comprobar sus componentes.

### Dos tests de regresión que NO servían

Escribí primero dos comprobaciones que parecían buenas y no valían nada. Lo supe
porque **reinstalé la versión rota para verlas fallar**, en vez de suponer que lo
harían:

| test | con kombu 5.7.0 (rota) | por qué no servía |
|---|---|---|
| leer el mínimo de redis-py que declara kombu | **se saltaba** | ninguna de las dos versiones lo expone con ese nombre |
| resolver el transporte (`Connection.transport`) | **pasaba** | `VersionMismatch` no salta al construir el transporte, sino al conectar |

Un test de regresión que no atrapa la regresión es **peor que ninguno**, porque da
por cubierto un hueco que sigue abierto.

### El que sí sirve

Intentar la conexión de verdad y **separar los dos motivos de fallo**: que Redis
no esté levantado es un problema del entorno y se salta; que kombu rechace la
versión de `redis-py` es un fallo de dependencias que viaja al despliegue, y ese
se declara siempre.

Verificado en los dos sentidos: **2 fallos con kombu 5.7.0, 4 pases con 5.3.7**.

```bash
pytest tests/unit/test_broker_connectivity.py   # 4 tests · el broker conecta
```

La lección general, que vale más que el arreglo: **sin fichero de bloqueo, un pin
suelto en una dependencia transitiva es una bomba con fecha de activación**, y la
fecha la pone el día en que alguien instale en limpio.

---

## 1.349.0 · Dos módulos para la misma pregunta: consolidación

### El defecto

La versión 1.348.0 dejó el repositorio con **dos implementaciones del techo de
capacidad**, hechas en paralelo y con nombres que se confunden:

| | `capacity_alpha` | `alpha_capacity` |
|---|---|---|
| objeto | una **estrategia**, desde su backtest | una **cartera de factores**, desde el panel |
| rotación | la real negociada | medida sobre la pertenencia al quintil |
| liquidez | un ADV | **uno por pata** |
| incertidumbre del alfa | **techo prudente** con el extremo inferior al 95 % | solo documentada |
| cableado | endpoint + frontend | solo comando |

Las dos resolvían la misma aritmética. Mantenerlas separadas no era una opción
defendible: dos módulos cuyos nombres son anagramas el uno del otro es una trampa
para quien venga después, y la duplicación de la fórmula garantiza que un día se
arregle un fallo en una y no en la otra.

### Lo que decidió cuál sobrevive

No la antigüedad ni la autoría, sino **qué le falta a cada una**:

- `capacity_alpha` tenía lo que no se puede improvisar: el **techo prudente**, que
  resuelve con un número la incertidumbre que la otra solo describía en prosa. El
  techo depende del *cuadrado* del alfa, así que un alfa con t = 2,1 puede tener un
  techo cuatro veces menor en el extremo inferior de su intervalo. Documentarlo no
  es lo mismo que calcularlo.
- `alpha_capacity` tenía el **coste por pata**, que es la tesis entera: el alfa de
  los factores de tamaño vive en los activos pequeños y el peaje también.

Así que sobrevive `capacity_alpha` **con el coste por pata dentro**.

### La prueba que autorizaba el refactor

La generalización a N patas tenía que reproducir **exactamente** la forma cerrada
que ya estaba en producción y cableada al frontend. Con una pata de peso 1:

```
K = T·γ·σ·√(f/ADV)   →   A* = (α/K)² = (ADV/f)·(α/(T·γ·σ))²
```

que es la fórmula original. Verificado sobre cuatro casos de parámetros muy
distintos: **peor diferencia relativa 2,3·10⁻¹⁶**, un ULP. El camino en producción
no cambió ni un decimal, y hay un test parametrizado que lo fija para siempre.

Ahora hay **una sola aritmética** en el módulo: `_ceiling` ya no tiene fórmula
propia, construye una pata y pasa por el coeficiente.

### Lo que quedó

```
src/core/domain/services/capacity_alpha.py
    Leg, leg_cost_coefficient, leg_execution_ceiling   ← coste por pata
    net_alpha_curve(...)        ← una estrategia (sin cambios de comportamiento)
    portfolio_capacity(...)     ← N patas, misma aritmética
    legs_from_panel(...)        ← ADV, volatilidad y rotación medidos del panel
```

Un comando con dos modos que **no se pueden mezclar**:

```bash
python manage.py capacity_alpha --strategy 12            # una estrategia
python manage.py capacity_alpha --portfolio size --alpha 30   # cartera de factores
```

`--alpha` solo existe en el modo cartera, y pasarlo con `--strategy` se rechaza:
una estrategia trae su alfa medido, y sustituirlo por uno supuesto produciría una
cifra que parece medida y no lo es. En el modo cartera el alfa hipotética va sin
`t`, así que **no hay techo prudente** y la salida lo dice en vez de fingir uno —
que sería la peor clase de cifra: la que parece prudente sin serlo.

Retirados: `alpha_capacity.py`, su comando, su test de integración y su nota
metodológica duplicada. El test unitario se **migró**, no se borró.

```bash
pytest tests/unit/domain/test_capacity_alpha_legs.py     # 41 tests · N patas
pytest tests/integration/test_capacity_alpha_portfolio.py # 14 tests · el modo cartera
```

### La lección

Dos sesiones trabajando sobre la misma rama produjeron la misma funcionalidad el
mismo día. El coste no fue el trabajo repetido —ambas versiones tenían algo que a
la otra le faltaba, y consolidarlas dio algo mejor que cualquiera de las dos— sino
que **durante unas horas el repositorio tuvo dos respuestas a la misma pregunta**,
que es exactamente lo que un motor de grado institucional no se puede permitir.

---

## 1.350.0 · El libro de incidentes: desde cuándo, no solo si falla ahora

### El hueco, medido y no supuesto

Al auditar la observabilidad lo primero fue comprobar qué había de verdad, y
resultó que **más de lo que yo había dicho antes**. `LiveOrderRecord` audita
*todo* intento de orden real —enviada, fallida, bloqueada por el OMS— con su
motivo, su clave de idempotencia y un estado `pending` que significa
explícitamente «resultado desconocido: el proceso murió entre el envío y la
confirmación». Eso ya es de grado institucional.

El hueco era otro, más estrecho y más concreto: **lo que se rompe fuera de una
orden no dejaba rastro ninguno**. Y se midió de la peor manera posible, con el
incidente de kombu de 1.348.0:

- el broker de Celery estuvo caído por un conflicto de dependencias;
- `/api/health/` lo reportaba como `degraded` **en cada llamada**;
- las 16 tareas periódicas no arrancaban;
- y **no quedó constancia de nada**, porque el endpoint decía el estado del
  instante y escribía cero.

Quien no llamara a la salud en ese momento no se enteraba nunca. Con capital real
eso no es un detalle operativo: si la tarea de precios deja de correr, cada señal
se calcula sobre datos viejos y el sistema **sigue pareciendo sano**. No hay
excepción que registrar — simplemente deja de pasar nada.

### Lo que añade sobre un log

205 llamadas a `logger.` que van a la consola no responden la pregunta que
importa, que no es «¿falla ahora?» sino **«¿desde cuándo, y cuánto duró?»**. Por
eso el modelo tiene `first_seen_at`, `last_seen_at` y `resolved_at`: el hecho útil
es *«el broker estuvo caído de 13:40 a 15:02»*, no *«el broker está caído»*.

Cerrar es tan importante como abrir. Sin `resolve`, el libro diría que el broker
sigue caído para siempre, y una incidencia que nadie cierra es ruido con fecha. Por
eso el sondeo de salud **registra y resuelve en la misma pasada**.

### Las tres reglas, y por qué cada una

**1. Anotar un problema no puede crear otro.** `record` se traga sus propios
errores y devuelve `None`. No es tragarse errores de negocio: es que un libro de
incidentes que rompe el camino principal es peor que no tenerlo.

**2. Agrupar por huella.** Una tarea que falla cada 15 minutos serían 96 filas al
día, y un libro inundado es un libro que nadie lee — que es exactamente el fallo
que esto corrige, repetido en otra forma. La huella se construye con la *clase* del
problema y su origen, **nunca con el texto del error**: dos fallos iguales con
mensajes que difieren en un timestamp serían dos incidencias y volveríamos al
mismo sitio.

**3. Acotar la escritura.** Los healthchecks del contenedor llaman cada pocos
segundos. El contador se refresca como mucho una vez por minuto.

### Dos fallos propios que los tests atraparon

Ninguno de los dos lo encontré razonando; los encontró el test al correr.

**El endpoint de salud devolvía 500 si fallaba el registro.** `incidents.record`
tiene su propio `try`, así que «no puede pasar» — hasta que un refactor lo quite, o
falle el import. Y este endpoint es el que **Railway y Docker usan para decidir si
el contenedor sigue vivo**: un 500 ahí no es una página de error, es un bucle de
reinicio. La defensa se puso en los dos sitios, a propósito, y hay un test que
fuerza el fallo del registrador y exige un 200.

**El freno de escritura solo se armaba al refrescar, no al crear.** La llamada
inmediatamente siguiente a abrir una incidencia encontraba el freno libre y
escribía un UPDATE que no aportaba nada sobre algo recién abierto: cada incidencia
costaba el doble de escrituras. Verificado: **1 escritura para 4 sondeos**.

### La costura para un APM, declarada y vacía a propósito

`_forward_to_apm` existe y no hace nada. No es un hueco por pereza: es el punto
único por el que entrará Sentry, declarado ahora para que integrarlo sea cambiar
*una función* y no buscar los sitios donde se registran incidencias. Se deja sin
implementar porque **no se puede verificar sin red**, y cablear a ciegas una
llamada externa en el camino de la ejecución real es precisamente la clase de cosa
que este módulo existe para evitar.

### Comprobación de punta a punta

Reproduciendo el fallo real de kombu (`VersionMismatch` en `ensure_connection`):

```
severidad ....... critical
abierta ......... 04:08:34
cerrada ......... 04:08:36
escrituras ...... 1 para 4 sondeos (el freno)
sigue abierta ... False
```

`critical` y no `degraded` porque sin broker no corren las tareas periódicas: el
motor sirve señales sobre datos que ya no se refrescan, y eso o cuesta dinero o
impide ganarlo.

```bash
pytest tests/integration/test_incidents.py    # 23 tests
GET /api/incidents/        # abiertas; ?all=1 añade las cerradas y la cronología
```

---

## 1.351.0 · Dos fallos en la aritmética del dinero, encontrados midiendo

### Por dónde se empieza: medir, no cubrir

El punto pendiente era «tests de frontend donde se toca el dinero», y lo primero
fue acotar qué es eso de verdad. De 129 componentes, 91 no tienen test — pero
esa cifra no dice nada útil. Cruzando los ficheros que tocan ejecución real
(`live_enabled`, `placeOrder`, `client_order_id`, kill switch) resultaron **ocho**,
y de esos solo **dos** sin test: `TradingPage.tsx` y `PortfolioPage.tsx`, que son
justamente los dos más grandes.

Con eso el trabajo deja de ser «subir cobertura» y pasa a ser «mirar las dos
pantallas desde las que se mueve capital». La cobertura es consecuencia, no
objetivo.

### Fallo 1 · La guarda del botón de enviar orden no validaba nada

`TradingPage` es la única superficie desde la que una persona manda una orden al
mercado con su propio dinero. La condición que gobernaba el botón era:

```ts
disabled={busy || !amount || (orderType === 'limit' && !price)}
```

Sobre una cadena, `!amount` solo descarta la vacía. Medido con la expresión
exacta:

| importe escrito | ¿botón activo? | lo que se enviaba |
|---|---|---|
| `""` | no | — |
| `"0"` | **sí** | `0` |
| `"-5"` | **sí** | **`-5`** |
| `"abc"` | **sí** | `NaN` → `null` en JSON |
| `"Infinity"` | **sí** | `Infinity` → `null` |

El `type="number"` del input hace improbable la fila de `"abc"` en un navegador
real, pero **`min="0"` no bloquea el valor enlazado**: solo marca el campo como
inválido. Un importe negativo era alcanzable escribiéndolo, y el diálogo de
confirmación —que compone su texto con `amount` sin tocar— llegaba a decir
**«Comprar -5 BTC»** justo antes del botón de enviar.

Que el backend lo rechace después no es excusa: una interfaz que ofrece enviar
una orden imposible ya ha fallado.

### El hallazgo que no salió de razonar, sino de un test rojo

La primera corrección validaba con `Number` mientras el envío seguía usando
`Number.parseFloat`. Un test sobre `"0x10"` se puso rojo y destapó que **los dos
parseos de JavaScript no coinciden**:

```
Number('0x10')   = 16      parseFloat('0x10')  = 0
Number('12abc')  = NaN     parseFloat('12abc') = 12
```

Es decir: la validación aprobaba 16 y se enviaba 0. Dos parseos distintos sobre
el mismo campo, en la pantalla que manda dinero real, es exactamente la clase de
divergencia que cuesta una orden equivocada.

La corrección es estructural: `parseOrder` devuelve **también los números ya
convertidos**, y el envío usa esos. Hay un test que recorre varias entradas y
exige que `orderProblem` y `parseOrder` nunca discrepen. Se unifica en `Number`
y no en `parseFloat` porque `Number` es estricto: `parseFloat('12abc')` devolvería
12 ante una errata, sin avisar.

Además, el botón ahora dice **por qué** no se puede enviar. Un botón gris sin
explicación es la peor forma de decir que no.

### Fallo 2 · El botón del 100 % no cerraba la posición entera

En `PortfolioPage`, los botones de cierre parcial calculaban:

```ts
close_quantity: Number.parseFloat((openQty * pct / 100).toFixed(10))
```

Con cantidades de cripto —8 decimales de serie, a veces más— eso rompía por los
dos lados a la vez:

| cantidad abierta | el 100 % daba | consecuencia |
|---|---|---|
| `0.123456789123` | `0.1234567891` | **2,3·10⁻¹¹ de polvo** sin cerrar |
| `0.000000123456789` | `1.235e-7` | **más de lo abierto** |

En el primer caso, como `isFullClose` compara `close_quantity >= openQty`, el
cierre se trataba de **parcial** y la posición quedaba abierta con un resto que ya
no se podía cerrar. En el segundo, la validación `close_quantity > openQty`
rechazaba la operación con «No puedes cerrar más de …» **inmediatamente después de
pulsar el botón del 100 %**: la interfaz bloqueaba su propio botón.

La corrección parte de una observación simple: **el 100 % de lo abierto es lo
abierto**. Se devuelve `openQty` tal cual, sin multiplicar ni redondear, porque la
multiplicación es por donde entra el error. Los porcentajes intermedios sí
necesitan redondeo, pero van acotados con `Math.min` para que ninguno pueda pedir
más de lo que hay.

### Lo que no se tocó, y por qué

`ConfirmDialog` acepta `isLoading` para deshabilitar su propio botón mientras la
orden está en vuelo, y no se le estaba pasando: el afordance existía sin usarse.
Ahora recibe `busy`. No se afirma que esto evitara una orden duplicada —React
cierra el diálogo tras el primer clic—, pero sí que cada llamada a `placeOrder`
genera su **propio** `client_order_id`, así que la idempotencia del backend
protege del reintento de una misma petición, no de dos envíos distintos.

```bash
npx vitest run src/pages/TradingPage.test.tsx    # 23 tests
npx vitest run src/pages/PortfolioPage.test.tsx  # 11 tests
```

Suite de frontend: 324 tests en 51 ficheros, `tsc --noEmit` y `eslint` limpios.

---

## 1.352.0 · Partir views.py sin tocar una línea de lógica

### Por qué importa, y por qué no es estético

`views.py` tenía 4.042 líneas, 123 vistas y una cabecera de 163 líneas de imports
que ninguna vista usa entera. El coste no es la estética: **en esta misma sesión,
dos ramas tocando ese fichero a la vez produjeron un merge con conflictos**. Un
fichero que todo el mundo tiene que tocar es un punto de contención garantizado,
y con capital real lo que se paga es la lentitud y el riesgo de cada cambio.

La convención ya existía en el propio código. `capacity_views.py` lo dice en su
docstring: *«Las vistas nuevas nacen en su propio módulo por contexto»*. Esto es
ese mismo corte aplicado hacia atrás, no una norma nueva.

### Lo que hace seguro un refactor de 4.000 líneas

Tres medidas antes de mover nada:

**1. Medir quién depende.** Solo `urls.py` importa las vistas, y lo hace como
`views.XxxView`. Ningún test importa nombres directamente: todos pasan por URL.
Eso reduce la superficie de rotura a un único fichero.

**2. Sacar los rangos del AST, no a ojo.** En un fichero de 4.000 líneas, contar
líneas a mano es cómo se pierde el final de una clase. Los límites de cada clase
salen de `ast`, y un comprobante verifica que el bloque es contiguo —que entre
clase y clase solo hay comentarios o blancos— antes de permitir el corte.

**3. Deducir los imports, no copiarlos.** Cada módulo nuevo recorre los nombres
que su bloque usa de verdad y se queda con esos, **con sus alias**. Copiar la
cabecera entera habría trasladado el problema.

### El verificador, que es la pieza que de verdad autoriza el cambio

Un traslado verbatim tiene una propiedad comprobable: **cada clase tiene que salir
byte a byte idéntica a como entró**. El verificador extrae el código fuente de
cada clase del fichero original y del nuevo con `ast.get_source_segment` y los
compara.

```
auth_views.py     17 clases comparadas · con diferencias: 0
onchain_views.py  23 clases comparadas · con diferencias: 0
```

Sin esa comprobación, «no he cambiado nada» es una afirmación de confianza. Con
ella, es un hecho.

### El fallo que atrapó, y que habría llegado a producción

Al generar la cabecera de `auth_views.py` normalicé dos imports con alias:

```python
send_verification_email as send_verification_email_task
```

quedó como `send_verification_email`, mientras el código seguía llamando
`send_verification_email_task`. Eso es un **`NameError` en el registro de usuario
y en la recuperación de contraseña** — dos de los caminos más usados de la
aplicación. Lo detectó el comprobante de imports huérfanos, que señaló dos
importados y no usados donde no debía haber ninguno.

La lección es la que ya aparece en otros puntos de este documento: en un traslado
verbatim, **cualquier «mejora» de paso es una vía de entrada para un fallo**. Los
alias se restauraron tal cual estaban.

### Hallazgo preexistente

Comparando contra el fichero original, **cinco imports ya estaban muertos antes
del corte**: `LoginInputDTO`, `OnChainMetricPointSerializer`,
`PasswordResetRequestDTO`, `RequestPasswordResetUseCase` y
`SendVerificationEmailUseCase`. No los dejó este refactor; estaban ahí. Se
eliminan ahora, y se anotan como lo que son: código muerto que nadie había visto
porque nadie lee 163 líneas de imports.

### Resultado

| | antes | después |
|---|---|---|
| `views.py` | 4.042 líneas, 123 clases | **2.808 líneas, 83 clases** |
| `auth_views.py` | — | 712 líneas, 17 clases |
| `onchain_views.py` | — | 586 líneas, 23 clases |
| imports huérfanos | 5 | **0** |

Quedan siete dominios por sacar (mercado, estrategias, portfolio, trading,
alertas, analítica de ejecución, infraestructura). El procedimiento es el de
arriba y está probado; cada corte siguiente es mecánico y verificable igual.

Verificación: `manage.py check` limpio, 264 rutas resuelven, y la suite completa
en verde.

---

## 1.353.0 · Tres cortes más: el dinero, el embudo y el coste

Continuación de 1.352.0 con el mismo procedimiento, ya probado: rangos del AST,
imports deducidos de los nombres que cada bloque usa de verdad —con sus alias—, y
un verificador que exige que cada clase salga **byte a byte idéntica** a como
entró.

### Qué se sacó, y por qué esos tres

**`trading_views.py` · 5 vistas, 173 líneas.** La superficie desde la que sale
dinero de verdad: conectar un exchange con claves API, consultar saldo, mandar una
orden al mercado, cancelarla. Vivía en medio de `views.py`, entre el generador de
estrategias y la ficha de un activo, sin nada que la distinguiera de un endpoint de
lectura. Aislarla no cambia su comportamiento; cambia quién la encuentra. El
fichero que toca el capital no debería requerir buscar la línea 1.726 de cuatro mil.

**`strategy_views.py` · 21 vistas, 782 líneas.** El bloque va junto porque es un
**embudo, no una lista**: una estrategia se genera, se valida con walk forward y
Monte Carlo, se guarda si pasa el gating, se incuba en papel, y solo entonces puede
promocionarse a real. La puerta del final —el 409 que detalla qué requisito falta y
cuánto queda— solo se entiende junto a todo lo que la precede.

**`execution_views.py` · 11 vistas, 413 líneas.** Todas miden lo mismo desde
ángulos distintos: **la diferencia entre el retorno de un backtest y el que se
cobra de verdad**. Coste de impacto, hora a la que se cruza, régimen en el que la
señal se calculó, correlación con lo que ya hay en cartera. `MethodologyView` entra
aquí a propósito: publica los supuestos de esos cálculos, y una cifra de coste sin
sus supuestos al lado no es auditable.

### Resultado acumulado

| módulo | líneas | vistas |
|---|---|---|
| `views.py` | **1.549** (era 4.042) | **46** (eran 123) |
| `strategy_views.py` | 782 | 21 |
| `auth_views.py` | 712 | 17 |
| `onchain_views.py` | 586 | 23 |
| `execution_views.py` | 413 | 11 |
| `admin_views.py` | 225 | — |
| `trading_views.py` | 173 | 5 |
| `capacity_views.py` | 49 | 1 |

`views.py` ha bajado un **62 %**. Las 77 clases trasladadas en total se
verificaron idénticas una a una, y las 264 rutas con nombre siguen resolviendo.

### Lo que queda, y una decisión de orden

Queda un bloque contiguo (cartera, posiciones, alertas y vigilancia, 15 vistas) y
un resto de mercado y análisis que no es contiguo. El bloque pendiente **no se
metió en este mismo paso a propósito**: la suite completa tarda 22 minutos y estaba
corriendo contra este árbol. Editar código mientras corre invalida el resultado, y
un refactor sin su verificación no vale para nada. Va en el paso siguiente, con su
propia comprobación.

---

## 1.354.0 · Lo que se posee y lo que se vigila: el último corte contiguo

### Una decisión de nombres que no es cosmética

El bloque que quedaba —cartera, operaciones, posiciones, alertas, alertas
cuantitativas y listas de vigilancia— era contiguo y cabía en un solo módulo. No
se hizo así.

En `views.py` esas vistas estaban **entrelazadas**: cartera, alertas, posiciones,
vigilancia, alertas cuantitativas, en ese orden. Ese orden no responde a ningún
criterio; es la secuencia en la que se fueron añadiendo a lo largo de meses. Un
módulo que las juntara porque «están seguidas» habría convertido un accidente
histórico en estructura.

Son dos cosas, y se separan en dos:

- **`portfolio_views.py`** — lo que el usuario **posee**: cartera y su riesgo,
  histórico de operaciones, y el modelo explícito de posiciones (abrir, ampliar,
  cerrar parcial o totalmente).
- **`alert_views.py`** — lo que el usuario **vigila**: alertas de precio, alertas
  cuantitativas con su historial de disparos, y la lista de activos seguidos.

La diferencia no es nominal: **cerrar una posición mueve dinero; que salte una
alerta solo manda un aviso**. Juntarlas en un módulo invita a tratarlas con el
mismo cuidado, y una de las dos merece bastante más.

### Lo que costó hacerlo bien

Separarlas exigía extraer clases **no contiguas**, que el procedimiento de 1.352.0
no cubría. La extensión extrae cada clase por su propio rango del AST, incluyendo
sus decoradores —`ClassDef.lineno` apunta a la palabra `class`, no al decorador, y
olvidarlo habría dejado decoradores huérfanos pegados a la clase siguiente—.

Se pierden los comentarios de sección que había entre las clases. Es una pérdida
cosmética y renacen como la estructura de los módulos nuevos; la lógica no se toca,
y el verificador lo demuestra como siempre:

```
portfolio_views.py  8 clases comparadas · con diferencias: 0
alert_views.py      8 clases comparadas · con diferencias: 0
```

Tras el corte quedaron cuatro comentarios de sección (`# ── Portfolio Views ──`,
`# ── Alerts Views ──`, `# ── Positions ──`, `# ── Watchlist ──`) apuntando a
clases que ya no estaban: cabeceras sobre el vacío. Se eliminaron tras comprobar
por programa que no quedaba código entre ellas.

### Resultado final del refactor

| módulo | líneas | vistas |
|---|---|---|
| `views.py` | **1.025** (era 4.042) | **30** (eran 123) |
| `strategy_views.py` | 782 | 21 |
| `auth_views.py` | 712 | 17 |
| `onchain_views.py` | 586 | 23 |
| `execution_views.py` | 413 | 11 |
| `portfolio_views.py` | 326 | 8 |
| `alert_views.py` | 252 | 8 |
| `admin_views.py` | 225 | — |
| `trading_views.py` | 173 | 5 |
| `capacity_views.py` | 49 | 1 |

**`views.py` ha bajado un 75 %**, de 4.042 líneas a 1.025, y de 123 vistas a 30.
Las **93 clases trasladadas** se verificaron idénticas byte a byte, una a una, y
las 264 rutas con nombre siguen resolviendo en los cuatro cortes.

Lo que queda en `views.py` es coherente: salud e incidentes, activos y sus velas,
análisis técnico y predicción, inteligencia de mercado, noticias, notificaciones y
push. Es el único bloque que no se partió más porque **no es contiguo y no lo pedía
ningún problema medido** — y partir por partir es como se rompe un refactor que
hasta aquí no ha cambiado ni una línea de lógica.
