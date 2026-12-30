#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""resolve_upstream.py — find the latest TizenTube-old-tizen release, download its
release asset zip and unpack the unsigned wgt inside it to a directory that
tools/patch_upstream.py --src can patch.

Outputs (also appended to $GITHUB_OUTPUT when set):
  version=<tag without leading v>
  tag=<tag>
  asset=<asset file name>

Usage:
  python3 tools/resolve_upstream.py --download build/upstream.zip --out-dir build/upstream
"""
import argparse
import io
import json
import os
import sys
import urllib.request
import zipfile

DEFAULT_REPO = "numbereleven-a/TizenTube-old-tizen"


def api(url, token):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "tizentube-preview-ci",
        **({"Authorization": "Bearer " + token} if token else {}),
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--download", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    a = ap.parse_args()

    rel = api("https://api.github.com/repos/%s/releases/latest" % a.repo, a.token)
    tag = str(rel.get("tag_name") or "").strip()
    if not tag:
        raise SystemExit("latest release has no tag_name")
    version = tag[1:] if tag.lower().startswith("v") else tag
    assets = rel.get("assets") or []
    pick = None
    for x in assets:
        if str(x.get("name", "")).lower().endswith(".zip"):
            pick = x
            break
    if not pick:
        raise SystemExit("no .zip asset in release %s (assets: %s)" % (tag, [x.get("name") for x in assets]))

    print("upstream latest release: tag=%s version=%s asset=%s size=%s"
          % (tag, version, pick["name"], pick.get("size")))
    req = urllib.request.Request(pick["browser_download_url"], headers={"User-Agent": "tizentube-preview-ci"})
    with urllib.request.urlopen(req, timeout=300) as r:
        blob = r.read()
    if len(blob) != int(pick.get("size") or len(blob)):
        print("note: downloaded bytes %d != api size %s" % (len(blob), pick.get("size")))

    os.makedirs(os.path.dirname(os.path.abspath(a.download)), exist_ok=True)
    with open(a.download, "wb") as f:
        f.write(blob)

    # extract outer zip -> find the wgt -> extract the wgt zip into out-dir
    out_dir = os.path.abspath(a.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    wgt_name = None
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        for n in names:
            if n.lower().endswith(".wgt"):
                wgt_name = n
                wgt_bytes = z.read(n)
                break
        if not wgt_name:
            # maybe the release zip is itself a widget directory
            z.extractall(out_dir)
    if wgt_name:
        with zipfile.ZipFile(io.BytesIO(wgt_bytes)) as wz:
            wz.extractall(out_dir)
        print("extracted wgt %s -> %s (%d entries)" % (wgt_name, out_dir, len(wz.namelist())))

    for f in ("config.xml", "index.html", "widget.js"):
        if not os.path.exists(os.path.join(out_dir, f)):
            raise SystemExit("upstream extract missing %s in %s" % (f, out_dir))
    print("upstream source ready: %s" % out_dir)

    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write("version=%s\ntag=%s\nasset=%s\n" % (version, tag, pick["name"]))
    print("version=%s" % version)
    print("tag=%s" % tag)
    print("asset=%s" % pick["name"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
