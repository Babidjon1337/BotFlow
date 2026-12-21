"""Small, in-memory subset of MAX's documented multipart attachment protocol.

The public API hands an expiring signed URL to an unrelated CDN trust boundary.
Never log it, pass bot credentials there, or follow redirects. Persist only the
returned token within the originating bot's asset record, never the URL/bytes.
See https://dev.max.ru/docs-api/use-cases/sending-messages/media
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import httpx

MAX_MEDIA_BYTES = 10 * 1024 * 1024  # Local BotFlow cap, not the MAX platform limit.
_MAX_REPLY_BYTES = 16 * 1024
_FORMATS = {
    "mp4": ("video", "video/mp4"),
    "mp3": ("audio", "audio/mpeg"),
    "pdf": ("file", "application/pdf"),
    "txt": ("file", "text/plain"),
}
_DESTINATIONS = {
    "video": ("omub.okcdn.ru", "/upload.do"),
    "audio": ("omu.okcdn.ru", "/upload.do"),
    "file": ("fu.oneme.ru", "/api/upload.do"),
}


def classify_media(filename: str, content_type: str | None) -> tuple[str, str]:
    """Metadata precheck. validate_media also checks the bytes before upload."""
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 200
        or not filename.isprintable() or any(ch in filename for ch in ('/', '\\', '"'))
        or "." not in filename):
        raise ValueError("Invalid media filename")
    spec = _FORMATS.get(filename.rsplit(".", 1)[-1].lower())
    if not spec:
        raise ValueError("Unsupported MAX media format")
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime == "audio/mp3":
        mime = "audio/mpeg"
    if mime not in ("", "application/octet-stream", spec[1]):
        raise ValueError("Media format and content type do not match")
    return spec


def _is_mp3(data: bytes) -> bool:
    # Parse MPEG Layer III frame lengths, not ID3 duration tags or bitrate
    # estimates. Handles VBR, MPEG-1/2/2.5, optional ID3v2/v1 metadata.
    pos, end = 0, len(data)
    if data.startswith(b"ID3"):
        if (end < 10 or data[3] not in (2, 3, 4)
            or any(byte & 0x80 for byte in data[6:10])):
            return False
        for byte in data[6:10]:
            pos = (pos << 7) + byte
        pos += 10 + (10 if data[3] == 4 and data[5] & 0x10 else 0)
    if end >= 128 and data[end - 128:end - 125] == b"TAG":
        end -= 128
    rates1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
    rates2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
    frames = samples = 0
    sample_rate = None
    while pos + 4 <= end:
        b0, b1, b2 = data[pos:pos + 3]
        version, layer = (b1 >> 3) & 3, (b1 >> 1) & 3
        br, freq = b2 >> 4, (b2 >> 2) & 3
        if b0 != 255 or b1 & 0xe0 != 0xe0 or version == 1 or layer != 1 or br in (0, 15) or freq == 3:
            return False
        freq_hz = (44100, 48000, 32000)[freq] >> {3: 0, 2: 1, 0: 2}[version]
        if sample_rate is not None and freq_hz != sample_rate:
            return False
        sample_rate = freq_hz
        kbps = (rates1 if version == 3 else rates2)[br]
        pos += ((144000 if version == 3 else 72000) * kbps // freq_hz) + ((b2 >> 1) & 1)
        samples += 1152 if version == 3 else 576
        frames += 1
        if pos > end or samples > sample_rate * 3600:
            return False
    return pos == end and frames > 0


def validate_media(kind: str, data: bytes, filename: str, content_type: str | None) -> str:
    actual, mime = classify_media(filename, content_type)
    if actual != kind or not isinstance(data, bytes) or not 0 < len(data) <= MAX_MEDIA_BYTES:
        raise ValueError("Invalid MAX media type or size")
    # Container/signature checks, not a decoder or malware scanner. The provider
    # makes the final determination after processing the uploaded media.
    if mime == "video/mp4":
        size = int.from_bytes(data[:4], "big")
        good = (16 <= size <= len(data) and data[4:8] == b"ftyp"
                and any(data[i:i+4] in (b"isom", b"iso2", b"iso4", b"iso5", b"iso6",
                        b"mp41", b"mp42", b"avc1", b"M4V ", b"dash")
                        for i in [8, *range(16, min(size, 512), 4)]))
    elif mime == "audio/mpeg":
        good = _is_mp3(data)
    elif mime == "application/pdf":
        good = data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = ""
        good = bool(text) and not any(ord(ch) < 32 and ch not in "\r\n\t" for ch in text)
    if not good:
        raise ValueError("Unsupported or invalid MAX media content")
    return mime


def valid_token(value: object) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 8192
            and value.isascii() and all(32 < ord(c) < 127 for c in value))


def checked_url(kind: str, value: object) -> str:
    if (not isinstance(value, str) or len(value) > 16384 or not value.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 or c in "\\#" for c in value)):
        raise ValueError("Invalid MAX upload URL")
    url = urlsplit(value)
    if (url.scheme != "https" or (url.netloc, url.path) != _DESTINATIONS[kind]
        or not url.query):
        raise ValueError("Unrecognized MAX upload destination")
    return value


async def _post_bytes(transport, url, data, filename, mime) -> bytes:
    # Do NOT use the originating API client: it may have a default Authorization
    # header, cookies, proxies, event hooks, logging of signed URLs or extra CAs.
    # This isolated HTTPX transport performs exactly one request and no redirects.
    request = httpx.Request("POST", url, files={"data": (filename, data, mime)},
                            headers={"Accept-Encoding": "identity"},
                            extensions={"timeout": dict.fromkeys(("connect", "read", "write", "pool"), 30.0)})
    response = await transport.handle_async_request(request)
    try:
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("MAX did not confirm the upload")
        if response.is_stream_consumed:
            if len(response.content) > _MAX_REPLY_BYTES:
                raise ValueError("MAX upload response too large")
            return response.content
        body = bytearray()
        async for part in response.aiter_raw():
            if len(part) > _MAX_REPLY_BYTES - len(body):
                raise ValueError("MAX upload response too large")
            body.extend(part)
        return bytes(body)
    finally:
        await response.aclose()


async def complete_upload(kind, ticket, data, filename, mime, *, transport=None) -> str:
    if not isinstance(ticket, dict):
        raise ValueError("Invalid MAX upload ticket")
    url = checked_url(kind, ticket.get("url"))
    token = ticket.get("token")
    if kind != "file" and not valid_token(token):
        raise ValueError("Missing MAX attachment token")
    if transport is None:
        async with httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0) as cdn:
            body = await _post_bytes(cdn, url, data, filename, mime)
    else:
        body = await _post_bytes(transport, url, data, filename, mime)
    if kind == "file":
        reply = json.loads(body)
        if not isinstance(reply, dict) or type(reply.get("fileId")) is not int or not valid_token(reply.get("token")):
            raise ValueError("Invalid MAX file confirmation")
        token = reply["token"]
    elif body.strip() != b"<retval>1</retval>":
        raise ValueError("Invalid MAX upload confirmation")
    return token


def attachments_for(media: list[tuple[str, str]], keyboard: bool) -> list[dict]:
    kinds = [kind for kind, token in media]
    if (len(media) + int(keyboard) > 12
        or any(kind not in ("audio", "file", "image", "video") or not valid_token(token)
               for kind, token in media)
        or ("file" in kinds and len(media) != 1)
        or ("audio" in kinds and (len(media) != 1 or keyboard))):
        raise ValueError("Unsupported MAX attachment combination")
    return [{"type": kind, "payload": {"token": token}} for kind, token in media]
