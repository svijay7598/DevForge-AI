#!/usr/bin/env node
/**
 * Fail fast if Node is too old for Angular 22.
 *
 * The Angular CLI refuses to start below these versions, and the error it
 * prints arrives only after a dependency install — so checking here saves a
 * confusing detour. Kept as a file rather than an inline `node -e` because
 * PowerShell mangles quotes when passing a script as an argument.
 */
const REQUIRED = '^22.22.3 || ^24.15.0 || >=26.0.0';

const [major, minor, patch] = process.versions.node.split('.').map(Number);

const satisfies =
  (major === 22 && (minor > 22 || (minor === 22 && patch >= 3))) ||
  (major === 24 && minor >= 15) ||
  major >= 26;

if (!satisfies) {
  console.error(
    `Node ${process.versions.node} is too old.\n` +
      `Angular 22 requires ${REQUIRED}.\n` +
      `Install a supported version (https://nodejs.org/) and try again.`,
  );
  process.exit(1);
}

console.log(`node ok: v${process.versions.node}`);
