"""Local fictional test suite runs over plain HTTP on testserver.

Production default stays Secure-cookie; tests opt into the explicit
local-HTTP allowance so TestClient sends the session cookie back.
"""
import os

os.environ.setdefault("REX_ALLOW_LOCAL_HTTP", "1")
