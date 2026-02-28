import os
import re
import json
import time
import hashlib
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from PIL import Image
from tqdm import tqdm

# =========================
# CONFIG (edit these)
# =========================
API_KEY = "eXf62gvP9VPq1389vMjB5OYzIEKmo9p5KWIyYEdQm0oNV8lFSkFkfMjc"

# Clothing-focused queries (the script will cycle through them)
QUERIES = [
    "clothing product photography",
    "t shirt flat lay",
    "hoodie flat lay",
    "dress flat lay",
    "folded clothes product",
    "sneakers product photography",
    "jacket product photography",
    "pants product photography",
    "fashion flat lay white background",
]

SAVE_DIR = "clothing_assets"   # designated folder
TARGET_COUNT = 500            # how many images you want total
PER_PAGE = 80                 # max Pexels allows
START_PAGE = 1                # usually 1
MAX_PAGES_PER_QUERY = 10      # safety limit per query
MAX_WORKERS = 12              # parallel downloads

DOWNLOAD_SIZE = "large"       # original, large2x, large, medium, small, tiny
MAKE_SQUARE_AND_RESIZE = True
OUTPUT_SIZE = 1024
OUTPUT_FORMAT = "JPEG"        # JPEG or PNG
JPEG_QUALITY = 90

# Politeness / resilience
SLEEP_BETWEEN_PAGES_SEC = 0.25
REQUEST_TIMEOUT = 35

# =========================
# INTERNAL PATHS
# =========================
IMAGES_DIR = os.path.join(SAVE_DIR, "images")
CACHE_FILE = os.path.join(SAVE_DIR, "download_cache.json")
META_FILE = os.path.join(SAVE_DIR, "products.json")

# =========================
# HELPERS
# =========================
def safe_filename(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:80] if text else "item"

def sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()

def center_crop_to_square(img: Image.Image) -> Image.Image:
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))

def pexels_get_search(query: str, page: int, per_page: int) -> dict:
    headers = {"Authorization": API_KEY}
    url = "https://api.pexels.com/v1/search"
    params = {"query": query, "page": page, "per_page": per_page}

    r = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)

    # basic rate-limit backoff
    if r.status_code == 429:
        retry_after = int(r.headers.get("Retry-After", "3"))
        time.sleep(retry_after)
        r = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)

    r.raise_for_status()
    return r.json()

def load_cache() -> dict:
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_cache(cache: dict) -> None:
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CACHE_FILE)

def download_one(photo: dict, query_label: str, cache: dict) -> dict | None:
    """
    Downloads + processes one Pexels photo.
    Returns product record if saved, else None.
    """
    photo_id = str(photo.get("id", ""))
    if not photo_id:
        return None

    # Skip if we already downloaded this photo id in a previous run
    if photo_id in cache.get("downloaded_photo_ids", {}):
        return None

    src = photo.get("src", {}) or {}
    img_url = src.get(DOWNLOAD_SIZE) or src.get("large") or src.get("original")
    if not img_url:
        return None

    # Download bytes
    r = requests.get(img_url, stream=True, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    data = r.content

    # Skip if we already downloaded same content hash in a previous run
    hsh = sha1_bytes(data)
    if hsh in cache.get("downloaded_hashes", {}):
        # Still mark this photo id as seen to avoid re-checking in future
        cache.setdefault("downloaded_photo_ids", {})[photo_id] = {
            "hash": hsh,
            "reason": "duplicate_hash"
        }
        return None

    # Process image
    img = Image.open(BytesIO(data)).convert("RGB")
    if MAKE_SQUARE_AND_RESIZE:
        img = center_crop_to_square(img)
        img = img.resize((OUTPUT_SIZE, OUTPUT_SIZE), Image.LANCZOS)

    alt = photo.get("alt") or f"{query_label} {photo_id}"
    base = safe_filename(alt)
    ext = "jpg" if OUTPUT_FORMAT.upper() == "JPEG" else "png"
    filename = f"{base}_{photo_id}.{ext}"
    out_path = os.path.join(IMAGES_DIR, filename)

    # Save
    if OUTPUT_FORMAT.upper() == "JPEG":
        img.save(out_path, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    else:
        img.save(out_path, format="PNG", optimize=True)

    # Cache bookkeeping (persist across runs)
    cache.setdefault("downloaded_hashes", {})[hsh] = {
        "photo_id": photo_id,
        "file": out_path.replace("\\", "/")
    }
    cache.setdefault("downloaded_photo_ids", {})[photo_id] = {
        "hash": hsh,
        "file": out_path.replace("\\", "/"),
        "downloaded_at": int(time.time())
    }

    # Product metadata for your iOS app
    record = {
        "id": int(photo_id),
        "title": alt,
        "category": "clothing",
        "query": query_label,
        "price": round(15 + (int(photo_id) % 90) * 0.7, 2),  # demo price
        "image_local": out_path.replace("\\", "/"),
        "image_remote": img_url,
        "pexels_url": photo.get("url"),
        "photographer": photo.get("photographer"),
        "photographer_url": photo.get("photographer_url"),
    }
    return record

# =========================
# MAIN
# =========================
def main():
    if "PASTE_YOUR_PEXELS_API_KEY_HERE" in API_KEY or not API_KEY.strip():
        raise SystemExit("❌ Set API_KEY at the top of the script (inside quotes).")

    os.makedirs(IMAGES_DIR, exist_ok=True)

    cache = load_cache()
    cache.setdefault("downloaded_hashes", {})
    cache.setdefault("downloaded_photo_ids", {})

    # Load existing products.json if present so we append cleanly
    products = []
    if os.path.exists(META_FILE):
        try:
            with open(META_FILE, "r", encoding="utf-8") as f:
                products = json.load(f) or []
        except Exception:
            products = []

    # Track existing product IDs to avoid duplicates in products.json
    existing_ids = {str(p.get("id")) for p in products if p.get("id") is not None}

    print(f"Already have {len(existing_ids)} products in {META_FILE}.")
    print(f"Cache has {len(cache['downloaded_photo_ids'])} photo IDs and {len(cache['downloaded_hashes'])} hashes.")

    # Collect candidate photos until we reach TARGET_COUNT
    to_download = []
    seen_in_session = set()

    for query in QUERIES:
        if len(existing_ids) + len(to_download) >= TARGET_COUNT:
            break

        for page in range(START_PAGE, START_PAGE + MAX_PAGES_PER_QUERY):
            if len(existing_ids) + len(to_download) >= TARGET_COUNT:
                break

            data = pexels_get_search(query, page, PER_PAGE)
            photos = data.get("photos", [])

            for photo in photos:
                pid = str(photo.get("id", ""))
                if not pid:
                    continue

                # Skip if already in products.json (previous runs)
                if pid in existing_ids:
                    continue

                # Skip if already cached as downloaded or seen
                if pid in cache["downloaded_photo_ids"]:
                    continue

                # Avoid repeats within same run
                if pid in seen_in_session:
                    continue

                seen_in_session.add(pid)
                to_download.append((photo, query))

                if len(existing_ids) + len(to_download) >= TARGET_COUNT:
                    break

            time.sleep(SLEEP_BETWEEN_PAGES_SEC)

    if not to_download:
        print("✅ Nothing new to download (you may already have everything from these queries/pages).")
        return

    print(f"Queued {len(to_download)} new photos for download (aiming for total {TARGET_COUNT}).")

    # Download in parallel
    new_records = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futures = [ex.submit(download_one, photo, query, cache) for photo, query in to_download]

        for fut in tqdm(as_completed(futures), total=len(futures), desc="Downloading"):
            try:
                rec = fut.result()
                if rec:
                    new_records.append(rec)
            except Exception as e:
                tqdm.write(f"⚠️ Skip due to error: {e}")

    # Merge + persist
    if new_records:
        products.extend(new_records)
        # Keep stable order
        products.sort(key=lambda x: x["id"])

        with open(META_FILE, "w", encoding="utf-8") as f:
            json.dump(products, f, ensure_ascii=False, indent=2)

    save_cache(cache)

    print("\n✅ Done!")
    print(f"Saved images to: {IMAGES_DIR}")
    print(f"Saved metadata to: {META_FILE}")
    print(f"New downloaded this run: {len(new_records)}")
    print(f"Total products now: {len(products)}")

if __name__ == "__main__":
    main()