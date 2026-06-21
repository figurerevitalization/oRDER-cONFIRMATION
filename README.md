# 📱 WhatsApp Auto Messenger Bot

A Python-based CLI bot that sends pre-written WhatsApp messages **one by one, automatically**, through WhatsApp Web.

---

## 📁 Project Files

```bash
MESSIGING BOT/
├── whatsapp_bot.py   ← Main bot script
├── messages.json     ← Pre-embedded message templates
├── requirements.txt  ← Python dependencies
└── README.md         ← This file
```

---

## ⚙️ Setup (First Time Only)

### 1. Install Python

Make sure Python 3.8+ is installed: <https://www.python.org/downloads/>

### 2. Install dependencies

Open a terminal in this folder and run:

```bash
pip install -r requirements.txt
```

### 3. Log in to Shopify (Optional but Recommended)

Open your default browser and log in to your Shopify Admin: <https://admin.shopify.com/store/cw0j8b-h6/>  
If you are logged in, the bot can auto-fetch customer details for you!

### 4. Log in to WhatsApp Web

Open your browser and go to <https://web.whatsapp.com>  
Scan the QR code with your phone. **Keep this tab open.**

---

## 🚀 How to Run

```bash
python whatsapp_bot.py
```

### What it does step by step

1. **Asks for the Order ID**: Type just the number (e.g. `1912`). The bot adds `#` automatically.
2. **Shopify Fetch?**: Asks if you want to auto-fetch details from Shopify.
   - If **Yes**: A browser opens, searches Shopify, and grabs the Name, Number, Amount, and Date.
   - If **No**: You type them in manually.
3. **Asks for Phone Number**: Pre-filled with the Shopify number if fetched.
4. **Choose Template**: Select Single or Multiple order confirmation.
5. **Preview & Send**: Shows a summary of all messages and asks for confirmation.
6. **Sequential Sending**: Messages are sent one by one automatically.

---

## 💬 Available Message Templates

| # | Template                        | Fields                                                                    |
|---|---------------------------------|---------------------------------------------------------------------------|
| 1 | 📵 Single Order Confirmation    | `{name}`, `{amount}`, `{order_id}`, `{order_date}`                        |
| 2 | 🛍️ Multiple Orders Confirmation | `{name}`, `{order_id}`, `{other_ids}`, `{total_amount}`, `{summary_date}` |

---

## 🏗️ Dynamic Templates (New!)

Some templates (like #6) move beyond static text:

1. When you pick a dynamic template, the bot will ask you for details like **Customer Name** or **Amount**.
2. It automatically replaces `{name}` or `{amount}` in all messages before sending.
3. You can see a preview of the final text before you confirm.

Open `messages.json` and edit the `"messages"` array inside any template.  
You can also add entirely new templates by following the same JSON structure.

---

## ⚠️ Important Notes

- WhatsApp Web **must be logged in** in your default browser before running.
- Each message opens a new browser tab — this is normal.
- Do **not** click away from the browser while messages are being sent.
- A delay of ~12 seconds is added between messages to avoid getting flagged.

---

## 🛠️ Adjustable Settings (in `whatsapp_bot.py`)

| Variable | Default | Description |
|---|---|---|
| `DELAY_BETWEEN_MESSAGES` | `12` sec | Gap between each message |
| `WAIT_TIME_SECONDS` | `15` sec | How long pywhatkit waits before sending |
| `CLOSE_TAB` | `True` | Auto-close browser tab after each send |
