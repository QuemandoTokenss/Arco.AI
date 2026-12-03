// ARCO.AI · laboratorio. Se descarga solo cuando el alumno lo abre (import() desde app.js).
// Tres ejercicios con los datos de los ejemplos de los apuntes. Cuando un dato no sale de
// los apuntes (una dirección o una tabla de páginas de ejemplo) se marca como «ejemplo propio».
"use strict";

let ayuda;
const $ = (sel, raiz = document) => raiz.querySelector(sel);
const hex = (n, cifras = 8) => "0x" + (n >>> 0).toString(16).toUpperCase().padStart(cifras, "0");
function leerHex(texto) {
  const t = String(texto).trim().replace(/^0x/i, "").replace(/[\s_]/g, "");
  if (!/^[0-9a-f]{1,8}$/i.test(t)) return null;
  return parseInt(t, 16) >>> 0;
}

function fuentes(caja, tema, titulos) {
  const p = document.createElement("p");
  p.className = "fuente-lab";
  p.append("Apuntes:");
  for (const titulo of titulos) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "boton-linea";
    b.textContent = titulo;
    b.onclick = () => ayuda.abrirFuente({ tema, titulo }, b);
    p.append(b);
  }
  caja.append(p);
}

function explicar(resultado, pregunta) {
  const boton = document.createElement("button");
  boton.type = "button";
  boton.className = "boton-linea";
  boton.textContent = "Pedir explicación al tutor";
  boton.addEventListener("click", () => {
    const texto = pregunta();
    if (texto) ayuda.preguntarAlTutor(texto);
  });
  resultado.after(boton);
  return boton;
}

// ---------------------------------------------------------------- 1. caché
function cache(caja) {
  caja.innerHTML = `
  <div class="ejercicio">
    <section>
      <h3>Divide una dirección</h3>
      <p>Caché de 32 KiB, bloques de 64 B y direcciones de 32 bits, como en el ejemplo de los apuntes.</p>
      <label class="campo-lab">Organización
        <select id="labVias"><option value="1">Correspondencia directa (1 vía)</option><option value="4">Asociativa por conjuntos de 4 vías</option></select>
      </label>
      <label class="campo-lab">Dirección en hexadecimal
        <input type="text" id="labDir" value="0x00008040" spellcheck="false" inputmode="text" autocomplete="off">
      </label>
      <div class="bits" id="labBits" aria-live="polite"></div>
      <div class="resultado" id="labCuentas"></div>
    </section>
    <section>
      <h3>Simula una secuencia de accesos</h3>
      <p>Cada acceso busca su bloque en la caché. Verde: acierto. Ámbar: fallo, se trae el bloque entero.</p>
      <div class="botonera">
        <button type="button" class="boton" data-sec="secuencial">A[0..7] con double de 8 B</button>
        <button type="button" class="boton" data-sec="saltos">Saltos de 64 B</button>
        <button type="button" class="boton" data-sec="conflicto">0x0000 y 0x8000 alternando</button>
      </div>
      <div class="botonera">
        <button type="button" class="boton-linea" id="labPasoAPaso">Paso a paso</button>
        <button type="button" class="boton-linea" id="labSiguiente" disabled>Siguiente acceso</button>
        <button type="button" class="boton-linea" id="labReiniciar">Reiniciar</button>
      </div>
      <ol class="traza-lab" id="labTraza"></ol>
      <div class="resultado" id="labTasa" aria-live="polite">Elige una secuencia.</div>
      <table class="tabla-lab" id="labLineas" style="margin-top:10px"></table>
    </section>
    <section class="ancho">
      <h3>Tiempo medio de acceso (AMAT)</h3>
      <p>Acierto en 1 ns y 12 ns de penalización por fallo, como en el ejemplo de los apuntes. Mueve la tasa de fallos.</p>
      <label class="campo-lab"><span>Tasa de fallos: <output id="labTasaOut"></output></span>
        <input type="range" id="labFallos" min="0" max="20" step="0.5" value="5">
      </label>
      <div class="resultado" id="labAmat"></div>
    </section>
  </div>`;
  const vias = $("#labVias", caja), dir = $("#labDir", caja);
  const explicarDireccion = explicar($("#labCuentas", caja), () => {
    const direccion = leerHex(dir.value);
    if (direccion === null) return null;
    const { v, etq, ind, off } = geometria();
    return `En una caché de 32 KiB, con bloques de 64 B y ${v} vías, el laboratorio divide la dirección ${hex(direccion)} de 32 bits en ${etq} bits de etiqueta, ${ind} de índice y ${off} de desplazamiento. ¿De dónde salen estos tamaños?`;
  });
  const fallos = $("#labFallos", caja);
  explicar($("#labAmat", caja), () => {
    const tasa = Number(fallos.value);
    return `En el laboratorio, con 1 ns de acierto, 12 ns de penalización y ${ayuda.coma(tasa, 1)} % de fallos, el tiempo medio de acceso a caché (AMAT) es ${ayuda.coma(1 + tasa * 12 / 100, 2)} ns. ¿Por qué?`;
  });
  const geometria = () => {
    const v = Number(vias.value);
    const lineas = (32 * 1024) / 64, conjuntos = lineas / v;
    const off = 6, ind = Math.log2(conjuntos), etq = 32 - ind - off;
    return { v, lineas, conjuntos, off, ind, etq };
  };
  function dividir() {
    const g = geometria();
    const a = leerHex(dir.value);
    explicarDireccion.disabled = a === null;
    const bits = $("#labBits", caja), cuentas = $("#labCuentas", caja);
    if (a === null) {
      bits.innerHTML = "";
      cuentas.className = "resultado fallo";
      cuentas.textContent = "Escribe una dirección hexadecimal de hasta 8 cifras, por ejemplo 0x00008040.";
      return;
    }
    const offset = a & 63, indice = (a >>> 6) & (g.conjuntos - 1), etiqueta = a >>> (6 + g.ind);
    bits.innerHTML = `
      <span class="etq" style="flex:${g.etq}">etiqueta · ${g.etq} bits<b>${hex(etiqueta, Math.ceil(g.etq / 4))}</b></span>
      <span class="ind" style="flex:${g.ind}">índice · ${g.ind} bits<b>${indice}</b></span>
      <span class="off" style="flex:${g.off}">offset · ${g.off} bits<b>${offset}</b></span>`;
    cuentas.className = "resultado";
    cuentas.innerHTML = `32 KiB / 64 B = <strong>${g.lineas} líneas</strong>${g.v > 1 ? ` / ${g.v} vías = <strong>${g.conjuntos} conjuntos</strong>` : ""} = 2<sup>${g.ind}</sup>
      → índice ${g.ind} bits · offset log2(64) = 6 bits · etiqueta 32 − ${g.ind} − 6 = <strong>${g.etq} bits</strong>.<br>
      ${hex(a)} va ${g.v > 1 ? `al conjunto <strong>${indice}</strong> (cualquiera de sus ${g.v} vías)` : `a la línea <strong>${indice}</strong>`}, byte ${offset} del bloque.`;
  }
  const SECUENCIAS = {
    secuencial: { dirs: [0, 8, 16, 24, 32, 40, 48, 56], nota: "Ejemplo de los apuntes: 1 fallo y 7 aciertos (87,5 %). Localidad espacial: el primer fallo trae los 8 double." },
    saltos: { dirs: [0, 64, 128, 192, 256, 320, 384, 448], nota: "Ejemplo de los apuntes: cada acceso cae en un bloque distinto, 8 fallos y 0 aciertos." },
    conflicto: { dirs: [0x0000, 0x8000, 0x0000, 0x8000, 0x0000, 0x8000], nota: "Ejemplo propio: con 32 KiB, 0x0000 y 0x8000 caen en el mismo índice con distinta etiqueta.", propio: true },
  };
  // Simulación paso a paso: cada acceso explica su índice, su etiqueta y por qué acierta o falla
  let pasos = [], hechos = 0, actual = null;
  function preparar(nombre) {
    const g = geometria();
    const { dirs } = SECUENCIAS[nombre];
    const conjuntos = new Map();   // índice -> etiquetas, la más reciente al final (LRU)
    pasos = dirs.map((a) => {
      const indice = (a >>> 6) & (g.conjuntos - 1), etiqueta = a >>> (6 + g.ind);
      const vias = conjuntos.get(indice) || [];
      const antes = [...vias];
      const pos = vias.indexOf(etiqueta);
      const acierto = pos >= 0;
      let victima = null;
      if (acierto) vias.splice(pos, 1); else if (vias.length >= g.v) victima = vias.shift();
      vias.push(etiqueta);
      conjuntos.set(indice, vias);
      const sitio = g.v > 1 ? `conjunto ${indice}` : `línea ${indice}`;
      const porque = acierto ? `la etiqueta ${hex(etiqueta, 1)} ya está en la ${sitio}: acierto.`
        : antes.length === 0 ? `la ${sitio} está vacía (V = 0): fallo obligatorio, se trae el bloque de 64 B.`
        : victima !== null ? `la ${sitio} guarda ${antes.map((e) => hex(e, 1)).join(", ")} y está llena: fallo; se expulsa ${hex(victima, 1)} (la menos usada) y se trae el bloque.`
        : `la ${sitio} guarda ${antes.map((e) => hex(e, 1)).join(", ")} pero queda una vía libre: fallo; el bloque ocupa la vía libre.`;
      return { a, acierto, texto: `${hex(a, 4)} → índice ${indice}, etiqueta ${hex(etiqueta, 1)}: ${porque}`, estado: new Map([...conjuntos].map(([k, v]) => [k, [...v]])) };
    });
    hechos = 0;
    actual = nombre;
    pintarPasos();
  }
  function pintarPasos() {
    const traza = $("#labTraza", caja);
    traza.replaceChildren();
    let aciertos = 0;
    pasos.slice(0, hechos).forEach((p) => {
      const li = document.createElement("li");
      li.className = p.acierto ? "acierto" : "fallo";
      li.textContent = `${hex(p.a, 4)} ${p.acierto ? "acierto" : "fallo"}`;
      traza.append(li);
      if (p.acierto) aciertos++;
    });
    const g = geometria();
    const tasa = $("#labTasa", caja);
    const { nota, propio } = SECUENCIAS[actual];
    if (hechos < pasos.length) {
      const ultimo = pasos[hechos - 1];
      tasa.innerHTML = hechos ? `Paso ${hechos} de ${pasos.length}. ${ayuda.escapar(ultimo.texto)}` : `Pulsa «Siguiente acceso» para empezar (${pasos.length} accesos).`;
    } else {
      tasa.innerHTML = `${aciertos} ${aciertos === 1 ? "acierto" : "aciertos"} de ${pasos.length}: tasa de aciertos <strong>${ayuda.coma((100 * aciertos) / pasos.length, 1)} %</strong>. ${ayuda.escapar(nota)}
      ${actual === "conflicto" ? (g.v === 1 ? " En correspondencia directa se expulsan mutuamente: <strong>fallo por conflicto</strong>. Prueba con 4 vías." : " Con 4 vías caben las dos en el mismo conjunto: solo fallan la primera vez.") : ""}
      ${propio ? ' <span class="etiqueta-propia">ejemplo propio</span>' : ""}`;
    }
    const estado = hechos ? pasos[hechos - 1].estado : new Map();
    $("#labLineas", caja).innerHTML = estado.size
      ? `<tr><th>${g.v > 1 ? "Conjunto" : "Línea"}</th><th>V</th><th>Etiquetas guardadas (la más reciente al final)</th></tr>` +
        [...estado].sort((x, y) => x[0] - y[0]).map(([k, v]) => `<tr class="${hechos && ((pasos[hechos - 1].a >>> 6) & (g.conjuntos - 1)) === k ? "elegida" : ""}"><td>${k}</td><td>1</td><td>${v.map((e) => hex(e, 1)).join(" · ")}</td></tr>`).join("")
      : "";
    $("#labSiguiente", caja).disabled = hechos >= pasos.length;
  }
  function simular(nombre) { preparar(nombre); hechos = pasos.length; pintarPasos(); }

  function amat() {
    const m = Number($("#labFallos", caja).value) / 100;
    $("#labTasaOut", caja).textContent = `${ayuda.coma(m * 100, 1)} %`;
    $("#labAmat", caja).innerHTML = `AMAT = tiempo de acierto + tasa de fallos × penalización = 1 + ${ayuda.coma(m, 3)} × 12 = <strong>${ayuda.coma(1 + m * 12, 2)} ns</strong>.
      ${Math.abs(m - 0.05) < 1e-9 ? "Es el ejemplo de los apuntes: 1,6 ns." : ""}`;
  }
  dir.addEventListener("input", dividir);
  vias.addEventListener("change", () => { dividir(); if (actual) simular(actual); });
  $("#labPasoAPaso", caja).addEventListener("click", () => { preparar(actual || "secuencial"); });
  $("#labSiguiente", caja).addEventListener("click", () => { if (hechos < pasos.length) { hechos++; pintarPasos(); } });
  $("#labReiniciar", caja).addEventListener("click", () => { if (actual) { hechos = 0; pintarPasos(); } });
  caja.querySelectorAll("[data-sec]").forEach((b) => b.addEventListener("click", () => simular(b.dataset.sec)));
  $("#labFallos", caja).addEventListener("input", amat);
  dividir(); amat();
  fuentes(caja, "memoria_cache", ["Partes de una dirección: etiqueta, índice y offset", "Correspondencia directa", "Completamente asociativa y asociativa por conjuntos", "Tiempo medio de acceso (AMAT)"]);
}

// ---------------------------------------------------------------- 2. memoria virtual
// Tabla de páginas de ejemplo (filas 0-7). Las filas 5 (V = 1) y 7 (V = 0) siguen los
// ejemplos de los apuntes; los números de marco (PPN) son inventados para el ejercicio.
const TABLA = [
  { v: 1, ppn: 0x00013 }, { v: 0, ppn: null }, { v: 1, ppn: 0x00007 }, { v: 1, ppn: 0x0001C },
  { v: 0, ppn: null }, { v: 1, ppn: 0x0002A }, { v: 1, ppn: 0x00031 }, { v: 0, ppn: null },
];
function virtual(caja) {
  caja.innerHTML = `
  <div class="ejercicio">
    <section>
      <h3>Traduce una dirección virtual</h3>
      <p>Direcciones de 32 bits y páginas de 4 KB: 20 bits de VPN y 12 de offset. Al traducir, el offset no cambia.</p>
      <label class="campo-lab">Dirección virtual en hexadecimal
        <input type="text" id="mvDir" value="0x00005F20" spellcheck="false" autocomplete="off">
      </label>
      <div class="botonera">
        <button type="button" class="boton" id="mvTraducir">Traducir</button>
        <button type="button" class="boton-linea" data-dir="0x00005F20">0x00005F20</button>
        <button type="button" class="boton-linea" data-dir="0x00005004">0x00005004</button>
        <button type="button" class="boton-linea" data-dir="0x000073E0">0x000073E0</button>
        <button type="button" class="boton-linea" id="mvVaciar">Vaciar la TLB</button>
      </div>
      <div class="bits" id="mvBits"></div>
      <div class="resultado" id="mvResultado">Pulsa Traducir.</div>
    </section>
    <section>
      <h3>Tabla de páginas y TLB</h3>
      <p>TLB de 2 entradas con reemplazo LRU. <span class="etiqueta-propia">tabla de ejemplo propia</span></p>
      <table class="tabla-lab" id="mvTabla"><thead><tr><th>VPN</th><th>V</th><th>PPN</th></tr></thead><tbody></tbody></table>
      <p style="margin-top:14px">TLB: <span id="mvTlb">vacía</span></p>
    </section>
  </div>`;
  let tlb = [];   // [{vpn, ppn}], la más reciente al final
  const direccionVirtual = $("#mvDir", caja);
  let preguntaTraduccion = "";
  const explicarTraduccion = explicar($("#mvResultado", caja), () => preguntaTraduccion);
  explicarTraduccion.disabled = true;
  direccionVirtual.addEventListener("input", () => { explicarTraduccion.disabled = true; });
  const cuerpo = $("#mvTabla tbody", caja);
  cuerpo.innerHTML = TABLA.map((f, i) => `<tr data-vpn="${i}"><td>${hex(i, 5)}</td><td>${f.v}</td><td>${f.v ? hex(f.ppn, 5) : "en disco"}</td></tr>`).join("");
  const pintarTlb = () => { $("#mvTlb", caja).textContent = tlb.length ? tlb.map((e) => `VPN ${hex(e.vpn, 5)} → PPN ${hex(e.ppn, 5)}`).join(" · ") : "vacía"; };
  function traducir() {
    const a = leerHex(direccionVirtual.value);
    const res = $("#mvResultado", caja), bits = $("#mvBits", caja);
    cuerpo.querySelectorAll("tr").forEach((tr) => tr.classList.remove("elegida"));
    explicarTraduccion.disabled = a === null;
    if (a === null) { res.className = "resultado fallo"; res.textContent = "Escribe una dirección hexadecimal de hasta 8 cifras."; bits.innerHTML = ""; return; }
    const vpn = a >>> 12, off = a & 0xFFF;
    bits.innerHTML = `<span class="ind" style="flex:20">VPN · 20 bits<b>${hex(vpn, 5)}</b></span><span class="off" style="flex:12">offset · 12 bits<b>${hex(off, 3)}</b></span>`;
    const enTlb = tlb.find((e) => e.vpn === vpn);
    const fila = TABLA[vpn];
    const dato = enTlb ? `hay acierto en la TLB con marco ${hex(enTlb.ppn, 5)}`
      : !fila ? "la página queda fuera de la tabla de ejemplo"
      : fila.v ? `hay fallo de TLB y la tabla indica V=1 y marco ${hex(fila.ppn, 5)}`
      : "hay fallo de TLB y la tabla indica V=0";
    preguntaTraduccion = `En el ejercicio de memoria virtual con páginas de 4 KiB, para ${hex(a)} ${dato}. ¿Cómo intervienen la TLB y la tabla de páginas en este caso?`;
    let pasos = "";
    let ppn = null;
    if (enTlb) {
      tlb = tlb.filter((e) => e !== enTlb).concat(enTlb);
      ppn = enTlb.ppn;
      pasos = `<strong>TLB hit</strong>: la traducción ya estaba en la TLB y no hace falta leer la tabla en DRAM.`;
    } else {
      pasos = "<strong>TLB miss</strong>: hay que consultar la tabla de páginas en DRAM (penalización). ";
      if (vpn >= TABLA.length) {
        res.className = "resultado fallo";
        res.innerHTML = pasos + `Esta tabla de ejemplo solo tiene las filas 0 a 7; la VPN ${hex(vpn, 5)} queda fuera.`;
        pintarTlb(); return;
      }
      cuerpo.querySelector(`tr[data-vpn="${vpn}"]`).classList.add("elegida");
      if (!fila.v) {
        res.className = "resultado fallo";
        res.innerHTML = pasos + `La fila ${vpn} tiene V = 0: <strong>fallo de página</strong>. El sistema operativo trae la página del disco a un marco libre, pone V = 1 y repite la instrucción.`;
        pintarTlb(); return;
      }
      ppn = fila.ppn;
      tlb.push({ vpn, ppn });
      if (tlb.length > 2) tlb.shift();
      pasos += `La fila ${vpn} tiene V = 1 y PPN ${hex(ppn, 5)}; la traducción se guarda en la TLB.`;
    }
    const fisica = ((ppn << 12) | off) >>> 0;
    res.className = "resultado";
    res.innerHTML = `${pasos}<br>Dirección física = PPN seguida del mismo offset = <strong>${hex(fisica)}</strong> (offset ${hex(off, 3)} sin cambios).`;
    pintarTlb();
  }
  $("#mvTraducir", caja).addEventListener("click", traducir);
  $("#mvDir", caja).addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); traducir(); } });
  caja.querySelectorAll("[data-dir]").forEach((b) => b.addEventListener("click", () => { $("#mvDir", caja).value = b.dataset.dir; traducir(); }));
  $("#mvVaciar", caja).addEventListener("click", () => { tlb = []; pintarTlb(); });
  fuentes(caja, "memoria_virtual", ["Paginación: páginas y marcos", "Tabla de páginas", "Fallo de página", "TLB"]);
}

// ---------------------------------------------------------------- 3. Amdahl
function amdahl(caja) {
  caja.innerHTML = `
  <div class="ejercicio">
    <section>
      <h3>Ley de Amdahl</h3>
      <p>Una fracción f del tiempo original se acelera s veces; el resto no cambia.</p>
      <label class="campo-lab"><span>Fracción mejorada f: <output id="amF"></output></span>
        <input type="range" id="amFr" min="0" max="0.99" step="0.01" value="0.80">
      </label>
      <label class="campo-lab"><span><span id="amSnombre">Aceleración s</span>: <output id="amS"></output></span>
        <input type="range" id="amSr" min="1" max="64" step="1" value="4">
      </label>
      <label class="campo-lab"><span><input type="checkbox" id="amNucleos"> Leer s como número de núcleos N (Amdahl aplicado al paralelismo)</span></label>
      <div class="botonera">
        <button type="button" class="boton-linea" data-f="0.80" data-s="4" data-n="0">f = 0,80 y s = 4</button>
        <button type="button" class="boton-linea" data-f="0.90" data-s="64" data-n="0">f = 0,90 (techo 10×)</button>
        <button type="button" class="boton-linea" data-f="0.95" data-s="8" data-n="1">P = 0,95 con 8 núcleos</button>
      </div>
      <div class="resultado" id="amRes"></div>
    </section>
    <section>
      <h3>Speedup según s</h3>
      <svg class="grafica" id="amGraf" viewBox="0 0 320 200" role="img" aria-label="Curva del speedup frente a la aceleración"></svg>
    </section>
  </div>`;
  const f = $("#amFr", caja), s = $("#amSr", caja), nuc = $("#amNucleos", caja);
  explicar($("#amRes", caja), () => {
    const valores = nuc.checked
      ? `una fracción paralelizable de ${f.value} y ${s.value} núcleos`
      : `una fracción mejorada de ${f.value} que se acelera ${s.value} veces`;
    const fraccion = Number(f.value);
    const aceleracion = 1 / ((1 - fraccion) + fraccion / Number(s.value));
    return `Según la ley de Amdahl, con ${valores}, el laboratorio calcula una aceleración total de ${ayuda.coma(aceleracion, 2)}×. ¿Cómo se obtiene y por qué hay un límite?`;
  });
  function calcular() {
    const fv = Number(f.value), sv = Number(s.value), n = nuc.checked;
    const speedup = 1 / ((1 - fv) + fv / sv), techo = 1 / (1 - fv);
    $("#amF", caja).textContent = ayuda.coma(fv, 2);
    $("#amS", caja).textContent = String(sv);
    $("#amSnombre", caja).textContent = n ? "Núcleos N" : "Aceleración s";
    const nombre = n ? "P" : "f";
    const ejemplo = Math.abs(fv - 0.8) < 1e-9 && sv === 4 && !n ? " Es el ejemplo de los apuntes: 2,5."
      : Math.abs(fv - 0.95) < 1e-9 && sv === 8 && n ? " Es el ejemplo de los apuntes: 5,93× y 74 % de eficiencia." : "";
    $("#amRes", caja).innerHTML = `S = 1 / ((1 − ${nombre}) + ${nombre} / ${n ? "N" : "s"}) = 1 / (${ayuda.coma(1 - fv, 2)} + ${ayuda.coma(fv, 2)} / ${sv}) = <strong>${ayuda.coma(speedup, 2)}×</strong>.
      ${n ? `Eficiencia η = S / N = <strong>${ayuda.coma((100 * speedup) / sv, 0)} %</strong>. ` : ""}
      Techo con ${n ? "infinitos núcleos" : "s infinito"}: 1 / (1 − ${nombre}) = <strong>${ayuda.coma(techo, 2)}×</strong>.${ejemplo}`;
    // gráfica: s de 1 a 64 en x; speedup de 1 al techo (máx. 25) en y
    const ancho = 290, alto = 170, x0 = 26, y0 = 180;
    const ymax = Math.min(Math.max(techo * 1.1, 2), 25);
    const px = (v) => x0 + ((v - 1) / 63) * ancho;
    const py = (v) => y0 - ((Math.min(v, ymax) - 1) / (ymax - 1)) * alto;
    const puntos = [];
    for (let v = 1; v <= 64; v++) puntos.push(`${px(v).toFixed(1)},${py(1 / ((1 - fv) + fv / v)).toFixed(1)}`);
    const lineal = n ? `<polyline class="curva b" points="${px(1)},${py(1)} ${px(Math.min(64, ymax))},${py(Math.min(64, ymax))}"/>` : "";
    $("#amGraf", caja).innerHTML = `
      <line class="eje" x1="${x0}" y1="${y0}" x2="${x0 + ancho}" y2="${y0}"/><line class="eje" x1="${x0}" y1="${y0}" x2="${x0}" y2="${y0 - alto}"/>
      ${techo <= ymax ? `<line class="limite" x1="${x0}" y1="${py(techo)}" x2="${x0 + ancho}" y2="${py(techo)}"/><text x="${x0 + ancho}" y="${py(techo) - 5}" text-anchor="end">techo ${ayuda.coma(techo, 1)}×</text>` : ""}
      ${lineal}
      <polyline class="curva" points="${puntos.join(" ")}"/>
      <circle class="punto" cx="${px(sv)}" cy="${py(speedup)}" r="4"/>
      <text x="${x0}" y="${y0 + 14}">1</text><text x="${x0 + ancho}" y="${y0 + 14}" text-anchor="end">${n ? "N" : "s"} = 64</text>
      <text x="${x0 - 4}" y="${py(1)}" text-anchor="end">1×</text><text x="${x0 - 4}" y="${y0 - alto + 4}" text-anchor="end">${ayuda.coma(ymax, 0)}×</text>
      ${n ? `<text x="${px(Math.min(64, ymax)) - 4}" y="${py(Math.min(64, ymax)) + 14}" text-anchor="end">ideal</text>` : ""}`;
  }
  [f, s, nuc].forEach((e) => e.addEventListener("input", calcular));
  caja.querySelectorAll("[data-f]").forEach((b) => b.addEventListener("click", () => {
    f.value = b.dataset.f; s.value = b.dataset.s; nuc.checked = b.dataset.n === "1"; calcular();
  }));
  calcular();
  fuentes(caja, "rendimiento", ["Ley de Amdahl", "Mejorar el caso común"]);
  fuentes(caja, "paralelismo", ["Amdahl aplicado al paralelismo"]);
}

// ---------------------------------------------------------------- montaje
const PESTANAS = [
  { id: "cache", nombre: "Caché", tema: "memoria_cache", montar: cache },
  { id: "virtual", nombre: "Memoria virtual", tema: "memoria_virtual", montar: virtual },
  { id: "amdahl", nombre: "Ley de Amdahl", tema: "rendimiento", montar: amdahl },
];

export function montar(caja, ayudas) {
  ayuda = ayudas;
  caja.innerHTML = '<div class="pestanas" role="tablist" aria-label="Ejercicios"></div><div class="panel-lab" role="tabpanel"></div>';
  const lista = $(".pestanas", caja), panel = $(".panel-lab", caja);
  const botones = PESTANAS.map((p, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.role = "tab";
    b.id = `pestana-${p.id}`;
    b.textContent = p.nombre;
    b.style.setProperty("--color-tema", (ayuda.TEMAS[p.tema] || {}).color || "");
    b.onclick = () => abrir(i);
    b.addEventListener("keydown", (e) => {
      const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (d) { e.preventDefault(); const j = (i + d + PESTANAS.length) % PESTANAS.length; abrir(j); botones[j].focus(); }
    });
    lista.append(b);
    return b;
  });
  function abrir(i) {
    botones.forEach((b, j) => { b.setAttribute("aria-selected", String(i === j)); b.tabIndex = i === j ? 0 : -1; });
    panel.setAttribute("aria-labelledby", botones[i].id);
    panel.style.setProperty("--color-tema", (ayuda.TEMAS[PESTANAS[i].tema] || {}).color || "");
    PESTANAS[i].montar(panel);
  }
  abrir(0);
}
