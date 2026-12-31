// Shows this folder at http://localhost:8080. Any other web server does as well.
import http from 'node:http'
import { readFile } from 'node:fs/promises'
import { extname, join, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
const root = fileURLToPath(new URL('.', import.meta.url)), type = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' }
http.createServer(async (q, r) => {
  try {
    const f = join(root, decodeURIComponent(new URL(q.url, 'http://x').pathname).replace(/\/$/, '/index.html')); if (!f.startsWith(root) || f.slice(root.length).split(sep).some(p => p.startsWith('.'))) throw 0
    const b = await readFile(f); r.writeHead(200, { 'content-type': (type[extname(f)] ?? 'text/plain') + '; charset=utf-8' }); r.end(b)
  } catch { r.writeHead(404); r.end('Not found') }
}).listen(8080, '127.0.0.1', () => console.log('http://localhost:8080'))
