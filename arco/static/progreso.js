// ARCO.AI · «Mi progreso» y tests. Se descarga solo al abrir la ventana.
// Todo lo que se enseña lo calcula el servidor (/api/progreso); aquí solo se dibuja.
// Las respuestas de los tests las corrige el servidor: la web nunca envía puntuaciones.
"use strict";

let ctx = null;
let caja = null;
let vistaControl = null;
let relojControl = null;
let ultimoGesto = 0;
let gestoActual = null;
let solicitudTest = 0;
const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)} %`);
const ESTADOS = {
  sin_evaluar: ["Sin evaluar", "neutro"], evidencia_insuficiente: ["Evidencia insuficiente", "neutro"],
  refuerzo: ["Necesita refuerzo", "malo"], en_progreso: ["En progreso", "medio"], dominado: ["Dominado", "bueno"],
};
const color = (t) => (ctx.TEMAS[t] || {}).color || "#8DB6FF";
const titulo = (t) => (ctx.TEMAS[t] || {}).titulo || t;

function anillo(valor, etiqueta, clase = "") {
  const v = valor === null || valor === undefined ? 0 : Math.max(0, Math.min(1, valor));
  return `<div class="prog-anillo ${clase}">
    <svg viewBox="0 0 120 120" aria-hidden="true"><circle class="fondo" cx="60" cy="60" r="50"/>
      <circle class="valor" cx="60" cy="60" r="50" pathLength="100" style="stroke-dasharray:${(v * 100).toFixed(1)} 100"/></svg>
    <p><b>${valor === null || valor === undefined ? "Sin evaluar" : pct(valor)}</b><span>${etiqueta}</span></p></div>`;
}

function duracion(s) {
  if (!s) return "0 min";
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}

async function panel() {
  abandonarTest();
  caja.innerHTML = '<p class="cargando">Calculando tu progreso…</p>';
  let d;
  try { d = await ctx.api("/api/progreso"); } catch (e) { caja.innerHTML = `<p class="vacio">${ctx.escapar(e.message)}</p>`; return; }
  const nuevo = !d.respondidas;
  caja.innerHTML = `
    <header class="prog-cabeza">
      <div><p class="prog-antetitulo">Mi progreso</p><h2 id="progresoTitulo">${nuevo ? "Empecemos a medir lo que sabes" : "Así vas"}</h2>
        <p class="ventana-sub">Dominio estimado a partir de tus tests. Es una guía para estudiar, no una calificación oficial.</p></div>
      <div class="prog-acciones"><button type="button" class="boton" data-test="">Test global</button>
        <button type="button" class="boton-linea" data-volver>Volver al chat</button></div>
    </header>
    <div class="prog-resumen">
      ${anillo(d.dominio_global, `dominio estimado · ${d.temas_evaluados} de ${d.temas.length} temas evaluados`, "dominio")}
      ${anillo(d.cobertura_global, "del banco de preguntas respondido", "cobertura")}
      <dl class="prog-cifras">
        <div><dt>Respuestas en tests</dt><dd>${d.respondidas}</dd></div>
        <div><dt>Preguntas distintas</dt><dd>${d.distintas}</dd></div>
        <div><dt>Tasa de aciertos</dt><dd>${pct(d.tasa_aciertos)}</dd></div>
        <div><dt>Estudio activo</dt><dd>${duracion(d.estudio_s)}</dd></div>
      </dl>
    </div>
    ${nuevo ? `<div class="prog-bienvenida"><b>Todavía no tienes evaluaciones.</b> Haz un test corto de un tema (6 preguntas) o el test global.
      Hablar con el tutor cuenta como actividad, pero el dominio solo sube con evidencia: respuestas correctas en tests.</div>` : ""}
    <h3 class="prog-seccion">Por tema</h3>
    <div class="prog-temas">${d.temas.map((t) => {
      const [palabra, tono] = ESTADOS[t.estado];
      const actividad = d.actividad[t.id] || 0;
      return `<article class="prog-tema" style="--color-tema:${color(t.id)}">
        <header><h4>${ctx.escapar(t.titulo)}</h4><span class="insignia ${tono}">${palabra}</span></header>
        <div class="barra-dominio ${t.dominio === null ? "vacia" : ""}" role="img" aria-label="Dominio de ${ctx.escapar(t.titulo)}: ${t.dominio === null ? palabra : pct(t.dominio)}">
          <i style="transform:scaleX(${t.dominio ?? 0})"></i></div>
        <p class="prog-dato"><b class="${t.dominio === null ? "pendiente" : ""}">${t.dominio === null ? (t.faltan ? `Faltan ${t.faltan} preguntas distintas` : "–") : pct(t.dominio)}</b>
          <span>${t.distintas}/${t.total} preguntas distintas · ${actividad} ${actividad === 1 ? "consulta" : "consultas"} al tutor</span></p>
        <button type="button" class="boton-linea" data-test="${t.id}">Hacer test de ${ctx.escapar(t.titulo)}</button>
      </article>`;
    }).join("")}</div>
    <div class="prog-dos">
      <section><h3 class="prog-seccion">Recomendaciones</h3>
        ${d.recomendaciones.length ? `<ul class="prog-recos">${d.recomendaciones.map((r) =>
          `<li class="${r.tipo}" style="--color-tema:${r.tema ? color(r.tema) : "#8DB6FF"}"><p>${ctx.escapar(r.texto)}</p>
            ${r.tipo === "apartado" ? `<button type="button" class="boton-linea" data-apartado="${ctx.escapar(r.apartado)}" data-tema="${r.tema}">Abrir el apartado</button>`
            : r.tema ? `<button type="button" class="boton-linea" data-test="${r.tema}">Hacer el test</button>` : `<button type="button" class="boton-linea" data-test="">Test global</button>`}</li>`).join("")}</ul>`
          : '<p class="vacio">Sin recomendaciones por ahora.</p>'}
      </section>
      <section><h3 class="prog-seccion">Últimos resultados</h3>
        ${d.ultimas.length ? `<ul class="prog-ultimas">${d.ultimas.map((u) =>
          `<li class="${u.acierto ? "bien" : "mal"}"><i aria-hidden="true">${u.acierto ? "✓" : "✗"}</i><span>${ctx.escapar(u.enunciado)}</span>
            <small>${ctx.escapar(titulo(u.tema_id))} · ${u.acierto ? "acierto" : "fallo"}</small></li>`).join("")}</ul>`
          : '<p class="vacio">Aún no has respondido ninguna pregunta.</p>'}
        <h3 class="prog-seccion">Historial de tests</h3>
        ${d.intentos.length ? `<table class="tabla-lab"><thead><tr><th>Fecha</th><th>Test</th><th>Resultado</th></tr></thead><tbody>
          ${d.intentos.map((i) => `<tr><td>${new Date(i.fecha * 1000).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
            <td>${ctx.escapar(i.titulo)}</td><td>${i.aciertos}/${i.total}</td></tr>`).join("")}</tbody></table>`
          : '<p class="vacio">Todavía no has terminado ningún test.</p>'}
      </section>
    </div>
    <details class="prog-metodo"><summary>¿Cómo se calcula el dominio?</summary>
      <p>Para cada pregunta distinta que has respondido se toman tus <b>3 últimas respuestas</b> y se hace la media de aciertos.
      El dominio de un tema es la media de esas preguntas, y solo se muestra cuando has respondido al menos <b>${d.min_evidencia} preguntas distintas</b> del tema.
      Repetir la misma pregunta no suma más: cada pregunta cuenta una vez, y si ahora la fallas, baja. El dominio global es la media de los temas evaluados
      (todos pesan lo mismo) y siempre se muestra junto a la cobertura. Las preguntas al tutor cuentan como actividad, no como dominio.</p>
    </details>`;
  caja.querySelector("[data-volver]").addEventListener("click", () => ctx.volverAlChat());
  caja.querySelectorAll("[data-test]").forEach((b) => b.addEventListener("click", () => empezarTest(b.dataset.test || null)));
  caja.querySelectorAll("[data-apartado]").forEach((b) => b.addEventListener("click", () =>
    ctx.abrirFuente({ tema: b.dataset.tema, titulo: b.dataset.apartado }, b)));
}

// ------------------------------------------------------------------ tests
export function controlActivo() { return vistaControl; }

function estadoControl(texto) {
  const estado = caja?.querySelector("[data-control-estado]");
  if (estado) estado.textContent = texto;
}

function soltarControl() {
  clearInterval(relojControl);
  const vista = vistaControl;
  vistaControl = null;
  if (vista) ctx.api("/api/tests/pulsador", { vista, accion: "salir" }).catch(() => {});
}

async function tomarControl() {
  if (!gestoActual || !ctx.estaVisible() || vistaControl) return;
  const vista = crypto.randomUUID().replaceAll("-", "");
  vistaControl = vista;
  ultimoGesto = 0;
  try {
    await ctx.api("/api/tests/pulsador", { vista, accion: "activar" });
    if (vistaControl !== vista) {
      await ctx.api("/api/tests/pulsador", { vista, accion: "salir" });
      return;
    }
    estadoControl("Pulsador listo.");
    relojControl = setInterval(async () => {
      try {
        await ctx.api("/api/tests/pulsador", { vista, accion: "renovar" });
      } catch {
        if (vistaControl !== vista) return;
        soltarControl();
        estadoControl("Pulsador desconectado. Sal y vuelve a abrir el test para recuperarlo.");
      }
    }, 8000);
  } catch {
    if (vistaControl !== vista) return;
    soltarControl();
    estadoControl("No se pudo activar el pulsador. Puedes responder en pantalla.");
  }
}

export function cambiarVisibilidad() {
  if (ctx?.estaVisible()) tomarControl();
  else soltarControl();
}

export function abandonarTest() {
  solicitudTest += 1;
  gestoActual = null;
  soltarControl();
}

export function recibirGestos(vista, gestos) {
  if (!vista || vista !== vistaControl || !ctx.estaVisible()) return;
  for (const { numero, gesto } of gestos) {
    if (vista !== vistaControl) break;
    if (numero <= ultimoGesto) continue;
    ultimoGesto = numero;
    gestoActual?.(gesto);
  }
}

async function empezarTest(tema) {
  abandonarTest();
  const solicitud = solicitudTest;
  caja.innerHTML = '<p class="cargando">Preparando el test…</p>';
  let t;
  try { t = await ctx.api("/api/tests", { tema }); } catch (e) {
    if (solicitud === solicitudTest) caja.innerHTML = `<p class="vacio">${ctx.escapar(e.message)}</p>`;
    return;
  }
  if (solicitud !== solicitudTest) return;
  const estado = { t, i: 0, aciertos: 0 };
  pintarPregunta(estado);
  tomarControl();
}

function pintarPregunta(e) {
  const { t, i } = e;
  const p = t.preguntas[i];
  const nombre = e.t.tema ? `Test de ${titulo(e.t.tema)}` : "Test global";
  caja.innerHTML = `
    <header class="test-cabeza" style="--color-tema:${color(p.tema)}">
      <p class="prog-antetitulo">${ctx.escapar(nombre)}</p>
      <h2 id="progresoTitulo">Pregunta ${i + 1} de ${t.preguntas.length}</h2>
      <div class="test-barra" role="progressbar" aria-valuemin="0" aria-valuemax="${t.preguntas.length}" aria-valuenow="${i}"><i style="transform:scaleX(${i / t.preguntas.length})"></i></div>
    </header>
    <article class="test-pregunta" style="--color-tema:${color(p.tema)}">
      <p class="test-tema">${ctx.escapar(titulo(p.tema))} · ${["", "concepto", "aplicación", "cálculo"][p.dificultad]}</p>
      <h3>${ctx.escapar(p.enunciado)}</h3>
      <p class="nota test-ayuda">Un toque avanza; mantén ${comaSegundos()} s para confirmar.</p>
      <p class="nota" data-control-estado role="status">${vistaControl ? "Pulsador listo." : "Conectando el pulsador…"}</p>
      <div class="test-opciones" role="group" aria-label="Opciones">${p.opciones.map((o, n) =>
        `<button type="button" class="test-opcion" data-n="${n}"><b>${"ABCDEF"[n]}</b><span>${ctx.escapar(o)}</span></button>`).join("")}</div>
      <div class="test-correccion" aria-live="polite"></div>
    </article>
    <div class="test-pie"><button type="button" class="boton-linea" data-salir>Salir del test</button>
      <button type="button" class="boton" data-siguiente hidden>${i + 1 < t.preguntas.length ? "Siguiente pregunta" : "Ver el resultado"}</button></div>`;
  caja.querySelector("[data-salir]").addEventListener("click", panel);
  const opciones = caja.querySelector(".test-opciones");
  const sig = caja.querySelector("[data-siguiente]");
  const botones = [...caja.querySelectorAll(".test-opcion")];
  let seleccion = 0;
  function resaltar(n) {
    seleccion = n;
    botones.forEach((boton, i) => boton.classList.toggle("en-foco", i === n));
  }
  resaltar(0);
  botones[0].focus();
  gestoActual = (gesto) => {
    if (!sig.hidden) {
      if (gesto === "confirmar") sig.click();
      return;
    }
    if (opciones.classList.contains("respondida")) return;
    if (gesto === "confirmar") botones[seleccion].click();
    else botones[(seleccion + 1) % botones.length].focus();
  };
  botones.forEach((b, n) => b.addEventListener("focus", () => resaltar(n)));
  botones.forEach((b) => b.addEventListener("click", async () => {
    if (opciones.classList.contains("respondida")) return;
    opciones.classList.add("respondida");
    botones.forEach((x) => { x.disabled = true; });
    let r;
    try { r = await ctx.api(`/api/tests/${t.intento}/responder`, { pregunta: p.id, elegida: Number(b.dataset.n) }); }
    catch (err) {
      if (!caja.contains(opciones)) return;
      caja.querySelector(".test-correccion").innerHTML = `<p class="vacio">${ctx.escapar(err.message)}</p>`;
      botones.forEach((x) => { x.disabled = false; });
      opciones.classList.remove("respondida");
      return;
    }
    if (!caja.contains(opciones)) return;
    e.aciertos = r.aciertos;
    botones[r.correcta].classList.add("correcta");
    if (!r.acierto) botones[r.elegida].classList.add("incorrecta");
    const c = caja.querySelector(".test-correccion");
    c.className = `test-correccion ${r.acierto ? "bien" : "mal"}`;
    c.innerHTML = `<p class="test-veredicto">${r.acierto ? "¡Correcto!" : `No es correcta: la respuesta es la ${"ABCDEF"[r.correcta]}.`}</p>
      <p>${ctx.escapar(r.explicacion)}</p>
      <button type="button" class="boton-linea" data-fuente>Ver en los apuntes: «${ctx.escapar(r.apartado)}»</button>`;
    c.querySelector("[data-fuente]").addEventListener("click", (ev) => ctx.abrirFuente({ tema: r.tema, titulo: r.apartado }, ev.currentTarget));
    caja.querySelector(".test-ayuda").textContent = `Suelta el pulsador y vuelve a mantenerlo ${comaSegundos()} s para continuar.`;
    sig.hidden = false;
    sig.focus();
    sig.addEventListener("click", () => {
      if (r.terminado || e.i + 1 >= t.preguntas.length) resultado(e, r);
      else { e.i += 1; pintarPregunta(e); }
    });
  }));
}

function comaSegundos() { return ctx.coma(ctx.mantenerSegundos ?? 1.5); }

function resultado(e, r) {
  abandonarTest();
  const total = r.total, bien = r.aciertos;
  caja.innerHTML = `
    <header class="test-cabeza"><p class="prog-antetitulo">${e.t.tema ? `Test de ${ctx.escapar(titulo(e.t.tema))}` : "Test global"}</p>
      <h2 id="progresoTitulo">Resultado: ${bien} de ${total}</h2></header>
    <div class="test-final">${anillo(bien / total, "de aciertos en este test", bien / total >= 0.8 ? "bueno" : bien / total >= 0.6 ? "medio" : "malo")}
      <p>Tu progreso ya está actualizado. ${bien / total < 0.6 ? "Repasa los apartados que has fallado antes de repetir." : "Sigue con otro tema o repite para confirmar."}</p></div>
    <div class="test-pie"><button type="button" class="boton-linea" data-repetir>Hacer otro test igual</button>
      <button type="button" class="boton" data-panel>Ver Mi progreso</button></div>`;
  caja.querySelector("[data-panel]").addEventListener("click", panel);
  caja.querySelector("[data-repetir]").addEventListener("click", () => empezarTest(e.t.tema));
  caja.querySelector("[data-panel]").focus();
}

export function montar(destino, contexto) {
  ctx = contexto;
  caja = destino;
  panel();
}
