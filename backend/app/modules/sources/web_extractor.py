"""SSRF-safe webpage content extractor and resilient RSS/Atom feed tester (stdlib + httpx)."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import os
import re
import socket
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_REDIRECTS = 3
MAX_CONTENT_CHARS = 12000

FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
    }
)

BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")

TAG_CANDIDATE_KEYWORDS = [
    "AI",
    "Agent",
    "大模型",
    "效率工具",
    "工作流",
    "开源",
    "LLM",
    "MCP",
    "RAG",
    "Prompt",
    "自动化",
    "Python",
    "公众号",
    "产品",
    "实战",
]

_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_UNESCAPED_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([a-zA-Z0-9._-]+)", re.IGNORECASE)
_XML_ENCODING_RE = re.compile(
    rb'<\?xml[^>]+encoding\s*=\s*["\']([a-zA-Z0-9._-]+)["\']',
    re.IGNORECASE,
)
_META_CHARSET_RE = re.compile(
    rb'<meta[^>]+charset\s*=\s*["\']?\s*([a-zA-Z0-9._-]+)',
    re.IGNORECASE,
)


def _allow_proxy_fake_ip() -> bool:
    default_val = "false" if (os.getenv("VERCEL") or "").strip() else "true"
    return os.getenv("SOURCES_ALLOW_PROXY_FAKE_IP", default_val).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_forbidden_ip(ip_obj.ipv4_mapped)
    return bool(
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _parse_ip_literal(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard IPv4/IPv6 as well as shorthand/decimal/hex/octal IPv4 literals."""
    cleaned = hostname.strip().strip("[]")
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(cleaned)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_outbound_url(url: str, *, resolve_dns: bool = False) -> tuple[bool, str]:
    """Validate URL scheme and block loopback/private/link-local/reserved hosts (SSRF guard)."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False, "URL 不能为空"

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"仅支持 http/https 协议，已拦截不安全协议：{scheme or '空'}"

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, "URL 缺少有效域名或主机名"

    if hostname in BLOCKED_HOSTNAMES or any(
        hostname.endswith(suffix) for suffix in BLOCKED_HOST_SUFFIXES
    ):
        return False, f"出于安全限制（SSRF 防护），禁止访问本地或内网域名：{hostname}"

    # Literal IPs (including 198.18.0.0/15, CGNAT, loopback, private, IPv4-mapped IPv6) are
    # ALWAYS checked against _is_forbidden_ip regardless of SOURCES_ALLOW_PROXY_FAKE_IP.
    ip_literal = _parse_ip_literal(hostname)
    if ip_literal is not None:
        if _is_forbidden_ip(ip_literal):
            return False, f"出于安全限制（SSRF 防护），禁止访问私网或回环地址：{hostname}"
        return True, ""

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError:
            # Let outbound HTTP client report network/DNS failure cleanly
            return True, ""

        allow_fake_ip = _allow_proxy_fake_ip()
        for info in addr_infos:
            ip_str = info[4][0]
            resolved_ip = _parse_ip_literal(ip_str)
            if resolved_ip is None:
                continue
            # Allow Clash/TUN Fake-IP (198.18.0.0/15) ONLY for DNS-resolved public domains
            # when explicitly enabled via SOURCES_ALLOW_PROXY_FAKE_IP (default true).
            if (
                allow_fake_ip
                and isinstance(resolved_ip, ipaddress.IPv4Address)
                and resolved_ip in FAKE_IP_NETWORK
            ):
                continue
            if _is_forbidden_ip(resolved_ip):
                return (
                    False,
                    f"目标域名 {hostname} 解析到受限内网地址（{ip_str}），已被 SSRF 防护拦截",
                )

    return True, ""


def _normalize_charset(charset: str) -> str:
    cleaned = (charset or "").strip().lower()
    if cleaned in ("gb2312", "gbk", "cp936", "x-gbk"):
        return "gb18030"
    if cleaned in ("utf8", "utf-8-sig"):
        return "utf-8"
    return cleaned


def decode_response_bytes(raw_bytes: bytes, content_type: str = "") -> str:
    """Decode HTTP response bytes using header charset, XML/HTML meta, UTF-8, then GB18030."""
    if not raw_bytes:
        return ""
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes.decode("utf-8-sig", errors="replace")

    candidates: list[str] = []

    header_match = _HEADER_CHARSET_RE.search(content_type or "")
    if header_match:
        candidates.append(_normalize_charset(header_match.group(1)))

    head_xml = raw_bytes[:512]
    xml_match = _XML_ENCODING_RE.search(head_xml)
    if xml_match:
        candidates.append(_normalize_charset(xml_match.group(1).decode("ascii", errors="ignore")))

    head_html = raw_bytes[:4096]
    meta_match = _META_CHARSET_RE.search(head_html)
    if meta_match:
        candidates.append(_normalize_charset(meta_match.group(1).decode("ascii", errors="ignore")))

    candidates.extend(["utf-8", "gb18030"])

    seen: set[str] = set()
    ordered: list[str] = []
    for enc in candidates:
        if enc and enc not in seen:
            seen.add(enc)
            ordered.append(enc)

    for enc in ordered:
        try:
            return raw_bytes.decode(enc, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue

    fallback_enc = ordered[0] if ordered else "utf-8"
    try:
        return raw_bytes.decode(fallback_enc, errors="replace")
    except LookupError:
        return raw_bytes.decode("utf-8", errors="replace")


def strip_html_tags(raw: str) -> str:
    """Remove HTML tags and normalize whitespace cleanly."""
    if not raw:
        return ""
    text = re.sub(
        r"<(script|style|noscript)[^>]*>.*?</\1>",
        " ",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    val = raw.strip()
    try:
        dt = parsedate_to_datetime(val)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        pass
    try:
        iso_val = val.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_val)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _child_text(element: ET.Element, names: tuple[str, ...]) -> str:
    for child in element:
        if _local_name(child.tag) in names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def parse_xml_resilient(xml_text: str) -> ET.Element:
    """Parse XML resiliently: strip BOM, leading noise, illegal control chars & stray '&'."""
    cleaned = (xml_text or "").lstrip("\ufeff")
    first_lt = cleaned.find("<")
    if first_lt > 0:
        cleaned = cleaned[first_lt:]
    sanitized = _XML_ILLEGAL_CTRL_RE.sub("", cleaned).strip()
    if not sanitized:
        raise ET.ParseError("Empty XML content")

    try:
        return ET.fromstring(sanitized)
    except ET.ParseError:
        repaired = _UNESCAPED_AMP_RE.sub("&amp;", sanitized)
        return ET.fromstring(repaired)


def parse_feed_document(xml_text: str) -> dict[str, Any]:
    """Parse RSS 2.0 or Atom XML document and return metadata + entries."""
    root = parse_xml_resilient(xml_text)
    root_name = _local_name(root.tag)
    items: list[dict[str, Any]] = []
    feed_title = ""
    feed_format = "unknown"

    if root_name == "feed":
        feed_format = "atom"
        feed_title = strip_html_tags(_child_text(root, ("title",)))
        for entry in root:
            if _local_name(entry.tag) != "entry":
                continue
            title = strip_html_tags(_child_text(entry, ("title",)))
            if not title:
                continue
            link = ""
            for child in entry:
                if _local_name(child.tag) == "link":
                    href = (child.attrib.get("href") or "").strip()
                    rel = (child.attrib.get("rel") or "alternate").lower()
                    if href and (not link or rel == "alternate"):
                        link = href
                    elif not link and child.text:
                        link = child.text.strip()
            raw_summary = _child_text(entry, ("summary",))
            raw_content = _child_text(entry, ("content",))
            summary = strip_html_tags(raw_summary or raw_content)[:300]
            content = strip_html_tags(raw_content or raw_summary) or title
            pub_raw = _child_text(entry, ("published", "updated"))
            categories = [
                (child.attrib.get("term") or (child.text or "")).strip()
                for child in entry
                if _local_name(child.tag) == "category"
            ]
            items.append(
                {
                    "title": title,
                    "url": link,
                    "summary": summary or content[:200],
                    "content": content,
                    "published_at": _parse_datetime(pub_raw),
                    "tags": [c for c in categories if c],
                }
            )
    else:
        channel = None
        for child in root:
            if _local_name(child.tag) == "channel":
                channel = child
                break
        if root_name in ("rss", "rdf") or channel is not None:
            feed_format = "rss"
        container = channel if channel is not None else root
        feed_title = strip_html_tags(_child_text(container, ("title",)))

        for item in container:
            if _local_name(item.tag) != "item":
                continue
            title = strip_html_tags(_child_text(item, ("title",)))
            if not title:
                continue
            link = _child_text(item, ("link", "guid"))
            raw_desc = _child_text(item, ("description", "summary"))
            raw_encoded = _child_text(item, ("encoded", "content"))
            summary = strip_html_tags(raw_desc or raw_encoded)[:300]
            content = strip_html_tags(raw_encoded or raw_desc) or title
            pub_raw = _child_text(item, ("pubdate", "date", "published", "updated"))
            categories = [
                (child.text or "").strip()
                for child in item
                if _local_name(child.tag) == "category"
            ]
            items.append(
                {
                    "title": title,
                    "url": link,
                    "summary": summary or content[:200],
                    "content": content,
                    "published_at": _parse_datetime(pub_raw),
                    "tags": [c for c in categories if c],
                }
            )

    return {
        "feed_title": feed_title,
        "feed_format": feed_format,
        "items": items[:20],
    }


async def _safe_http_get(
    url: str,
    *,
    accept: str,
    user_agent: str = BROWSER_USER_AGENT,
    etag: str | None = None,
    last_modified: str | None = None,
    shared_client: httpx.AsyncClient | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    """Perform SSRF-guarded HTTP GET with proxy support, ETag/304, bounded redirects & streaming.

    Returns `(final_url, content_type, body_text, response_meta)`.
    """
    current_url = url.strip()
    timeout = httpx.Timeout(connect=5.0, read=12.0, write=5.0, pool=5.0)
    base_headers = {
        "User-Agent": user_agent,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    }

    connection = nullcontext(shared_client) if shared_client is not None else httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        trust_env=True,
    )
    async with connection as client:
        for hop in range(MAX_REDIRECTS + 1):
            ok_url, reason = await asyncio.to_thread(
                validate_outbound_url, current_url, resolve_dns=True
            )
            if not ok_url:
                raise ValueError(reason)

            headers = dict(base_headers)
            if hop == 0:
                if etag:
                    headers["If-None-Match"] = etag
                if last_modified:
                    headers["If-Modified-Since"] = last_modified

            async with client.stream("GET", current_url, headers=headers) as response:
                if response.status_code == 304:
                    return (
                        current_url,
                        "",
                        "",
                        {
                            "etag": response.headers.get("etag") or etag,
                            "last_modified": response.headers.get("last-modified") or last_modified,
                            "not_modified": True,
                            "status_code": 304,
                        },
                    )

                if response.is_redirect and "location" in response.headers:
                    next_url = urljoin(current_url, response.headers["location"].strip())
                    current_url = next_url
                    continue

                response.raise_for_status()
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = MAX_RESPONSE_BYTES - len(chunks)
                    if remaining <= 0:
                        break
                    chunks.extend(chunk[:remaining])
                    if len(chunks) >= MAX_RESPONSE_BYTES:
                        break

                content_type = response.headers.get("content-type", "")
                text = decode_response_bytes(bytes(chunks), content_type)
                response_meta = {
                    "etag": response.headers.get("etag"),
                    "last_modified": response.headers.get("last-modified"),
                    "not_modified": False,
                    "status_code": int(response.status_code),
                }
                return current_url, content_type, text, response_meta

    raise ValueError("重定向次数过多，已中止请求")


class _ReadableHTMLParser(HTMLParser):
    """Stdlib HTMLParser extracting metadata, #js_content (WeChat), and article/main blocks."""

    _SKIP_TAGS = frozenset(
        {"script", "style", "noscript", "nav", "footer", "aside", "svg", "iframe", "form"}
    )
    _PRIMARY_CONTAINERS = frozenset({"article", "main"})
    _BLOCK_TAGS = frozenset(
        {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "section", "div"}
    )
    _VOID_TAGS = frozenset(
        {
            "meta",
            "link",
            "br",
            "hr",
            "img",
            "input",
            "source",
            "area",
            "base",
            "col",
            "embed",
            "wbr",
            "track",
            "param",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_chunks: list[str] = []
        self.h1_chunks: list[str] = []
        self.wechat_title_chunks: list[str] = []
        self.wechat_blocks: list[str] = []
        self.primary_blocks: list[str] = []
        self.body_blocks: list[str] = []

        self._skip_depth = 0
        self._primary_depth = 0
        self._wechat_content_depth = 0
        self._wechat_title_depth = 0
        self._in_title = False
        self._in_h1 = False
        self._current_block_chunks: list[str] = []
        self._current_block_in_primary = False
        self._current_block_in_wechat = False

    def _flush_block(self) -> None:
        if not self._current_block_chunks:
            return
        text = re.sub(r"\s+", " ", "".join(self._current_block_chunks)).strip()
        self._current_block_chunks.clear()
        if len(text) < 4:
            return
        if self._current_block_in_wechat:
            self.wechat_blocks.append(text)
        if self._current_block_in_primary:
            self.primary_blocks.append(text)
        self.body_blocks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}

        if lower == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "")
            if key and content and key not in self.meta:
                self.meta[key] = content
            return

        if lower in self._VOID_TAGS:
            if lower == "br" and self._skip_depth == 0:
                self._current_block_chunks.append(" ")
            return

        if lower in self._SKIP_TAGS:
            self._flush_block()
            self._skip_depth += 1
            return

        if self._skip_depth > 0:
            return

        elem_id = attr_map.get("id", "").lower()
        if elem_id == "js_content":
            self._flush_block()
            self._wechat_content_depth = 1
        elif self._wechat_content_depth > 0:
            self._wechat_content_depth += 1

        if elem_id == "activity-name":
            self._wechat_title_depth = 1
        elif self._wechat_title_depth > 0:
            self._wechat_title_depth += 1

        if lower == "title":
            self._in_title = True
            return

        if lower in self._PRIMARY_CONTAINERS:
            self._flush_block()
            self._primary_depth += 1

        if lower == "h1":
            self._in_h1 = True

        if lower in self._BLOCK_TAGS:
            self._flush_block()
            self._current_block_in_primary = self._primary_depth > 0
            self._current_block_in_wechat = self._wechat_content_depth > 0

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._VOID_TAGS:
            return

        if lower in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return

        if self._skip_depth > 0:
            return

        if lower == "title":
            self._in_title = False
            return

        if lower == "h1":
            self._in_h1 = False

        if lower in self._BLOCK_TAGS:
            self._flush_block()

        if lower in self._PRIMARY_CONTAINERS and self._primary_depth > 0:
            self._flush_block()
            self._primary_depth -= 1

        if self._wechat_content_depth > 0:
            if self._wechat_content_depth == 1:
                self._flush_block()
            self._wechat_content_depth -= 1

        if self._wechat_title_depth > 0:
            self._wechat_title_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        if self._in_title:
            self.title_chunks.append(data)
            return
        if self._wechat_title_depth > 0:
            self.wechat_title_chunks.append(data)
        if self._in_h1:
            self.h1_chunks.append(data)
        if not self._current_block_chunks:
            self._current_block_in_primary = self._primary_depth > 0
            self._current_block_in_wechat = self._wechat_content_depth > 0
        self._current_block_chunks.append(data)

    def finalize(self) -> None:
        self._flush_block()


def _extract_wechat_js_var(html_text: str, var_name: str) -> str:
    """Extract inline JS string variables from WeChat mp.weixin.qq.com pages."""
    patterns = (
        rf"\bvar\s+{var_name}\s*=\s*(?:htmlDecode\()?\s*'((?:\\'|[^'])*)'",
        rf'\bvar\s+{var_name}\s*=\s*(?:htmlDecode\()?\s*"((?:\\"|[^"])*)"',
    )
    for pat in patterns:
        match = re.search(pat, html_text)
        if match:
            val = match.group(1)
            val = (
                val.replace(r"\x26amp;", "&")
                .replace(r"\x26lt;", "<")
                .replace(r"\x26gt;", ">")
                .replace(r"\x26quot;", '"')
                .replace(r"\x26#39;", "'")
                .replace(r"\'", "'")
                .replace(r"\"", '"')
            )
            cleaned = html.unescape(re.sub(r"\s+", " ", val)).strip()
            if cleaned:
                return cleaned
    return ""


def _dedupe_blocks(blocks: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for block in blocks:
        key = block.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def _suggest_tags(title: str, summary: str, content: str, meta_keywords: str) -> list[str]:
    candidates = list(dict.fromkeys([*settings.DEFAULT_IP_KEYWORDS, *TAG_CANDIDATE_KEYWORDS]))
    haystack = f"{title} {summary} {content[:1500]}".lower()
    tags: list[str] = []

    for kw in candidates:
        token = kw.strip()
        if token and token.lower() in haystack and token not in tags:
            tags.append(token)
        if len(tags) >= 5:
            return tags

    if meta_keywords:
        for raw_kw in re.split(r"[,，;；|]", meta_keywords):
            cleaned = raw_kw.strip()
            if 1 < len(cleaned) <= 20 and cleaned not in tags:
                tags.append(cleaned)
            if len(tags) >= 5:
                break

    return tags


def parse_webpage_html(html_text: str, url: str) -> dict[str, Any]:
    """Parse HTML text into structured article metadata and readable paragraphs."""
    raw_html = html_text or ""
    parser = _ReadableHTMLParser()
    parser.feed(raw_html)
    parser.close()
    parser.finalize()

    parsed_url = urlparse(url)
    domain = (parsed_url.netloc or "").lower().removeprefix("www.")

    is_wechat = (
        "mp.weixin.qq.com" in (url or "").lower()
        or 'id="js_content"' in raw_html
        or "id='js_content'" in raw_html
    )

    wechat_title = ""
    wechat_nickname = ""
    wechat_desc = ""
    if is_wechat:
        wechat_title = (
            _extract_wechat_js_var(raw_html, "msg_title")
            or re.sub(r"\s+", " ", "".join(parser.wechat_title_chunks)).strip()
        )
        wechat_nickname = _extract_wechat_js_var(raw_html, "nickname")
        wechat_desc = _extract_wechat_js_var(raw_html, "msg_desc")

    raw_title = (
        (wechat_title if is_wechat else "")
        or parser.meta.get("og:title")
        or parser.meta.get("twitter:title")
        or re.sub(r"\s+", " ", "".join(parser.title_chunks)).strip()
        or re.sub(r"\s+", " ", "".join(parser.h1_chunks)).strip()
    )
    title = html.unescape(raw_title).strip()[:300]

    raw_desc = (
        (wechat_desc if is_wechat else "")
        or parser.meta.get("og:description")
        or parser.meta.get("description")
        or parser.meta.get("twitter:description")
        or ""
    )
    meta_summary = html.unescape(re.sub(r"\s+", " ", raw_desc).strip())

    wechat_blocks = _dedupe_blocks(parser.wechat_blocks)
    primary_blocks = _dedupe_blocks(parser.primary_blocks)
    body_blocks = _dedupe_blocks(parser.body_blocks)

    if is_wechat and wechat_blocks:
        chosen_blocks = wechat_blocks
    else:
        primary_len = sum(len(b) for b in primary_blocks)
        chosen_blocks = primary_blocks if primary_len >= 40 else (body_blocks or primary_blocks)

    content = "\n\n".join(chosen_blocks).strip()[:MAX_CONTENT_CHARS]
    if not content and meta_summary:
        content = meta_summary

    summary = (meta_summary or content[:220]).strip()[:300]
    source_name = (
        (wechat_nickname if is_wechat else "")
        or html.unescape(parser.meta.get("og:site_name", "")).strip()
        or ("微信公众号" if is_wechat else "")
        or domain
        or "网页采集"
    )[:200]
    suggested_tags = _suggest_tags(title, summary, content, parser.meta.get("keywords", ""))

    if not title and not content:
        return {
            "success": False,
            "url": url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": source_name,
            "suggested_tags": suggested_tags,
            "error": "未能从该网页提取到有效标题或正文，可能为动态渲染或反爬页面，请直接粘贴正文。",
        }

    return {
        "success": True,
        "url": url,
        "title": title or (content[:40].strip() if content else source_name),
        "summary": summary,
        "content": content,
        "source_name": source_name,
        "suggested_tags": suggested_tags,
        "error": None,
    }


async def extract_webpage(url: str) -> dict[str, Any]:
    """Fetch a webpage with SSRF validation and extract readable content safely."""
    cleaned_url = (url or "").strip()
    ok_url, reason = validate_outbound_url(cleaned_url, resolve_dns=False)
    if not ok_url:
        return {
            "success": False,
            "url": cleaned_url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": "",
            "suggested_tags": [],
            "error": reason,
        }

    try:
        final_url, content_type, body_text, _ = await _safe_http_get(
            cleaned_url,
            accept="text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
        )
    except ValueError as exc:
        return {
            "success": False,
            "url": cleaned_url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": "",
            "suggested_tags": [],
            "error": str(exc),
        }
    except httpx.HTTPStatusError as exc:
        return {
            "success": False,
            "url": cleaned_url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": "",
            "suggested_tags": [],
            "error": f"目标网页返回 HTTP {exc.response.status_code}，请改用手动粘贴正文。",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("Webpage extract failed for %s: %s", cleaned_url, exc)
        return {
            "success": False,
            "url": cleaned_url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": "",
            "suggested_tags": [],
            "error": "无法访问目标网页（网络超时或站点限制抓取），请直接粘贴正文录入。",
        }

    lower_ct = content_type.lower()
    if lower_ct and not any(t in lower_ct for t in ("html", "xml", "text/plain", "xhtml")):
        return {
            "success": False,
            "url": final_url,
            "title": "",
            "summary": "",
            "content": "",
            "source_name": "",
            "suggested_tags": [],
            "error": f"不支持解析非文本/HTML 响应类型：{content_type}",
        }

    if "text/plain" in lower_ct and "<html" not in body_text.lower()[:500]:
        lines = [line.strip() for line in body_text.splitlines() if line.strip()]
        title = lines[0][:120] if lines else urlparse(final_url).netloc
        content = "\n\n".join(lines)[:MAX_CONTENT_CHARS]
        domain = urlparse(final_url).netloc.lower().removeprefix("www.")
        return {
            "success": True,
            "url": final_url,
            "title": title,
            "summary": content[:220],
            "content": content,
            "source_name": domain or "网页采集",
            "suggested_tags": _suggest_tags(title, content[:220], content, ""),
            "error": None,
        }

    return parse_webpage_html(body_text, final_url)


async def test_rss_feed(url: str) -> dict[str, Any]:
    """Fetch and validate an RSS 2.0 / Atom feed without writing to DB."""
    cleaned_url = (url or "").strip()
    ok_url, reason = validate_outbound_url(cleaned_url, resolve_dns=False)
    if not ok_url:
        return {
            "reachable": False,
            "feed_title": "",
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": reason,
        }

    try:
        _, _, xml_text, _ = await _safe_http_get(
            cleaned_url,
            accept="application/rss+xml,application/atom+xml,application/xml,text/xml;q=0.9,*/*;q=0.5",
        )
        parsed = parse_feed_document(xml_text)
    except ValueError as exc:
        return {
            "reachable": False,
            "feed_title": "",
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": str(exc),
        }
    except ET.ParseError:
        return {
            "reachable": False,
            "feed_title": "",
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": "目标地址返回的不是有效的 RSS/Atom XML 格式，请检查订阅地址。",
        }
    except httpx.HTTPStatusError as exc:
        return {
            "reachable": False,
            "feed_title": "",
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": f"订阅地址返回 HTTP {exc.response.status_code}，无法读取内容。",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("RSS feed test failed for %s: %s", cleaned_url, exc)
        return {
            "reachable": False,
            "feed_title": "",
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": "无法连接到该订阅地址（网络不可达或连接超时）。",
        }

    items = parsed["items"]
    if parsed["feed_format"] == "unknown" and not items:
        return {
            "reachable": False,
            "feed_title": parsed["feed_title"],
            "feed_format": "unknown",
            "item_count": 0,
            "sample_items": [],
            "error": "未能识别为 RSS 2.0 或 Atom 订阅源格式。",
        }

    sample_items = [
        {
            "title": item["title"],
            "url": item["url"],
            "summary": item["summary"][:200],
            "published_at": item["published_at"].isoformat() if item["published_at"] else None,
        }
        for item in items[:3]
    ]
    return {
        "reachable": True,
        "feed_title": parsed["feed_title"],
        "feed_format": parsed["feed_format"],
        "item_count": len(items),
        "sample_items": sample_items,
        "error": None,
    }
