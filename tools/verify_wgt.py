#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_wgt.py — post-build verification of a preview .wgt.

Checks:
  - .sha256 sidecar matches the file
  - zip entries: config.xml first; PREVIEW_BUILD present; shp-deeplink.js + sp-sync.js present;
    no shp-bypass.js anywhere
  - config.xml: version == --expect-version; required_version="2.4";
    use.preview endpoint; eden_resume app-control; no preview privilege
  - widget.js: SHP_APP_VERSION == version; SHP_PREVIEW_BUILD == --expect-preview
  - no 'type="module"' in html, no import/export statements in shipped .js
  - no bypass strings in our 6 files

Usage: python3 tools/verify_wgt.py dist/TizenTube-old-tizen-v2.6.0-preview.1-unsigned.wgt \
           --expect-version 2.6.0 --expect-preview preview.1
"""
import argparse
import hashlib
import os
import re
import sys
import zipfile

OUR_FILES = ["config.xml", "index.html", "widget.js", "sp-sync.js", "shp-deeplink.js", "PREVIEW_BUILD"]
FORBIDDEN = ["shp-bypass", "__ttShpAccountPref", "__shpBypass", "WEB_PAGE_TYPE_ACCOUNT_SELECTOR",
             "account-selector", "ArrowDown", "pressSeq", "tryDomPick", "domClick", "accountTiles"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wgt")
    ap.add_argument("--expect-version", required=True)
    ap.add_argument("--expect-preview", required=True)
    a = ap.parse_args()
    fails = []
    passes = []

    def chk(name, cond, detail=""):
        if cond:
            passes.append(name)
            print("  PASS  " + name)
        else:
            fails.append(name + ((" — " + str(detail)) if detail else ""))
            print("  FAIL  " + name + ((" — " + str(detail)) if detail else ""))

    blob = open(a.wgt, "rb").read()
    digest = hashlib.sha256(blob).hexdigest()
    side = a.wgt + ".sha256"
    chk("sha256 sidecar matches", os.path.exists(side) and digest in open(side).read(), digest)

    with zipfile.ZipFile(a.wgt) as z:
        names = z.namelist()
    chk("config.xml is first entry", names[0] == "config.xml", names[:1])
    chk("PREVIEW_BUILD present", "PREVIEW_BUILD" in names)
    chk("shp-deeplink.js present", "shp-deeplink.js" in names)
    chk("sp-sync.js present", "sp-sync.js" in names)
    chk("no shp-bypass.js", not any("shp-bypass" in n for n in names))

    with zipfile.ZipFile(a.wgt) as z:
        cfg = z.read("config.xml").decode("utf-8")
        pb = z.read("PREVIEW_BUILD").decode("utf-8").strip()
        wjs = z.read("widget.js").decode("utf-8", "replace")
        chk("config.xml version == %s" % a.expect_version, 'version="%s"' % a.expect_version in cfg)
        chk("PREVIEW_BUILD == %s" % a.expect_preview, pb == a.expect_preview, pb)
        chk("required_version=2.4", 'required_version="2.4"' in cfg)
        chk("use.preview endpoint", "http://samsung.com/tv/metadata/use.preview" in cfg
            and "endpoint_URL=http://192.168.31.2:18091/preview.json" in cfg)
        chk("eden_resume app-control", "http://samsung.com/appcontrol/operation/eden_resume" in cfg)
        chk("no preview privilege", not re.search(r"privilege[^>]*preview", cfg, re.I))
        chk("widget.js SHP_APP_VERSION == %s" % a.expect_version,
            ("SHP_APP_VERSION = '%s'" % a.expect_version) in wjs)
        chk("widget.js SHP_PREVIEW_BUILD == %s" % a.expect_preview,
            ("SHP_PREVIEW_BUILD = '%s'" % a.expect_preview) in wjs)
        chk("index.html no type=module", 'type="module"' not in z.read("index.html").decode("utf-8", "replace"))
        bad_esm = []
        for n in names:
            if n.endswith(".js"):
                body = z.read(n).decode("utf-8", "replace")
                if re.search(r"^\s*(import|export)\s", body, re.M) or re.search(r"\bimport\s*\(", body):
                    bad_esm.append(n)
        chk("no ES module syntax in shipped js", not bad_esm, bad_esm[:3])
        bads = []
        for f in OUR_FILES:
            body = z.read(f).decode("utf-8", "replace") if f in names else ""
            for b in FORBIDDEN:
                if b in body:
                    bads.append(f + ":" + b)
        chk("no bypass/auto-account-pick strings in our files", not bads, bads[:4])

    print("")
    print("RESULT: %d PASS / %d FAIL" % (len(passes), len(fails)))
    print("WGT: %s (%d bytes) sha256=%s" % (os.path.abspath(a.wgt), len(blob), digest))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
