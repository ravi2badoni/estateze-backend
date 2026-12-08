import pytesseract
from PIL import Image
import re

def extract_text_from_image(image_path: str) -> str:
    img = Image.open(image_path)
    text = pytesseract.image_to_string(img, lang="eng")
    return text

def parse_property_text(text: str) -> dict:
    # Example regex parsing rules
    price_match = re.search(r"(\d+\.?\d*)(L|Cr)", text)
    if price_match:
        val, unit = price_match.groups()
        if unit == "L":
            price_rupees = float(val) * 100000
        elif unit == "Cr":
            price_rupees = float(val) * 10000000
    else:
        price_rupees = None

    return {
        "owner_name": re.search(r"Owner[:\- ](.+)", text).group(1) if re.search(r"Owner[:\- ](.+)", text) else None,
        "location": re.search(r"Sector\s*\d+", text).group(0) if re.search(r"Sector\s*\d+", text) else None,
        "property_type": "Apartment" if "BHK" in text else None,
        "price_display": price_match.group(0) if price_match else None,
        "price_rupees": price_rupees,
        "status": "Sold" if "bika" in text.lower() else "Available",
        "notes": text
    }
