# ARCO AI

Tutor local de Arquitectura de Computadores para Raspberry Pi. Incluye chat basado en apuntes, cuestionarios, simuladores y progreso en SQLite.

## Ejecutar en modo simulado

En Linux, usa Python 3.11 o posterior y el módulo `venv`. En Debian o Raspberry Pi OS, instálalo con el paquete `python3-venv` si falta.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
ARCO_SIMULAR=1 ARCO_IA_URL=simulado python -m arco
```

Abre http://127.0.0.1:5000, crea una cuenta y entra en **Mi progreso** para iniciar un test. Por defecto, la base y la clave de firma se generan localmente en `datos/`. `ARCO_DB` y `ARCO_PUERTO` permiten elegir otras rutas y puerto.

## Raspberry Pi

La configuración usada en la demo tiene un pulsador y un LED. Con la Raspberry apagada, comprueba los pines físicos 1 (3,3 V), 9 (masa), 11 (BCM17, LED) y 13 (BCM27, pulsador). En un test, un toque breve avanza y mantenerlo 1,5 s confirma. Un fallo confirmado enciende el LED durante 3 s.

Para ejecutar en la Raspberry, instala Ollama y el modelo `qwen3:1.7b`, garantiza que `gpiozero` pueda abrir el GPIO con `lgpio` y comprueba la refrigeración antes de usar inferencia local. Usa `ARCO_SIMULAR=0`, `ARCO_IA_URL=http://127.0.0.1:11434`, `ARCO_IA_MODELO=qwen3:1.7b` y conserva el servidor en loopback. `ARCO_REFRIGERACION_CONFIRMADA=1` indica que el montaje y la refrigeración se han comprobado presencialmente. Para crear una cuenta administradora local se puede usar `python -m arco.administracion RUTA_A_SQLITE`.

## Ejecutar las pruebas

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m pytest
```

La prueba que requiere Ollama real se omite si no se configura `ARCO_IA_URL` con un motor de pruebas disponible. Los PDF y demás materiales privados de la asignatura se consultan en ALUD.
