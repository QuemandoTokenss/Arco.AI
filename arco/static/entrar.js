// ARCO.AI · pantalla de acceso. Sin dependencias. La validación de verdad la hace el servidor;
// aquí solo se avisa antes para no hacer esperar al alumno.
"use strict";
const $ = (id) => document.getElementById(id);
const form = $("formAcceso");
let registro = false;
let csrf = null;

async function token() {
  const r = await fetch("/api/auth/yo", { credentials: "same-origin" });
  const d = await r.json();
  if (d.usuario) { location.replace("/"); return; }
  csrf = d.csrf;
}

function modo(crear) {
  registro = crear;
  $("tabEntrar").setAttribute("aria-selected", String(!crear));
  $("tabRegistro").setAttribute("aria-selected", String(crear));
  form.setAttribute("aria-labelledby", crear ? "tabRegistro" : "tabEntrar");
  document.body.classList.toggle("registro", crear);
  $("campoConfirmar").hidden = !crear;
  $("ayudaUsuario").hidden = !crear;
  $("ayudaClave").hidden = !crear;
  $("contrasena").autocomplete = crear ? "new-password" : "current-password";
  $("subAcceso").textContent = crear ? "Crea tu cuenta: solo necesitas un nombre de usuario y una contraseña."
    : "Inicia sesión para seguir con tu progreso.";
  $("enviarAcceso").firstElementChild.textContent = crear ? "Crear cuenta" : "Entrar";
  error("");
  $("usuario").focus();
}
$("tabEntrar").addEventListener("click", () => modo(false));
$("tabRegistro").addEventListener("click", () => modo(true));
document.querySelector(".pestanas-acceso").addEventListener("keydown", (e) => {   // flechas entre pestañas
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); modo(!registro); (registro ? $("tabRegistro") : $("tabEntrar")).focus(); }
});

document.querySelectorAll(".ojo").forEach((b) => b.addEventListener("click", () => {
  const campo = $(b.dataset.para);
  const ver = campo.type === "password";
  campo.type = ver ? "text" : "password";
  b.setAttribute("aria-pressed", String(ver));
  b.setAttribute("aria-label", (ver ? "Ocultar" : "Mostrar") + (b.dataset.para === "confirmar" ? " la contraseña repetida" : " la contraseña"));
  campo.focus();
}));

function error(texto) {
  const e = $("errorAcceso");
  e.textContent = texto;
  e.hidden = !texto;
  if (texto) { e.classList.remove("sacudir"); void e.offsetWidth; e.classList.add("sacudir"); }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const usuario = $("usuario").value.trim();
  const contrasena = $("contrasena").value;
  if (!usuario || !contrasena) { error("Escribe tu nombre de usuario y tu contraseña."); return; }
  if (registro) {
    if (!/^[A-Za-z0-9_.-]{3,32}$/.test(usuario)) { error("El nombre de usuario debe tener entre 3 y 32 caracteres: letras sin tilde, números, punto, guion o guion bajo."); return; }
    if (contrasena.length < 8) { error("La contraseña debe tener al menos 8 caracteres."); return; }
    if (contrasena !== $("confirmar").value) { error("Las dos contraseñas no coinciden."); return; }
  }
  const boton = $("enviarAcceso");
  boton.disabled = true;
  boton.classList.add("cargando");
  error("");
  try {
    if (!csrf) await token();
    const r = await fetch(registro ? "/api/auth/registro" : "/api/auth/entrar", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ usuario, contrasena, confirmar: registro ? $("confirmar").value : undefined }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok) { document.body.classList.add("saliendo"); setTimeout(() => location.replace("/"), 220); return; }
    if (d.motivo === "csrf") await token();
    error(d.error || `Error ${r.status}`);
  } catch {
    error("No se puede conectar con ARCO.AI. Comprueba que el servidor está en marcha.");
  }
  boton.disabled = false;
  boton.classList.remove("cargando");
});

token().catch(() => error("No se puede conectar con ARCO.AI. Comprueba que el servidor está en marcha."));
$("usuario").focus();
