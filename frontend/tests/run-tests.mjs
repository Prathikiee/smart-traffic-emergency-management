import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(__dirname, "..");
const tempDir = mkdtempSync(path.join(tmpdir(), "smart-traffic-fe-tests-"));

const TEST_FILES = ["cameraFeed.test.tsx", "emergencyDashboard.test.tsx"];

try {
  const compiledFiles = [];
  for (const file of TEST_FILES) {
    const outFile = path.join(tempDir, file.replace(/\.tsx?$/, ".mjs"));
    await build({
      entryPoints: [path.join(__dirname, file)],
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
    compiledFiles.push(outFile);
  }

  const result = spawnSync(process.execPath, ["--test", ...compiledFiles], {
    cwd: frontendDir,
    stdio: "inherit",
  });
  process.exitCode = result.status ?? 1;
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}
