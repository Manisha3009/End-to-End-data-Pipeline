"""Generate the sample datasets in data/sample/.

The files are already committed, so you only need this to change their size or
content. A fixed random seed makes every run produce identical data.

The data is synthetic: invented people and brands, `example.com` addresses and
phone numbers in a range that is not issued. Faults are planted on purpose
(duplicates, bad dates, negative quantities, orphan keys...) so that every
cleaning and validation rule has something real to catch.

    python scripts/generate_sample_data.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from config.settings import SAMPLE_DIR

SEED = 20261130
START, END = pd.Timestamp("2024-12-01"), pd.Timestamp("2026-11-30")
N_CUSTOMERS, N_ORDERS = 1200, 8400

FIRST_NAMES = (
    "Aarav Aditi Akash Ananya Anjali Arjun Asha Bhavna Charan Deepa Dinesh Divya Farhan Gayatri Gopal Harini "
    "Imran Ishaan Janani Jaya Karthik Kavya Kiran Lakshmi Madhav Meena Mohan Nandini Naveen Neha Nikhil Nisha "
    "Pooja Pranav Priya Rahul Rajesh Ramya Ravi Rekha Rohan Sahana Sanjay Sara Shreya Sneha Suresh Tara Varun "
    "Vidya Vikram Yamini Zoya"
).split()
LAST_NAMES = (
    "Agarwal Banerjee Bose Chatterjee Das Desai Fernandes Ghosh Gupta Iyer Jain Joshi Kapoor Khan Krishnan Kulkarni "
    "Kumar Mehta Menon Mishra Nair Naidu Patel Pillai Rao Reddy Roy Saxena Shah Sharma Singh Sinha Srinivasan "
    "Subramanian Thomas Varma Verma Yadav"
).split()
# (city, state, share of customers)
PLACES = [
    ("Chennai", "Tamil Nadu", 11), ("Coimbatore", "Tamil Nadu", 5), ("Tiruvannamalai", "Tamil Nadu", 2),
    ("Bengaluru", "Karnataka", 13), ("Mysuru", "Karnataka", 3), ("Hyderabad", "Telangana", 10),
    ("Kochi", "Kerala", 4), ("Visakhapatnam", "Andhra Pradesh", 3),
    ("Mumbai", "Maharashtra", 12), ("Pune", "Maharashtra", 7), ("Ahmedabad", "Gujarat", 5), ("Surat", "Gujarat", 2),
    ("New Delhi", "Delhi", 10), ("Jaipur", "Rajasthan", 4), ("Lucknow", "Uttar Pradesh", 4), ("Chandigarh", "Punjab", 2),
    ("Kolkata", "West Bengal", 6), ("Bhubaneswar", "Odisha", 2), ("Patna", "Bihar", 2),
    ("Indore", "Madhya Pradesh", 3), ("Bhopal", "Madhya Pradesh", 2), ("Raipur", "Chhattisgarh", 1),
]  # fmt: skip
STATE_CODES = {"Tamil Nadu": "TN", "Karnataka": "KA", "Maharashtra": "MH", "Delhi": "DL", "West Bengal": "WB"}

# category -> (brands, item types, price range)
CATALOGUE = {
    "Electronics": (["Nuvora", "Zentrik", "Pulsify"], ["Wireless Earbuds", "Bluetooth Speaker", "Smart Watch",
                    "Power Bank", "Mechanical Keyboard", "Webcam", "Phone Stand", "USB-C Hub"], (799, 6999)),
    "Fashion": (["Aaranya", "Loomwell", "Tidecraft"], ["Cotton Kurta", "Linen Shirt", "Denim Jacket", "Handloom Saree",
                "Canvas Sneakers", "Leather Belt", "Wool Scarf", "Tote Bag"], (499, 3999)),
    "Home & Kitchen": (["Hearthly", "Casavine", "Terrano"], ["Steel Bottle", "Cast Iron Pan", "Bedsheet Set",
                       "Table Lamp", "Knife Set", "Storage Jars", "Air Fryer", "Wall Clock"], (349, 5499)),
    "Beauty": (["Verdara", "Kesari Care"], ["Face Serum", "Herbal Shampoo", "Sunscreen", "Body Lotion", "Lip Balm Set",
               "Beard Oil", "Hair Mask"], (199, 1299)),
    "Sports": (["Strideon", "Peakform"], ["Yoga Mat", "Resistance Bands", "Badminton Racket", "Running Shorts",
               "Dumbbell Pair", "Gym Bag", "Skipping Rope"], (299, 3499)),
    "Books": (["Paperlane", "Inkwell House"], ["SQL Workbook", "Python Handbook", "Statistics Primer", "Travel Journal",
              "Cookbook", "Children's Story Set"], (199, 999)),
}  # fmt: skip

# Festive peak in October-November, quiet February.
SEASONALITY = dict(
    zip(range(1, 13), [0.95, 0.88, 0.97, 0.95, 1.0, 0.93, 0.97, 1.08, 1.04, 1.32, 1.24, 1.08], strict=True)
)
FLASH_SALE_DAY, OUTAGE_DAY = pd.Timestamp("2026-08-15"), pd.Timestamp("2026-05-20")
PAYMENTS = ["upi", "credit_card", "debit_card", "net_banking", "cash_on_delivery"]


def make_customers(rng: np.random.Generator) -> pd.DataFrame:
    weights = np.array([p[2] for p in PLACES], dtype=float)
    places = rng.choice(len(PLACES), N_CUSTOMERS, p=weights / weights.sum())
    # A third signed up before the data starts; the rest join steadily.
    before = pd.Timestamp("2024-06-01") + pd.to_timedelta(rng.integers(0, 183, N_CUSTOMERS), unit="D")
    during = START + pd.to_timedelta(rng.integers(0, 700, N_CUSTOMERS), unit="D")
    signup = np.where(rng.random(N_CUSTOMERS) < 0.33, before, during)
    first, last = rng.choice(FIRST_NAMES, N_CUSTOMERS), rng.choice(LAST_NAMES, N_CUSTOMERS)
    return pd.DataFrame(
        {
            "customer_id": [f"CUST-{i:05d}" for i in range(1, N_CUSTOMERS + 1)],
            "first_name": first,
            "last_name": last,
            "email": [f"{f}.{la}{i}@example.com".lower() for i, (f, la) in enumerate(zip(first, last, strict=True), 1)],
            "phone": [f"+91 0{n:09d}" for n in rng.integers(0, 10**9, N_CUSTOMERS)],
            "city": [PLACES[p][0] for p in places],
            "state": [PLACES[p][1] for p in places],
            "signup_date": pd.to_datetime(signup),
        }
    )


def make_products(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for category, (brands, items, (low, high)) in CATALOGUE.items():
        for item in items:
            for brand in rng.choice(brands, 2, replace=False):
                price = int(np.exp(rng.uniform(np.log(low), np.log(high))) // 50 * 50 + 49)
                rows.append(
                    {
                        "product_name": f"{brand} {item}",
                        "category": category,
                        "brand": brand,
                        "cost_price": round(price * rng.uniform(0.48, 0.74), 2),
                        "list_price": float(price),
                        "is_active": bool(rng.random() > 0.06),
                        "launch_date": pd.Timestamp("2023-01-01") + pd.Timedelta(days=int(rng.integers(0, 640))),
                    }
                )
    products = pd.DataFrame(rows)
    products.insert(0, "product_id", [f"PROD-{i:04d}" for i in range(1, len(products) + 1)])
    return products


def make_orders(rng, customers: pd.DataFrame, products: pd.DataFrame, start, end, count, first_number):
    """Return clean (orders, items). Dirt is added afterwards so the two concerns stay separate."""
    days = pd.date_range(start, end)
    months_in = (days.year - START.year) * 12 + days.month - START.month
    weight = 1.024**months_in * days.month.map(SEASONALITY) * np.where(days.dayofweek >= 5, 1.22, 1.0)
    weight = np.asarray(weight, dtype=float) * rng.normal(1, 0.08, len(days)).clip(0.7)
    weight[days == FLASH_SALE_DAY] *= 4.2
    weight[days == OUTAGE_DAY] *= 0.05
    order_days = np.sort(rng.choice(len(days), count, p=weight / weight.sum()))

    # Some customers buy far more than others, and many go quiet after a while. Segmentation relies on this.
    loyalty = np.random.default_rng(SEED + 1).lognormal(0, 1.0, len(customers))
    lifetime = np.random.default_rng(SEED + 2).exponential(520, len(customers))
    signup = customers["signup_date"].to_numpy()
    churned_at = signup + pd.to_timedelta(lifetime, unit="D").to_numpy()
    popularity = np.random.default_rng(SEED + 3).lognormal(0, 0.8, len(products))
    channel_names = np.array(["web", "marketplace", "store"])

    orders, items = [], []
    numbers = {"web": first_number, "marketplace": first_number, "store": first_number}
    prefix = {"web": "WEB", "marketplace": "MKT", "store": "POS"}
    for day_index in order_days:
        day = days[day_index]
        now = np.datetime64(day)
        buyer_weight = loyalty * (signup <= now) * np.where(churned_at < now, 0.06, 1.0)
        customer = customers.iloc[rng.choice(len(customers), p=buyer_weight / buyer_weight.sum())]
        channel = str(rng.choice(channel_names, p=[0.61, 0.23, 0.16]))
        order_id = f"{prefix[channel]}-{numbers[channel]:06d}"
        numbers[channel] += 1

        shipped = delivered = None
        if channel == "store":
            status = "returned" if rng.random() < 0.03 else "delivered"
            shipped = delivered = day
        else:
            ship_after, deliver_after = int(rng.integers(0, 3)), int(rng.integers(1, 7))
            status = str(rng.choice(["delivered", "cancelled", "returned"], p=[0.89, 0.06, 0.05]))
            if status != "cancelled":
                shipped = day + pd.Timedelta(days=ship_after)
                delivered = shipped + pd.Timedelta(days=deliver_after)
                if shipped > end:
                    status, shipped, delivered = "processing", None, None
                elif delivered > end:
                    status, delivered = "shipped", None
        orders.append(
            {
                "order_id": order_id,
                "customer_id": customer["customer_id"],
                "order_date": day,
                "status": status,
                "payment_method": str(rng.choice(PAYMENTS, p=[0.46, 0.2, 0.14, 0.06, 0.14])),
                "sales_channel": channel,
                "shipped_date": shipped,
                "delivered_date": delivered,
            }
        )
        festive = day.month in (10, 11) or day == FLASH_SALE_DAY
        n_lines = int(rng.choice([1, 2, 3, 4], p=[0.46, 0.31, 0.16, 0.07]))
        for line, p in enumerate(
            rng.choice(len(products), n_lines, replace=False, p=popularity / popularity.sum()), start=1
        ):
            product = products.iloc[p]
            discount = rng.choice([0, 0.05, 0.1, 0.15, 0.2], p=[0.2, 0.2, 0.3, 0.2, 0.1] if festive
                                  else [0.58, 0.18, 0.15, 0.06, 0.03])  # fmt: skip
            items.append(
                {
                    "order_id": order_id,
                    "line_number": line,
                    "product_id": product["product_id"],
                    "quantity": int(rng.choice([1, 2, 3, 4], p=[0.68, 0.21, 0.08, 0.03])),
                    "unit_price": product["list_price"],
                    "discount_pct": float(discount),
                }
            )
    return pd.DataFrame(orders), pd.DataFrame(items)


# --------------------------------------------------------------------------- faults


def mixed_dates(rng, dates: pd.Series) -> pd.Series:
    """Write dates the way three different systems would: ISO, DD/MM/YYYY and DD-Mon-YYYY."""
    formats = rng.choice(["%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"], len(dates), p=[0.7, 0.2, 0.1])
    return pd.Series(
        [d.strftime(f) if pd.notna(d) else None for d, f in zip(dates, formats, strict=True)],
        index=dates.index,
        dtype=object,
    )


def pick(rng, frame: pd.DataFrame, n: int) -> pd.Index:
    return pd.Index(rng.choice(frame.index, n, replace=False))


def with_duplicates(rng, frame: pd.DataFrame, n: int) -> pd.DataFrame:
    copies = frame.loc[pick(rng, frame, n)]
    return pd.concat([frame, copies]).sample(frac=1, random_state=SEED).reset_index(drop=True)


def dirty_customers(rng, customers: pd.DataFrame) -> pd.DataFrame:
    df = customers.copy()
    df["signup_date"] = mixed_dates(rng, df["signup_date"])
    use_code = rng.random(len(df)) < 0.15
    df.loc[use_code, "state"] = df.loc[use_code, "state"].map(lambda s: STATE_CODES.get(s, s))
    df.loc[pick(rng, df, 60), "city"] = df["city"].str.upper()
    df.loc[pick(rng, df, 60), "first_name"] = "  " + df["first_name"].str.lower() + " "
    df.loc[pick(rng, df, 25), "email"] = None
    df.loc[pick(rng, df, 18), "email"] = "not-an-email"
    df.loc[pick(rng, df, 15), "city"] = "N/A"
    no_id = df.sample(4, random_state=SEED).assign(customer_id=None)
    df = with_duplicates(rng, pd.concat([df, no_id], ignore_index=True), 35)
    return df.rename(
        columns={
            "customer_id": "Customer ID", "first_name": "First Name", "last_name": "Last Name", "email": "E-mail",
            "phone": "Phone No", "city": "City", "state": "State", "signup_date": "Signup Date",
        }
    )  # fmt: skip


def dirty_products(rng, products: pd.DataFrame) -> pd.DataFrame:
    df = products.copy().astype({"list_price": object, "cost_price": object})
    for i in pick(rng, df, 8):
        df.at[i, "list_price"] = f"₹{df.at[i, 'list_price']:,.2f}"
    df.loc[pick(rng, df, 5), "category"] = df["category"].str.upper()
    df.loc[pick(rng, df, 3), "brand"] = None
    df["is_active"] = df["is_active"].map({True: "Yes", False: "No"})
    broken = pd.DataFrame(
        [
            {**df.iloc[0], "product_id": "PROD-9001", "product_name": "Unpriced Sample", "list_price": None},
            {**df.iloc[1], "product_id": "PROD-9002", "product_name": "Negative Cost Sample", "cost_price": -120.0},
        ]
    )
    df = pd.concat([df, df.iloc[[5, 17]], broken], ignore_index=True)
    return df.rename(
        columns={
            "product_id": "Product Code", "product_name": "Product Name", "category": "Category", "brand": "Brand",
            "cost_price": "Cost Price", "list_price": "MRP", "is_active": "Active", "launch_date": "Launch Date",
        }
    )  # fmt: skip


def dirty_orders(rng, orders: pd.DataFrame) -> pd.DataFrame:
    df = orders.copy()
    for column in ("order_date", "shipped_date", "delivered_date"):
        df[column] = mixed_dates(rng, pd.to_datetime(df[column]))
    df["status"] = [str(rng.choice([s, s.upper(), s.title() + " "], p=[0.8, 0.12, 0.08])) for s in df["status"]]
    df.loc[df["status"].eq("cancelled") & (rng.random(len(df)) < 0.4), "status"] = "canceled"
    bad = pick(rng, df, 78)
    df.loc[bad[:12], "order_date"] = "2026-13-45"
    df.loc[bad[12:20], "order_date"] = "31/02/2026"
    df.loc[bad[20:28], "order_date"] = "2031-01-15"
    df.loc[bad[28:42], "customer_id"] = None
    df.loc[bad[42:52], "customer_id"] = "CUST-99999"
    df.loc[bad[52:58], "status"] = "lost in transit"
    df.loc[bad[58:], "payment_method"] = None
    return with_duplicates(rng, df, 60)


def dirty_items(rng, items: pd.DataFrame) -> pd.DataFrame:
    df = items.copy().astype({"quantity": object, "unit_price": object})
    bad = pick(rng, df, 170)
    df.loc[bad[:18], "quantity"] = -1
    df.loc[bad[18:28], "quantity"] = "two"
    df.loc[bad[28:34], "quantity"] = 999
    for i in bad[34:58]:
        df.at[i, "quantity"] = int(rng.integers(30, 60))
    df.loc[bad[58:100], "unit_price"] = None
    df.loc[bad[100:108], "unit_price"] = -499
    df.loc[bad[108:120], "product_id"] = "PROD-7777"
    df.loc[bad[120:132], "order_id"] = "WEB-999999"
    df.loc[bad[132:138], "discount_pct"] = 1.8
    df.loc[bad[138:], "discount_pct"] = None
    df = with_duplicates(rng, df, 55)
    return df.rename(
        columns={"line_number": "line_no", "product_id": "sku", "quantity": "qty", "discount_pct": "discount"}
    )


# --------------------------------------------------------------------------- output


def iso(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    out = frame.copy()
    for column in columns:
        out[column] = pd.to_datetime(out[column]).dt.strftime("%Y-%m-%d")
    return out


def updated_at(rng, orders: pd.DataFrame) -> pd.Series:
    last_event = orders[["order_date", "shipped_date", "delivered_date"]].apply(pd.to_datetime).max(axis=1)
    return (last_event + pd.to_timedelta(rng.integers(8 * 3600, 22 * 3600, len(orders)), unit="s")).dt.strftime(
        "%Y-%m-%dT%H:%M:%S"
    )


def orders_as_json(orders: pd.DataFrame) -> str:
    renamed = orders.drop(columns="sales_channel").rename(
        columns={
            "order_id": "orderId", "customer_id": "customerId", "order_date": "orderDate", "status": "orderStatus",
            "payment_method": "paymentMethod", "shipped_date": "shippedDate", "delivered_date": "deliveredDate",
        }
    )  # fmt: skip
    rows = renamed.astype(object).where(renamed.notna(), None).to_dict("records")
    return "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n"


def marketplace_payload(rng, orders: pd.DataFrame, items: pd.DataFrame) -> list[dict]:
    """Nested documents, the shape a partner's REST API typically returns."""
    lines = {key: group for key, group in items.groupby("order_id")}
    orders = iso(orders, ["order_date", "shipped_date", "delivered_date"]).assign(updated_at=updated_at(rng, orders))
    payload = []
    for row in orders.astype(object).where(orders.notna(), None).to_dict("records"):
        payload.append(
            {
                "order_id": row["order_id"],
                "buyer": {"customer_id": row["customer_id"]},
                "placed_on": row["order_date"],
                "state": row["status"].upper(),
                "payment": row["payment_method"],
                "fulfilment": {"shipped_on": row["shipped_date"], "delivered_on": row["delivered_date"]},
                "updated_at": row["updated_at"],
                "lines": [
                    {"line": int(x.line_number), "sku": x.product_id, "qty": int(x.quantity),
                     "price": float(x.unit_price), "discount": float(x.discount_pct)}
                    for x in lines[row["order_id"]].itertuples()
                ],
            }
        )  # fmt: skip
    # A few faults on this route too.
    for i, position in enumerate(rng.choice(len(payload), 12, replace=False)):
        if i < 6:
            payload[position]["lines"][0]["qty"] = 0
        else:
            payload[position]["buyer"]["customer_id"] = "CUST-88888"
    return sorted(payload, key=lambda r: (r["updated_at"], r["order_id"]))


def write_sample_files(out: Path = SAMPLE_DIR) -> dict[str, int]:
    rng = np.random.default_rng(SEED)
    (out / "incremental").mkdir(parents=True, exist_ok=True)
    customers, products = make_customers(rng), make_products(rng)
    orders, items = make_orders(rng, customers, products, START, END, N_ORDERS, 100001)

    def channel(name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
        chosen = orders[orders["sales_channel"] == name].reset_index(drop=True)
        return chosen, items[items["order_id"].isin(chosen["order_id"])].reset_index(drop=True)

    # 1. Files: CSV, Excel, JSON
    dirty_customers(rng, customers).to_csv(out / "customers.csv", index=False)
    catalogue = dirty_products(rng, products)
    catalogue["Launch Date"] = pd.to_datetime(catalogue["Launch Date"]).dt.date
    catalogue.to_excel(out / "products.xlsx", index=False, sheet_name="Catalogue")
    web_orders, web_items = channel("web")
    (out / "orders.json").write_text(orders_as_json(dirty_orders(rng, web_orders)), encoding="utf-8")
    dirty_items(rng, web_items).to_csv(out / "order_items.csv", index=False)

    # 2. REST API: served by the demo partner endpoint
    market = marketplace_payload(rng, *channel("marketplace"))
    (out / "marketplace_api_orders.json").write_text(
        "[\n" + ",\n".join(json.dumps(r) for r in market) + "\n]\n", encoding="utf-8"
    )

    # 3. Database: seeded into the point-of-sale tables the pipeline extracts from
    pos_orders, pos_items = channel("store")
    pos_orders = iso(pos_orders, ["order_date"]).drop(columns=["sales_channel", "shipped_date", "delivered_date"])
    pos_orders["updated_at"] = pos_orders["order_date"] + "T" + "20:30:00"
    pos_orders.to_csv(out / "pos_orders.csv", index=False)
    pos_items.to_csv(out / "pos_order_items.csv", index=False)

    # 4. A small December batch, to demonstrate incremental loading:
    #    new orders, plus orders whose status moved on since the first load.
    dec_end = pd.Timestamp("2026-12-20")
    new_orders, new_items = make_orders(rng, customers, products, pd.Timestamp("2026-12-01"), dec_end, 420, 200001)
    new_orders = new_orders[new_orders["sales_channel"] == "web"]
    new_items = new_items[new_items["order_id"].isin(new_orders["order_id"])]
    in_flight = web_orders[web_orders["status"].isin(["processing", "shipped"])].copy()
    in_flight["shipped_date"] = in_flight["shipped_date"].fillna(in_flight["order_date"] + pd.Timedelta(days=2))
    in_flight["delivered_date"] = in_flight["shipped_date"] + pd.Timedelta(days=3)
    in_flight["status"] = "delivered"
    december = iso(pd.concat([in_flight, new_orders]), ["order_date", "shipped_date", "delivered_date"])
    (out / "incremental" / "orders_2026_12.json").write_text(orders_as_json(december), encoding="utf-8")
    new_items.rename(
        columns={"line_number": "line_no", "product_id": "sku", "quantity": "qty", "discount_pct": "discount"}
    ).to_csv(out / "incremental" / "order_items_2026_12.csv", index=False)

    return {
        "customers": len(customers), "products": len(products), "web orders": len(web_orders),
        "web order items": len(web_items), "marketplace orders": len(market), "store orders": len(pos_orders),
        "December orders": len(december),
    }  # fmt: skip


if __name__ == "__main__":
    for name, rows in write_sample_files().items():
        print(f"{name:>20}: {rows:,} clean records")
    print(f"Files written to {SAMPLE_DIR}")
