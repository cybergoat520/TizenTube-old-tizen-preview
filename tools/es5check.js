#!/usr/bin/env node
/* es5check.js — acorn ecmaVersion 5 gate for shipped app/*.js (Tizen 2.4 WebKit 538.1).
 * Usage: node tools/es5check.js [app_dir]  (default: app)
 */
'use strict';
const fs = require('fs');
const path = require('path');
let acorn;
try { acorn = require('acorn'); } catch (e) { acorn = require('./vendor/acorn.js'); }

const dir = process.argv[2] ? path.resolve(process.argv[2]) : path.join(__dirname, '..', 'app');
const files = fs.readdirSync(dir).filter(function (f) { return /\.js$/.test(f); }).sort();
let bad = 0;
for (const f of files) {
  const src = fs.readFileSync(path.join(dir, f), 'utf8').replace(/^\uFEFF/, '');
  try {
    acorn.parse(src, { ecmaVersion: 5, sourceType: 'script' });
    console.log('  PASS  ES5 ' + f + ' (' + src.length + ' chars)');
  } catch (e) {
    bad++;
    console.log('  FAIL  ES5 ' + f + ': ' + e.message);
  }
}
if (bad === 0) {
  console.log('ES5 GATE: PASS (' + files.length + ' files)');
  process.exit(0);
} else {
  console.log('ES5 GATE: FAIL (' + bad + ' of ' + files.length + ')');
  process.exit(1);
}
