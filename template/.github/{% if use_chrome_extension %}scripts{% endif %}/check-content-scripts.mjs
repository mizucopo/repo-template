import { readFileSync, realpathSync } from "node:fs";
import { join, sep } from "node:path";
import { Script } from "node:vm";

const manifestPath = "dist/manifest.json";
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const dist = realpathSync("dist");

for (const { js = [] } of manifest.content_scripts ?? []) {
  for (const file of js) {
    try {
      const filename = realpathSync(join(dist, file));
      if (!filename.startsWith(dist + sep)) {
        throw new Error("Expected a file inside dist/");
      }
      // Compile as a classic script without executing the extension's code.
      void new Script(readFileSync(filename, "utf8"), { filename });
    } catch (error) {
      console.error(`${manifestPath} content_scripts: ${file}: ${error.message}`);
      process.exitCode = 1;
    }
  }
}
