# What this module does
    # Finds the computer's current public IPv4 and IPv6 address (ipify API).
    # Looks up details for an address: ISP, ASN, network, location (ipapi.co).
    # Normalises the raw API answers into one predictable dictionary, so no other module needs to know which API provider was used.

# APIs used#
    # https://api.ipify.org?format=json   -> {"ip": "203.0.113.5"}      (IPv4 only)
    # https://api6.ipify.org?format=json  -> {"ip": "2001:db8::1"}      (IPv6 only)
    # https://ipapi.co/<ip>/json/         -> primary details provider
    # https://ipwho.is/<ip>               -> backup details provider

from __future__ import annotations

import ipaddress
from typing import Any, Dict, Optional

import requests

# One URL per IP version. The api6 host only answers over IPv6.
IPIFY_URLS = {
    4: "https://api.ipify.org?format=json",
    6: "https://api6.ipify.org?format=json",
}
IPAPI_URL = "https://ipapi.co/{ip}/json/"
IPWHOIS_URL = "https://ipwho.is/{ip}"
# added backup API for details, in case ipapi.co is down or rate-limited

REQUEST_TIMEOUT = 8

# ipapi.co rejects requests that have no User-Agent header.
HEADERS = {"User-Agent": "ip-address-app/1.0 (student project)"}

# Text returned by classify_address() for a normal public address.
SCOPE_GLOBAL = "Global (public)"

class IPLookupError(Exception):
    """Raised for any problem the user should be told about.

    Examples: no internet, timeout, rate limit, bad JSON, invalid address.
    The message is written for humans and can be printed as it is.
    """


def _get_json(url: str) -> Any:
    """Download a URL and return the decoded JSON.

    All low-level problems from the requests library are converted into
    IPLookupError with a friendly message, so callers only handle one type.
    """
    try:
        response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    except requests.exceptions.Timeout:
        raise IPLookupError(f"the request timed out after {REQUEST_TIMEOUT} seconds")
    except requests.exceptions.ConnectionError:
        raise IPLookupError("could not connect (check the internet connection)")
    except requests.exceptions.RequestException as exc:
        raise IPLookupError(f"the request failed: {exc}")

    if response.status_code == 429:
        raise IPLookupError(
            "the free API rate limit was reached, wait a few minutes and try again"
        )
    if not response.ok:
        raise IPLookupError(f"the server answered with HTTP {response.status_code}")

    try:
        return response.json()
    except ValueError:
        raise IPLookupError("the server did not return valid JSON")


def fetch_public_ip(version: int) -> str:
    """Return the computer's current public address for IP version 4 or 6.

    Raises IPLookupError when the address cannot be found. For version 6 this
    is normal on networks without IPv6, so callers should treat it as
    "not available" rather than as a crash.
    """
    if version not in IPIFY_URLS:
        raise ValueError("version must be 4 or 6")

    data = _get_json(IPIFY_URLS[version])
    raw = data.get("ip") if isinstance(data, dict) else None
    if not raw:
        raise IPLookupError("the service did not return an IP address")
    try:
        parsed = ipaddress.ip_address(raw)
    except ValueError:
        raise IPLookupError("the service did not return a valid IP address")
    if parsed.version != version:
        raise IPLookupError(f"expected an IPv{version} address but got IPv{parsed.version}")
    return str(parsed)


def classify_address(ip: str) -> str:
    """Describe what kind of address this is, using only the ipaddress module.

    No network access is needed. The order of the checks matters, because
    loopback and link-local addresses are also counted as "private" by Python.
    """
    address = ipaddress.ip_address(ip)
    if address.is_unspecified:
        return "Unspecified"
    if address.is_loopback:
        return "Loopback"
    if address.is_link_local:
        return "Link-local"
    if address.is_multicast:
        return "Multicast"
    if address.is_private:
        return "Private / reserved"
    if address.is_reserved:
        return "Reserved"
    if address.is_global:
        return SCOPE_GLOBAL
    return "Other"


def normalize_details(ip: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build the standard record used.

    `data` is the raw ipapi.co answer. When it is None or empty (e.g.
    private address or API is down) every detail is None and the
    formatter will show "N/A". 
    """
    data = data or {}
    return {
        "ip": ip,
        "version": ipaddress.ip_address(ip).version,
        "scope": classify_address(ip),
        "network": data.get("network"),
        "isp": data.get("org"),
        "asn": data.get("asn"),
        "city": data.get("city"),
        "region": data.get("region"),
        "country_name": data.get("country_name"),
        "country_code": data.get("country_code"),
        "postal": data.get("postal"),
        "latitude": data.get("latitude"),
        "longitude": data.get("longitude"),
        "timezone": data.get("timezone"),
        "utc_offset": data.get("utc_offset"),
        "source": None,
        "provider_errors": [],
    }

def _fetch_ipapi(ip: str) -> Dict[str, Any]:
    """Primary provider: ipapi.co. Returns a standard record."""
    data = _get_json(IPAPI_URL.format(ip=ip))
    if not isinstance(data, dict):
        raise IPLookupError("the details service returned an unexpected answer")
    if data.get("error"):
        # ipapi.co reports problems inside JSON body.
        reason = data.get("reason") or data.get("message") or "unknown error"
        raise IPLookupError(f"the details service reported: {reason}")
    return normalize_details(ip, data)

def _fetch_ipwhois(ip: str) -> Dict[str, Any]:
    """Backup provider: ipwho.is (free, no key, supports IPv4 and IPv6).
    ipwho.is does not give the network range (CIDR), so that row shows N/A.
    """
    data = _get_json(IPWHOIS_URL.format(ip=ip))
    if not isinstance(data, dict):
        raise IPLookupError("the details service returned an unexpected answer")
    if data.get("success") is not True:
        reason = data.get("message") or "unknown error"
        raise IPLookupError(f"the details service reported: {reason}")

    connection = data.get("connection") or {}
    zone = data.get("timezone") or {}
    asn = connection.get("asn")
    utc = (zone.get("utc") or "").replace(":", "")
    return normalize_details(ip, {
        "org": connection.get("isp") or connection.get("org"),
        "asn": f"AS{asn}" if asn else None,
        "city": data.get("city"),
        "region": data.get("region"),
        "country_name": data.get("country"),
        "country_code": data.get("country_code"),
        "postal": data.get("postal"),
        "latitude": data.get("latitude"),
        "longitude": data.get("longitude"),
        "timezone": zone.get("id"),
        "utc_offset": utc or None,
    })

PROVIDERS = (
    ("ipapi.co", _fetch_ipapi), #primary provider
    ("ipwho.is", _fetch_ipwhois), #backup provider
)
PROVIDER_NAMES = tuple(name for name, _ in PROVIDERS)

def fetch_ip_details(ip: str, provider: Optional[str] = None) -> Dict[str, Any]:
    """Look up ISP, ASN and location for one public address, with failover."""
   
    if provider is not None and provider not in PROVIDER_NAMES:
        raise ValueError(f"provider must be one of: {', '.join(PROVIDER_NAMES)}")

    candidates = [(name, fetcher) for name, fetcher in PROVIDERS if provider in (None, name)]
    errors = []
    for name, fetcher in candidates:
        try:
            record = fetcher(ip)
        except IPLookupError as exc:
            errors.append(f"{name}: {exc}")
            continue  
        record["source"] = name
        record["provider_errors"] = errors
        return record

    if len(candidates) == 1:
        raise IPLookupError(errors[0])
    raise IPLookupError("every data provider failed (" + "; ".join(errors) + ")")
