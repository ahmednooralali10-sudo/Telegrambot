import os
import json
import threading
import telebot
import requests
from flask import Flask

# قراءة الإعدادات من متغيرات البيئة في Render
BOT_TOKEN = os.environ.get("BOT_TOKEN")
BASE_URL = os.environ.get("API_BASE_URL", "https://ah-spam-room-api-90bt.onrender.com").rstrip("/")
DEFAULT_MAX_SLOTS = int(os.environ.get("DEFAULT_MAX_SLOTS", "2"))

# قراءة معرفات الأدمن مفصولة بفاصلة مثل: 123456789,987654321
raw_admins = os.environ.get("ADMIN_IDS", "")
ENV_ADMINS = {int(x.strip()) for x in raw_admins.split(",") if x.strip().isdigit()}

if not BOT_TOKEN:
    raise RuntimeError("متغير BOT_TOKEN غير موجود في إعدادات Render!")

DATA_FILE = "bot_data.json"
data_lock = threading.Lock()

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)


def load_data():
    if not os.path.exists(DATA_FILE):
        return {
            "active_uids": {},       # uid -> {"owner": user_id, "username": str}
            "user_limits": {},       # str(user_id) -> int
            "banned_users": [],      # [user_id, ...]
            "extra_admins": [],      # [user_id, ...]
            "bot_enabled": True,     # وضع الصيانة
        }
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("active_uids", {})
            data.setdefault("user_limits", {})
            data.setdefault("banned_users", [])
            data.setdefault("extra_admins", [])
            data.setdefault("bot_enabled", True)
            return data
    except Exception:
        return {
            "active_uids": {},
            "user_limits": {},
            "banned_users": [],
            "extra_admins": [],
            "bot_enabled": True,
        }


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def is_admin(user_id, data=None):
    if user_id in ENV_ADMINS:
        return True
    if data is None:
        data = load_data()
    return user_id in data.get("extra_admins", [])


def get_user_limit(user_id, data):
    return int(data.get("user_limits", {}).get(str(user_id), DEFAULT_MAX_SLOTS))


def get_user_active_uids(user_id, data):
    return [
        uid for uid, info in data.get("active_uids", {}).items()
        if info.get("owner") == user_id
    ]


def check_access(message):
    user_id = message.from_user.id
    with data_lock:
        data = load_data()
        admin = is_admin(user_id, data)
        if not data.get("bot_enabled", True) and not admin:
            bot.reply_to(message, "البوت في وضع الصيانة حالياً، يرجى المحاولة لاحقاً.")
            return False
        if user_id in data.get("banned_users", []) and not admin:
            bot.reply_to(message, "تم حظرك من استخدام البوت.")
            return False
    return True


# ==================== أوامر الأعضاء ====================

@bot.message_handler(commands=["start", "help"])
def send_help(message):
    if not check_access(message):
        return

    user_id = message.from_user.id
    with data_lock:
        data = load_data()
        slots = get_user_active_uids(user_id, data)
        limit = get_user_limit(user_id, data)
        admin = is_admin(user_id, data)

    text = (
        "أهلاً بك يا مهدي! إليك الأوامر المسموحة لك:\n\n"
        "• `/star <uid>` أو `/run <uid>` — تشغيل العملية لـ UID\n"
        "• `/stop <uid>` — إيقاف عملية قمت بتشغيلها أنت فقط\n"
        "• `/myslots` — عرض مقاعدك النشطة وحدّك الأقصى\n"
        "• `/stopall` — إيقاف جميع مقاعدك النشطة دفعة واحدة\n"
        "• `/help` — عرض قائمة الأوامر\n\n"
        f"حالة مقاعدك الحالية: `{len(slots)}/{limit}`"
    )

    if admin:
        text += (
            "\n\n*لوحة أوامر الأدمن:*\n"
            "• `/active` — عرض جميع العمليات النشطة وأصحابها\n"
            "• `/fstop <uid>` — إيقاف إجباري لأي UID\n"
            "• `/fstopall` — إيقاف إجباري لجميع العمليات في البوت\n"
            "• `/setslots <user_id> <عدد>` — تحديد عدد المقاعد لمستخدم\n"
            "• `/ban <user_id>` — حظر مستخدم\n"
            "• `/unban <user_id>` — فك الحظر عن مستخدم\n"
            "• `/addadmin <user_id>` — رفع مستخدم كأدمن\n"
            "• `/deladmin <user_id>` — إزالة أدمن\n"
            "• `/maintenance on|off` — تفعيل أو إيقاف وضع الصيانة\n"
            "• `/stats` — إحصائيات البوت"
        )

    bot.reply_to(message, text, parse_mode="Markdown")


@bot.message_handler(commands=["myslots"])
def my_slots(message):
    if not check_access(message):
        return

    user_id = message.from_user.id
    with data_lock:
        data = load_data()
        slots = get_user_active_uids(user_id, data)
        limit = get_user_limit(user_id, data)

    if not slots:
        bot.reply_to(message, f"لا تملك أي مقاعد نشطة حالياً (`0/{limit}`).", parse_mode="Markdown")
        return

    formatted = "\n".join(f"• `{uid}`" for uid in slots)
    bot.reply_to(
        message,
        f"مقاعدك النشطة (`{len(slots)}/{limit}`):\n{formatted}",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["star", "run"])
def run_action(message):
    if not check_access(message):
        return

    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name or str(user_id)
    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "اكتب الأمر بالشكل الصحيح: `/star 12345678`", parse_mode="Markdown")
        return

    uid = parts[1].strip()

    with data_lock:
        data = load_data()
        active_uids = data["active_uids"]
        user_slots = get_user_active_uids(user_id, data)
        limit = get_user_limit(user_id, data)

        if uid in active_uids and active_uids[uid]["owner"] != user_id:
            bot.reply_to(message, f"الـ `{uid}` قيد التشغيل حالياً بواسطة مستخدم آخر.", parse_mode="Markdown")
            return

        if uid not in active_uids and len(user_slots) >= limit:
            bot.reply_to(
                message,
                f"وصلت للحد الأقصى المسموح لك (`{limit}` مقاعد).\n"
                "أوقف أحد مقاعدك أولاً عبر `/stop <uid>`.",
                parse_mode="Markdown",
            )
            return

    url = f"{BASE_URL}/spam/{uid}"
    try:
        res = requests.get(url, timeout=25)
        with data_lock:
            data = load_data()
            if res.ok:
                data["active_uids"][uid] = {"owner": user_id, "username": username}
                save_data(data)
            updated_slots = get_user_active_uids(user_id, data)
            limit = get_user_limit(user_id, data)

        bot.reply_to(
            message,
            f"تم إرسال طلب التشغيل للـ UID: `{uid}`\n"
            f"مقاعدك النشطة: `{len(updated_slots)}/{limit}`\n"
            f"الحالة: `{res.status_code}`\n"
            f"الرد:\n```text\n{res.text[:1500]}\n```",
            parse_mode="Markdown",
        )
    except requests.RequestException as e:
        bot.reply_to(message, f"حدث خطأ أثناء الاتصال بالـ API:\n`{e}`", parse_mode="Markdown")


@bot.message_handler(commands=["stop"])
def stop_action(message):
    if not check_access(message):
        return

    user_id = message.from_user.id
    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "اكتب الأمر بالشكل الصحيح: `/stop 12345678`", parse_mode="Markdown")
        return

    uid = parts[1].strip()

    with data_lock:
        data = load_data()
        info = data["active_uids"].get(uid)
        admin = is_admin(user_id, data)

        if info is not None and info["owner"] != user_id and not admin:
            bot.reply_to(
                message,
                f"لا يمكنك إيقاف `{uid}` لأن الذي شغّله مستخدم آخر.",
                parse_mode="Markdown",
            )
            return

    url = f"{BASE_URL}/stop/{uid}"
    try:
        res = requests.get(url, timeout=25)
        with data_lock:
            data = load_data()
            if uid in data["active_uids"]:
                data["active_uids"].pop(uid, None)
                save_data(data)
            updated_slots = get_user_active_uids(user_id, data)
            limit = get_user_limit(user_id, data)

        bot.reply_to(
            message,
            f"تم إرسال طلب الإيقاف للـ UID: `{uid}`\n"
            f"مقاعدك النشطة الآن: `{len(updated_slots)}/{limit}`\n"
            f"الحالة: `{res.status_code}`\n"
            f"الرد:\n```text\n{res.text[:1500]}\n```",
            parse_mode="Markdown",
        )
    except requests.RequestException as e:
        bot.reply_to(message, f"حدث خطأ أثناء الاتصال بالـ API:\n`{e}`", parse_mode="Markdown")


@bot.message_handler(commands=["stopall"])
def stop_my_all(message):
    if not check_access(message):
        return

    user_id = message.from_user.id
    with data_lock:
        data = load_data()
        slots = get_user_active_uids(user_id, data)

    if not slots:
        bot.reply_to(message, "لا تملك أي مقاعد نشطة لإيقافها.")
        return

    stopped = []
    for uid in slots:
        try:
            requests.get(f"{BASE_URL}/stop/{uid}", timeout=20)
            stopped.append(uid)
        except requests.RequestException:
            pass

    with data_lock:
        data = load_data()
        for uid in stopped:
            data["active_uids"].pop(uid, None)
        save_data(data)

    bot.reply_to(
        message,
        f"تم إيقاف `{len(stopped)}` من مقاعدك النشطة.",
        parse_mode="Markdown",
    )


# ==================== أوامر الأدمن ====================

def admin_only(message):
    with data_lock:
        if not is_admin(message.from_user.id):
            bot.reply_to(message, "هذا الأمر مخصص للأدمن فقط.")
            return False
    return True


@bot.message_handler(commands=["active"])
def admin_active_list(message):
    if not admin_only(message):
        return

    with data_lock:
        data = load_data()
        active_uids = data["active_uids"]

    if not active_uids:
        bot.reply_to(message, "لا توجد أي عمليات نشطة حالياً.")
        return

    lines = [
        f"• `{uid}` — بواسطة `{info.get('username')}` (`{info.get('owner')}`)"
        for uid, info in active_uids.items()
    ]
    bot.reply_to(message, "العمليات النشطة حالياً:\n\n" + "\n".join(lines), parse_mode="Markdown")


@bot.message_handler(commands=["fstop"])
def admin_force_stop(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "الاستخدام: `/fstop <uid>`", parse_mode="Markdown")
        return

    uid = parts[1].strip()
    try:
        res = requests.get(f"{BASE_URL}/stop/{uid}", timeout=25)
        with data_lock:
            data = load_data()
            data["active_uids"].pop(uid, None)
            save_data(data)
        bot.reply_to(
            message,
            f"تم الإيقاف الإجباري لـ `{uid}` (الحالة: `{res.status_code}`).",
            parse_mode="Markdown",
        )
    except requests.RequestException as e:
        bot.reply_to(message, f"خطأ أثناء الاتصال: `{e}`", parse_mode="Markdown")


@bot.message_handler(commands=["fstopall"])
def admin_force_stop_all(message):
    if not admin_only(message):
        return

    with data_lock:
        data = load_data()
        uids = list(data["active_uids"].keys())

    if not uids:
        bot.reply_to(message, "لا توجد أي عمليات نشطة لإيقافها.")
        return

    for uid in uids:
        try:
            requests.get(f"{BASE_URL}/stop/{uid}", timeout=20)
        except requests.RequestException:
            pass

    with data_lock:
        data = load_data()
        data["active_uids"] = {}
        save_data(data)

    bot.reply_to(message, f"تم إيقاف جميع العمليات النشطة (`{len(uids)}`).", parse_mode="Markdown")


@bot.message_handler(commands=["setslots"])
def admin_set_slots(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        bot.reply_to(message, "الاستخدام: `/setslots <user_id> <عدد_المقاعد>`", parse_mode="Markdown")
        return

    target_id = parts[1]
    new_limit = int(parts[2])

    with data_lock:
        data = load_data()
        data["user_limits"][target_id] = new_limit
        save_data(data)

    bot.reply_to(
        message,
        f"تم تحديث الحد الأقصى للمستخدم `{target_id}` إلى `{new_limit}` مقعد.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["ban"])
def admin_ban(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "الاستخدام: `/ban <user_id>`", parse_mode="Markdown")
        return

    target_id = int(parts[1])
    with data_lock:
        data = load_data()
        if target_id not in data["banned_users"]:
            data["banned_users"].append(target_id)
            save_data(data)

    bot.reply_to(message, f"تم حظر المستخدم `{target_id}`.", parse_mode="Markdown")


@bot.message_handler(commands=["unban"])
def admin_unban(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "الاستخدام: `/unban <user_id>`", parse_mode="Markdown")
        return

    target_id = int(parts[1])
    with data_lock:
        data = load_data()
        if target_id in data["banned_users"]:
            data["banned_users"].remove(target_id)
            save_data(data)

    bot.reply_to(message, f"تم فك الحظر عن المستخدم `{target_id}`.", parse_mode="Markdown")


@bot.message_handler(commands=["addadmin"])
def admin_add_admin(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "الاستخدام: `/addadmin <user_id>`", parse_mode="Markdown")
        return

    target_id = int(parts[1])
    with data_lock:
        data = load_data()
        if target_id not in data["extra_admins"]:
            data["extra_admins"].append(target_id)
            save_data(data)

    bot.reply_to(message, f"تمت إضافة `{target_id}` كأدمن.", parse_mode="Markdown")


@bot.message_handler(commands=["deladmin"])
def admin_del_admin(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 2 or not parts[1].isdigit():
        bot.reply_to(message, "الاستخدام: `/deladmin <user_id>`", parse_mode="Markdown")
        return

    target_id = int(parts[1])
    with data_lock:
        data = load_data()
        if target_id in data["extra_admins"]:
            data["extra_admins"].remove(target_id)
            save_data(data)

    bot.reply_to(message, f"تمت إزالة `{target_id}` من الأدمن.", parse_mode="Markdown")


@bot.message_handler(commands=["maintenance"])
def admin_maintenance(message):
    if not admin_only(message):
        return

    parts = message.text.strip().split()
    if len(parts) != 2 or parts[1].lower() not in ("on", "off"):
        bot.reply_to(message, "الاستخدام: `/maintenance on` أو `/maintenance off`", parse_mode="Markdown")
        return

    enabled = parts[1].lower() == "off"
    with data_lock:
        data = load_data()
        data["bot_enabled"] = enabled
        save_data(data)

    status_text = "تم إيقاف وضع الصيانة (البوت متاح للجميع)." if enabled else "تم تفعيل وضع الصيانة (البوت للأدمن فقط)."
    bot.reply_to(message, status_text)


@bot.message_handler(commands=["stats"])
def admin_stats(message):
    if not admin_only(message):
        return

    with data_lock:
        data = load_data()
        active_count = len(data["active_uids"])
        banned_count = len(data["banned_users"])
        custom_limits = len(data["user_limits"])
        mode = "يعمل" if data.get("bot_enabled", True) else "وضع صيانة"

    bot.reply_to(
        message,
        f"*إحصائيات البوت:*\n"
        f"• الحالة: `{mode}`\n"
        f"• العمليات النشطة: `{active_count}`\n"
        f"• المحظورون: `{banned_count}`\n"
        f"• حسابات بحدود مخصصة: `{custom_limits}`",
        parse_mode="Markdown",
    )


# ==================== سيرفر الويب لـ Render ====================

@app.route("/")
def health_check():
    return "Bot is running!", 200


def run_bot():
    bot.remove_webhook()
    bot.infinity_polling(skip_pending=True, timeout=60, long_polling_timeout=60)


if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
