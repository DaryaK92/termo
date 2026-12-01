"""Used by CI against the real Docker Compose deployment."""
import json
import os
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

base = f"http://127.0.0.1:{os.environ.get('TERMO_PORT', '18080')}"
headers = {"Authorization": "Bearer " + os.environ["TERMO_ACCESS_KEY"]}


def request(path, data=None):
    body = None if data is None else json.dumps(data).encode()
    request_headers = dict(headers)
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    with urlopen(Request(base + path, data=body, headers=request_headers), timeout=10) as response:
        return json.load(response)


if sys.argv[1] == "create":
    assert request("/api/summary")["products"] == 486
    product = request("/api/products", {"manufacturer_id": 1, "name": "CI persistence test", "hs_code": "00123"})
    assert product["hs_code"] == "00123"
elif sys.argv[1] == "check":
    result = request("/api/products?" + urlencode({"search": "CI persistence test"}))
    assert result["total"] == 1 and result["items"][0]["hs_code"] == "00123"
else:
    raise SystemExit("Use create or check")
print("Container test OK:", sys.argv[1])
