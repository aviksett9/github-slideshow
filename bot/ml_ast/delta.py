"""Minimal Delta Exchange REST v2 client (HMAC-SHA256 signed)."""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import requests


class DeltaError(RuntimeError):
    pass


class DeltaClient:
    def __init__(self, base_url, api_key=None, api_secret=None, timeout=15):
        self.base = base_url.rstrip("/")
        self.key, self.secret, self.timeout = api_key, api_secret, timeout
        self.s = requests.Session()

    def _request(self, method, path, params=None, body=None, auth=False):
        query = ("?" + urlencode(params)) if params else ""
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        headers = {"User-Agent": "ml-ast-bot", "Content-Type": "application/json"}
        if auth:
            if not (self.key and self.secret):
                raise DeltaError("DELTA_API_KEY / DELTA_API_SECRET not set")
            ts = str(int(time.time()))
            msg = method + ts + path + query + payload
            sig = hmac.new(self.secret.encode(), msg.encode(), hashlib.sha256).hexdigest()
            headers.update({"api-key": self.key, "timestamp": ts, "signature": sig})
        for attempt in range(3):
            try:
                r = self.s.request(method, self.base + path + query, data=payload or None,
                                   headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == 2:
                    raise DeltaError(f"{method} {path}: {e}") from e
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            try:
                data = r.json()
            except ValueError:
                raise DeltaError(f"{method} {path}: HTTP {r.status_code} {r.text[:200]}")
            if not data.get("success", r.ok):
                raise DeltaError(f"{method} {path}: HTTP {r.status_code} {data.get('error')}")
            return data.get("result")
        raise DeltaError(f"{method} {path}: gave up after retries")

    # ---- public
    def product(self, symbol):
        return self._request("GET", f"/v2/products/{symbol}")

    def candles(self, symbol, resolution, start, end):
        rows = self._request("GET", "/v2/history/candles",
                             {"resolution": resolution, "symbol": symbol, "start": int(start), "end": int(end)})
        return sorted(rows or [], key=lambda r: r["time"])

    def ticker(self, symbol):
        return self._request("GET", f"/v2/tickers/{symbol}")

    # ---- private
    def balances(self):
        return self._request("GET", "/v2/wallet/balances", auth=True)

    def position(self, product_id):
        return self._request("GET", "/v2/positions", {"product_id": product_id}, auth=True)

    def set_leverage(self, product_id, leverage):
        return self._request("POST", f"/v2/products/{product_id}/orders/leverage",
                             body={"leverage": str(leverage)}, auth=True)

    def place_order(self, **order):
        return self._request("POST", "/v2/orders", body=order, auth=True)

    def cancel_order(self, product_id, order_id):
        return self._request("DELETE", "/v2/orders", body={"id": order_id, "product_id": product_id}, auth=True)

    def open_orders(self, product_id):
        return self._request("GET", "/v2/orders", {"product_ids": product_id, "states": "open,pending"}, auth=True)
