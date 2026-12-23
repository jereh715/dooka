"""
Audio Streamer miniapp backend.

Called by the page through:
    POST /runner/api/testa/search   {"query": "..."}
    POST /runner/api/testa/resolve  {"url": "...", "cookiefile": "..."}

`log(...)` is injected by runner.py, so messages show up in the debug console.
yt_dlp is imported lazily inside each function so a missing package returns
the runner's "requires_installation" response instead of crashing on load.
"""
import os
import time

AUDIO_FORMAT = "bestaudio[ext=m4a]/bestaudio/best"   # no ffmpeg on Android: never ask for merges
IOS_AUDIO_FORMAT = "bestaudio/best"

# YouTube clients to try in order. None = yt-dlp's default selection.
CLIENT_ATTEMPTS = [None, ["android_vr"], ["ios"], ["tv"]]

_LOGGED_VERSION = False


def _log_version_once(yt_dlp):
    global _LOGGED_VERSION
    if not _LOGGED_VERSION:
        ver = getattr(getattr(yt_dlp, "version", None), "__version__", "unknown")
        log(f"yt_dlp version: {ver}")
        _LOGGED_VERSION = True


def _resolve_cookiefile(payload):
    candidate = (
        (payload or {}).get("cookiefile")
        or os.environ.get("TESTA_COOKIES_FILE")
        or os.environ.get("YTDLP_COOKIES_FILE")
        or ""
    ).strip()
    if candidate and os.path.isfile(candidate):
        return candidate
    return None


def _fmt_duration(seconds):
    if not seconds:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def search(payload):
    import yt_dlp

    _log_version_once(yt_dlp)

    query = (payload.get("query") or "").strip()
    if not query:
        return {"error": "Empty search"}

    cookiefile = _resolve_cookiefile(payload)
    log(f"search: {query!r}")
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "socket_timeout": 15,
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile

    t0 = time.time()
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch8:{query}", download=False)

    results = []
    for e in (info or {}).get("entries", []) or []:
        if not e:
            continue
        vid = e.get("id")
        thumbs = e.get("thumbnails") or []
        results.append({
            "title": e.get("title") or "(untitled)",
            "channel": e.get("channel") or e.get("uploader") or "",
            "duration": _fmt_duration(e.get("duration")),
            "url": e.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else ""),
            "thumbnail": thumbs[-1]["url"] if thumbs else "",
        })
    log(f"search: {len(results)} results in {time.time() - t0:.1f}s")
    return {"results": results}


def resolve(payload):
    """Turn a page URL into a direct audio stream URL the <audio> tag can play."""
    import yt_dlp

    _log_version_once(yt_dlp)

    url = (payload.get("url") or "").strip()
    if not url:
        return {"error": "No URL"}

    cookiefile = _resolve_cookiefile(payload)
    last_error = None
    bot_gate_hits = 0

    for clients in CLIENT_ATTEMPTS:
        label = ",".join(clients) if clients else "default"
        fmt = IOS_AUDIO_FORMAT if clients == ["ios"] else AUDIO_FORMAT
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": fmt,
            "skip_download": True,
            "socket_timeout": 15,
        }
        if cookiefile:
            opts["cookiefile"] = cookiefile
        if clients:
            opts["extractor_args"] = {"youtube": {"player_client": clients}}

        t0 = time.time()
        try:
            log(f"resolve: {url} (client={label})")
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)

            stream = info.get("url")
            if not stream and info.get("requested_formats"):
                stream = info["requested_formats"][0].get("url")
            if not stream:
                raise RuntimeError("no direct stream URL in result")

            took = time.time() - t0
            log(f"resolve OK via {label} in {took:.1f}s "
                f"(ext={info.get('ext')}, abr={info.get('abr')})")
            return {
                "title": info.get("title"),
                "channel": info.get("channel") or info.get("uploader") or "",
                "duration": _fmt_duration(info.get("duration")),
                "thumbnail": info.get("thumbnail") or "",
                "stream_url": stream,
                "ext": info.get("ext"),
                "abr": info.get("abr"),
                "client": label,
                "resolve_seconds": round(took, 1),
            }
        except ModuleNotFoundError:
            raise   # let the runner offer to install the missing package
        except Exception as e:
            last_error = str(e)
            log(f"resolve failed via {label}: {last_error[:300]}")
            if "confirm you're not a bot" in last_error.lower():
                bot_gate_hits += 1
                if bot_gate_hits >= 2 and not cookiefile:
                    break

    return {"error": last_error or "Could not resolve this URL"}
