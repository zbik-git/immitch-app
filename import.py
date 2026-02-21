import os
import uuid
import json
import requests
from datetime import datetime, timezone
from PIL import Image, ImageDraw, ImageFont
import io
import threading
import time
import math

# ===================== KONFIGURACJA =====================
CONFIG_FILE = "config.json"
REMOVE_FILE = "remove_watermark.txt"
LOG_FILE = "immich_import.log"

if not os.path.exists(CONFIG_FILE):
    raise FileNotFoundError(f"Brak pliku konfiguracyjnego: {CONFIG_FILE}")

with open(CONFIG_FILE, "r", encoding="utf-8") as f:
    config = json.load(f)

IMMICH_URL = config.get("IMMICH_URL", "http://localhost:2283")
API_KEY = config.get("API_KEY", "")
IMPORT_DIR = config.get("IMPORT_DIR", "./import")
DRY_RUN = config.get("DRY_RUN", True)
MAX_PREVIEW_SIZE = config.get("MAX_PREVIEW_SIZE", 1920)
PREVIEW_QUALITY = config.get("PREVIEW_QUALITY", 72)
WATERMARK_TEXT = config.get("WATERMARK_TEXT", "PO MIĘDZY KŻ")
PORTRAIT_SIZE  = (1080, 1620)   # 2:3
LANDSCAPE_SIZE = (1620, 1080)   # 3:2

HEADERS = {"x-api-key": API_KEY}
# ======================================================

# ===================== LOGOWANIE ======================
def log(msg):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
# ======================================================

# ===================== PODSUMOWANIE =====================
SUMMARY = {
    "added_watermark": 0,
    "added_no_watermark": 0,
    "removed": 0
}

def print_summary():
    log("\n📊 PODSUMOWANIE AKCJI:")
    log(f"✅ Zdjęcia dodane z watermarkiem: {SUMMARY['added_watermark']}")
    log(f"📤 Zdjęcia dodane bez watermarka: {SUMMARY['added_no_watermark']}")
    log(f"🗑 Zdjęcia usunięte z Immich: {SUMMARY['removed']}")
# ======================================================

# ===================== IMMICH API ======================
def get_albums():
    if DRY_RUN:
        log("💡 DRY RUN: pobieranie albumów")
        return []
    r = requests.get(f"{IMMICH_URL}/api/albums", headers=HEADERS)
    r.raise_for_status()
    return r.json()

def get_album_assets(album_id):
    if DRY_RUN:
        log(f"💡 DRY RUN: pobieranie assetów albumu {album_id}")
        return []
    r = requests.get(f"{IMMICH_URL}/api/albums/{album_id}", headers=HEADERS)
    r.raise_for_status()
    return r.json().get("assets", [])

def create_album(name):
    if DRY_RUN:
        log(f"💡 DRY RUN: tworzenie albumu '{name}'")
        return f"dry_album_{uuid.uuid4()}"
    r = requests.post(f"{IMMICH_URL}/api/albums", headers=HEADERS, json={"albumName": name})
    r.raise_for_status()
    return r.json()["id"]

def upload_asset_bytes(image_bytes, filename):
    if DRY_RUN:
        log(f"💡 DRY RUN: upload pliku '{filename}'")
        return f"dry_asset_{uuid.uuid4()}"

    now = datetime.now(timezone.utc).isoformat()
    r = requests.post(
        f"{IMMICH_URL}/api/assets",
        headers=HEADERS,
        files={"assetData": (filename, image_bytes, "image/jpeg")},
        data={
            "deviceAssetId": str(uuid.uuid4()),
            "deviceId": "python-import-script",
            "fileCreatedAt": now,
            "fileModifiedAt": now
        }
    )

    if r.status_code == 200:
        data = r.json()
        if data.get("status") == "duplicate":
            log(f"⚠ Duplikat wykryty: {filename} → używam istniejącego assetu")
            return data["id"]
        else:
            raise RuntimeError(f"Nieoczekiwany status 200: {r.text}")
    elif r.status_code != 201:
        raise RuntimeError(f"Upload error {r.status_code}: {r.text}")

    return r.json()["id"]

def add_assets_to_album(album_id, asset_ids):
    if not asset_ids:
        return
    if DRY_RUN:
        log(f"💡 DRY RUN: dodawanie {len(asset_ids)} assetów do albumu {album_id}")
        return
    r = requests.put(f"{IMMICH_URL}/api/albums/{album_id}/assets", headers=HEADERS, json={"ids": asset_ids})
    r.raise_for_status()

def remove_asset(asset_id):
    if DRY_RUN:
        log(f"💡 DRY RUN: usuwanie assetu {asset_id}")
        return
    r = requests.delete(f"{IMMICH_URL}/api/assets", headers=HEADERS, json={"ids": [asset_id]})
    r.raise_for_status()
# ======================================================

# ===================== WATERMARK ======================
# ======================================================
MODES = {
    "light": {
        "line_spacing": 85,
        "line_width": 2,
        "line_alpha": 28,
        "text_alpha": 105,
        "density": 420,   # im mniejsze, tym więcej linii
    },
    "medium": {
        "line_spacing": 65,
        "line_width": 1,
        "line_alpha": 28,
        "text_alpha": 135,
        "density": 320,
    },
    "hardcore": {
        "line_spacing": 50,
        "line_width": 1,
        "line_alpha": 40,
        "text_alpha": 190,
        "density": 250,
    },
}

def apply_dense_watermark_to_bytes(
    src,
    album_name,
    quality=PREVIEW_QUALITY,
    mode="light"
):
    img = Image.open(src)
    exif_data = img.info.get("exif")
    img = img.convert("RGBA")

    # ================= ORIENTACJA + ROZMIAR =================
    w, h = img.size
    if h >= w:
        img = img.resize(PORTRAIT_SIZE, Image.LANCZOS)
    else:
        img = img.resize(LANDSCAPE_SIZE, Image.LANCZOS)

    w, h = img.size
    cfg = MODES.get(mode, MODES["medium"])

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # ================= SIATKA LINIOWA (↘ + ↙) =================
    line_color = (255, 255, 255, cfg["line_alpha"])
    spacing = cfg["line_spacing"]

    for x in range(-h, w + h, spacing):
        draw.line((x, 0, x + h, h), fill=line_color, width=cfg["line_width"])
        draw.line((x, h, x + h, 0), fill=line_color, width=cfg["line_width"])

    # ================= TEKST =================
    filename = os.path.basename(src)
    text = f"{filename} – {WATERMARK_TEXT}"

    font_size = max(11, min(w, h) // 22)
    try:
        font = ImageFont.truetype("arial.ttf", font_size)
    except IOError:
        font = ImageFont.load_default()

    text_color = (255, 255, 255, cfg["text_alpha"])
    shadow_color = (0, 0, 0, int(cfg["text_alpha"] * 0.6))

    text_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    text_draw = ImageDraw.Draw(text_layer)

    # ================= ILOŚĆ LINII ZALEŻNA OD ROZDZIELCZOŚCI =================
    diag = math.hypot(w, h)
    lines = max(3, int(diag / cfg["density"]))

    step_y = h / (lines + 1)

    for i in range(1, lines + 1):
        y = int(i * step_y)
        offset_x = (i % 2) * (w // 8)

        for x in range(-w, w * 2, w // 2):
            text_draw.text(
                (x + offset_x + 1, y + 1),
                text,
                fill=shadow_color,
                font=font
            )
            text_draw.text(
                (x + offset_x, y),
                text,
                fill=text_color,
                font=font
            )

    # ================= STAŁY KIERUNEK ↙ =================
    text_layer = text_layer.rotate(
        -45,
        center=(w // 2, h // 2),
        expand=False
    )

    overlay = Image.alpha_composite(overlay, text_layer)
    result = Image.alpha_composite(img, overlay)

    # ================= ZAPIS =================
    output = io.BytesIO()
    if exif_data:
        result.convert("RGB").save(output, "JPEG", quality=quality, exif=exif_data)
    else:
        result.convert("RGB").save(output, "JPEG", quality=quality)

    output.seek(0)
    return output
# ===================== HELPER ==========================
def remove_watermark_in_place(path, quality=95, max_size=None):
    img = Image.open(path).convert("RGB")
    if max_size:
        w, h = img.size
        scale = min(max_size / w, max_size / h, 1)
        if scale < 1:
            img = img.resize((int(w*scale), int(h*scale)), Image.LANCZOS)
    img.save(path, quality=quality)

def is_valid_image_file(filename, folder_name=None):
    if filename.startswith(".") and not filename.startswith("._"):
        if folder_name:
            log(f"⏭ Pomijam ukryty plik: {filename} w {folder_name}")
        return False
    if filename.startswith("._"):
        if folder_name:
            log(f"🗑 Usuwam plik AppleDouble: {filename} w {folder_name}")
        return False
    return filename.lower().endswith((".jpg", ".jpeg", ".png"))

def cleanup_mac_files(folder_path):
    removed = []
    for f in os.listdir(folder_path):
        if f.startswith("._"):
            try:
                os.remove(os.path.join(folder_path, f))
                removed.append(f)
            except Exception as e:
                log(f"❌ Nie udało się usunąć {f}: {e}")
    if removed:
        log(f"🗑 Usunięto pliki AppleDouble z {folder_path}: {', '.join(removed)}")
# ======================================================

# ===================== USUWANIE BRAKUJĄCYCH ZDJĘĆ ======================
def remove_deleted_assets_from_album(album_id, folder_path):
    if DRY_RUN:
        log(f"💡 DRY RUN: sprawdzanie brakujących zdjęć w {folder_path}")
        return

    assets = get_album_assets(album_id)
    local_files = set(f for f in os.listdir(folder_path) if is_valid_image_file(f))
    removed_files = []

    for asset in assets:
        filename = asset.get("originalFileName")
        asset_id = asset.get("id")
        if filename and filename not in local_files:
            remove_asset(asset_id)
            removed_files.append(filename)
            SUMMARY['removed'] += 1

    if removed_files:
        log(f"🗑 Usunięto {len(removed_files)} brakujących zdjęć z albumu '{os.path.basename(folder_path)}':")
        for f in removed_files:
            log(f"   - {f}")
# ======================================================

# ===================== IMPORT CONTROL ==================
IMPORT_PAUSE = False
IMPORT_STOP = False
CONTROL_ACTIVE = False

def import_control_thread():
    global IMPORT_PAUSE, IMPORT_STOP, CONTROL_ACTIVE
    while CONTROL_ACTIVE:
        cmd = input("\nSterowanie importem: 1=wstrzymaj, 2=wznów, 3=przerwij: ").strip()
        if cmd == "1":
            IMPORT_PAUSE = True
            print("⏸ Import wstrzymany")
        elif cmd == "2":
            IMPORT_PAUSE = False
            print("▶ Import wznowiony")
        elif cmd == "3":
            IMPORT_STOP = True
            print("⏹ Import przerwany")
            CONTROL_ACTIVE = False
            break
        else:
            print("❌ Niepoprawna komenda")
# ======================================================

# ===================== LOGIKA IMPORTU ==================
def import_photos():
    global IMPORT_PAUSE, IMPORT_STOP, CONTROL_ACTIVE
    albums = get_albums()
    for folder in os.listdir(IMPORT_DIR):
        folder_path = os.path.join(IMPORT_DIR, folder)
        if not os.path.isdir(folder_path):
            continue

        cleanup_mac_files(folder_path)

        album_id = None
        if not DRY_RUN:
            album = next((a for a in albums if a["albumName"] == folder), None)
            if album:
                album_id = album["id"]
            else:
                album_id = create_album(folder)
                albums.append({"albumName": folder, "id": album_id})
        else:
            album_id = f"dry_album_{folder}"

        existing_assets = {}
        if not DRY_RUN:
            assets = get_album_assets(album_id)
            for a in assets:
                if "originalFileName" in a:
                    existing_assets[a["originalFileName"]] = True
            remove_deleted_assets_from_album(album_id, folder_path)

        valid_files = [f for f in sorted(os.listdir(folder_path)) if is_valid_image_file(f, folder_name=folder)]
        total_files = len(valid_files)
        asset_ids_to_add = []

        CONTROL_ACTIVE = True
        threading.Thread(target=import_control_thread, daemon=True).start()
        print("Sterowanie importem: 1=wstrzymaj, 2=wznów, 3=przerwij")

        for idx, file in enumerate(valid_files, start=1):
            if IMPORT_STOP:
                log(f"⚠ Import przerwany przez użytkownika w folderze '{folder}'")
                CONTROL_ACTIVE = False
                IMPORT_PAUSE = False
                break

            while IMPORT_PAUSE:
                time.sleep(0.2)

            src = os.path.join(folder_path, file)
            if file in existing_assets:
                log(f"⚠ Pomijam duplikat w albumie: {file}")
                continue

            # używamy gęstego watermarka
            image_bytes = apply_dense_watermark_to_bytes(src, folder)
            asset_id = upload_asset_bytes(image_bytes, filename=file)
            asset_ids_to_add.append(asset_id)

            # Pasek postępu
            bar_length = 30
            filled_length = int(bar_length * idx // total_files)
            bar = '█' * filled_length + '-' * (bar_length - filled_length)
            percent = int(idx / total_files * 100)
            print(f"\r🔄 Import '{folder}': |{bar}| {percent}% ({idx}/{total_files})", end='')

        print()  # koniec paska
        add_assets_to_album(album_id, asset_ids_to_add)
        SUMMARY['added_watermark'] += len(asset_ids_to_add)
        log(f"✅ Dodano {len(asset_ids_to_add)} zdjęć do albumu '{folder}'")

        IMPORT_STOP = False
        IMPORT_PAUSE = False
        CONTROL_ACTIVE = False
# ======================================================

# ===================== REMOVE WATERMARK ACTION ==================
def remove_watermark_action():
    if not os.path.exists(REMOVE_FILE):
        log(f"Plik {REMOVE_FILE} nie istnieje. Brak zdjęć do wysłania bez watermarka.")
        return

    with open(REMOVE_FILE, "r", encoding="utf-8") as f:
        files_to_send = [line.strip() for line in f.readlines() if line.strip()]

    for file_path in files_to_send:
        if os.path.exists(file_path):
            remove_watermark_in_place(file_path)
            image_bytes = open(file_path, "rb").read()
            upload_asset_bytes(io.BytesIO(image_bytes), filename=os.path.basename(file_path))
            SUMMARY['added_no_watermark'] += 1
            log(f"📤 Wysłano {file_path} bez watermarka")
# ======================================================

# ===================== REMOVE MISSING ASSETS ==================
def remove_missing_assets():
    for folder in os.listdir(IMPORT_DIR):
        folder_path = os.path.join(IMPORT_DIR, folder)
        if not os.path.isdir(folder_path):
            continue
        album_id = None
        if not DRY_RUN:
            albums = get_albums()
            album = next((a for a in albums if a["albumName"] == folder), None)
            if album:
                album_id = album["id"]
            else:
                continue
        else:
            album_id = f"dry_album_{folder}"
        remove_deleted_assets_from_album(album_id, folder_path)
# ======================================================

# ===================== MENU ============================
def menu():
    global IMPORT_PAUSE, IMPORT_STOP
    while True:
        print("\nWybierz akcję:")
        print("1. Dodaj zdjęcia do Immich z gęstym watermarkiem")
        print("2. Usuń watermark i wyślij wybrane do Immich bez watermarka")
        print("3. Usuń zdjęcia z Immich, których nie ma lokalnie")
        print("4. Wyjście")
        choice = input("Twój wybór (1/2/3/4): ").strip()
        if choice == "1":
            IMPORT_PAUSE = False
            IMPORT_STOP = False
            import_photos()
        elif choice == "2":
            remove_watermark_action()
        elif choice == "3":
            remove_missing_assets()
        elif choice == "4":
            log("Koniec skryptu.")
            print_summary()
            break
        else:
            log("Niepoprawny wybór, spróbuj ponownie.")

if __name__ == "__main__":
    menu()