"""Schema DDL and deterministic baseline seed data for each mock ERP service.

Each service owns its own SQLite file (database-per-service, like a real
microservice estate). Money is stored as integer minor units (cents/paise) and
tax rates as integer basis points so that every computation is exact and
reproducible across runs and platforms.
"""
from __future__ import annotations

SCHEMAS: dict[str, str] = {
    "crm": """
        CREATE TABLE customers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            tax_region TEXT NOT NULL,
            credit_limit_cents INTEGER NOT NULL
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            status TEXT NOT NULL,              -- DRAFT | CONFIRMED | FAILED
            subtotal_cents INTEGER,
            tax_cents INTEGER,
            total_cents INTEGER,
            invoice_id INTEGER,
            reservation_id INTEGER,
            shipment_id INTEGER,
            failure_reason TEXT
        );
        CREATE TABLE order_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES orders(id),
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL CHECK (qty > 0),
            unit_price_cents INTEGER NOT NULL
        );
    """,
    "inventory": """
        CREATE TABLE products (
            sku TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            stock_on_hand INTEGER NOT NULL CHECK (stock_on_hand >= 0),
            warehouse TEXT NOT NULL
        );
        CREATE TABLE reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            status TEXT NOT NULL               -- RESERVED | RELEASED
        );
        CREATE TABLE reservation_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reservation_id INTEGER NOT NULL REFERENCES reservations(id),
            sku TEXT NOT NULL REFERENCES products(sku),
            qty INTEGER NOT NULL
        );
    """,
    "billing": """
        CREATE TABLE tax_rates (
            region TEXT PRIMARY KEY,
            tax_name TEXT NOT NULL,
            rate_bps INTEGER NOT NULL          -- 1800 = 18.00 %
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE,
            customer_id TEXT NOT NULL,
            region TEXT NOT NULL,
            subtotal_cents INTEGER NOT NULL,
            tax_amt_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL               -- ISSUED
        );
        CREATE TABLE invoice_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            line_total_cents INTEGER NOT NULL
        );
    """,
    "fulfillment": """
        CREATE TABLE shipments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE,
            invoice_id INTEGER NOT NULL,
            customer_id TEXT NOT NULL,
            status TEXT NOT NULL               -- READY_TO_SHIP
        );
        CREATE TABLE notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            template TEXT NOT NULL,
            recipient TEXT NOT NULL,
            status TEXT NOT NULL               -- SENT | FAILED
        );
    """,
}

SEED_ROWS: dict[str, dict[str, list[dict]]] = {
    "crm": {
        "customers": [
            {"id": "C001", "name": "Acme Retail Pvt Ltd", "email": "ap@acme.example", "tax_region": "IN-KA", "credit_limit_cents": 50_000_00},
            {"id": "C002", "name": "Globex Distribution", "email": "orders@globex.example", "tax_region": "IN-MH", "credit_limit_cents": 25_000_00},
            {"id": "C003", "name": "Initech Supplies", "email": "buy@initech.example", "tax_region": "US-CA", "credit_limit_cents": 10_000_00},
            {"id": "C004", "name": "Umbrella GmbH", "email": "einkauf@umbrella.example", "tax_region": "DE", "credit_limit_cents": 30_000_00},
            {"id": "C005", "name": "Stark Components", "email": "procure@stark.example", "tax_region": "US-OR", "credit_limit_cents": 5_000_00},
        ]
    },
    "inventory": {
        "products": [
            {"sku": "SKU-1001", "name": "Industrial Bearing 6204", "unit_price_cents": 12_50, "stock_on_hand": 100, "warehouse": "WH-BLR"},
            {"sku": "SKU-1002", "name": "Hydraulic Hose 1/2in", "unit_price_cents": 48_00, "stock_on_hand": 40, "warehouse": "WH-BLR"},
            {"sku": "SKU-1003", "name": "Servo Motor 400W", "unit_price_cents": 315_99, "stock_on_hand": 12, "warehouse": "WH-PNQ"},
            {"sku": "SKU-1004", "name": "PLC Controller S7", "unit_price_cents": 1_249_00, "stock_on_hand": 5, "warehouse": "WH-PNQ"},
            {"sku": "SKU-1005", "name": "Safety Gloves (pair)", "unit_price_cents": 3_75, "stock_on_hand": 0, "warehouse": "WH-BLR"},
        ]
    },
    "billing": {
        "tax_rates": [
            {"region": "IN-KA", "tax_name": "GST", "rate_bps": 1800},
            {"region": "IN-MH", "tax_name": "GST", "rate_bps": 1800},
            {"region": "US-CA", "tax_name": "Sales Tax", "rate_bps": 725},
            {"region": "US-OR", "tax_name": "Sales Tax", "rate_bps": 0},
            {"region": "DE", "tax_name": "VAT", "rate_bps": 1900},
        ]
    },
    "fulfillment": {},
}
