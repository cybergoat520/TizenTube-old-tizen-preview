#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""publish_release.py — create/update a GitHub Release and upload the preview wgt + sha256.

Uses GITHUB_TOKEN from env (the workflow's built-in token) and GITHUB_REPOSITORY.
Usage: python3 tools/publish_release.py --tag preview-v2.6.0-1 --title ... \
           --notes-file NOTES --files dist/x.wgt dist/x.wgt.sha256
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"


def req(method, url, token, data=None, headers=None, raw=False):
    h = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
         "User-Agent": "tizentube-preview-ci"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = data if raw else json.dumps(data).encode()
    r = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--notes", default="")
    ap.add_argument("--notes-file", default="")
    ap.add_argument("--files", nargs="*", default=[])
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--target", default=os.environ.get("GITHUB_SHA", ""))
    a = ap.parse_args()
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not tok or "/" not in a.repo:
        print("missing token or repository (%r)" % a.repo)
        return 2
    notes = a.notes
    if a.notes_file and os.path.exists(a.notes_file):
        notes = open(a.notes_file, encoding="utf-8").read()

    # find existing release by tag
    st, body = req("GET", "%s/repos/%s/releases/tags/%s" % (API, a.repo, a.tag), tok)
    rel = None
    if st == 200:
        rel = json.loads(body)
    elif st == 404:
        st, body = req("POST", "%s/repos/%s/releases" % (API, a.repo), tok, {
            "tag_name": a.tag, "name": a.title or a.tag, "body": notes,
            "draft": False, "prerelease": True, "target_commitish": a.target,
        })
        if st not in (200, 201):
            print("create release failed: %s %s" % (st, body[:300]))
            return 1
        rel = json.loads(body)
    else:
        print("release lookup failed: %s %s" % (st, body[:200]))
        return 1

    existing = {x["name"]: x["id"] for x in rel.get("assets", [])}
    for f in a.files:
        name = os.path.basename(f)
        blob = open(f, "rb").read()
        ctype = "application/octet-stream"
        if name.endswith(".sha256") or name.endswith(".txt"):
            ctype = "text/plain"
        url = "https://uploads.github.com/repos/%s/releases/%s/assets" % (a.repo, rel["id"])
        if name in existing:
            st, body = req("DELETE", "%s/repos/%s/releases/assets/%s" % (API, a.repo, existing[name]), tok)
            print("delete old asset %s -> %s" % (name, st))
        st, body = req("POST", url + "?name=" + name, tok, data=blob,
                       headers={"Content-Type": ctype}, raw=True)
        if st not in (200, 201):
            print("upload %s failed: %s %s" % (name, st, body[:300]))
            return 1
        print("uploaded %s (%d bytes) -> %s" % (name, len(blob), json.loads(body).get("browser_download_url")))
    print("RELEASE_URL=%s" % rel.get("html_url"))
    print("RELEASE_TAG=%s" % a.tag)
    return 0


if __name__ == "__main__":
    sys.exit(main())
