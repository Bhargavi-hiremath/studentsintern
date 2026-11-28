"""Entry point (Vercel, gunicorn and `python app.py` all use this file).

The real application lives in webapp.py. If it cannot even be imported (missing package, bad syntax,
unsupported Python), this file still answers every request with a readable 503 and reports the
reason at /healthz, instead of the host's opaque "FUNCTION_INVOCATION_FAILED".
"""
import re
import traceback

try:
    from webapp import app
except BaseException as _exc:  # noqa: BLE001 - last line of defence, must never raise
    traceback.print_exc()
    _detail = re.sub(r"postgres(?:ql)?://\S+", "[redacted-url]", f"{type(_exc).__name__}: {_exc}")[:300]

    def app(environ, start_response):  # plain WSGI: needs no third-party package
        if environ.get("PATH_INFO", "/") == "/healthz":
            text = "error\nThe application crashed while starting.\n" + _detail + "\n"
        else:
            text = ("CareerBridge could not start. Open /healthz on this site for the reason "
                    "and check the deployment logs.\n")
        data = text.encode("utf-8")
        start_response("503 Service Unavailable", [("Content-Type", "text/plain; charset=utf-8"),
                                                   ("Content-Length", str(len(data))),
                                                   ("Cache-Control", "no-store")])
        return [data]


if __name__ == "__main__":
    import os
    from webapp import app as _real_app  # fails loudly when run locally
    _real_app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1", port=int(os.environ.get("PORT", "5000")))
