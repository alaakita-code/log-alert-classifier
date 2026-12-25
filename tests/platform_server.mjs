// 以平台 repo 的實際 Worker 程式啟動本機模擬後端（SQLite 取代 D1，佇列於回應前處理完）。
// 用法：INGEST_TOKEN=<測試值> node platform_server.mjs <平台 repo 路徑>；啟動後輸出連接埠。
import http from 'node:http';
import { pathToFileURL } from 'node:url';

const repo = process.argv[2];
const base = pathToFileURL(repo).href;
const { default: app } = await import(base + '/src/index.js');
const { createD1 } = await import(base + '/tests/helpers/d1.mjs');

const pending = [];
const env = { DB: createD1(repo), INGEST_TOKEN: process.env.INGEST_TOKEN, ALARM_QUEUE: { async send(body) { pending.push(body); } } };

async function drain() {
  while (pending.length) {
    const body = pending.shift();
    await app.queue({ messages: [{ id: crypto.randomUUID(), body, ack() {}, retry() { console.error('佇列處理失敗'); } }] }, env);
  }
}

const server = http.createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const hasBody = !['GET', 'HEAD'].includes(req.method);
  const reply = await app.fetch(new Request('http://127.0.0.1' + req.url, {
    method: req.method, headers: req.headers, body: hasBody ? Buffer.concat(chunks) : undefined }), env);
  await drain();
  res.writeHead(reply.status, Object.fromEntries(reply.headers));
  res.end(Buffer.from(await reply.arrayBuffer()));
});
server.listen(0, '127.0.0.1', () => console.log(server.address().port));
