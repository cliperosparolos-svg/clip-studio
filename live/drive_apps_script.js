// Puente gratuito entre el clipper de GitHub y su Google Drive.
// Se publica como "Aplicación web" (ejecutar como: yo · acceso: cualquier usuario).
// Guarda los clips en la carpeta "GIGA CLIPS en vivo" y le muestra la lista al editor.
const CARPETA = 'GIGA CLIPS en vivo';
const DIAS = 2; // los clips con más de estos días se borran para siempre (lo pidió el dueño el 26 dic 2026)

const RESERVA = 1e9; // espacio libre que siempre debe quedar

function carpeta_() {
  const it = DriveApp.getFoldersByName(CARPETA);
  return it.hasNext() ? it.next() : DriveApp.createFolder(CARPETA);
}

function json_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

// Borra para siempre los clips viejos de la carpeta. Solo videos .mp4 que estén directamente en ella: los REGISTRO se quedan.
// Los días van fijos aquí, no en el pedido. Usa el servicio avanzado "Drive" (v3), porque la papelera también ocupa espacio.
function limpiar_() {
  const tope = DriveApp.getStorageLimit(), apuro = tope > 0 && tope - DriveApp.getStorageUsed() < RESERVA; // si el Drive se está llenando, los pasados no esperan los DIAS
  const lim = Date.now() - DIAS * 864e5, it = carpeta_().getFilesByType('video/mp4'), viejos = [];
  papelera_().forEach(f => { if (apuro || new Date(f.createdTime).getTime() < lim) viejos.push([f.id, +f.size || 0]); });
  while (it.hasNext()) { const f = it.next(); if (!f.isTrashed() && f.getDateCreated().getTime() < lim && f.getName().indexOf('REGISTRO') !== 0) viejos.push([f.getId(), f.getSize()]); }
  let n = 0, mb = 0;
  viejos.forEach(v => { try { Drive.Files.remove(v[0]); n++; mb += v[1] / 1e6; } catch (err) { console.warn(String(err)); } });
  return { ok: true, borrados: n, mb: Math.round(mb), fallaron: viejos.length - n };
}

// Clips de un canal que ya están en la papelera (los puso pasados_). A los DIAS días limpiar_ los borra del todo.
const CLIP_ = /^(westcol|lonche|chanty|mazzatomas)_(\d{8}_\d{6})_/;
function papelera_() {
  const q = "'" + carpeta_().getId() + "' in parents and trashed = true and mimeType = 'video/mp4'", out = []; let pag;
  do { const r = Drive.Files.list({ q: q, pageSize: 200, pageToken: pag, fields: 'nextPageToken, files(id, name, size, createdTime)' }); (r.files || []).forEach(f => { if (CLIP_.test(f.name)) out.push(f); }); pag = r.nextPageToken; } while (pag);
  return out;
}

// Lo pidió el dueño el 28 dic 2026: cuando salen clips de un directo nuevo, los de directos anteriores de ese canal salen de la carpeta.
// Los que se sacaron para completar la meta duran al menos un día. Van a la papelera y se borran del todo a los DIAS días, o antes si queda menos de RESERVA libre.
function pasados_(canal, antes) {
  if (!/^\d{8}_\d{6}$/.test(antes) || antes > Utilities.formatDate(new Date(), 'America/Bogota', 'yyyyMMdd_HHmmss')) throw new Error('fecha rara');
  const it = carpeta_().getFilesByType('video/mp4'), fs = []; while (it.hasNext()) { const f = it.next(), m = f.getName().match(CLIP_); if (m && m[1] === canal && m[2] < antes && !f.isTrashed() && !(/para completar la meta/.test(f.getDescription() || '') && Date.now() - f.getDateCreated().getTime() < 864e5)) fs.push(f); }
  fs.forEach(f => f.setTrashed(true)); const l = limpiar_(); return { ok: true, quitados: fs.length, borrados: l.borrados };
}

// Encargos del editor: enlaces por bajar (PEDIDO_), videos por publicar (PROG_) y sus partes (PROGV_). Los atiende live/encargos.py.
const esEncargo_ = n => /^(PEDIDO_|PROG_|PROGV_)/.test(n);
function encargo_(id) { // solo deja cambiar o borrar encargos de esta carpeta, nunca un clip ni otro archivo del Drive
  const f = DriveApp.getFileById(id);
  if (!esEncargo_(f.getName()) || f.getParents().next().getName() !== CARPETA) throw new Error('no es un encargo');
  return f;
}

function doPost(e) {
  try {
    const d = JSON.parse(e.postData.contents);
    if (d.limpiar) return json_(limpiar_());
    if (d.pasados) return json_(pasados_(String(d.pasados), String(d.antes)));
    if (d.anotar) { encargo_(d.anotar).setDescription(String(d.note).slice(0, 5000)); return json_({ ok: true }); }
    if (d.borrar) { encargo_(d.borrar); Drive.Files.remove(d.borrar); return json_({ ok: true }); }
    const blob = Utilities.newBlob(Utilities.base64Decode(d.data), d.mime || 'video/mp4', d.name || 'clip.mp4');
    const f = carpeta_().createFile(blob);
    if (d.note) f.setDescription(String(d.note).slice(0, esEncargo_(d.name || '') ? 5000 : 900));
    return json_({ ok: true, id: f.getId() });
  } catch (err) {
    return json_({ ok: false, error: String(err) });
  }
}

function doGet(e) {
  const p = (e && e.parameter) || {};
  if (p.id) { // un clip, para abrirlo en el editor
    const f = DriveApp.getFileById(p.id);
    if (f.getParents().next().getName() !== CARPETA) return json_({ ok: false, error: 'fuera de la carpeta' });
    return json_({ ok: true, name: f.getName(), mime: f.getMimeType(), data: Utilities.base64Encode(f.getBlob().getBytes()) });
  }
  const it = carpeta_().getFiles(), out = [], cola = [];
  while (it.hasNext()) {
    const f = it.next(); if (f.isTrashed()) continue;
    if (esEncargo_(f.getName())) { cola.push({ id: f.getId(), name: f.getName(), note: f.getDescription() || '', mb: +(f.getSize() / 1e6).toFixed(1), t: f.getDateCreated().getTime() }); continue; }
    if (f.getMimeType().indexOf('video') === 0) out.push({ id: f.getId(), name: f.getName(), note: f.getDescription() || '', mb: +(f.getSize() / 1e6).toFixed(1), t: f.getDateCreated().getTime() });
  }
  out.sort((a, b) => b.t - a.t);
  const reg = f => f.name.indexOf('REGISTRO') === 0; // los registros no le quitan puesto a los clips
  return json_({ ok: true, carpeta: carpeta_().getUrl(), cola: cola.slice(0, 400), clips: out.filter(f => !reg(f)).slice(0, 120).concat(out.filter(reg).slice(0, 500)) });
}
