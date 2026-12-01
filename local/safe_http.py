"""HTTPS requests to a caller's fixed host, with no redirect or unbounded reads."""

import gzip
import io
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_https(request, host, timeout, *, private=False):
    url = urlsplit(request.full_url)
    if url.scheme != 'https' or url.netloc != host or url.fragment:
        raise ValueError('外部目的地不在允許範圍')
    handlers = [NoRedirect()]
    if private:
        handlers.append(ProxyHandler({}))
    return build_opener(*handlers).open(request, timeout=timeout)


def read_limited(stream, limit):
    content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError('資料大小超出上限')
    return content


def decompress_limited(content, limit):
    with gzip.GzipFile(fileobj=io.BytesIO(content)) as stream:
        return read_limited(stream, limit)
