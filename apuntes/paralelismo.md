# Paralelismo
orden: 4
resumen: Hilos y procesos en Python, el GIL, condiciones de carrera, Lock, colas y Amdahl en paralelo.
claves: paralelismo, concurrencia, hilo, proceso, Lock, Queue, Event, GIL

## Concurrencia y paralelismo
claves: concurrencia, paralelismo, GIL, hilos de Python a la vez
**Concurrencia** (hilos en Python): gestionar varias tareas a la vez turnándose; por el GIL, dentro de un proceso solo un hilo ejecuta código Python en cada momento. **Paralelismo** (procesos): hacer varias cosas en el mismo instante; con `multiprocessing` el sistema operativo puede poner cada proceso en un núcleo distinto de la Raspberry.
Fuente: ALUD · Práctica 3: Hilos y Procesos, Parte 1, pág. 1

## Proceso e hilo
claves: diferencia entre proceso e hilo, qué es un proceso, qué es un hilo, memoria compartida
Un **proceso** es un programa en ejecución aislado, con su propia memoria; si falla no afecta a los demás, pero compartir datos entre procesos es más lento. Los **hilos** viven dentro de un proceso y comparten su memoria y sus variables: son rápidos y ligeros de crear.

Crear un hilo cuesta microsegundos y kilobytes; un proceso, milisegundos y megabytes. Pasar datos entre procesos exige empaquetarlos y enviarlos por una tubería (la `Queue`).
Fuente: ALUD · Práctica 3: Hilos y Procesos, págs. 1 y 3

## Cuándo usar un proceso
claves: cuándo usar un proceso, multiprocessing, tarea pesada
Según la práctica, se crea un proceso nuevo en tres casos: **tareas de CPU intensiva** (si van en un hilo, el hilo que lee los botones se queda sin CPU), **aislamiento y tolerancia a fallos** (si el proceso secundario muere, el principal sigue) y **bloqueos lentos del sistema** como escribir en la SD. No hay que crear procesos para todo.

**En ARCO.AI:** la IA va en un proceso aparte porque generar texto es CPU intensiva.
Fuente: ALUD · Práctica 3: Hilos y Procesos, pág. 3

## Condición de carrera
claves: condición de carrera, race condition, datos corruptos
Como los hilos comparten variables, si dos hilos modifican la misma a la vez los datos se corrompen. Para evitarlo se usan **Locks** (candados) o **colas** (`Queue`).

**Error habitual:** usar variables globales sin proteger entre hilos.
Fuente: ALUD · Práctica 3: Hilos y Procesos, pág. 1

## Lock, Queue y Event
claves: Lock, cerrojo, Queue, cola, Event, sincronización
Un **Lock** garantiza que solo un hilo a la vez entra en la parte que toca los datos compartidos. Una **Queue** pasa datos de forma segura entre hilos (`queue.Queue`) o entre procesos (`multiprocessing.Queue`): `put()` mete y `get()` espera bloqueado, sin gastar CPU, hasta que llega algo. Un **Event** es una señal o bandera que sirve para avisar a otros hilos o procesos (por ejemplo, «terminar»).

**Regla práctica (chuleta de la asignatura):** Queue para pasar datos, Event para avisar, Lock para proteger estado compartido.
Fuente: ALUD · Práctica 3: Hilos y Procesos, pág. 1; chuleta_hilos_python_a4.pdf

## Crear, esperar y terminar hilos y procesos
claves: start, join, terminar un hilo, hilo demonio, daemon, deadlock, cierre ordenado
Se crean con `threading.Thread(target=..., args=...)` o `multiprocessing.Process(...)`, se arrancan con `.start()` y se espera a que acaben con `.join()`. Los procesos deben crearse dentro de `if __name__ == "__main__":`.

Los hilos no se pueden «matar» desde fuera: si un hilo muere con un Lock cerrado, los demás se quedan bloqueados para siempre (*deadlock*). La forma correcta es **cooperativa**: el principal activa un Event y el hilo sale solo de su bucle. Los **hilos demonio** (`daemon=True`) mueren al acabar el programa: sirven para tareas menores, nunca para escribir datos importantes. Los procesos sí admiten `.terminate()` como último recurso.
Fuente: ALUD · Práctica 3: Hilos y Procesos, págs. 2-3

## Amdahl aplicado al paralelismo
claves: Amdahl con núcleos, eficiencia paralela, speedup con N núcleos
Si una fracción P del programa se reparte perfectamente entre N núcleos: `S(N) = 1 / ((1 − P) + P / N)` y la eficiencia es `η = S(N) / N`. En la realidad hay que sumar comunicación, sincronización y desequilibrio de carga.

**Ejemplo (apuntes):** con P = 0,95, 8 núcleos dan 5,93× (74 % de eficiencia) y 64 núcleos 15,42× (24 %); el techo es 20×. Con 0,05 de sobrecoste en 8 núcleos, se baja a 4,57×.
Fuente: ALUD · Apuntes Rendimiento, apartados 4.4-4.5, págs. 11-12

## Así lo aplica ARCO.AI
claves: ARCO.AI, procesos de ARCO.AI, hilos de ARCO.AI
Dos procesos propios: el **servidor web** (Flask) y la **IA**, que es CPU intensiva; un tercero, **Ollama**, es un servicio aparte que ejecuta el modelo. Web e IA se comunican con dos `multiprocessing.Queue` (preguntas y respuestas). Dentro del servidor hay tres hilos que pasan casi todo el tiempo bloqueados: el **del pulsador** (espera el botón), el **de respuestas** (espera a la IA y controla el LED) y el **de registro** (único que escribe en la base de datos SQLite). Dentro del proceso IA, un hilo **vigilante** mira la temperatura cada segundo mientras Ollama trabaja. Los mensajes que ve la web se protegen con un **Lock** (con una Condition sobre el mismo Lock para avisar a la web), y al cerrar se avisa a todos con un **Event**, como en la práctica.
Fuente: Elaboración propia (diseño de ARCO.AI), basado en la Práctica 3

## Preguntas de repaso
- ¿Qué diferencia hay entre concurrencia y paralelismo?
- ¿Qué diferencia hay entre un proceso y un hilo?
- ¿Qué es el GIL y cómo afecta a los hilos en Python?
- ¿En qué casos conviene crear un proceso nuevo?
- ¿Qué es una condición de carrera?
- ¿Para qué sirve un Lock?
- ¿Para qué sirve una Queue entre procesos?
- ¿Por qué no se puede matar un hilo desde fuera?
- ¿Qué es un hilo demonio y cuándo se usa?
- ¿Cómo se aplica la ley de Amdahl al paralelismo?
- ¿Por qué ARCO.AI ejecuta la IA en un proceso aparte?
