"""Synthetic retail listings with exact ground truth.

Every number written into a title is recorded with the role it plays, so the
generator yields (a) the true package quantity and (b) a role label for every
candidate the extractor will find. Four fictional stores write titles in
different house styles, which lets the evaluation hold out a whole store.

All brands and products are invented.
"""
from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field
from pathlib import Path

from .candidates import extract
from .units import FLOZ_PER_OZ_MASS, factor

BRANDS = [
    "Hillcrest", "Bramble & Co", "Northfield", "Copper Kettle", "Sunvale", "Oakmere",
    "Brightwell", "Tidewater", "Greenleaf", "Larkspur", "Redstone", "Maple Row",
    "No. 7 Pantry", "Hwy 41 Foods", "Juniper", "Fairhaven", "Kestrel", "Old Mill",
]
# Container nouns that may follow a size ("16 oz Jar").
CONTAINERS = ["Jar", "Bottle", "Box", "Bag", "Can", "Carton", "Tub", "Canister", "Pouch", "Pack"]
# Numbers followed by nouns that are not package content ("30 Servings").
GENERIC_NOISE = ["{a:10,20,30,40} Servings", "{a:20,40,50,60} Washes", "{a:12,24,100} Uses", "Makes {a:8,12,24} Cups",
                 "Serves {a:2,4,6}", "{a:4,6,10} Portions", "{a:1,2,3} Year Warranty"]
STORES = ["freshmart", "eurogrocer", "valuebox", "megamart"]

# Surface spellings per canonical unit.
SURFACE = {
    "g": ["g", "g", "G", "gr", "Grams"],
    "kg": ["kg", "KG", "Kg"],
    "oz": ["oz", "OZ", "Oz", "ounce"],
    "floz": ["fl oz", "FL OZ", "fl. oz.", "Fl Oz", "fl.oz"],
    "lb": ["lb", "lbs", "LB", "Pound"],
    "ml": ["ml", "mL", "ML"],
    "l": ["L", "l", "Litre", "Liter", "ltr"],
    "gal": ["gal", "Gallon", "GAL"],
    "qt": ["qt", "Quart"],
    "pt": ["pt", "Pint"],
}


@dataclass
class Category:
    name: str
    dim: str  # mass | volume | count
    products: list[str]
    price: float  # price per gram / ml / item
    sizes: list[tuple[float, str]] = field(default_factory=list)  # (value, canonical); oz means fl oz for volume
    counts: list[int] = field(default_factory=list)
    count_units: list[str] = field(default_factory=list)
    packs: list[int] = field(default_factory=lambda: [1])
    nested: bool = False
    noise: list[str] = field(default_factory=list)  # templates; {a}/{b} filled with numbers labelled IGNORE
    bonus: bool = True


CATEGORIES: list[Category] = [
    Category("coffee", "mass", ["Whole Bean Coffee", "Ground Coffee", "Espresso Beans", "Decaf Ground Coffee"], 0.02,
             sizes=[(250, "g"), (340, "g"), (500, "g"), (1, "kg"), (907, "g"), (12, "oz"), (16, "oz"), (2, "lb"), (32, "oz"), (1, "lb")],
             packs=[1, 1, 1, 1, 2, 3], noise=["{a:100}% Arabica", "Roast No. {a:1-9}", "Medium Roast", "Blend {a:1-99}"]),
    Category("chocolate", "mass", ["Dark Chocolate Bar", "Milk Chocolate", "Sea Salt Dark Chocolate"], 0.025,
             sizes=[(100, "g"), (85, "g"), (3.5, "oz"), (200, "g"), (1.5, "oz"), (45, "g")],
             packs=[1, 1, 1, 3, 4, 6, 12], noise=["{a:55,70,85,90}% Cocoa", "Fair Trade"]),
    Category("yogurt", "mass", ["Greek Yogurt", "Strawberry Yogurt", "Plain Yogurt"], 0.006,
             sizes=[(125, "g"), (150, "g"), (500, "g"), (5.3, "oz"), (32, "oz"), (1, "kg")],
             packs=[1, 1, 4, 6, 8, 12], noise=["{a:0,2}% Fat", "{a:2,5}% Milkfat", "Live Cultures"]),
    Category("flour", "mass", ["All Purpose Flour", "Bread Flour", "Whole Wheat Flour"], 0.002,
             sizes=[(1, "kg"), (1.5, "kg"), (2, "kg"), (5, "lb"), (10, "lb"), (2, "lb")],
             packs=[1], noise=["Type {a:405,550,812}", "Unbleached"]),
    Category("protein_bars", "mass", ["Protein Bar Chocolate Peanut", "Protein Bar Cookie Dough", "Oat Protein Bar"], 0.04,
             sizes=[(60, "g"), (45, "g"), (2.1, "oz"), (1.76, "oz")],
             packs=[4, 6, 12, 12, 15], noise=["{a:15,20,21}g Protein", "{a:1,2,3}g Sugar", "Gluten Free"], bonus=False),
    Category("chips", "mass", ["Sea Salt Crisps", "Cheddar Crisps", "Tortilla Chips"], 0.012,
             sizes=[(25, "g"), (150, "g"), (1, "oz"), (8, "oz"), (300, "g")],
             packs=[1, 1, 6, 12, 18, 20], noise=["{a:30,40}% Less Fat", "Sharing Bag"]),
    Category("soda", "volume", ["Cola", "Lemon Lime Soda", "Ginger Ale", "Root Beer"], 0.0015,
             sizes=[(330, "ml"), (355, "ml"), (12, "oz"), (2, "l"), (1.5, "l"), (500, "ml"), (20, "oz"), (7.5, "oz")],
             packs=[1, 1, 6, 8, 12, 24, 24], nested=True, noise=["Zero Sugar", "{a:0} Calories", "Caffeine Free"]),
    Category("shampoo", "volume", ["Moisture Shampoo", "Anti-Dandruff Shampoo", "Volume Conditioner"], 0.02,
             sizes=[(400, "ml"), (250, "ml"), (12, "oz"), (13.5, "oz"), (1, "l"), (28, "oz")],
             packs=[1, 1, 1, 2, 3], noise=["{a:2}-in-{b:1}", "pH {a:5.5}", "Sulfate Free"]),
    Category("olive_oil", "volume", ["Extra Virgin Olive Oil", "Light Olive Oil", "Avocado Oil"], 0.015,
             sizes=[(500, "ml"), (750, "ml"), (1, "l"), (16.9, "oz"), (25.5, "oz"), (33.8, "oz"), (3, "l")],
             packs=[1, 1, 1, 2], noise=["{a:0.3,0.5}% Acidity", "Cold Pressed"]),
    Category("milk", "volume", ["Whole Milk", "{a:1,2}% Reduced Fat Milk", "Oat Drink"], 0.0012,
             sizes=[(1, "gal"), (0.5, "gal"), (1, "qt"), (2, "l"), (1, "l"), (64, "oz"), (4, "pt")],
             packs=[1, 1, 1, 2, 6], noise=["Vitamin D", "Lactose Free"]),
    Category("juice", "volume", ["Orange Juice", "Apple Juice", "Grapefruit Juice"], 0.003,
             sizes=[(1.75, "l"), (52, "oz"), (1, "l"), (200, "ml"), (6.75, "oz"), (59, "oz")],
             packs=[1, 1, 1, 2, 8, 10], noise=["{a:100}% Juice", "Not From Concentrate"]),
    Category("water", "volume", ["Sparkling Water", "Spring Water", "Mineral Water"], 0.0008,
             sizes=[(500, "ml"), (16.9, "oz"), (1, "l"), (1.5, "l"), (250, "ml"), (12, "oz")],
             packs=[1, 6, 12, 24, 24, 35], nested=True, noise=["{a:0} Calories", "Natural"]),
    Category("liquid_detergent", "volume", ["Laundry Detergent", "Free & Clear Laundry Liquid"], 0.008,
             sizes=[(92, "oz"), (46, "oz"), (150, "oz"), (2, "l"), (1.5, "l")],
             packs=[1, 1, 2], noise=["{a:32,48,64,96} Loads", "HE Compatible"]),
    Category("spreads_sauces", "mass", ["Barbecue Sauce", "Strawberry Jam", "Salsa", "Almond Butter"], 0.012,
             sizes=[(18, "oz"), (12, "oz"), (16, "oz"), (340, "g"), (454, "g"), (28, "oz")],
             packs=[1, 1, 1, 2, 3], noise=["No Sugar Added", "{a:0}g Trans Fat"]),
    Category("breakfast", "mass", ["Corn Flakes", "Granola Clusters", "Muesli", "Bran Flakes"], 0.009,
             sizes=[(18, "oz"), (12, "oz"), (500, "g"), (750, "g"), (1, "kg"), (24, "oz")],
             packs=[1, 1, 1, 2, 4], noise=["{a:5,8,10}g Fiber", "Whole Grain"]),
    Category("cleaners", "volume", ["All Purpose Cleaner", "Glass Cleaner", "Floor Cleaner"], 0.006,
             sizes=[(32, "oz"), (26, "oz"), (750, "ml"), (500, "ml"), (1, "gal"), (128, "oz")],
             packs=[1, 1, 2, 3], noise=["Lemon Scent", "{a:99.9}% of Germs"]),
    Category("vitamins", "count", ["Vitamin C", "Vitamin D3", "Magnesium", "Fish Oil"], 0.08,
             counts=[60, 90, 100, 120, 180, 250, 300], count_units=["Tablets", "Capsules", "Softgels", "Count", "ct"],
             packs=[1, 1, 1, 2], noise=["{a:250,500,1000}mg", "{a:1000,2000,5000} IU", "{a:25,50,125} mcg"]),
    Category("trash_bags", "count", ["Tall Kitchen Trash Bags", "Drawstring Bin Bags", "Heavy Duty Trash Bags"], 0.15,
             counts=[40, 50, 80, 90, 110, 120], count_units=["Count", "ct", "Bags"],
             packs=[1], noise=["{a:8,13,30,33} Gallon", "{a:30,50,60} L"], bonus=False),
    Category("pods", "count", ["Laundry Detergent Pods", "Dishwasher Pods"], 0.25,
             counts=[20, 32, 42, 57, 81, 96], count_units=["Count", "ct", "Pods", "Pacs"],
             packs=[1, 1, 2, 3], noise=["{a:3}-in-{b:1}", "Fresh Scent"]),
    Category("batteries", "count", ["AA Alkaline Batteries", "AAA Alkaline Batteries", "AA Rechargeable Batteries"], 0.6,
             counts=[4, 8, 12, 16, 20, 24, 48], count_units=["Count", "Pack", "pk", "Batteries", "ct"],
             packs=[1], noise=["{a:1.5}V", "{a:2000,2500} mAh"], bonus=False),
    Category("diapers", "count", ["Baby Diapers", "Overnight Diapers"], 0.3,
             counts=[28, 40, 84, 128, 150, 198], count_units=["Count", "ct"],
             packs=[1], noise=["Size {a:1-6}"], bonus=False),
    Category("paper_towels", "count", ["Paper Towels", "Toilet Paper"], 1.2,
             counts=[2, 4, 6, 8, 12, 24, 30], count_units=["Rolls", "Count"],
             packs=[1], noise=["{a:2,3}-Ply", "{a:100,150,168} Sheets per Roll"], bonus=False),
    Category("wipes", "count", ["Baby Wipes", "Surface Wipes"], 0.03,
             counts=[56, 72, 80, 100], count_units=["Wipes", "Count", "ct"],
             packs=[1, 3, 4, 6, 9, 12], noise=["Unscented", "{a:99}% Water"]),
    Category("eggs", "count", ["Large Eggs", "Free Range Eggs"], 0.3,
             counts=[6, 12, 18, 24], count_units=["Eggs", "ct", "Count"],
             packs=[1], noise=["Grade A"], bonus=False),
]
CATEGORY_BY_NAME = {c.name: c for c in CATEGORIES}


def fmt_num(v: float, euro: bool = False) -> str:
    s = str(int(v)) if float(v).is_integer() else f"{v:g}"
    return s.replace(".", ",") if euro else s


class Builder:
    """Accumulates a title and the role of every number written into it."""

    def __init__(self, euro: bool = False) -> None:
        self.s = ""
        self.labels: dict[int, str] = {}
        self.euro = euro

    def t(self, text: str) -> "Builder":
        self.s += text
        return self

    def n(self, value: float, role: str) -> "Builder":
        self.labels[len(self.s)] = role
        self.s += fmt_num(value, self.euro)
        return self

    def template(self, tpl: str, rng: random.Random) -> "Builder":
        """Write a noise template such as "{a:55,70}% Cocoa"; all numbers are IGNORE."""
        i = 0
        while i < len(tpl):
            if tpl[i] == "{":
                j = tpl.index("}", i)
                spec = tpl[i + 1:j].split(":", 1)[1]
                if "-" in spec and "," not in spec:
                    lo, hi = spec.split("-")
                    v: float = rng.randint(int(lo), int(hi))
                else:
                    v = float(rng.choice(spec.split(",")))
                self.n(v, "IGNORE")
                i = j + 1
            else:
                self.t(tpl[i])
                i += 1
        return self


@dataclass
class Listing:
    store: str
    sku: str
    title: str
    price: float
    group: str
    family: str
    dim: str
    total: float  # true quantity in g / ml / items
    labels: dict[int, str]  # num_start -> role

    def candidate_roles(self) -> list[str]:
        return [self.labels.get(c.num_start, "IGNORE") for c in extract(self.title)]


def _unit_text(rng: random.Random, canon: str, upper: bool) -> str:
    s = rng.choice(SURFACE[canon])
    return s.upper() if upper else s


def _size(b: Builder, rng: random.Random, cat: Category, value: float, canon: str, upper: bool, sep: str) -> float:
    """Write a size (maybe with an equivalent in the other system); return base quantity per unit."""
    liquid = cat.dim == "volume"
    if canon == "oz" and liquid:
        if rng.random() < 0.5:
            b.n(value, "SIZE").t(sep + _unit_text(rng, "floz", upper))
        else:
            b.n(value, "SIZE_FLOZ").t(sep + _unit_text(rng, "oz", upper))
        per = value * FLOZ_PER_OZ_MASS
    else:
        b.n(value, "SIZE").t(sep + _unit_text(rng, canon, upper))
        per = value * factor(canon)
    container = rng.random() < 0.15
    if container and not upper:
        b.t(" " + rng.choice(CONTAINERS))
    elif container:
        b.t(" " + rng.choice(CONTAINERS).upper())
    if rng.random() < 0.2 and not container:  # restate in the other measurement system
        if canon in ("g", "kg"):
            b.t(" (").n(round(per / factor("oz"), 1), "SIZE").t(" " + _unit_text(rng, "oz", upper) + ")")
        elif canon in ("ml", "l"):
            if rng.random() < 0.5:
                b.t(" (").n(round(per / FLOZ_PER_OZ_MASS, 1), "SIZE").t(" " + _unit_text(rng, "floz", upper) + ")")
            else:
                b.t(" (").n(round(per / FLOZ_PER_OZ_MASS, 1), "SIZE_FLOZ").t(" " + _unit_text(rng, "oz", upper) + ")")
        elif liquid:
            b.t(" (").n(round(per), "SIZE").t(" " + _unit_text(rng, "ml", upper) + ")")
        else:
            b.t(" (").n(round(per), "SIZE").t(" " + _unit_text(rng, "g", upper) + ")")
    return per


def _item(b: Builder, rng: random.Random, cat: Category, count: int, upper: bool) -> None:
    u = rng.choice(cat.count_units)
    role = "PACK" if u.lower() in ("pack", "pk") else "COUNT"
    b.n(count, role).t((" " if rng.random() < 0.8 or u == "ct" else "") + (u.upper() if upper else u))


def make_listing(rng: random.Random, store: str, idx: int) -> Listing:
    cat = rng.choice(CATEGORIES)
    brand = rng.choice(BRANDS)
    product_tpl = rng.choice(cat.products)
    family = f"{cat.name}|{brand}|{product_tpl}"
    upper = store == "megamart"
    euro = store == "eurogrocer" and rng.random() < 0.5
    b = Builder(euro=euro)

    def head() -> None:
        name = f"{brand} "
        if store == "valuebox":
            b.template(product_tpl, rng).t(f" by {brand}")
        else:
            b.t(name.upper() if upper else name)
            b.template(product_tpl.upper() if upper else product_tpl, rng)
        if cat.noise and rng.random() < 0.6:
            sep = " " if store in ("eurogrocer", "megamart") else ", " if store == "freshmart" else " - "
            b.t(sep)
            tpl = rng.choice(cat.noise)
            b.template(tpl.upper() if upper else tpl, rng)

    pack = rng.choice(cat.packs)
    inner = 1
    if cat.nested and pack in (12, 24) and rng.random() < 0.3:
        inner, pack = pack // 6, 6
    head()
    sep_unit = "" if store == "eurogrocer" or rng.random() < 0.3 else " "
    sep = {"freshmart": ", ", "eurogrocer": " ", "valuebox": " - ", "megamart": " "}[store]
    b.t(sep)

    if cat.dim in ("mass", "volume"):
        value, canon = rng.choice(cat.sizes)
        if store == "eurogrocer" and canon in ("oz", "lb", "gal", "qt", "pt"):
            # European store lists metric sizes
            value, canon = rng.choice([s for s in cat.sizes if s[1] in ("g", "kg", "ml", "l")] or [(value, canon)])
        if pack == 1 and inner == 1:
            per = _size(b, rng, cat, value, canon, upper, sep_unit)
            mult = 1
        else:
            mult = pack * inner
            style = rng.choice({
                "freshmart": ["S, N-Pack", "S, N Pack", "S (Pack of N)", "N Count, S each", "N-Pack, N x S", "N Pack, S each"],
                "eurogrocer": ["NxS", "NxS", "N x S", "SxN"],
                "valuebox": ["Npk - S", "S x N", "Pack of N x S"],
                "megamart": ["S NPK", "N X S", "N PACK S"],
            }[store])
            if inner > 1:
                b.n(inner, "PACK").t(" x " if not upper else " X ")
            if style == "S, N-Pack":
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(", ").n(pack, "PACK").t("-Pack")
            elif style == "S, N Pack":
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(", ").n(pack, "PACK").t(" Pack")
            elif style == "N Pack, S each":
                b.n(pack, "PACK").t(" Pack, ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(" each")
            elif style == "S (Pack of N)":
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(" (Pack of ").n(pack, "PACK").t(")")
            elif style == "N Count, S each":
                b.n(pack, "PACK").t(" Count, ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(" each")
            elif style == "N-Pack, N x S":
                b.n(pack, "PACK").t("-Pack, ").n(pack, "PACK").t(" x ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
            elif style in ("NxS", "N x S", "N X S"):
                b.n(pack, "PACK").t(style[1:-1])
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
            elif style == "SxN" or style == "S x N":
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t("x" if style == "SxN" else " x ").n(pack, "PACK")
            elif style == "Npk - S":
                b.n(pack, "PACK").t("pk - ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
            elif style == "Pack of N x S":
                b.t("Pack of ").n(pack, "PACK").t(" x ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
            elif style == "S NPK":
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
                b.t(" ").n(pack, "PACK").t("PK")
            else:  # "N PACK S"
                b.n(pack, "PACK").t(" PACK ")
                per = _size(b, rng, cat, value, canon, upper, sep_unit)
        total = per * mult
    else:
        count = rng.choice(cat.counts)
        mult = pack
        if pack == 1:
            _item(b, rng, cat, count, upper)
        else:
            style = rng.choice(["N x C", "C (Pack of N)", "N-Pack, C each"])
            if style == "N x C":
                b.n(pack, "PACK").t(" x ")
                _item(b, rng, cat, count, upper)
            elif style == "C (Pack of N)":
                _item(b, rng, cat, count, upper)
                b.t(" (Pack of ").n(pack, "PACK").t(")")
            else:
                b.n(pack, "PACK").t("-Pack, ")
                _item(b, rng, cat, count, upper)
                b.t(" each")
        total = float(count * mult)

    if rng.random() < 0.12:
        b.t(", " if store == "freshmart" else " - " if store == "valuebox" else " ")
        tpl = rng.choice(GENERIC_NOISE)
        b.template(tpl.upper() if upper else tpl, rng)
    if cat.bonus and rng.random() < 0.08:
        pct = rng.choice([10, 20, 25, 33])
        b.t(" + ").n(pct, "BONUS").t("% " + ("Free" if cat.dim != "count" else "More"))
        total *= 1 + pct / 100
    if store == "freshmart" and rng.random() < 0.15:
        b.t(f" | Item {rng.randint(10000, 99999)}")
    if store == "valuebox" and rng.random() < 0.15:
        b.t(f" - Best before {rng.randint(1, 28)}/{rng.randint(1, 12)}")

    store_mult = {"freshmart": 1.05, "eurogrocer": 0.95, "valuebox": 0.9, "megamart": 1.0}[store]
    price = max(0.49, round(total * cat.price * store_mult * rng.lognormvariate(0, 0.12), 2))
    return Listing(
        store=store, sku=f"{store[:2].upper()}-{idx:06d}", title=b.s, price=price, group=cat.name,
        family=family, dim=cat.dim, total=total, labels=b.labels,
    )


def generate(n: int, seed: int = 0, stores: list[str] | None = None) -> list[Listing]:
    rng = random.Random(seed)
    stores = stores or STORES
    return [make_listing(rng, rng.choice(stores), i) for i in range(n)]


CSV_FIELDS = ["store", "sku", "observed_at", "title", "price", "group"]


def write_csv(listings: list[Listing], path: Path, observed_at: str = "2026-12-13", truth: bool = False) -> None:
    fields = CSV_FIELDS + (["true_dim", "true_total"] if truth else [])
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for x in listings:
            row = {"store": x.store, "sku": x.sku, "observed_at": observed_at, "title": x.title,
                   "price": f"{x.price:.2f}", "group": x.group}
            if truth:
                row |= {"true_dim": x.dim, "true_total": f"{x.total:.4f}"}
            w.writerow(row)
