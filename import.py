import os
import uuid
import json
import requests
from datetime import datetime, timezone
from PIL import Image, ImageDraw, ImageFont
import io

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
PREVIEW_QUALITY = config.get("PREVIEW_QUALITY", 75)
WATERMARK_TEXT = config.get("WATERMARK_TEXT", "PO MIĘDZY KŻ")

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
# =========================================================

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

# ===================== WATERMARK =======================
def apply_watermark_to_bytes(src, album_name, max_size=MAX_PREVIEW_SIZE, quality=PREVIEW_QUALITY):
    img = Image.open(src).convert("RGBA")
    w, h = img.size
    scale = min(max_size / w, max_size / h, 1)
    if scale < 1:
        img = img.resize((int(w*scale), int(h*scale)), Image.LANCZOS)

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Krzyż z linii
    line_spacing = 60
    line_width = 2
    line_color = (255, 255, 255, 65)
    for x in range(-h, w + h, line_spacing):
        draw.line((x, 0, x + h, h), fill=line_color, width=line_width)
    for x in range(-h, w + h, line_spacing):
        draw.line((x, h, x + h, 0), fill=line_color, width=line_width)

    text_to_draw = f"{album_name} – {WATERMARK_TEXT}"
    text_spacing = 400
    text_color = (255, 255, 255, 200)
    shadow_color = (0,0,0,150)

    try:
        font = ImageFont.truetype("arial.ttf", 30)
    except IOError:
        font = ImageFont.load_default()

    text_layer = Image.new("RGBA", img.size, (0,0,0,0))
    text_draw = ImageDraw.Draw(text_layer)
    for y in range(-text_spacing, h + text_spacing, text_spacing):
        for x in range(-text_spacing, w + text_spacing, text_spacing):
            text_draw.text((x+2,y+2), text_to_draw, fill=shadow_color, font=font)
            text_draw.text((x,y), text_to_draw, fill=text_color, font=font)

    text_layer = text_layer.rotate(30, expand=False)
    overlay = Image.alpha_composite(overlay, text_layer)
    result = Image.alpha_composite(img, overlay)

    output = io.BytesIO()
    result.convert("RGB").save(output, format="JPEG", quality=quality)
    output.seek(0)
    return output
# ======================================================

# ===================== HELPER ==========================
def remove_watermark_in_place(path, quality=95, max_size=None):
    img = Image.open(path).convert("RGB")
    if max_size:
        w, h = img.size
        scale = min(max_size / w, max_size / h, 1)
        if scale < 1:
            img = img.resize((int(w*scale), int(h*scale)), Image.LANCZOS)
    img.save(path, quality=quality)
# ======================================================

# ===================== LOGIKA ==========================
def import_photos():
    albums = get_albums()
    for folder in os.listdir(IMPORT_DIR):
        folder_path = os.path.join(IMPORT_DIR, folder)
        if not os.path.isdir(folder_path):
            continue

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

        asset_ids_to_add = []
        for file in sorted(os.listdir(folder_path)):
            if not file.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            src = os.path.join(folder_path, file)
            if file in existing_assets:
                log(f"⚠ Pomijam duplikat w albumie: {file}")
                continue
            image_bytes = apply_watermark_to_bytes(src, folder)
            asset_id = upload_asset_bytes(image_bytes, filename=file)
            asset_ids_to_add.append(asset_id)

        add_assets_to_album(album_id, asset_ids_to_add)
        SUMMARY['added_watermark'] += len(asset_ids_to_add)
        log(f"✅ Dodano {len(asset_ids_to_add)} zdjęć do albumu '{folder}'")

def remove_deleted_assets_from_album(album_id, folder_path):
    if DRY_RUN:
        log(f"💡 DRY RUN: sprawdzanie brakujących zdjęć w {folder_path}")
        return

    assets = get_album_assets(album_id)
    local_files = set(f for f in os.listdir(folder_path) if f.lower().endswith((".jpg", ".jpeg", ".png")))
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

def remove_watermark_action():
    for folder in os.listdir(IMPORT_DIR):
        folder_path = os.path.join(IMPORT_DIR, folder)
        if not os.path.isdir(folder_path):
            continue

        remove_file_path = os.path.join(folder_path, REMOVE_FILE)
        files_to_upload = []
        if os.path.exists(remove_file_path):
            with open(remove_file_path, "r", encoding="utf-8") as f:
                files_to_upload = [x.strip() for x in f.read().split(",") if x.strip()]

        for file in sorted(os.listdir(folder_path)):
            if not file.lower().endswith((".jpg", ".jpeg", ".png")):
                continue

            src = os.path.join(folder_path, file)
            remove_watermark_in_place(src)
            log(f"✔ Usunięto watermark: {file}")

            if file in files_to_upload:
                album_id = None
                if not DRY_RUN:
                    albums = get_albums()
                    album = next((a for a in albums if a["albumName"] == folder), None)
                    if album:
                        album_id = album["id"]
                    else:
                        album_id = create_album(folder)

                    assets = get_album_assets(album_id)
                    existing_assets = {a["originalFileName"]: a["id"] for a in assets if "originalFileName" in a}
                    if file in existing_assets:
                        log(f"⚠ Plik '{file}' już istnieje w albumie, pomijam upload")
                        continue

                with open(src, "rb") as img_f:
                    image_bytes = io.BytesIO(img_f.read())
                asset_id = upload_asset_bytes(image_bytes, filename=file)
                add_assets_to_album(album_id, [asset_id])
                SUMMARY['added_no_watermark'] += 1
                log(f"📤 Wysłano do Immich bez watermarka: {file}")

def remove_missing_assets():
    albums = get_albums()
    for folder in os.listdir(IMPORT_DIR):
        folder_path = os.path.join(IMPORT_DIR, folder)
        if not os.path.isdir(folder_path):
            continue

        album_id = None
        if not DRY_RUN:
            album = next((a for a in albums if a["albumName"] == folder), None)
            if not album:
                log(f"⚠ Album '{folder}' nie istnieje w Immich, pomijam")
                continue
            album_id = album["id"]
        else:
            album_id = f"dry_album_{folder}"

        remove_deleted_assets_from_album(album_id, folder_path)
# ======================================================

# ===================== MENU ============================
def menu():
    while True:
        print("\nWybierz akcję:")
        print("1. Dodaj zdjęcia do Immich z watermarkiem")
        print("2. Usuń watermark i wyślij wybrane do Immich bez watermarka")
        print("3. Usuń zdjęcia z Immich, których nie ma lokalnie")
        print("4. Wyjście")
        choice = input("Twój wybór (1/2/3/4): ").strip()
        if choice == "1":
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
