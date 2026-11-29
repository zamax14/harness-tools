# SSRF (server-side request forgery)

SSRF happens when the server fetches a URL that an attacker influences. The server then reaches places the attacker cannot: cloud metadata (`169.254.169.254` gives IAM credentials), internal admin panels, `localhost` services (Redis, Elasticsearch, the Docker socket over TCP), and other VPC hosts. In OWASP Top 10:2025, SSRF (CWE-918) is mapped under **A01 Broken Access Control**.

Where it hides: webhook URLs, "import from URL", link previews/unfurling, image/avatar fetchers, PDF/HTML renderers (headless Chrome, wkhtmltopdf), XML external entities, OAuth/OIDC discovery URLs from user config, RAG "add a website" ingestion, and LLM agents with a `fetch_url` tool.

## Decision table

| Situation | Control |
|---|---|
| Fixed set of partner APIs | Hard-coded host allowlist, with no user-controlled host at all |
| User picks among known integrations | User sends an id. The server maps it to a URL |
| Arbitrary public URLs (previews, RAG ingestion, webhooks) | Full guard (below) + an egress proxy / isolated network with no route to internal ranges |
| Headless browser rendering user HTML | Run it in a sandboxed container with egress filtering. App-level checks are not enough because the page can make its own requests |

## Why naive checks fail

```python
# BAD: string checks on the URL
if "localhost" in url or "127.0.0.1" in url or "169.254" in url:
    raise ValueError
httpx.get(url)
```

All of these bypass it:
- `http://2130706433/`, `http://0x7f.1/`, `http://017700000001/` (decimal/hex/octal forms of 127.0.0.1)
- `http://[::1]/`, `http://[::ffff:127.0.0.1]/` (IPv6 / IPv4-mapped)
- `http://attacker.com` that resolves to `10.0.0.5` (DNS points inside)
- DNS rebinding: the first resolution returns a public IP for your check, and the second returns `127.0.0.1` for the actual connection
- `http://public.example/redirect?to=http://169.254.169.254/` (redirect after the check)
- `http://user@169.254.169.254`, `http://169.254.169.254#@good.com` (parser differentials)

## Correct guard: validate scheme, resolve, check every IP, pin the connection, re-check redirects

```python
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

ALLOWED_SCHEMES = {"https"}           # add "http" only if you must
ALLOWED_PORTS = {443}                 # {80, 443} with http

def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast   # is_global excludes private, loopback, link-local, reserved, CGNAT

def resolve_public(url: str) -> tuple[str, str]:
    """Return (hostname, a vetted IP) or raise ValueError."""
    parts = urlsplit(url)
    if parts.scheme not in ALLOWED_SCHEMES or not parts.hostname:
        raise ValueError("scheme not allowed")
    if parts.username or parts.password:
        raise ValueError("credentials in URL not allowed")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise ValueError("port not allowed")
    infos = socket.getaddrinfo(parts.hostname, port, proto=socket.IPPROTO_TCP)
    ips = {ipaddress.ip_address(info[4][0]) for info in infos}
    if not ips or not all(_is_public(ip) for ip in ips):
        raise ValueError("destination not public")
    return parts.hostname, str(next(iter(ips)))
```

Then connect only to the vetted IP, so DNS cannot change between check and use. Handle redirects manually and re-check each hop:

```python
MAX_REDIRECTS = 3
MAX_BYTES = 5 * 1024 * 1024

def safe_fetch(url: str) -> bytes:
    for _ in range(MAX_REDIRECTS + 1):
        host, ip = resolve_public(url)
        parts = urlsplit(url)
        pinned = parts._replace(netloc=f"[{ip}]" if ":" in ip else ip).geturl()
        with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(10.0, connect=3.0),
                          trust_env=False) as client:      # ignore HTTP(S)_PROXY env surprises
            with client.stream("GET", pinned, headers={"Host": host},
                               extensions={"sni_hostname": host}) as r:   # TLS SNI + cert check against the real host
                if r.is_redirect:
                    url = str(httpx.URL(url).join(r.headers["location"]))
                    continue
                r.raise_for_status()
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ValueError("response too large")
                return bytes(body)
    raise ValueError("too many redirects")
```

Notes:
- `ipaddress.is_global` is the most complete stdlib check. It excludes RFC 1918, loopback, link-local (`169.254/16`, which includes metadata), CGNAT `100.64/10`, `0.0.0.0/8`, ULA `fc00::/7`, and documentation ranges. Python 3.13 corrected several IPv4/IPv6 special-purpose ranges, so run a current Python.
- Pinning plus the `sni_hostname` extension keeps TLS verification against the real hostname. If your client cannot pin, the fallback is a custom transport/resolver, or an egress proxy that enforces the policy (Smokescreen-style).
- Always set timeouts and a size cap. Slow or huge responses are a DoS vector.
- Do not return the raw upstream response (or detailed connection errors) to the user. "Connection refused" vs "timeout" lets attackers port-scan your network.
- Block non-HTTP schemes: `file://`, `gopher://`, `ftp://`, `dict://`. Some libraries (urllib, curl wrappers) support them.

## Network-layer defense (do this too)

- **AWS**: enforce IMDSv2 (`HttpTokens=required`, hop limit 1), which blocks simple GET-based metadata theft. GCP requires the `Metadata-Flavor: Google` header. Azure requires `Metadata: true`. Apps should never forward user-controlled headers.
- Run fetchers in a separate service or container whose security group or network policy denies RFC 1918 and metadata egress.
- Kubernetes: a NetworkPolicy that denies egress to the cluster CIDR and `169.254.169.254` for pods that fetch user URLs.

## TypeScript (Node) version

```ts
import { lookup } from "node:dns/promises";
import ipaddr from "ipaddr.js";

export async function assertPublicUrl(raw: string): Promise<URL> {
  const url = new URL(raw);
  if (url.protocol !== "https:") throw new Error("scheme not allowed");
  if (url.username || url.password) throw new Error("credentials not allowed");
  const addrs = await lookup(url.hostname, { all: true });
  for (const { address } of addrs) {
    let ip = ipaddr.parse(address);
    if (ip.kind() === "ipv6" && (ip as ipaddr.IPv6).isIPv4MappedAddress()) {
      ip = (ip as ipaddr.IPv6).toIPv4Address();
    }
    if (ip.range() !== "unicast") throw new Error("destination not public");
  }
  return url;
}
// Then fetch with redirect: "manual" and re-run assertPublicUrl on each Location.
// For DNS pinning use an undici Agent with a custom `connect.lookup` that returns the vetted address.
```

Next.js Image Optimization: set `images.remotePatterns` to exact hosts. Never use a wildcard `**` host, because the optimizer then becomes an open SSRF proxy.

## LLM agents and RAG

A `fetch_url` / browser tool is SSRF by design. Route it through the same `safe_fetch`, or through a separate egress-restricted service. Indirect prompt injection in fetched pages can tell the agent to fetch `http://169.254.169.254/...` and exfiltrate the response. See `llm-security.md`.

## Tests

```python
import pytest

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "https://127.0.0.1/", "https://[::1]/", "https://169.254.169.254/latest/meta-data/",
    "https://10.0.0.1/", "https://[::ffff:10.0.0.1]/", "https://2130706433/", "file:///etc/passwd",
    "https://user:pw@example.com/", "https://example.com:8080/",
])
def test_resolve_public_rejects(url):
    with pytest.raises(ValueError):
        resolve_public(url)

def test_rejects_hostname_resolving_private(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))])
    with pytest.raises(ValueError):
        resolve_public("https://evil.example/")
```

## Checklist

- [ ] Every server-side fetch of a user-influenced URL goes through one guarded function.
- [ ] Allowlist where possible. Otherwise scheme and port allowlist, resolve-and-check all IPs (with IPv4-mapped handled), and pin.
- [ ] Redirects are disabled or re-validated per hop. Timeouts and a max size are set.
- [ ] Metadata is hardened (IMDSv2), and egress is filtered at the network layer.
- [ ] Errors returned to users are generic.
- [ ] Parsers have XXE disabled (`defusedxml`).

## Sources

- https://top10.owasp.org/2025/A01_2025-Broken_Access_Control/
- https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html
- https://docs.python.org/3/library/ipaddress.html#ipaddress.IPv4Address.is_global
- https://www.python-httpx.org/advanced/extensions/
- https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configuring-instance-metadata-service.html
- https://nextjs.org/docs/app/api-reference/components/image#remotepatterns
- https://github.com/whitequark/ipaddr.js
