import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(__dirname, "..");
const tempDir = mkdtempSync(path.join(tmpdir(), "smart-traffic-fe-tests-"));
const outFile = path.join(tempDir, "cameraFeed.test.mjs");

try {
  await build({
    entryPoints: [path.join(__dirname, "cameraFeed.test.tsx")],
    outfile: outFile,
    bundle: true,
    platform: "node",
    format: "esm",
    jsx: "automatic",
    logLevel: "silent",
    external: ["node:*"],
    banner: {
      js: 'import { createRequire as __createRequire } from "node:module"; const require = __createRequire(import.meta.url);',
    },
  });

  const result = spawnSync(process.execPath, ["--test", outFile], {
    cwd: frontendDir,
    stdio: "inherit",
  });
  process.exitCode = result.status ?? 1;
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}
