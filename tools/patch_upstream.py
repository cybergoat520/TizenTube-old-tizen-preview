#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""patch_upstream.py — re-apply the local Smart Hub Preview patch set to a pristine
TizenTube-old-tizen upstream extract.

VERSIONING (see REPORT-v2.6.0-preview.1.md §版本管理):
  * config.xml `version` stays the UPSTREAM version (e.g. 2.6.0) — Samsung needs x.y.z and
    we keep it in lock-step with the upstream release the patch is built on.
  * the local patch label lives in app/PREVIEW_BUILD ("preview.N") and in the wgt name:
    TizenTube-old-tizen-v<upstream>-<preview.N>-signed.wgt.

Usage:
  python3 tools/patch_upstream.py --src backup-v2.6.0 --out app --preview-build preview.1
  python3 tools/patch_upstream.py --src /tmp/upstream-2.6.1 --out /tmp/patched \
      --version 2.6.1 --preview-build preview.2

What it changes (idempotent; a re-run on an already patched tree is a no-op):
  1. config.xml  + use.preview metadata + eden_resume app-control (no preview privilege)
  2. index.html  + <script src="shp-deeplink.js"> before logger.js; title -> upstream version
  3. widget.js   + boot video take (__shpBootVideo), hash boot script, sp-sync.js injection
                   with endpoint/token/appver/preview-build globals, one-shot watchdog,
                   the shp* block before `function menu() {`
  4. copies shp-deeplink.js / sp-sync.js and writes PREVIEW_BUILD
  NO account-selector bypass, NO synthetic keys, NO auto account pick (removed in preview.1).

Exit code 0 only if every anchor was found and every assertion holds.
"""
import argparse
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

DEFAULT_ENDPOINT = "http://192.168.31.2:18091/preview.json"
SYNC_ENDPOINT = "http://192.168.31.2:18091/sync"
DEFAULT_PREVIEW_BUILD = "preview.1"

SHP_WIDGET_BLOCK_TPL = '    /* ---- preview.1: Smart Hub Preview deep link + feed sync (upstream @@VER@@) ---- */\n    var SHP_APP_VERSION = \'@@VER@@\';\n    var SHP_PREVIEW_BUILD = \'@@PB@@\';\n    var SHP_SYNC_ENDPOINT = \'http://192.168.31.2:18091/sync\';\n    var SHP_SYNC_TOKEN = \'67226b3213488af021c6706a3433b47b0ba12d6dbaf24639\';\n    function shpHashBootScript() {\n        return \'<script>(function(){var v="";try{v=String(parent.__shpBootVideo||"");}catch(e){}if(v){try{window.__ttBootVideo=v;location.hash="#/watch?v="+v;if(parent.__legacyLog&&parent.__legacyLog.record)parent.__legacyLog.record("preview.route","cold hash #/watch?v="+v);}catch(e){}}})();<\\/script>\';\n    }\n    function shpValidId(id) {\n        return typeof id === \'string\' && /^[A-Za-z0-9_-]{11}$/.test(id);\n    }\n    function shpSetFrameHash(h) {\n        try {\n            if (player && player.contentWindow) { player.contentWindow.location.hash = h; return true; }\n        } catch (_) {}\n        return false;\n    }\n    function shpFrameLoaded() {\n        return setup.style.display === \'none\' && player.style.display !== \'none\';\n    }\n    var shpRouteRetried = false;\n    function shpRouteWatchdog() {\n        if (shpRouteRetried) { return; }\n        setTimeout(function () {\n            if (shpRouteRetried || !shpFrameLoaded()) { return; }\n            var appReady = false;\n            try { appReady = !!(player.contentWindow && player.contentWindow._yttv); } catch (_) {}\n            if (!appReady) {\n                shpRouteRetried = true;\n                log.record(\'preview.route\', \'YouTube not ready after hash route; reloading home\');\n                window.__ttShpPending = \'\';\n                connect();\n            }\n        }, (window.__shpWatchdogMs || 15000));\n    }\n    window.__shpApplyVideo = function (id) {\n        if (!shpValidId(id)) { window.__shpApplyHome(); return false; }\n        window.__ttShpPending = id;\n        if (shpFrameLoaded()) {\n            var ok = shpSetFrameHash(\'#/watch?v=\' + id);\n            log.record(\'preview.route\', \'runtime hash #/watch?v=\' + id + \' ok=\' + ok);\n            if (!ok) { connect(); }\n            shpRouteWatchdog();\n            return ok;\n        }\n        log.record(\'preview.route\', \'pending hash #/watch?v=\' + id);\n        connect();\n        return true;\n    };\n    window.__shpApplyHome = function () {\n        window.__ttShpPending = \'\';\n        if (shpFrameLoaded()) {\n            var h = \'\';\n            try { h = String(player.contentWindow.location.hash || \'\'); } catch (_) {}\n            if (h.indexOf(\'/watch\') >= 0) {\n                shpSetFrameHash(\'#/\');\n                log.record(\'preview.route\', \'invalid target -> home #/\');\n            }\n        }\n        log.record(\'preview.route\', \'home\');\n    };\n'

BOOT_SNIPPET = """            var shpBoot = '';
            try { if (typeof window.__ttShpTakePending === 'function') { shpBoot = window.__ttShpTakePending() || ''; } } catch (_) {}
            window.__shpBootVideo = (typeof shpBoot === 'string' && /^[A-Za-z0-9_-]{11}$/.test(shpBoot)) ? shpBoot : '';
"""

APP_CONTROL_BLOCK = """    <!-- {label}: Smart Hub Preview card click -> eden_resume app-control (same pattern as validated FnTV / 哆啦 / bilibili packages) -->
    <tizen:app-control>
        <tizen:src name="index.html" reload="disable"/>
        <tizen:operation name="http://samsung.com/appcontrol/operation/eden_resume"/>
    </tizen:app-control>
"""

PREVIEW_META_BLOCK = """    <!-- {label}: Samsung Smart Hub Preview (public preview metadata; no preview privilege) -->
    <tizen:metadata key="http://samsung.com/tv/metadata/use.preview" value="endpoint_URL={endpoint}"/>
"""

FORBIDDEN = ["shp-bypass", "__ttShpAccountPref", "__shpBypass", "WEB_PAGE_TYPE_ACCOUNT_SELECTOR",
             "account-selector", "ArrowDown", "pressSeq", "tryDomPick"]


def die(msg):
    print("PATCH FAILED: " + msg)
    sys.exit(1)


def read(p):
    with open(p, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def patch_config(xml, label, endpoint):
    """label is the preview build (e.g. preview.1) used in the comment; version is untouched."""
    changed = False
    eol = "\r\n" if "\r\n" in xml else "\n"

    def blk(text):
        return "".join(line + eol for line in text.rstrip("\n").split("\n"))

    if "http://samsung.com/tv/metadata/use.preview" not in xml:
        m = re.search(r'^[ \t]*<tizen:metadata key="http://samsung\.com/tv/metadata/prelaunch\.support"[^>]*/>[ \t]*(?:\r?\n|$)', xml, re.M)
        block = blk(PREVIEW_META_BLOCK.replace("{label}", label).replace("{endpoint}", endpoint))
        if m:
            xml = xml[:m.end()] + block + xml[m.end():]
        else:
            m = re.search(r"^[ \t]*<tizen:setting\b", xml, re.M)
            if not m:
                die("config.xml: cannot find an anchor for the use.preview metadata")
            xml = xml[:m.start()] + block + xml[m.start():]
        changed = True
    if "http://samsung.com/appcontrol/operation/eden_resume" not in xml:
        m = re.search(r"^[ \t]*<tizen:application\b[^>]*/>[ \t]*(?:\r?\n|$)", xml, re.M)
        if not m:
            die("config.xml: cannot find <tizen:application .../> to anchor the app-control block")
        xml = xml[:m.end()] + blk(APP_CONTROL_BLOCK.replace("{label}", label)) + xml[m.end():]
        changed = True
    if 'required_version="2.4"' not in xml:
        die("config.xml: required_version=2.4 disappeared")
    if re.search(r"privilege[^>]*preview", xml, re.I):
        die("config.xml: a preview privilege must not be declared")
    return xml, changed


def patch_index(html, version):
    changed = False
    if 'src="shp-deeplink.js"' not in html:
        if '<script src="logger.js"></script>' not in html:
            die("index.html: cannot find <script src=\"logger.js\"></script>")
        html = html.replace('<script src="logger.js"></script>',
                            '<script src="shp-deeplink.js"></script><script src="logger.js"></script>', 1)
        changed = True
    new_html, n = re.subn(r'(TizenTube Legacy )\d+\.\d+\.\d+', 'TizenTube Legacy ' + version, html, count=1)
    if n and new_html != html:
        html = new_html
        changed = True
    return html, changed


def patch_widget(js, sync_token, app_version, preview_build, sync_endpoint):
    changed = False
    # (a) take the pending videoId once per page load, just before the html is transformed
    if "window.__shpBootVideo" not in js:
        anchor = "            var html = xhr.responseText.replace("
        if anchor not in js:
            die("widget.js: cannot find 'var html = xhr.responseText.replace(' (upstream changed the XHR onload?)")
        js = js.replace(anchor, BOOT_SNIPPET + anchor, 1)
        changed = True
    # (b) hash route script right after <base href="https://www.youtube.com/tv">
    if "shpHashBootScript()" not in js:
        anchor = """'$&<base href="https://www.youtube.com/tv">"""
        if anchor not in js:
            die("widget.js: cannot find the <base href> injection point")
        js = js.replace(anchor, anchor + "' + shpHashBootScript() + '", 1)
        changed = True
    # (b3) inject sp-sync.js into the mods page <body> (after userScript.js), NO bypass script
    if "script('sp-sync.js')" not in js:
        m = re.search(r"\(mode === 'mods' \? script\('userScript\.js'\) : ''\)", js)
        if not m:
            die("widget.js: cannot find the mods userScript injection point")
        new_inject = ("(mode === 'mods' ? script('userScript.js') +\n"
                      "                '<script>window.__SP_SYNC_ENDPOINT=\"" + sync_endpoint +
                      "\";window.__SP_SYNC_TOKEN=\"" + sync_token +
                      "\";window.__ttAppVer=\"" + app_version +
                      "\";window.__ttPreviewBuild=\"" + preview_build +
                      "\";window.__SP_PLACEHOLDER=false;</script>' +\n"
                      "                script('sp-sync.js') : '')")
        js = js[:m.start()] + new_inject + js[m.end():]
        changed = True
    # (c) arm the one-shot watchdog after the frame has been written
    if "shpRouteWatchdog(); }" not in js:
        anchor = "                frameDocument.open(); frameDocument.write(html); frameDocument.close();\n"
        if anchor not in js:
            die("widget.js: cannot find frameDocument.open(); frameDocument.write(html); frameDocument.close();")
        js = js.replace(anchor, anchor + "                if (window.__shpBootVideo) { shpRouteWatchdog(); }\n", 1)
        changed = True
    # (d) the shp* block before function menu()
    if "window.__shpApplyVideo" not in js:
        m = re.search(r"^[ \t]*function menu\(\) \{", js, re.M)
        if not m:
            die("widget.js: cannot find 'function menu() {'")
        block = SHP_WIDGET_BLOCK_TPL.replace("@@VER@@", app_version).replace("@@PB@@", preview_build)
        js = js[:m.start()] + block + js[m.start():]
        changed = True
    return js, changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="pristine upstream extract directory")
    ap.add_argument("--out", default=os.path.join(ROOT, "app"), help="output directory (default: ./app)")
    ap.add_argument("--version", default="", help="upstream version to stamp (default: read from src config.xml)")
    ap.add_argument("--preview-build", default=DEFAULT_PREVIEW_BUILD, help="local patch label (default preview.1)")
    ap.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="use.preview endpoint URL")
    ap.add_argument("--sync-endpoint", default=SYNC_ENDPOINT, help="POST /sync endpoint injected into the page")
    ap.add_argument("--shp", default=os.path.join(ROOT, "app", "shp-deeplink.js"), help="shp-deeplink.js source")
    ap.add_argument("--sync-js", default=os.path.join(ROOT, "app", "sp-sync.js"), help="sp-sync.js source")
    ap.add_argument("--sync-token", default=os.path.join(ROOT, "data", "sync.token"), help="sync token file (0600)")
    ap.add_argument("--force", action="store_true", help="overwrite --out even if it already has files")
    a = ap.parse_args()

    src = os.path.abspath(a.src)
    out = os.path.abspath(a.out)
    if src == out:
        die("--src and --out must differ (keep the upstream extract pristine)")
    for f in ("config.xml", "index.html", "widget.js"):
        if not os.path.exists(os.path.join(src, f)):
            die("missing %s in %s" % (f, src))
    for f in (a.shp, a.sync_js):
        if not os.path.exists(f):
            die("missing source script: " + f)
    if not os.path.exists(a.sync_token):
        die("missing sync token file: " + a.sync_token)
    sync_token = read(a.sync_token).strip()
    if not re.match(r"^[0-9a-f]{48}$", sync_token):
        die("sync token must be 48 lowercase hex chars")
    if not re.match(r"^preview\.\d+$", a.preview_build):
        die("--preview-build must look like preview.N")

    version = a.version.strip()
    if not version:
        m = re.search(r'<widget[^>]*\bversion="([^"]+)"', read(os.path.join(src, "config.xml")))
        if not m:
            die("cannot read upstream version from src config.xml")
        version = m.group(1)

    if os.path.exists(out) and os.listdir(out) and not a.force:
        die("output dir %s is not empty (use --force to overwrite)" % out)
    if os.path.exists(out) and a.force:
        shutil.rmtree(out)
    os.makedirs(out, exist_ok=True)

    for name in os.listdir(src):
        s = os.path.join(src, name)
        d = os.path.join(out, name)
        if os.path.isdir(s):
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)

    cfg, c1 = patch_config(read(os.path.join(out, "config.xml")), a.preview_build, a.endpoint)
    write(os.path.join(out, "config.xml"), cfg)
    hidx, c2 = patch_index(read(os.path.join(out, "index.html")), version)
    write(os.path.join(out, "index.html"), hidx)
    wjs, c3 = patch_widget(read(os.path.join(out, "widget.js")), sync_token, version, a.preview_build, a.sync_endpoint)
    write(os.path.join(out, "widget.js"), wjs)
    c4 = False
    for dst, src_f in {"shp-deeplink.js": a.shp, "sp-sync.js": a.sync_js}.items():
        dstp = os.path.join(out, dst)
        if not os.path.exists(dstp) or open(dstp, "rb").read() != open(src_f, "rb").read():
            shutil.copyfile(src_f, dstp)
            c4 = True
    pbp = os.path.join(out, "PREVIEW_BUILD")
    if not os.path.exists(pbp) or read(pbp).strip() != a.preview_build:
        write(pbp, a.preview_build + "\n")
        c4 = True
    # ensure a stale bypass file from older trees is gone
    stale = os.path.join(out, "shp-bypass.js")
    if os.path.exists(stale):
        os.remove(stale)
        c4 = True

    # ---- assertions ----
    cfg2 = read(os.path.join(out, "config.xml"))
    wjs2 = read(os.path.join(out, "widget.js"))
    sp = read(os.path.join(out, "sp-sync.js"))
    checks = [
        ('version="%s"' % version in cfg2, "config.xml version = upstream %s" % version),
        ("http://samsung.com/tv/metadata/use.preview" in cfg2, "use.preview metadata"),
        ("endpoint_URL=" + a.endpoint in cfg2, "use.preview endpoint"),
        ("http://samsung.com/appcontrol/operation/eden_resume" in cfg2, "eden_resume app-control"),
        ('id="TTIconT029.IconTest"' in cfg2 and 'required_version="2.4"' in cfg2, "app id / required_version"),
        (not re.search(r"privilege[^>]*preview", cfg2, re.I), "no preview privilege"),
        ('<script src="shp-deeplink.js"></script><script src="logger.js"></script>' in read(os.path.join(out, "index.html")), "index.html script order"),
        ("__shpApplyVideo" in wjs2 and "__shpApplyHome" in wjs2, "widget.js shp block"),
        ("shpHashBootScript()" in wjs2, "widget.js hash boot script"),
        ("script('sp-sync.js')" in wjs2, "sp-sync.js injected"),
        ("shp-bypass" not in wjs2 and "script('shp-bypass.js')" not in wjs2, "no bypass script injected"),
        ("window.__SP_SYNC_ENDPOINT=\"" + a.sync_endpoint + "\"" in wjs2, "sync endpoint global"),
        ("window.__SP_SYNC_TOKEN=\"" + sync_token + "\"" in wjs2, "sync token embedded"),
        ("window.__ttAppVer=\"" + version + "\"" in wjs2, "app version global"),
        ("window.__ttPreviewBuild=\"" + a.preview_build + "\"" in wjs2, "preview build global"),
        ("var SHP_PREVIEW_BUILD = '%s'" % a.preview_build in wjs2, "preview build constant"),
        (os.path.exists(os.path.join(out, "shp-deeplink.js")), "shp-deeplink.js present"),
        (os.path.exists(os.path.join(out, "sp-sync.js")) and "X-Sync-Token" in sp, "sp-sync.js present"),
        (not os.path.exists(os.path.join(out, "shp-bypass.js")), "no shp-bypass.js"),
        (read(os.path.join(out, "PREVIEW_BUILD")).strip() == a.preview_build, "PREVIEW_BUILD written"),
    ]
    bad = [name for okk, name in checks if not okk]
    for okk, name in checks:
        print("  %s  %s" % ("PASS" if okk else "FAIL", name))
    if bad:
        die("assertions failed: " + ", ".join(bad))
    # forbidden strings in our files only
    for rel in ("config.xml", "index.html", "widget.js", "sp-sync.js", "shp-deeplink.js"):
        body = read(os.path.join(out, rel))
        for bad_s in FORBIDDEN:
            if bad_s in body:
                die("forbidden string %r in %s" % (bad_s, rel))
    print("PATCH OK  upstream=%s  preview=%s  changed(config=%s index=%s widget=%s extras=%s)  out=%s"
          % (version, a.preview_build, c1, c2, c3, c4, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
