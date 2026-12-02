# Rendimiento
orden: 1
resumen: Cómo comparar computadores de forma justa: tiempo de CPU, CPI, ley de Amdahl, benchmarks y energía.
claves: rendimiento, CPI, tiempo de CPU, frecuencia, Amdahl, speedup, benchmark, energía, potencia

## Rendimiento, latencia y throughput
claves: qué es el rendimiento, latencia, throughput, productividad
El rendimiento siempre se mide para una carga de trabajo concreta: no existe «el computador más rápido» en abstracto. La **latencia** es lo que tarda una tarea; el **throughput** (productividad) es cuántas tareas se completan por unidad de tiempo. Mejorar una no garantiza mejorar la otra.

**Ejemplo (apuntes):** un servidor pasa de 100 a 140 peticiones/s pero cada petición sigue tardando 20 ms: mejora el throughput un 40 % y la latencia no cambia.

**Error habitual:** dar una cifra de rendimiento sin decir qué trabajo, qué magnitud y en qué condiciones se ha medido.
Fuente: ALUD · Apuntes Rendimiento (I. Angulo, 2026), apartados 1.1-1.2, págs. 4-5

## Tiempo transcurrido y tiempo de CPU
claves: tiempo de pared, tiempo transcurrido, tiempo de usuario y de sistema, tiempo de ejecución, cuánto tarda un programa
El tiempo transcurrido (de pared) es todo lo que percibe el usuario: CPU, esperas de E/S y otros procesos. El tiempo de CPU es solo el que el procesador dedica al programa: `T_CPU = T_usuario + T_sistema`. Para evaluar el procesador suele interesar el tiempo de CPU; para la experiencia del usuario, el transcurrido. Hay que decir cuál se usa.
Fuente: ALUD · Apuntes Rendimiento, apartado 1.3, pág. 5

## Rendimiento relativo
claves: comparar rendimiento, cuánto más rápido, porcentaje más rápido
Para una tarea fija, el rendimiento es el inverso del tiempo: `Rend(A) / Rend(B) = T_B / T_A`.

**Ejemplo (apuntes):** A tarda 10 s y B 15 s. A tiene 15/10 = 1,5 veces el rendimiento de B (un 50 % más), y tarda (15 − 10)/15 = 33,3 % menos.

**Error habitual:** pensar que «50 % más rápido» significa «tarda un 50 % menos». Los porcentajes de tiempo y de rendimiento usan denominadores distintos.
Fuente: ALUD · Apuntes Rendimiento, apartado 1.4, págs. 5-6

## Tiempo de CPU: la ecuación fundamental
claves: cómo se calcula el tiempo de CPU, ecuación del tiempo de CPU, IC, frecuencia de reloj, periodo
El tiempo de CPU depende de tres factores: `T_CPU = IC × CPI × T_ciclo = IC × CPI / f`. IC es el número de instrucciones ejecutadas, CPI los ciclos medios por instrucción y f la frecuencia del reloj (`f = 1 / T_ciclo`).

El IC depende del algoritmo, el compilador y el repertorio de instrucciones (cuenta instrucciones ejecutadas, no líneas de código). El CPI depende de la microarquitectura, las dependencias, la predicción y las cachés. La frecuencia depende de la tecnología, el pipeline y los límites térmicos.

**Idea clave:** una mejora casi nunca cambia un solo factor; hay que recalcular el tiempo total.
Fuente: ALUD · Apuntes Rendimiento, apartados 2.1-2.2, págs. 6-7

## CPI medio ponderado
claves: qué es el CPI, ciclos por instrucción, CPI medio, mezcla de instrucciones
Si hay varias clases de instrucciones, el CPI medio es una media ponderada por la frecuencia de cada clase: `CPI = Σ p_i × CPI_i`, con `p_i = IC_i / IC`.

**Ejemplo (apuntes):** 2·10⁹ instrucciones; 50 % con CPI 1, 30 % con CPI 2 y 20 % con CPI 4, a 3,8 GHz. CPI = 0,5·1 + 0,3·2 + 0,2·4 = 1,9 y `T = 2·10⁹ × 1,9 / 3,8·10⁹ = 1 s`. Ese 20 % de instrucciones aporta el 42,1 % de los ciclos.

**Error habitual:** hacer la media simple (1 + 2 + 4)/3, como si todas las clases aparecieran igual de a menudo.
Fuente: ALUD · Apuntes Rendimiento, apartado 2.3, pág. 7

## Comparar procesadores: la trampa de los GHz
claves: más GHz, más frecuencia no es más rápido, comparar procesadores
Más frecuencia no significa automáticamente menos tiempo: hay que calcular el tiempo con los tres factores.

**Ejemplo (apuntes):** A: IC = 1,2·10⁹, CPI = 1,4, 3 GHz → 0,56 s. B: IC = 1,0·10⁹, CPI = 1,8, 3,6 GHz → 0,50 s. B es un 12 % más rápido aunque su CPI sea peor.

**Receta:** escribir `T = IC × CPI / f`, homogeneizar unidades, calcular el tiempo de cada alternativa y comparar invirtiendo los tiempos.
Fuente: ALUD · Apuntes Rendimiento, apartado 2.4, págs. 7-8

## Benchmarks y media geométrica
claves: benchmark, SPEC, media geométrica
Un benchmark es un experimento: debe fijar la carga, la métrica, el hardware, el compilador, las repeticiones y las condiciones (temperatura, potencia). Debe ser representativo, reproducible y difícil de manipular. Para resumir cocientes normalizados `r_i = T_ref,i / T_sistema,i` se usa la media geométrica `G = (Π r_i)^(1/n)`.

**Ejemplo (apuntes):** cocientes 1,20; 0,80; 1,50 y 1,00 → G = 1,44^(1/4) ≈ 1,095, un 9,5 % mejor que la referencia… aunque un programa empeora un 20 %.

**Error habitual:** usar la media aritmética con cocientes o esconder la dispersión detrás de una sola cifra. En SPEC CPU, *speed* mide latencia y *rate* throughput; *base* y *peak* difieren en las opciones de compilación.
Fuente: ALUD · Apuntes Rendimiento, apartados 3.1-3.3, págs. 8-9

## Ley de Amdahl
claves: qué dice la ley de Amdahl, speedup, aceleración, fracción mejorada
Si una fracción f del tiempo original se acelera s veces y el resto no cambia: `Speedup = 1 / ((1 − f) + f / s)`. El límite, con s infinito, es `1 / (1 − f)`: la parte no mejorada se convierte en el cuello de botella.

**Ejemplo (apuntes):** f = 0,80 y s = 4 → T_nuevo = 0,20 + 0,20 = 0,40 → speedup 2,5. Con f = 0,90 nunca se pasa de 10×.

**Error habitual:** tomar f como fracción del código o del tiempo nuevo. Es una fracción del **tiempo original**.
Fuente: ALUD · Apuntes Rendimiento, apartados 4.1-4.2, págs. 10-11

## Mejorar el caso común
claves: caso común, qué optimizar primero
Una aceleración local enorme sirve de poco si afecta a poco tiempo. Conviene optimizar lo que más pesa.

**Ejemplo (apuntes):** acelerar 2× el 60 % del tiempo da 1,429 (42,9 % mejor); acelerar 10× el 10 % da solo 1,099 (9,9 % mejor).

**Error habitual:** comparar 2× con 10× sin ponderar por la fracción de tiempo afectada.
Fuente: ALUD · Apuntes Rendimiento, apartado 4.3, pág. 11

## Potencia y energía
claves: potencia, energía, julios, vatios, DVFS, consumo
La energía es la cantidad total consumida (julios); la potencia es el ritmo al que se consume (vatios): `E = P × t` si la potencia es constante. La potencia dinámica CMOS es `P_dyn = C_eff × V² × f`: la tensión va al cuadrado, por eso bajarla ahorra mucho. Con DVFS (ajuste dinámico de tensión y frecuencia), si la tarea depende de la CPU, la energía dinámica cambia como `(V2/V1)²`.

**Ejemplo (apuntes):** 50 W durante 2 s = 100 J; 35 W durante 2,6 s = 91 J. B consume un 30 % menos de potencia pero solo un 9 % menos de energía.

**Error habitual:** confundir bajar la potencia con bajar la energía y olvidar que la tarea dura más.
Fuente: ALUD · Apuntes Rendimiento, apartados 5.1-5.5, págs. 12-15

## Límites del escalado y multicore
claves: ley de Moore, escalado de Dennard, dark silicon, multinúcleo
La ley de Moore habla del número de transistores, no de la frecuencia. El escalado de Dennard (bajar dimensiones y tensión a la vez) dejó de funcionar porque la tensión no podía seguir bajando: aparecieron las fugas, la temperatura y la «pared de potencia». Por eso se pasó a varios núcleos, aceleradores y *dark silicon* (transistores que no pueden estar activos a la vez). Más núcleos dan más throughput, pero no aceleran gratis: lo limitan Amdahl, la comunicación y la sincronización.
Fuente: ALUD · Apuntes Rendimiento, apartados 6.1-6.6, págs. 16-18

## Preguntas de repaso
- ¿Qué diferencia hay entre latencia y throughput?
- ¿Qué diferencia hay entre tiempo transcurrido y tiempo de CPU?
- Un programa pasa de 20 s a 16 s. ¿Cuánto baja el tiempo y cuánto sube el rendimiento?
- ¿Cuál es la ecuación del tiempo de CPU y qué significa cada factor?
- ¿Cómo se calcula el CPI medio cuando hay varias clases de instrucciones?
- ¿Por qué un procesador con más GHz puede ser más lento?
- ¿Por qué se usa la media geométrica para resumir un benchmark?
- ¿Qué dice la ley de Amdahl?
- Si se acelera 5 veces una parte que ocupa el 40 % del tiempo, ¿cuál es el speedup?
- ¿Qué significa mejorar el caso común?
- ¿Qué diferencia hay entre potencia y energía?
- ¿Por qué dejó de funcionar el escalado de Dennard?
