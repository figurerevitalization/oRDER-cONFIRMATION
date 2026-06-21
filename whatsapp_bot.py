import json
import time
import re
import sys
import asyncio
import os
import io
from datetime import datetime, timedelta

# Fix for Windows encoding issues with emojis in console
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
from shopify_scraper import fetch_order_details
from whatsapp_sender import send_whatsapp_messages

# ─────────────────────────────────────────────────────────────────────────────
#  CONFIGURATION
# ─────────────────────────────────────────────────────────────────────────────
MESSAGES_FILE = os.path.join(os.path.dirname(__file__), "messages.json")
# Delay between the ACTS of sending (after message is clicked)
DELAY_BETWEEN_MESSAGES = 2   # seconds
CLOSE_BROWSER_AFTER    = True

# 🧪 TEST MODE SETTINGS
# Set TEST_MODE = False when you are ready to send to real customers!
TEST_MODE   = False
TEST_NUMBER = "+917449692809"

# ─────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────────────────────────────────────
def clear():
    os.system("cls" if os.name == "nt" else "clear")


def banner():
    clear()
    print("=" * 58)
    print("   📱  WhatsApp Auto Messenger Bot  📱")
    if TEST_MODE:
        print("   🧪  [ TESTING MODE ACTIVE - REDIRECTING TO YOU ]")
    print("=" * 58)
    print()


def expand_id_range(start_id: str, end_id: str) -> list:
    """
    Expands a range between two IDs if they share a common prefix/suffix.
    Example: '20x3' and '20x9' -> ['20x3', '20x4', ..., '20x9']
    """
    def get_parts(s):
        matches = list(re.finditer(r'\d+', s))
        if not matches: return None, None, None
        last_m = matches[-1]
        return s[:last_m.start()], last_m.group(), s[last_m.end():]

    pre_s, num_s, suf_s = get_parts(start_id)
    pre_e, num_e, suf_e = get_parts(end_id)
    
    if pre_s is not None and pre_s == pre_e and suf_s == suf_e:
        try:
            s_val = int(num_s)
            e_val = int(num_e)
            if s_val < e_val:
                expanded = []
                width = len(num_s) if num_s.startswith('0') else 0
                for v in range(s_val, e_val + 1):
                    v_str = str(v).zfill(width)
                    expanded.append(f"{pre_s}{v_str}{suf_s}")
                return expanded
        except ValueError:
            pass
            
    return [start_id, end_id]


def parse_input_to_ids(raw_input: str) -> list:
    """
    Parses complex input strings into a clean list of Order IDs.
    Handles ranges like '20x3 - 20x9' or '1001-1005'.
    """
    # Normalize: replace commas with spaces
    normalized = raw_input.replace(",", " ")
    
    # Split by spaces but preserve sequence for range detection
    tokens = [t.strip() for t in normalized.split() if t.strip()]
    
    result = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        
        # Check if the token itself is a range like "1001-1005"
        if "-" in token and token != "-":
            parts = token.split("-")
            if len(parts) == 2 and parts[0] and parts[1]:
                result.extend(expand_id_range(parts[0], parts[1]))
                i += 1
                continue
        
        # Check if it's a range like "20x3 - 20x9" (split across tokens)
        if i + 2 < len(tokens) and tokens[i+1] == "-":
            result.extend(expand_id_range(tokens[i], tokens[i+2]))
            i += 3
            continue
            
        result.append(token)
        i += 1
        
    # Ensure all start with # and deduplicate
    final_ids = []
    seen = set()
    for oid in result:
        clean_id = oid if oid.startswith("#") else "#" + oid
        if clean_id not in seen:
            final_ids.append(clean_id)
            seen.add(clean_id)
            
    return final_ids


def load_templates() -> list:
    """Load message templates from messages.json."""
    if not os.path.exists(MESSAGES_FILE):
        print(f"❌  '{MESSAGES_FILE}' not found! Make sure messages.json is in the same folder.")
        sys.exit(1)
    with open(MESSAGES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("templates", [])


def display_templates(templates: list):
    """Print all available message templates."""
    print("  Available Message Templates:")
    print("  " + "-" * 54)
    for t in templates:
        # Name already contains [N] prefix from messages.json
        print(f"  {t['name']}")
        print(f"      {t['description']}")
        print()
    print("  " + "-" * 54)


def get_order_ids(multiple: bool = False) -> str:
    """Ask user for Order ID(s) and ensure they start with #."""
    print("─" * 58)
    if multiple:
        print("🆔  Enter all Order IDs (space separated or ranges like 20x3-20x9):")
        print("    Example: 1912 1913 or 101-105")
    else:
        print("🆔  Enter the Order ID:")
    print("─" * 58)

    raw_input = input("  ➤ ID(s): ").strip()
    processed = parse_input_to_ids(raw_input)

    # Return as comma-separated string
    return ", ".join(processed)


def get_phone_number(default_number: str = None) -> str:
    """Ask user for a WhatsApp phone number with country code."""
    print("\n" + "─" * 58)
    print("📞  Enter the WhatsApp number (with country code)")
    if default_number:
        print(f"    (Fetched from Shopify: {default_number})")
    print("    Example: +919876543210 or 919876543210")
    print("─" * 58)
    while True:
        prompt = "  ➤ Number"
        if default_number:
            prompt += f" [Default: {default_number}]"
        prompt += ": "

        number = input(prompt).strip().replace(" ", "").replace("-", "")

        # Use default if empty
        if not number and default_number:
            number = default_number

        # Add '+' if missing
        if not number.startswith("+"):
            number = "+" + number

        # Basic validation: +<digits> and total length 7–15
        if re.fullmatch(r"\+\d{7,15}", number):
            return number
        print("  ⚠️  Invalid format. Please enter a valid number with country code.\n")


def get_template_choice(templates: list) -> dict:
    """Ask user to pick a template by ID."""
    ids = [str(t["id"]) for t in templates]
    print("─" * 58)
    print("🔢  Choose a template number from the list above:")
    print("─" * 58)
    while True:
        choice = input("  ➤ Template ID: ").strip()
        if choice in ids:
            return next(t for t in templates if str(t["id"]) == choice)
        print(f"  ⚠️  Please enter a valid ID ({', '.join(ids)}).\n")


def fill_placeholders(template: dict, initial_values: dict = None) -> list:
    """
    If the template is dynamic, prompt the user for each placeholder
    value and return a new list of messages with values substituted.
    Otherwise return the original messages unchanged.
    """
    messages = list(template["messages"])  # copy
    values = dict(initial_values) if initial_values else {}

    if not template.get("dynamic", False):
        return messages

    placeholders = template.get("placeholders", [])
    if not placeholders:
        return messages

    # Identify which placeholders still need input
    needed = [ph for ph in placeholders if ph["key"] not in values]

    if needed:
        print()
        print("─" * 58)
        print("  ✏️   This template needs a few more details:")
        print("─" * 58)

        for ph in needed:
            key     = ph["key"]
            label   = ph["label"]
            example = ph.get("example", "")
            prompt  = f"  ➤ {label}"
            if example:
                prompt += f" (e.g. {example})"
            prompt += ": "
            while True:
                val = input(prompt).strip()
                if val:
                    values[key] = val
                    break
                print(f"    ⚠️  {label} cannot be empty.")

    # Substitute placeholders in every message
    resolved = []
    for msg in messages:
        for k, v in values.items():
            msg = msg.replace("{" + k + "}", v)
        resolved.append(msg)

    if needed:
        print()
        print("  ✅  Details saved. Preview below.")
    return resolved


def confirm_send(number: str, template: dict, resolved_messages: list) -> bool:
    """Show a summary and ask for confirmation before sending."""
    print()
    print("=" * 58)
    print("  ✅  CONFIRMATION")
    print("=" * 58)
    print(f"  📞  Number   : {number}")
    print(f"  📄  Template : {template['name']}")
    print(f"  💬  Messages : {len(resolved_messages)} messages will be sent")
    print()
    print("  Messages to be sent (in order):")
    for i, msg in enumerate(resolved_messages, 1):
        # Show first line only, truncated
        first_line = msg.split("\n")[0]
        display = first_line if len(first_line) <= 55 else first_line[:52] + "..."
        print(f"   {i}. {display}")
    print()
    print("─" * 58)
    print("  ⚠️  WhatsApp Web will open in your browser.")
    print("  ⚠️  Make sure WhatsApp Web is already logged in.")
    print("─" * 58)
    ans = input("  ▶  Send now? (yes / no): ").strip().lower()
    return ans in ("yes", "y")


def send_messages(number: str, messages: list):
    """Send messages using the Playwright sender."""
    try:
        asyncio.run(send_whatsapp_messages(
            phone_number   = number,
            messages       = messages,
            delay_between  = DELAY_BETWEEN_MESSAGES
        ))
        print("\n" + "=" * 58)
        print("  🎉  All messages sent successfully!")
        print("=" * 58)
    except Exception as e:
        print(f"\n  ❌  Critical error during message delivery: {e}")


# ─────────────────────────────────────────────────────────────────────────────
#  HELPER: Build initial_values + resolved messages for ONE order
# ─────────────────────────────────────────────────────────────────────────────
def _build_single_order_values(details: dict) -> dict:
    """
    Given a Shopify `details` dict for ONE order, returns an initial_values
    dict ready for fill_placeholders() with the missed-call single-order
    template (template id 4).
    """
    today = datetime.now()
    raw_order_date = details.get("order_date", "")

    # Delivery date = order_date + 15 days (fallback: today + 15)
    try:
        parsed = datetime.strptime(raw_order_date.split(" at ")[0].strip(), "%B %d, %Y")
        delivery_date = (parsed + timedelta(days=15)).strftime("%B %d, %Y")
    except Exception:
        delivery_date = (today + timedelta(days=15)).strftime("%B %d, %Y")

    return {
        "name":          details.get("name", "Customer"),
        "order_id":      details.get("order_id", ""),
        "amount":        details.get("amount", ""),
        "address":       details.get("address", ""),
        "order_date":    raw_order_date,
        "current_date":  today.strftime("%B %d, %Y"),
        "delivery_date": delivery_date,
    }


# ─────────────────────────────────────────────────────────────────────────────
#  FLOW: Send missed-call+single-order to MULTIPLE SEPARATE CUSTOMERS
# ─────────────────────────────────────────────────────────────────────────────
def run_multi_customer_missed_call(templates: list):
    """
    Template 5 flow:
      1. Ask user for N order IDs (one per customer).
      2. Fetch each from Shopify.
      3. For each customer, fill the missed-call single-order template (id 4)
         and send a separate WhatsApp sequence.
    """
    # Find template 4 (missed call + single order)
    missed_call_template = next(
        (t for t in templates if t["id"] == 4), None
    )
    if not missed_call_template:
        print("❌  Template 4 (Missed Call + Single Order) not found in messages.json!")
        return

    print()
    print("=" * 58)
    print("  📵🔁  MULTI-CUSTOMER MISSED CALL BATCH MODE")
    print("=" * 58)
    print("  Enter one Order ID per customer (space or comma separated).")
    print("  Each customer will receive a SEPARATE WhatsApp message sequence.")
    print("─" * 58)
    raw_input = input("  ➤ Order IDs: ").strip()
    order_ids = parse_input_to_ids(raw_input)

    if not order_ids:
        print("  ⚠️  No order IDs entered. Exiting.")
        return

    print(f"\n  ✅  {len(order_ids)} order(s) entered: {', '.join(order_ids)}")
    print()

    # Fetch all orders from Shopify (retries automatically until success)
    fetched = []
    for oid in order_ids:
        print(f"  Fetching details for {oid}...")
        details = asyncio.run(fetch_order_details(oid))
        fetched.append(details)
        print(f"      + {details.get('name')} | {details.get('phone')} | {details.get('amount')}")

    print()
    print("─" * 58)
    print(f"  📋  Ready to send to {len(fetched)} customer(s):")
    for d in fetched:
        print(f"      • {d.get('order_id')}  →  {d.get('name')}  |  {d.get('phone')}")
    print("─" * 58)
    confirm = input("  ▶  Proceed and send to ALL customers? (yes / no): ").strip().lower()
    if confirm not in ("yes", "y"):
        print("  ↩️  Cancelled.")
        return

    # Loop: send one WhatsApp session per customer
    total = len(fetched)
    for idx, details in enumerate(fetched, 1):
        name   = details.get("name", "Customer")
        phone  = details.get("phone", "")
        oid    = details.get("order_id", "")

        print()
        print("=" * 58)
        print(f"  👤  [{idx}/{total}] Sending to: {name}  ({phone})  —  {oid}")
        print("=" * 58)

        if not phone or not re.fullmatch(r"\+?\d{7,15}", phone):
            print(f"  ⚠️  Phone number '{phone}' looks invalid. Enter manually:")
            phone = get_phone_number(default_number=phone if phone else None)

        initial_values = _build_single_order_values(details)
        resolved_messages = fill_placeholders(missed_call_template, initial_values)

        target_number = TEST_NUMBER if TEST_MODE else phone
        if TEST_MODE:
            print(f"  🧪  [TEST MODE] Redirecting to {TEST_NUMBER}")

        send_messages(target_number, resolved_messages)
        print(f"  ✅  Done with {name}.")

        # Small buffer between customers to avoid WhatsApp rate limits
        if idx < total:
            pause = 5
            print(f"  ⏳  Waiting {pause}s before next customer...")
            time.sleep(pause)

    print()
    print("=" * 58)
    print(f"  🎉  Batch complete! Sent to {total} customer(s).")
    print("=" * 58)

# ─────────────────────────────────────────────────────────────────────────────
#  FLOW: Send direct single-order confirmation to MULTIPLE SEPARATE CUSTOMERS
# ─────────────────────────────────────────────────────────────────────────────
def run_direct_multi_customer(templates: list):
    """
    Template 6 flow:
      1. Ask user for N order IDs (one per customer).
      2. Fetch each from Shopify.
      3. For each customer, fill the direct single-order template (id 2)
         and send a separate WhatsApp sequence.
    """
    # Find template 2 (direct single-order confirmation)
    direct_template = next(
        (t for t in templates if t["id"] == 2), None
    )
    if not direct_template:
        print("\u274c  Template 2 (Direct Single Order) not found in messages.json!")
        return

    print()
    print("=" * 58)
    print("  \U0001f4e6\U0001f501  DIRECT MULTI-CUSTOMER BATCH MODE")
    print("=" * 58)
    print("  Enter one Order ID per customer (space or comma separated).")
    print("  Each customer will receive a SEPARATE WhatsApp message sequence.")
    print("\u2500" * 58)
    raw_input = input("  \u27a4 Order IDs: ").strip()
    order_ids = parse_input_to_ids(raw_input)

    if not order_ids:
        print("  \u26a0\ufe0f  No order IDs entered. Exiting.")
        return

    print(f"\n  \u2705  {len(order_ids)} order(s) entered: {', '.join(order_ids)}")
    print()

    # Fetch all orders from Shopify (retries automatically until success)
    fetched = []
    for oid in order_ids:
        print(f"  Fetching details for {oid}...")
        details = asyncio.run(fetch_order_details(oid))
        fetched.append(details)
        print(f"      + {details.get('name')} | {details.get('phone')} | {details.get('amount')}")

    print()
    print("\u2500" * 58)
    print(f"  \U0001f4cb  Ready to send to {len(fetched)} customer(s):")
    for d in fetched:
        print(f"      \u2022 {d.get('order_id')}  \u2192  {d.get('name')}  |  {d.get('phone')}")
    print("\u2500" * 58)
    confirm = input("  \u25b6  Proceed and send to ALL customers? (yes / no): ").strip().lower()
    if confirm not in ("yes", "y"):
        print("  \u21a9\ufe0f  Cancelled.")
        return

    # Loop: send one WhatsApp session per customer
    total = len(fetched)
    for idx, details in enumerate(fetched, 1):
        name  = details.get("name", "Customer")
        phone = details.get("phone", "")
        oid   = details.get("order_id", "")

        print()
        print("=" * 58)
        print(f"  \U0001f464  [{idx}/{total}] Sending to: {name}  ({phone})  \u2014  {oid}")
        print("=" * 58)

        if not phone or not re.fullmatch(r"\+?\d{7,15}", phone):
            print(f"  \u26a0\ufe0f  Phone number '{phone}' looks invalid. Enter manually:")
            phone = get_phone_number(default_number=phone if phone else None)

        initial_values = _build_single_order_values(details)
        resolved_messages = fill_placeholders(direct_template, initial_values)

        target_number = TEST_NUMBER if TEST_MODE else phone
        if TEST_MODE:
            print(f"  \U0001f9ea  [TEST MODE] Redirecting to {TEST_NUMBER}")

        send_messages(target_number, resolved_messages)
        print(f"  \u2705  Done with {name}.")

        # Small buffer between customers to avoid WhatsApp rate limits
        if idx < total:
            pause = 5
            print(f"  \u23f3  Waiting {pause}s before next customer...")
            time.sleep(pause)

    print()
    print("=" * 58)
    print(f"  🎉  Batch complete! Sent to {total} customer(s).")
    print("=" * 58)

# ─────────────────────────────────────────────────────────────────────────────
#  FLOW: Send review collection to MULTIPLE SEPARATE CUSTOMERS
# ─────────────────────────────────────────────────────────────────────────────
def run_review_multi_customer(templates: list):
    """
    Template 8 flow:
      1. Ask user for N order IDs (one per customer).
      2. Fetch each from Shopify.
      3. For each customer, fill the review single-order template (id 7)
         and send a separate WhatsApp sequence.
    """
    # Find template 7 (review collection)
    review_template = next(
        (t for t in templates if t["id"] == 7), None
    )
    if not review_template:
        print("❌  Template 7 (Review Collection) not found in messages.json!")
        return

    print()
    print("=" * 58)
    print("  ⭐🔁  REVIEW COLLECTION BATCH MODE")
    print("=" * 58)
    print("  Enter one Order ID per customer (space or comma separated).")
    print("  Each customer will receive a SEPARATE WhatsApp message sequence.")
    print("─" * 58)
    raw_input = input("  ➤ Order IDs: ").strip()
    order_ids = parse_input_to_ids(raw_input)

    if not order_ids:
        print("  ⚠️  No order IDs entered. Exiting.")
        return

    print(f"\n  ✅  {len(order_ids)} order(s) entered: {', '.join(order_ids)}")
    print()

    # Fetch all orders from Shopify (retries automatically until success)
    fetched = []
    for oid in order_ids:
        print(f"  Fetching details for {oid}...")
        details = asyncio.run(fetch_order_details(oid))
        fetched.append(details)
        print(f"      + {details.get('name')} | {details.get('phone')} | {details.get('amount')}")

    print()
    print("─" * 58)
    print(f"  📋  Ready to send to {len(fetched)} customer(s):")
    for d in fetched:
        print(f"      • {d.get('order_id')}  →  {d.get('name')}  |  {d.get('phone')}")
    print("─" * 58)
    confirm = input("  ▶  Proceed and send to ALL customers? (yes / no): ").strip().lower()
    if confirm not in ("yes", "y"):
        print("  ↩️  Cancelled.")
        return

    # Group by phone number to consolidate multiple orders for the same customer
    grouped = {}
    for d in fetched:
        phone = d.get("phone", "")
        ph_digits = re.sub(r"\D", "", phone) if phone else "unknown"
        if ph_digits not in grouped:
            grouped[ph_digits] = []
        grouped[ph_digits].append(d)

    consolidated_fetched = []
    for ph_key, orders in grouped.items():
        if len(orders) == 1:
            consolidated_fetched.append({
                "name": orders[0].get("name", "Customer"),
                "phone": orders[0].get("phone", ""),
                "order_id": orders[0].get("order_id", ""),
                "initial_values": _build_single_order_values(orders[0])
            })
        else:
            total_val = 0.0
            itemized = []
            for d in orders:
                itemized.append(f"   • {d.get('order_id')}: {d.get('amount')}")
                try:
                    val = re.sub(r"[^\d.]", "", d.get("amount", "0").replace(",", ""))
                    if val: total_val += float(val)
                except: pass
            
            details_summary = "\n".join(itemized)
            formatted_total = f"₹{total_val:,.2f}"
            
            today = datetime.now()
            raw_d = orders[0].get("order_date", "")
            delivery_date = (today + timedelta(days=15)).strftime("%B %d, %Y")
            try:
               parsed = datetime.strptime(raw_d.split(" at ")[0].strip(), "%B %d, %Y")
               delivery_date = (parsed + timedelta(days=15)).strftime("%B %d, %Y")
            except: pass

            consolidated_fetched.append({
                "name": orders[0].get("name", "Customer"),
                "phone": orders[0].get("phone", ""),
                "order_id": ", ".join([d['order_id'] for d in orders]),
                "initial_values": {
                    "name":            orders[0].get("name", "Customer"),
                    "order_id":        ", ".join([d['order_id'] for d in orders]),
                    "amount":          formatted_total,
                    "details_summary": details_summary,
                    "address":         orders[0].get("address", ""),
                    "order_date":      raw_d,
                    "current_date":    today.strftime("%B %d, %Y"),
                    "delivery_date":   delivery_date,
                }
            })

    # Loop: send one WhatsApp session per customer
    total = len(consolidated_fetched)
    for idx, c_item in enumerate(consolidated_fetched, 1):
        name   = c_item["name"]
        phone  = c_item["phone"]
        oid    = c_item["order_id"]

        print()
        print("=" * 58)
        print(f"  👤  [{idx}/{total}] Sending to: {name}  ({phone})  —  {oid}")
        print("=" * 58)

        if not phone or not re.fullmatch(r"\+?\d{7,15}", phone):
            print(f"  ⚠️  Phone number '{phone}' looks invalid. Enter manually:")
            phone = get_phone_number(default_number=phone if phone else None)

        resolved_messages = fill_placeholders(review_template, c_item["initial_values"])

        target_number = TEST_NUMBER if TEST_MODE else phone
        if TEST_MODE:
            print(f"  🧪  [TEST MODE] Redirecting to {TEST_NUMBER}")

        send_messages(target_number, resolved_messages)
        print(f"  ✅  Done with {name}.")

        # Small buffer between customers to avoid WhatsApp rate limits
        if idx < total:
            pause = 5
            print(f"  ⏳  Waiting {pause}s before next customer...")
            time.sleep(pause)

    print()
    print("=" * 58)
    print(f"  🎉  Batch complete! Sent to {total} customer(s).")
    print("=" * 58)


def main():
    banner()

    # 1. Load templates and get Choice first
    templates = load_templates()
    if not templates:
        print("❌  No templates found in messages.json.")
        sys.exit(1)

    display_templates(templates)
    template = get_template_choice(templates)

    # ── SPECIAL CASE: Multi-customer batch modes ─────────────────────────────
    if template.get("_multi_customer"):
        mode = template.get("_mode", "missed_call")
        if mode == "direct":
            run_direct_multi_customer(templates)
        elif mode == "review":
            run_review_multi_customer(templates)
        else:
            run_multi_customer_missed_call(templates)
        print()
        input("  Press Enter to exit...")
        return

    # ── NORMAL FLOW ──────────────────────────────────────────────────────────
    # 2. Get Order ID(s)
    print()
    is_multiple = template.get("multiple", False)
    order_ids_str = get_order_ids(multiple=is_multiple)

    # Use the FIRST ID for Shopify fetching
    primary_id = order_ids_str.split(",")[0].strip()

    # 3. AUTO-FETCH from Shopify
    print()

    # Base dates (fallback to today if order date can't be parsed)
    today = datetime.now()

    initial_values = {
        "order_id":      order_ids_str,
        "current_date":  today.strftime("%B %d, %Y"),
        "delivery_date": (today + timedelta(days=15)).strftime("%B %d, %Y")  # fallback
    }
    number = None

    # Handle Multiple vs Single Fetching
    order_id_list = [id.strip() for id in order_ids_str.split(",") if id.strip()]

    # Fetch all orders from Shopify (retries automatically until success)
    all_details = []
    for oid in order_id_list:
        print(f"  Fetching details for {oid}...")
        details = asyncio.run(fetch_order_details(oid))
        all_details.append(details)

    if all_details:
        # 1. Name: Use the first one found
        primary_name = all_details[0].get("name", "Customer")

        # 2. Total Amount: Sum them up
        total_val = 0.0
        currency_symbol = "₹"
        for d in all_details:
            amt_str = d.get("amount", "0")
            try:
                num_only = re.sub(r"[^\d.]", "", amt_str.replace(",", ""))
                if num_only:
                    total_val += float(num_only)
            except Exception:
                pass

        # 3. Formatted Summary and List
        itemized_list = []
        for d in all_details:
            itemized_list.append(f"   • {d.get('order_id')}: {d.get('amount')}")

        details_summary = "\n".join(itemized_list)
        formatted_total = f"{currency_symbol}{total_val:,.2f}"

        print(f"✅  Successfully aggregated {len(all_details)} order(s) for {primary_name}!")
        print(f"💰  Total Amount: {formatted_total}")

        # Update initial values
        initial_values["name"]            = primary_name
        initial_values["amount"]          = formatted_total
        initial_values["details_summary"] = details_summary
        initial_values["address"]         = all_details[0].get("address", "Not Found")
        raw_order_date                    = all_details[0].get("order_date", "")
        initial_values["order_date"]      = raw_order_date

        # Recalculate delivery_date from ORDER DATE (not today)
        try:
            parsed_order_date = datetime.strptime(raw_order_date.split(" at ")[0].strip(), "%B %d, %Y")
            delivery_date = parsed_order_date + timedelta(days=15)
            initial_values["delivery_date"] = delivery_date.strftime("%B %d, %Y")
            print(f"📅  Delivery Estimate: {initial_values['delivery_date']} (Order Date + 15 days)")
        except Exception:
            pass  # keep the today+15 fallback

        # Auto-set the phone number from the first order
        number = all_details[0].get("phone")
        if number:
            print(f"📞  Phone Number: {number} (Auto-fetched)")
    else:
        print("⚠️  Failed to fetch from Shopify. Switching to manual input...")
        number = get_phone_number()

    # 4. Fill remaining placeholders
    resolved_messages = fill_placeholders(template, initial_values)

    # 5. Send
    target_number = number
    if TEST_MODE:
        target_number = TEST_NUMBER
        print(f"\n🧪  [TEST MODE] Messages will be redirected to: {TEST_NUMBER}")
        print(f"    (The target {number} will be ignored for this run)")

    # Directly send without asking for confirmation
    send_messages(target_number, resolved_messages)

    print()
    input("  Press Enter to exit...")


if __name__ == "__main__":
    main()
