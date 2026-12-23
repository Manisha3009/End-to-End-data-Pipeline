// Copies src/ to dist/ and writes the addresses from Vercel's environment variables into it.
//
//   API_BASE_URL    required   https://<your-api>.onrender.com
//   DASHBOARD_URL   optional   https://<your-dashboard>.onrender.com
//   GITHUB_URL      optional   https://github.com/<you>/<repository>
//
// These end up in public JavaScript, so never put a secret (such as API_KEY) here.
import { cp, readFile, rm, writeFile } from "node:fs/promises";

function address(name) {
  const value = (process.env[name] ?? "").trim().replace(/\/+$/, "");
  if (!value) return "";
  const url = new URL(value); // throws on a typo, which stops the deployment with a clear message
  if (url.protocol !== "https:" && url.hostname !== "localhost" && url.hostname !== "127.0.0.1") {
    throw new Error(`${name} must start with https://`);
  }
  return value;
}

const config = {
  apiBaseUrl: address("API_BASE_URL"),
  dashboardUrl: address("DASHBOARD_URL"),
  githubUrl: address("GITHUB_URL"),
};
if (!config.apiBaseUrl) {
  console.warn("API_BASE_URL is not set. The page will say so instead of showing data.");
}

await rm("dist", { recursive: true, force: true });
await cp("src", "dist", { recursive: true });
await writeFile("dist/config.js", `window.APP_CONFIG = ${JSON.stringify(config)};\n`);

// Content Security Policy: the page may talk to this one API and nothing else.
const connect = config.apiBaseUrl ? new URL(config.apiBaseUrl).origin : "'none'";
const html = await readFile("dist/index.html", "utf8");
await writeFile("dist/index.html", html.replace("__API_ORIGIN__", connect));
console.log("Built dist/ with", config);
