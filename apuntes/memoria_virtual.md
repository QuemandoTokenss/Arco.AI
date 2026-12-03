# Memoria virtual
orden: 3
resumen: Direcciones virtuales y físicas, paginación, tabla de páginas, fallos de página y TLB.
claves: memoria virtual, página, marco, TLB, MMU, tabla de páginas, fallo de página

## Qué es la memoria virtual
claves: qué es la memoria virtual, para qué sirve la memoria virtual, dirección virtual, dirección física, MMU
No es memoria extra: es un mecanismo de gestión que hacen juntos el hardware (la MMU) y el sistema operativo. Cada proceso usa **direcciones virtuales** y la MMU las traduce a **direcciones físicas** de la DRAM. La DRAM actúa como una caché del almacenamiento (SSD): solo están en RAM las partes que se usan.

Objetivos: tener muchos procesos en memoria a la vez (cargando solo lo necesario) y **aislarlos**: un proceso no puede leer ni escribir la memoria de otro.
Fuente: ALUD · Memoria Virtual - Concepto (Bloque 1), diapositivas 4-9; Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 2-4

## Paginación: páginas y marcos
claves: página, marco, VPN, PPN, offset de página, el offset no cambia al traducir
La memoria se divide en bloques del mismo tamaño, normalmente 4 KB: **páginas** en la memoria virtual y **marcos** en la RAM. Una dirección virtual se divide en **VPN** (número de página virtual) y **offset** (posición dentro de la página). Con páginas de 4 KB el offset tiene 12 bits. Al traducir, el offset **no cambia**: solo se cambia la VPN por la PPN (número de página física).
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 6-8 y 20

## Tabla de páginas
claves: tabla de páginas, PTE, entrada de la tabla, traducir una dirección
La traducción la hace la **tabla de páginas**: cada entrada (PTE) dice, para una VPN, si la página está en RAM (bit **V**) y en qué marco (PPN). La tabla está en la propia DRAM y cada proceso tiene la suya: la misma dirección virtual en dos procesos lleva a direcciones físicas distintas.

**Ejemplo (apuntes):** dirección virtual 0x00005F20 con 20 bits de VPN y 12 de offset: VPN = 0x00005 (fila 5 de la tabla) y offset = 0xF20. Si V = 1, la dirección física es la PPN de esa fila seguida de 0xF20.
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 12-15 y 21-22

## Fallo de página
claves: fallo de página, page fault, segfault, fallo de protección
Si la entrada tiene V = 0, la página está en el disco: es un **fallo de página** (*page fault exception*). El sistema operativo detiene el proceso, copia la página del SSD a un marco libre de la RAM, actualiza la tabla (V = 1) y reanuda la instrucción. Es muy costoso: el disco es miles de veces más lento que la RAM.

Si el proceso intenta acceder a memoria que no le pertenece, la MMU lo bloquea y el sistema operativo lo termina (**fallo de protección**, *segfault*).

**Ejemplo (apuntes):** la dirección 0x000073E0 tiene VPN = 7; si esa fila tiene V = 0, se produce un fallo de página.
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 18-19 y 23-24; Memoria Virtual - Concepto (Bloque 1), diapositivas 11-12

## Reemplazo de páginas
claves: reemplazo de páginas, LRU, FIFO, LFU
Si todos los marcos están ocupados y hay un fallo de página, el sistema operativo elige cuál expulsar:

- **FIFO:** expulsa la página que entró primero en memoria.
- **LRU (Least Recently Used):** expulsa la página cuyo último acceso ocurrió hace más tiempo.
- **LFU (menos frecuentemente usada):** expulsa la página con menos accesos contabilizados.
- **Aleatorio:** elige al azar una página para expulsar.

**Ejemplo (apuntes):** referencias 7 0 1 2 0 3 0 4 2 3 0 3 2 con 4 marcos y LRU: 4 fallos al llenar, el 3 sustituye al 7, el 4 sustituye al 1 y el resto ya están: 6 fallos en total.
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 25-26

## TLB
claves: TLB, translation lookaside buffer, caché de traducciones
La **TLB** es una caché pequeña y asociativa de la MMU que guarda traducciones recientes de páginas virtuales a marcos físicos. **TLB hit:** se reutiliza la traducción y se evita recorrer la tabla de páginas. **TLB miss:** hay que buscar la traducción en la tabla antes de acceder al dato. En el ejemplo simplificado, con una tabla de un nivel y sin cachés, eso serían dos accesos a DRAM: uno para la traducción y otro para el dato. El número real depende de la arquitectura y de las cachés.
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 28-34

## Paginación multinivel
claves: paginación multinivel, jerárquica, directorio
Una tabla única es enorme: con 32 bits y páginas de 4 KB hacen falta un millón de entradas (4 MB por proceso, aunque el programa sea pequeño). La **paginación jerárquica** divide la VPN: un directorio raíz apunta a subtablas que solo se crean si el proceso usa esa zona.

**Ejemplo (apuntes):** 32 bits = 10 bits de directorio + 10 bits de tabla + 12 de offset. En x86-64 y ARM64 se usan 4 niveles con direcciones virtuales de 48 bits (256 TB por proceso).
Fuente: ALUD · Memoria Virtual - Funcionamiento (Bloque 2), diapositivas 35-42

## Caché y memoria virtual: VIVT, PIPT y VIPT
claves: VIVT, PIPT, VIPT, aliasing, caché indexada virtualmente
La CPU genera direcciones virtuales y la RAM usa físicas: ¿con cuál se busca en la caché? **VIVT** (índice y etiqueta virtuales): muy rápida, pero sufre *aliasing* (la misma dirección física en varias posiciones) y obliga a vaciar la caché en cada cambio de contexto. **PIPT** (todo físico): segura pero lenta, porque primero hay que pasar por la TLB. **VIPT** (índice virtual, etiqueta física): el índice cae dentro del offset, que no cambia al traducir, así que la caché y la TLB trabajan en paralelo. Es el estándar en las L1 actuales.
Fuente: ALUD · Memoria Virtual - Cache indexing (Bloque 3), diapositivas 2-12

## Preguntas de repaso
- ¿Por qué decimos que la memoria virtual no es memoria extra?
- ¿Qué diferencia hay entre dirección virtual y dirección física?
- ¿Qué es una página y qué es un marco?
- ¿Por qué el offset no cambia al traducir una dirección?
- ¿Qué guarda la tabla de páginas?
- ¿Qué es un fallo de página y qué hace el sistema operativo?
- ¿Qué algoritmos de reemplazo de páginas conoces?
- ¿Para qué sirve la TLB?
- ¿Por qué se usa paginación multinivel?
- ¿Qué ventaja tiene una caché VIPT?
