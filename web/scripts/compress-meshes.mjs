// Compress the staged robot meshes (public/generated/model/meshes/*.glb) in place with EXT_meshopt_compression.
// Geometry is quantized + meshopt-encoded; the viewer decodes with three's bundled MeshoptDecoder.
// Idempotent: files that already use the extension are skipped.  Run after render.web_assets (web/build.sh does).
import { readdir, stat } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Logger, NodeIO } from "@gltf-transform/core";
import { ALL_EXTENSIONS, EXTMeshoptCompression } from "@gltf-transform/extensions";
import { meshopt, weld } from "@gltf-transform/functions";
import { MeshoptDecoder, MeshoptEncoder } from "meshoptimizer";

const DIR = fileURLToPath(new URL("../public/generated/model/meshes/", import.meta.url));
await MeshoptDecoder.ready;
await MeshoptEncoder.ready;
const io = new NodeIO().setLogger(new Logger(Logger.Verbosity.WARN)).registerExtensions(ALL_EXTENSIONS).registerDependencies({ "meshopt.decoder": MeshoptDecoder, "meshopt.encoder": MeshoptEncoder });
let files;
try { files = (await readdir(DIR)).filter((f) => f.endsWith(".glb")); } catch { console.log("[meshes] no staged meshes; nothing to do"); process.exit(0); }
let before = 0, after = 0;
for (const f of files) {
  const p = join(DIR, f);
  const s0 = (await stat(p)).size;
  const doc = await io.read(p);
  if (doc.getRoot().listExtensionsUsed().some((e) => e.extensionName === EXTMeshoptCompression.EXTENSION_NAME)) { before += s0; after += s0; continue; }
  await doc.transform(weld(), meshopt({ encoder: MeshoptEncoder, level: "medium" }));
  await io.write(p, doc);
  const s1 = (await stat(p)).size;
  before += s0; after += s1;
}
console.log(`[meshes] ${files.length} GLB: ${(before / 1e6).toFixed(2)} MB -> ${(after / 1e6).toFixed(2)} MB (EXT_meshopt_compression)`);
