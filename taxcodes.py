"""VAT tax-code check for food listings (user, 22 Oct 2026, after the Sephra couverture was found on 20%).

New SKUs (made by Invenno / listing tools) get A_GEN_STANDARD (20%). Zero-rated food should be on A_FOOD_GEN (0%).
The user chose "flag it with a Fix button": this NEVER changes a listing by itself. It reads every SKU's product type
and product_tax_code through the Listings API, flags food on the 20% code with a reason, and fix(sku) switches one SKU
to A_FOOD_GEN when the user clicks Fix (validation preview first, same PATCH as the Sephra fix).

UK VAT on food is tricky (HMRC VAT Notice 701/14): most food is 0%, but confectionery (chocolate bars, sweets,
chocolate-covered biscuits, cereal bars), crisps and savoury snacks, soft drinks, bottled water, alcohol, ice cream,
supplements/vitamins and pet food are 20%. Couverture and baking chocolate sold for cooking are food (VFOOD6180), so 0%.
So each flagged SKU gets a verdict: "likely 0%" (Fix) or "check" (could be either: the reason says why).

26 Oct 2026 (user: "extend it to non-food 5% and 0% items" + "check all my SKUs and edit if needed"): also flags
contraceptives (5%), sanitary products (0%), child car seats (5%), books (0%), young children's clothes and shoes (0%),
nicotine replacement (5%) and cycle/motorcycle helmets (0%), each with its own Amazon code from the EU product tax code
list. It also flags the reverse: sweets, crisps, drinks, supplements and pet food sitting on a 0% food code ("likely 20%").
Every flagged SKU carries its target code and rate; fix(sku) switches to that code.
Test:  python taxcodes.py
"""
import json
import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

import spapi

ROOT = Path(__file__).parent
LAST = ROOT / "taxcodes_last.json"
SELLER = spapi.load_env().get("SP_API_SELLER_ID", "")
MP = spapi.MARKETPLACE
ZERO_CODE = "A_FOOD_GEN"
STANDARD = {"A_GEN_STANDARD", None, ""}

# Amazon product types that are food (0% unless the title says otherwise)
FOOD_TYPES = {"GROCERY", "FOOD", "BAKING_CHOCOLATE", "BAKING_MIX", "BAKING_INGREDIENT", "BAKING_DECORATION", "FLOUR", "SUGAR",
              "SWEETENER", "HERB", "SPICE", "SEASONING", "CONDIMENT", "SAUCE", "COOKING_OIL", "EDIBLE_OIL_VEGETABLE", "PASTA",
              "NOODLE", "RICE", "GRAIN", "CEREAL", "BREAKFAST_CEREAL", "COFFEE", "TEA", "HONEY", "JAM_JELLY_AND_PRESERVE",
              "NUT_BUTTER", "SPREAD", "SYRUP", "DRIED_FRUIT", "NUT_AND_SEED", "NUTS", "FRUIT_SNACK", "BABY_FOOD", "INFANT_FORMULA",
              "SOUP", "CANNED_FOOD", "PACKAGED_SOUP_AND_STEW", "MEAL_KIT", "LEGUME", "BREAD", "COOKIE", "CRACKER", "BISCUIT",
              "FOOD_SERVICE_SUPPLY", "DAIRY_BASED_DRINK", "MILK_SUBSTITUTE", "POWDERED_DRINK_MIX", "PROTEIN_SUPPLEMENT_POWDER"}
# Product types that are 20% whatever they're called
STANDARD_TYPES = {"CHOCOLATE_CANDY", "CANDY", "CONFECTIONERY", "GUM", "SNACK_CHIP_AND_CRISP", "SNACK_FOOD_BAR", "POPCORN",
                  "BEVERAGE", "SOFT_DRINK", "CARBONATED_BEVERAGE", "WATER", "JUICE_AND_JUICE_DRINK", "SPORTS_DRINK",
                  "ENERGY_DRINK", "ALCOHOLIC_BEVERAGE", "WINE", "BEER", "SPIRITS", "LIQUEUR", "ICE_CREAM_AND_FROZEN_DESSERT",
                  "DIETARY_SUPPLEMENT", "VITAMIN", "NUTRITIONAL_SUPPLEMENT", "PET_FOOD", "ANIMAL_FOOD", "PET_SUPPLIES"}
# Title words that make a "food" listing 20% (or worth a check)
STANDARD_WORDS = re.compile(r"\b(sweets?|candy|candies|lolly|lollies|lollipops?|toffees?|fudge|marshmallows?|gummies|gummy|jelly beans?|"
                            r"chewing gum|chocolate bars?|chocolate coated|chocolate covered|milk chocolate bar|truffles?|pralines?|"
                            r"crisps|chips|popcorn|pretzels|cereal bars?|protein bars?|flapjacks?|energy drink|soft drink|fizzy|cola|"
                            r"lemonade|squash|sparkling water|mineral water|spring water|wine|beer|lager|cider|gin|vodka|whisky|rum|"
                            r"ice cream|vitamins?|supplements?|capsules|tablets|dog|cat|pet)\b", re.I)
COOKING_WORDS = re.compile(r"\b(couverture|callets|baking|cooking|chocolate drops|chocolate chips|cocoa powder|cacao|melts|buttons for baking)\b", re.I)

# Non-food reduced and zero rates (HMRC VAT Notices 701/1, 701/10, 701/18, 701/23, 701/31, 714). Codes are from Amazon's
# EU product tax code list. A_GEN_REDUCED is not on that list, so it counts as "generic" and gets replaced too.
GENERIC = STANDARD | {"A_GEN_REDUCED", "A_GEN_TAX"}
KIDS = re.compile(r"\b(kids?|boys?|girls?|child(ren)?'?s?|toddlers?|bab(y|ies)|infants?|junior|newborn|\d{1,2}\s*-\s*\d{1,2}\s*(years|yrs|y)|age[sd]?\s*\d)\b", re.I)
NOT_CAR_SEAT = re.compile(r"\b(cover|mirror|protector|organi[sz]er|toy|cushion|insert|liner|shade|strap pad|kick mat|footrest|mat)\b", re.I)
NOT_BOOK = re.compile(r"\b(diary|planner|calendar|notebook|notepad|journal|address book|guest book|photo album|scrapbook)\b", re.I)
CLOTHES_TYPES = {"SHIRT", "T_SHIRT", "PANTS", "SHORTS", "DRESS", "SKIRT", "COAT", "JACKET", "SWEATER", "SWEATSHIRT", "HOODIE",
                 "BLAZER", "VEST", "SUIT", "SNOWSUIT", "ONE_PIECE_OUTFIT", "BODYSUIT", "PAJAMAS", "SLEEPWEAR", "ROBE", "SOCKS",
                 "TIGHTS", "UNDERPANTS", "BRA", "SWIMWEAR", "OUTERWEAR", "OVERALLS", "LEGGINGS", "JEANS", "APPAREL", "UNIFORM",
                 "SHOES", "BOOT", "SANDAL", "SLIPPER", "TECHNICAL_SPORT_SHOE", "SNEAKER", "HAT", "GLOVES", "SCARF", "BABY_COSTUME"}
NONFOOD = [
    # (name, product types, title regex or None, target code, rate, verdict, reason)
    ("contraceptive", {"CONDOM", "CONTRACEPTIVE", "BIRTH_CONTROL"}, re.compile(r"\bcondoms?\b", re.I),
     "A_HPC_CONTRACEPTIVE", "5%", "likely 5%", "contraceptives (condoms, caps, diaphragms) are reduced rate, 5%"),
    ("sanitary", {"SANITARY_NAPKIN", "TAMPON", "MENSTRUAL_CUP", "PANTY_LINER", "FEMININE_HYGIENE_PRODUCT", "MENSTRUAL_PAD",
                  "FEMININE_PAD", "PERIOD_UNDERWEAR"},
     re.compile(r"\b(tampons?|sanitary (pads?|towels?|napkins?)|panty ?liners?|pantyliners?|menstrual (cups?|pads?|discs?)|maternity pads?|period (pants|underwear|knickers))\b", re.I),
     "A_HPC_SANITARYPRODUCTS", "0%", "likely 0%", "women's sanitary products (pads, tampons, liners, menstrual cups, period pants) are 0% since 2021"),
    ("car seat", {"CHILD_CAR_SEAT", "CAR_SEAT", "BOOSTER_SEAT", "CHILD_SAFETY_CAR_SEAT"},
     re.compile(r"\b(car seat|booster seat|booster cushion|isofix base|car seat base)\b", re.I),
     "A_BABY_CARSEAT", "5%", "likely 5%", "child car seats, booster seats and their bases are 5% (covers and mirrors are 20%)"),
    ("book", {"ABIS_BOOK", "BOOK", "BOOKS", "PRINTED_BOOK", "CHILDRENS_BOOK", "MAGAZINE", "COMIC_BOOK"}, None,
     "A_BOOKS_GEN", "0%", "likely 0%", "printed books, children's picture and colouring books are 0%"),
    ("smoking cessation", {"NICOTINE_REPLACEMENT", "SMOKING_CESSATION_PRODUCT"},
     re.compile(r"\b(nicorette|niquitin|nicotinell|nicotine (patch(es)?|gum|lozenges?|mouth ?spray|inhalator|microtabs?))\b", re.I),
     "A_HLTH_SMOKINGCESSATION", "5%", "likely 5%", "nicotine replacement products for stopping smoking are 5%"),
    # title only: hard hats share the HELMET type, and industrial helmets sold to employers are 20%
    ("helmet", set(),
     re.compile(r"\b(cycl\w*|bike|bicycle|mtb|motorcycle|motorbike)\b[^|]{0,40}\bhelmet|\bhelmet\b[^|]{0,40}\b(cycl\w*|bike|bicycle|mtb|motorcycle|motorbike)\b", re.I),
     "A_CLTH_PROTECTIVE", "0%", "check", "cycle and motorcycle helmets are 0% if they meet the safety standard (BS EN 1078 / ECE 22): check the box"),
]


def _nonfood(ptype, title):
    """(verdict, reason, target, rate) for a non-food reduced/zero-rated item, or None."""
    t = title or ""
    for name, types, rx, code, rate, verdict, why in NONFOOD:
        if name == "book":
            if ptype in types or re.search(r"\b(core rulebook|rulebook|hardback book|paperback book)\b", t, re.I):
                if NOT_BOOK.search(t):
                    return "check", "diaries, planners, notebooks and journals are 20%; printed books are 0%", code, rate
                if re.search(r"\b(sound|interactive|toy|puzzle|kit|stickers? set)\b", t, re.I):
                    return "check", "a book sold with a sound module, toy or kit can be 20% if that part matters more than the book", code, rate
                return verdict, why, code, rate
            continue
        if name == "car seat" and NOT_CAR_SEAT.search(t):
            continue
        if ptype in types or (rx and rx.search(t)):
            if name == "contraceptive" and re.search(r"\b(lube|lubricant|gel)\b", t, re.I) and not re.search(r"\bcondoms?\b", t, re.I):
                continue
            return verdict, why, code, rate
    if ptype in CLOTHES_TYPES and KIDS.search(t):
        baby = re.search(r"\b(bab(y|ies)|newborn|infants?|\d{1,2}\s*-\s*\d{1,2}\s*months?)\b", t, re.I)
        return ("check", "young children's clothes and shoes are 0% up to the HMRC size limits (roughly age 13 and under): check the sizes",
                "A_CLTH_BABY" if baby else "A_CLTH_CHILD", "0%")
    return None


def _client():
    return spapi.Client(spapi.load_env())


def _verdict(ptype, title):
    """(flag?, verdict, reason) for a listing on the 20% code."""
    t = title or ""
    if ptype in STANDARD_TYPES:
        return False, "20% is right", f"{ptype.replace('_', ' ').lower()} is standard-rated"
    # "cooking" alone means nothing (pans, hobs and air fryers say it too): only chocolate/cocoa sold for cooking counts
    cook_choc = bool(COOKING_WORDS.search(t) and re.search(r"chocolate|cocoa|cacao|callets|couverture", t, re.I))
    if ptype not in FOOD_TYPES and not cook_choc:
        return False, "not food", ""
    if cook_choc:
        return True, "likely 0%", "chocolate sold for cooking or baking (couverture, callets, cocoa) is food, not confectionery"
    m = STANDARD_WORDS.search(t)
    if m:
        return True, "check", f'food listing, but "{m.group(0)}" in the title usually means 20% (confectionery, snacks, drinks or supplements)'
    if ptype in ("COOKIE", "BISCUIT"):
        return True, "check", "plain biscuits are 0% but chocolate-covered ones are 20%: check the pack"
    if ptype in ("PROTEIN_SUPPLEMENT_POWDER", "POWDERED_DRINK_MIX"):
        return True, "check", "protein and drink powders can be either: ask your accountant if unsure"
    return True, "likely 0%", f"{ptype.replace('_', ' ').lower()} is food, normally zero-rated"


def scan():
    """Every SKU with its product type and tax code (Listings API, 20 per page, newest first).
    One search returns at most 1,000 SKUs, so it searches again for everything created before the oldest one seen."""
    c = _client()
    out, seen, before, pages = [], set(), None, 0
    while pages < 600:
        token, got = None, 0
        while True:
            params = {"marketplaceIds": MP, "includedData": "summaries,attributes", "pageSize": 20,
                      "sortBy": "createdDate", "sortOrder": "DESC"}
            if before:
                params["createdBefore"] = before
            if token:
                params["pageToken"] = token
            d = c.get(f"/listings/2021-08-01/items/{SELLER}", params)
            pages += 1
            for it in d.get("items") or []:
                if it.get("sku") in seen:
                    continue
                seen.add(it.get("sku"))
                got += 1
                s = (it.get("summaries") or [{}])[0]
                a = it.get("attributes") or {}
                code = ((a.get("product_tax_code") or [{}])[0]).get("value")
                out.append({"sku": it.get("sku"), "asin": s.get("asin"), "title": s.get("itemName") or "", "productType": s.get("productType"),
                            "taxCode": code, "status": s.get("status") or [], "created": s.get("createdDate"),
                            "image": (s.get("mainImage") or {}).get("link")})
            token = (d.get("pagination") or {}).get("nextToken")
            time.sleep(0.25)
            if not token:
                break
        oldest = min((x["created"] for x in out if x.get("created")), default=None)
        if not got or not oldest or oldest == before:
            break
        before = oldest
    return out


def _check(x):
    """The flag for one SKU (with target code and rate), or None when its code looks right."""
    code, ptype, title = x["taxCode"], x["productType"] or "", x["title"]
    nf = _nonfood(ptype, title)
    if nf:
        verdict, why, target, rate = nf
        if code in GENERIC:
            return {**x, "verdict": verdict, "reason": why, "target": target, "rate": rate}
        return None
    if code in STANDARD:
        flag, verdict, why = _verdict(ptype, title)
        return {**x, "verdict": verdict, "reason": why, "target": ZERO_CODE, "rate": "0%"} if flag else None
    if code == ZERO_CODE:   # the reverse: 20% goods sitting on the 0% food code
        cook_choc = bool(COOKING_WORDS.search(title) and re.search(r"chocolate|cocoa|cacao|callets|couverture", title, re.I))
        if ptype in STANDARD_TYPES:
            return {**x, "verdict": "likely 20%", "reason": f"{ptype.replace('_', ' ').lower()} is standard-rated but it's on the 0% food code",
                    "target": "A_GEN_STANDARD", "rate": "20%"}
        m = STANDARD_WORDS.search(title)
        if m and not cook_choc:
            return {**x, "verdict": "check", "reason": f'on the 0% food code, but "{m.group(0)}" in the title usually means 20%',
                    "target": "A_GEN_STANDARD", "rate": "20%"}
    if code == "A_GEN_NOTAX":
        return {**x, "verdict": "likely 20%", "reason": "A_GEN_NOTAX charges no VAT at all; normal goods are 20%", "target": "A_GEN_STANDARD", "rate": "20%"}
    return None


def build():
    items = scan()
    flagged = [f for f in (_check(x) for x in items) if f]
    prev = _load()
    fixed = prev.get("fixed") or {}
    flagged = [f for f in flagged if f["sku"] not in fixed]
    flagged.sort(key=lambda f: (f["verdict"] == "check", f.get("created") or ""), reverse=False)
    types = {}
    for x in items:
        types[x["productType"]] = types.get(x["productType"], 0) + 1
    out = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "skus": len(items), "flagged": flagged, "fixed": fixed,
           "productTypes": dict(sorted(types.items(), key=lambda kv: -kv[1]))}
    LAST.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


def _load():
    try:
        return json.loads(LAST.read_text(encoding="utf-8"))
    except Exception:
        return {}


def last():
    d = _load()
    d.pop("productTypes", None)
    return d


def fix(sku):
    """Switch one SKU to its flagged target code (the user clicked Fix). Validation preview first; returns what Amazon said."""
    d = _load()
    item = next((f for f in d.get("flagged") or [] if f["sku"] == sku), None)
    if not item:
        raise ValueError("That SKU isn't on the flagged list any more")
    target = item.get("target") or ZERO_CODE
    c = _client()
    path = f"/listings/2021-08-01/items/{SELLER}/{urllib.parse.quote(sku, safe='')}"
    body = {"productType": item["productType"], "patches": [{"op": "replace", "path": "/attributes/product_tax_code",
                                                              "value": [{"value": target, "marketplace_id": MP}]}]}
    pre = c.patch(path, {"marketplaceIds": MP, "mode": "VALIDATION_PREVIEW"}, body)
    if pre.get("status") != "VALID":
        raise ValueError("Amazon rejected the change: " + "; ".join(i.get("message", "") for i in pre.get("issues") or [])[:300])
    res = c.patch(path, {"marketplaceIds": MP}, body)
    if res.get("status") != "ACCEPTED":
        raise ValueError("Amazon didn't accept it: " + json.dumps(res)[:300])
    d.setdefault("fixed", {})[sku] = {"at": datetime.now().isoformat(timespec="minutes"), "title": item["title"],
                                      "submissionId": res.get("submissionId"), "to": target, "rate": item.get("rate") or "0%"}
    d["flagged"] = [f for f in d.get("flagged") or [] if f["sku"] != sku]
    LAST.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"sku": sku, "status": res.get("status"), "submissionId": res.get("submissionId"), "target": target}


if __name__ == "__main__":
    d = build()
    print(d["skus"], "SKUs ·", len(d["flagged"]), "flagged")
    print("types:", list(d["productTypes"].items())[:40])
    for f in d["flagged"]:
        print(f["verdict"], "|", f["productType"], "|", f["sku"], "|", f["title"][:60], "|", f["reason"])
