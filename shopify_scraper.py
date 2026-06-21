import asyncio
import re
import os
import sys
import io
from playwright.async_api import async_playwright

# Fix for Windows encoding issues with emojis in console
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

SHOPIFY_ORDERS_URL = "https://admin.shopify.com/store/cw0j8b-h6/orders"
RETRY_DELAY_SECONDS = 5

async def _do_fetch(order_ids: str | list[str], headless: bool = False, log_func=None, page=None) -> dict | list[dict] | None:
    import json

    def local_log(msg):
        if log_func:
            log_func(msg)
        print(msg)

    is_batch = isinstance(order_ids, list)
    ids_list = order_ids if is_batch else [order_ids]
    # Format all IDs
    ids_list = [(oid if oid.startswith("#") else "#" + oid) for oid in ids_list]

    p_mgr = None
    browser_context = None
    is_external_page = page is not None

    if not is_external_page:
        p_mgr = await async_playwright().start()
        user_data_dir = os.path.join(os.path.dirname(__file__), "browser_session")

        browser_context = await p_mgr.chromium.launch_persistent_context(
            user_data_dir,
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox"
            ],
            ignore_default_args=["--enable-automation"],
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )

        page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()

    try:
        current_url = page.url
        if "orders" not in current_url:
            local_log(f"🌐  Navigating to Shopify Orders...")
            await page.goto(SHOPIFY_ORDERS_URL, wait_until="load", timeout=60000)
            local_log("⏳  Waiting 15 seconds for page & Sidekick to load...")
            await asyncio.sleep(15)

        # Ensure Sidekick is open
        local_log("🤖  Ensuring Sidekick is open...")
        sidekick_btn = page.locator("button[name='sidekickButton']").first
        if not await sidekick_btn.is_visible(timeout=15000):
            local_log("❌  Sidekick toggle button not found on page.")
            return None
            
        expanded = await sidekick_btn.get_attribute("aria-expanded")
        if expanded != "true":
            local_log("🖱️  Sidekick is closed. Clicking button to open...")
            await sidekick_btn.click()
            await asyncio.sleep(5)
            
        # Try to clean up the conversation if "New conversation" is available
        try:
            new_conv_btn = page.locator("button:has-text('New conversation')").first
            if await new_conv_btn.is_visible(timeout=2000):
                local_log("🧹  Clearing conversation (New conversation)...")
                await new_conv_btn.click()
                await asyncio.sleep(2)
        except Exception as e:
            local_log(f"⚠️  Could not click New conversation: {e}")

        # Locate Sidekick Message Input
        input_box = page.locator("textarea[name='sidekickMessage']").first
        if not await input_box.is_visible(timeout=5000):
            local_log("❌  Could not find Sidekick input box.")
            return None

        # Send Prompt
        formatted_ids = ", ".join(ids_list)
        local_log(f"💬  Sending query to Sidekick for Orders: {formatted_ids}...")
        prompt = (
            f"Extract details for orders: {formatted_ids}. "
            f"If the phone number is missing from the contact information, please scrape/extract it from the shipping details/address. "
            f"Return a single JSON list of objects, each object containing keys: \"customer_name\", \"phone\", \"amount\", \"date\", \"address\", \"order_id\"."
        )
        
        await input_box.click()
        await asyncio.sleep(0.5)
        await input_box.fill(prompt)
        await asyncio.sleep(0.5)
        await page.keyboard.press("Enter")
        
        # Poll for response
        local_log("⏳  Waiting for Sidekick response (up to 30s)...")
        
        close_btn = page.locator("button[aria-label='Close Sidekick']").first
        sidebar = close_btn.locator("xpath=..").locator("xpath=..").locator("xpath=..").locator("xpath=..").locator("xpath=..").locator("xpath=..").locator("xpath=..")
        
        def parse_json_list_from_text(text: str, target_ids: list[str]) -> list[dict] | None:
            valid_blocks = []
            for i in range(len(text)):
                if text[i] == '[':
                    for j in range(i + 1, len(text) + 1):
                        if text[j-1] == ']':
                            try:
                                data = json.loads(text[i:j])
                                if isinstance(data, list) and len(data) > 0:
                                    valid_items = []
                                    for item in data:
                                        if isinstance(item, dict) and "customer_name" in item and "order_id" in item:
                                            ret_id = str(item.get("order_id") or "").replace("#", "").strip()
                                            target_norms = [tid.replace("#", "").strip() for tid in target_ids]
                                            if ret_id in target_norms:
                                                valid_items.append(item)
                                    if len(valid_items) > 0:
                                        valid_blocks.append(valid_items)
                            except json.JSONDecodeError:
                                continue
            if valid_blocks:
                return valid_blocks[-1]
            return None

        data_list = None
        for step in range(30):
            await asyncio.sleep(1)
            try:
                sidebar_text = await sidebar.inner_text()
                data_list = parse_json_list_from_text(sidebar_text, ids_list)
                if data_list:
                    local_log("✅  Valid JSON response received from Sidekick!")
                    break
            except Exception as e:
                continue
                
        if not data_list:
            local_log("❌  Failed to get a valid JSON response from Sidekick.")
            return None

        # Normalize and Format
        results = []
        for data in data_list:
            customer_name = data.get("customer_name") or "Not Found"
            phone = data.get("phone") or "Not Found"
            amount = data.get("amount") or "Not Found"
            order_date = data.get("date") or "Not Found"
            address = data.get("address") or "Not Found"
            ret_order_id = data.get("order_id") or "Not Found"

            # Apply phone normalization to match original scraper logic
            if phone != "Not Found" and phone is not None:
                phone = re.sub(r"[^\d+]", "", phone)
                if phone.startswith("0") and len(phone) > 10:
                    phone = phone[1:]
                if len(phone) == 10 and not phone.startswith("+"):
                    phone = "+91" + phone
                elif len(phone) == 12 and phone.startswith("91"):
                    phone = "+" + phone
                elif phone.startswith("+"):
                    if not phone.startswith("+91") and len(phone) > 12:
                        match = re.search(r"(\d{10})$", phone)
                        if match:
                            phone = "+91" + match.group(1)
            else:
                phone = "Not Found"

            results.append({
                "name":       customer_name,
                "phone":      phone,
                "amount":     amount,
                "order_date": order_date,
                "address":     address,
                "order_id":   ret_order_id
            })

        local_log(f"✅  Fetched {len(results)} orders successfully!")
        
        if is_batch:
            return results
        else:
            return results[0] if results else None

    except Exception as e:
        local_log(f"❌  Error fetching from Shopify Sidekick: {str(e)}")
        return None

    finally:
        if not is_external_page:
            if browser_context:
                await browser_context.close()
            if p_mgr:
                await p_mgr.stop()


async def fetch_order_details(order_id: str | list[str], max_retries: int = 0, headless: bool = False, log_func=None, page=None) -> dict | list[dict]:
    """
    Fetch order details from Shopify with unlimited patient retries.
    Accepts a single order ID or a list of order IDs.
    """
    is_batch = isinstance(order_id, list)
    
    if not is_batch:
        if not order_id.startswith("#"):
            order_id = "#" + order_id
    else:
        order_id = [(oid if oid.startswith("#") else "#" + oid) for oid in order_id]

    attempt = 0
    while True:
        attempt += 1
        if attempt > 1:
            msg = f"  🔄  Retry attempt {attempt} for {order_id}..."
            if log_func: log_func(msg)
            print(msg)

        result = await _do_fetch(order_id, headless=headless, log_func=log_func, page=page)

        if result is not None:
            return result

        # Check max_retries limit (0 = unlimited)
        if max_retries > 0 and attempt >= max_retries:
            print(f"  ⛔  Gave up fetching {order_id} after {attempt} attempt(s).")
            # Return a placeholder
            if is_batch:
                return [
                    {
                        "name":       "FETCH_FAILED",
                        "phone":      "",
                        "amount":     "?",
                        "order_date": "",
                        "address":    "",
                        "order_id":   oid
                    } for oid in order_id
                ]
            else:
                return {
                    "name":       "FETCH_FAILED",
                    "phone":      "",
                    "amount":     "?",
                    "order_date": "",
                    "address":    "",
                    "order_id":   order_id
                }

        print(f"  ⏳  Waiting {RETRY_DELAY_SECONDS}s before retrying...")
        await asyncio.sleep(RETRY_DELAY_SECONDS)


if __name__ == "__main__":
    test_id = input("Enter Order ID(s) to test fetch (comma separated for batch): ")
    if "," in test_id:
        test_ids = [t.strip() for t in test_id.split(",") if t.strip()]
        print(asyncio.run(fetch_order_details(test_ids)))
    else:
        print(asyncio.run(fetch_order_details(test_id)))

