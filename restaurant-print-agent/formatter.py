import datetime
import textwrap
from typing import Any, Dict, List, Tuple

# Standard ESC/POS Control Byte Constants
ESC = b"\x1b"
GS = b"\x1d"

INIT = ESC + b"@"  # Reset and initialize printer
ALIGN_LEFT = ESC + b"a\x00"  # Left justification
ALIGN_CENTER = ESC + b"a\x01"  # Centered text
ALIGN_RIGHT = ESC + b"a\x02"  # Right justification

BOLD_ON = ESC + b"E\x01"  # Bold text enabled
BOLD_OFF = ESC + b"E\x00"  # Bold text disabled

TXT_NORMAL = GS + b"!\x00"  # Standard font size
TXT_DOUBLE_HEIGHT = GS + b"!\x01"  # 2x height
TXT_DOUBLE_WIDTH = GS + b"!\x10"  # 2x width
TXT_TITLE = GS + b"!\x11"  # 2x height + 2x width

FEED_3 = b"\n\n\n"  # Feed paper 3 lines
CUT_PAPER = GS + b"VA\x03"  # Partial cut with 3-dot feed


def _get_columns(width_mm: int) -> int:
    """Returns character width of line based on thermal paper roll size."""
    return 32 if width_mm == 58 else 48


def _line_sep(width: int, char: str = "=") -> bytes:
    return (char * width + "\n").encode("latin1", errors="replace")


def _fmt_amount(val: Any) -> str:
    """Formats amount cleanly: 1380.00 -> 1380, 1380.50 -> 1380.50"""
    try:
        f = float(str(val).replace(",", "").strip())
        return str(int(f)) if f.is_integer() else f"{f:.2f}"
    except Exception:
        return str(val)


def _clean_text(s: str) -> str:
    """Strips non-ASCII characters and emojis that thermal printers cannot render."""
    if not s:
        return ""
    return "".join(c for c in s if ord(c) < 128).strip()


def _clean_field(val: Any) -> str:
    """Normalizes optional string fields and filters out null-like placeholders."""
    if val is None:
        return ""
    text = _clean_text(str(val))
    if text.lower() in ("none", "null", "n/a"):
        return ""
    return text


def _resolve_bill_config(order: Dict[str, Any]) -> Tuple[str, str]:
    """Extracts (bill_title, bill_footer) with 'CallEatMandu' fallback when unconfigured."""
    bill_config = order.get("bill_print_config") or {}
    bill_title = _clean_text(str(bill_config.get("bill_title") or "")).strip()
    bill_footer = _clean_text(str(bill_config.get("bill_footer") or "")).strip()
    return (bill_title if bill_title else "CallEatMandu", bill_footer)


def _wrap_prefixed_lines(prefix: str, text: str, width: int) -> List[str]:
    """Wraps text with a leading label and aligns continuation lines under the text."""
    avail = max(8, width - len(prefix))
    lines = textwrap.wrap(text, width=avail) or [text]
    indent = " " * len(prefix)
    result = [f"{prefix}{lines[0]}\n"]
    for cont in lines[1:]:
        result.append(f"{indent}{cont}\n")
    return result


def _format_bill_date(created_at: str) -> str:
    """Formats ISO datetime string into '09 Dec 2026, 03:08 am'."""
    if not created_at:
        return ""
    try:
        dt = datetime.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return f"{dt.strftime('%d %b %Y, %I:%M ')}{dt.strftime('%p').lower()}"
    except Exception:
        return created_at.replace("T", " ")[:16]


def _two_cols(left: str, right: str, width: int) -> str:
    """Formats two text columns justified left and right to fill line width."""
    left = str(left)
    right = str(right)
    gap = width - len(left) - len(right)
    if gap < 0:
        left = left[: max(0, width - len(right) - 1)] + " "
        gap = 0
    return left + (" " * max(gap, 0)) + right + "\n"


def _three_cols(col1: str, col2: str, col3: str, width: int) -> str:
    """Formats three columns: Item name (left), Qty (middle), Total (right)."""
    # Allocate: qty = 5 cols, total = 9 cols, item = remaining
    c2 = str(col2).center(5)
    c3 = str(col3).rjust(9)
    item_width = width - len(c2) - len(c3)
    c1 = str(col1)
    if len(c1) > item_width:
        c1 = c1[: item_width - 1] + " "
    else:
        c1 = c1.ljust(item_width)
    return c1 + c2 + c3 + "\n"


def format_kot(order: Dict[str, Any], width_mm: int = 80) -> bytes:
    """
    Formats a Kitchen Order Ticket (KOT) as raw ESC/POS printer bytes.
    KOT focuses strictly on kitchen requirements: Order #, Order Type, Item Qty, and Notes.
    Omits payment / pricing details.
    """
    width = _get_columns(width_mm)
    buf = bytearray()

    order_num = str(order.get("order_number", "N/A"))
    order_type = str(order.get("order_type", "DELIVERY")).upper()
    created_at = str(order.get("created_at", ""))
    notes = str(
        order.get("special_note")
        or order.get("notes")
        or order.get("kitchen_notes")
        or ""
    ).strip()

    # Branch and customer info
    branch_name = (
        str(
            order.get("branch_name")
            or (order.get("branch") or {}).get("name", "")
            or order.get("restaurant_name", "")
            or "RESTAURANT"
        )
        .strip()
        .upper()
    )
    customer = order.get("customer") or {}
    cust_name = str(
        (customer.get("name") if isinstance(customer, dict) else None)
        or order.get("customer_name")
        or ""
    ).strip()
    if cust_name.lower() in ("none", "null"):
        cust_name = ""

    cust_phone = str(
        (customer.get("phone") if isinstance(customer, dict) else None)
        or order.get("phone_number")
        or ""
    ).strip()
    if cust_phone.lower() in ("none", "null"):
        cust_phone = ""

    # Time parts
    time_str = ""
    if created_at:
        time_str = created_at.replace("T", " ")[11:16]  # HH:MM

    # ── Initialize ────────────────────────────────────────────────
    buf.extend(INIT)

    # ── Header: "** KITCHEN TICKET **" ───────────────────────────
    buf.extend(ALIGN_CENTER)
    buf.extend(_line_sep(width, "-"))

    # App name / bill title from config (falls back to "CallEatMandu")
    header_text, _ = _resolve_bill_config(order)
    buf.extend(BOLD_ON + header_text.encode("latin1", "replace") + b"\n" + BOLD_OFF)

    # Kitchen ticket title — reduced from TXT_TITLE to double height (cleaner, not stretched)
    buf.extend(
        BOLD_ON + TXT_DOUBLE_HEIGHT + b"** KITCHEN TICKET **\n" + TXT_NORMAL + BOLD_OFF
    )

    # Branch name below header (bold, centered)
    buf.extend(BOLD_ON + branch_name.encode("latin1", "replace") + b"\n" + BOLD_OFF)

    buf.extend(_line_sep(width, "-"))

    # ── Order meta row: "Order: #xxx | Time: HH:MM | Type: DINE" ─
    buf.extend(ALIGN_LEFT)
    buf.extend(f"Order: #{order_num}\n".encode("latin1", "replace"))

    if time_str:
        row = _two_cols(f"Time: {time_str}", f"Type: {order_type}", width)
        buf.extend(row.encode("latin1", "replace"))
    else:
        buf.extend(f"Type: {order_type}\n".encode("latin1", "replace"))

    buf.extend(_line_sep(width, "-"))

    # ── CUSTOMER section (only print if name or phone exists) ──────
    if cust_name or cust_phone:
        buf.extend(ALIGN_LEFT)
        buf.extend(BOLD_ON + b"CUSTOMER\n" + BOLD_OFF)
        if cust_name:
            buf.extend(f"  Name : {cust_name}\n".encode("latin1", "replace"))
        if cust_phone:
            buf.extend(f"  Phone: {cust_phone}\n".encode("latin1", "replace"))
        buf.extend(_line_sep(width, "-"))

    # ── ITEMS section ─────────────────────────────────────────────
    items = order.get("items", [])
    buf.extend(
        BOLD_ON + f"ITEMS ({len(items)})\n".encode("latin1", "replace") + BOLD_OFF
    )
    buf.extend(_line_sep(width, "-"))

    for idx, item in enumerate(items):
        name = _clean_text(
            str(item.get("product_name") or item.get("name", "Unknown Item"))
        )
        qty = item.get("quantity", 1)
        item_note = _clean_text(
            str(item.get("notes", "") or item.get("special_note", ""))
        )

        # Product name LEFT, quantity RIGHT in standard bold font
        buf.extend(BOLD_ON)
        row_text = _two_cols(name, f"x{qty}", width)
        buf.extend(row_text.encode("latin1", "replace"))
        buf.extend(BOLD_OFF)

        # Extras (selected add-ons) — normal size, indented
        extras = item.get("selected_extras", [])
        for extra in extras:
            extra_name = _clean_text(str(extra.get("extra_name", "")))
            extra_price = extra.get("additional_price", 0)
            if extra_name:
                price_val = _fmt_amount(extra_price)
                if extra_price and float(str(extra_price).replace(",", "")) > 0:
                    buf.extend(
                        f"  + {extra_name} (+{price_val})\n".encode("latin1", "replace")
                    )
                else:
                    buf.extend(f"  + {extra_name}\n".encode("latin1", "replace"))

        if item_note:
            buf.extend(f"  * {item_note}\n".encode("latin1", "replace"))

        # Clean vertical spacing between items
        if idx < len(items) - 1:
            buf.extend(b"\n")

    buf.extend(_line_sep(width, "-"))

    # ── Special Instructions / Notes ──────────────────────────────
    if notes:
        buf.extend(b"\n")
        buf.extend(BOLD_ON + b"Special Instructions:\n" + BOLD_OFF)
        buf.extend(notes.encode("latin1", "replace") + b"\n")
        buf.extend(_line_sep(width, "-"))

    # ── Footer: "Printed at: HH:MM:SS" ───────────────────────────
    buf.extend(ALIGN_CENTER)
    printed_at = datetime.datetime.now().strftime("%H:%M:%S")
    buf.extend(f"Printed at: {printed_at}\n".encode("latin1", "replace"))
    buf.extend(_line_sep(width, "-"))

    buf.extend(FEED_3)
    buf.extend(CUT_PAPER)

    return bytes(buf)


def format_bill(order: Dict[str, Any], width_mm: int = 80) -> bytes:
    """
    Formats a Customer Bill / Receipt as raw ESC/POS printer bytes.
    Layout: centered title/branch/address, order number & date, customer details,
    item list ('{qty}x {name}' + 'Rs {amount}'), financial summary, CODE128 barcode,
    and configurable footer (defaulting to CallEatMandu when unconfigured).
    """
    width = _get_columns(width_mm)
    buf = bytearray()

    # ── Extract fields ────────────────────────────────────────────
    branch_obj = order.get("branch") if isinstance(order.get("branch"), dict) else {}
    branch_name = _clean_field(
        order.get("branch_name")
        or branch_obj.get("name")
        or order.get("restaurant_name")
    )
    branch_address = (
        _clean_field(order.get("branch_address") or branch_obj.get("address"))
        or "Kathmandu, Nepal"
    )

    order_num = str(order.get("order_number", "N/A")).lstrip("#")
    barcode_num = str(order.get("barcode_number", "")).strip()
    if not barcode_num:
        clean_digits = "".join(filter(str.isdigit, order_num))
        barcode_num = clean_digits if clean_digits else order_num

    created_at = str(order.get("created_at", ""))
    special_note = _clean_field(order.get("special_note") or order.get("notes"))

    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    cust_name = _clean_field(customer.get("name") or order.get("customer_name"))
    cust_phone = _clean_field(customer.get("phone") or order.get("phone_number"))
    cust_address = _clean_field(
        customer.get("address")
        or order.get("delivery_location")
        or order.get("address")
    )

    subtotal = order.get("subtotal", "0")
    delivery_fee = order.get("delivery_fee", "0")
    discount = order.get("discount_amount") or order.get("discount", "0")
    total = order.get("total_amount") or order.get("total", "0")

    date_str = _format_bill_date(created_at)
    header_text, bill_footer = _resolve_bill_config(order)

    # ── Initialize printer ────────────────────────────────────────
    buf.extend(INIT)

    # ── Header: Title, Branch, Location ───────────────────────────
    buf.extend(ALIGN_CENTER)
    title_style = TXT_TITLE if len(header_text) <= (width // 2) else TXT_DOUBLE_HEIGHT
    buf.extend(
        BOLD_ON
        + title_style
        + header_text.encode("latin1", "replace")
        + b"\n"
        + TXT_NORMAL
        + BOLD_OFF
    )
    if branch_name:
        branch_style = (
            TXT_TITLE if len(branch_name) <= (width // 2) else TXT_DOUBLE_HEIGHT
        )
        buf.extend(
            BOLD_ON
            + branch_style
            + branch_name.encode("latin1", "replace")
            + b"\n"
            + TXT_NORMAL
            + BOLD_OFF
        )
    buf.extend(f"{branch_address}\n".encode("latin1", "replace"))
    buf.extend(_line_sep(width, "-"))

    # ── Order meta ────────────────────────────────────────────────
    buf.extend(ALIGN_LEFT)
    buf.extend(
        b"Order: "
        + BOLD_ON
        + TXT_DOUBLE_HEIGHT
        + f"#{order_num}\n".encode("latin1", "replace")
        + TXT_NORMAL
        + BOLD_OFF
    )
    if date_str:
        buf.extend(f"Date: {date_str}\n".encode("latin1", "replace"))
    buf.extend(_line_sep(width, "-"))

    # ── Customer Details ──────────────────────────────────────────
    if cust_name or cust_phone or cust_address:
        buf.extend(BOLD_ON + b"CUSTOMER DETAILS\n" + BOLD_OFF)
        if cust_name:
            for line in _wrap_prefixed_lines("Name: ", cust_name, width):
                buf.extend(line.encode("latin1", "replace"))
        if cust_phone:
            for line in _wrap_prefixed_lines("Phone: ", cust_phone, width):
                buf.extend(line.encode("latin1", "replace"))
        if cust_address:
            for line in _wrap_prefixed_lines("Address: ", cust_address, width):
                buf.extend(line.encode("latin1", "replace"))
        buf.extend(_line_sep(width, "-"))

    # ── Items Section ─────────────────────────────────────────────
    items = order.get("items", [])
    buf.extend(
        BOLD_ON + f"ITEMS ({len(items)})\n".encode("latin1", "replace") + BOLD_OFF
    )

    for item in items:
        name = _clean_text(str(item.get("product_name") or item.get("name", "Item")))
        qty = item.get("quantity", 1)
        item_total = (
            item.get("subtotal") or item.get("total") or item.get("unit_price", 0)
        )
        price_col = f"Rs {_fmt_amount(item_total)}"

        prefix = f"{qty}x "
        max_left = max(8, width - len(price_col) - 2)
        name_width = max(8, max_left - len(prefix))
        wrapped_name = textwrap.wrap(name, width=name_width) or [name]

        buf.extend(
            _two_cols(f"{prefix}{wrapped_name[0]}", price_col, width).encode(
                "latin1", "replace"
            )
        )
        indent = " " * len(prefix)
        for cont in wrapped_name[1:]:
            buf.extend(f"{indent}{cont}\n".encode("latin1", "replace"))

        # Extras (add-ons)
        extras = item.get("selected_extras", [])
        for extra in extras:
            extra_name = _clean_text(str(extra.get("extra_name", "")))
            extra_price = extra.get("additional_price", 0)
            if extra_name:
                price_val = _fmt_amount(extra_price)
                try:
                    extra_num = float(str(extra_price).replace(",", ""))
                except Exception:
                    extra_num = 0.0
                if extra_num > 0:
                    buf.extend(
                        _two_cols(
                            f"{indent}+ {extra_name}", f"+Rs {price_val}", width
                        ).encode("latin1", "replace")
                    )
                else:
                    buf.extend(f"{indent}+ {extra_name}\n".encode("latin1", "replace"))

        # Item-level note
        item_note = _clean_field(item.get("notes") or item.get("special_note"))
        if item_note:
            for line in _wrap_prefixed_lines(f"{indent}* ", item_note, width):
                buf.extend(line.encode("latin1", "replace"))

    buf.extend(_line_sep(width, "-"))

    # ── Subtotal and Financial Breakdown ──────────────────────────
    buf.extend(
        _two_cols("Subtotal", f"Rs {_fmt_amount(subtotal)}", width).encode(
            "latin1", "replace"
        )
    )

    try:
        del_fee_num = float(str(delivery_fee).replace(",", ""))
    except Exception:
        del_fee_num = 0.0
    if del_fee_num > 0:
        buf.extend(
            _two_cols("Delivery Fee", f"Rs {_fmt_amount(delivery_fee)}", width).encode(
                "latin1", "replace"
            )
        )

    try:
        disc_num = float(str(discount).replace(",", ""))
    except Exception:
        disc_num = 0.0
    if disc_num > 0:
        buf.extend(
            _two_cols("Discount", f"-Rs {_fmt_amount(discount)}", width).encode(
                "latin1", "replace"
            )
        )

    # ── Special note ──────────────────────────────────────────────
    if special_note:
        buf.extend(BOLD_ON + b"Note:\n" + BOLD_OFF)
        for line in _wrap_prefixed_lines("  ", special_note, width):
            buf.extend(line.encode("latin1", "replace"))

    buf.extend(_line_sep(width, "_"))

    # ── TOTAL ─────────────────────────────────────────────────────
    total_str = f"Rs {_fmt_amount(total)}"
    buf.extend(BOLD_ON)
    if len("TOTAL") + len(total_str) + 1 <= (width // 2):
        buf.extend(TXT_TITLE)
        buf.extend(
            _two_cols("TOTAL", total_str, width // 2).encode("latin1", "replace")
        )
    else:
        buf.extend(TXT_DOUBLE_HEIGHT)
        buf.extend(_two_cols("TOTAL", total_str, width).encode("latin1", "replace"))
    buf.extend(TXT_NORMAL + BOLD_OFF)
    buf.extend(_line_sep(width, "-"))

    # ── Barcode ───────────────────────────────────────────────────
    if barcode_num:
        buf.extend(ALIGN_CENTER)
        # Set barcode height: 60 dots
        buf.extend(GS + b"h" + bytes([60]))
        # Barcode module width: 2 (narrow)
        buf.extend(GS + b"w" + bytes([2]))
        # HRI font: Font A (0)
        buf.extend(GS + b"f" + bytes([0]))
        # Print HRI text below barcode (2)
        buf.extend(GS + b"H" + bytes([2]))

        clean_barcode = "".join(c for c in barcode_num if c.isalnum() or c in "-_")
        if clean_barcode:
            # CODE128 Function B (m=73) with Code Set B prefix '{B'
            code128_data = b"{B" + clean_barcode.encode("ascii", "replace")
            buf.extend(GS + b"k" + bytes([73, len(code128_data)]) + code128_data)
            buf.extend(b"\n")

    # ── Footer ────────────────────────────────────────────────────
    buf.extend(ALIGN_CENTER)
    if bill_footer:
        for raw_line in bill_footer.splitlines():
            for wrapped_line in textwrap.wrap(raw_line, width=width) or [""]:
                buf.extend((wrapped_line + "\n").encode("latin1", "replace"))
    else:
        buf.extend(b"Thank you for ordering from\n")
        footer_brand = f"{header_text} {branch_name}!" if branch_name else f"{header_text}!"
        for wrapped_line in textwrap.wrap(footer_brand, width=width) or [footer_brand]:
            buf.extend((wrapped_line + "\n").encode("latin1", "replace"))

    buf.extend(FEED_3)
    buf.extend(CUT_PAPER)

    return bytes(buf)


def format_test(branch_id: Any, printer_name: str, width_mm: int = 80) -> bytes:
    """Generates a diagnostic self-test printout to confirm printer operation."""
    width = _get_columns(width_mm)
    buf = bytearray()

    buf.extend(INIT)
    buf.extend(ALIGN_CENTER)
    buf.extend(_line_sep(width, "="))
    buf.extend(
        BOLD_ON + TXT_TITLE + b"RESTAURANT PRINT AGENT\n" + TXT_NORMAL + BOLD_OFF
    )
    buf.extend(_line_sep(width, "="))
    buf.extend(b"\n")

    buf.extend(BOLD_ON + b"Printer Test Successful\n\n" + BOLD_OFF)

    buf.extend(ALIGN_LEFT)
    buf.extend(_two_cols("Branch:", str(branch_id), width).encode("latin1", "replace"))
    buf.extend(
        _two_cols("Printer:", str(printer_name), width).encode("latin1", "replace")
    )
    buf.extend(
        _two_cols("Paper Width:", f"{width_mm}mm ({width} cols)", width).encode(
            "latin1", "replace"
        )
    )

    buf.extend(_line_sep(width, "="))
    buf.extend(FEED_3)
    buf.extend(CUT_PAPER)

    return bytes(buf)
