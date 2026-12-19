"""Layout-aware reading: side-by-side party blocks, wrapped table rows, arithmetic rows."""
from app.commercial_invoice import extract_commercial_invoice
from app.extraction import extract_invoice_fields
from app.layout import Word, group_lines, party_blocks, reconstruct


def _words(rows):
    """rows: list of (y, [(x, text), ...]) with 10px-wide characters, 20px line height."""
    out = []
    for y, items in rows:
        for x, text in items:
            for i, token in enumerate(text.split(" ")):
                left = x + sum(len(t) + 1 for t in text.split(" ")[:i]) * 10
                out.append(Word(token, left, y, left + 10 * len(token), y + 20))
    return out


TWO_COLUMN = _words([
    (0, [(0, "Invoice no: 97159829")]),
    (40, [(0, "Date of issue:"), (500, "09/18/2015")]),
    (100, [(0, "Seller:"), (600, "Client:")]),
    (130, [(0, "Bradley-Andrade"), (600, "Castro PLC")]),
    (160, [(0, "9879 Elizabeth Common"), (600, "Unit 9678 Box 9664")]),
    (220, [(0, "Total"), (500, "$ 889,20"), (700, "$ 88,92"), (900, "$ 978,12")]),
])


def test_side_by_side_blocks_are_read_per_column():
    blocks = dict(party_blocks(group_lines(TWO_COLUMN)))
    assert blocks["Seller"][0] == "Bradley-Andrade"
    assert blocks["Client"][0] == "Castro PLC"


def test_reconstructed_text_gives_correct_header_fields():
    fields = extract_invoice_fields(reconstruct(TWO_COLUMN))["fields"]
    assert fields["supplier_name"] == "Bradley-Andrade"
    assert fields["invoice_date"] == "2015-09-18"
    assert (fields["subtotal"], fields["tax"], fields["total"]) == ("889.20", "88.92", "978.12")


TABLE = _words([
    (0, [(0, "No."), (60, "Description"), (500, "Qty"), (580, "UM"), (660, "Net price"), (800, "Net worth"), (940, "VAT [%]"), (1060, "Gross")]),
    (30, [(0, "1."), (60, "Beach Lunch Lounge Striped"), (500, "1,00"), (580, "each"), (660, "16,99"), (800, "16,99"), (940, "10%"), (1060, "18,69")]),
    (55, [(60, "Shirt Dress Large Navy")]),
    (85, [(0, "2."), (60, "Jams World Hawaiian Dress"), (500, "5,00"), (580, "each"), (660, "65,00"), (800, "325,00"), (940, "10%"), (1060, "357,50")]),
    (120, [(0, "SUMMARY")]),
])


def test_wrapped_descriptions_join_their_row_and_columns_are_found_by_arithmetic():
    items = extract_commercial_invoice(reconstruct(TABLE))["line_items"]
    assert len(items) == 2
    first, second = items
    assert "Shirt Dress Large Navy" in first["description"] and first["description"].startswith("Beach")
    assert (first["quantity"], first["unit_price"], first["line_total"]) == ("1", "16.99", "16.99")
    assert (second["quantity"], second["unit_price"], second["line_total"]) == ("5", "65.00", "325.00")
    assert first["unit_of_measure"] == "each"


def test_space_grouped_thousands_in_columns_are_one_number():
    text = ("No.   Description   Qty   UM   Net price   Net worth   VAT [%]   Gross\n"
            "1.   Marble Patio Table Top   3,00   each   1 023,75   3071,25   10%   3 378,37\n"
            "2.   Model 12 345 Lamp   2,00   each   10,00   20,00   10%   22,00\n"
            "SUMMARY")
    items = extract_commercial_invoice(text)["line_items"]
    assert (items[0]["quantity"], items[0]["unit_price"], items[0]["line_total"]) == ("3", "1023.75", "3071.25")
    assert "Model 12 345 Lamp" in items[1]["description"]
    assert "SUMMARY" not in items[1]["description"]
