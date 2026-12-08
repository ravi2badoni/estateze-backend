from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4

def create_property_pdf(filename, records):
    c = canvas.Canvas(filename, pagesize=A4)
    c.setFont("Helvetica-Oblique", 12)  # Use a handwriting-like font if available

    y = 800
    for i, record in enumerate(records, start=1):
        owner_name = (record.get("owner_name") or record.get("name") or "Unknown Owner").strip()
        location = (record.get("location") or "Unknown Location").strip()
        property_type = (record.get("property_type") or "Unknown Type").strip()
        price = (record.get("price") or "N/A").strip()
        status = (record.get("status") or "N/A").strip()
        area_sqft = record.get("area_sqft")

        if area_sqft not in (None, ""):
            text = f"{i}. {owner_name} | {location} | {property_type} | {area_sqft} sqft | {price} | {status}"
        else:
            text = f"{i}. {owner_name} | {location} | {property_type} | {price} | {status}"
        c.drawString(50, y, text)
        y -= 30
        if y < 100:
            c.showPage()
            y = 800
            c.setFont("Helvetica-Oblique", 12)

    c.save()

# Example handwritten-style records
records1 = [
    {"owner_name": "Rajesh Kumar", "location": "Sector 17, Chandigarh", "property_type": "Apartment 2BHK", "price": "85L", "status": "Available"},
    {"owner_name": "Simran Singh", "location": "Phase 3B, Mohali", "property_type": "Villa 3BHK", "price": "1.45Cr", "status": "Sold"},
]

records2 = [
    {"owner_name": "Anita Sharma", "location": "Zirakpur", "property_type": "Plot 200 Sq Yards", "price": "75L", "status": "Hold"},
    {"owner_name": "Manpreet Kaur", "location": "Kharar", "property_type": "Shop GF", "price": "25L", "status": "Available"},
]

records3 = [
    {"owner_name": "Vikram Gupta", "location": "Sector 22, Chandigarh", "property_type": "Office Space", "price": "55L", "status": "Rented"},
    {"owner_name": "Harpreet Singh", "location": "Phase 7, Mohali", "property_type": "Warehouse", "price": "2.8Cr", "status": "Available"},
]

records4=[

  {
    "name": "Rajesh Kumar",
    "location": "Sector 17, Chandigarh",
    "property_type": "Apartment 2BHK",
    "price": "85L",
    "status": "Available",
    "area_sqft": 1200
  },
  {
    "name": "Simran Singh",
    "location": "Phase 3B, Mohali",
    "property_type": "Villa 3BHK",
    "price": "1.45Cr",
    "status": "Sold",
    "area_sqft": 2200
  },
  {
    "name": "Amit Sharma",
    "location": "Sector 22, Chandigarh",
    "property_type": "Apartment 3BHK",
    "price": "1.05Cr",
    "status": "Available",
    "area_sqft": 1500
  },
  {
    "name": "Priya Mehta",
    "location": "Phase 7, Mohali",
    "property_type": "Villa 4BHK",
    "price": "2.10Cr",
    "status": "Available",
    "area_sqft": 2800
  },
  {
    "name": "Vikram Singh",
    "location": "Sector 15, Panchkula",
    "property_type": "Apartment 2BHK",
    "price": "75L",
    "status": "Sold",
    "area_sqft": 1100
  },
  {
    "name": "Neha Gupta",
    "location": "Kharar, Punjab",
    "property_type": "Apartment 1BHK",
    "price": "45L",
    "status": "Available",
    "area_sqft": 800
  },
  {
    "name": "Arjun Verma",
    "location": "Zirakpur, Punjab",
    "property_type": "Penthouse 3BHK",
    "price": "1.85Cr",
    "status": "Available",
    "area_sqft": 2000
  },
  {
    "name": "Ritika Kapoor",
    "location": "Sector 10, Chandigarh",
    "property_type": "Apartment 2BHK",
    "price": "95L",
    "status": "Sold",
    "area_sqft": 1250
  },
  {
    "name": "",
    "location": "",
    "property_type": "Villa 5BHK",
    "price": "3.25Cr",
    "status": "Available",
    "area_sqft": 3500
  },
  {
    "name": "",
    "location": "",
    "property_type": "Apartment Studio",
    "price": "35L",
    "status": "Available",
    "area_sqft": 600
  }
]



create_property_pdf("register1.pdf", records1)
create_property_pdf("register2.pdf", records2)
create_property_pdf("register3.pdf", records3)
create_property_pdf("register4.pdf", records4)
