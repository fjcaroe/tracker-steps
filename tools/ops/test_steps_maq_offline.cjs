// Exercise the real worker's offline boundary, including company-specific entry URLs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function main() {
  const handlers = {};
  const cached = [];
  const deleted = [];
  const scope = 'https://desarrollo.example/step_maquinaria_movil/static/app/';
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    '../../step_maquinaria_movil/static/app/sw.js'), 'utf8'), {
    URL,
    self: { registration: { scope }, addEventListener: (name, handler) => { handlers[name] = handler; } },
    fetch: async () => { throw new Error('offline'); },
    caches: {
      open: async () => ({ addAll: async () => {} }),
      match: async (url) => { cached.push(url); return 'cached shell'; },
      keys: async () => ['steps-maq-shell-v1', 'steps-maq-shell-v2', 'other-application'],
      delete: async (name) => { deleted.push(name); },
    },
  });
  let response;
  handlers.fetch({ request: { method: 'GET', url: scope + 'index.html?company_id=527' },
    respondWith: (value) => { response = value; } });
  assert.equal(await response, 'cached shell');
  assert.deepEqual(cached, [scope + 'index.html']);
  for (const [method, url] of [
    ['GET', 'https://desarrollo.example/steps-maq/masters?company_id=527'],
    ['POST', 'https://desarrollo.example/steps-maq/sync'],
    ['GET', 'https://another.example/step_maquinaria_movil/static/app/index.html'],
  ]) {
    handlers.fetch({ request: { method, url }, respondWith: () => assert.fail('API or foreign origin cached') });
  }
  let activated;
  handlers.activate({ waitUntil: (value) => { activated = value; } });
  await activated;
  assert.deepEqual(deleted, ['steps-maq-shell-v1']);
  console.log('STEPS_MAQ_OFFLINE_OK: company URL works offline; APIs and other apps stay outside the cache');
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
