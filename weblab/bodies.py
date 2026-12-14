"""Decode HTTP response bodies so exported files open directly (gzip / deflate / br / zstd).

Order: mitmproxy's own decoder (Message.get_content, follows Content-Encoding), then a
manual per-coding fallback, then a magic-number sniff for bodies that are compressed
but carry no Content-Encoding header.
Never raises: on failure the original bytes are kept and the reason is reported."""
from __future__ import annotations

import gzip
import zlib

GZIP_MAGIC = b"\x1f\x8b"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _brotli():
    try:
        import brotli  # type: ignore
        return brotli.decompress
    except ImportError:
        try:
            import brotlicffi  # type: ignore
            return brotlicffi.decompress
        except ImportError:
            return None


def _zstd():
    try:
        import zstandard  # type: ignore
        return lambda b: zstandard.ZstdDecompressor().decompressobj().decompress(b)
    except ImportError:
        try:
            from compression import zstd  # Python 3.14+
            return zstd.decompress
        except ImportError:
            return None


def _deflate(b: bytes) -> bytes:
    try:
        return zlib.decompress(b)
    except zlib.error:
        return zlib.decompress(b, -zlib.MAX_WBITS)  # raw deflate (no zlib header)


def _one(data: bytes, coding: str) -> bytes:
    if coding in ("gzip", "x-gzip"):
        return gzip.decompress(data)
    if coding == "deflate":
        return _deflate(data)
    if coding == "br":
        f = _brotli()
        if f is None:
            raise LookupError("缺少 brotli 库（pip install brotli）")
        return f(data)
    if coding == "zstd":
        f = _zstd()
        if f is None:
            raise LookupError("缺少 zstd 库（pip install zstandard）")
        return f(data)
    if coding in ("identity", ""):
        return data
    raise LookupError(f"不认识的编码 {coding}")


def decode_body(msg) -> tuple[bytes, dict]:
    """Return (bytes, info). info = {encoding, decoded, raw_size[, decode_error]}."""
    try:
        raw = msg.raw_content or b""
    except Exception:
        raw = b""
    ce = (msg.headers.get("content-encoding", "") if getattr(msg, "headers", None) is not None else "").strip().lower()
    info = {"encoding": ce or "identity", "decoded": False, "raw_size": len(raw)}
    data = raw
    if raw and ce and ce != "identity":
        try:
            out = msg.get_content(strict=True)
            if isinstance(out, (bytes, bytearray)):
                data = bytes(out)
                info["decoded"] = True
        except Exception:
            pass
        if not info["decoded"]:  # manual, codings applied in order -> undo in reverse
            try:
                d = raw
                for c in reversed([x.strip() for x in ce.split(",") if x.strip()]):
                    d = _one(d, c)
                data, info["decoded"] = d, True
            except Exception as e:
                info["decode_error"] = f"{type(e).__name__}: {str(e)[:120]}"
                data = raw
    # compressed body without (or beyond) a Content-Encoding header; but a real .gz
    # download (Content-Type application/gzip etc.) is meant to stay compressed
    ctype = (msg.headers.get("content-type", "") if getattr(msg, "headers", None) is not None else "").lower()
    if any(k in ctype for k in ("gzip", "zstd", "x-tar", "octet-stream", "zip")):
        return data, info
    for _ in range(2):
        if data[:2] == GZIP_MAGIC:
            name, fn = "gzip", gzip.decompress
        elif data[:4] == ZSTD_MAGIC and _zstd():
            name, fn = "zstd", _zstd()
        else:
            break
        try:
            data = fn(data)
            info["encoding"] = (info["encoding"] + "+" if info["encoding"] != "identity" else "") + f"{name}(无头，按魔数识别)"
            info["decoded"] = True
        except Exception as e:
            info.setdefault("decode_error", f"{name} 魔数但解压失败：{type(e).__name__}")
            break
    return data, info
