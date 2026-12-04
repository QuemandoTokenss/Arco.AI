// ARCO.AI · interfaz. JavaScript sin dependencias.
// Idea general: el servidor manda; la web pide lo que ha cambiado y repinta solo eso.
// Todo el estado visual cuelga de dos atributos de <html>: data-estado y data-modo.
"use strict";

const $ = (id) => document.getElementById(id);
const raiz = document.documentElement;
const principal = $("principal");
const lista = $("mensajes");
const plantilla = $("plantillaRespuesta");
const dado = $("dado");            // la figura del procesador vivo (se mueve entre la portada, la columna y la ventana)
const movimientoReducido = matchMedia("(prefers-reduced-motion: reduce)");

const COLORES = { rendimiento: "#4C8DFF", memoria_cache: "#A08CFF", memoria_virtual: "#3FC6D2", paralelismo: "#C9864C" };
const CORTOS = { rendimiento: "Rendimiento", memoria_cache: "Caché", memoria_virtual: "Memoria virtual", paralelismo: "Paralelismo" };
const TEMAS = {};                 // id -> { titulo, color }
const mensajes = new Map();       // id -> { alumno, ia } (último dato recibido de cada uno)
const nodos = new Map();          // id -> nodos del DOM y lo último que se pintó
const desvelados = new Set();     // repasos cuya explicación ya se ha abierto
let version = 0;
let sistema = null;
let foto = null;                  // último /api/estado (sin los mensajes)
let desfase = 0;                  // reloj del servidor - reloj de la web (s)
let sinServidor = false;
let primeraCarga = true;

// ---------------------------------------------------------------- utilidades
function escapar(t) {
  return String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
// Estudio: se resaltan la primera aparición de cada término clave del temario en el bloque
// y las cifras con unidad. Solo añade <span>: el texto (y textContent) no cambia.
const TERMINOS = new RegExp(`(?<![\\p{L}\\d-])(${["TLB", "AMAT", "Amdahl", "write-back", "write-through", "línea sucia", "bit de validez",
  "tasa de fallos", "tasa de aciertos", "penalización por fallo", "tiempo de acierto", "localidad temporal", "localidad espacial",
  "tabla de páginas", "fallo de página", "dirección virtual", "dirección física", "aceleración", "speedup", "CPI",
  "sección crítica", "condición de carrera", "Lock", "GIL", "DRAM", "asociativa por conjuntos", "correspondencia directa"].join("|")})(?![\\p{L}\\d-])`, "giu");
const CIFRA = /(?<![\p{L}\d.,])\d+(?:[.,]\d+)?\s?(?:ns|ms|µs|%|×(?!\s*\d)|GB|MB|KB|GHz|MHz|ciclos?|bits?|bytes?|veces)(?![\p{L}\d])/gu;
function resaltar(html, vistos) {
  let codigo = 0;
  return html.split(/(<[^>]+>)/).map((s) => {
    if (s[0] === "<") { codigo += s.startsWith("<code") ? 1 : s === "</code>" ? -1 : 0; return s; }
    if (codigo) return s;
    return s.replace(CIFRA, '<span class="cifra">$&</span>').replace(TERMINOS, (t) => {
      const k = t.toLowerCase();
      if (vistos.has(k)) return t;
      vistos.add(k);
      return `<span class="termino">${t}</span>`;
    });
  }).join("");
}
function enLinea(t, vistos = new Set()) {
  return resaltar(escapar(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[\s(«"“])\*(?![\s*])([^*\n]+?)\*(?=[\s.,;:)»"”!?]|$)/g, "$1<em>$2</em>")
    .replace(/(^|[\s(])_([^_]+)_(?=[\s.,;:)]|$)/g, "$1<em>$2</em>"), vistos);
}
function bloqueMarkdown(b) {  // un párrafo o una lista (un título ### se ve como título)
  const v = new Set();
  let l = b.split("\n");
  if (/^#{1,4}\s+/.test(l[0])) {
    const h = `<h4>${enLinea(l[0].replace(/^#{1,4}\s+/, ""), v)}</h4>`;
    return l.length > 1 ? h + bloqueMarkdown(l.slice(1).join("\n")) : h;
  }
  l = l.map((x) => x.replace(/^#{1,4}\s+/, ""));
  const e = (x) => enLinea(x, v);
  if (l.every((x) => /^\s*[-*•] /.test(x))) return "<ul>" + l.map((x) => `<li>${e(x.replace(/^\s*[-*•] /, ""))}</li>`).join("") + "</ul>";
  if (l.every((x) => /^\s*\d+[.)] /.test(x))) return "<ol>" + l.map((x) => `<li>${e(x.replace(/^\s*\d+[.)] /, ""))}</li>`).join("") + "</ol>";
  return `<p>${l.map(e).join("<br>")}</p>`;
}
const markdown = (t) => t.trim().split(/\n\s*\n/).map((b) => `<div>${bloqueMarkdown(b)}</div>`).join("");
function poner(id, texto) {  // escribe solo si cambia: menos trabajo de DOM y de estilos
  const e = typeof id === "string" ? $(id) : id;
  texto = String(texto);
  if (e.textContent !== texto) e.textContent = texto;
}
const coma = (n, d = 1) => Number(n).toFixed(d).replace(".", ",");
const ahora = () => Date.now() / 1000 + desfase;

// Sesión: el token CSRF va en cada POST (cabecera X-CSRF-Token). Sin sesión, a la pantalla de acceso.
const cuenta = { nombre: null, csrf: null };
let volviendoAlAcceso = false;
function volverAlAcceso() {
  if (volviendoAlAcceso) return;
  volviendoAlAcceso = true;
  location.replace("/entrar");
}
async function leerCuenta() {
  const r = await fetch("/api/auth/yo", { credentials: "same-origin" });
  const d = await r.json();
  cuenta.nombre = d.usuario;
  cuenta.csrf = d.csrf;
  return d;
}
async function api(ruta, datos, reintento = true) {
  const opciones = datos === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": cuenta.csrf || "" }, body: JSON.stringify(datos) };
  const r = await fetch(ruta, { credentials: "same-origin", ...opciones });
  const json = await r.json().catch(() => ({}));
  if (r.status === 401) { volverAlAcceso(); throw new Error(json.error || "Inicia sesión para continuar."); }
  if (r.status === 403 && json.motivo === "csrf" && reintento) { await leerCuenta(); return api(ruta, datos, false); }
  if (!r.ok) { const e = new Error(json.error || `Error ${r.status}`); e.motivo = json.motivo; throw e; }
  return json;
}

function avisar(texto, tipo = "") {
  const a = $("aviso");
  a.textContent = texto || "";
  a.className = `aviso ${tipo}`;
  a.hidden = !texto;
}
// El logo lleva a la portada sin borrar la conversación; al preguntar (o con «Volver») se regresa a ella.
let verPortada = false;
function irA(portada) {
  verPortada = portada;
  ponerModo(mensajes.size && !portada ? "conversacion" : "portada", true);
  (portada ? principal : null)?.scrollTo({ top: 0 });
  if (!portada) { seguirAlFinal = true; refrescarPronto(); }
}
document.querySelector(".marca").addEventListener("click", (e) => { e.preventDefault(); irA(true); });
$("volverChat").addEventListener("click", () => irA(false));
let seguirAlFinal = false;   // tras una acción del alumno, la conversación baja hasta lo nuevo
async function enviar(peticion) {
  avisar("");
  try { await peticion(); seguirAlFinal = true; verPortada = false; refrescarPronto(); return true; }
  catch (e) {
    if (e instanceof TypeError) avisar("No se ha podido enviar: el servidor de ARCO.AI no responde. Comprueba que sigue en marcha.", "fallo");
    else avisar(e.message, e.motivo === "enfriando" ? "calor" : "");
    return false;
  }
}
const preguntar = (texto, detalle = false) => enviar(() => api("/api/preguntar", { texto, detalle }));
const practicar = (tema) => enviar(() => api("/api/repaso", tema ? { tema } : {}));

// ---------------------------------------------------------------- temas: módulos de la portada y botones de práctica
async function cargarTemas() {
  let temas = [];
  try { temas = await api("/api/temas"); } catch { return; }
  const modulos = $("modulos");
  const botones = $("practicar");
  modulos.replaceChildren();
  botones.replaceChildren();
  const pistas = ["p1", "p2", "p3", "p4"];
  temas.forEach((t, i) => {
    const color = COLORES[t.id] || "#4C8DFF";
    TEMAS[t.id] = { titulo: t.titulo, color, apartados: t.apartados || [] };

    const li = document.createElement("li");
    li.className = "modulo";
    li.style.setProperty("--color-tema", color);
    li.innerHTML = `<h2></h2><p class="resumen"></p><button type="button" class="ejemplo"></button>
      <button type="button" class="boton practicar-tema">Practicar</button>`;
    li.querySelector("h2").textContent = t.titulo;
    li.querySelector(".resumen").textContent = t.resumen;
    const ejemplo = li.querySelector(".ejemplo");
    ejemplo.textContent = t.preguntas[0];
    ejemplo.onclick = () => preguntar(t.preguntas[0]);
    const boton = li.querySelector(".practicar-tema");
    boton.setAttribute("aria-label", `Practicar ${t.titulo}: pregunta de repaso`);
    boton.onclick = () => practicar(t.id);
    const pista = document.querySelector(`.pista.${pistas[i]}`);   // la pista que lo une al procesador
    if (pista) {
      pista.style.setProperty("--color-tema", color);
      const encender = (si) => pista.classList.toggle("activa", si);
      li.addEventListener("pointerenter", () => encender(true));
      li.addEventListener("pointerleave", () => encender(false));
      li.addEventListener("focusin", () => encender(true));
      li.addEventListener("focusout", () => encender(false));
    }
    modulos.append(li);

    const c = document.createElement("button");
    c.type = "button";
    c.style.setProperty("--color-tema", color);
    c.innerHTML = "<i></i>";
    c.append(CORTOS[t.id] || t.titulo);
    c.setAttribute("aria-label", `Pregunta de repaso de ${t.titulo}`);
    c.onclick = () => practicar(t.id);
    botones.append(c);
  });
  const azar = document.createElement("button");
  azar.type = "button";
  azar.id = "botonRepaso";
  azar.textContent = "Al azar";
  azar.setAttribute("aria-label", "Pregunta de repaso al azar, como el pulsador de la placa");
  azar.onclick = () => practicar();
  botones.append(azar);
  construirCeldas(temas);
}

// ---------------------------------------------------------------- mensajes
const ICONO_PULSADOR = '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="2" width="12" height="12" rx="2"/><circle cx="8" cy="8" r="3"/></svg>';
const PENDIENTE = new Set(["en_cola", "activa", "escribiendo"]);

function crearNodos(id) {
  const alumno = document.createElement("li");
  const ia = plantilla.content.firstElementChild.cloneNode(true);
  const nodo = { alumno, ia, pintado: {}, texto: { n: 0, vivo: null, previo: "" } };
  const cancelar = ia.querySelector(".cancelar");
  cancelar.onclick = async () => {
    cancelar.disabled = true;
    const ok = await enviar(() => api(`/api/cancelar/${id}`, { sesion: foto.sesion }));
    if (!ok && !cancelar.hidden) cancelar.disabled = false;
  };
  ia.querySelector(".mostrar").onclick = () => {
    desvelados.add(id);
    ia.classList.add("desvelado");
    pintarIA(nodo, mensajes.get(id).ia, true);
    // la pregunta arriba y la explicación debajo, a la vista
    alumno.scrollIntoView({ block: "start", behavior: movimientoReducido.matches ? "auto" : "smooth" });
  };
  lista.append(alumno, ia);
  nodos.set(id, nodo);
  return nodo;
}

function esRepaso(m) { return m && (m.origen === "pulsador" || m.origen === "repaso"); }

function pintarAlumno(nodo, m) {
  const li = nodo.alumno;
  if (esRepaso(m)) {
    const tema = TEMAS[m.tema] || { titulo: "Repaso", color: "#C9864C" };
    li.className = "msg alumno repaso";
    li.style.setProperty("--color-tema", tema.color);
    const origen = m.origen === "pulsador"
      ? `<span class="origen placa">${ICONO_PULSADOR} Pulsador de la placa</span>`
      : '<span class="origen">Botón Practicar</span>';
    li.innerHTML = `<p class="repaso-cabeza"><span class="tema">Repaso de ${escapar(tema.titulo)}</span>${origen}</p>
      <p class="pregunta">${escapar(m.texto)}</p>`;
  } else {
    li.className = "msg alumno";
    li.innerHTML = (m.detalle ? '<span class="amp">Explicación con más detalle</span>' : "") + escapar(m.texto);
  }
}

// Texto en streaming: los párrafos terminados no se vuelven a tocar; solo el último cambia.
function pintarTexto(cuerpo, texto, t) {
  if (!texto.startsWith(t.previo)) { cuerpo.replaceChildren(); t.n = 0; t.vivo = null; }
  t.previo = texto;
  const bloques = texto.trim() ? texto.replace(/\s+$/, "").split(/\n\s*\n/) : [];
  if (!t.vivo) { t.vivo = document.createElement("div"); cuerpo.append(t.vivo); }
  while (t.n < bloques.length - 1) {
    const d = document.createElement("div");
    d.innerHTML = bloqueMarkdown(bloques[t.n]);
    cuerpo.insertBefore(d, t.vivo);
    t.n++;
  }
  t.vivo.innerHTML = bloques.length ? bloqueMarkdown(bloques[bloques.length - 1]) : "";
}

function delante(id) {  // preguntas pendientes que van antes que esta
  let n = 0;
  for (const [otro, m] of mensajes) if (otro < id && m.ia && PENDIENTE.has(m.ia.estado)) n++;
  return n;
}

function etiqueta(m, nodo) {
  const segundos = (desde) => Math.max(0, Math.round(ahora() - desde));
  switch (m.estado) {
    case "en_cola": { const n = delante(m.id); return n ? `En cola · ${n === 1 ? "1 pregunta" : n + " preguntas"} antes` : "En cola"; }
    case "activa": return `${m.fuentes.length ? "Leyendo los apuntes y preparando la respuesta" : "Preparando la respuesta"} · ${segundos(m.desde)} s`;
    case "escribiendo": { const p = m.texto.trim().split(/\s+/).length; return `Escribiendo · ${p} palabras`; }
    case "error": return "Sin respuesta";
    case "enfriando": return "En pausa por temperatura";
    default:
      if (m.modo === "simulado") return "Simulada: texto literal de los apuntes, sin modelo";
      if (m.modo === "ollama_pruebas") return "Demostración simulada: streaming de apuntes";
      if (m.modo === "sin_apuntes") return "Fuera de la asignatura";
      if (m.modo === "verificado") return "Comprobada con los apuntes";
      return nodo.pregunta && nodo.pregunta.detalle ? "Explicación ampliada" : "";
  }
}

function pintarIA(nodo, m, forzar = false) {
  if (!m) return;
  const p = nodo.pintado;
  const clave = `${m.estado}|${m.texto.length}|${m.fuentes.length}|${desvelados.has(m.id)}|${!!m.cancelacion_pedida}`;
  if (!forzar && p.clave === clave) { actualizarEtiqueta(nodo, m); return; }
  p.clave = clave;
  const li = nodo.ia;
  const repaso = esRepaso(nodo.pregunta);
  const velado = repaso && !desvelados.has(m.id) && m.estado !== "error" && m.estado !== "enfriando";
  li.className = `msg ia ${m.estado}${repaso ? " de-repaso" : ""}${m.modo === "sin_apuntes" ? " sin-apuntes" : ""}${m.modo === "verificado" ? " verificado" : ""}${desvelados.has(m.id) ? " desvelado" : ""}`;
  if (repaso) li.style.setProperty("--color-tema", (TEMAS[nodo.pregunta.tema] || {}).color || "");
  li.setAttribute("aria-busy", PENDIENTE.has(m.estado));
  actualizarEtiqueta(nodo, m);

  li.querySelector(".velo").hidden = !velado;
  const fuentes = li.querySelector(".fuentes");
  fuentes.hidden = velado || !m.fuentes.length;
  if (p.fuentes !== m.fuentes.length) { p.fuentes = m.fuentes.length; pintarFuentes(fuentes, m.fuentes); }

  const cuerpo = li.querySelector(".cuerpo");
  cuerpo.hidden = velado || !m.texto;
  if (m.texto !== nodo.texto.previo) pintarTexto(cuerpo, m.texto, nodo.texto);

  const cancelar = li.querySelector(".cancelar");
  cancelar.hidden = !PENDIENTE.has(m.estado) || m.modo === "sin_apuntes";
  cancelar.disabled = !!m.cancelacion_pedida;
  poner(cancelar, m.cancelacion_pedida ? "Cancelando…" : "Cancelar respuesta");

  const aviso = li.querySelector(".aviso-msg");
  aviso.hidden = m.estado !== "error" && m.estado !== "enfriando";
  if (!aviso.hidden) pintarAviso(aviso, nodo, m);

  const pie = li.querySelector(".pie");
  pie.hidden = m.estado !== "ok" || velado || m.modo === "sin_apuntes";
  if (!pie.hidden) pintarPie(pie, nodo, m);

  // Fiabilidad: respuesta cortada por longitud y cifras que no están en los apuntes citados
  const md = m.medidas || {};
  li.querySelector(".nota-msg.limite").hidden = velado || m.estado !== "ok" || !md.limite;
  const cifras = li.querySelector(".nota-msg.cifras");
  const dudosas = Array.isArray(md.sin_fuente) ? md.sin_fuente : [];
  cifras.hidden = velado || m.estado !== "ok" || !dudosas.length;
  if (!cifras.hidden) poner(cifras, `Comprueba ${dudosas.length === 1 ? "esta cifra" : "estas cifras"}: ${dudosas.join(" · ")}. No ${dudosas.length === 1 ? "aparece" : "aparecen"} en los apuntes citados; puede${dudosas.length === 1 ? "" : "n"} ser correcta${dudosas.length === 1 ? "" : "s"}, pero ábrelos antes de estudiarla${dudosas.length === 1 ? "" : "s"}.`);
}

function actualizarEtiqueta(nodo, m) {
  const e = nodo.ia.querySelector(".etiqueta");
  const texto = etiqueta(m, nodo);
  if (e.textContent !== texto) e.textContent = texto;
  e.classList.toggle("simulada", m.estado === "ok" && m.modo === "simulado");
}

function pintarFuentes(caja, fuentes) {
  caja.replaceChildren();
  for (const f of fuentes) {
    const b = document.createElement("button");
    b.type = "button";
    b.style.setProperty("--color-tema", (TEMAS[f.tema] || {}).color || "");
    b.innerHTML = `<i aria-hidden="true"></i><span>${escapar(f.tema_titulo)} · ${escapar(f.titulo)}</span>`;
    b.title = f.fuente;
    b.setAttribute("aria-label", `Abrir el apunte «${f.titulo}», de ${f.tema_titulo}`);
    b.onclick = () => abrirFuente(f, b);
    caja.append(b);
  }
}

function pintarAviso(caja, nodo, m) {
  const titulo = caja.querySelector(".aviso-titulo");
  const detalle = caja.querySelector(".aviso-detalle");
  const boton = caja.querySelector(".reintentar");
  if (m.estado === "enfriando") {
    const t = m.termica || {};
    titulo.textContent = t.cortada ? "Respuesta interrumpida por temperatura" : "Pausa por temperatura";
    detalle.textContent = t.cortada
      ? `La Raspberry ha llegado a ${coma(t.temperatura)} °C y he parado para no forzarla. Lo escrito hasta ahora se conserva.`
      : `La Raspberry está a ${coma(t.temperatura)} °C. Volveré a responder cuando baje de ${coma(t.reanuda, 0)} °C.`;
  } else {
    titulo.textContent = "No he podido responder";
    detalle.textContent = explicarError(m.error);
  }
  const caliente = foto && foto.termica.estado === "enfriando";
  boton.disabled = caliente;
  boton.textContent = caliente ? "Reintentar cuando se enfríe" : "Reintentar";
  boton.onclick = () => preguntar(nodo.pregunta.texto, nodo.pregunta.detalle);
}

function explicarError(error = "") {
  if (/Ollama respondió (429|503)\b/i.test(error)) return "Ollama está ocupado o temporalmente no disponible. Espera unos segundos y pulsa Reintentar.";
  if (/conectar|no responde|refused/i.test(error)) return "Ollama no responde. Comprueba el equipo donde se ejecuta el modelo y pulsa Reintentar.";
  if (/404|not found|no tiene/i.test(error)) return "Ollama no tiene cargado el modelo configurado (ARCO_IA_MODELO).";
  if (/cortó/i.test(error)) return "Ollama cortó la respuesta a medias. Lo escrito se conserva; puedes reintentarlo.";
  if (/cerrando/i.test(error)) return "ARCO.AI se estaba cerrando.";
  return error || "Error desconocido.";
}

function pintarPie(pie, nodo, m) {
  const medida = pie.querySelector(".medida");
  const md = m.medidas;
  medida.textContent = md && md.tokens ? `${md.tokens} tokens · ${coma(md.total_s)} s${md.tokens_por_segundo ? ` · ${coma(md.tokens_por_segundo)} tokens/s` : ""}` : "";
  medida.title = medida.textContent ? "Medido por Ollama en esta respuesta" : "";
  const ampliar = pie.querySelector(".ampliar");
  ampliar.hidden = !!nodo.pregunta.detalle;
  ampliar.onclick = () => preguntar(nodo.pregunta.texto, true);
  const tema = nodo.pregunta.tema || (m.fuentes[0] && m.fuentes[0].tema);
  const otra = pie.querySelector(".otra");
  otra.hidden = !tema;
  otra.textContent = tema && TEMAS[tema] ? `Otra pregunta de ${CORTOS[tema] || TEMAS[tema].titulo}` : "Otra pregunta de este tema";
  otra.onclick = () => practicar(tema);
  const copiar = pie.querySelector(".copiar");
  copiar.onclick = () => copiarTexto(m.texto, copiar);
}

async function copiarTexto(texto, boton) {
  let ok = false;
  try { await navigator.clipboard.writeText(texto); ok = true; } catch {
    const t = document.createElement("textarea");   // sin contexto seguro (IP de la red local): plan B
    t.value = texto; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    document.body.append(t); t.select();
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    t.remove();
  }
  boton.textContent = ok ? "Copiada" : "No se ha podido copiar";
  setTimeout(() => { boton.textContent = "Copiar"; }, 1600);
}

// En pantallas anchas se desplaza la columna principal; en las estrechas, la página entera.
const desplazador = () => (getComputedStyle(principal).overflowY === "visible" ? document.scrollingElement : principal);

function aplicarMensajes(f) {
  const d = desplazador();
  const alFinal = d.scrollHeight - d.scrollTop - d.clientHeight < 160;
  for (const m of f.mensajes) {
    const par = mensajes.get(m.id) || {};
    par[m.rol] = m;
    mensajes.set(m.id, par);
  }
  const vivos = new Set(f.ids);
  for (const id of [...mensajes.keys()]) {
    if (!vivos.has(id)) {
      mensajes.delete(id);
      desvelados.delete(id);
      const n = nodos.get(id);
      if (n) { n.alumno.remove(); n.ia.remove(); nodos.delete(id); }
    }
  }
  for (const m of f.mensajes) {
    const nodo = nodos.get(m.id) || crearNodos(m.id);
    if (m.rol === "alumno") { nodo.pregunta = m; pintarAlumno(nodo, m); }
  }
  for (const m of f.mensajes) if (m.rol === "ia") pintarIA(nodos.get(m.id), m);
  $("volverChat").hidden = !mensajes.size;
  ponerModo(mensajes.size && !verPortada ? "conversacion" : "portada", !primeraCarga);
  if (f.mensajes.length && (alFinal || primeraCarga || seguirAlFinal)) {
    // la página entera (pantallas estrechas) no debe bajar hasta la instrumentación
    if (d === principal) d.scrollTop = d.scrollHeight;
    else d.scrollTop = Math.max(0, d.scrollTop + lista.getBoundingClientRect().bottom - (innerHeight - $("redactor").offsetHeight));
    seguirAlFinal = false;
  }
}

// ---------------------------------------------------------------- portada <-> conversación (FLIP del procesador)
function ponerModo(modo, animar) {
  if (raiz.dataset.modo === modo) return;
  raiz.dataset.modo = modo;
  $("consola").setAttribute("aria-hidden", modo !== "conversacion");
  if (!$("dialogoDado").open && !$("dialogoCentro").open) moverDado(ranuraDelModo(), animar);
  vigilarMonitor();
}
const ranuraDelModo = () => (raiz.dataset.modo === "conversacion" ? $("ranuraDado") : $("zocalo"));

// FLIP: se mide dónde estaba, se mueve en el DOM y se anima solo con transform (sin relayout en cada fotograma)
function moverDado(destino, animar) {
  const compacto = destino === $("ranuraDado") || destino === $("zocalo");
  dado.inert = compacto;                    // en la portada y en el panel no se eligen bloques: se abre el ampliado
  if (compacto && bloqueElegido) { bloqueElegido.classList.remove("elegido"); bloqueElegido = null; infoPorDefecto(); }
  if (dado.parentElement === destino) return;
  const antes = dado.getBoundingClientRect();
  destino.append(dado);
  if (!animar || movimientoReducido.matches || !antes.width) return;
  const despues = dado.getBoundingClientRect();
  if (!despues.width) return;
  dado.animate([
    { transformOrigin: "0 0", transform: `translate(${antes.left - despues.left}px, ${antes.top - despues.top}px) scale(${antes.width / despues.width})` },
    { transformOrigin: "0 0", transform: "none" },
  ], { duration: 400, easing: "cubic-bezier(.4, .14, .3, 1)" });
}

// ---------------------------------------------------------------- estado global: procesador, consola, LED y pulsador
const PALABRAS = { arrancando: "Arrancando", listo: "Lista", consultando: "Leyendo apuntes", generando: "Escribiendo", enfriando: "Enfriándose", proteccion: "Inferencia bloqueada", error: "Sin conexión con la IA" };

function bloqueoTermico() {
  const estado = foto?.termica.estado;
  if (estado === "alerta_firmware") return "El firmware señala alimentación, frecuencia o temperatura anómalas.";
  if (estado === "sin_firmware") return "La telemetría del firmware no está disponible.";
  if (estado === "sin_sensor" && sistema?.sensor_obligatorio) return "El sensor térmico no está disponible.";
  return "";
}

function respuestasPendientes() {
  return [...mensajes.values()].map((p) => p.ia).filter((m) => m && PENDIENTE.has(m.estado));
}

function calcularEstado() {
  if (sinServidor) return "error";
  if (!foto) return "arrancando";
  if (bloqueoTermico()) return "proteccion";
  if (foto.termica.estado === "enfriando") return "enfriando";
  const pendientes = respuestasPendientes();
  if (pendientes.some((m) => m.estado === "escribiendo")) return "generando";
  if (pendientes.length) return "consultando";
  if (foto.motor.modo === "arrancando") return "arrancando";
  if (!foto.motor.ok) return "error";
  return "listo";
}

let ritmo = { palabras: 0, t: 0 };
function detalleConsola(estado) {
  const pendientes = respuestasPendientes();
  const activa = pendientes.find((m) => m.estado !== "en_cola");
  if (sinServidor) return "El servidor de ARCO.AI no responde.";
  switch (estado) {
    case "consultando":
      return activa && activa.fuentes.length
        ? `Apuntes: ${activa.fuentes.map((f) => f.titulo).join(" · ")}`
        : `${pendientes.length} ${pendientes.length === 1 ? "pregunta" : "preguntas"} en cola`;
    case "generando": {
      const m = pendientes.find((x) => x.estado === "escribiendo");
      const palabras = m ? m.texto.trim().split(/\s+/).length : 0;
      // velocidad real de escritura: palabras por segundo vistas en la web
      const t = performance.now();
      if (ritmo.t && t - ritmo.t > 1500) {
        const pps = Math.max(0.1, (palabras - ritmo.palabras) / ((t - ritmo.t) / 1000));
        ritmo.pps = pps;
        ritmo.palabras = palabras; ritmo.t = t;
      } else if (!ritmo.t) { ritmo.palabras = palabras; ritmo.t = t; }
      return `${palabras} palabras${ritmo.pps ? ` · ${coma(ritmo.pps)} palabras/s` : ""}`;
    }
    case "enfriando": {
      const t = foto.termica;
      return `${coma(temperaturaActual ?? t.temperatura)} °C · vuelve por debajo de ${coma(t.reanuda, 0)} °C`;
    }
    case "proteccion": return bloqueoTermico();
    case "error": return foto && foto.motor.detalle || "";
    default: {
      ritmo = { palabras: 0, t: 0 };
      if (!foto) return "";
      if (foto.motor.modo === "simulado") return "Modo simulado: responde con el texto de los apuntes";
      if (foto.motor.modo === "ollama_pruebas") return "Streaming de apuntes";
      return foto.motor.ok ? `Lista para preguntar · ${foto.motor.detalle.split(" en ")[0]}` : "";
    }
  }
}

let pulsacionesVistas = null;
function pintarEstado() {
  const estado = calcularEstado();
  if (raiz.dataset.estado !== estado) raiz.dataset.estado = estado;
  const palabra = sinServidor ? "Servidor sin respuesta" : foto?.ia_detenida ? "Proceso IA detenido" : PALABRAS[estado];
  poner("estadoTexto", estado === "listo" && foto && foto.motor.modo === "simulado" ? "Lista (simulada)" : palabra);
  poner("consolaEstado", foto?.motor.modo === "ollama_pruebas" ? `${palabra} · demo simulada`
    : foto?.motor.modo === "ollama" && foto.motor.ok ? `${palabra} · Qwen` : palabra);
  poner("consolaDetalle", detalleConsola(estado));
  if ($("dialogoPulsadores").open) pintarPruebaPulsadores();
  if (!foto) return;

  // IA local
  const motor = foto.motor;
  poner("motor", foto.ia_detenida ? motor.detalle : motor.modo === "simulado" ? "Modo simulado: sin modelo, responde con el texto literal de los apuntes."
    : motor.modo === "ollama_pruebas" ? "Ollama de pruebas: streaming de apuntes."
    : motor.modo === "arrancando" ? "Arrancando…" : motor.detalle);
  $("comprobar").hidden = sinServidor || foto.ia_detenida || motor.ok || motor.modo === "arrancando";
  const medidas = [...mensajes.values()].map((p) => p.ia).filter((m) => m && m.medidas && m.medidas.tokens_por_segundo);
  const ultima = medidas[medidas.length - 1];
  poner("ultimaMedida", ultima ? `Última respuesta: ${coma(ultima.medidas.tokens_por_segundo)} tokens/s · ${ultima.medidas.tokens} tokens` : "");
  poner("cMotor", $("motor").textContent);
  poner("cMedida", $("ultimaMedida").textContent);
  $("cComprobar").hidden = $("comprobar").hidden;

  // LED: lo que hay realmente en el GPIO (lo escribe el hilo de respuestas)
  $("led").classList.toggle("encendido", foto.led);
  poner("ledTexto", foto.led ? "Encendido: la IA está trabajando" : "Apagado");

  // Pulsador: cada pulsación real (o simulada) hace parpadear el dibujo
  if (pulsacionesVistas !== null && foto.pulsaciones > pulsacionesVistas) {
    const p = $("pulsador");
    p.classList.add("pulsado");
    p.classList.toggle("rechazado", !foto.pulsacion_aceptada);
    setTimeout(() => p.classList.remove("pulsado", "rechazado"), 450);
    const b = document.querySelector(".boton-dado");
    b.classList.add("pulsado");
    b.classList.toggle("rechazado", !foto.pulsacion_aceptada);
    setTimeout(() => b.classList.remove("pulsado", "rechazado"), 450);
    poner("pulsadorTexto", foto.pulsacion_aceptada ? "Pulsado: pregunta de repaso enviada"
      : bloqueoTermico() ? "Pulsación ignorada: inferencia bloqueada"
      : foto.termica.estado === "enfriando" ? "Pulsación ignorada: la placa se está enfriando" : "Pulsación ignorada: ya hay preguntas esperando");
    clearTimeout(pintarEstado.temporizador);
    pintarEstado.temporizador = setTimeout(textoPulsador, 4000);
  }
  pulsacionesVistas = foto.pulsaciones;
  const cola = `Cola: ${foto.pendientes} de ${foto.max_pendientes}`;
  poner("cola", cola);
  $("cola").classList.toggle("llena", foto.pendientes >= foto.max_pendientes);
  poner("cCola", cola);
  // sin monitorización a la vista no se pide /api/metricas: la temperatura llega con /api/estado
  if (!relojMetricas && foto.termica.temperatura != null) temperaturaActual = foto.termica.temperatura;
  pintarTermica();
  pintarDado();
}

function textoPulsador() {
  poner("pulsadorTexto", sistema && sistema.simulado ? "Simulado: haz clic para pulsarlo" : "Lanza una pregunta de repaso");
}

// ---------------------------------------------------------------- bucle de actualización
// Espera larga: «¿hay algo nuevo desde la versión N?». El servidor contesta en cuanto
// cambia algo (o a los 20 s). En reposo son unas 3 peticiones por minuto y, aun así,
// una pulsación del botón físico aparece al instante.
let temporizador = null;
let enVuelo = false;
async function refrescar() {
  clearTimeout(temporizador);
  if (enVuelo) return;
  enVuelo = true;
  let pausa = 0;
  try {
    const esperar = primeraCarga || sinServidor ? 0 : 20;
    const sesion = foto ? `&sesion=${foto.sesion}` : "";
    const control = progresoMod?.controlActivo();
    const test = control ? `&control_test=${encodeURIComponent(control)}` : "";
    const f = await api(`/api/estado?desde=${version}&esperar=${esperar}${sesion}${test}`);
    if (cuenta.nombre && f.usuario && f.usuario !== cuenta.nombre) { location.reload(); return; }   // otra cuenta en otra pestaña
    if (foto && f.sesion !== foto.sesion) {
      // Los identificadores vuelven a empezar al reiniciar el servidor.
      lista.replaceChildren();
      mensajes.clear();
      nodos.clear();
      desvelados.clear();
      dadoAntes.largo.clear();
      dadoAntes.listo = false;
      pulsacionesVistas = null;
    }
    sinServidor = false;
    desfase = f.hora - Date.now() / 1000;
    foto = f;
    version = f.version;
    aplicarMensajes(f);
    progresoMod?.recibirGestos(control, f.acciones_test ?? []);
    primeraCarga = false;
    // mientras la IA escribe, como mucho 4 actualizaciones por segundo (la Pi escribe unas 5 palabras/s)
    pausa = respuestasPendientes().length ? 250 : 0;
  } catch {
    sinServidor = true;
    pausa = 2000;
  }
  enVuelo = false;
  pintarEstado();
  if (!document.hidden) temporizador = setTimeout(refrescar, pausa);
}
function refrescarPronto() { if (!enVuelo) { clearTimeout(temporizador); temporizador = setTimeout(refrescar, 0); } }

// Contador de segundos de espera: solo trabaja mientras hay una pregunta esperando
setInterval(() => {
  if (document.hidden) return;
  for (const m of respuestasPendientes()) if (m.estado === "activa" || m.estado === "en_cola") actualizarEtiqueta(nodos.get(m.id), m);
}, 1000);

// ---------------------------------------------------------------- telemetría real
const historia = [];
let temperaturaActual = null;
let ultimasMetricas = null;
let metricasEnVuelo = false;
async function metricas() {
  if (document.hidden || metricasEnVuelo) return;
  metricasEnVuelo = true;
  let m;
  try { m = await api("/api/metricas"); } catch { return; }
  finally { metricasEnVuelo = false; }
  if (document.hidden || !relojMetricas) return;
  const cpu = $("cpu");
  if (cpu.children.length !== m.cpu_nucleos.length) {
    cpu.innerHTML = m.cpu_nucleos.map(() => "<div><i></i><span></span></div>").join("");
    cpu.style.gridTemplateColumns = `repeat(${Math.min(m.cpu_nucleos.length, 4)}, 1fr)`;
  }
  m.cpu_nucleos.forEach((v, i) => {
    cpu.children[i].firstChild.style.transform = `scaleY(${Math.min(v, 100) / 100})`;
    poner(cpu.children[i].lastChild, Math.round(v));
  });
  cpu.setAttribute("aria-label", `Carga por núcleo: ${m.cpu_nucleos.map(Math.round).join(", ")} %`);
  poner("cpuTotal", Math.round(m.cpu));
  historia.push(m.cpu);
  if (historia.length > 60) historia.shift();
  $("historia").setAttribute("points", historia.map((v, i) => `${(120 - (historia.length - 1 - i) * 120 / 59).toFixed(1)},${(23 - v * 0.22).toFixed(1)}`).join(" "));

  poner("ramUsada", coma(m.memoria_usada_mb / 1024));
  poner("ramTotal", ` / ${coma(m.memoria_total_mb / 1024)} GB`);
  const barra = $("ramBarra");
  barra.style.transform = `scaleX(${m.memoria / 100})`;
  barra.classList.toggle("atencion", m.memoria >= 85);
  poner("ramNota", `${coma(m.memoria_disponible_mb / 1024)} GB disponibles`);
  $("ramEscala").setAttribute("aria-label", `Memoria en uso: ${Math.round(m.memoria)} %`);

  pintarProcesos(m.procesos || []);
  temperaturaActual = m.temperatura;
  ultimasMetricas = m;
  pintarTermica();
  pintarCpuDado(m);
  pintarDado();
}

const memoria = (mb) => (mb >= 1024 ? `${coma(mb / 1024)} GB` : `${mb} MB`);
function ollamaRemoto(motor) {
  if (motor?.modo !== "ollama" || !motor.ok) return false;
  try {
    const { hostname } = new URL(motor.detalle.split(" en ")[1]);
    return !["localhost", "127.0.0.1", "[::1]"].includes(hostname);
  } catch {
    return false;
  }
}

function pintarProcesos(lista) {
  const filas = { web: "procWeb", ia: "procIa", ollama: "procOllama" };
  for (const p of lista) {
    const fila = $(filas[p.id]);
    if (!fila) continue;
    const motor = foto?.motor;
    const remoto = p.id === "ollama" && ollamaRemoto(motor);
    const vivo = p.pids.length > 0 && (p.id !== "ollama" || (motor?.modo === "ollama" && motor.ok && !remoto));
    const [, cpu, ram] = fila.children;
    poner(cpu, vivo ? `${Math.round(p.cpu)} %` : "–");
    poner(ram, vivo ? memoria(p.memoria_mb) : "–");
    fila.classList.toggle("parado", !vivo);
    const sub = fila.querySelector("span");
    if (p.id === "web") poner(sub, `Flask · hilos: ${p.hilos.length ? p.hilos.join(" y ") : "ninguno"}`);
    if (p.id === "ia") poner(sub, vivo ? `apuntes y streaming · pid ${p.pids[0]}` : "no está en marcha");
    if (p.id === "ollama") poner(sub, remoto ? "ejecuta Qwen en otro equipo" : vivo ? `ejecuta el modelo · ${p.pids.length === 1 ? "1 proceso" : p.pids.length + " procesos"}`
      : motor?.modo === "simulado" || motor?.modo === "ollama_pruebas" ? "no se usa en modo simulado" : "sin métricas del motor");
  }
}

function pintarTermica() {
  const t = temperaturaActual;
  const enfriando = foto && foto.termica.estado === "enfriando";
  const barra = $("tempBarra");
  const umbrales = sistema ? sistema.termica : { pausa: 75, corte: 78, reanuda: 70 };
  if (t === null) {
    poner("temp", "–");
    barra.style.transform = "scaleX(0)";
    poner("tempPalabra", "Sin sensor.");
    poner("tempNota", sistema?.sensor_obligatorio ? "Inferencia bloqueada hasta recuperar el sensor térmico."
      : "En este equipo no hay protección térmica.");
    $("tempEscala").setAttribute("aria-label", "No hay sensor de temperatura");
    raiz.dataset.calor = "0";
    pintarCabecera(bloqueoTermico() ? "critico" : "sin", null);
    return;
  }
  poner("temp", coma(t));
  barra.style.transform = `scaleX(${Math.max(0, Math.min((t - 30) / 60, 1))})`;
  barra.classList.toggle("atencion", t >= 72 && t < umbrales.corte);
  barra.classList.toggle("critico", t >= umbrales.corte);
  const bloqueo = bloqueoTermico();
  poner("tempPalabra", bloqueo ? "Inferencia bloqueada." : enfriando ? "Enfriándose." : t >= 72 ? "Atención." : "Normal.");
  poner("tempNota", bloqueo || (enfriando ? `Pausa hasta bajar de ${coma(umbrales.reanuda, 0)} °C.`
    : `Pausa a ${coma(umbrales.pausa, 0)} °C · corte a ${coma(umbrales.corte, 0)} °C.`));
  $("tempEscala").setAttribute("aria-label", `Temperatura: ${coma(t)} grados`);
  raiz.dataset.calor = bloqueo || enfriando || t >= umbrales.pausa ? "1" : "0";
  pintarCabecera(bloqueo ? "critico" : enfriando || t >= 72 ? "atencion" : "ok", t);
}

// ---------------------------------------------------------------- botón «Estado de mi Raspberry» y centro de control
function pintarCabecera(nivel, t) {
  const luz = $("rpiLuz");
  if (luz.className !== `rpi-luz ${nivel}`) luz.className = `rpi-luz ${nivel}`;
  poner("rpiTemp", t === null ? "" : `${Math.round(t)} °C`);
  const palabra = { ok: "normal", atencion: "atención", critico: "inferencia bloqueada", sin: "sin sensor" }[nivel];
  $("abrirCentro").setAttribute("aria-label", `Estado de mi Raspberry: ${t === null ? "" : `${coma(t)} °C, `}${palabra}`);
  pintarCentro();
}

function anillo(id, fraccion) {
  const v = `${(Math.max(0, Math.min(fraccion, 1)) * 100).toFixed(1)} 100`;
  const e = $(id);
  if (e.style.strokeDasharray !== v) e.style.strokeDasharray = v;
}

function pintarCentro() {            // solo trabaja con la ventana abierta
  if (!$("dialogoCentro").open) return;
  const t = temperaturaActual;
  poner("cTemp", t === null ? "–" : coma(t));
  anillo("aTemp", t === null ? 0 : (t - 30) / 60);
  const nivel = $("rpiLuz").classList;
  $("mTemp").classList.toggle("atencion", nivel.contains("atencion"));
  $("mTemp").classList.toggle("critico", nivel.contains("critico"));
  poner("cTempNota", `${$("tempPalabra").textContent} ${$("tempNota").textContent}`);
  const m = ultimasMetricas;
  if (!m) return;
  poner("cCpu", Math.round(m.cpu));
  anillo("aCpu", m.cpu / 100);
  poner("cCpuNota", `${m.cpu_nucleos.length} núcleos`);
  const caja = $("cNucleos");
  if (caja.children.length !== m.cpu_nucleos.length) caja.innerHTML = m.cpu_nucleos.map(() => "<div><i></i></div>").join("");
  m.cpu_nucleos.forEach((v, i) => { caja.children[i].firstChild.style.transform = `scaleX(${Math.min(v, 100) / 100})`; });
  caja.setAttribute("aria-label", `Carga por núcleo: ${m.cpu_nucleos.map(Math.round).join(", ")} %`);
  poner("cRam", coma(m.memoria_usada_mb / 1024));
  poner("cRamNota", `de ${coma(m.memoria_total_mb / 1024)} GB · ${coma(m.memoria_disponible_mb / 1024)} GB libres`);
  anillo("aRam", m.memoria / 100);
  $("mRam").classList.toggle("atencion", m.memoria >= 85);
  const puntos = historia.map((v, i) => `${(120 - (historia.length - 1 - i) * 120 / 59).toFixed(1)},${(38 - v * 0.36).toFixed(1)}`);
  $("cHistoria").setAttribute("points", puntos.join(" "));
  $("cHistoriaArea").setAttribute("points", puntos.length ? `${puntos[0].split(",")[0]},40 ${puntos.join(" ")} 120,40` : "");
}

const centro = $("dialogoCentro");
function abrirCentro() {
  if (centro.open) return;
  const z = $("zocalo");
  if (dado.parentElement === z) { z.style.minWidth = `${z.offsetWidth}px`; z.style.minHeight = `${z.offsetHeight}px`; }   // la portada no se recoloca detrás
  moverDado($("ranuraCentro"), false);
  centro.classList.remove("cerrando");
  centro.showModal();
  pintarCentro();
  vigilarMonitor();                  // pide métricas al momento si no había nada vigilando
}
function cerrarCentro() {
  if (!centro.open || centro.classList.contains("cerrando")) return;
  if (movimientoReducido.matches || raiz.classList.contains("sin-movimiento")) { centro.close(); return; }
  centro.classList.add("cerrando");
  setTimeout(() => centro.close(), 170);
}
centro.addEventListener("cancel", (e) => { e.preventDefault(); cerrarCentro(); });   // Escape, con la transición de salida
centro.addEventListener("close", () => {
  centro.classList.remove("cerrando");
  moverDado(ranuraDelModo(), false);
  const z = $("zocalo");
  z.style.minWidth = z.style.minHeight = "";
  vigilarMonitor();
});
$("abrirCentro").addEventListener("click", abrirCentro);
$("cerrarCentro").addEventListener("click", cerrarCentro);
$("cComprobar").addEventListener("click", () => enviar(() => api("/api/comprobar", {})));

// Panel lateral: modo estudio (oculto, por defecto) o modo monitorización
function ponerPanel(visible, guardar = true) {
  raiz.classList.toggle("panel-lateral", visible);
  $("interruptorPanel").setAttribute("aria-checked", String(visible));
  poner("interruptorNota", visible ? "Modo monitorización: la placa en tiempo real junto al chat" : "Modo estudio: el chat ocupa todo el ancho");
  if (guardar) try { localStorage.setItem("arco-panel-lateral", visible ? "1" : "0"); } catch { /* sin almacenamiento */ }
  vigilarMonitor();
}
$("interruptorPanel").addEventListener("click", () => ponerPanel(!raiz.classList.contains("panel-lateral")));

// Una sola fuente de telemetría. Solo se pide mientras algo la enseña: panel lateral, centro de control,
// diagrama ampliado o el chip de la portada. En modo estudio con el chat abierto no hay ninguna petición.
let relojMetricas = null;
let relojHistorial = null;
function monitorVisible() {
  return !document.hidden && (raiz.classList.contains("panel-lateral") || raiz.dataset.modo !== "conversacion"
    || centro.open || $("dialogoDado").open);
}
function vigilarMonitor() {
  const activo = monitorVisible();
  if (activo && !relojMetricas) {
    relojMetricas = setInterval(metricas, 2000);
    relojHistorial = setInterval(leerHistorial, 30000);
    metricas();
    leerHistorial();
  } else if (!activo && relojMetricas) {
    clearInterval(relojMetricas);
    clearInterval(relojHistorial);
    relojMetricas = relojHistorial = null;
  }
}

// ---------------------------------------------------------------- portada: sistema y encendido
async function cargarSistema() {
  try { sistema = await api("/api/sistema"); } catch { return; }
  // la cabecera dice qué equipo se está midiendo: fuera de la placa no se finge que es la Raspberry
  const placa = sistema.placa ? sistema.placa.replace(/ Model B.*$/, "").replace(/ Rev .*$/, "") : null;
  if (placa) poner("placa", placa);
  else poner("placa", "Este equipo");
  const entorno = sistema.sensor_simulado ? "Temperatura simulada"
    : placa ? "Datos reales del sistema" : "CPU y RAM del equipo";
  poner("placaNota", sistema.version ? `${entorno} · ARCO.AI ${sistema.version}` : entorno);
  poner("centroSub", `${placa || "Este equipo (no es la Raspberry)"} · ${$("placaNota").textContent}`);
  poner("dPlaca", placa || "Este equipo, no es la Pi");
  $("avisoGpio").hidden = !sistema.aviso_gpio;
  if (sistema.aviso_gpio) poner("avisoGpio", sistema.aviso_gpio);
  poner("pinLed", `GPIO ${sistema.pin_led}`);
  poner("pinPulsador", `GPIO ${sistema.pin_pulsador}`);
  const p = $("pulsador");
  p.disabled = !sistema.simulado;
  p.setAttribute("aria-label", sistema.simulado ? "Simular el pulsador de la placa" : "Pulsador de la placa");
  textoPulsador();
  for (const [id, clave] of [["umbralPausa", "pausa"], ["umbralCorte", "corte"]]) {
    $(id).style.setProperty("--en", (sistema.termica[clave] - 30) / 60);
    $(id).title = `${clave === "pausa" ? "Pausa" : "Corte"} a ${sistema.termica[clave]} °C`;
  }
}

function encender() {  // solo la primera visita de la sesión: las pistas se iluminan una vez
  let visto = false;
  try { visto = sessionStorage.getItem("arco-encendido") === "1"; sessionStorage.setItem("arco-encendido", "1"); } catch { /* sin almacenamiento */ }
  if (visto || movimientoReducido.matches || raiz.classList.contains("sin-movimiento")) return;
  raiz.classList.add("arranque");                      // el chip se «dibuja» una vez (stroke-dashoffset)
  setTimeout(() => raiz.classList.remove("arranque"), 1600);
  document.querySelectorAll(".pista").forEach((p, i) => {
    setTimeout(() => p.classList.add("activa"), 150 + i * 110);
    setTimeout(() => p.classList.remove("activa"), 900 + i * 110);
  });
}

// ---------------------------------------------------------------- cajón de apuntes
let origenCajon = null;
async function abrirFuente(f, boton) {
  try {
    const a = await api(`/api/apunte?tema=${encodeURIComponent(f.tema)}&titulo=${encodeURIComponent(f.titulo)}`);
    const d = $("dialogoFuente");
    d.style.setProperty("--color-tema", (TEMAS[f.tema] || {}).color || "");
    poner("fuenteTema", a.tema_titulo);
    poner("fuenteTitulo", a.titulo);
    $("fuenteTexto").innerHTML = markdown(a.texto);
    poner("fuenteRef", a.fuente);
    origenCajon = boton;
    d.showModal();
  } catch (e) { avisar(e.message); }
}
// Chromium ya devuelve el foco al botón que abrió el cajón; esto es solo por si no lo hace
$("dialogoFuente").addEventListener("close", () => {
  if (origenCajon && (!document.activeElement || document.activeElement === document.body)) origenCajon.focus();
});

// ---------------------------------------------------------------- redactor, teclado y placa
const campo = $("pregunta");
if (innerWidth < 520) campo.placeholder = "Escribe tu pregunta";
function ajustarAltura() { campo.style.height = "auto"; campo.style.height = `${Math.min(campo.scrollHeight, 170)}px`; }
campo.addEventListener("input", ajustarAltura);
campo.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("formulario").requestSubmit(); }
});
$("formulario").addEventListener("submit", (e) => {
  e.preventDefault();
  const texto = campo.value.trim();
  if (!texto) { avisar("Escribe una pregunta o elige un tema para practicar."); campo.focus(); return; }
  campo.value = "";
  ajustarAltura();
  preguntar(texto).then((ok) => {   // si no se ha aceptado, la pregunta vuelve al campo
    if (!ok && !campo.value) { campo.value = texto; ajustarAltura(); }
  });
});
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== campo && !document.querySelector("dialog[open]")) { e.preventDefault(); campo.focus(); }
});
$("comprobar").addEventListener("click", () => enviar(() => api("/api/comprobar", {})));
$("pulsador").addEventListener("click", () => { if (sistema && sistema.simulado) enviar(() => api("/api/simular-pulsador", {})); });

// Pestaña oculta: se pausan animaciones y peticiones
document.addEventListener("visibilitychange", () => {
  raiz.classList.toggle("pausado", document.hidden);
  vigilarMonitor();
  if (!document.hidden) refrescar();
});

// ---------------------------------------------------------------- el procesador vivo
// Cada bloque del diagrama es una pieza real del código. Lo que se mueve lo mueve el backend:
// una pregunta nueva cruza la cola de ida, cada trozo de respuesta cruza la de vuelta, cada
// cambio de versión del estado hace destellar el Lock, etc.
const INFO = {
  flask: ["Servidor web Flask (proceso 1). Atiende la web con varios hilos. /api/estado es una espera larga: contesta en cuanto cambia algo, gracias a una Condition sobre el mismo Lock.", "arco/servidor.py"],
  pulsador: ["Hilo 1, del pulsador. Pasa casi todo el tiempo bloqueado esperando el GPIO27. Al pulsar mete una pregunta de repaso en la cola. La cifra cuenta las pulsaciones de esta sesión.", "arco/hilos.py · hilo_pulsador"],
  respuestas: ["Hilo 2, de respuestas. Espera los trozos que manda el proceso IA por la cola de respuestas, los guarda en el estado (dentro del Lock) y enciende o apaga el LED del GPIO17.", "arco/hilos.py · hilo_respuestas"],
  registro: ["El hilo de registro guarda respuestas del tutor, pulsaciones y muestras de temperatura y CPU cada 30 s. Las rutas web también usan SQLite para las cuentas y los cuestionarios. La cifra cuenta las escrituras del hilo en esta sesión.", "arco/registro.py · hilo_registro"],
  estado: ["Estado compartido. Mensajes, LED y temperatura se leen y escriben siempre dentro del mismo Lock. Cada cambio sube la versión (la cifra) y despierta a la web: por eso destella.", "arco/estado.py"],
  colas: ["Dos multiprocessing.Queue unen los procesos: preguntas (web → IA, arriba) y respuestas (IA → web, abajo). Cada punto que cruza es un mensaje real. La cifra es la ocupación de la cola de preguntas.", "arco/__main__.py"],
  cache: ["Metáfora para estudiar: cada casilla es un apartado de los apuntes (una fila por tema). Brilla mientras la IA lo usa como fuente. La primera vez que se usa cuenta como fallo y la casilla se «carga» de izquierda a derecha; las siguientes son aciertos y solo destellan. No es la caché del procesador.", "arco/biblioteca.py"],
  etapas: ["Metáfora para estudiar: las etapas de una pregunta. IF: en la cola. ID: buscando en los apuntes. EX: Ollama procesa la pregunta. WB: el texto llega a la pantalla. Hay un solo proceso IA, así que solo la cola se solapa con las demás etapas.", "arco/ia.py"],
  vigilante: ["Hilo 4, vigilante, dentro del proceso IA. Solo existe mientras Ollama trabaja: mira la temperatura cada segundo y corta la respuesta si se pasa del límite, aunque Ollama todavía no haya enviado nada.", "arco/ia.py · Vigilante"],
  cpu: ["Carga real de los núcleos de este equipo, leída con psutil cada 2 s.", "arco/metricas.py"],
  ollama: ["Ollama ejecuta el modelo. El proceso IA le habla por HTTP y recibe la respuesta en streaming. Las cifras de CPU y memoria se muestran cuando el modelo se ejecuta en este equipo.", "arco/motor.py"],
  led: ["LED en el GPIO17: encendido mientras la IA trabaja. Lo controla el hilo de respuestas.", "arco/hardware.py"],
  boton: ["Pulsador en el GPIO27: lanza una pregunta de repaso al azar. Si ya hay preguntas esperando o la placa está caliente, la pulsación se ignora.", "arco/hardware.py · arco/hilos.py"],
};
const SVG = "http://www.w3.org/2000/svg";
const celdas = new Map();        // "tema|título" -> <rect>
let bloqueElegido = null;
let dadoAntes = { version: null, ids: new Set(), largo: new Map(), ida: 0, vuelta: 0 };
let cacheResumen = { aciertos: 0, fallos: 0 };
let registroInfo = null;

const quieto = () => movimientoReducido.matches || document.hidden || raiz.dataset.calor === "1" || raiz.classList.contains("sin-movimiento")
  || !relojMetricas || $("ranuraDado").contains(dado) && !raiz.classList.contains("panel-lateral");

// El alumno puede parar todas las animaciones (se recuerda en este navegador)
function ponerMovimiento(parado) {
  raiz.classList.toggle("sin-movimiento", parado);
  const b = $("pausarMovimiento");
  b.setAttribute("aria-pressed", String(parado));
  b.querySelector("span").textContent = parado ? "Reanudar animación" : "Pausar animación";
  b.querySelector("path").setAttribute("d", parado ? "M7 5l8 5-8 5z" : "M7 5v10M13 5v10");
  try { localStorage.setItem("arco-sin-movimiento", parado ? "1" : "0"); } catch { /* sin almacenamiento */ }
}
$("pausarMovimiento").addEventListener("click", () => ponerMovimiento(!raiz.classList.contains("sin-movimiento")));
try { if (localStorage.getItem("arco-sin-movimiento") === "1") ponerMovimiento(true); } catch { /* sin almacenamiento */ }

function construirCeldas(temas) {
  const caja = $("celdas");
  caja.replaceChildren();
  celdas.clear();
  temas.forEach((t, fila) => {
    const y = 88 + fila * 12;
    const color = (TEMAS[t.id] || {}).color || "#7D89A8";
    const tic = document.createElementNS(SVG, "rect");
    Object.entries({ x: 211, y, width: 3, height: 9, class: "tic" }).forEach(([k, v]) => tic.setAttribute(k, v));
    tic.style.setProperty("--color-tema", color);
    caja.append(tic);
    (t.apartados || []).forEach((titulo, i) => {
      const r = document.createElementNS(SVG, "rect");
      Object.entries({ x: (218 + i * 8.6).toFixed(1), y, width: 7.2, height: 9, rx: 1, class: "celda" }).forEach(([k, v]) => r.setAttribute(k, v));
      r.style.setProperty("--color-tema", color);
      const titulo2 = document.createElementNS(SVG, "title");
      titulo2.textContent = `${t.titulo} · ${titulo}`;
      r.append(titulo2);
      caja.append(r);
      celdas.set(`${t.id}|${titulo}`, r);
    });
  });
}

function pintarCpuDado(m) {
  const caja = $("nucleosDado");
  const n = Math.min(m.cpu_nucleos.length, 4);
  if (caja.childElementCount !== n * 2) {
    caja.replaceChildren();
    const ancho = (116 - (n - 1) * 6) / n;
    for (let i = 0; i < n; i++) {
      const x = (38 + i * (ancho + 6)).toFixed(1);
      for (const [cls, extra] of [["barra-nucleo", {}], ["carga", {}]]) {
        const r = document.createElementNS(SVG, "rect");
        Object.entries({ x, y: 258, width: ancho.toFixed(1), height: 56, rx: 1.5, class: cls, ...extra }).forEach(([k, v]) => r.setAttribute(k, v));
        caja.append(r);
      }
    }
  }
  // con más de 4 núcleos (un PC) se agrupan de 4 en 4 para que el dibujo no cambie
  const grupos = Array.from({ length: n }, (_, i) => {
    const parte = m.cpu_nucleos.filter((_, j) => j % n === i);
    return parte.reduce((a, b) => a + b, 0) / parte.length;
  });
  grupos.forEach((v, i) => { caja.children[i * 2 + 1].style.transform = `scaleY(${Math.min(v, 100) / 100})`; });
  poner("dCpu", `${Math.round(m.cpu)} %`);
}

function etapaDe(m) {
  if (m.estado === "en_cola") return "IF";
  if (m.estado === "activa") return m.fuentes.length ? "EX" : "ID";
  if (m.estado === "escribiendo") return "WB";
  return null;
}

function destellar(el, keyframes, ms) {
  if (quieto() || !el.animate) return;
  el.animate(keyframes, { duration: ms, easing: "cubic-bezier(.2, 0, .38, .9)" });
}
function cruzar(paquete, sentido) {
  destellar(paquete, [
    { opacity: 0, transform: "translateX(0)" },
    { opacity: 1, offset: 0.2 },
    { opacity: 0, transform: `translateX(${sentido * 24}px)` },
  ], 520);
}

function pintarDado() {
  if (!foto) return;
  const pendientes = respuestasPendientes();
  const ahoraMs = performance.now();

  // Estado + Lock: la versión sube con cada cambio protegido por el Lock
  poner("dVersion", `v${foto.version}`);
  if (dadoAntes.version !== null && foto.version !== dadoAntes.version) {
    destellar($("bEstado").querySelector("rect"), [{ fill: "rgba(240, 178, 122, .32)", stroke: "#F0B27A" }, {}], 420);
  }
  dadoAntes.version = foto.version;

  // Colas: una pregunta nueva cruza a la derecha; cada trozo de respuesta, a la izquierda
  const ids = new Set(mensajes.keys());
  const nuevas = dadoAntes.listo && [...ids].some((id) => !dadoAntes.ids.has(id));
  let crece = false;
  for (const [id, par] of mensajes) {
    const largo = par.ia ? par.ia.texto.length + par.ia.fuentes.length * 1000 + (par.ia.estado === "ok" ? 1e6 : 0) : 0;
    if (dadoAntes.largo.has(id) && dadoAntes.largo.get(id) !== largo) crece = true;
    dadoAntes.largo.set(id, largo);
  }
  for (const id of dadoAntes.largo.keys()) if (!ids.has(id)) dadoAntes.largo.delete(id);
  dadoAntes.ids = ids;
  dadoAntes.listo = true;
  if (nuevas && ahoraMs - dadoAntes.ida > 300) { dadoAntes.ida = ahoraMs; cruzar($("paqueteIda"), 1); }
  if (crece && ahoraMs - dadoAntes.vuelta > 300) {
    dadoAntes.vuelta = ahoraMs;
    cruzar($("paqueteVuelta"), -1);
    if (pendientes.some((m) => m.estado === "escribiendo" && m.modo === "ollama" && !foto.ia_detenida)) destellar($("bOllama").querySelector(".region"), [{ stroke: "#8DB6FF", strokeWidth: 2 }, {}], 300);
  }
  poner("dCola", `${foto.pendientes}/${foto.max_pendientes}`);
  poner("dPulsaciones", foto.pulsaciones ? `×${foto.pulsaciones}` : "");

  // Retirada: la pregunta que acaba de terminar bien «sale» por WB con un destello verde
  const pendientesAhora = new Set(pendientes.map((m) => m.id));
  for (const id of dadoAntes.pendientes || []) {
    const par = mensajes.get(id);
    if (!pendientesAhora.has(id) && par && par.ia && par.ia.estado === "ok") {
      destellar(document.querySelector("[data-etapa=WB] rect"), [{ fill: "rgba(69, 208, 160, .35)", stroke: "#45D0A0" }, {}], 600);
      break;
    }
  }
  dadoAntes.pendientes = pendientesAhora;

  // Etapas (metáfora): dónde está cada pregunta pendiente
  const porEtapa = { IF: [], ID: [], EX: [], WB: [] };
  for (const m of pendientes) { const e = etapaDe(m); if (e) porEtapa[e].push(m.id); }
  document.querySelectorAll("#bEtapas .etapa").forEach((g) => {
    const lista2 = porEtapa[g.dataset.etapa].sort((a, b) => a - b);
    g.classList.toggle("llena", lista2.length > 0);
    poner(g.querySelector(".ocupa"), lista2.length ? `#${lista2[0]}${lista2.length > 1 ? "+" : ""}` : "");
  });

  // Caché de apuntes (metáfora): usadas en la sesión, activas ahora, aciertos y fallos
  const vistas = new Set();
  const activas = new Set();
  const cargando = new Set();   // apartados que se usan ahora por primera vez: «fallo», se cargan
  let aciertos = 0, fallos = 0;
  for (const id of [...mensajes.keys()].sort((a, b) => a - b)) {
    const m = mensajes.get(id).ia;
    if (!m || !m.fuentes.length) continue;
    for (const f of m.fuentes) {
      const clave = `${f.tema}|${f.titulo}`;
      const nueva = !vistas.has(clave);
      if (nueva) { fallos++; vistas.add(clave); } else aciertos++;
      if (PENDIENTE.has(m.estado)) { activas.add(clave); if (nueva) cargando.add(clave); }
    }
  }
  cacheResumen = { aciertos, fallos };
  for (const [clave, r] of celdas) {
    const activa = activas.has(clave);
    const usada = vistas.has(clave) && !activa;
    if (r.classList.contains("activa") !== activa) {
      r.classList.toggle("activa", activa);
      // al entrar en uso: un fallo «carga» la casilla de izquierda a derecha; un acierto solo destella
      if (activa) destellar(r, cargando.has(clave)
        ? [{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }]
        : [{ opacity: 1 }, { opacity: 0.35 }, { opacity: 1 }], cargando.has(clave) ? 380 : 320);
    }
    if (r.classList.contains("usada") !== usada) r.classList.toggle("usada", usada);
  }

  // Vigilante: existe mientras Ollama trabaja (EX o WB)
  const trabaja = porEtapa.EX.length + porEtapa.WB.length > 0;
  $("bVigilante").classList.toggle("vivo", trabaja);
  poner("dTemp", temperaturaActual === null ? "–" : `${Math.round(temperaturaActual)} °C`);

  // LED real
  document.querySelector(".led-dado").classList.toggle("encendido", foto.led);

  // Ollama
  const motor = foto.motor;
  const simulado = motor.modo === "simulado";
  $("bOllama").classList.toggle("trabaja", trabaja && motor.modo === "ollama" && !foto.ia_detenida);
  poner("dModelo", simulado ? "sin modelo" : motor.modo === "ollama_pruebas" ? "simulado" : motor.ok ? motor.detalle.split(" en ")[0] : motor.modo === "arrancando" ? "comprobando…" : "sin conexión");
  poner("dOllama", simulado || motor.modo === "ollama_pruebas" ? "modo simulado" : porEtapa.WB.length ? "envía texto" : porEtapa.EX.length ? "procesa la pregunta" : motor.ok ? "esperando" : "");
  const o = ultimasMetricas && (ultimasMetricas.procesos || []).find((p) => p.id === "ollama");
  poner("dOllamaUso", ollamaRemoto(motor) ? "inferencia remota"
    : simulado || motor.modo === "ollama_pruebas" ? "no se usa"
    : !motor.ok ? "sin métricas" : o?.pids.length ? `CPU ${Math.round(o.cpu)} % · ${memoria(o.memoria_mb)}` : "sin proceso local");

  // Registro (lo actualiza leerHistorial)
  poner("dRegistro", registroInfo && registroInfo.activo ? String(registroInfo.escrituras) : "–");

  if (!bloqueElegido) infoPorDefecto();
}

function infoPorDefecto() {
  const { aciertos, fallos } = cacheResumen;
  const caja = $("dadoInfo");
  const texto = aciertos + fallos
    ? `Caché de apuntes en esta sesión: ${aciertos} ${aciertos === 1 ? "acierto" : "aciertos"} y ${fallos} ${fallos === 1 ? "fallo" : "fallos"}. Toca un bloque para ver qué parte del código es.`
    : "Toca o señala un bloque para ver qué parte del código es y qué dato real lo mueve.";
  if (caja.dataset.clave !== texto) { caja.dataset.clave = texto; caja.textContent = texto; }
  caja.dataset.defecto = "";
}

function mostrarInfo(bloque) {
  const [texto, codigo] = INFO[bloque.dataset.info] || ["", ""];
  const caja = $("dadoInfo");
  caja.dataset.clave = "";
  delete caja.dataset.defecto;
  caja.textContent = texto + " ";
  const c = document.createElement("code");
  c.textContent = codigo;
  caja.append(c);
}

document.querySelectorAll("#chip .bloque").forEach((b) => {
  const [texto] = INFO[b.dataset.info] || [""];
  b.setAttribute("role", "button");
  // el nombre accesible empieza por el rótulo visible (WCAG 2.5.3) y sigue con la explicación
  const visible = [...b.querySelectorAll("text:not(.dato)")].map((t) => t.textContent).join(" ").trim() || b.dataset.info;
  b.setAttribute("aria-label", `${visible}. ${texto}`);
  const elegir = () => {
    if (bloqueElegido && bloqueElegido !== b) bloqueElegido.classList.remove("elegido");
    bloqueElegido = b;
    b.classList.add("elegido");
    mostrarInfo(b);
  };
  b.addEventListener("pointerenter", () => mostrarInfo(b));
  b.addEventListener("pointerleave", () => { if (bloqueElegido) mostrarInfo(bloqueElegido); else infoPorDefecto(); });
  b.addEventListener("focus", elegir);
  b.addEventListener("click", elegir);
  b.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); elegir(); } });
});
document.addEventListener("pointerdown", (e) => {   // tocar fuera del diagrama suelta el bloque elegido
  if (bloqueElegido && !e.target.closest("#chip")) { bloqueElegido.classList.remove("elegido"); bloqueElegido = null; infoPorDefecto(); }
});

// Pulsar la placa (portada o panel lateral) abre el diagrama ampliado, con la explicación de cada bloque
const ranuraLateral = $("ranuraDado");
const zocalo = $("zocalo");
let origenDado = null;
function abrirDadoAmpliado(e) {
  const origen = e.currentTarget;
  if (dado.parentElement !== origen) return;
  origenDado = origen;
  if (origen === zocalo) { zocalo.style.minWidth = `${zocalo.offsetWidth}px`; zocalo.style.minHeight = `${zocalo.offsetHeight}px`; }   // la portada no se recoloca detrás
  moverDado($("ranuraAmpliada"), false);
  $("dialogoDado").showModal();
  vigilarMonitor();
}
for (const r of [ranuraLateral, zocalo]) {
  r.addEventListener("click", abrirDadoAmpliado);
  r.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); abrirDadoAmpliado(e); } });
}
$("dialogoDado").addEventListener("close", () => {
  moverDado(ranuraDelModo(), false);
  zocalo.style.minWidth = zocalo.style.minHeight = "";
  vigilarMonitor();
  if (origenDado && origenDado.contains(dado) && origenDado.offsetParent) origenDado.focus();
  origenDado = null;
});

// ---------------------------------------------------------------- historial (SQLite, solo lectura)
async function leerHistorial() {
  if (document.hidden) return null;
  try { registroInfo = await api("/api/historial"); } catch { return null; }
  const d = registroInfo.datos;
  if (!registroInfo.activo) poner("registroResumen", registroInfo.motivo || "El registro no está activo.");
  else if (d && d.sesion) {
    const s = d.sesion;
    poner("registroResumen", `${s.n || 0} ${s.n === 1 ? "respuesta" : "respuestas"} en esta sesión · ${registroInfo.escrituras} escrituras · ${d.historico} en total`);
  }
  poner("registroEstado", registroInfo.activo ? "SQLite activo" : "SQLite parado");
  pintarDado();
  return registroInfo;
}

function polilinea(serie, indice, ancho, alto, min, max) {
  if (serie.length < 2) return "";
  const t0 = serie[0][0], t1 = serie[serie.length - 1][0] || t0 + 1;
  return serie.filter((p) => p[indice] !== null && p[indice] !== undefined)
    .map((p) => `${(((p[0] - t0) / (t1 - t0 || 1)) * ancho).toFixed(1)},${(alto - ((Math.min(max, Math.max(min, p[indice])) - min) / (max - min)) * alto).toFixed(1)}`).join(" ");
}

// Conversaciones guardadas del propio alumno, de 10 en 10 hacia atrás (nunca todas en memoria)
let conversacionesAntes = null;
async function cargarConversaciones(reiniciar) {
  const lista = $("listaConversaciones");
  if (reiniciar) { lista.replaceChildren(); conversacionesAntes = null; }
  let d;
  try { d = await api(`/api/conversaciones?limite=10${conversacionesAntes ? `&antes=${conversacionesAntes}` : ""}`); } catch { return; }
  for (const c of d.conversaciones) {
    const li = document.createElement("li");
    const fecha = new Date(c.momento * 1000).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    li.innerHTML = `<details><summary><span class="conv-pregunta"></span><span class="conv-fecha">${escapar(fecha)}${c.tema && TEMAS[c.tema] ? " · " + escapar(TEMAS[c.tema].titulo) : ""}</span></summary>
      <div class="texto"></div></details>`;
    li.querySelector(".conv-pregunta").textContent = c.pregunta || "";
    li.querySelector(".texto").innerHTML = c.texto ? markdown(c.texto) : `<p class="vacio">${c.estado === "ok" ? "Sin texto guardado." : "Sin respuesta (" + escapar(c.estado || "") + ")."}</p>`;
    lista.append(li);
    conversacionesAntes = c.id;
  }
  if (!lista.children.length) lista.innerHTML = '<li class="vacio">Todavía no hay conversaciones guardadas.</li>';
  $("masConversaciones").hidden = !d.mas;
}
$("masConversaciones").addEventListener("click", () => cargarConversaciones(false));

async function abrirHistorial() {
  const d = $("dialogoHistorial");
  d.showModal();
  cargarConversaciones(true);
  const caja = $("historial");
  caja.innerHTML = '<p class="cargando">Leyendo la base de datos…</p>';
  const h = await leerHistorial();
  if (!h) { caja.innerHTML = '<p class="vacio">No se ha podido leer el historial: el servidor no responde.</p>'; return; }
  if (!h.activo || !h.datos) {
    caja.innerHTML = `<p class="vacio">${escapar(h.motivo || "Todavía no hay datos guardados.")}</p>`;
    return;
  }
  const { sesion: s, por_tema: temas, ultimas, serie, historico } = h.datos;
  const cifra = (v, d = 0) => (v === null || v === undefined ? "–" : coma(v, d));
  const pulsos = Object.entries(s.pulsaciones || {}).map(([k, n]) => `${n} ${k}`).join(", ") || "ninguna";
  const temaNombre = (t) => (TEMAS[t] ? TEMAS[t].titulo : t === "libre" ? "Sin tema" : t);
  const maxTema = Math.max(1, ...Object.values(temas));
  const ancho = 600, alto = 150;
  caja.innerHTML = `
    <dl class="cifras-historial">
      <div><dt>Respuestas</dt><dd>${s.n || 0}</dd></div>
      <div><dt>Con apuntes</dt><dd>${s.ok || 0}</dd></div>
      <div><dt>Fuera del temario</dt><dd>${s.fuera || 0}</dd></div>
      <div><dt>Errores</dt><dd>${s.errores || 0}</dd></div>
      <div><dt>Cortes por calor</dt><dd>${s.calor || 0}</dd></div>
      <div><dt>Espera media</dt><dd>${cifra(s.espera, 1)} s</dd></div>
      <div><dt>Velocidad media</dt><dd>${s.tokens_s ? cifra(s.tokens_s, 1) + " t/s" : "–"}</dd></div>
      <div><dt>Cortadas por longitud</dt><dd>${s.limite || 0}</dd></div>
    </dl>
    <div class="historial-rejilla">
      <section>
        <h3>Temperatura y CPU, últimas 2 horas</h3>
        ${serie.length > 1 ? `<svg class="grafica serie" viewBox="0 0 ${ancho} ${alto + 20}" role="img" aria-label="Temperatura y CPU guardadas cada 30 segundos">
          <line class="eje" x1="0" y1="${alto}" x2="${ancho}" y2="${alto}"/>
          <polyline class="cpu" points="${polilinea(serie, 2, ancho, alto, 0, 100)}"/>
          <polyline class="temp" points="${polilinea(serie, 1, ancho, alto, 20, 90)}"/>
          <text x="0" y="${alto + 16}">${new Date(serie[0][0] * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" })}</text>
          <text x="${ancho}" y="${alto + 16}" text-anchor="end">${new Date(serie[serie.length - 1][0] * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" })}</text>
        </svg>
        <p class="leyenda"><span><i></i>Temperatura (20–90 °C)</span><span class="c"><i></i>CPU (0–100 %)</span></p>`
        : '<p class="vacio">Aún no hay muestras: el hilo de registro guarda una cada 30 s.</p>'}
        <h3 style="margin-top:22px">Últimas respuestas</h3>
        ${ultimas.length ? `<table class="tabla-lab"><thead><tr><th>Hora</th><th>Origen</th><th>Tema</th><th>Estado</th><th>Total</th></tr></thead><tbody>
          ${ultimas.map((u) => `<tr><td>${new Date(u.momento * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" })}</td>
            <td>${escapar(u.origen || "")}</td><td>${escapar(u.tema ? temaNombre(u.tema) : "–")}</td>
            <td>${escapar(u.modo === "sin_apuntes" ? "fuera del temario" : u.estado)}${u.limite ? " · cortada" : ""}</td><td>${u.total_s ? cifra(u.total_s, 1) + " s" : "–"}</td></tr>`).join("")}
        </tbody></table>` : '<p class="vacio">Todavía no hay respuestas en esta sesión.</p>'}
      </section>
      <section>
        <h3>Preguntas por tema</h3>
        ${Object.keys(temas).length ? `<ul class="temas-historial">${Object.entries(temas).map(([t, n]) =>
          `<li style="--color-tema:${(TEMAS[t] || {}).color || "#7D89A8"}"><span>${escapar(temaNombre(t))}</span><b style="transform:scaleX(${n / maxTema})"></b><span>${n}</span></li>`).join("")}</ul>`
          : '<p class="vacio">Sin datos.</p>'}
        <h3 style="margin-top:22px">Pulsador</h3>
        <p class="vacio">Pulsaciones en esta sesión: ${escapar(pulsos)}.</p>
        <p class="vacio" style="margin-top:14px">Tus respuestas guardadas, todas las sesiones: ${historico}.</p>
      </section>
    </div>`;
}
$("abrirHistorial").addEventListener("click", abrirHistorial);
$("verHistorial").addEventListener("click", abrirHistorial);

// ---------------------------------------------------------------- prueba de los GPIO
let ultimaListaPulsadores = "";
function pintarPruebaPulsadores() {
  poner("pulsadoresModo", sinServidor || !sistema ? "Sin conexión con ARCO. Las lecturas que se ven son las últimas recibidas."
    : sistema.simulado ? "Modo simulado. Los botones de abajo prueban el repaso con pines virtuales."
    : "GPIO real. Pulsa el módulo físico y mira si cambia la señal. Observa también la luz del módulo.");
  for (const tarjeta of $("modulosPulsador").children) {
    const info = foto?.pulsadores?.[tarjeta.dataset.modulo];
    poner(tarjeta.querySelector(".nivel-pulsador"), !info ? "Señal aún sin leer"
      : info.pulsado ? "Bajo · pulsado" : "Alto · suelto");
    poner(tarjeta.querySelector(".cuenta-pulsador"),
      `${info?.detectadas ?? 0} detectadas · ${info?.aceptadas ?? 0} enviadas al tutor`);
    poner(tarjeta.querySelector(".estado-led-prueba"), `Salida LED: ${foto?.led ? "encendida" : "apagada"}`);
  }
  const clave = foto ? `${foto.sesion}/${foto.pulsaciones}` : "";
  if (clave === ultimaListaPulsadores) return;
  ultimaListaPulsadores = clave;
  const eventos = foto?.eventos_pulsador ?? [];
  $("pulsadoresVacio").hidden = eventos.length > 0;
  $("eventosPulsador").replaceChildren(...eventos.map((evento) => {
    const linea = document.createElement("li");
    const resultado = evento.aceptada ? "repaso enviado" : evento.motivo || "repaso rechazado";
    linea.textContent = `#${evento.numero} · Módulo ${evento.modulo} · ${resultado}`;
    return linea;
  }));
}

async function accionPulsador(boton, ruta, mensaje) {
  boton.disabled = true;
  poner("pulsadoresResultado", "");
  try {
    await api(ruta, {});
    poner("pulsadoresResultado", mensaje);
  } catch (error) {
    poner("pulsadoresResultado", error.message);
  } finally {
    boton.disabled = false;
  }
}

$("abrirPulsadores").addEventListener("click", async () => {
  if (!sistema) await cargarSistema();
  const lista = $("modulosPulsador");
  lista.replaceChildren();
  poner("pulsadoresResultado", "");
  const aviso = [sistema?.aviso_gpio, sistema?.aviso_modulo_extra].filter(Boolean).join(" ");
  poner("pulsadoresAviso", aviso);
  $("pulsadoresAviso").hidden = !aviso;
  $("probarRepasoWeb").hidden = !sistema || sistema.simulado;
  for (const modulo of sistema?.modulos_pulsador ?? []) {
    const tarjeta = document.createElement("section");
    tarjeta.className = "modulo-pulsador";
    tarjeta.dataset.modulo = modulo.numero;
    tarjeta.innerHTML = '<h3></h3><p class="pin"></p><p class="nivel-pulsador"></p>'
      + '<p class="cuenta-pulsador"></p><p class="estado-led-prueba"></p>';
    poner(tarjeta.querySelector("h3"), `Módulo ${modulo.numero}`);
    poner(tarjeta.querySelector(".pin"), `Entrada GPIO${modulo.pin_pulsador} · LED GPIO${modulo.pin_led}`);
    if (sistema.simulado) {
      const boton = document.createElement("button");
      boton.type = "button";
      boton.className = "boton-linea";
      boton.textContent = `Simular pulsador ${modulo.numero}`;
      boton.addEventListener("click", () => accionPulsador(boton, `/api/simular-pulsador/${modulo.numero}`,
        "Pulsación simulada. Mira el resultado en el módulo y en la lista."));
      tarjeta.append(boton);
    }
    lista.append(tarjeta);
  }
  ultimaListaPulsadores = "";
  pintarPruebaPulsadores();
  $("dialogoPulsadores").showModal();
});
$("probarRepasoWeb").addEventListener("click", () => accionPulsador($("probarRepasoWeb"), "/api/repaso",
  "Repaso web enviado. La salida LED sigue al tutor; el contador del pulsador no cambia."));

// ---------------------------------------------------------------- laboratorio (se descarga solo al abrirlo)
let laboratorio = null;
$("abrirLab").addEventListener("click", async () => {
  $("dialogoLab").showModal();
  if (laboratorio) return;
  try {
    laboratorio = await import("/static/laboratorio.js");
    laboratorio.montar($("lab"), {
      abrirFuente, coma, escapar, TEMAS,
      preguntarAlTutor(texto) {
        $("dialogoLab").close();
        preguntar(texto);
      },
    });
  } catch {
    $("lab").innerHTML = '<p class="vacio">No se ha podido cargar el laboratorio.</p>';
  }
});
// clic en el fondo de cualquier ventana: se cierra
document.querySelectorAll("dialog").forEach((d) => d.addEventListener("click", (e) => {
  if (e.target !== d) return;
  const r = d.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) { if (d === centro) cerrarCentro(); else d.close(); }
}));

// ---------------------------------------------------------------- arranque
// ---------------------------------------------------------------- cuenta: menú, bienvenida, progreso y latido de estudio
function pintarCuenta() {
  poner("nombreUsuario", cuenta.nombre);
  poner("menuNombre", cuenta.nombre);
  poner("avatar", cuenta.nombre.slice(0, 1).toUpperCase());
  poner("saludoNombre", `, ${cuenta.nombre}`);
  $("botonUsuario").setAttribute("aria-label", `Cuenta de ${cuenta.nombre}`);
}
const menu = $("menuUsuario");
function abrirMenu(abrir) {
  menu.hidden = !abrir;
  $("botonUsuario").setAttribute("aria-expanded", String(abrir));
  if (abrir) menu.querySelector("button").focus();
}
$("botonUsuario").addEventListener("click", () => abrirMenu(menu.hidden));
menu.addEventListener("keydown", (e) => {
  const items = [...menu.querySelectorAll("button")];
  const i = items.indexOf(document.activeElement);
  if (e.key === "Escape") { abrirMenu(false); $("botonUsuario").focus(); }
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus(); }
});
document.addEventListener("pointerdown", (e) => { if (!menu.hidden && !e.target.closest(".cuenta")) abrirMenu(false); });
menu.querySelectorAll("[data-pulsa]").forEach((b) => b.addEventListener("click", () => { abrirMenu(false); $(b.dataset.pulsa).click(); }));
$("menuSalir").addEventListener("click", async () => {
  try { await api("/api/auth/salir", {}); } catch { /* aunque falle, se sale */ }
  volverAlAcceso();
});
$("menuEliminarCuenta").addEventListener("click", () => {
  abrirMenu(false);
  $("eliminarCuentaForm").reset();
  poner("eliminarCuentaError", "");
  $("dialogoEliminarCuenta").showModal();
});
$("cancelarEliminarCuenta").addEventListener("click", () => $("dialogoEliminarCuenta").close());
$("eliminarCuentaForm").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const form = evento.currentTarget;
  const enviar = form.querySelector('[type="submit"]');
  enviar.disabled = true;
  try {
    await api("/api/auth/eliminar", Object.fromEntries(new FormData(form)));
    volverAlAcceso();
  } catch (error) {
    poner("eliminarCuentaError", error.message);
    enviar.disabled = false;
  }
});

let progresoMod = null;
async function abrirProgreso() {
  abrirMenu(false);
  const d = $("dialogoProgreso");
  if (!d.open) d.showModal();
  try {
    progresoMod = progresoMod || await import("/static/progreso.js");
    progresoMod.montar($("progreso"), { api, escapar, coma, TEMAS, abrirFuente, markdown,
      mantenerSegundos: sistema?.mantener_pulsador_s,
      estaVisible() { return d.open && !document.hidden; },
      volverAlChat() { d.close(); campo.focus(); } });
  } catch {
    $("progreso").innerHTML = '<p class="vacio">No se ha podido cargar Mi progreso.</p>';
  }
}
$("abrirProgreso").addEventListener("click", abrirProgreso);
$("menuProgreso").addEventListener("click", abrirProgreso);
$("cerrarProgreso").addEventListener("click", () => $("dialogoProgreso").close());
$("dialogoProgreso").addEventListener("close", () => progresoMod?.abandonarTest());
document.addEventListener("visibilitychange", () => progresoMod?.cambiarVisibilidad());

// Tiempo de estudio: un latido cada 2 min, SOLO si la pestaña se ve y el alumno ha hecho algo
// (teclear, pulsar, desplazarse) en esos 2 min. La inactividad no cuenta como estudio.
let ultimaInteraccion = Date.now();
for (const tipo of ["keydown", "pointerdown", "wheel", "touchstart"]) addEventListener(tipo, () => { ultimaInteraccion = Date.now(); }, { passive: true });
setInterval(() => {
  if (!document.hidden && Date.now() - ultimaInteraccion < 120000) api("/api/actividad", {}).catch(() => {});
}, 120000);

encender();
leerCuenta().then((d) => {
  if (!d.usuario) { volverAlAcceso(); return; }
  pintarCuenta();
  return Promise.all([cargarTemas(), cargarSistema()]).then(refrescar);
}).catch(() => { sinServidor = true; pintarEstado(); });
// Modo estudio por defecto; la preferencia se recuerda en este navegador.
// SQLite añade las muestras cada 30 s; al abrir el historial se consulta inmediatamente.
let panelGuardado = false;
try { panelGuardado = localStorage.getItem("arco-panel-lateral") === "1"; } catch { /* sin almacenamiento */ }
ponerPanel(panelGuardado, false);
