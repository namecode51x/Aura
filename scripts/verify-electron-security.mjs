import { readFile } from 'node:fs/promises';
import { join } from 'node:path';

const root = new URL('..', import.meta.url);
const read = (relative) => readFile(new URL(relative, root), 'utf8');
const failures = [];

const main = await read('desktop/electron/main/index.ts');
const preload = await read('desktop/electron/preload/index.ts');
const packageJson = JSON.parse(await read('desktop/package.json'));

const required = [
  ['contextIsolation', /contextIsolation:\s*true/g],
  ['nodeIntegration disabled', /nodeIntegration:\s*false/g],
  ['renderer sandbox', /sandbox:\s*true/g],
  ['CSP header', /Content-Security-Policy/],
  ['permission deny by default', /setPermissionRequestHandler/],
  ['permission checks deny by default', /setPermissionCheckHandler/],
  ['webview denied', /will-attach-webview/],
  ['navigation allowlist', /will-navigate/],
  ['redirect allowlist', /will-redirect/],
  ['window creation denied', /setWindowOpenHandler\(\(\) => \(\{ action: 'deny' \}\)\)/],
];
for (const [label, pattern] of required) {
  if (!pattern.test(main)) failures.push(`Falta el control Electron: ${label}`);
}
if (!/contextBridge\.exposeInMainWorld\(['"]aura['"]/.test(preload)) {
  failures.push('El preload no expone una API bridge explícita de Aura.');
}
if (packageJson.build?.asar !== true) failures.push('El empaquetado debe usar asar=true.');
if (packageJson.build?.win?.target?.some?.((target) => target.target === 'dir')) {
  failures.push('El release no debe incluir el target dir sin firma.');
}

if (failures.length) {
  console.error('Electron security gate FAILED');
  for (const failure of failures) console.error(`- ${failure}`);
  process.exit(1);
}
console.log('Electron security gate passed: renderer isolation, CSP, permissions, navigation and packaging checks are present.');
