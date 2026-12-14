import { createHash } from "node:crypto";
import "./check-node.mjs";
import { copyFile, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { gzip } from "node:zlib";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const destination = resolve(root, "dist");
const gzipAsync = promisify(gzip);
const dataFiles = ["blueprint-index.json", "mineral-locations.json"];
const dataVersionPlaceholder = "__BUILD_DATA_VERSION__";

const hash = (contents, length = 12) =>
  createHash("sha256").update(contents).digest("hex").slice(0, length);

const dataContents = new Map(
  await Promise.all(
    dataFiles.map(async (file) => [file, await readFile(resolve(root, "data", file))]),
  ),
);
const dataHasher = createHash("sha256");
for (const file of dataFiles) {
  dataHasher.update(`${file}\0`);
  dataHasher.update(dataContents.get(file));
  dataHasher.update("\0");
}
const dataVersion = `data-${dataHasher.digest("hex").slice(0, 16)}`;

const sourceApp = await readFile(resolve(root, "assets/app.js"), "utf8");
const placeholderCount = sourceApp.split(dataVersionPlaceholder).length - 1;
if (placeholderCount !== 1) {
  throw new Error(
    `assets/app.js must contain exactly one ${dataVersionPlaceholder} placeholder; found ${placeholderCount}`,
  );
}
const builtApp = sourceApp.replace(dataVersionPlaceholder, dataVersion);
const assets = new Map();
async function fingerprintImages(text, prefix) {
  const pattern = prefix === "assets/"
    ? /assets\/([\w/-]+\.(?:png|svg))/g
    : /\.\/([\w/-]+\.(?:png|svg))/g;
  for (const [, file] of text.matchAll(pattern)) {
    if (!assets.has(file)) assets.set(file, await readFile(resolve(root, "assets", file)));
  }
  return text.replace(pattern, (url, file) => `${url}?v=${hash(assets.get(file))}`);
}
const styles = await fingerprintImages(await readFile(resolve(root, "assets/styles.css"), "utf8"), "./");
const stylesVersion = hash(styles);
const appVersion = hash(builtApp);

const staging = await mkdtemp(resolve(root, ".site-build-"));
const output = resolve(staging, "next");
const previous = resolve(staging, "previous");
let moved = false;
try {
  await mkdir(resolve(output, "data"), { recursive: true });

  for (const file of ["favicon.ico", "robots.txt", "sitemap.xml", "sogousiteverification.txt"]) {
    await copyFile(resolve(root, file), resolve(output, file));
  }

  const indexHtml = (await readFile(resolve(root, "index.html"), "utf8"))
    .replace(/\.\/assets\/styles\.css(?:\?v=[^"']*)?/, `./assets/styles.css?v=${stylesVersion}`)
    .replace(/\.\/assets\/app\.js(?:\?v=[^"']*)?/, `./assets/app.js?v=${appVersion}`);
  await writeFile(resolve(output, "index.html"), await fingerprintImages(indexHtml, "assets/"));

  for (const file of dataFiles) {
    const contents = dataContents.get(file);
    const destination = resolve(output, "data", file);
    await writeFile(destination, contents);
    await writeFile(`${destination}.gz`, await gzipAsync(contents, { level: 9 }));
  }

  for (const [file, data] of assets) {
    const path = resolve(output, "assets", file);
    await mkdir(dirname(path), {recursive: true});
    await writeFile(path, data);
  }
  await copyFile(resolve(root, "assets/icons/LICENSE.txt"), resolve(output, "assets/icons/LICENSE.txt"));
  await writeFile(resolve(output, "assets/styles.css"), styles);
  await writeFile(resolve(output, "assets/app.js"), builtApp);

  try {
    await rename(destination, previous);
    moved = true;
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  try {
    await rename(output, destination);
    moved = false;
  } catch (error) {
    if (moved) await rename(previous, destination);
    moved = false;
    throw error;
  }
} finally {
  // Never discard the previous build if restoring it failed.
  if (!moved) await rm(staging, {recursive: true});
}

console.log(`Built production assets with data revision ${dataVersion}.`);
