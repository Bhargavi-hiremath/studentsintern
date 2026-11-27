"""Server-side Supabase connectivity diagnostic.

Uses only the PUBLISHABLE key, which is safe to expose by design, and never echoes it.
The application's data access goes through DATABASE_URL (Postgres), not through this key.
"""
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def ping(url, key, timeout=5):
    """Return (ok, message). Never raises."""
    if not url or not key:
        return False, "SUPABASE_URL or SUPABASE_PUBLISHABLE_KEY is not set."
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    if parsed.scheme != "https" or not host.endswith(".supabase.co"):
        return False, "SUPABASE_URL must look like https://<project-ref>.supabase.co"
    request = Request(f"https://{host}/auth/v1/health", headers={"apikey": key.strip()})
    try:
        with urlopen(request, timeout=timeout) as resp:  # nosec - host is validated above
            if resp.status == 200:
                return True, "project is reachable and the publishable key was accepted (HTTP 200)."
            return False, f"project responded with HTTP {resp.status}."
    except HTTPError as exc:
        if exc.code in (401, 403):
            return False, f"project is reachable but the publishable key was rejected (HTTP {exc.code})."
        return False, f"project is reachable but responded with HTTP {exc.code}."
    except Exception as exc:  # network, DNS, timeout
        return False, "could not reach the project (" + type(exc).__name__ + ")."
