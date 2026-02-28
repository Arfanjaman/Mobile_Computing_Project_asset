import requests
import os

# =========================
# CONFIG
# =========================
API_KEY = "YOUR_PEXELS_API_KEY_HERE"
QUERY = "clothing product photography"
PER_PAGE = 80          # max allowed per request
TOTAL_PAGES = 5        # change to download more
SAVE_FOLDER = "clothing_images"

# =========================
# SETUP
# =========================
headers = {
    "Authorization": API_KEY
}

os.makedirs(SAVE_FOLDER, exist_ok=True)

# =========================
# DOWNLOAD FUNCTION
# =========================
def download_image(url, filename):
    response = requests.get(url, stream=True)
    if response.status_code == 200:
        with open(filename, "wb") as file:
            for chunk in response.iter_content(1024):
                file.write(chunk)

# =========================
# FETCH IMAGES
# =========================
image_count = 0

for page in range(1, TOTAL_PAGES + 1):
    print(f"Fetching page {page}...")

    url = f"https://api.pexels.com/v1/search?query={QUERY}&per_page={PER_PAGE}&page={page}"
    response = requests.get(url, headers=headers)
    data = response.json()

    photos = data.get("photos", [])

    for photo in photos:
        image_url = photo["src"]["large"]
        filename = os.path.join(
            SAVE_FOLDER,
            f"clothing_{image_count}.jpg"
        )

        print(f"Downloading {filename}")
        download_image(image_url, filename)
        image_count += 1

print(f"\nDone! Downloaded {image_count} images.")