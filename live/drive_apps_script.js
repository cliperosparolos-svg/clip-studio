// Puente gratuito entre el clipper de GitHub y su Google Drive.
// Se publica como "Aplicación web" (ejecutar como: yo · acceso: cualquier usuario).
// Guarda los clips en la carpeta "GIGA CLIPS en vivo" y le muestra la lista al editor.
const CARPETA = 'GIGA CLIPS en vivo';

function carpeta_() {
  const it = DriveApp.getFoldersByName(CARPETA);
  return it.hasNext() ? it.next() : DriveApp.createFolder(CARPETA);
}

function json_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  try {
    const d = JSON.parse(e.postData.contents);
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
  return json_({ ok: true, carpeta: carpeta_().getUrl(), clips: out.slice(0, 60) });
}
