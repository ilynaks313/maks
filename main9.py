import logging
import json
import random
import traceback
import html
import os
import time
import base64
import re
import io
from flask import Flask, request, jsonify
from threading import Thread
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove, WebAppInfo
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    ConversationHandler,
    CallbackQueryHandler,
)
from dotenv import load_dotenv
from openai import OpenAI

# Load environment variables
load_dotenv()

# Initialize OpenAI client
# the newest OpenAI model is "gpt-5" which was released August 7, 2025.
# do not change this unless explicitly requested by the user
openai_client = OpenAI(api_key=os.getenv('OPENAI_API_KEY')) if os.getenv('OPENAI_API_KEY') else None

# --- Web Server for 24/7 Hosting ---
app = Flask(__name__)
# This will be set by main() to allow Flask to communicate with the bot
tg_application = None

# Route to serve the HTML file for the Telegram Web App
@app.route('/app')
def serve_app():
    # Load and return the HTML file for the web app
    with open("app.html", "r", encoding="utf-8") as f:
        return f.read()

# Route to handle order submissions from the web app
@app.route('/submit_auto_order', methods=['POST'])
def submit_auto_order():
    global user_data, OPEN_TICKETS
    try:
        # Get data from the form
        order_data = request.form
        user_id = order_data.get('user_id')

        if not user_id:
            return jsonify({'success': False, 'error': 'User ID not provided.'}), 400

        # Generate a unique ticket ID
        ticket_id = str(random.randint(1000, 9999))
        while ticket_id in OPEN_TICKETS:
            ticket_id = str(random.randint(1000, 9999))

        # Store ticket information
        OPEN_TICKETS[ticket_id] = {
            "customer_id": int(user_id),
            "customer_name": order_data.get('user_name', 'N/A'),
            "is_webapp_order": True
        }
        user_data['open_tickets'] = OPEN_TICKETS
        save_user_data(user_data)

        # Prepare ticket summary for staff
        restaurant_name = html.escape(order_data.get('restaurant_name', 'N/A'))
        order_items = html.escape(order_data.get('order_items', 'N/A'))
        instructions = html.escape(order_data.get('special_instructions', 'N/A'))
        delivery_address = html.escape(order_data.get('delivery_address', 'N/A'))
        phone_number = html.escape(order_data.get('phone_number', 'N/A'))
        cart_total = order_data.get('cart_total', 'N/A')
        tip = order_data.get('tip', 'N/A')
        customer_name = html.escape(order_data.get('user_name', 'N/A'))

        ticket_summary = (
            f"<b>-- NEW WEB APP TICKET #{ticket_id} --</b>\n\n"
            f"<b>Customer:</b> {customer_name}\n"
            f"<b>Customer ID:</b> <code>{user_id}</code>\n\n"
            f"<b>1. Restaurant:</b> {restaurant_name}\n"
            f"<b>2. Order Items:</b> {order_items}\n"
            f"<b>3. Cart Total:</b> {cart_total}\n"
            f"<b>4. Instructions:</b> {instructions}\n"
            f"<b>5. Address:</b> {delivery_address}\n"
            f"<b>6. Phone:</b> {phone_number}\n"
            f"<b>7. Tip:</b> {tip}\n\n"
            f"----------------------------------\n"
            f"Use <code>/switch {ticket_id}</code> to talk to this customer."
        )

        # Notify all staff members and send the photo if one was uploaded
        staff_ids = ADMIN_IDS.union(WORKER_IDS)

        for staff_id in staff_ids:
            try:
                # Use the bot's application context to send the message
                tg_application.bot.send_message(chat_id=staff_id, text=ticket_summary, parse_mode=ParseMode.HTML)
            except Exception as e:
                logger.error(f"Failed to send ticket summary to staff {staff_id}: {e}")

        # Handle photo upload
        photo_file = request.files.get('order_photo')
        if photo_file:
            photo_bytes = photo_file.read()
            # Send the photo to all staff members
            for staff_id in staff_ids:
                try:
                    tg_application.bot.send_photo(chat_id=staff_id, photo=photo_bytes, caption=f"Photo for Ticket #{ticket_id}")
                except Exception as e:
                    logger.error(f"Failed to send photo to staff {staff_id}: {e}")

        logger.info(f"New web app order submitted for user {user_id}. Ticket #{ticket_id}.")
        return jsonify({'success': True, 'ticket_id': ticket_id})
    except Exception as e:
        logger.error(f"Error handling web app submission: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/')
def home():
    return "Bot is alive!"

def run_flask_app(application_instance):
  global tg_application
  tg_application = application_instance
  app.run(host='0.0.0.0', port=5000)

def keep_alive(application_instance):
    t = Thread(target=run_flask_app, args=(application_instance,))
    t.start()

# --- Configuration ---
BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
if not BOT_TOKEN:
    print("Error: TELEGRAM_BOT_TOKEN not found in environment variables!")
    exit(1)

OWNER_ID = 659937790  # Updated owner ID
USER_DATA_FILE = "user_data.json"
SUPPORT_USERNAME = "@sundowneats"
ANNOUNCEMENTS_CHANNEL_LINK = "https://t.me/sundowneats"
# IMPORTANT: Get your file_id by sending a photo to your bot and using its file_id
START_PHOTO_FILE_ID = "PASTE_YOUR_FILE_ID_HERE" 

# --- Service Definitions ---
SERVICES = {
    "ue_small_order": {"button_text": "🍔 Ubereats Small Ord...", "ticket_name": "Ubereats Small Order", "ui_text": "✨ <b>Ubereats Small orders 45% OFF</b>\n...", "requires_key": True},
    "dd_deli": {"button_text": "🚗 DoorDash Deli...", "ticket_name": "DoorDash Deli", "ui_text": "✨ <b>DoorDash Deli orders 40% OFF</b>\n...", "requires_key": True},
    "grubhub": {"button_text": "🍕 Grubhub", "ticket_name": "Grubhub", "ui_text": "✨ <b>Grubhub orders 35% OFF</b>\n...", "requires_key": True},
    "dominos": {"button_text": "Dominos 🍕", "ticket_name": "Dominos (Direct)", "requires_key": True},
    "five_guys": {"button_text": "Five Guys 🍔", "ticket_name": "Five Guys (Direct)", "requires_key": True},
    "pizza_hut": {"button_text": "Pizza Hut 🍕", "ticket_name": "Pizza Hut (Direct)", "requires_key": True},
    "papa_johns": {"button_text": "Papa John's 🍕", "ticket_name": "Papa John's (Direct)", "requires_key": True},
    "jack_in_the_box": {"button_text": "Jack in the Box 🍔", "ticket_name": "Jack in the Box (Direct)", "requires_key": True},
    "insomnia": {"button_text": "Insomnia 🥛", "ticket_name": "Insomnia Cookies (Direct)", "requires_key": True},
    "panda": {"button_text": "Panda 🍚", "ticket_name": "Panda Express (Direct)", "requires_key": True},
    "jersey_mikes": {"button_text": "Jersey Mikes 🥪", "ticket_name": "Jersey Mikes (Direct)", "requires_key": True},
    "steak_n_shake": {"button_text": "Steak 'n Shake 🍔", "ticket_name": "Steak 'n Shake (Direct)", "requires_key": True},
    "smoothie_king": {"button_text": "Smoothie King 🍨", "ticket_name": "Smoothie King (Direct)", "requires_key": True},
}

# --- Logging Setup ---
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Data Management ---
def load_user_data():
    """Loads and initializes user data from a JSON file."""
    try:
        with open(USER_DATA_FILE, 'r') as f:
            data = json.load(f)
            # Ensure all necessary keys exist with default values
            data.setdefault('admins', [OWNER_ID])
            data.setdefault('workers', [])
            data.setdefault('active_workers', [])
            data.setdefault('service_status', {key: True for key in SERVICES.keys()})
            data.setdefault('open_tickets', {})
            data.setdefault('active_chats', {})
            data.setdefault('keys', {})
            return data
    except (FileNotFoundError, json.JSONDecodeError):
        # Create a default structure if file doesn't exist or is empty
        default_data = {
            "admins": [OWNER_ID], 
            "workers": [],
            "active_workers": [],
            "service_status": {key: True for key in SERVICES.keys()},
            "open_tickets": {}, 
            "active_chats": {},
            "keys": {}
        }
        save_user_data(default_data)
        return default_data

def save_user_data(data):
    """Saves user data to a JSON file."""
    with open(USER_DATA_FILE, 'w') as f:
        json.dump(data, f, indent=4)

# --- Initialize Global Variables ---
user_data = load_user_data()
ADMIN_IDS = set(user_data.get("admins", []))

# Ensure current owner is always an admin
if OWNER_ID not in ADMIN_IDS:
    ADMIN_IDS.add(OWNER_ID)
    user_data['admins'] = list(ADMIN_IDS)
    save_user_data(user_data)

WORKER_IDS = set(user_data.get("workers", []))
ACTIVE_WORKER_IDS = set(user_data.get("active_workers", []))
SERVICE_STATUS = user_data.get("service_status", {})
OPEN_TICKETS = user_data.get("open_tickets", {})
ACTIVE_CHATS = user_data.get("active_chats", {})
KEYS = user_data.get("keys", {})
PENDING_AUTO_ORDERS = user_data.get("pending_auto_orders", {})

# --- Conversation States ---
(START_KEY_CHECK, GATHER_KEY, GATHER_TOTAL, GATHER_NAME, GATHER_RESTAURANT, GATHER_ADDRESS, GATHER_INSTRUCTIONS, GATHER_PHOTO, GATHER_TIP, AUTO_ORDER_CONFIRM, ADMIN_PAYMENT) = range(11)

# --- Menu Handlers ---
async def start_simple(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Shows welcome message and instructions."""
    welcome_text = (
        "<u><b>Welcome to Aufein Eats!</b></u>\n\n"
        "Welcome! To place an order, you'll need a key. "
        "Use /buykey to purchase one, or /create [key] if you already have one."
    )

    keyboard = [[InlineKeyboardButton("Buy a Key", callback_data="buy_key_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(welcome_text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
    return ConversationHandler.END

async def create_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handles the /create command with key validation."""
    try:
        if len(context.args) != 1:
            await update.message.reply_text("Please use the format: /create [key]")
            return ConversationHandler.END

        key = context.args[0]

        if key in KEYS:
            max_cart_value = KEYS[key]
            del KEYS[key]  # Use the key and remove it to prevent reuse
            user_data['keys'] = KEYS
            save_user_data(user_data)

            # Clear all conversation state and end any active conversations
            context.user_data.clear()
            context.user_data['max_cart'] = max_cart_value

            # Show the main menu
            keyboard = []
            # Dynamically build the keyboard based on service status
            if SERVICE_STATUS.get("ue_small_order", True):
                keyboard.append([InlineKeyboardButton(SERVICES["ue_small_order"]["button_text"], callback_data="start_ticket_ue_small_order")])
            if SERVICE_STATUS.get("dd_deli", True):
                keyboard.append([InlineKeyboardButton(SERVICES["dd_deli"]["button_text"], callback_data="start_ticket_dd_deli")])
            if SERVICE_STATUS.get("grubhub", True):
                keyboard.append([InlineKeyboardButton(SERVICES["grubhub"]["button_text"], callback_data="start_ticket_grubhub")])

            keyboard.append([InlineKeyboardButton("🍔 Direct Sites", callback_data="direct_sites_menu")])

            # Web App for auto ordering
            # The REPL_SLUG and REPL_OWNER are environment variables provided by Replit.
            # Replace with your own domain if hosting elsewhere.
            repl_slug = os.environ.get('REPL_SLUG')
            repl_owner = os.environ.get('REPL_OWNER')

            if repl_slug and repl_owner:
                web_app_url = f"https://{repl_slug}.{repl_owner}.repl.co/app"
            else:
                web_app_url = "https://localhost:5000/app" # Fallback for local testing

            keyboard.append([InlineKeyboardButton("🤖 Auto Order App", web_app=WebAppInfo(url=web_app_url))])
            reply_markup = InlineKeyboardMarkup(keyboard)

            caption_text = (
                f"✅ Key accepted! Your max cart value is ${max_cart_value}.\n\n"
                "<u><b>Aufein Eats Menu</b></u>\n\n"
                f"❗️ Please message <b>{SUPPORT_USERNAME}</b> with any questions or concerns!\n\n"
                f"📢 Please make sure to <b>FOLLOW</b> our announcements channel to stay up to date with any NEWS or SALES\n"
                f"{ANNOUNCEMENTS_CHANNEL_LINK}\n\n"
                "👇 Please select a service below to begin: 👇"
            )

            # Send the menu with photo or as text
            if START_PHOTO_FILE_ID and START_PHOTO_FILE_ID != "PASTE_YOUR_FILE_ID_HERE":
                await context.bot.send_photo(chat_id=update.effective_chat.id, photo=START_PHOTO_FILE_ID, caption=caption_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text(caption_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)

            return ConversationHandler.END
        else:
            await update.message.reply_text("❌ Invalid or expired key. Please contact support for a valid key.")
            return ConversationHandler.END

    except Exception as e:
        await update.message.reply_text("Please use the format: /create [key]")
        logger.error(f"Error in create_order: {e}")
        return ConversationHandler.END

# Removed check_start_key function - keys are now only validated via /create command

async def show_menu_from_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows the menu when called from callback (for back button)."""
    keyboard = []
    # Dynamically build the keyboard based on service status
    if SERVICE_STATUS.get("ue_small_order", True):
        keyboard.append([InlineKeyboardButton(SERVICES["ue_small_order"]["button_text"], callback_data="start_ticket_ue_small_order")])
    if SERVICE_STATUS.get("dd_deli", True):
        keyboard.append([InlineKeyboardButton(SERVICES["dd_deli"]["button_text"], callback_data="start_ticket_dd_deli")])
    if SERVICE_STATUS.get("grubhub", True):
        keyboard.append([InlineKeyboardButton(SERVICES["grubhub"]["button_text"], callback_data="start_ticket_grubhub")])

    keyboard.append([InlineKeyboardButton("🍔 Direct Sites", callback_data="direct_sites_menu")])
    # The REPL_SLUG and REPL_OWNER are environment variables provided by Replit.
    # Replace with your own domain if hosting elsewhere.
    repl_slug = os.environ.get('REPL_SLUG')
    repl_owner = os.environ.get('REPL_OWNER')

    if repl_slug and repl_owner:
        web_app_url = f"https://{repl_slug}.{repl_owner}.repl.co/app"
    else:
        web_app_url = "https://localhost:5000/app" # Fallback for local testing

    keyboard.append([InlineKeyboardButton("🤖 Auto Order App", web_app=WebAppInfo(url=web_app_url))])
    reply_markup = InlineKeyboardMarkup(keyboard)

    caption_text = (
        "<u><b>Aufein Eats Menu</b></u>\n\n"
        f"❗️ Please message <b>{SUPPORT_USERNAME}</b> with any questions or concerns!\n\n"
        f"📢 Please make sure to <b>FOLLOW</b> our announcements channel to stay up to date with any NEWS or SALES\n"
        f"{ANNOUNCEMENTS_CHANNEL_LINK}\n\n"
        "👇 Please select a service below to begin: 👇"
    )

    query = update.callback_query
    await query.answer()
    await query.edit_message_text(caption_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)

async def direct_sites_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Displays the menu for direct restaurant orders."""
    query = update.callback_query
    await query.answer()

    keyboard = []
    row = []
    direct_site_keys = [
        "dominos", "five_guys", "pizza_hut", "papa_johns", 
        "jack_in_the_box", "insomnia", "panda", "jersey_mikes", 
        "steak_n_shake", "smoothie_king"
    ]

    for key in direct_site_keys:
        if SERVICE_STATUS.get(key, True):
            row.append(InlineKeyboardButton(SERVICES[key]["button_text"], callback_data=f"start_ticket_{key}"))
            if len(row) == 2:
                keyboard.append(row)
                row = []
    if row: # Add the last row if it's not full
        keyboard.append(row)

    keyboard.append([InlineKeyboardButton("« Back to Main Menu", callback_data="show_main_menu")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text("Please select a direct site:", reply_markup=reply_markup)

# --- Key Purchase System ---
async def buy_key_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows the key purchase menu."""
    query = update.callback_query
    await query.answer()

    keyboard = [
        [InlineKeyboardButton("🪙 Crypto (Oxa Pay)", callback_data="buy_crypto")],
        [InlineKeyboardButton("🍏 Apple Pay", callback_data="buy_apple_pay")],
        [InlineKeyboardButton("🅿️ PayPal", callback_data="buy_paypal")],
        [InlineKeyboardButton("💵 Cash App", callback_data="buy_cash_app")],
        [InlineKeyboardButton("« Back to Start", callback_data="start_over")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    message = (
        "<b>💰 Buy an Aufein Eats Key</b>\n\n"
        "Please select a payment method to purchase a key. Once purchased, you will receive a key to use with the /create command."
    )

    await query.edit_message_text(message, parse_mode=ParseMode.HTML, reply_markup=reply_markup)

async def handle_payment_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles payment method selections."""
    query = update.callback_query
    await query.answer()

    payment_method = query.data.replace("buy_", "").replace("_", " ").title()

    message = (
        f"<b>💲 Pay with {payment_method}</b>\n\n"
        f"Please message <b>{SUPPORT_USERNAME}</b> to complete your purchase using {payment_method}. "
        "A staff member will assist you with the payment process and provide your key."
    )

    await query.edit_message_text(message, parse_mode=ParseMode.HTML)

# --- Ticket Creation Conversation ---
async def start_ticket_process(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Starts the process of creating a new order ticket."""
    query = update.callback_query
    await query.answer()

    service_key = query.data.replace("start_ticket_", "")
    service = SERVICES.get(service_key)
    if not service:
        await query.message.edit_text("Error: Service not found.")
        return ConversationHandler.END

    context.user_data['ticket'] = {"service_name": service["ticket_name"], "service_key": service_key}

    # All services now require keys, but user already validated key at start
    ui_text = service.get("ui_text", f"✨ <b>{service['ticket_name']}</b>\n\n✨ Please provide the full order details.")
    await query.message.edit_text(f"{ui_text}\n\n----------------------------------\n\n<b>Let's get started!</b>", parse_mode=ParseMode.HTML)
    await context.bot.send_message(chat_id=update.effective_chat.id, text="1️⃣ What is the name of the restaurant?")

    # Set max cart from the initial key validation
    max_cart_value = context.user_data.get('max_cart')
    if max_cart_value:
        context.user_data['ticket']['max_cart'] = max_cart_value

    return GATHER_RESTAURANT


async def gather_restaurant(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['ticket']['restaurant'] = update.message.text
    await update.message.reply_text("2️⃣ What is your full delivery address?")
    return GATHER_ADDRESS

async def gather_address(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['ticket']['address'] = update.message.text
    await update.message.reply_text("3️⃣ Any special instructions? (e.g., gate codes, items)")
    return GATHER_INSTRUCTIONS

async def gather_instructions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['ticket']['instructions'] = update.message.text
    await update.message.reply_text("4️⃣ What is your cart's total? (e.g., $15.50). Please include all taxes and fees.")
    return GATHER_TOTAL

async def gather_total(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        total_str = update.message.text.strip().replace('$', '')
        cart_total = float(total_str)
        context.user_data['ticket']['cart_total'] = cart_total

        max_cart_value = context.user_data['ticket'].get('max_cart', 0)

        if max_cart_value > 0 and cart_total > max_cart_value:
            await update.message.reply_text(
                f"⚠️ **Cart Total Alert**\n\n"
                f"Your cart total: **${cart_total:.2f}**\n"
                f"Your key's max limit: **${max_cart_value:.2f}**\n\n"
                f"❌ Your cart exceeds the maximum allowed amount by **${cart_total - max_cart_value:.2f}**\n\n"
                f"Please reduce your cart total or get a higher-value key and try again.",
                parse_mode=ParseMode.MARKDOWN
            )
            return GATHER_TOTAL
        else:
            await update.message.reply_text(
                f"✅ **Cart Total Accepted**\n\n"
                f"Your cart total: **${cart_total:.2f}**\n"
                f"Max allowed: **${max_cart_value:.2f}**\n\n"
                f"Great! Your cart is within the limit.\n\n"
                f"5️⃣ Please upload a photo of your cart."
            )
            return GATHER_PHOTO

    except ValueError:
        await update.message.reply_text("❌ Invalid input. Please enter a valid number for your cart total (e.g., 15.50 or $15.50).")
        return GATHER_TOTAL

async def gather_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message.photo:
        photo_id = update.message.photo[-1].file_id
        context.user_data['ticket']['photo_id'] = photo_id
        await update.message.reply_text("6️⃣ How much would you like to tip the driver?")
        return GATHER_TIP
    else:
        await update.message.reply_text("❌ Please upload a photo to continue.")
        return GATHER_PHOTO

async def end_ticket_process(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Finalizes the ticket and sends it to staff."""
    context.user_data['ticket']['tip'] = update.message.text
    user = update.effective_user
    await update.message.reply_text("✅ Your ticket is being created and sent to our staff!")

    # Generate a unique ticket ID
    ticket_id = str(random.randint(1000, 9999))
    while ticket_id in OPEN_TICKETS:
        ticket_id = str(random.randint(1000, 9999))

    # Store ticket information
    OPEN_TICKETS[ticket_id] = {
        "customer_id": user.id,
        "customer_name": user.first_name,
        "customer_username": user.username or "N/A"
    }
    user_data['open_tickets'] = OPEN_TICKETS
    save_user_data(user_data)

    # Prepare ticket summary for staff
    ticket_data = context.user_data['ticket']
    # Sanitize all user inputs for security
    service_name = html.escape(ticket_data.get('service_name', 'N/A'))
    customer_name = html.escape(user.first_name)
    restaurant = html.escape(ticket_data.get('restaurant', 'N/A'))
    address = html.escape(ticket_data.get('address', 'N/A'))
    instructions = html.escape(ticket_data.get('instructions', 'N/A'))
    tip = html.escape(ticket_data.get('tip', 'N/A'))
    cart_total = ticket_data.get('cart_total')
    max_cart_value = ticket_data.get('max_cart')

    ticket_summary = (
        f"<b>-- NEW TICKET #{ticket_id} --</b>\n\n"
        f"<b>Service:</b> {service_name}\n"
        f"<b>Customer:</b> {customer_name}\n"
        f"<b>Customer ID:</b> <code>{user.id}</code>\n"
    )
    if max_cart_value:
        ticket_summary += f"<b>Max Cart Value:</b> ${max_cart_value}\n\n"

    ticket_summary += (
        f"<b>1. Restaurant:</b> {restaurant}\n"
        f"<b>2. Cart Total:</b> ${cart_total:.2f}\n"
        f"<b>3. Address:</b> {address}\n"
        f"<b>4. Instructions:</b> {instructions}\n"
        f"<b>5. Tip:</b> {tip}\n\n"
        f"----------------------------------\n"
        f"Use <code>/switch {ticket_id}</code> to talk to this customer."
    )

    # Notify all staff members and send the photo
    staff_ids = ADMIN_IDS.union(WORKER_IDS)
    for staff_id in staff_ids:
        try:
            await context.bot.send_message(chat_id=staff_id, text=ticket_summary, parse_mode=ParseMode.HTML)
            if 'photo_id' in ticket_data:
                await context.bot.send_photo(chat_id=staff_id, photo=ticket_data['photo_id'], caption=f"Photo for Ticket #{ticket_id}")
        except Exception as e:
            logger.error(f"Failed to send ticket to staff {staff_id}: {e}")

    await update.message.reply_text(f"✅ Your ticket has been created! <b>This is ticket #{ticket_id}</b>", parse_mode=ParseMode.HTML)
    context.user_data.clear()
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancels the ticket creation process."""
    await update.message.reply_text('Ticket creation has been cancelled.', reply_markup=ReplyKeyboardRemove())
    context.user_data.clear()
    return ConversationHandler.END

# --- Live Chat and Staff Commands ---
async def switch_ticket(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allows staff to switch their active chat to a specific ticket."""
    staff_id = str(update.effective_user.id)
    if int(staff_id) not in ADMIN_IDS.union(WORKER_IDS):
        await update.message.reply_text("This command is for staff only.")
        return

    try:
        ticket_id = context.args[0]
        if ticket_id not in OPEN_TICKETS:
            await update.message.reply_text(f"Error: Ticket #{ticket_id} is not open or does not exist.")
            return

        # Set the staff member's active chat
        ACTIVE_CHATS[staff_id] = ticket_id
        user_data['active_chats'] = ACTIVE_CHATS
        save_user_data(user_data)

        customer_name = OPEN_TICKETS[ticket_id]['customer_name']
        await update.message.reply_text(f"✅ You are now actively talking to <b>{html.escape(customer_name)}</b> (Ticket #{ticket_id}).", parse_mode=ParseMode.HTML)
    except IndexError:
        await update.message.reply_text("Usage: /switch <ticket_id>")

async def handle_live_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles messages for the live chat system between customers and staff."""
    user = update.effective_user
    user_id_str = str(user.id)

    # Check for a group order link
    if update.message.text and ("grubhub.com/e/g/" in update.message.text or "doordash.com/g/" in update.message.text):
        await check_group_order(update, context)
        return

    # --- Message from a Staff Member ---
    if user.id in ADMIN_IDS.union(WORKER_IDS):
        active_ticket_id = ACTIVE_CHATS.get(user_id_str)
        if not active_ticket_id:
            await update.message.reply_text("You are not currently in a ticket. Use <code>/switch &lt;ticket_id&gt;</code> to connect.", parse_mode=ParseMode.HTML)
            return
        if active_ticket_id not in OPEN_TICKETS:
            await update.message.reply_text(f"Error: Your active ticket (#{active_ticket_id}) appears to be closed.", parse_mode=ParseMode.HTML)
            return

        customer_id = OPEN_TICKETS[active_ticket_id]['customer_id']
        staff_name = html.escape(user.first_name)

        # 1. Relay message to the customer
        try:
            if update.message.text:
                await context.bot.send_message(chat_id=customer_id, text=f"<b>{staff_name}:</b> {html.escape(update.message.text)}", parse_mode=ParseMode.HTML)
            elif update.message.photo:
                await context.bot.send_photo(chat_id=customer_id, photo=update.message.photo[-1].file_id, caption=f"Photo from <b>{staff_name}</b>", parse_mode=ParseMode.HTML)
            elif update.message.sticker:
                await context.bot.send_sticker(chat_id=customer_id, sticker=update.message.sticker.file_id)
        except Exception as e:
            logger.error(f"Failed to send staff message to customer {customer_id}: {e}")
            await update.message.reply_text("❌ Could not send message. The user may have blocked the bot.")
            return

        # 2. Broadcast message to other staff members in the same ticket for collaboration
        broadcast_context = f"📤 <b>[To Ticket #{active_ticket_id}] {staff_name}</b> sent:"
        for staff_id_str, ticket_id in ACTIVE_CHATS.items():
            if ticket_id == active_ticket_id and staff_id_str != user_id_str:
                try:
                    await context.bot.send_message(chat_id=int(staff_id_str), text=broadcast_context, parse_mode=ParseMode.HTML)
                    await context.bot.forward_message(chat_id=int(staff_id_str), from_chat_id=user.id, message_id=update.message.id)
                except Exception as e:
                    logger.error(f"Failed to broadcast staff message to {staff_id_str}: {e}")
        return

    # --- Message from a Customer ---
    customer_ticket_id = None
    for tid, tdata in OPEN_TICKETS.items():
        if tdata['customer_id'] == user.id:
            customer_ticket_id = tid
            break

    if not customer_ticket_id:
        await update.message.reply_text("I can't find an open ticket for you. Please use /start to create one.")
        return

    # Find which staff are actively listening to this ticket
    listening_staff_ids = [int(sid) for sid, tid in ACTIVE_CHATS.items() if tid == customer_ticket_id]

    if not listening_staff_ids:
        logger.info(f"Message from customer in ticket {customer_ticket_id} has no active listeners.")
        # Optionally, you can ping all staff here as a fallback
        return

    # Relay the customer's message to all listening staff
    customer_name = html.escape(user.first_name)
    if update.message.text:
        info_message = f"💬 <b>[Ticket #{customer_ticket_id}] {customer_name}:</b> {html.escape(update.message.text)}"
        for staff_id in listening_staff_ids:
            try:
                await context.bot.send_message(chat_id=staff_id, text=info_message, parse_mode=ParseMode.HTML)
            except Exception as e:
                logger.error(f"Failed to send text to staff {staff_id}: {e}")
    elif update.message.photo:
        info_message = f"🖼️ <b>[Ticket #{customer_ticket_id}] {customer_name}</b> sent a photo."
        photo_id = update.message.photo[-1].file_id
        for staff_id in listening_staff_ids:
            try:
                await context.bot.send_photo(chat_id=staff_id, photo=photo_id, caption=info_message, parse_mode=ParseMode.HTML)
            except Exception as e:
                logger.error(f"Failed to send photo to staff {staff_id}: {e}")
    elif update.message.sticker:
        info_message = f"✨ <b>[Ticket #{customer_ticket_id}] {customer_name}</b> sent a sticker."
        sticker_id = update.message.sticker.file_id
        for staff_id in listening_staff_ids:
            try:
                await context.bot.send_message(chat_id=staff_id, text=info_message, parse_mode=ParseMode.HTML)
                await context.bot.send_sticker(chat_id=staff_id, sticker=sticker_id)
            except Exception as e:
                logger.error(f"Failed to send sticker to staff {staff_id}: {e}")

async def ping_workers(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allows a customer to ping staff if they aren't getting a response."""
    user = update.effective_user
    if user.id in ADMIN_IDS or user.id in WORKER_IDS:
        await update.message.reply_text("This command is for customers to use.")
        return

    staff_ids = ADMIN_IDS.union(WORKER_IDS)
    ping_message = f"❗️ Customer <b>{html.escape(user.first_name)}</b> (ID: <code>{user.id}</code>) is pinging for a response!"
    for staff_id in staff_ids:
        try:
            await context.bot.send_message(chat_id=staff_id, text=ping_message, parse_mode=ParseMode.HTML)
        except Exception as e:
            logger.error(f"Failed to send ping to staff {staff_id}: {e}")

    await update.message.reply_text("✅ Our workers have been notified that you are waiting.")

async def close_ticket(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allows staff to close an open ticket."""
    if update.effective_user.id not in ADMIN_IDS.union(WORKER_IDS):
        await update.message.reply_text("Only staff can use this command.")
        return

    try:
        ticket_id_to_close = context.args[0]
        if ticket_id_to_close not in OPEN_TICKETS:
            await update.message.reply_text(f"Error: Ticket #{ticket_id_to_close} is not open.")
            return

        customer_id = OPEN_TICKETS[ticket_id_to_close]['customer_id']

        # Remove ticket and any active chats associated with it
        del OPEN_TICKETS[ticket_id_to_close]
        for staff_id, active_tid in list(ACTIVE_CHATS.items()):
            if active_tid == ticket_id_to_close:
                del ACTIVE_CHATS[staff_id]

        user_data['open_tickets'] = OPEN_TICKETS
        user_data['active_chats'] = ACTIVE_CHATS
        save_user_data(user_data)

        staff_name = html.escape(update.effective_user.first_name)
        close_message = f"🔒 Your ticket (#{ticket_id_to_close}) has been closed by <b>{staff_name}</b>!"
        await context.bot.send_message(chat_id=customer_id, text=close_message, parse_mode=ParseMode.HTML)
        await update.message.reply_text(f"✅ Ticket #{ticket_id_to_close} has been closed.", parse_mode=ParseMode.HTML)

    except (IndexError, ValueError):
        await update.message.reply_text("Usage: /closeticket <ticket_id>")
    except Exception as e:
        await update.message.reply_text(f"An error occurred while closing the ticket: {e}")

# --- Key System Commands (Admin Only) ---
async def generate_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Generates a new key with a specific max cart value."""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("This command is for admins only.")
        return
    try:
        max_cart_value = float(context.args[0])
        key = ''.join(random.choices('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789', k=8))
        KEYS[key] = max_cart_value
        user_data['keys'] = KEYS
        save_user_data(user_data)

        await update.message.reply_text(f"✅ Key generated successfully!\n\n<b>Key:</b> <code>{key}</code>\n<b>Max Cart Value:</b> ${max_cart_value}", parse_mode=ParseMode.HTML)
    except (IndexError, ValueError):
        await update.message.reply_text("Usage: /genkey <max_cart_value>")

# --- Chef Status System ---
async def set_active(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sets a worker's status to active."""
    user_id = update.effective_user.id
    if user_id not in WORKER_IDS.union(ADMIN_IDS):
        await update.message.reply_text("This command is for chefs only.")
        return

    if user_id in ACTIVE_WORKER_IDS:
        await update.message.reply_text("You are already active.")
        return

    ACTIVE_WORKER_IDS.add(user_id)
    user_data['active_workers'] = list(ACTIVE_WORKER_IDS)
    save_user_data(user_data)

    await update.message.reply_text("✅ Your status has been set to ACTIVE.")

async def set_inactive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sets a worker's status to inactive."""
    user_id = update.effective_user.id
    if user_id not in WORKER_IDS.union(ADMIN_IDS):
        await update.message.reply_text("This command is for chefs only.")
        return

    if user_id not in ACTIVE_WORKER_IDS:
        await update.message.reply_text("You are already inactive.")
        return

    ACTIVE_WORKER_IDS.discard(user_id)
    user_data['active_workers'] = list(ACTIVE_WORKER_IDS)
    save_user_data(user_data)

    await update.message.reply_text("✅ Your status has been set to INACTIVE.")

# --- Customer Commands ---
async def show_active_chefs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows the number of chefs currently active."""
    num_active_chefs = len(ACTIVE_WORKER_IDS.union(ADMIN_IDS))

    if num_active_chefs > 0:
        message = f"✅ There are **{num_active_chefs}** chefs currently online and ready to assist you!"
    else:
        message = "❌ There are no chefs currently online. Please check back later or use /ping if you have an open ticket."

    await update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)

async def check_group_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Checks the total of a Grubhub or DoorDash group order link."""
    user_message = update.message.text

    # Check for both Grubhub and DoorDash group order links
    grubhub_link = re.search(r"https://www\.grubhub\.com/e/g/(\w+)", user_message)
    doordash_link = re.search(r"https://www\.doordash\.com/g/(\w+)", user_message)

    if not (grubhub_link or doordash_link):
        await update.message.reply_text("Please provide a valid Grubhub or DoorDash group order link. Use the format: `/check <link>`", parse_mode=ParseMode.MARKDOWN)
        return

    group_order_id = grubhub_link.group(1) if grubhub_link else doordash_link.group(1)
    platform = "Grubhub" if grubhub_link else "DoorDash"

    await update.message.reply_text(f"Thank you! Please wait a moment while I check the total for your {platform} group order...")

    try:
        if openai_client:
            # Prepare the prompt for the LLM
            prompt_text = (
                "You are an expert at analyzing group order links and extracting the total amount. "
                f"I need you to visit the following {platform} group order link and find the grand total, including all taxes and fees. "
                "Only respond with the total amount as a floating-point number. Do not include any text, currency symbols, or extra information. "
                f"If you cannot find a total, respond with '0.00'.\n\nLink: {user_message}"
            )

            completion = openai_client.chat.completions.create(
                model="gpt-5",
                messages=[
                    {"role": "user", "content": prompt_text}
                ]
            )

            total_str = completion.choices[0].message.content.strip()
            total = float(total_str)

            if total > 0:
                await update.message.reply_text(f"✅ The current total for your group order is: <b>${total:.2f}</b>", parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text("❌ I was unable to find the total for that group order. Please ensure the link is active and try again later.")
        else:
            await update.message.reply_text("Error: OpenAI client is not configured. Please set OPENAI_API_KEY in your environment variables.")

    except ValueError:
        await update.message.reply_text("❌ There was an error processing the total from the link. The total may be unavailable or invalid.")
    except Exception as e:
        logger.error(f"Error checking group order: {e}")
        await update.message.reply_text(f"An unexpected error occurred while checking the link. Please try again.")

# --- Admin Commands ---
async def show_admin_commands(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows all commands available to admins and workers."""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("This command is for admins only.")
        return

    admin_commands = (
        "<b><u>Admin Commands:</u></b>\n\n"
        "<code>/coms</code> - Show all admin and staff commands.\n"
        "<code>/genkey &lt;max_value&gt;</code> - Generate a new key with a max cart value.\n"
        "<code>/addworker &lt;user_id&gt;</code> - Add a user as a worker.\n"
        "<code>/removeworker &lt;user_id&gt;</code> - Remove a user from workers.\n"
        "<code>/toggleservice &lt;service_key&gt;</code> - Enable/disable a service.\n\n"
        "<b><u>Staff Commands:</u></b>\n\n"
        "<code>/active</code> - Set your status to active.\n"
        "<code>/inactive</code> - Set your status to inactive.\n"
        "<code>/switch &lt;ticket_id&gt;</code> - Start a conversation with a customer.\n"
        "<code>/closeticket &lt;ticket_id&gt;</code> - Close a customer's ticket."
    )
    await update.message.reply_text(admin_commands, parse_mode=ParseMode.HTML)

async def add_worker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Adds a new worker."""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("This command is for admins only.")
        return

    try:
        worker_id = int(context.args[0])
        if worker_id in WORKER_IDS:
            await update.message.reply_text(f"User {worker_id} is already a worker.")
            return

        WORKER_IDS.add(worker_id)
        user_data['workers'] = list(WORKER_IDS)
        save_user_data(user_data)

        await update.message.reply_text(f"✅ User {worker_id} has been added as a worker.")
    except (IndexError, ValueError):
        await update.message.reply_text("Usage: /addworker <user_id>")

async def remove_worker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Removes a worker."""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("This command is for admins only.")
        return

    try:
        worker_id = int(context.args[0])
        if worker_id not in WORKER_IDS:
            await update.message.reply_text(f"User {worker_id} is not a worker.")
            return

        WORKER_IDS.discard(worker_id)
        ACTIVE_WORKER_IDS.discard(worker_id)
        user_data['workers'] = list(WORKER_IDS)
        user_data['active_workers'] = list(ACTIVE_WORKER_IDS)
        save_user_data(user_data)

        await update.message.reply_text(f"✅ User {worker_id} has been removed from workers.")
    except (IndexError, ValueError):
        await update.message.reply_text("Usage: /removeworker <user_id>")

async def toggle_service(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Toggles a service on/off."""
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("This command is for admins only.")
        return

    try:
        service_key = context.args[0]
        if service_key not in SERVICES:
            await update.message.reply_text(f"Service '{service_key}' not found.")
            return

        SERVICE_STATUS[service_key] = not SERVICE_STATUS.get(service_key, True)
        user_data['service_status'] = SERVICE_STATUS
        save_user_data(user_data)

        status = "ENABLED" if SERVICE_STATUS[service_key] else "DISABLED"
        service_name = SERVICES[service_key]['ticket_name']
        await update.message.reply_text(f"✅ {service_name} has been {status}.")
    except IndexError:
        await update.message.reply_text("Usage: /toggleservice <service_key>")

async def show_customer_commands(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows all commands available to customers."""
    customer_commands = (
        "<b><u>Aufein Eats Customer Commands:</u></b>\n\n"
        "<code>/start</code> - Show the welcome message and main menu.\n"
        "<code>/create &lt;key&gt;</code> - Start an order with a key you already have.\n"
        "<code>/buykey</code> - Purchase a new key using various payment methods.\n"
        "<code>/chefs</code> - See how many staff members are online.\n"
        "<code>/ping</code> - Ping a staff member if you have a ticket and need assistance.\n"
        "<code>/check &lt;link&gt;</code> - Check the total of a group order link."
    )
    await update.message.reply_text(customer_commands, parse_mode=ParseMode.HTML)

# --- Error Handler ---
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the error and send a telegram message to notify the developer."""
    logger.error(msg="Exception while handling an update:", exc_info=context.error)

    # Get the traceback as a string
    tb_list = traceback.format_exception(None, context.error, context.error.__traceback__)
    tb_string = ''.join(tb_list)

    # Build the message with some markup and additional information about what happened
    update_str = update.to_dict() if isinstance(update, Update) else str(update)
    message = (
        f"An exception was raised while handling an update\n"
        f"<pre>update = {html.escape(json.dumps(update_str, indent=2, ensure_ascii=False))}"
        "</pre>\n\n"
        f"<pre>context.chat_data = {html.escape(str(context.chat_data))}</pre>\n\n"
        f"<pre>context.user_data = {html.escape(str(context.user_data))}</pre>\n\n"
        f"<pre>{html.escape(tb_string)}</pre>"
    )

    # Send error to admin
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                chat_id=admin_id, text=message[:4096], parse_mode=ParseMode.HTML
            )
        except Exception:
            pass

def main() -> None:
    """Run the bot."""

    # Create the Application
    application = Application.builder().token(BOT_TOKEN).build()

    # Start the web server in the background
    keep_alive(application)

    # Command handlers
    application.add_handler(CommandHandler("start", start_simple))
    application.add_handler(CommandHandler("create", create_order))
    application.add_handler(CommandHandler("buykey", buy_key_menu))
    application.add_handler(CommandHandler("ping", ping_workers))
    application.add_handler(CommandHandler("chefs", show_active_chefs))
    application.add_handler(CommandHandler("check", check_group_order))
    application.add_handler(CommandHandler("coms", show_admin_commands))
    application.add_handler(CommandHandler("genkey", generate_key))
    application.add_handler(CommandHandler("addworker", add_worker))
    application.add_handler(CommandHandler("removeworker", remove_worker))
    application.add_handler(CommandHandler("toggleservice", toggle_service))
    application.add_handler(CommandHandler("switch", switch_ticket))
    application.add_handler(CommandHandler("closeticket", close_ticket))
    application.add_handler(CommandHandler("active", set_active))
    application.add_handler(CommandHandler("inactive", set_inactive))

    # Conversation handler for ticket creation
    ticket_conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(start_ticket_process, pattern="^start_ticket_")],
        states={
            GATHER_RESTAURANT: [MessageHandler(filters.TEXT & ~filters.COMMAND, gather_restaurant)],
            GATHER_ADDRESS: [MessageHandler(filters.TEXT & ~filters.COMMAND, gather_address)],
            GATHER_INSTRUCTIONS: [MessageHandler(filters.TEXT & ~filters.COMMAND, gather_instructions)],
            GATHER_TOTAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, gather_total)],
            GATHER_PHOTO: [MessageHandler(filters.PHOTO, gather_photo)],
            GATHER_TIP: [MessageHandler(filters.TEXT & ~filters.COMMAND, end_ticket_process)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        per_message=False,
        per_chat=True,
        per_user=True,
    )

    # Add handlers - order matters!
    application.add_handler(ticket_conv_handler)
    application.add_handler(CallbackQueryHandler(show_menu_from_callback, pattern="^show_main_menu$"))
    application.add_handler(CallbackQueryHandler(direct_sites_menu, pattern="^direct_sites_menu$"))
    application.add_handler(CallbackQueryHandler(buy_key_menu, pattern="^buy_key_menu$"))
    application.add_handler(CallbackQueryHandler(handle_payment_selection, pattern="^buy_"))

    # Live chat handler - handles both text and photos after all other handlers
    application.add_handler(MessageHandler((filters.TEXT | filters.PHOTO | filters.STICKER) & ~filters.COMMAND, handle_live_chat))

    # Error handler
    application.add_error_handler(error_handler)

    # Run the bot
    print("Bot is starting...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main()