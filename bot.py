import asyncio
import json
import os
import platform
import subprocess
import ipaddress
import socket
import aiohttp

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage


BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не встановлено в змінних оточення")
DATA_FILE = "ips.json"

def load_data():
    if not os.path.exists(DATA_FILE):
        return []
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return []


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def is_valid_ip(ip_str: str) -> bool:
    try:
        ipaddress.ip_address(ip_str)
        return True
    except ValueError:
        return False


def ping_ip(ip_str: str) -> bool:
    param = "-n" if platform.system().lower() == "windows" else "-c"
    try:
        result = subprocess.run(
            ["ping", param, "1", ip_str],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0
    except Exception:
        return False


def describe_ip(ip_str: str) -> str:
    ip = ipaddress.ip_address(ip_str)
    info = []
    info.append(f"Тип: {'IPv4' if ip.version == 4 else 'IPv6'}")
    if ip.is_private:
        info.append("Приватна адреса")
    if ip.is_loopback:
        info.append("Loopback (localhost)")
    if ip.is_global:
        info.append("Публічна (global) адреса")
    return ", ".join(info)

async def get_geo(ip: str):
    """
    Отримує гео-дані: країна, місто, провайдер
    """
    url = f"http://ip-api.com/json/{ip}?fields=status,country,city,org,query"
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            data = await resp.json()
            if data.get("status") == "success":
                return {
                    "country": data.get("country"),
                    "city": data.get("city"),
                    "org": data.get("org"),
                }
            return None

class AddIPStates(StatesGroup):
    waiting_for_ip = State()
    waiting_for_confirm = State()

confirm_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Так, зберегти ✅"),
            KeyboardButton(text="Ні, не зберігати ❌"),
        ]
    ],
    resize_keyboard=True,
    one_time_keyboard=True
)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())


@dp.message(Command("start"))
async def cmd_start(message: Message):
    text = (
        "Привіт! 👋\n"
        "Я бот для роботи з IP-адресами.\n\n"
        "Команди:\n"
        "/add_ip — додати IP-адресу\n"
        "/check <ip> — перевірити доступність IP (ping)\n"
        "/list — показати всі збережені IP\n"
        "/ns <domain> — DNS lookup\n"
        "/ipcalc <CIDR> — IP калькулятор (наприклад /ipcalc 192.168.1.10/24)\n"
    )
    await message.answer(text)

@dp.message(Command("add_ip"))
async def cmd_add_ip(message: Message, state: FSMContext):
    await message.answer("Надішліть IP-адресу, яку хочете зберегти:")
    await state.set_state(AddIPStates.waiting_for_ip)


@dp.message(AddIPStates.waiting_for_ip)
async def process_ip(message: Message, state: FSMContext):
    ip_str = message.text.strip()

    if not is_valid_ip(ip_str):
        await message.answer("Це не схоже на коректну IP-адресу. Спробуйте ще раз")
        return

    await state.update_data(ip=ip_str)

    info = describe_ip(ip_str)

    await message.answer(
        f"Ви ввели IP: `{ip_str}`\n{info}\n\n"
        "Зберегти цю IP-адресу?",
        reply_markup=confirm_keyboard,
        parse_mode="Markdown"
    )

    await state.set_state(AddIPStates.waiting_for_confirm)


@dp.message(AddIPStates.waiting_for_confirm)
async def process_confirm(message: Message, state: FSMContext):
    data = await state.get_data()
    ip_str = data["ip"]

    answer = message.text.strip().lower()

    if answer.startswith("так"):
        sure = True
    elif answer.startswith("ні"):
        sure = False
    else:
        await message.answer(
            "Будь ласка, оберіть варіант з кнопок:",
            reply_markup=confirm_keyboard
        )
        return

    reachable = ping_ip(ip_str)
    geo = await get_geo(ip_str)

    storage = load_data()
    storage.append({
        "user_id": message.from_user.id,
        "ip": ip_str,
        "sure": sure,
        "reachable": reachable,
        "geo": geo
    })
    save_data(storage)

    geo_text = ""
    if geo:
        geo_text = f"\nГео: {geo.get('country')}, {geo.get('city')} ({geo.get('org')})"

    await message.answer(
        f"IP `{ip_str}` збережено.\n"
        f"Статус: {'так, зберегти' if sure else 'ні, не зберігати'}\n"
        f"Ping: {'доступний ✅' if reachable else 'недоступний ❌'}"
        f"{geo_text}",
        reply_markup=ReplyKeyboardRemove(),
        parse_mode="Markdown"
    )

    await state.clear()

@dp.message(Command("check"))
async def cmd_check(message: Message):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Формат: /check 8.8.8.8")
        return

    ip_str = parts[1]
    if not is_valid_ip(ip_str):
        await message.answer("Це не коректна IP-адреса.")
        return

    info = describe_ip(ip_str)
    reachable = ping_ip(ip_str)

    await message.answer(
        f"IP: `{ip_str}`\n{info}\nСтатус: {'доступний ✅' if reachable else 'недоступний ❌'}",
        parse_mode="Markdown"
    )

@dp.message(Command("list"))
async def cmd_list(message: Message):
    data = load_data()
    user_ips = [row for row in data if row["user_id"] == message.from_user.id]

    if not user_ips:
        await message.answer("У вас ще немає збережених IP-адрес.")
        return

    msg = "Ваші IP-адреси:\n"

    for row in user_ips:
        status = "так" if row["sure"] else "ні"
        reach = "доступний" if row["reachable"] else "недоступний"

        geo = row.get("geo")
        if geo:
            geo_text = f"{geo.get('country')}, {geo.get('city')} ({geo.get('org')})"
        else:
            geo_text = "немає даних"

        msg += f"\n{row['ip']} — {status} — {reach} — {geo_text}"

    await message.answer(msg)

@dp.message(Command("ns"))
async def cmd_ns(message: Message):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Формат: /ns google.com")
        return

    domain = parts[1]

    try:
        host, aliases, addrs = socket.gethostbyname_ex(domain)
    except socket.gaierror:
        await message.answer("Не вдалося знайти IP для цього домену 😔")
        return

    text = f"Домен: {domain}\nОсновне ім'я: {host}\nIP адреси:\n"
    text += "\n".join(addrs)

    await message.answer(text)

@dp.message(Command("ipcalc"))
async def cmd_ipcalc(message: Message):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Формат: /ipcalc 192.168.1.10/24")
        return

    cidr = parts[1]

    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        await message.answer("Це не схоже на коректну адресу/маску.")
        return

    network_addr = net.network_address
    netmask = net.netmask
    broadcast = net.broadcast_address
    total = net.num_addresses

    hosts = list(net.hosts())
    if hosts:
        first_host = hosts[0]
        last_host = hosts[-1]
    else:
        first_host = last_host = "—"

    text = (
        f"Мережа: {network_addr}/{net.prefixlen}\n"
        f"Маска: {netmask}\n"
        f"Broadcast: {broadcast}\n"
        f"Кількість адрес: {total}\n"
        f"Перший хост: {first_host}\n"
        f"Останній хост: {last_host}"
    )

    await message.answer(text)

async def main():
    print("Бот запущений...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
