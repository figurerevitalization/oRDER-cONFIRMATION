import sys
import os
import asyncio
import io

# Fix for Windows encoding issues with emojis in console
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
from fastapi import FastAPI, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from sse_starlette.sse import EventSourceResponse
from pydantic import BaseModel
import datetime
import re

# IMPORTANT: Fix for Playwright NotImplementedError on Windows
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import builtins

# Add parent to path to import python files
sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import whatsapp_bot
from shopify_scraper import fetch_order_details
from whatsapp_sender import send_whatsapp_messages

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global state
global_log_cache = []
exceptions_cache = [] # List of {order_id, reason, details}
pending_review_cache = [] # List of pending items to review
is_automation_running = False
stop_requested = False
status_lock = asyncio.Lock()
active_browser_context = None
active_p_mgr = None

def sync_log(message):
    timestamp = datetime.datetime.now().strftime("%H:%M:%S")
    # Store for UI (always keep full unicode)
    global_log_cache.append(message)
    # Print for console
    try:
        sys.__stdout__.write(f"[{timestamp}] {message}\n")
        sys.__stdout__.flush()
    except UnicodeEncodeError:
        # Fallback for Windows consoles that don't support UTF-8
        safe_message = message.encode('ascii', 'replace').decode('ascii')
        sys.__stdout__.write(f"[{timestamp}] {safe_message}\n")
        sys.__stdout__.flush()

class StartPayload(BaseModel):
    order_ids: str
    template_id: int
    delay: float
    headless: bool
    retry: bool
    test_mode: bool = False
    manual_phone: str = "" # Optional override

def bot_execution_task(payload: StartPayload):
    """
    Runs in a background THREAD to isolate the event loop from Uvicorn.
    """
    async def run_internal():
        try:
            sync_log(f"🚀 Initializing API Bot Engine...")
            
            # Determine effective test mode
            effective_test_mode = payload.test_mode or getattr(whatsapp_bot, 'TEST_MODE', False)
            if effective_test_mode:
                sync_log(f"🧪 WARNING: TEST MODE ACTIVE. Redirecting to {whatsapp_bot.TEST_NUMBER}")
                
            templates = whatsapp_bot.load_templates()
            original_template = next((t for t in templates if t["id"] == payload.template_id), None)
            
            if not original_template:
                sync_log(f"❌ Error: Template {payload.template_id} not found.")
                return

            # Determine template category
            orig_tid = payload.template_id
            if orig_tid in (1, 4, 5):
                category = "missed_call"
                sync_log(f"🔄 Processing Missed-Call category templates...")
            elif orig_tid in (2, 3, 6):
                category = "direct"
                sync_log(f"🔄 Processing Direct-Confirmation category templates...")
            else:
                category = "review"
                sync_log(f"🔄 Processing Review Collection category templates...")

            order_ids = whatsapp_bot.parse_input_to_ids(payload.order_ids)
            sync_log(f"✅ Parsed {len(order_ids)} IDs.")

            # Check for stop
            if stop_requested:
                sync_log("🛑 Automation stop requested by user.")
                return

            # 1. Fetch Loop
            all_details = []
            
            from playwright.async_api import async_playwright
            
            p_mgr = None
            browser_context = None
            page = None
            
            try:
                p_mgr = await async_playwright().start()
                base_dir = os.path.dirname(os.path.dirname(__file__))
                user_data_dir = os.path.join(base_dir, "browser_session")
                
                browser_context = await p_mgr.chromium.launch_persistent_context(
                    user_data_dir,
                    headless=payload.headless,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox"
                    ],
                    ignore_default_args=["--enable-automation"],
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
                )
                page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()

                sync_log(f"🔍 Fetching details for {len(order_ids)} orders from Shopify via Sidekick...")
                try:
                    results = await fetch_order_details(order_ids, max_retries=2, headless=payload.headless, log_func=sync_log, page=page)
                    # results is a list of details.
                    results_map = {}
                    if isinstance(results, list):
                        for item in results:
                            oid = item.get("order_id")
                            if oid:
                                norm_id = oid.replace("#", "").strip()
                                results_map[norm_id] = item
                    elif isinstance(results, dict):
                        oid = results.get("order_id")
                        if oid:
                            norm_id = oid.replace("#", "").strip()
                            results_map[norm_id] = results

                    # Now, process each requested order id from order_ids
                    for oid in order_ids:
                        norm_oid = oid.replace("#", "").strip()
                        details = results_map.get(norm_oid)
                        
                        if details and details.get("name") != "FETCH_FAILED":
                            # Manual phone override for single-order mode
                            if payload.manual_phone and len(order_ids) == 1:
                                clean = re.sub(r"[^\d+]", "", payload.manual_phone)
                                if len(clean) == 10 and not clean.startswith("+"):
                                    clean = "+91" + clean
                                elif len(clean) == 12 and clean.startswith("91"):
                                    clean = "+" + clean
                                details["phone"] = clean
                                sync_log(f"    📱 Manual phone override applied: {clean}")
                                all_details.append(details)
                            elif details.get("phone") == "Not Found" or details.get("phone") == "":
                                sync_log(f"    ⚠️  Skipping {oid}: Phone number Not Found.")
                                exceptions_cache.append({"order_id": oid, "reason": "phone_missing", "details": details})
                            else:
                                all_details.append(details)
                        else:
                            # Fallback: if the batch query missed this order, or it failed, we can try to fetch it individually!
                            sync_log(f"    ⚠️ Order {oid} not found in batch response. Attempting individual fallback fetch...")
                            try:
                                details = await fetch_order_details(oid, max_retries=1, headless=payload.headless, log_func=sync_log, page=page)
                                if details and details.get("name") != "FETCH_FAILED":
                                    if payload.manual_phone and len(order_ids) == 1:
                                        clean = re.sub(r"[^\d+]", "", payload.manual_phone)
                                        if len(clean) == 10 and not clean.startswith("+"):
                                            clean = "+91" + clean
                                        elif len(clean) == 12 and clean.startswith("91"):
                                            clean = "+" + clean
                                        details["phone"] = clean
                                        all_details.append(details)
                                    elif details.get("phone") == "Not Found" or details.get("phone") == "":
                                        sync_log(f"    ⚠️  Skipping {oid}: Phone number Not Found.")
                                        exceptions_cache.append({"order_id": oid, "reason": "phone_missing", "details": details})
                                    else:
                                        all_details.append(details)
                                else:
                                    sync_log(f"    ⚠️ Failed fallback fetch for {oid}.")
                                    exceptions_cache.append({"order_id": oid, "reason": "fetch_failed", "details": {"order_id": oid}})
                            except Exception as fallback_err:
                                sync_log(f"    ❌ Fallback scraper error for {oid}: {str(fallback_err)}")
                                exceptions_cache.append({"order_id": oid, "reason": "fetch_failed", "details": {"order_id": oid}})
                except Exception as e:
                    sync_log(f"    ❌ Batch scraper error: {str(e)}. Attempting individual fallback fetch for all orders...")
                    # Fallback for all orders
                    for oid in order_ids:
                        if stop_requested:
                            sync_log("🛑 Stopping during fetch...")
                            return
                        sync_log(f"🔍 Fetching {oid} from Shopify (individual fallback)...")
                        try:
                            details = await fetch_order_details(oid, max_retries=2, headless=payload.headless, log_func=sync_log, page=page)
                            if details and details.get("name") != "FETCH_FAILED":
                                if payload.manual_phone and len(order_ids) == 1:
                                    clean = re.sub(r"[^\d+]", "", payload.manual_phone)
                                    if len(clean) == 10 and not clean.startswith("+"):
                                        clean = "+91" + clean
                                    elif len(clean) == 12 and clean.startswith("91"):
                                        clean = "+" + clean
                                    details["phone"] = clean
                                    all_details.append(details)
                                elif details.get("phone") == "Not Found" or details.get("phone") == "":
                                    sync_log(f"    ⚠️  Skipping {oid}: Phone number Not Found.")
                                    exceptions_cache.append({"order_id": oid, "reason": "phone_missing", "details": details})
                                else:
                                    all_details.append(details)
                            else:
                                sync_log(f"    ⚠️ Failed to fetch {oid}.")
                                exceptions_cache.append({"order_id": oid, "reason": "fetch_failed", "details": {"order_id": oid}})
                        except Exception as inner_e:
                            sync_log(f"    ❌ Scraper error for {oid}: {str(inner_e)}")
            finally:
                if browser_context:
                    await browser_context.close()
                if p_mgr:
                    await p_mgr.stop()

            if not all_details:
                sync_log(f"❌ No valid details to process. Aborting.")
                return

            if stop_requested:
                sync_log("🛑 Stopping before processing...")
                return

            # 2. Process & Queue for Review (Grouped & Consolidated by Customer Phone)
            global pending_review_cache

            grouped_by_phone = {}
            for d in all_details:
                ph_digits = re.sub(r"\D", "", d.get("phone", ""))
                if ph_digits not in grouped_by_phone:
                    grouped_by_phone[ph_digits] = []
                grouped_by_phone[ph_digits].append(d)

            sync_log(f"📦 Grouped orders into {len(grouped_by_phone)} unique customer(s).")

            for phone_key, orders in grouped_by_phone.items():
                primary_phone = orders[0].get("phone", "")
                target_phone = whatsapp_bot.TEST_NUMBER if effective_test_mode else primary_phone
                
                # Select correct template based on order count and category
                if len(orders) == 1:
                    if category == "missed_call":
                        exec_template_id = 4
                    elif category == "direct":
                        exec_template_id = 2
                    else:
                        exec_template_id = 7
                else:
                    if category == "missed_call":
                        exec_template_id = 1
                    elif category == "direct":
                        exec_template_id = 3
                    else:
                        exec_template_id = 7
                
                exec_template = next((t for t in templates if t["id"] == exec_template_id), None)
                if not exec_template:
                    exec_template = original_template

                if len(orders) == 1:
                    d = orders[0]
                    initial_values = whatsapp_bot._build_single_order_values(d)
                    resolved = whatsapp_bot.fill_placeholders(exec_template, initial_values)
                    
                    pending_review_cache.append({
                        "batch_id": "single_" + d.get('order_id'),
                        "order_id_display": d.get("order_id"),
                        "customer_name": initial_values["name"],
                        "fetched_phone": target_phone,
                        "template_id": exec_template["id"],
                        "delay": payload.delay,
                        "headless": payload.headless,
                        "resolved_message": resolved,
                        "original_details": [d]
                    })
                else:
                    # Consolidate multiple orders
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
                    
                    today = datetime.datetime.now()
                    raw_d = orders[0].get("order_date", "")
                    delivery_date = (today + datetime.timedelta(days=15)).strftime("%B %d, %Y")
                    try:
                       parsed = datetime.datetime.strptime(raw_d.split(" at ")[0].strip(), "%B %d, %Y")
                       delivery_date = (parsed + datetime.timedelta(days=15)).strftime("%B %d, %Y")
                    except: pass

                    initial_values = {
                        "name":            orders[0].get("name", "Customer"),
                        "order_id":        ", ".join([d['order_id'] for d in orders]),
                        "amount":          formatted_total,
                        "details_summary": details_summary,
                        "address":         orders[0].get("address", ""),
                        "order_date":      raw_d,
                        "current_date":    today.strftime("%B %d, %Y"),
                        "delivery_date":   delivery_date,
                    }
                    
                    resolved = whatsapp_bot.fill_placeholders(exec_template, initial_values)
                    
                    pending_review_cache.append({
                        "batch_id": "batch_" + orders[0].get('order_id'),
                        "order_id_display": initial_values["order_id"],
                        "customer_name": initial_values["name"],
                        "fetched_phone": target_phone,
                        "template_id": exec_template["id"],
                        "delay": payload.delay,
                        "headless": payload.headless,
                        "resolved_message": resolved,
                        "original_details": orders
                    })
            
            sync_log(f"\n✅ Fetch complete! Waiting for user review.")

        except Exception as e:
            sync_log(f"🧨 Engine Critical Failure: {str(e)}")
        finally:
            global is_automation_running
            is_automation_running = False

    # Start the isolated loop
    asyncio.run(run_flow_with_retry(run_internal))

async def run_flow_with_retry(coro_func):
    # This just wraps the call for asyncio.run friendliness
    await coro_func()

class ImportPayload(BaseModel):
    json_data: str
    template_id: int
    delay: float
    headless: bool
    test_mode: bool = False

@app.post("/api/import-json")
async def import_json(payload: ImportPayload):
    global pending_review_cache, exceptions_cache
    
    try:
        import json
        raw_data = json.loads(payload.json_data)
        
        if isinstance(raw_data, dict):
            raw_list = [raw_data]
        elif isinstance(raw_data, list):
            raw_list = raw_data
        else:
            return {"status": "error", "message": "Pasted content is not a valid JSON object or list"}

        # Validate that items look like order objects
        valid_items = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            customer_name = item.get("customer_name") or item.get("name") or "Customer"
            phone = item.get("phone") or ""
            amount = item.get("amount") or "?"
            order_date = item.get("date") or item.get("order_date") or ""
            address = item.get("address") or ""
            order_id = item.get("order_id") or "Unknown"
            
            if order_date:
                try:
                    import datetime as dt_mod
                    dt_str = str(order_date).strip()
                    dt_obj = None
                    if "T" in dt_str:
                        dt_obj = dt_mod.datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                    else:
                        match = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", dt_str)
                        if match:
                            dt_obj = dt_mod.datetime.strptime(dt_str, "%Y-%m-%d")
                    
                    if dt_obj:
                        order_date = dt_obj.strftime("%B %d, %Y at %I:%M %p")
                except:
                    pass

            if phone:
                phone = re.sub(r"[^\d+]", "", str(phone))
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
                phone = ""

            valid_items.append({
                "name": customer_name,
                "phone": phone,
                "amount": amount,
                "order_date": order_date,
                "address": address,
                "order_id": order_id
            })

        if not valid_items:
            return {"status": "error", "message": "No valid order details found in the pasted JSON"}

        execution_template = None
        templates = whatsapp_bot.load_templates()
        for t in templates:
            if t["id"] == payload.template_id:
                execution_template = t
                break
        if not execution_template:
            execution_template = templates[0]

        # Determine template category
        orig_tid = payload.template_id
        if orig_tid in (1, 4, 5):
            category = "missed_call"
        elif orig_tid in (2, 3, 6):
            category = "direct"
        else:
            category = "review"

        effective_test_mode = payload.test_mode or whatsapp_bot.TEST_MODE

        all_details = []
        for d in valid_items:
            oid = d["order_id"]
            if not d["phone"] or d["phone"] == "Not Found" or d["phone"] == "":
                exceptions_cache.append({
                    "order_id": oid,
                    "reason": "phone_missing",
                    "details": d
                })
            else:
                all_details.append(d)

        if not all_details:
            return {
                "status": "warning", 
                "message": "All imported orders had missing phone numbers. Check the Correction panel."
            }

        grouped_by_phone = {}
        for d in all_details:
            ph_digits = re.sub(r"\D", "", d.get("phone", ""))
            if ph_digits not in grouped_by_phone:
                grouped_by_phone[ph_digits] = []
            grouped_by_phone[ph_digits].append(d)

        for phone_key, orders in grouped_by_phone.items():
            primary_phone = orders[0].get("phone", "")
            target_phone = whatsapp_bot.TEST_NUMBER if effective_test_mode else primary_phone
            
            # Select correct template based on order count and category
            if len(orders) == 1:
                if category == "missed_call":
                    exec_template_id = 4
                elif category == "direct":
                    exec_template_id = 2
                else:
                    exec_template_id = 7
            else:
                if category == "missed_call":
                    exec_template_id = 1
                elif category == "direct":
                    exec_template_id = 3
                else:
                    exec_template_id = 7
            
            exec_template = next((t for t in templates if t["id"] == exec_template_id), None)
            if not exec_template:
                exec_template = execution_template

            if len(orders) == 1:
                d = orders[0]
                initial_values = whatsapp_bot._build_single_order_values(d)
                resolved = whatsapp_bot.fill_placeholders(exec_template, initial_values)
                
                pending_review_cache.append({
                    "batch_id": "single_" + d.get('order_id'),
                    "order_id_display": d.get("order_id"),
                    "customer_name": initial_values["name"],
                    "fetched_phone": target_phone,
                    "template_id": exec_template["id"],
                    "delay": payload.delay,
                    "headless": payload.headless,
                    "resolved_message": resolved,
                    "original_details": [d]
                })
            else:
                # Consolidate multiple orders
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
                
                today = datetime.datetime.now()
                raw_d = orders[0].get("order_date", "")
                delivery_date = (today + datetime.timedelta(days=15)).strftime("%B %d, %Y")
                try:
                   parsed = datetime.datetime.strptime(raw_d.split(" at ")[0].strip(), "%B %d, %Y")
                   delivery_date = (parsed + datetime.timedelta(days=15)).strftime("%B %d, %Y")
                except: pass

                initial_values = {
                    "name":            orders[0].get("name", "Customer"),
                    "order_id":        ", ".join([d['order_id'] for d in orders]),
                    "amount":          formatted_total,
                    "details_summary": details_summary,
                    "address":         orders[0].get("address", ""),
                    "order_date":      raw_d,
                    "current_date":    today.strftime("%B %d, %Y"),
                    "delivery_date":   delivery_date,
                }
                
                resolved = whatsapp_bot.fill_placeholders(exec_template, initial_values)
                
                pending_review_cache.append({
                    "batch_id": "batch_" + orders[0].get('order_id'),
                    "order_id_display": initial_values["order_id"],
                    "customer_name": initial_values["name"],
                    "fetched_phone": target_phone,
                    "template_id": exec_template["id"],
                    "delay": payload.delay,
                    "headless": payload.headless,
                    "resolved_message": resolved,
                    "original_details": orders
                })

        return {"status": "success", "message": f"Successfully imported {len(all_details)} orders for review"}

    except Exception as e:
        return {"status": "error", "message": f"Parsing failed: {str(e)}"}

@app.post("/api/start")
async def start_automation(payload: StartPayload, background_tasks: BackgroundTasks):
    global is_automation_running, stop_requested, global_log_cache, exceptions_cache, pending_review_cache
    
    if is_automation_running:
        return {"status": "error", "message": "Automation is already running"}
        
    is_automation_running = True
    stop_requested = False
    global_log_cache = [] # Clear logs for new run
    exceptions_cache = [] # Clear exceptions
    pending_review_cache = [] # Clear pending review
    
    background_tasks.add_task(bot_execution_task, payload)
    return {"status": "started"}

@app.post("/api/stop")
async def stop_automation():
    global stop_requested
    if is_automation_running:
        stop_requested = True
        return {"status": "stopping"}
    return {"status": "not_running"}

class PostToSidekickPayload(BaseModel):
    order_ids: str
    headless: bool = False

async def run_post_to_sidekick(payload: PostToSidekickPayload):
    global is_automation_running, active_browser_context, active_p_mgr
    from playwright.async_api import async_playwright
    try:
        sync_log("🤖 Opening Shopify Admin & posting query to Sidekick...")
        
        # Format order IDs
        ids_list = [id.strip() for id in payload.order_ids.split("\n") if id.strip()]
        ids_list = [(oid if oid.startswith("#") else "#" + oid) for oid in ids_list]
        formatted_ids = ", ".join(ids_list)

        # Close existing context if any
        if active_browser_context:
            try:
                await active_browser_context.close()
            except:
                pass
        if active_p_mgr:
            try:
                await active_p_mgr.stop()
            except:
                pass

        active_p_mgr = await async_playwright().start()
        user_data_dir = os.path.join(os.path.dirname(__file__), "browser_session")

        # Always headless = False for user visibility
        active_browser_context = await active_p_mgr.chromium.launch_persistent_context(
            user_data_dir,
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox"
            ],
            ignore_default_args=["--enable-automation"],
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )

        page = active_browser_context.pages[0] if active_browser_context.pages else await active_browser_context.new_page()

        # Build query parameter to pre-filter orders page
        clean_ids = [id.strip() for id in payload.order_ids.split("\n") if id.strip()]
        if clean_ids:
            formatted_for_search = [(oid if oid.startswith("#") else "#" + oid) for oid in clean_ids]
            encoded_ids = [oid.replace("#", "%23") for oid in formatted_for_search]
            query_string = "+OR+".join(encoded_ids)
            SHOPIFY_ORDERS_URL = f"https://admin.shopify.com/store/cw0j8b-h6/orders?query={query_string}"
        else:
            SHOPIFY_ORDERS_URL = "https://admin.shopify.com/store/cw0j8b-h6/orders"
        
        sync_log(f"🌐 Navigating to pre-filtered Shopify Orders page: {SHOPIFY_ORDERS_URL}")
        await page.goto(SHOPIFY_ORDERS_URL, wait_until="load", timeout=60000)
        sync_log("⏳ Waiting 15 seconds for page content and Sidekick to initialize...")
        await asyncio.sleep(15)

        # Open Sidekick
        sidekick_btn = page.locator("button[name='sidekickButton']").first
        if await sidekick_btn.is_visible(timeout=15000):
            expanded = await sidekick_btn.get_attribute("aria-expanded")
            if expanded != "true":
                sync_log("🖱️ Sidekick panel is closed. Clicking toggle button...")
                await sidekick_btn.click()
                await asyncio.sleep(5)
        else:
            sync_log("❌ Shopify Sidekick toggle button not found on page.")
            return

        # Clear conversation
        try:
            new_conv_btn = page.locator("button:has-text('New conversation')").first
            if await new_conv_btn.is_visible(timeout=2000):
                sync_log("🧹 Starting fresh conversation in Sidekick...")
                await new_conv_btn.click()
                await asyncio.sleep(2)
        except:
            pass

        input_box = page.locator("textarea[name='sidekickMessage']").first
        if await input_box.is_visible(timeout=5000):
            prompt = (
                f"Extract details for order(s): {formatted_ids}.\n"
                f"If the phone number is missing from the contact information, please scrape/extract it from the shipping details/address.\n"
                f"Return ONLY a valid JSON list of objects (no markdown blocks, no conversational preamble or extra explanation).\n"
                f"Each object in the JSON list MUST match this exact schema format:\n"
                f"[\n"
                f"  {{\n"
                f"    \"order_id\": \"#2145\",\n"
                f"    \"customer_name\": \"Ishita Mahato\",\n"
                f"    \"phone\": \"+916294426810\",\n"
                f"    \"amount\": \"₹703.89\",\n"
                f"    \"date\": \"2026-05-18\",\n"
                f"    \"address\": \"Panjipara babupara, Panjipara, West Bengal, 733208, India\"\n"
                f"  }}\n"
                f"]"
            )
            await input_box.click()
            await asyncio.sleep(0.5)
            await input_box.fill(prompt)
            await asyncio.sleep(0.5)
            await page.keyboard.press("Enter")
            sync_log("💬 Prompt successfully posted to Sidekick chatbot! Browser left open for you to copy response.")
        else:
            sync_log("❌ Sidekick input textarea not found.")

    except Exception as e:
        sync_log(f"❌ Error during posting: {str(e)}")
    finally:
        is_automation_running = False

@app.post("/api/post-to-sidekick")
async def post_to_sidekick(payload: PostToSidekickPayload, background_tasks: BackgroundTasks):
    global is_automation_running
    if is_automation_running:
        return {"status": "error", "message": "Automation is already running"}
    is_automation_running = True
    background_tasks.add_task(run_post_to_sidekick, payload)
    return {"status": "started"}

@app.post("/api/reset")
async def reset_system():
    global pending_review_cache, exceptions_cache, global_log_cache, is_automation_running, stop_requested, active_browser_context, active_p_mgr
    pending_review_cache = []
    exceptions_cache = []
    global_log_cache = []
    is_automation_running = False
    stop_requested = False
    if active_browser_context:
        try:
            await active_browser_context.close()
        except: pass
        active_browser_context = None
    if active_p_mgr:
        try:
            await active_p_mgr.stop()
        except: pass
        active_p_mgr = None
    return {"status": "success", "message": "System reset to brand new."}

@app.get("/api/status")
async def get_status():
    return {
        "is_running": is_automation_running,
        "stop_requested": stop_requested,
        "exceptions": exceptions_cache,
        "pending_review": pending_review_cache
    }

@app.get("/api/logs")
async def stream_logs(request: Request):
    async def log_generator():
        last_index = 0
        while True:
            if await request.is_disconnected(): break
            if last_index < len(global_log_cache):
                msg = global_log_cache[last_index]
                last_index += 1
                yield {"data": msg}
            else:
                await asyncio.sleep(0.1)
    return EventSourceResponse(log_generator())


# ── Manual Correction Endpoint ────────────────────────────────────────────────
class ManualSendPayload(BaseModel):
    order_id: str      # e.g. "#2135"
    phone: str         # manually entered phone number
    template_id: int
    delay: float = 1.0
    headless: bool = False
    test_mode: bool = False

def manual_send_task(payload: ManualSendPayload):
    """
    Sends a WhatsApp message for a single order using manually provided phone.
    Uses already-cached order details — does NOT re-scrape Shopify.
    """
    async def run_internal():
        global is_automation_running, exceptions_cache
        try:
            sync_log(f"📱 Starting manual correction for {payload.order_id}...")

            # ── 1. Find cached order details ───────────────────────────────
            oid = payload.order_id if payload.order_id.startswith("#") else "#" + payload.order_id
            cached = next((ex for ex in exceptions_cache if ex.get("order_id") == oid or ex.get("order_id") == payload.order_id), None)

            if cached and cached.get("details"):
                details = dict(cached["details"])  # copy
                sync_log(f"  ✅ Found cached details for {oid}: {details.get('name', 'Unknown')}")
            else:
                # Fallback: build minimal details dict so it can still send
                sync_log(f"  ⚠️ No cached details for {oid}. Using minimal placeholder.")
                details = {
                    "order_id":   oid,
                    "name":       "Customer",
                    "amount":     "N/A",
                    "address":    "N/A",
                    "order_date": "",
                    "phone":      payload.phone,
                }

            # ── 2. Inject the manually entered phone ───────────────────────
            details["phone"] = payload.phone

            # Normalise phone: strip spaces/dashes, add +91 if needed
            clean = re.sub(r"[^\d+]", "", payload.phone)
            if len(clean) == 10 and not clean.startswith("+"):
                clean = "+91" + clean
            elif len(clean) == 12 and clean.startswith("91"):
                clean = "+" + clean
            details["phone"] = clean
            sync_log(f"  📞 Using phone: {clean}")

            effective_test_mode = payload.test_mode or getattr(whatsapp_bot, 'TEST_MODE', False)
            if effective_test_mode:
                clean = whatsapp_bot.TEST_NUMBER
                sync_log(f"  🧪 TEST MODE: Redirecting manual send to {clean}")

            # ── 3. Load template & build message ──────────────────────────
            templates = whatsapp_bot.load_templates()
            effective_tid = payload.template_id
            if effective_tid in (5, 6, 8):
                if effective_tid == 5: effective_tid = 4
                elif effective_tid == 6: effective_tid = 2
                elif effective_tid == 8: effective_tid = 7

            template  = next((t for t in templates if t["id"] == effective_tid), None)
            if not template:
                template = templates[0]

            initial_values = whatsapp_bot._build_single_order_values(details)
            resolved       = whatsapp_bot.fill_placeholders(template, initial_values)

            # ── 4. Send WhatsApp ───────────────────────────────────────────
            sync_log(f"  📤 Sending WhatsApp to {clean}...")
            await send_whatsapp_messages(clean, resolved, payload.delay, payload.headless, log_func=sync_log)

            # ── 5. Remove from exceptions cache on success ─────────────────
            exceptions_cache = [ex for ex in exceptions_cache
                                if ex.get("order_id") not in (oid, payload.order_id)]
            sync_log(f"  🎉 Manual correction for {oid} completed!")

        except Exception as e:
            sync_log(f"  ❌ Manual send failed for {payload.order_id}: {str(e)}")
        finally:
            is_automation_running = False

    asyncio.run(run_internal())


@app.post("/api/send-manual")
async def send_manual(payload: ManualSendPayload, background_tasks: BackgroundTasks):
    global is_automation_running, stop_requested

    if is_automation_running:
        return {"status": "error", "message": "Automation is already running. Please wait."}

    if not payload.phone or len(re.sub(r"[^\d]", "", payload.phone)) < 10:
        return {"status": "error", "message": "Invalid phone number provided."}

    is_automation_running = True
    stop_requested = False

    background_tasks.add_task(manual_send_task, payload)
    return {"status": "started", "order_id": payload.order_id, "phone": payload.phone}


# ── Batch Approval Endpoint ───────────────────────────────────────────────────
class ApprovedItem(BaseModel):
    batch_id: str
    phone: str

class ApprovedBatchPayload(BaseModel):
    items: list[ApprovedItem]
    test_mode: bool = False

def send_approved_batch_task(payload: ApprovedBatchPayload):
    async def run_internal():
        global is_automation_running, pending_review_cache, exceptions_cache, stop_requested
        try:
            sync_log(f"🚀 Dispatching {len(payload.items)} approved orders...")
            
            for item in payload.items:
                if stop_requested:
                    sync_log("🛑 Stopping dispatch...")
                    break
                    
                # Find it in pending
                pending_item = next((p for p in pending_review_cache if p["batch_id"] == item.batch_id), None)
                if not pending_item:
                    sync_log(f"  ⚠️ Could not find pending item {item.batch_id}")
                    continue
                    
                # Normalise phone
                clean = re.sub(r"[^\d+]", "", item.phone)
                if len(clean) == 10 and not clean.startswith("+"):
                    clean = "+91" + clean
                elif len(clean) == 12 and clean.startswith("91"):
                    clean = "+" + clean
                    
                effective_test_mode = payload.test_mode or getattr(whatsapp_bot, 'TEST_MODE', False)
                if effective_test_mode:
                    clean = whatsapp_bot.TEST_NUMBER
                    sync_log(f"  🧪 TEST MODE: Redirecting dispatch to {clean}")
                    
                sync_log(f"\n📤 Sending {pending_item['order_id_display']} to {clean}...")
                
                try:
                    await send_whatsapp_messages(
                        clean, 
                        pending_item["resolved_message"], 
                        pending_item["delay"], 
                        pending_item["headless"], 
                        log_func=sync_log
                    )
                    # Remove from pending on success
                    pending_review_cache = [p for p in pending_review_cache if p["batch_id"] != item.batch_id]
                except Exception as e:
                    if "Phone number not found" in str(e):
                        sync_log(f"    ❌ WhatsApp reported invalid number for {clean}")
                        # Move to exceptions so manual correction panel catches it later
                        for orig_d in pending_item["original_details"]:
                            exceptions_cache.append({"order_id": orig_d["order_id"], "reason": "invalid_number", "details": orig_d})
                        pending_review_cache = [p for p in pending_review_cache if p["batch_id"] != item.batch_id]
                    else:
                        sync_log(f"    ❌ Error sending: {str(e)}")
                        
            sync_log(f"\n🎉 Dispatch complete!")
            
        except Exception as e:
            sync_log(f"🧨 Dispatch Critical Failure: {str(e)}")
        finally:
            is_automation_running = False

    asyncio.run(run_internal())

@app.post("/api/send-approved")
async def send_approved(payload: ApprovedBatchPayload, background_tasks: BackgroundTasks):
    global is_automation_running, stop_requested

    if is_automation_running:
        return {"status": "error", "message": "Automation is already running. Please wait."}

    is_automation_running = True
    stop_requested = False

    background_tasks.add_task(send_approved_batch_task, payload)
    return {"status": "started", "count": len(payload.items)}


@app.post("/api/clear-pending")
async def clear_pending():
    global pending_review_cache
    pending_review_cache = []
    return {"status": "cleared"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
