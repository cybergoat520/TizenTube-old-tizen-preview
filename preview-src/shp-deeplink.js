/* shp-deeplink.js — Samsung Smart Hub Preview deep-link bridge for TizenTube-old-tizen v2.6.1.
 *
 * Pure ES5 (Tizen 2.4 WebKit 538.1). Read-only toward the YouTube TV page: it only
 * extracts a videoId from the Samsung app-control PAYLOAD and hands it to widget.js,
 * which sets the hash route on the embedded YouTube page.
 *
 * Card click -> eden_resume -> app (cold: getRequestedAppControl(), running: 'appcontrol').
 * PAYLOAD value is the tile's action_data JSON string, possibly wrapped as
 *   {"values":"<action_data>"} / {"value":...} / arrays / nested layers.
 *
 * Result of parsing:
 *   {ok:true,  videoId:"<11 chars>", title:"..."}  or
 *   {ok:false, reason:"...", present:true|false}
 * Missing / malformed / invalid videoId => the app simply stays on its home page.
 */
(function () {
    'use strict';

    var VID_RE = /^[A-Za-z0-9_-]{11}$/;
    var LOG = [];

    function log(msg) {
        LOG.push(String(msg));
        if (LOG.length > 60) { LOG.shift(); }
        try { console.log('[preview] ' + msg); } catch (e) {}
        try {
            if (window.__legacyLog && window.__legacyLog.record) {
                window.__legacyLog.record('preview', String(msg));
            }
        } catch (e) {}
    }

    function isArray(x) {
        return Object.prototype.toString.call(x) === '[object Array]';
    }

    function trim(s) {
        return String(s).replace(/^\s+|\s+$/g, '');
    }

    /* Recoise (irrespective of wrapper depth) into {ok, videoId, title} or {ok:false, reason}. */
    function parsePayload(x) {
        if (x === null || x === undefined) { return null; }
        if (typeof x === 'string') {
            var s = trim(x);
            if (!s) { return null; }
            if (s.charAt(0) === '{' || s.charAt(0) === '[' || s.charAt(0) === '"') {
                try { return parsePayload(JSON.parse(s)); } catch (e) { return null; }
            }
            if (VID_RE.test(s)) { return { ok: true, videoId: s, title: '' }; }
            return { ok: false, reason: 'PAYLOAD 无法解析' };
        }
        if (typeof x !== 'object') { return null; }
        if (isArray(x)) {
            for (var i = 0; i < x.length; i++) {
                var r = parsePayload(x[i]);
                if (r && r.ok) { return r; }
                if (r && r.reason === '非法 videoId') { return r; }
            }
            return null;
        }
        var wrappers = ['values', 'value', 'action_data', 'PAYLOAD', 'payload'];
        for (var k = 0; k < wrappers.length; k++) {
            var key = wrappers[k];
            if (x[key] !== null && x[key] !== undefined) {
                var inner = parsePayload(x[key]);
                if (inner && inner.ok) { return inner; }
                if (inner && inner.reason === '非法 videoId') { return inner; }
                if (typeof x[key] === 'string' && x[key].length) {
                    return { ok: false, reason: 'PAYLOAD 无法解析（' + key + '）' };
                }
            }
        }
        var raw = null;
        if (x.videoId !== null && x.videoId !== undefined) { raw = x.videoId; }
        else if (x.video_id !== null && x.video_id !== undefined) { raw = x.video_id; }
        if (raw !== null) {
            var vid = trim(raw);
            if (VID_RE.test(vid)) {
                return { ok: true, videoId: vid, title: x.title ? String(x.title) : '' };
            }
            return { ok: false, reason: '非法 videoId', videoId: vid.substr(0, 40) };
        }
        return { ok: false, reason: '缺少 videoId' };
    }

    /* Read PAYLOAD / ACTION_DATA / payload entries out of a RequestedAppControl-like object. */
    function readPayloadData(obj) {
        var data = [];
        if (obj) {
            if (obj.appControl && obj.appControl.data) { data = obj.appControl.data; }
            else if (obj.data) { data = obj.data; }
        }
        var present = false;
        var bad = null;
        for (var i = 0; i < data.length; i++) {
            var item = data[i] || {};
            var key = String(item.key || '');
            if (key === 'PAYLOAD' || key === 'ACTION_DATA' || key === 'payload') {
                present = true;
                var t = parsePayload(item.value);
                if (t && t.ok) { return t; }
                bad = t || { ok: false, reason: 'PAYLOAD 无法解析' };
            }
        }
        if (present) {
            bad = bad || { ok: false, reason: 'PAYLOAD 无法解析' };
            bad.present = true;
            return bad;
        }
        return { ok: false, present: false, reason: '无 PAYLOAD' };
    }

    function readRequested() {
        try {
            if (typeof tizen === 'undefined' || !tizen.application || !tizen.application.getCurrentApplication) {
                return { ok: false, present: false, reason: '无 tizen.application' };
            }
            var app = tizen.application.getCurrentApplication();
            if (!app || !app.getRequestedAppControl) {
                return { ok: false, present: false, reason: '无 getRequestedAppControl' };
            }
            var rac = app.getRequestedAppControl();
            if (!rac) { return { ok: false, present: false, reason: '无请求' }; }
            return readPayloadData(rac);
        } catch (e) {
            return { ok: false, present: false, reason: '读取失败: ' + (e && e.message ? e.message : e) };
        }
    }

    function eventPayload(ev) {
        try {
            if (!ev) { return null; }
            if (ev.requestedAppControl) { return readPayloadData(ev.requestedAppControl); }
            if (ev.appControl) { return readPayloadData({ appControl: ev.appControl }); }
        } catch (e) {}
        return null;
    }

    /* Hand a valid videoId to widget.js (hash route). widget.js sets __shpApplyVideo. */
    function applyVideo(id) {
        window.__ttShpPending = id;
        if (typeof window.__shpApplyVideo === 'function') {
            try { return window.__shpApplyVideo(id); } catch (e) { log('applyVideo error: ' + (e && e.message ? e.message : e)); }
        }
        return true; // pending stays for the next connect() (iframe head script consumes it)
    }

    function applyHome() {
        window.__ttShpPending = '';
        if (typeof window.__shpApplyHome === 'function') {
            try { window.__shpApplyHome(); return; } catch (e) {}
        }
    }

    function onAppControl(ev) {
        var t = readRequested();
        if (!t || t.present === false) {
            var t2 = eventPayload(ev);
            if (t2) { t = t2; }
        }
        if (!t || t.present === false) {
            log('appcontrol 事件无有效目标: ' + ((t && t.reason) || ''));
            applyHome();
            return;
        }
        if (!t.ok) {
            log('appcontrol 无效目标，回首页: ' + (t.reason || 'invalid'));
            applyHome();
            return;
        }
        log('appcontrol: videoId=' + t.videoId + (t.title ? ' title=' + t.title : ''));
        applyVideo(t.videoId);
    }

    /* Pending videoId for the iframe head script (consumed once). */
    window.__ttShpTakePending = function () {
        var v = window.__ttShpPending || '';
        window.__ttShpPending = '';
        return (typeof v === 'string' && VID_RE.test(v)) ? v : '';
    };

    var boot = readRequested();
    if (boot && boot.ok) {
        log('冷启动: videoId=' + boot.videoId + (boot.title ? ' title=' + boot.title : ''));
        window.__ttShpPending = boot.videoId;
    } else if (boot && boot.present) {
        log('冷启动无效深链，回首页: ' + (boot.reason || 'invalid'));
        window.__ttShpPending = '';
    }

    try { window.addEventListener('appcontrol', onAppControl); } catch (e) {}

    /* Test hooks (read-only inspection; not used by the player). */
    window.__ttPreview = {
        parse: parsePayload,
        readPayload: readPayloadData,
        read: readRequested,
        onAppControl: onAppControl,
        apply: applyVideo,
        validate: function (id) { return typeof id === 'string' && VID_RE.test(id); },
        pending: function () { return window.__ttShpPending || ''; },
        log: function () { return LOG.slice(); },
        state: boot || null
    };
}());
