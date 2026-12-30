#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ci_build.py — pack the patched app/ tree into an UNSIGNED .wgt for Tizen 2.4.

Versioning rule (same as the local project):
  * config.xml version == upstream version (e.g. 2.6.0)
  * local patch label = app/PREVIEW_BUILD ("preview.N")
  * output name: TizenTube-old-tizen-v<version>-<preview_build>-unsigned.wgt

Gates (exit non-zero on violation):
  - config.xml: use.preview endpoint, eden_resume app-control, required_version=2.4,
    unchanged app id, no preview privilege
  - widget.js: SHP_APP_VERSION == version, SHP_PREVIEW_BUILD == preview_build,
    sp-sync.js injected, NO shp-bypass
  - files: shp-deeplink.js, sp-sync.js, PREVIEW_BUILD present; no shp-bypass.js
  - forbidden strings (auto account pick / synthetic keys) absent from our files
  - no ES module syntax in shipped js (type="module", import/export statements)

Usage: python3 tools/ci_build.py --app app --out dist
"""
import argparse
import hashlib
import os
import re
import sys
import zipfile

FORBIDDEN_FILES = ["shp-bypass.js"]
FORBIDDEN_STRINGS = ["shp-bypass", "__ttShpAccountPref", "__shpBypass", "WEB_PAGE_TYPE_ACCOUNT_SELECTOR",
                     "account-selector", "ArrowDown", "pressSeq", "tryDomPick", "domClick", "accountTiles"]
OUR_FILES = ["config.xml", "index.html", "widget.js", "sp-sync.js", "shp-deeplink.js", "PREVIEW_BUILD"]
ORDER_FIRST = ["config.xml", "index.html", "shp-deeplink.js", "sp-sync.js", "PREVIEW_BUILD"]


def die(msg):
    print("CI BUILD FAILED: " + msg)
    sys.exit(1)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="app")
    ap.add_argument("--out", default="dist")
    a = ap.parse_args()
    app = os.path.abspath(a.app)
    out_dir = os.path.abspath(a.out)
    os.makedirs(out_dir, exist_ok=True)

    cfg = open(os.path.join(app, "config.xml"), encoding="utf-8").read()
    m = re.search(r'<widget[^>]*\bversion="([^"]+)"', cfg)
    if not m:
        die("config.xml has no widget version")
    version = m.group(1)
    if not os.path.exists(os.path.join(app, "PREVIEW_BUILD")):
        die("missing app/PREVIEW_BUILD")
    preview_build = open(os.path.join(app, "PREVIEW_BUILD"), encoding="utf-8").read().strip()
    if not re.match(r"^preview\.\d+$", preview_build):
        die("PREVIEW_BUILD must look like preview.N, got %r" % preview_build)

    for needle in (
        '<tizen:application id="TTIconT029.IconTest" package="TTIconT029" required_version="2.4"/>',
        '<tizen:profile name="tv-samsung"/>',
        'http://samsung.com/tv/metadata/use.preview',
        'endpoint_URL=http://192.168.31.2:18091/preview.json',
        'http://samsung.com/appcontrol/operation/eden_resume',
        '<tizen:src name="index.html" reload="disable"/>',
    ):
        if needle not in cfg:
            die("config.xml missing: " + needle)
    if re.search(r"privilege[^>]*preview", cfg, re.I):
        die("config.xml must not declare a preview privilege")
    if 'required_version="2.4"' not in cfg:
        die('required_version must stay 2.4')

    wjs = open(os.path.join(app, "widget.js"), encoding="utf-8").read()
    for needle in ("window.__SP_SYNC_ENDPOINT", "script('sp-sync.js')", "SHP_SYNC_TOKEN = ",
                   "SHP_APP_VERSION = '%s'" % version, "SHP_PREVIEW_BUILD = '%s'" % preview_build,
                   'window.__ttAppVer="%s"' % version, 'window.__ttPreviewBuild="%s"' % preview_build):
        if needle not in wjs:
            die("widget.js missing: " + needle + " (version=%s preview=%s)" % (version, preview_build))
    if "shp-bypass" in wjs:
        die("widget.js references shp-bypass")
    for f in ("shp-deeplink.js", "sp-sync.js", "PREVIEW_BUILD"):
        if not os.path.exists(os.path.join(app, f)):
            die("missing app/" + f)
    for f in FORBIDDEN_FILES:
        if os.path.exists(os.path.join(app, f)):
            die("forbidden file present: " + f)
    for rel in OUR_FILES:
        body = open(os.path.join(app, rel), encoding="utf-8", errors="replace").read()
        for bad in FORBIDDEN_STRINGS:
            if bad in body:
                die("forbidden string %r in app/%s" % (bad, rel))

    files = []
    for base, dirs, names in os.walk(app):
        dirs.sort()
        for n in sorted(names):
            full = os.path.join(base, n)
            rel = os.path.relpath(full, app).replace(os.sep, "/")
            files.append((rel, full))

    # ES module syntax gate on shipped js
    for rel, full in files:
        if rel.endswith(".js"):
            body = open(full, encoding="utf-8", errors="replace").read()
            if re.search(r"^\s*(import|export)\s", body, re.M) or re.search(r"\bimport\s*\(", body):
                die("ES module syntax in shipped js: " + rel)
        if rel.endswith(".html"):
            if 'type="module"' in open(full, encoding="utf-8", errors="replace").read():
                die("type=module in " + rel)

    def key(item):
        rel = item[0]
        if rel in ORDER_FIRST:
            return (0, ORDER_FIRST.index(rel))
        return (1, rel)
    files.sort(key=key)
    if files[0][0] != "config.xml":
        die("config.xml must be the first zip entry")
    for rel, _ in files:
        if re.search(r"(author-signature|signature\d*\.xml)$", rel):
            die("signature file must not be in the unsigned package: " + rel)

    base_name = "TizenTube-old-tizen-v%s-%s" % (version, preview_build)
    out = os.path.join(out_dir, base_name + "-unsigned.wgt")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel, full in files:
            zi = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            zi.external_attr = 0o644 << 16
            with open(full, "rb") as f:
                z.writestr(zi, f.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        bad = z.testzip()
        inner_cfg = z.read("config.xml").decode("utf-8")
        inner_pb = z.read("PREVIEW_BUILD").decode("utf-8").strip()
    if bad:
        die("zip corrupt: " + str(bad))
    if set(names) != set(rel for rel, _ in files):
        die("zip entries differ from app/ files")
    if names[0] != "config.xml":
        die("first entry is not config.xml")
    if 'version="%s"' % version not in inner_cfg:
        die("packed config.xml version mismatch")
    if inner_pb != preview_build:
        die("packed PREVIEW_BUILD mismatch")
    for f in FORBIDDEN_FILES:
        if f in names:
            die("forbidden file inside wgt: " + f)

    digest = sha256_file(out)
    with open(out + ".sha256", "w", encoding="utf-8") as f:
        f.write("%s  %s\n" % (digest, os.path.basename(out)))
    print("CI BUILD OK  upstream_version=%s  preview_build=%s  files=%d  bytes=%d"
          % (version, preview_build, len(names), os.path.getsize(out)))
    print("WGT=%s" % out)
    print("SHA256=%s" % digest)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write("wgt=%s\nsha256=%s\nbase=%s\nversion=%s\npreview=%s\n"
                    % (out, digest, base_name, version, preview_build))
    return 0


if __name__ == "__main__":
    sys.exit(main())
