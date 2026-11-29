// Cross-language integration: Node.js uploads images to a locally hosted service.
// Start the service with: img2diagram serve --host 127.0.0.1 --port 8765
import { readFile } from 'node:fs/promises';

const endpoint = process.env.IMG2DIAGRAM_URL ?? 'http://127.0.0.1:8765';
const paths = process.argv.slice(2);
if (paths.length === 0) throw new Error('Usage: node node_http.mjs <image1> [image2 ...]');

const form = new FormData();
form.append('title', 'Imported diagram');
form.append('kind', 'auto');
form.append('formats', 'canvas,mermaid');
for (const path of paths) {
  const data = await readFile(path);
  form.append('files', new Blob([data]), path.split(/[\\/]/).at(-1));
}

const headers = {};
if (process.env.IMG2DIAGRAM_SERVICE_TOKEN) {
  headers.Authorization = `Bearer ${process.env.IMG2DIAGRAM_SERVICE_TOKEN}`;
}
const response = await fetch(`${endpoint}/v1/diagrams/convert`, { method: 'POST', headers, body: form });
const payload = await response.json();
if (!response.ok) throw new Error(payload.detail ?? `HTTP ${response.status}`);
console.log(JSON.stringify(payload, null, 2));
