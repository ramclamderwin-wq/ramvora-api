"""A "Total Bottle Deposit" (or discount, coupons, items) line is never the receipt total."""
from app.extraction import extract_invoice_fields

RECEIPT = """CORNER MARKET
12 Main Street
SALE TRANSACTION
COCONUT WATER $3.99
JUICE SHOT GINGER $1.99
Bottle Deposit $0.05
ORANGES $5.99
Total Bottle Deposit $0.10
Items in Transaction: 3
Balance to pay $12.02
VISA $12.02
12-22-2026 16:00
"""


def test_a_bottle_deposit_total_is_not_the_receipt_total():
    fields = extract_invoice_fields(RECEIPT)["fields"]
    assert fields["total"] == "12.02"


def test_a_discount_or_coupon_total_is_not_the_receipt_total():
    text = RECEIPT.replace("Total Bottle Deposit $0.10", "Total Coupons $0.50").replace("Bottle Deposit $0.05\n", "")
    assert extract_invoice_fields(text)["fields"]["total"] == "12.02"
