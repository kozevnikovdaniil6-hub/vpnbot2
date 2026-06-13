import os
import requests
import re
import yaml
import threading
import time
from flask import Flask, request, jsonify
import telegram
from telegram import Update, Bot
from telegram.ext import ExtBot

BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("No BOT_TOKEN set")

bot = telegram.Bot(token=BOT_TOKEN)
app = Flask(__name__)

# --- Хранилище последних конфигов (в памяти) ---
last_config = {
    "yaml": None,
    "raw_links": [],
    "last_update": 0,
    "proxy_count": 0
}

# --- Источники (расширенные, много серверов) ---
SOURCES = [
    "https://raw.githubusercontent.com/coldwater-10/V2Hub2/main/merged",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/All_Configs_Sub.txt",
    "https://raw.githubusercontent.com/MahanKenway/Freedom-V2Ray/main/configs/mix.txt",
    "https://raw.githubusercontent.com/ninjastrikers/Nexus-nodes/main/configs/all.txt",
    "https://raw.githubusercontent.com/ninjastrikers/Nexus-nodes/main/configs/light.txt",
    "https://raw.githubusercontent.com/pawdroid/Free-servers/main/sub",
    "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt",
]

def fetch_configs():
    """Собирает все сырые ссылки из источников"""
    links = set()
    for url in SOURCES:
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                found = re.findall(r'(?:vmess|vless|trojan|ss)://[A-Za-z0-9+/=_-]+', r.text)
                links.update(found)
        except:
            pass
    return list(links)

def build_clash_yaml(links, max_proxies=300):
    """Генерирует Clash YAML из ссылок"""
    proxies = []
    idx = 0
    for link in links:
        if idx >= max_proxies:
            break
        proxy = None
        if link.startswith("vmess://"):
            import json, base64
            try:
                data = json.loads(base64.b64decode(link[8:]).decode())
                proxy = {
                    "name": f"vm_{idx}",
                    "type": "vmess",
                    "server": data.get("add", ""),
                    "port": int(data.get("port", 0)),
                    "uuid": data.get("id", ""),
                    "alterId": data.get("aid", 0),
                    "cipher": data.get("scy", "auto"),
                    "udp": True
                }
                if data.get("tls") == "tls":
                    proxy["tls"] = True
                    proxy["skip-cert-verify"] = True
                idx += 1
            except:
                pass
        elif link.startswith("vless://"):
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(link)
            if parsed.hostname and parsed.port:
                q = parse_qs(parsed.query)
                proxy = {
                    "name": f"vl_{idx}",
                    "type": "vless",
                    "server": parsed.hostname,
                    "port": parsed.port,
                    "uuid": parsed.username,
                    "encryption": q.get("encryption", ["none"])[0],
                    "udp": True
                }
                if q.get("security", ["none"])[0] == "tls":
                    proxy["tls"] = True
                    proxy["skip-cert-verify"] = True
                idx += 1
        elif link.startswith("trojan://"):
            from urllib.parse import urlparse
            parsed = urlparse(link)
            if parsed.hostname and parsed.port:
                proxy = {
                    "name": f"tr_{idx}",
                    "type": "trojan",
                    "server": parsed.hostname,
                    "port": parsed.port,
                    "password": parsed.username,
                    "udp": True,
                    "tls": True,
                    "skip-cert-verify": True
                }
                idx += 1
        elif link.startswith("ss://"):
            body = link[5:].split("#")[0]
            if "@" in body:
                method_pass, server_port = body.split("@")
                if ":" in method_pass:
                    method, password = method_pass.split(":", 1)
                    server, port = server_port.split(":")
                    proxy = {
                        "name": f"ss_{idx}",
                        "type": "ss",
                        "server": server,
                        "port": int(port),
                        "cipher": method,
                        "password": password,
                        "udp": True
                    }
                    idx += 1
        if proxy and proxy.get("server") and proxy.get("port"):
            proxies.append(proxy)

    if not proxies:
        return None

    config = {
        "proxies": proxies,
        "proxy-groups": [
            {"name": "PROXY", "type": "select", "proxies": [p["name"] for p in proxies] + ["DIRECT"]}
        ],
        "rules": ["MATCH,PROXY"]
    }
    return yaml.dump(config, allow_unicode=True, sort_keys=False)

def update_configs():
    """Фоновая задача обновления конфигов"""
    global last_config
    print("🔄 Обновление конфигов...")
    raw_links = fetch_configs()
    if not raw_links:
        print("❌ Не удалось получить ссылки")
        return
    yaml_str = build_clash_yaml(raw_links)
    if yaml_str:
        last_config = {
            "yaml": yaml_str,
            "raw_links": raw_links,
            "last_update": int(time.time()),
            "proxy_count": len(yaml_str.split('name:')) - 1  # примерное число прокси
        }
        print(f"✅ Обновлено: {len(raw_links)} ссылок, {last_config['proxy_count']} прокси")
    else:
        print("⚠️ Не удалось собрать YAML, сохраняю сырые ссылки")
        last_config = {
            "yaml": None,
            "raw_links": raw_links,
            "last_update": int(time.time()),
            "proxy_count": 0
        }

def schedule_updates(interval_hours=12):
    """Запускает периодическое обновление в фоне"""
    def run():
        while True:
            time.sleep(interval_hours * 3600)
            update_configs()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()

# --- Эндпоинты ---
@app.route("/", methods=["GET"])
def index():
    return "VPN Bot with auto-update is running"

@app.route("/health", methods=["GET"])
def health():
    return "OK", 200

@app.route(f"/{BOT_TOKEN}", methods=["POST"])
def webhook():
    update = telegram.Update.de_json(request.get_json(force=True), bot)
    chat_id = update.effective_chat.id
    text = update.message.text if update.message else ""

    if text == "/start":
        bot.send_message(chat_id, "🔐 Бот готов. Используй /get — получишь подписку в формате YAML (автообновление каждые 12 часов).")

    elif text == "/get":
        if last_config["yaml"]:
            bot.send_document(chat_id, document=("config.yaml", last_config["yaml"].encode()),
                              caption=f"✅ {last_config['proxy_count']} прокси (обновлено {time.strftime('%Y-%m-%d %H:%M', time.localtime(last_config['last_update']))})")
        elif last_config["raw_links"]:
            # fallback: отправить сырые ссылки
            bot.send_document(chat_id, document=("subscription.txt", "\n".join(last_config["raw_links"]).encode()),
                              caption="Сырые ссылки (импорт как текст)")
        else:
            bot.send_message(chat_id, "❌ Нет конфигов. Попробуй /update.")

    elif text == "/update":
        bot.send_message(chat_id, "🔄 Принудительное обновление... (до 30 сек)")
        update_configs()
        if last_config["yaml"]:
            bot.send_message(chat_id, f"✅ Обновлено. Теперь /get чтобы скачать ({last_config['proxy_count']} прокси).")
        else:
            bot.send_message(chat_id, "⚠️ Обновление не удалось, попробуй позже.")

    return "ok", 200

# --- Запуск ---
if __name__ == "__main__":
    # Первое обновление при старте
    update_configs()
    # Запускаем автообновление раз в 12 часов
    schedule_updates(interval_hours=12)
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)