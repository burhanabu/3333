"""Creates two sample workbooks in ./sample (plain values - LocalSheets does not calculate formulas)."""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

OUT = Path(__file__).resolve().parent.parent / "sample"
OUT.mkdir(exist_ok=True)
HEAD_FILL = PatternFill("solid", start_color="D9E1F2", end_color="D9E1F2")


def style_header(ws, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(name="Arial", bold=True)
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="center")
    for c, w in enumerate([22, 14, 14, 14, 18][:ncols], start=1):
        ws.column_dimensions[chr(64 + c)].width = w


def rashan_data():
    wb = Workbook()
    items = [("Flour (kg)", 120), ("Rice (kg)", 150), ("Sugar (kg)", 90), ("Cooking oil (L)", 200), ("Lentils (kg)", 110)]
    for i, month in enumerate(["January", "February", "March"]):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = month
        ws.append(["Item", "Unit price", "Quantity", "Total"])
        for j, (name, price) in enumerate(items):
            qty = 10 + i * 3 + j * 2
            ws.append([name, price, qty, price * qty])
        style_header(ws, 4)
    return wb


def customer_data():
    wb = Workbook()
    ws = wb.active
    ws.title = "Customers"
    ws.append(["Customer", "City", "Phone", "Notes"])
    for row in [("Ali Traders", "Lahore", "0300123456", "Weekly order"), ("Sara Store", "Karachi", "0321765432", ""),
                ("Noor Mart", "Multan", "0345987654", "Prefers cash")]:
        ws.append(row)
    style_header(ws, 4)
    ws = wb.create_sheet("Payments")
    ws.append(["Customer", "Date", "Amount", "Method"])
    for row in [("Ali Traders", "2026-01-05", 15000, "Cash"), ("Sara Store", "2026-01-09", 8200.5, "Bank"),
                ("Noor Mart", "2026-02-02", 4300, "Cash")]:
        ws.append(row)
    style_header(ws, 4)
    ws = wb.create_sheet("Contacts")
    ws.append(["Name", "Role", "Phone"])
    for row in [("Ahmed", "Owner", "0300111222"), ("Bilal", "Accountant", "0300333444")]:
        ws.append(row)
    style_header(ws, 3)
    return wb


if __name__ == "__main__":
    rashan_data().save(OUT / "Rashan Data.xlsx")
    customer_data().save(OUT / "Customer Data.xlsx")
    print("Created:", *(p.name for p in OUT.glob("*.xlsx")))
