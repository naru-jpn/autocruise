import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, unlinkSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const source = fileURLToPath(new URL("../dist/", import.meta.url));
const target = fileURLToPath(new URL("../../src/autocruise/studio/workbench/", import.meta.url));
const check = process.argv.includes("--check");

function files(root) {
  if (!existsSync(root)) return [];
  return readdirSync(root, { recursive: true, withFileTypes: true })
    .filter(entry => entry.isFile())
    .map(entry => resolve(entry.parentPath, entry.name).slice(root.length));
}

const built = files(source);
if (!built.includes("index.html") || !built.includes("THIRD_PARTY_LICENSES.md")) {
  throw new Error("Build Studio before packaging.");
}
const packaged = files(target);
const stale = packaged.filter(file => !built.includes(file));
const changed = built.filter(file => !packaged.includes(file) ||
  !readFileSync(resolve(source, file)).equals(readFileSync(resolve(target, file))));

if (check && (changed.length || stale.length)) {
  throw new Error("Packaged Studio is stale. Run npm --prefix studio run bundle.");
}
for (const file of changed) {
  const output = resolve(target, file);
  mkdirSync(dirname(output), { recursive: true });
  copyFileSync(resolve(source, file), output);
}
for (const file of stale) {
  if (!/^assets[/\\][^/\\]+-[\w-]+\.(js|css|svg)$/.test(file)) throw new Error("Unexpected file: " + file);
  unlinkSync(resolve(target, file));
}
