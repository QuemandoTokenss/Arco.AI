# Memoria caché
orden: 2
resumen: Por qué funciona la caché, cómo se divide una dirección, correspondencia, escrituras y AMAT.
claves: caché, hit, miss, bloque, línea, localidad, AMAT, correspondencia, write-back

## Para qué sirve la caché
claves: qué es la caché, cómo funciona la caché, jerarquía de memoria, RAM, memoria principal, DRAM
El procesador pide datos mucho más deprisa de lo que la memoria principal (DRAM) puede responder. La caché es una memoria pequeña y rápida (SRAM) que guarda copias de los bloques que se usan ahora. No hace más rápida la DRAM: reduce cuántas veces hay que esperarla.

La memoria se organiza en jerarquía: registros, cachés L1-L2-L3, DRAM y almacenamiento. Cuanto más arriba, menos latencia y más coste por bit; cuanto más abajo, más capacidad. La jerarquía funciona si los niveles de arriba ya tienen lo que el programa va a necesitar pronto, y eso es posible gracias a la localidad.
Fuente: ALUD · Memoria Caché - Generalidades (Bloque 1), diapositivas 2-4

## Localidad temporal y espacial
claves: localidad, localidad temporal, localidad espacial, conjunto de trabajo
La jerarquía funciona gracias a la localidad. **Temporal:** lo que se ha usado hace poco probablemente se vuelva a usar pronto (un bucle repite las mismas instrucciones). **Espacial:** si se usa una dirección, probablemente se usen las cercanas (un vector recorrido en orden). El **conjunto de trabajo** son los bloques distintos usados en una ventana de tiempo: si cabe en la caché hay muchos aciertos.
Fuente: ALUD · Memoria Caché - Generalidades (Bloque 1), diapositivas 4-5

## Bloques, aciertos y fallos
claves: qué es un hit, qué es un miss, acierto, fallo de caché, tasa de aciertos, bloque
En una lectura, el **hit** (acierto) exige dos condiciones: línea válida (V = 1) **y** etiqueta coincidente. Si la línea es inválida (V = 0) **o** su etiqueta no coincide, esa línea no da un acierto. Si ninguna línea candidata da un acierto, hay **miss** (fallo) en esa caché: se trae el bloque completo del siguiente nivel y se devuelve el dato. Una línea inválida (V = 0) falla aunque su etiqueta coincida.

**Ejemplo (apuntes):** bloques de 64 B y datos `double` de 8 B: caben 8 por bloque. Recorrido secuencial de A[0..7]: 1 fallo y 7 aciertos (87,5 %). Si se salta de 64 en 64 bytes: 8 fallos y 0 aciertos.

**Error habitual:** pensar que el resultado depende solo del hardware: el patrón de acceso del programa cambia por completo la tasa de aciertos.
Fuente: ALUD · Memoria Caché - Generalidades (Bloque 1), diapositivas 6-9 y 12-13

## Anatomía de una línea
claves: línea de caché, bit de validez, bit sucio, dirty
Cada línea guarda: bit **V** (válida: contiene un bloque utilizable), bit **D** (sucia: los datos difieren del nivel inferior), la **etiqueta** (qué bloque es) y los B bytes del bloque. Cuando hay que expulsar una línea (víctima), si está limpia se descarta; si está sucia, primero se escribe en el nivel inferior.
Fuente: ALUD · Memoria Caché - Generalidades (Bloque 1), diapositivas 10-11

## Partes de una dirección: etiqueta, índice y offset
claves: bits de offset, desplazamiento, bits de índice, bits de etiqueta, tag, dividir la dirección
La caché divide la dirección en tres campos. El **offset** elige el byte dentro del bloque: `bits de offset = log2(tamaño de bloque)` (64 B → 6 bits). El **índice** elige la línea o el conjunto. La **etiqueta** confirma que el bloque es el correcto: `etiqueta = bits de dirección − índice − offset`.

**Ejemplo (apuntes):** caché directa de 32 KiB, bloques de 64 B y direcciones de 32 bits: 32 KiB / 64 B = 512 líneas = 2⁹ → índice 9 bits, offset 6 bits, etiqueta 32 − 9 − 6 = 17 bits.
Fuente: ALUD · Memoria Caché - Correspondencia (Bloque 2), diapositivas 15-16 y 18

## Correspondencia directa
claves: correspondencia directa, mapeo directo, fallo por conflicto, thrashing
Cada bloque de memoria solo puede ir a una línea: `línea = número de bloque mod número de líneas`. El índice elige la línea y la etiqueta decide: si V = 1 y coincide, hit; si no, miss. Es sencilla y rápida, pero dos bloques que caen en la misma línea se expulsan mutuamente aunque el resto de la caché esté libre: **fallo por conflicto** (thrashing).

**Ejemplo (apuntes):** con 512 líneas, los bloques 0 y 512 van a la línea 0; alternar A, B, A, B… da fallo en todos los accesos.
Fuente: ALUD · Memoria Caché - Correspondencia (Bloque 2), diapositivas 17 y 19-20

## Completamente asociativa y asociativa por conjuntos
claves: asociativa, conjuntos, vías, completamente asociativa
En la **completamente asociativa** un bloque puede ir a cualquier línea: evita conflictos pero hay que comparar muchas etiquetas a la vez. En la **asociativa por conjuntos de N vías**, el índice elige un conjunto y el bloque puede ir a cualquiera de sus N vías: solo se comparan N etiquetas.

**Ejemplo (apuntes):** 32 KiB, bloques de 64 B, 4 vías: 512 líneas / 4 = 128 conjuntos = 2⁷ → índice 7 bits, offset 6 y etiqueta 19 bits. Más asociatividad significa menos conjuntos y etiquetas más largas.
Fuente: ALUD · Memoria Caché - Correspondencia (Bloque 2), diapositivas 21-24

## Reemplazo
claves: reemplazo, LRU, FIFO, víctima
Cuando el conjunto está lleno y llega un fallo hay que elegir una víctima: **LRU** (la usada hace más tiempo), **FIFO** (la que entró primero) o **aleatorio**. En correspondencia directa no hay elección: solo hay una candidata.
Fuente: ALUD · Memoria Caché - Correspondencia (Bloque 2), diapositiva 25

## Políticas de escritura
claves: write-through, write-back, write-allocate, escrituras en caché
**Con acierto:** *write-through* escribe a la vez en caché y en DRAM (memoria siempre al día); *write-back* solo escribe en caché y marca D = 1, y la DRAM se actualiza al expulsar la línea (menos tráfico si se escribe varias veces el mismo bloque).
**Con fallo:** *write-allocate* trae el bloque y luego escribe (bueno si se va a reutilizar); *no-write-allocate* escribe directamente abajo (evita cargar un bloque que quizá no se vuelva a usar).
Fuente: ALUD · Memoria Caché - Correspondencia (Bloque 2), diapositivas 26-28

## Latencia y ancho de banda
claves: latencia de memoria, ancho de banda, DRAM, tCL, Raspberry Pi 5 cachés
La **latencia** es el tiempo hasta tener el dato (ns por acceso); el **ancho de banda**, cuántos datos se mueven por segundo (GB/s). Una memoria puede mover más datos y aun así no responder antes al primer acceso. Cada nivel inferior tarda más por capacidad, distancia, contención y, en la DRAM, por tener que abrir filas (tRP, tRCD, tCL). `tCL (ns) = CL × 2000 / MT/s`, y tCL no es toda la latencia.

**En la Raspberry Pi 5 (apuntes):** 4 núcleos Cortex-A76 a 2,4 GHz, L2 de 512 KiB por núcleo, L3 compartida de 2 MiB y LPDDR4X. Tener más RAM no cambia la capacidad de las cachés.
Fuente: ALUD · Memoria Caché - Latencia (Bloque 3), diapositivas 30-33 y 42-44

## Tiempo medio de acceso (AMAT)
claves: AMAT, tiempo medio de acceso, penalización por fallo
`AMAT = tiempo de acierto + tasa de fallos × penalización por fallo`.

**Ejemplo (apuntes):** 1 ns de acierto, 5 % de fallos y 12 ns de penalización → AMAT = 1 + 0,05 × 12 = 1,6 ns.
**Multinivel:** `AMAT = t_L1 + m_L1 × (t_L2 + m_L2 × t_MEM)`. Con 1 ns, 8 %, 6 ns, 20 % y 90 ns → 1 + 0,08 × (6 + 0,20 × 90) = 2,92 ns.
Fuente: ALUD · Memoria Caché - Latencia (Bloque 3), diapositivas 38-40

## De los fallos de caché al CPI
claves: fallos de caché y CPI, ciclos de stall, CPI con memoria
Los fallos añaden ciclos de espera al CPI: `CPI total = CPI base + ciclos de stall por instrucción`.

**Ejemplo (apuntes):** fallos de instrucciones 2 % × 100 ciclos = 2,00; datos: 36 % de instrucciones acceden a datos × 4 % × 100 = 1,44. CPI = 2 + 2,00 + 1,44 = 5,44: más del 63 % del tiempo la CPU espera a la memoria.
Fuente: ALUD · Memoria Caché - Latencia (Bloque 3), diapositiva 41

## Preguntas de repaso
- ¿Por qué la caché no hace más rápida la DRAM pero sí el programa?
- ¿Qué es la localidad temporal y espacial?
- ¿Qué pasa en un hit y qué pasa en un miss?
- ¿Para qué sirven los bits V y D de una línea de caché?
- ¿Cómo se calcula el número de bits de offset, índice y etiqueta?
- ¿Qué es un fallo por conflicto en correspondencia directa?
- ¿Qué ventaja tiene una caché asociativa por conjuntos?
- ¿Qué diferencia hay entre write-through y write-back?
- ¿Qué diferencia hay entre write-allocate y no-write-allocate?
- ¿Cómo se calcula el tiempo medio de acceso (AMAT)?
- ¿Cómo afectan los fallos de caché al CPI?
- ¿Qué diferencia hay entre latencia y ancho de banda?
