"""Biblioteca de apuntes en Markdown y buscador.

Formato de cada archivo de `apuntes/` (uno por tema):

    # Título del tema
    orden: 1                 (posición del tema en la web)
    resumen: una línea que sale en la web
    claves: palabras que identifican el tema (CPI es de rendimiento, TLB de memoria virtual)

    ## Concepto
    claves: preguntas o palabras que este apartado responde (cuentan como el título)
    Texto del apartado...
    Fuente: documento de ALUD, pág. N

    ## Preguntas de repaso
    - ¿Pregunta 1?

Cómo elige los apartados (determinista y explicable, sin modelos):
  1. Normaliza la pregunta: minúsculas, sin tildes, sinónimos académicos
     («desplazamiento» = offset, «RAM» = memoria principal...), plurales y
     expresiones que engañan («página web», «dirección IP», «registro de
     desplazamiento» no son conceptos de la asignatura).
  2. Clasifica cada palabra de la pregunta:
       - de la asignatura: sale en algún título o en las «claves» de los apuntes;
       - general: sale en el texto de los apuntes, pero no en títulos ni claves;
       - desconocida: no sale en los apuntes (router, ARM, euclidiana...);
       - número: pesa poco y nunca basta por sí solo.
  3. Puntúa cada apartado por las palabras que tiene (las raras valen más; en el
     título o en las claves, 4 veces más) y con un extra si el título trata SOLO
     de lo preguntado. Si la pregunta nombra un tema («caché», «CPI», «TLB»), los
     apartados de ese tema valen un 50 % más.
  4. Un apartado solo vale si:
       a) cubre al menos el 45 % del «peso» de la pregunta (las palabras
          desconocidas cuentan: si la mitad de lo preguntado no está en los
          apuntes, la pregunta no es de los apuntes). 30 % en un repaso de un tema;
       b) tiene un ANCLA: una palabra de la asignatura de la pregunta que está en
          su título o claves, o en las claves de su tema. Coincidir solo en el
          texto («registros», «cambiar») no basta;
       c) la parte de la asignatura que coincide pesa al menos 2 (no basta un número).
  5. Descarta los que puntúan menos de la mitad que el mejor y devuelve como
     mucho 2 apartados y 1600 caracteres: el modelo lee poco y rápido.
Si no queda ninguno, ARCO.AI dice que no está en los apuntes y no llama al modelo.
`explicar()` enseña, para cada apartado, por qué entra o por qué se descarta.
"""
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

MAX_APARTADOS = 2
MAX_CARACTERES = int(os.environ.get("ARCO_APUNTES_CARACTERES", 1600))

PALABRAS_VACIAS = set("""
que como cual cuales cuando donde para por una uno unos unas los las del con sin sus este esta
esto estos estas son ser hay muy mas pero entre sobre cada otro otra tiene tienen puede pueden
explica explicame explicar dime significa sirve hace hacer diferencia ejemplo pregunta puedes
podrias quiero saber entender ayuda favor decir algo cosa tambien ventaja ventajas desventaja
inconveniente cuanto cuantos cuanta cuantas cambiar cambio configurar configuro configura
tengo tienes tenemos usar uso utilizar sencillo sencilla facil rapido rapida breve corto corta
bien mejor bueno buena hola gracias porfa oye duda dudas examen manana hoy clase profe profesor
concepto conceptos idea tema temas forma manera exactamente realmente basicamente pasa ocurre
necesito sobre acerca podemos seria funciona funcionan funcionar
""".split())

# Expresiones de varias palabras -> una palabra (se aplican antes de separar palabras).
# Los nombres son cortos (6 letras o menos) para que la raíz no los recorte.
FRASES = [
    ("no write allocate", "nowall"), ("write allocate", "walloc"),
    ("write back", "wback"), ("post escritura", "wback"),
    ("write through", "wthru"), ("escritura directa", "wthru"),
    ("fallos de pagina", "pgfalt"), ("fallo de pagina", "pgfalt"), ("page fault", "pgfalt"),
    ("memoria principal", "dram"), ("memoria ram", "dram"),
    ("memoria cache", "cache"), ("memoria virtual", "memvir"),
    ("tiempo medio de acceso", "amat"), ("ciclos por instruccion", "cpi"),
    ("condiciones de carrera", "carrer"), ("condicion de carrera", "carrer"), ("race condition", "carrer"),
    ("ley de amdahl", "amdahl"), ("medias geometricas", "mgeom"), ("media geometrica", "mgeom"), ("tabla de paginas", "tabpag"), ("tablas de paginas", "tabpag"),
    ("correspondencia directa", "cdirec"), ("mapeo directo", "cdirec"),
    ("asociativa por conjuntos", "asocon"), ("hilo demonio", "demoni"), ("hilos demonio", "demoni"),
    # parecen de la asignatura pero no lo son (o no están en nuestros apuntes)
    ("paginas web", "xweb"), ("pagina web", "xweb"), ("direccion ip", "xip"), ("direcciones ip", "xip"),
    ("registros de desplazamiento", "xshift"), ("registro de desplazamiento", "xshift"),
    (r"cache (?:del|de (?:mi|tu|su|un|el)) navegador", "xnaveg"),
    ("memoria usb", "xusb"), ("hilo dental", "xdent"),
]
# Sinónimos de una palabra -> palabra común.
SINONIMOS = {
    "ram": "dram", "desplazamiento": "offset", "acierto": "hit", "fallo": "miss",
    "thread": "hilo", "process": "proceso", "cerrojo": "lock", "candado": "lock",
    "queue": "cola", "frame": "marco", "page": "pagina", "tag": "etiqueta", "way": "via",
    "aceleracion": "speedup", "productividad": "throughput", "daemon": "demoni",
    "procesador": "cpu", "procesadores": "cpu",   # no confundir «procesador» con «proceso»
}
SECCIONES_ESPECIALES = {"preguntas de repaso"}
FORMATO_FRASES = re.compile(
    r"\b(?:(?:responde|contesta|explicalo) )?en (?:una(?: sola)?|dos|tres|cuatro|cinco|[1-9][0-9]*) frases?\b"
)


def normalizar(texto):
    """Minúsculas, sin tildes y con guiones como espacios."""
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[-_/]", " ", texto)
    for frase, palabra in FRASES:
        texto = re.sub(rf"\b{frase}\b", palabra, texto)
    return texto


def es_saludo(texto):
    palabras = " ".join(re.findall(r"[a-z0-9]+", normalizar(texto)))
    return palabras in {
        "hola", "holaa", "hola arco", "hola arco ai", "hola que tal",
        "buenas", "buenos dias", "buenas tardes", "buenas noches", "que tal", "hey",
    }


def raiz(palabra):
    palabra = SINONIMOS.get(palabra, palabra)
    if len(palabra) > 3 and palabra.endswith("s"):   # bits -> bit, páginas -> pagina
        palabra = SINONIMOS.get(palabra[:-1], palabra[:-1])
    return palabra[:6]


def raices(texto, *, omitir_formato=False):
    """Palabras útiles de un texto, ya normalizadas (raíz de 6 letras como mucho)."""
    texto = normalizar(texto)
    if omitir_formato:
        # Las instrucciones de longitud llegan al tutor, pero no identifican un apartado.
        texto = FORMATO_FRASES.sub(" ", texto)
    resultado = []
    for p in re.findall(r"[a-z0-9]+", texto):
        if p in PALABRAS_VACIAS or (len(p) < 3 and not p.isdigit()):
            continue
        resultado.append(raiz(p))
    return resultado


@dataclass
class Fragmento:
    tema: str          # id del tema (nombre del archivo sin .md)
    tema_titulo: str
    titulo: str
    texto: str
    fuente: str        # referencia a ALUD o "Elaboración propia"
    claves: str = ""
    _cabecera: set = field(default_factory=set, repr=False)   # raíces del título y las claves
    _titulo: set = field(default_factory=set, repr=False)     # raíces solo del título
    _texto: dict = field(default_factory=dict, repr=False)    # raíz -> veces en el texto

    def para_web(self):
        return {"tema": self.tema, "tema_titulo": self.tema_titulo,
                "titulo": self.titulo, "fuente": self.fuente}


@dataclass
class Tema:
    id: str
    titulo: str
    resumen: str
    preguntas: list
    orden: int = 99
    _nombre: set = field(default_factory=set, repr=False)    # raíces del título y claves del tema


class Biblioteca:
    def __init__(self, carpeta):
        self.temas = {}
        self.fragmentos = []
        for archivo in sorted(Path(carpeta).glob("*.md")):
            self._cargar(archivo)
        self.temas = dict(sorted(self.temas.items(), key=lambda par: par[1].orden))
        # idf: las palabras que salen en pocos apartados valen más
        n = len(self.fragmentos) or 1
        apariciones = {}
        for f in self.fragmentos:
            for r in set(f._texto) | f._cabecera:
                apariciones[r] = apariciones.get(r, 0) + 1
        self._idf = {r: math.log(1 + n / c) for r, c in apariciones.items()}
        # léxico de la asignatura: lo que sale en títulos y claves (de apartado o de tema)
        self._lexico = set().union(*(f._cabecera for f in self.fragmentos),
                                   *(t._nombre for t in self.temas.values()))
        for t in self.temas.values():         # las claves del tema también tienen idf
            for r in t._nombre:
                self._idf.setdefault(r, math.log(1 + n))

    def _cargar(self, archivo):
        lineas = archivo.read_text(encoding="utf8").splitlines()
        if not lineas or not lineas[0].startswith("# "):
            return
        tema_id, titulo = archivo.stem, lineas[0][2:].strip()
        resumen, preguntas, orden, claves_tema = "", [], 99, ""
        bloques = re.split(r"^## ", "\n".join(lineas[1:]), flags=re.M)
        for linea in bloques[0].splitlines():
            if linea.lower().startswith("resumen:"):
                resumen = linea.split(":", 1)[1].strip()
            elif linea.lower().startswith("orden:"):
                orden = int(linea.split(":", 1)[1])
            elif linea.lower().startswith("claves:"):
                claves_tema = linea.split(":", 1)[1].strip()
        for bloque in bloques[1:]:
            cabecera, _, cuerpo = bloque.partition("\n")
            cabecera = cabecera.strip()
            if normalizar(cabecera) in SECCIONES_ESPECIALES:
                preguntas += re.findall(r"^- (.+?)\s*$", cuerpo, flags=re.M)
                continue
            fuente, claves, texto = "", "", []
            for linea in cuerpo.strip().splitlines():
                if linea.startswith("Fuente:"):
                    fuente = linea.split(":", 1)[1].strip()
                elif linea.startswith("claves:"):
                    claves = linea.split(":", 1)[1].strip()
                else:
                    texto.append(linea)
            texto = "\n".join(texto).strip()
            frecuencias = {}
            for r in raices(texto):
                frecuencias[r] = frecuencias.get(r, 0) + 1
            self.fragmentos.append(Fragmento(tema_id, titulo, cabecera, texto, fuente or "Sin referencia",
                                             claves, set(raices(cabecera + " " + claves)), set(raices(cabecera)),
                                             frecuencias))
        self.temas[tema_id] = Tema(tema_id, titulo, resumen, preguntas, orden,
                                   set(raices(titulo + " " + claves_tema)))

    # ---------------------------------------------------------------- puntuación
    PESO_DESCONOCIDA = 2.0   # palabra que no sale en los apuntes
    PESO_NUMERO = 0.3
    MINIMO = 0.45            # cobertura mínima del peso de la pregunta (0.30 en un repaso)
    MINIMO_REPASO = 0.30
    MASA_ASIGNATURA = 2.0    # peso mínimo de lo que coincide y es de la asignatura

    def _peso(self, r):
        """Peso de una palabra de la pregunta y su clase."""
        if r.isdigit():
            return self.PESO_NUMERO, "numero"
        if r in self._lexico:
            return max(self._idf[r], 2.0), "asignatura"
        if r in self._idf:
            return 0.5 * self._idf[r], "general"
        return self.PESO_DESCONOCIDA, "desconocida"

    def analizar(self, pregunta, tema=None):
        """Para cada apartado: puntos, palabras que coinciden y si entra o por qué no.

        Devuelve (pesos de la pregunta, lista de dicts ordenada de mejor a peor).
        """
        buscadas = set(raices(pregunta, omitir_formato=True))
        pesos = {r: self._peso(r) for r in buscadas}
        total = sum(p for p, _ in pesos.values())
        if not buscadas or not total:
            return pesos, []
        temas_nombrados = {t.id for t in self.temas.values() if t._nombre & buscadas}
        minimo = self.MINIMO_REPASO if tema else self.MINIMO
        resultado = []
        for f in self.fragmentos:
            if tema and f.tema != tema:
                continue
            comunes = sorted(r for r in buscadas if r in f._cabecera or r in f._texto)
            if not comunes:
                continue
            cobertura = sum(pesos[r][0] for r in comunes) / total
            de_asignatura = [r for r in comunes if pesos[r][1] == "asignatura"]
            anclas = [r for r in de_asignatura if r in f._cabecera or r in self.temas[f.tema]._nombre]
            masa = sum(pesos[r][0] for r in de_asignatura)
            puntos = sum(self._idf.get(r, 0) * (4 * (r in f._cabecera) + min(f._texto.get(r, 0), 3))
                         for r in comunes)
            en_titulo = [r for r in comunes if r in f._titulo]
            if en_titulo:  # precisión del título: qué parte del título es lo preguntado
                puntos += 4 * sum(self._idf.get(r, 0) for r in en_titulo) * len(en_titulo) / len(f._titulo)
            if f.tema in temas_nombrados:
                puntos *= 1.5
            motivo = ("sin ancla en título o claves" if not anclas else
                      f"cubre {cobertura:.0%} de la pregunta (mínimo {minimo:.0%})" if cobertura < minimo else
                      "coincidencia de la asignatura demasiado débil" if masa < self.MASA_ASIGNATURA else None)
            resultado.append({"fragmento": f, "puntos": round(puntos, 2), "coinciden": comunes,
                              "anclas": anclas, "cobertura": round(cobertura, 2), "descartado": motivo})
        resultado.sort(key=lambda d: -d["puntos"])   # sort estable: en empate, el orden de los apuntes
        return pesos, resultado

    def puntuar(self, pregunta, tema=None):
        """Lista de (puntos, fragmento, palabras que coinciden) de los apartados válidos, de mejor a peor."""
        return [(d["puntos"], d["fragmento"], d["coinciden"])
                for d in self.analizar(pregunta, tema)[1] if not d["descartado"]]

    def buscar(self, pregunta, maximo=MAX_APARTADOS, max_caracteres=MAX_CARACTERES, tema=None):
        """Los apartados más relevantes, de mejor a peor, sin pasar de max_caracteres."""
        puntuados = self.puntuar(pregunta, tema)
        if not puntuados:
            return []
        corte = puntuados[0][0] * 0.5           # fuera los que valen menos de la mitad del mejor
        elegidos, total = [], 0
        for puntos, f, _ in puntuados[:maximo]:
            if puntos < corte or (elegidos and total + len(f.texto) > max_caracteres):
                break
            elegidos.append(f)
            total += len(f.texto)
        return elegidos

    def explicar(self, pregunta, tema=None, cuantos=5):
        """Por qué se eligen (o se descartan) los apartados: para depurar y para la defensa."""
        pesos, analisis = self.analizar(pregunta, tema)
        return {"palabras": {r: {"peso": round(p, 2), "clase": c} for r, (p, c) in sorted(pesos.items())},
                "apartados": [{"titulo": d["fragmento"].titulo, "tema": d["fragmento"].tema,
                               "puntos": d["puntos"], "coinciden": d["coinciden"], "anclas": d["anclas"],
                               "cobertura": d["cobertura"], "descartado": d["descartado"]}
                              for d in analisis[:cuantos]]}

    def todas_las_preguntas(self, tema=None):
        return [(t.id, p) for t in self.temas.values() if not tema or t.id == tema
                for p in t.preguntas]
