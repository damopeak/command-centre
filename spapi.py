"""Amazon Selling Partner API client for the FBA page (UK marketplace, stdlib only).

Credentials come from .env next to this file:
    SP_API_CLIENT_ID, SP_API_CLIENT_SECRET, SP_API_REFRESH_TOKEN
Optional:
    VAT_REGISTERED=true   deduct 1/6 of VAT-inclusive sales as output VAT
Product costs (for profit) come from costs.csv: sku,cost
"""
import csv
import gzip
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
ENDPOINT = "https://sellingpartnerapi-eu.amazon.com"
MARKETPLACE = "A1F83G8C2ARO7P"  # amazon.co.uk
TOKEN_URL = "https://api.amazon.com/auth/o2/token"


def load_env():
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def load_costs():
    path = ROOT / "costs.csv"
    costs = {}
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    sku = row["sku"].strip()
                    if sku and not sku.startswith("EXAMPLE"):
                        costs[sku] = float(row["cost"])
                except (KeyError, ValueError):
                    pass
    return costs


# ---------- UK time without tzdata (Windows Python has no zoneinfo database) ----------
def _last_sunday(year, month):
    d = datetime(year, month + 1, 1) - timedelta(days=1) if month < 12 else datetime(year, 12, 31)
    return d - timedelta(days=(d.weekday() + 1) % 7)


def uk_offset(dt_utc):
    start = _last_sunday(dt_utc.year, 3).replace(hour=1, tzinfo=timezone.utc)
    end = _last_sunday(dt_utc.year, 10).replace(hour=1, tzinfo=timezone.utc)
    return timedelta(hours=1) if start <= dt_utc < end else timedelta(0)


def uk_now():
    now = datetime.now(timezone.utc)
    return (now + uk_offset(now)).replace(tzinfo=timezone(uk_offset(now)))


def uk_date(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (dt + uk_offset(dt)).date()


class SPAPIError(Exception):
    pass


class Client:
    def __init__(self, env):
        self.env = env
        self._token = None
        self._expires = 0

    def token(self):
        if self._token and time.time() < self._expires - 60:
            return self._token
        body = urllib.parse.urlencode({
            "grant_type": "refresh_token",
            "refresh_token": self.env["SP_API_REFRESH_TOKEN"],
            "client_id": self.env["SP_API_CLIENT_ID"],
            "client_secret": self.env["SP_API_CLIENT_SECRET"],
        }).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            raise SPAPIError(f"Login with Amazon rejected the credentials ({e.code}). Check the three values in .env.") from e
        self._token = data["access_token"]
        self._expires = time.time() + data.get("expires_in", 3600)
        return self._token

    def post(self, path, body):
        return self.get(path, {}, body)

    def patch(self, path, params, body):
        return self.get(path, params, body, method="PATCH")

    def get(self, path, params, body=None, method=None):
        url = f"{ENDPOINT}{path}" + (f"?{urllib.parse.urlencode(params, doseq=True)}" if params else "")
        for attempt in range(6):
            headers = {"x-amz-access-token": self.token(), "Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, headers=headers, data=json.dumps(body).encode() if body is not None else None,
                                         method=method or ("POST" if body is not None else "GET"))
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(2 * (attempt + 1))
                    continue
                detail = e.read().decode(errors="ignore")[:300]
                if e.code == 403:
                    raise SPAPIError(f"Access denied to {path} — the app may be missing a role in Seller Central. {detail}") from e
                raise SPAPIError(f"{path} returned {e.code}: {detail}") from e
            except (TimeoutError, urllib.error.URLError, ConnectionError) as e:  # slow or dropped connection: try again
                if attempt == 5:
                    raise SPAPIError(f"{path} kept timing out: {e}") from e
                time.sleep(3 * (attempt + 1))
        raise SPAPIError(f"{path} kept being rate-limited")


# ---------- Data pulls ----------
def order_metrics(client, days):
    """Daily sales/units for the last `days` UK days, including today (near real-time)."""
    now = uk_now()
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(microsecond=0) + timedelta(minutes=1)
    data = client.get("/sales/v1/orderMetrics", {
        "marketplaceIds": MARKETPLACE,
        "interval": f"{start.isoformat()}--{end.isoformat()}",
        "granularity": "Day",
        "granularityTimeZone": "Europe/London",
    })
    out = []
    for row in data.get("payload", []):
        out.append({
            "date": row["interval"][:10],
            "sales": float(row["totalSales"]["amount"]),
            "units": int(row["unitCount"]),
            "orders": int(row["orderCount"]),
        })
    return out


def inventory(client):
    items, token = [], None
    while True:
        params = {"granularityType": "Marketplace", "granularityId": MARKETPLACE, "marketplaceIds": MARKETPLACE, "details": "true"}
        if token:
            params["nextToken"] = token
        data = client.get("/fba/inventory/v1/summaries", params)
        for s in data.get("payload", {}).get("inventorySummaries", []):
            d = s.get("inventoryDetails") or {}
            items.append({
                "sku": s.get("sellerSku"), "asin": s.get("asin"), "title": s.get("productName") or s.get("sellerSku"),
                "available": d.get("fulfillableQuantity", 0),
                "inbound": (d.get("inboundWorkingQuantity", 0) + d.get("inboundShippedQuantity", 0) + d.get("inboundReceivingQuantity", 0)),
                "total": s.get("totalQuantity", 0),
            })
        token = (data.get("pagination") or {}).get("nextToken")
        if not token:
            return items
        time.sleep(0.6)


def _money(lst, key):
    total = 0.0
    for item in lst or []:
        amt = item.get(key, {}).get("CurrencyAmount")
        if amt is not None:
            total += float(amt)
    return total


def financial_events(client, days):
    """Settled sales, fees and refunds per day and per SKU from the Finances API."""
    after = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    params = {"PostedAfter": after, "MaxResultsPerPage": 100}
    per_day = defaultdict(lambda: {"sales": 0.0, "fees": 0.0, "refunds": 0.0, "units": 0})
    per_sku = defaultdict(lambda: {"units": 0, "sales": 0.0, "fees": 0.0, "title": None})
    while True:
        data = client.get("/finances/v0/financialEvents", params)
        payload = data.get("payload", {})
        ev = payload.get("FinancialEvents", {})
        for sh in ev.get("ShipmentEventList", []):
            day = str(uk_date(sh["PostedDate"]))
            for it in sh.get("ShipmentItemList", []):
                sales = _money(it.get("ItemChargeList"), "ChargeAmount")
                fees = -_money(it.get("ItemFeeList"), "FeeAmount")
                qty = int(it.get("QuantityShipped", 0))
                sku = it.get("SellerSKU", "?")
                per_day[day]["sales"] += sales
                per_day[day]["fees"] += fees
                per_day[day]["units"] += qty
                per_sku[sku]["units"] += qty
                per_sku[sku]["sales"] += sales
                per_sku[sku]["fees"] += fees
        for rf in ev.get("RefundEventList", []):
            day = str(uk_date(rf["PostedDate"]))
            for it in rf.get("ShipmentItemAdjustmentList", []):
                per_day[day]["refunds"] += -(_money(it.get("ItemChargeAdjustmentList"), "ChargeAmount")
                                             + _money(it.get("ItemFeeAdjustmentList"), "FeeAmount"))
        token = payload.get("NextToken")
        if not token:
            return per_day, per_sku
        params = {"NextToken": token}
        time.sleep(2.1)  # 0.5 requests/second limit


# ---------- Assemble the dashboard payload ----------
def build_fba():
    env = load_env()
    keys = ("SP_API_CLIENT_ID", "SP_API_CLIENT_SECRET", "SP_API_REFRESH_TOKEN")
    if not all(env.get(k) and not env[k].startswith("paste") for k in keys):
        return {"configured": False}

    client = Client(env)
    vat = env.get("VAT_REGISTERED", "").lower() in ("1", "true", "yes")
    costs = load_costs()
    result = {"configured": True, "updated": uk_now().strftime("%H:%M"), "errors": [], "hasCosts": bool(costs), "vat": vat}

    metrics = []
    try:
        metrics = order_metrics(client, 30)
    except SPAPIError as e:
        result["errors"].append(str(e))

    per_day, per_sku = {}, {}
    try:
        per_day, per_sku = financial_events(client, 30)
    except SPAPIError as e:
        result["errors"].append(str(e))

    inv = []
    try:
        inv = inventory(client)
    except SPAPIError as e:
        result["errors"].append(str(e))

    # Margin from settled finances: (sales - fees - refunds - VAT - cost) / sales
    def profit_of(sales, fees, refunds, cost):
        p = sales - fees - refunds - cost
        return p - sales / 6 if vat else p

    inv_by_sku = {i["sku"]: i for i in inv}
    top = []
    for sku, s in per_sku.items():
        cost = costs.get(sku, 0) * s["units"] if costs else 0
        prof = profit_of(s["sales"], s["fees"], 0, cost) if costs else None
        i = inv_by_sku.get(sku, {})
        top.append({
            "sku": sku, "asin": i.get("asin", ""), "title": i.get("title") or sku, "units": s["units"],
            "sales": round(s["sales"], 2), "fees": round(s["fees"], 2),
            "profit": round(prof, 2) if prof is not None else None,
            "roi": round(prof / cost * 100) if prof is not None and cost else None,
            "stock": i.get("available"),
        })
    top.sort(key=lambda t: (t["profit"] if t["profit"] is not None else t["sales"]), reverse=True)
    result["topProducts"] = top[:10]

    # Daily series (last 30 UK days)
    today = uk_now().date()
    dates = [str(today - timedelta(days=n)) for n in range(29, -1, -1)]
    by_date = {m["date"]: m for m in metrics}
    result["labels"] = dates
    result["sales30"] = [round(by_date.get(d, {}).get("sales", 0), 2) for d in dates]
    result["units30"] = [by_date.get(d, {}).get("units", 0) for d in dates]

    fin_sales = sum(v["sales"] for v in per_day.values())
    fin_cost = sum(costs.get(sku, 0) * s["units"] for sku, s in per_sku.items()) if costs else 0
    fin_profit = sum(profit_of(v["sales"], v["fees"], v["refunds"], 0) for v in per_day.values()) - fin_cost
    margin = (fin_profit / fin_sales) if (fin_sales and costs) else None
    result["margin"] = round(margin * 100, 1) if margin is not None else None
    result["profit30"] = [round(s * margin, 2) for s in result["sales30"]] if margin is not None else None

    month_prefix = str(today)[:7]
    month_sales = sum(m["sales"] for m in metrics if m["date"].startswith(month_prefix))
    t, y = by_date.get(str(today), {}), by_date.get(str(today - timedelta(days=1)), {})
    result["today"] = {"sales": round(t.get("sales", 0), 2), "units": t.get("units", 0), "orders": t.get("orders", 0),
                       "profit": round(t.get("sales", 0) * margin, 2) if margin is not None else None}
    result["yesterday"] = {"sales": round(y.get("sales", 0), 2)}
    result["month"] = {"sales": round(month_sales, 2), "units": sum(m["units"] for m in metrics if m["date"].startswith(month_prefix)),
                       "profit": round(month_sales * margin, 2) if margin is not None else None}
    result["fees30"] = round(sum(v["fees"] for v in per_day.values()), 2)
    result["refunds30"] = round(sum(v["refunds"] for v in per_day.values()), 2)

    # Stock alerts: sellers with < 7 days of cover at their 30-day sales rate
    alerts = []
    for sku, s in per_sku.items():
        i = inv_by_sku.get(sku)
        if not i or not s["units"]:
            continue
        per_day_rate = s["units"] / 30
        cover = i["available"] / per_day_rate if per_day_rate else 99
        if i["available"] == 0:
            alerts.append({"type": "red", "title": f"{i['title'][:60]} is out of stock", "meta": f"Sold {s['units']} in 30 days · {i['inbound']} inbound"})
        elif cover < 7:
            alerts.append({"type": "amber", "title": f"{i['title'][:60]} — {i['available']} left", "meta": f"~{cover:.0f} days of cover · {i['inbound']} inbound"})
    result["alerts"] = alerts[:6]
    return result


# ---------- Live Amazon feed for the FBA page (hybrid: Invenno keeps profit, ROI and eBay) ----------
KEYS = ("SP_API_CLIENT_ID", "SP_API_CLIENT_SECRET", "SP_API_REFRESH_TOKEN")
ITEMS = ROOT / "spapi_items.json"      # order lines already fetched, so each order costs one call only
STOCK_EVERY = 15 * 60                  # a full stock pull is ~30 pages (about a minute)
SOLD_EVERY = 3 * 3600                  # 30-day units per SKU come from an orders report


def _z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uk_time(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (dt + uk_offset(dt)).strftime("%H:%M")


def sales_summary(client):
    """Today, the same time yesterday, all of yesterday and month to date (Amazon UK, includes pending orders)."""
    now = uk_now().replace(microsecond=0)
    today = now.date()
    mid = now.replace(hour=0, minute=0, second=0)
    first = min(mid.replace(day=1), mid - timedelta(days=1))
    days = client.get("/sales/v1/orderMetrics", {
        "marketplaceIds": MARKETPLACE, "interval": f"{first.isoformat()}--{(now + timedelta(minutes=1)).isoformat()}",
        "granularity": "Day", "granularityTimeZone": "Europe/London"}).get("payload", [])
    so_far = client.get("/sales/v1/orderMetrics", {
        "marketplaceIds": MARKETPLACE, "interval": f"{(mid - timedelta(days=1)).isoformat()}--{(now - timedelta(days=1)).isoformat()}",
        "granularity": "Total"}).get("payload", [])

    def pack(rows):
        return {"sales": round(sum(float(r["totalSales"]["amount"]) for r in rows), 2),
                "units": sum(int(r["unitCount"]) for r in rows), "orders": sum(int(r["orderCount"]) for r in rows)}

    month = str(today)[:7]
    return {"today": pack([r for r in days if r["interval"][:10] == str(today)]),
            "yesterday": pack([r for r in days if r["interval"][:10] == str(today - timedelta(days=1))]),
            "sameTimeYesterday": pack(so_far),
            "month": pack([r for r in days if r["interval"][:7] == month])}


def orders_today(client):
    """Today's orders, newest first, with their lines (no buyer details)."""
    mid = uk_now().replace(hour=0, minute=0, second=0, microsecond=0)
    params, orders = {"MarketplaceIds": MARKETPLACE, "CreatedAfter": _z(mid)}, []
    while True:
        p = client.get("/orders/v0/orders", params).get("payload", {})
        orders += p.get("Orders", [])
        if not p.get("NextToken"):
            break
        params = {"MarketplaceIds": MARKETPLACE, "NextToken": p["NextToken"]}
        time.sleep(1)
    try:
        seen = json.loads(ITEMS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    out = []
    for o in sorted(orders, key=lambda o: o["PurchaseDate"], reverse=True):
        oid, st = o["AmazonOrderId"], o["OrderStatus"]
        cached = seen.get(oid) or {}
        items = cached.get("items")
        # pending orders come back without prices: ask again once the status moves on
        if items is None or (cached.get("status") != st and any(i["price"] is None for i in items)):
            try:
                lines = client.get(f"/orders/v0/orders/{oid}/orderItems", {}).get("payload", {}).get("OrderItems", [])
                items = [{"asin": i.get("ASIN"), "sku": i.get("SellerSKU"), "title": i.get("Title") or i.get("SellerSKU"),
                          "qty": int(i.get("QuantityOrdered") or 0),
                          "price": float(i["ItemPrice"]["Amount"]) if i.get("ItemPrice") else None} for i in lines]
                seen[oid] = {"d": str(mid.date()), "status": st, "items": items}
                time.sleep(0.5)
            except SPAPIError:
                items = items or []
        out.append({"id": oid, "time": _uk_time(o["PurchaseDate"]), "status": st,
                    "total": float(o["OrderTotal"]["Amount"]) if o.get("OrderTotal") else None,
                    "business": bool(o.get("IsBusinessOrder")), "fbm": o.get("FulfillmentChannel") == "MFN",
                    "items": [dict(i) for i in items]})
    keep = str(mid.date() - timedelta(days=3))
    ITEMS.write_text(json.dumps({k: v for k, v in seen.items() if v.get("d", "") >= keep}), encoding="utf-8")
    _estimate(client, out, seen)
    return out


def _estimate(client, orders, seen):
    """Amazon hides prices until an order leaves Pending: estimate them from your listing price
    (or the last price that SKU sold for) and mark them as estimates."""
    last = {}
    for v in seen.values():
        for i in v.get("items") or []:
            if i.get("price") and i.get("qty"):
                last[i["sku"]] = i["price"] / i["qty"]
    need = sorted({i["sku"] for o in orders if o["status"] != "Canceled" for i in o["items"] if i["price"] is None and i["sku"]})
    listing = {}
    for n in range(0, len(need), 20):
        try:
            d = client.get("/products/pricing/v0/price", {"MarketplaceId": MARKETPLACE, "ItemType": "Sku", "Skus": ",".join(need[n:n + 20])})
        except SPAPIError:
            break
        for p in d.get("payload", []):
            offers = (p.get("Product") or {}).get("Offers") or []
            price = ((offers[0].get("BuyingPrice") or {}).get("ListingPrice") or {}).get("Amount") if offers else None
            if price:
                listing[p.get("SellerSKU")] = float(price)
        time.sleep(2.1)
    for o in orders:
        for i in o["items"]:
            unit = listing.get(i["sku"]) or last.get(i["sku"])
            if i["price"] is None and unit and o["status"] != "Canceled":
                i["price"], i["est"] = round(unit * i["qty"], 2), True
        if o["total"] is None and o["status"] != "Canceled":
            o["total"] = round(sum(i["price"] or 0 for i in o["items"]), 2) or None
            o["est"] = any(i.get("est") for i in o["items"])


def stock(client):
    """Every SKU's FBA quantities (UK)."""
    rows, token = [], None
    while True:
        params = {"granularityType": "Marketplace", "granularityId": MARKETPLACE, "marketplaceIds": MARKETPLACE, "details": "true"}
        if token:
            params["nextToken"] = token
        data = client.get("/fba/inventory/v1/summaries", params)
        for s in data.get("payload", {}).get("inventorySummaries", []):
            d = s.get("inventoryDetails") or {}
            rows.append({
                "sku": s.get("sellerSku"), "asin": s.get("asin"), "title": s.get("productName") or s.get("sellerSku"),
                "available": d.get("fulfillableQuantity", 0),
                "inbound": d.get("inboundWorkingQuantity", 0) + d.get("inboundShippedQuantity", 0) + d.get("inboundReceivingQuantity", 0),
                "reserved": (d.get("reservedQuantity") or {}).get("totalReservedQuantity", 0),
                "unfulfillable": (d.get("unfulfillableQuantity") or {}).get("totalUnfulfillableQuantity", 0),
                "researching": (d.get("researchingQuantity") or {}).get("totalResearchingQuantity", 0),
            })
        token = (data.get("pagination") or {}).get("nextToken")
        if not token:
            return rows
        time.sleep(0.6)


def sold_30(client):
    """Units ordered per SKU in the last 30 days, from Amazon's all-orders report (cancelled orders left out)."""
    start = _z(datetime.now(timezone.utc) - timedelta(days=30))
    rid = client.post("/reports/2021-06-30/reports", {"reportType": "GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL",
                                                      "marketplaceIds": [MARKETPLACE], "dataStartTime": start})["reportId"]
    for _ in range(90):
        time.sleep(10)
        st = client.get(f"/reports/2021-06-30/reports/{rid}", {})
        if st["processingStatus"] == "DONE":
            break
        if st["processingStatus"] == "CANCELLED":  # Amazon cancels the report when there is no data
            return {}
        if st["processingStatus"] == "FATAL":
            raise SPAPIError("Amazon could not build the 30-day orders report")
    else:
        raise SPAPIError("The 30-day orders report took too long")
    doc = client.get(f"/reports/2021-06-30/documents/{st['reportDocumentId']}", {})
    with urllib.request.urlopen(doc["url"], timeout=120) as r:
        raw = r.read()
    if doc.get("compressionAlgorithm") == "GZIP":
        raw = gzip.decompress(raw)
    sold = defaultdict(int)
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8", errors="replace")), delimiter="\t"):
        if row.get("order-status") != "Cancelled" and row.get("sales-channel", "Amazon.co.uk") == "Amazon.co.uk":
            try:
                sold[row["sku"]] += int(row.get("quantity") or 0)
            except (KeyError, ValueError):
                pass
    return dict(sold)


def _alerts(rows):
    out = []
    low = [r for r in rows if r["sold30"] and r["available"] and r["cover"] is not None and r["cover"] < 7]
    for r in sorted(low, key=lambda r: r["cover"])[:5]:
        out.append({"type": "amber", "title": f"{(r['title'] or r['sku'])[:60]}: {r['available']} left",
                    "meta": f"Sold {r['sold30']} in 30 days · ~{r['cover']} days of cover · {r['inbound']} inbound"})
    gone = [r for r in rows if r["sold30"] and not r["available"]]
    if gone:
        coming = sum(1 for r in gone if r["inbound"])
        out.append({"type": "amber", "title": f"{len(gone)} SKUs that sold in the last 30 days are out of stock",
                    "meta": "Best sellers: " + ", ".join((r["title"] or r["sku"])[:30] for r in gone[:3])
                            + (f" · {coming} have stock inbound" if coming else "")})
    unf = [r for r in rows if r["unfulfillable"]]
    if unf:
        out.append({"type": "amber", "title": f"{sum(r['unfulfillable'] for r in unf)} units unfulfillable across {len(unf)} SKUs",
                    "meta": "Damaged or defective: create a removal order or check for a reimbursement"})
    lost = [r for r in rows if r["researching"]]
    if lost:
        out.append({"type": "amber", "title": f"{sum(r['researching'] for r in lost)} units being researched by Amazon",
                    "meta": "Missing in the warehouse: Amazon reimburses them if they aren't found"})
    return out


def refresh(prev=None, stock_now=False):
    """One refresh for the dashboard. Sales and orders every call; stock and 30-day units when they are due."""
    env = load_env()
    if not all(env.get(k) for k in KEYS):
        return {"configured": False}
    prev, client, t = prev or {}, Client(env), time.time()
    out = {k: prev[k] for k in ("today", "yesterday", "sameTimeYesterday", "month", "orders", "stockRaw", "stockAt", "sold30", "soldAt") if k in prev}
    out.update({"configured": True, "errors": []})
    for name, job in (("sales", lambda: out.update(sales_summary(client))),
                      ("orders", lambda: out.update(orders=orders_today(client)))):
        try:
            job()
        except SPAPIError as e:
            out["errors"].append(f"Amazon {name}: {e}")
    if stock_now or t - out.get("stockAt", 0) > STOCK_EVERY:
        try:
            out["stockRaw"], out["stockAt"] = stock(client), t
        except SPAPIError as e:
            out["errors"].append(f"Amazon stock: {e}")
    if t - out.get("soldAt", 0) > SOLD_EVERY:
        try:
            out["sold30"], out["soldAt"] = sold_30(client), t
        except SPAPIError as e:
            out["errors"].append(f"Amazon 30-day sales: {e}")
            out["soldAt"] = t - SOLD_EVERY + 1800  # try again in 30 minutes

    sold = out.get("sold30") or {}
    rows = []
    for r in out.get("stockRaw") or []:
        n = sold.get(r["sku"], 0)
        if not (r["available"] or r["inbound"] or r["reserved"] or r["unfulfillable"] or r["researching"] or n):
            continue
        rows.append({**r, "sold30": n, "cover": round(r["available"] / (n / 30)) if n else None})
    # in stock first (best sellers at the top), then what has sold out
    rows.sort(key=lambda r: (not (r["available"] or r["inbound"] or r["reserved"]), -r["sold30"], -(r["available"] + r["inbound"])))
    totals = {k: sum(r[k] for r in rows) for k in ("available", "inbound", "reserved", "unfulfillable", "researching")}
    out["stock"] = {"rows": rows, "totals": totals, "skus": sum(1 for r in rows if r["available"] or r["inbound"] or r["reserved"]),
                    "updated": datetime.fromtimestamp(out["stockAt"]).strftime("%H:%M") if out.get("stockAt") else None,
                    "soldUpdated": datetime.fromtimestamp(out["soldAt"]).strftime("%H:%M") if out.get("soldAt") and sold else None}
    out["alerts"] = _alerts(rows)
    out["updated"] = uk_now().strftime("%H:%M")
    return out


def public(d):
    """What the browser gets: the raw stock list stays on the server."""
    return {k: v for k, v in d.items() if k not in ("stockRaw", "sold30")}


if __name__ == "__main__":
    d = refresh()
    print(json.dumps({k: v for k, v in public(d).items() if k != "stock"}, indent=1)[:3000])
    s = d.get("stock") or {}
    print("stock totals", s.get("totals"), "skus", s.get("skus"), "rows", len(s.get("rows") or []), "updated", s.get("updated"), "sold", s.get("soldUpdated"))
    for r in (s.get("rows") or [])[:8]:
        print(r)
