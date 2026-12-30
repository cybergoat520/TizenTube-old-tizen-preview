/* sp-sync.js — TizenTube-old-tizen v2.6.3 Smart Hub Preview feed sync (Option A).
 *
 * Runs inside the YouTube TV page (same context as userScript.js, injected by widget.js).
 * Collects the video ids visible on the home screen and POSTs them to the NAS preview
 * service  POST /sync  with the X-Sync-Token header. Pure ES5 (Tizen 2.4 WebKit 538.1).
 *
 * v2.6.3: collection is selector-agnostic (whole-document scan as the last fallback) and
 * the page always sends a small DIAGNOSTIC heartbeat (X-Sync-Diag: 1) when it cannot find
 * 12 tiles, so the NAS log can tell us what the TV page actually looks like. The diag
 * heartbeat never touches sync.json.
 *
 * Globals injected by widget.js before this script:
 *   window.__SP_SYNC_ENDPOINT  e.g. http://192.168.31.2:18091/sync
 *   window.__SP_SYNC_TOKEN     write-only token for /sync (no read access, no account data)
 *   window.__ttAppVer          e.g. "2.6.3"
 *   window.__SP_PLACEHOLDER    false in production
 */
(function () {
    'use strict';

    var ENDPOINT = window.__SP_SYNC_ENDPOINT || 'http://192.168.31.2:18091/sync';
    var TOKEN = window.__SP_SYNC_TOKEN || '';
    var APPVER = window.__ttAppVer || '2.6.0';
    var PREVIEW_BUILD = window.__ttPreviewBuild || 'preview.1';
    var MIN_ITEMS = 6;
    var MAX_ITEMS = 16;
    var VID_RE = /^[A-Za-z0-9_-]{11}$/;
    var POLL_MS = 3000;
    var DIAG_EVERY_MS = 20000;
    var RESEND_MS = 30 * 60 * 1000;

    var started = 0;
    var lastSig = '';
    var lastSentAt = 0;
    var lastDiagAt = 0;
    var sentCount = 0;
    var diagCount = 0;
    var lastError = '';

    function log(msg) {
        try { console.log('[sp-sync] ' + msg); } catch (e) {}
        try {
            if (parent && parent.__legacyLog && parent.__legacyLog.record) {
                parent.__legacyLog.record('preview.sync', String(msg));
            }
        } catch (e) {}
    }

    function clean(s) {
        return String(s === undefined || s === null ? '' : s).replace(/\s+/g, ' ').replace(/^\s+|\s+$/g, '');
    }

    function docHref() {
        try { return String(location.href || ''); } catch (e) { return ''; }
    }

    function bodyClass() {
        try { return String((document.body && document.body.className) || ''); } catch (e) { return ''; }
    }

    function idFromText(txt) {
        var m = /(?:[?&]v=|watch%3Fv%3D|\/vi\/)([A-Za-z0-9_-]{11})/.exec(txt);
        return m ? m[1] : '';
    }

    function titleNear(el) {
        var i, t;
        t = el.querySelector ? el.querySelector('ytlr-tile-metadata-renderer') : null;
        if (t) { t = clean(t.textContent || ''); if (t) { return t.substr(0, 110); } }
        var attrs = ['aria-label', 'title', 'data-title'];
        for (i = 0; i < attrs.length; i++) {
            t = el.getAttribute ? clean(el.getAttribute(attrs[i]) || '') : '';
            if (t) { return t.substr(0, 110); }
        }
        t = clean(el.textContent || '');
        if (t) { return t.substr(0, 110); }
        return '';
    }

    /* Ordered, de-duplicated ids with titles. Tries several selectors, then the whole HTML. */
    function collect() {
        var out = [];
        var seen = {};
        var i, j, el, vid, t;
        var groups = [
            'ytlr-tile-renderer',
            'ytlr-tile',
            'ytlr-grid-tile-renderer',
            'ytlr-video-with-context-renderer',
            '[data-video-id]'
        ];
        for (j = 0; j < groups.length && out.length < MIN_ITEMS; j++) {
            var nodes = [];
            try { nodes = document.querySelectorAll(groups[j]) || []; } catch (e) { nodes = []; }
            for (i = 0; i < nodes.length && out.length < MAX_ITEMS; i++) {
                el = nodes[i];
                vid = (el.getAttribute && el.getAttribute('data-video-id')) || '';
                if (!VID_RE.test(vid)) {
                    vid = '';
                    var h = el.getAttribute ? String(el.getAttribute('href') || '') : '';
                    if (h) { vid = idFromText(h); }
                }
                if (!VID_RE.test(vid)) { vid = idFromText(String(el.outerHTML || '')); }
                if (!VID_RE.test(vid) || seen[vid]) { continue; }
                seen[vid] = 1;
                t = titleNear(el);
                out.push({ id: vid, title: t || vid, subtitle: '我的 YouTube 推荐' });
            }
        }
        if (out.length < MIN_ITEMS) {
            var anchors = [];
            try { anchors = document.querySelectorAll('a[href*="watch"]') || []; } catch (e) { anchors = []; }
            for (i = 0; i < anchors.length && out.length < MAX_ITEMS; i++) {
                vid = idFromText(String(anchors[i].getAttribute('href') || ''));
                if (!VID_RE.test(vid) || seen[vid]) { continue; }
                seen[vid] = 1;
                t = clean(anchors[i].textContent || '');
                out.push({ id: vid, title: (t || vid).substr(0, 110), subtitle: '我的 YouTube 推荐' });
            }
        }
        if (out.length < MAX_ITEMS) {
            /* v2.6.4: also mine ids out of the page HTML / embedded JSON
               ("videoId":"...", "contentId":"...", /vi/<id>/, watch?v=<id>) */
            var html = '';
            try { html = String(document.documentElement ? document.documentElement.outerHTML : ''); } catch (e) {}
            var pats = [
                /\\?"videoId\\?"\s*:\s*\\?"([A-Za-z0-9_-]{11})/g,
                /\\?"contentId\\?"\s*:\s*\\?"([A-Za-z0-9_-]{11})/g,
                /\\?"video_id\\?"\s*:\s*\\?"([A-Za-z0-9_-]{11})/g,
                /(?:watch\?v=|\/vi\/)([A-Za-z0-9_-]{11})/g
            ];
            for (j = 0; j < pats.length && out.length < MAX_ITEMS; j++) {
                var re = pats[j];
                var m;
                re.lastIndex = 0;
                while ((m = re.exec(html)) && out.length < MAX_ITEMS) {
                    vid = m[1];
                    if (seen[vid]) { continue; }
                    seen[vid] = 1;
                    var around = html.slice(Math.max(0, m.index - 200), m.index + 400);
                    var am = /\\?"text\\?"\s*:\s*\\?"([^"\\]{3,120})\\?"/.exec(around) ||
                             /aria-label="([^"]{3,80})"|title="([^"]{3,80})"/.exec(around);
                    t = am ? clean(am[1] || am[2] || '') : '';
                    out.push({ id: vid, title: (t || vid).substr(0, 110), subtitle: '我的 YouTube 推荐' });
                }
            }
        }
        return out;
    }

    function countNodes(sel) {
        try { return (document.querySelectorAll(sel) || []).length; } catch (e) { return -1; }
    }

    function debugInfo(found) {
        var htmlLen = 0;
        try { htmlLen = String(document.documentElement ? document.documentElement.outerHTML : '').length; } catch (e) {}
        return {
            pb: PREVIEW_BUILD,
            found: (found === undefined ? -1 : found),
            cls: bodyClass().slice(0, 90),
            tiles: countNodes('ytlr-tile-renderer'),
            cards: countNodes('ytlr-tile'),
            anchors: countNodes('a[href*="watch"]'),
            ytlr: countNodes('ytlr-video-with-context-renderer'),
            html: htmlLen,
            href: docHref().slice(0, 120),
            title: String(document.title || '').slice(0, 60),
            ready: String(document.readyState || '')
        };
    }

    function postJson(body, diag, onDone) {
        try {
            var xhr = new XMLHttpRequest();
            xhr.open('POST', ENDPOINT, true);
            xhr.setRequestHeader('Content-Type', 'application/json');
            xhr.setRequestHeader('X-Sync-Token', TOKEN);
            xhr.setRequestHeader('X-Samsung-App-Version', APPVER);
            xhr.setRequestHeader('X-Preview-Build', PREVIEW_BUILD);
            if (diag) { xhr.setRequestHeader('X-Sync-Diag', '1'); }
            xhr.onreadystatechange = function () {
                if (xhr.readyState !== 4) { return; }
                try { onDone(xhr.status); } catch (e) {}
            };
            xhr.send(body);
            return true;
        } catch (e) {
            lastError = String(e && e.message ? e.message : e);
            log('post error: ' + lastError);
            return false;
        }
    }

    /* Real sync: only when >= MIN_ITEMS valid ids were found. */
    function send(force) {
        if (!TOKEN) { return false; }
        var items = collect();
        if (items.length < MIN_ITEMS) { return false; }
        var ids = [];
        var i;
        for (i = 0; i < items.length; i++) { ids.push(items[i].id); }
        var sig = ids.join(',');
        var now = (new Date()).getTime();
        if (!force && sig === lastSig && (now - lastSentAt) < RESEND_MS) { return false; }
        var body = JSON.stringify({
            placeholder: !!window.__SP_PLACEHOLDER,
            appver: APPVER,
            pb: PREVIEW_BUILD,
            items: items
        });
        var ok = postJson(body, false, function (status) {
            if (status >= 200 && status < 300) {
                sentCount++;
                lastError = '';
                log('posted items=' + items.length + ' status=' + status);
            } else {
                lastError = 'status=' + status;
                log('post failed items=' + items.length + ' ' + lastError);
            }
        });
        if (ok) { lastSig = sig; lastSentAt = now; }
        return ok;
    }

    /* Diagnostic heartbeat: what the page looks like when fewer than 12 tiles are found. */
    function sendDiag(force, found) {
        if (!TOKEN) { return false; }
        var now = (new Date()).getTime();
        if (!force && (now - lastDiagAt) < DIAG_EVERY_MS) { return false; }
        lastDiagAt = now;
        var body = JSON.stringify({ placeholder: !!window.__SP_PLACEHOLDER, appver: APPVER, pb: PREVIEW_BUILD, debug: debugInfo(found) });
        var ok = postJson(body, true, function (status) {
            if (status >= 200 && status < 300) { diagCount++; }
        });
        if (ok) { log('diag sent status pending'); }
        return ok;
    }

    function tick() {
        var items = collect();
        if (items.length >= MIN_ITEMS) {
            send(false);
            return;
        }
        sendDiag(false, items.length);
    }

    function start() {
        started = (new Date()).getTime();
        setTimeout(function () { tick(); }, 4000);
        setInterval(tick, POLL_MS);
    }

    if (document.readyState === 'complete' || document.readyState === 'interactive') {
        start();
    } else if (window.addEventListener) {
        window.addEventListener('DOMContentLoaded', start);
    }

    /* test hooks */
    window.__spSync = {
        collect: collect,
        send: send,
        sendDiag: sendDiag,
        debugInfo: debugInfo,
        bodyClass: bodyClass,
        state: function () { return { sentCount: sentCount, diagCount: diagCount, lastSig: lastSig, lastError: lastError }; }
    };
}());
