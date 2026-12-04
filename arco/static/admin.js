"use strict";

const $ = (id) => document.getElementById(id);
let csrf;
let siguiente = null;
let consulta = "";
let seleccion = null;
let revisionLista = 0;
const gib = (n) => `${(n / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 })} GiB`;

async function api(ruta, datos) {
  const respuesta = await fetch(ruta, datos === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify(datos),
  });
  const json = await respuesta.json().catch(() => ({}));
  if (!respuesta.ok) throw new Error(json.error || `Error ${respuesta.status}`);
  if (json.csrf) csrf = json.csrf;
  return json;
}

function mostrarError(error) { $("adminEstado").textContent = error.message; }

async function actualizar() {
  const d = await api("/api/admin/resumen");
  const datos = {
    "Cuentas": `${d.cuentas} · ${d.desactivadas} desactivadas`,
    "Almacenamiento libre": `${gib(d.disco_libre)} de ${gib(d.disco_total)}`,
    "Memoria disponible": `${gib(d.ram_disponible)} de ${gib(d.ram_total)}`,
    "Temperatura": d.temperatura == null ? "Sin lectura" : `${d.temperatura.toFixed(1)} °C`,
    "Motor": `${d.motor} · ${d.motor_listo ? "Disponible" : "No disponible"}`,
    "Repasos pendientes": d.pendientes,
  };
  $("adminMetricas").replaceChildren(...Object.entries(datos).map(([titulo, valor]) => {
    const grupo = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = titulo;
    dd.textContent = valor;
    grupo.append(dt, dd);
    return grupo;
  }));
}

const acciones = { renombrar: "Renombrar", desactivar: "Desactivar", activar: "Reactivar", eliminar: "Eliminar" };

function fila(u) {
  const li = document.createElement("li");
  const info = document.createElement("span");
  const nombre = document.createElement("strong");
  const detalle = document.createElement("small");
  nombre.textContent = u.nombre;
  const acceso = u.ultimo_acceso ? new Date(u.ultimo_acceso * 1000).toLocaleString("es-ES") : "Sin acceso registrado";
  detalle.textContent = `${u.desactivado ? "Desactivada" : "Activa"} · ${acceso}`;
  info.append(nombre, detalle);
  const botones = document.createElement("div");
  botones.className = "admin-barra";
  for (const accion of ["renombrar", u.desactivado ? "activar" : "desactivar", "eliminar"]) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = accion === "eliminar" ? "boton-linea admin-borrar" : "boton-linea";
    boton.textContent = acciones[accion];
    boton.setAttribute("aria-label", `${acciones[accion]} ${u.nombre}`);
    boton.addEventListener("click", () => abrirAccion(u, accion));
    botones.append(boton);
  }
  li.append(info, botones);
  return li;
}

async function listar(reiniciar) {
  if (reiniciar) {
    revisionLista += 1;
    siguiente = null;
    $("adminUsuarios").replaceChildren();
  }
  const rev = revisionLista;
  $("adminMas").disabled = true;
  const datos = await api(`/api/admin/usuarios?${new URLSearchParams({ q: consulta, desde: siguiente ?? 0 })}`);
  if (rev !== revisionLista) return;
  $("adminUsuarios").append(...datos.usuarios.map(fila));
  if (reiniciar && !datos.usuarios.length) {
    const vacio = document.createElement("li");
    vacio.textContent = "No hay cuentas que mostrar.";
    $("adminUsuarios").append(vacio);
  }
  siguiente = datos.siguiente;
  $("adminMas").hidden = siguiente === null;
  $("adminMas").disabled = false;
}

function abrirAccion(u, accion) {
  seleccion = { u, accion };
  const valor = $("adminAccionValor");
  valor.required = accion === "eliminar" || accion === "renombrar";
  valor.value = accion === "renombrar" ? u.nombre : "";
  $("adminAccionEtiqueta").hidden = !valor.required;
  $("adminAccionTexto").textContent = accion === "eliminar" ? "Escribe el nombre exacto de la cuenta" : "Nombre nuevo";
  $("adminAccionTitulo").textContent = `${acciones[accion]} ${u.nombre}`;
  $("adminAccionNota").textContent = accion === "eliminar"
    ? "Se borrarán su cuenta, sus conversaciones y su progreso."
    : accion === "desactivar" ? "Se cerrará la sesión de esta cuenta. Podrás reactivarla desde aquí." : "";
  $("adminAccionError").textContent = "";
  $("adminAccionEnviar").textContent = acciones[accion];
  $("adminAccion").showModal();
}

$("adminAccionCancelar").addEventListener("click", () => $("adminAccion").close());
$("adminAccionForm").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const { u, accion } = seleccion;
  const valor = $("adminAccionValor").value.trim();
  const boton = $("adminAccionEnviar");
  boton.disabled = true;
  $("adminAccionError").textContent = "";
  try {
    await api(`/api/admin/usuarios/${u.id}`, { accion, nombre: valor, confirmar: valor });
    $("adminAccion").close();
    $("adminEstado").textContent = "Cambio guardado.";
    await Promise.all([listar(true), actualizar()]);
  } catch (error) {
    if ($("adminAccion").open) $("adminAccionError").textContent = error.message;
    else mostrarError(error);
  } finally { boton.disabled = false; }
});

async function abrir() {
  const d = await api("/api/auth/yo");
  if (!d.administrador) { location.replace("/entrar"); return; }
  $("adminSeguridad").hidden = !d.cambio_clave;
  $("adminPanel").hidden = d.cambio_clave;
  if (d.cambio_clave) {
    $("adminEstado").textContent = "Configura una contraseña antes de gestionar cuentas.";
    return;
  }
  $("adminEstado").textContent = "";
  await Promise.all([actualizar(), listar(true)]);
}

$("adminClave").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const formulario = evento.currentTarget;
  const boton = formulario.querySelector("button");
  boton.disabled = true;
  try {
    await api("/api/admin/clave", Object.fromEntries(new FormData(formulario)));
    formulario.reset();
    await abrir();
    $("adminEstado").textContent = "Contraseña actualizada.";
  } catch (error) { mostrarError(error); }
  finally { boton.disabled = false; }
});
$("adminEditarClave").addEventListener("click", () => { $("adminSeguridad").hidden = false; });
$("adminBuscar").addEventListener("submit", (evento) => {
  evento.preventDefault();
  consulta = $("adminConsulta").value.trim();
  listar(true).catch(mostrarError);
});
$("adminMas").addEventListener("click", () => listar(false).catch(mostrarError));
$("adminActualizar").addEventListener("click", () => actualizar().catch(mostrarError));
$("adminSalir").addEventListener("click", async () => {
  try { await api("/api/auth/salir", {}); location.replace("/entrar"); }
  catch (error) { mostrarError(error); }
});
abrir().catch(mostrarError);
