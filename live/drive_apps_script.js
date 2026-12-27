// Puente gratuito entre el clipper de GitHub y su Google Drive.
// Se publica como "Aplicación web" (ejecutar como: yo · acceso: cualquier usuario).
// Guarda los clips en la carpeta "GIGA CLIPS en vivo" y le muestra la lista al editor.
const CARPETA = 'GIGA CLIPS en vivo';
const DIAS = 2; // los clips con más de estos días se borran para siempre (lo pidió el dueño el 26 dic 2026)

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
  const lim = Date.now() - DIAS * 864e5, it = carpeta_().getFilesByType('video/mp4'), viejos = [];
  while (it.hasNext()) { const f = it.next(); if (f.getDateCreated().getTime() < lim && f.getName().indexOf('REGISTRO') !== 0) viejos.push([f.getId(), f.getSize()]); }
  let n = 0, mb = 0;
  viejos.forEach(v => { try { Drive.Files.remove(v[0]); n++; mb += v[1] / 1e6; } catch (err) { console.warn(String(err)); } });
  return { ok: true, borrados: n, mb: Math.round(mb), fallaron: viejos.length - n };
}

function doPost(e) {
  try {
    const d = JSON.parse(e.postData.contents);
    if (d.limpiar) return json_(limpiar_());
    const blob = Utilities.newBlob(Utilities.base64Decode(d.data), d.mime || 'video/mp4', d.name || 'clip.mp4');
    const f = carpeta_().createFile(blob);
    if (d.note) f.setDescription(String(d.note).slice(0, 900));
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
  const it = carpeta_().getFiles(), out = [];
  while (it.hasNext()) {
    const f = it.next();
    if (f.getMimeType().indexOf('video') === 0) out.push({ id: f.getId(), name: f.getName(), note: f.getDescription() || '', mb: +(f.getSize() / 1e6).toFixed(1), t: f.getDateCreated().getTime() });
  }
  out.sort((a, b) => b.t - a.t);
  const reg = f => f.name.indexOf('REGISTRO') === 0; // los registros no le quitan puesto a los clips
  return json_({ ok: true, carpeta: carpeta_().getUrl(), clips: out.filter(f => !reg(f)).slice(0, 120).concat(out.filter(reg).slice(0, 500)) });
}
