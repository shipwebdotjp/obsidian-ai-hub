#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const npmCommand = process.platform === "win32" ? "npm.cmd" : "npm";

// 既知の残存 advisory はパッケージ名ではなく GHSA ID 単位で許可する。
// 現在残っているのは React Router v6 系の 4 件のみで、いずれも修正には v7 系への
// メジャー更新が必要。v7 移行時または新規 advisory 追加時に再評価する。
const ALLOWED_GHSA = new Set([
  "ghsa-wrjc-x8rr-h8h6",
  "ghsa-337j-9hxr-rhxg",
  "ghsa-7m2v-44vx-v55w",
  "ghsa-x8j4-g9rr-8j87",
]);

function fail(message) {
  console.error(`audit check failed: ${message}`);
  process.exit(1);
}

const result = spawnSync(npmCommand, ["audit", "--json"], {
  cwd: frontendDir,
  encoding: "utf8",
  maxBuffer: 16 * 1024 * 1024,
  shell: process.platform === "win32",
});

if (result.error) {
  fail(`could not run npm audit: ${result.error.message}`);
}
if (result.status !== 0 && result.status !== 1) {
  const details = (result.stderr || result.stdout || "").trim();
  fail(`npm audit exited with status ${result.status}${details ? `: ${details}` : ""}`);
}

let report;
try {
  report = JSON.parse(result.stdout);
} catch (error) {
  fail(`npm audit did not return valid JSON: ${error.message}`);
}
if (!report || typeof report !== "object" || Array.isArray(report)) {
  fail("npm audit returned an unexpected report");
}
if (report.error) {
  const code = report.error.code ?? "unknown";
  const detail = report.error.summary ?? report.error.message ?? JSON.stringify(report.error);
  fail(`npm audit reported an error (${code}): ${detail}`);
}
if (
  typeof report.auditReportVersion !== "number" ||
  !report.metadata ||
  typeof report.metadata.vulnerabilities !== "object" ||
  report.metadata.vulnerabilities === null ||
  !report.vulnerabilities ||
  typeof report.vulnerabilities !== "object" ||
  Array.isArray(report.vulnerabilities)
) {
  fail("npm audit returned an unexpected report (missing audit metadata)");
}

const vulnerabilities = report.vulnerabilities;
const allowedFindings = [];
const unexpectedFindings = [];
const seenAllowed = new Set();
const seenUnexpected = new Set();

function recordAllowed(packageName, ghsa, severity, title) {
  const key = `${packageName}\0${ghsa}`;
  if (seenAllowed.has(key)) return;
  seenAllowed.add(key);
  allowedFindings.push({ packageName, ghsa, severity, title });
}

function recordUnexpected(packageName, ghsa, severity, title) {
  const key = `${packageName}\0${ghsa ?? title}`;
  if (seenUnexpected.has(key)) return;
  seenUnexpected.add(key);
  unexpectedFindings.push({ packageName, ghsa, severity, title });
}

for (const [packageName, vulnerability] of Object.entries(vulnerabilities)) {
  if (!vulnerability || typeof vulnerability !== "object" || Array.isArray(vulnerability)) {
    recordUnexpected(packageName, null, "unknown", "vulnerability entry has an unexpected shape");
    continue;
  }
  const viaList = Array.isArray(vulnerability.via) ? vulnerability.via : [];
  if (viaList.length === 0) {
    recordUnexpected(
      packageName,
      null,
      vulnerability.severity ?? "unknown",
      "vulnerability entry has no advisory details",
    );
    continue;
  }

  for (const via of viaList) {
    if (typeof via === "string") {
      // 直接の advisory ではなく、依存先パッケージの脆弱性を指す参照。
      // 参照先も vulnerabilities に含まれて検査される。
      if (!Object.hasOwn(vulnerabilities, via)) {
        recordUnexpected(
          packageName,
          null,
          vulnerability.severity ?? "unknown",
          `referenced vulnerable package is missing from audit report: ${via}`,
        );
      }
      continue;
    }

    const url = typeof via === "object" && via !== null ? via.url : null;
    const match = typeof url === "string" ? url.match(/github\.com\/advisories\/(GHSA-[a-z0-9-]+)/i) : null;
    if (!match) {
      recordUnexpected(
        packageName,
        null,
        typeof via === "object" && via?.severity ? via.severity : (vulnerability.severity ?? "unknown"),
        typeof via === "object" && via?.title ? via.title : `advisory without a GHSA ID: ${String(url)}`,
      );
      continue;
    }

    const ghsa = match[1].toLowerCase();
    const displayGhsa = match[1];
    const severity = via.severity ?? vulnerability.severity ?? "unknown";
    const title = via.title ?? "";

    if (ALLOWED_GHSA.has(ghsa)) {
      recordAllowed(packageName, displayGhsa, severity, title);
    } else {
      recordUnexpected(packageName, displayGhsa, severity, title);
    }
  }
}

const counts = report.metadata.vulnerabilities;
console.log(
  `npm audit summary: total=${counts.total ?? 0} critical=${counts.critical ?? 0} high=${counts.high ?? 0} ` +
    `moderate=${counts.moderate ?? 0} low=${counts.low ?? 0}`,
);

if (allowedFindings.length > 0) {
  console.warn(`allowed known advisories (${allowedFindings.length}):`);
  for (const finding of allowedFindings) {
    console.warn(`- ${finding.ghsa} [${finding.severity}] ${finding.packageName}: ${finding.title}`);
  }
}

if (unexpectedFindings.length > 0) {
  console.error(`unexpected advisories (${unexpectedFindings.length}):`);
  for (const finding of unexpectedFindings) {
    const id = finding.ghsa ?? "(no GHSA ID)";
    console.error(`- ${id} [${finding.severity}] ${finding.packageName}: ${finding.title}`);
  }
  fail("unexpected vulnerabilities found");
}

const reportedTotal = report.metadata.vulnerabilities.total ?? 0;
const enumeratedPackages = Object.keys(vulnerabilities).length;
if (reportedTotal !== enumeratedPackages) {
  fail(
    `npm audit summary reports ${reportedTotal} vulnerable package(s) but ${enumeratedPackages} entries were enumerated`,
  );
}
if (reportedTotal > 0 && allowedFindings.length + unexpectedFindings.length === 0) {
  fail("npm audit reported vulnerabilities but no advisory details were parsed");
}

console.log(`audit passed: ${allowedFindings.length} allowed advisory finding(s), 0 unexpected.`);
