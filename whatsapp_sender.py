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

# ── SELECTORS ────────────────────────────────────────────────────────────────
MSG_INPUT = 'div[contenteditable="true"][data-tab="10"], div[role="textbox"]'
SEND_BTN  = 'button:has(span[data-icon="send"]), span[data-icon="send"], span[data-icon="wds-ic-send-filled"], [aria-label="Send"]'
MAX_RETRIES = 3


async def _wait_for_input(page, timeout: int = 40000):
    """Wait for the main message input box to be reachable."""
    print(f"      🔍  Scanning for message input...")
    
    # Create tasks for input and failure popups
    try:
        # We use a race to see if we get the input box OR an "Invalid Number" popup
        # Note: wait_for_selector throws if not found within timeout.
        # We'll use a simpler wait for speed.
        await page.wait_for_selector(MSG_INPUT, timeout=timeout)
    except Exception as e:
        # Check if "invalid number" popup appeared
        if await page.locator("text='Phone number shared via url is invalid'").is_visible():
            raise ValueError("Phone number not found on WhatsApp")
        raise e

async def _wait_for_input_cleared(page, timeout: int = 8000):
    """Wait for the input box to be emptied (indicates message sent)."""
    try:
        await page.wait_for_function(
            f"""() => {{
                const el = document.querySelector('{MSG_INPUT}');
                return !el || el.innerText.trim() === '' || el.textContent.trim() === '';
            }}""",
            timeout=timeout
        )
    except Exception:
        pass


async def _click_send(page, timeout: int = 15000) -> bool:
    """Try to click the send button. Returns True on success."""
    try:
        # Focus input first to ensure we are in a 'ready' state
        input_box = page.locator(MSG_INPUT).first
        if await input_box.is_visible():
            await input_box.focus()

        btn = page.locator(SEND_BTN).first
        await btn.wait_for(state="visible", timeout=timeout)
        await asyncio.sleep(0.8)
        print("      🖱️   Clicking Send button...")
        await btn.click()
        return True
    except Exception as e:
        print(f"      ⚠️   Send button click failed: {type(e).__name__}")
        return False


async def _send_with_retry(page, msg_index: int) -> bool:
    """Attempt to click Send, then fallback to Enter."""
    for attempt in range(1, MAX_RETRIES + 1):
        if await _click_send(page, timeout=12000):
            return True
        if attempt < MAX_RETRIES:
            print(f"      🔄  Retry {attempt}/{MAX_RETRIES} to find/click Send...")
            await asyncio.sleep(2)
            
    print(f"      ⌨️   Using Enter-key fallback for message {msg_index}...")
    # Ensure focus before Enter
    try:
        input_box = page.locator(MSG_INPUT).first
        await input_box.focus()
        await asyncio.sleep(0.5)
        await page.keyboard.press("Enter")
        return True
    except:
        return False


async def _type_message(page, text: str):
    """Set the content of the message input box via JS injection."""
    # Escape special characters for JS string
    escaped = text.replace("\\", "\\\\").replace("`", "\\`").replace("$", "\\$")
    await page.evaluate(
        f"""(text) => {{
            const selector = '{MSG_INPUT}';
            const el = document.querySelector(selector);
            if (!el) return;
            el.focus();
            document.execCommand('selectAll', false, null);
            document.execCommand('insertText', false, text);
        }}""",
        text
    )
    await asyncio.sleep(0.5)


# ── MAIN EXPORT ───────────────────────────────────────────────────────────────
async def send_whatsapp_messages(phone_number: str, messages: list, delay_between: int = 2, headless: bool = False, log_func=None):
    """
    Send multiple WhatsApp messages to a phone number.
    """
    def local_log(msg):
        if log_func: log_func(msg)
        print(msg)

    clean_number = re.sub(r"\D", "", phone_number)

    async with async_playwright() as p:
        session_dir = os.path.join(os.path.dirname(__file__), "whatsapp_session")

        print(f"🌐  Launching WhatsApp Browser (Headless: {headless})...")
        browser_context = await p.chromium.launch_persistent_context(
            session_dir,
            headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )

        page = browser_context.pages[0] if browser_context.pages else await browser_context.new_page()

        try:
            # 🔐 LOGIN CHECK
            local_log("⏳  Checking WhatsApp Login Status...")
            try:
                await page.goto("https://web.whatsapp.com")
                # Wait for side panel (logged in) OR canvas (QR code)
                await page.wait_for_selector("#side, canvas", timeout=60000)
                
                if await page.locator("canvas").is_visible():
                    local_log("🔐  [LOGIN REQUIRED] Please scan the QR code.")
                    if headless:
                         local_log("❌ Error: Cannot scan QR in Headless mode. Switch to 'Visible' once.")
                    await page.wait_for_selector("#side", timeout=300000)
                    local_log("✅  Login confirmed.")
            except Exception as e:
                local_log(f"⚠️   Login check issue: {str(e)}")

            for i, msg in enumerate(messages, 1):
                if i == 1:
                    local_log(f"🔗  Opening chat for {phone_number}...")
                    import urllib.parse
                    encoded_msg = urllib.parse.quote(msg)
                    url = f"https://web.whatsapp.com/send/?phone={clean_number}&text={encoded_msg}"

                    for nav_attempt in range(1, 4):
                        print(f"      🌍  Navigating to API URL (Attempt {nav_attempt})...")
                        await page.goto(url)
                        print("      ⏳  Waiting for chat to fully load...")
                        try:
                            # ── CHECK FOR INVALID NUMBER ──────────────────────────────────────
                            invalid_selectors = [
                                "text='Phone number shared via url is invalid.'",
                                "text='is not on WhatsApp'",
                                "button:has-text('OK')"
                            ]
                            
                            for sel in invalid_selectors:
                                try:
                                    el = page.locator(sel).first
                                    if await el.is_visible(timeout=3000):
                                        msg = f"❌ Phone number {phone_number} is not on WhatsApp."
                                        local_log(msg)
                                        # Click OK if visible to clear the dialog
                                        ok_btn = page.locator("button:has-text('OK')").first
                                        if await ok_btn.is_visible(timeout=1000):
                                            await ok_btn.click()
                                        raise ValueError(f"Phone number not found on WhatsApp: {phone_number}")
                                except ValueError as ve: raise ve
                                except: continue

                            await _wait_for_input(page, timeout=40000)
                            print("      ✅  Chat window ready.")
                            break
                        except ValueError as ve:
                            print(f"      ❌  {ve}")
                            return
                        except Exception as e:
                            if nav_attempt < 3:
                                print(f"      ⚠️   Load failed. Retrying...")
                                await asyncio.sleep(3)
                            else:
                                print(f"      ❌  Gave up after 3 attempts.")
                                return

                    await asyncio.sleep(2) # Stabilize
                    ok = await _send_with_retry(page, i)
                    if ok: local_log(f"✅  Message {i} sent!")
                    await _wait_for_input_cleared(page)
                else:
                    local_log(f"⌨️   Typing subsequent message {i}...")
                    for type_attempt in range(1, MAX_RETRIES + 1):
                        try:
                            await _type_message(page, msg)
                            ok = await _send_with_retry(page, i)
                            if ok: 
                                local_log(f"✅  Message {i} sent!")
                                await _wait_for_input_cleared(page)
                                break
                            else:
                                raise RuntimeError("Send failed")
                        except Exception as e:
                            if type_attempt < MAX_RETRIES:
                                local_log(f"      ⚠️   Message {i} retry {type_attempt}...")
                                await asyncio.sleep(2)
                            else:
                                local_log(f"      ❌  Message {i} failed.")

                await asyncio.sleep(delay_between)

            local_log("🏁  All messages processed.")
        except Exception as e:
            local_log(f"🧨  Sender internal crash: {str(e)}")
        finally:
            await asyncio.sleep(2)
            await browser_context.close()


if __name__ == "__main__":
    asyncio.run(send_whatsapp_messages("+917449692809", ["Test message 1", "Test message 2"]))
