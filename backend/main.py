# main.py
import os
import sqlite3
from fastapi import FastAPI, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import soundfile as sf
import torch
import requests
import math
import difflib
from datetime import datetime, date
from transformers import AutoProcessor, AutoModelForSpeechSeq2Seq
from langdetect import detect
from googletrans import Translator
from fare_matrix import calculate_fare

# -------------------------------------------------------------------
# CONFIG
# -------------------------------------------------------------------
MODEL_ID = "Oriserve/Whisper-Hindi2Hinglish-Swift"
BACKEND_NAME = "LucknowMetro/1.0"

# Metro station coordinates (unchanged)
metro_stations = {
    "CCS Airport": (26.7612, 80.8898),
    "Amausi": (26.7560, 80.9007),
    "Transport Nagar": (26.7497, 80.9145),
    "Krishna Nagar": (26.7449, 80.9238),
    "Singar Nagar": (26.7390, 80.9327),
    "Alambagh": (26.7357, 80.9427),
    "Alambagh Bus Stand": (26.7320, 80.9503),
    "Mawaiya": (26.7361, 80.9586),
    "Durgapuri": (26.7391, 80.9652),
    "Charbagh": (26.8390, 80.9210),
    "Hussainganj": (26.8420, 80.9265),
    "Sachivalaya": (26.8464, 80.9388),
    "Hazratganj": (26.8500, 80.9450),
    "KD Singh Stadium": (26.8583, 80.9466),
    "Lucknow University": (26.8619, 80.9498),
    "IT College": (26.8682, 80.9578),
    "Badshah Nagar": (26.8733, 80.9712),
    "Lekhraj Market": (26.8814, 80.9842),
    "Bhoothnath Market": (26.8831, 80.9898),
    "Indira Nagar": (26.8854, 80.9958),
    "Munshipulia": (26.8875, 80.9952)
}

# -------------------------------------------------------------------
# Lucknow locality list (from your input) - normalized/title case
# -------------------------------------------------------------------
LUCKNOW_LOCATIONS = [
"Aashiana","Adarsh Nagar","Ahmamau","Aishbagh","Alambagh", "Jankipuram", "Alamnagar","Aliganj",
"Amar Shaheed Path","Amausi","Amber Ganj","Anand Nagar","AP Sen Marg","Arjunganj",
"Arya Nagar","Ashiyana Colony","Ashok Marg","Balaganj","Banthra","Barha","Behta Saboli",
"Bhadrukh","Bharat Nagar","Bijnaur","Chand Ganj","Charbagh","Chaupatiyan","Chinhat",
"Civil Lines","Dalibagh Colony","Daliganj","Darulshafa","Deva Road","Dilkusha Garden",
"DLF Garden City","Faizabad Road","Ganesh Ganj","Gari Chunauti","Ghaila","Ghazipur",
"Goila","Gokhale Marg","Gomti Nagar","Gudamba Thaana Road","Guramba","HAL","Hazratganj",
"Husainabad","Hussainganj","IIM Road","Indira Nagar","Jal Vayu Vihar","Jankipuram",
"Jopling Road","Jugor","Kalyanpur","Kamalabad Barhauli","Kanpur Road","Kuroni","Kursi Road",
"Lalbagh","Lucknow Cantonment","Madion","Mahanagar","Mahipatmau","Malesemau","Manak Nagar",
"Manas Nagar","Maunda","Miranpur Pinvat","Mohan Meking Road","Narayan Nagar","Natkur",
"Naubasta","Naveen Galla Mandi","Navi Kot Nandana","New Ganeshganj","New Hyderabad",
"Nijampur Malhor","Nilmatha","Nirala Nagar","Nirala Nagar","Nishatganj","Paikaramau",
"Pan Dariba Marg","Park Road","Pawanpuri","Piparsand","Prag Narain Road","Rae Bareli Road",
"Rahim Nagar","Rajajipuram","Rajendra Nagar","Ram Mohan Rai Marg","Rasoolpur Sadat",
"Ruchi Khand-II","Saadatganj","Sadrauna","Sapru Marg","Sarai Mali Khan","Sarojini Nagar",
"Sarosa Bharosa","Sarvodaya Nagar","Sector-14","Sector-18","Sector-B","Sector-D",
"Shahnajaf Road","Sharda Nagar","Shyam Vihar Colony","Sikrauri","Singar Nagar","Subhash Marg",
"Sujanpura","Sunder Bagh","Sushant Golf City","Telibagh","Thakurganj","The Mall Avenue",
"Tilak Marg","Triveni Nagar","Uattardhona","Utrathia","Vasant Kunj","Vibhuti Khand",
"Vikas Nagar","Vineet Khand","VIP Road","Vishesh Khand","Vivekanand Puri","Vrindavan Yojana"
]

# normalize: dedupe & title-case
LUCKNOW_LOCATIONS = sorted(list(dict.fromkeys([loc.title() for loc in LUCKNOW_LOCATIONS])))

# -------------------------------------------------------------------
# FASTAPI + CORS
# -------------------------------------------------------------------
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# -------------------------------------------------------------------
# Init Whisper from HF
# -------------------------------------------------------------------
processor = AutoProcessor.from_pretrained(MODEL_ID)
model = AutoModelForSpeechSeq2Seq.from_pretrained(MODEL_ID)

# -------------------------------------------------------------------
# Translator (googletrans)
# -------------------------------------------------------------------
translator = Translator()

# -------------------------------------------------------------------
# SQLite Init (bookings + station_stats)
# -------------------------------------------------------------------
DB = "metro1.db"

def init_db():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    # bookings
    cur.execute("""
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT,
            destination TEXT,
            tickets INTEGER,
            fare_one REAL,
            total REAL,
            booking_date DATE,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        );
    """)
    # station_stats: aggregated per source per date
    cur.execute("""
        CREATE TABLE IF NOT EXISTS station_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT,
            stat_date DATE,
            tickets_sold INTEGER DEFAULT 0,
            revenue REAL DEFAULT 0,
            UNIQUE(source, stat_date)
        );
    """)
    conn.commit()
    conn.close()

init_db()

# -------------------------------------------------------------------
# Helpers: fuzzy extractor
# -------------------------------------------------------------------
def normalize_text_for_matching(s: str) -> str:
    if not s:
        return ""
    return "".join(ch for ch in s.lower() if ch.isalnum() or ch.isspace()).strip()

def generate_ngrams(tokens, n):
    return [" ".join(tokens[i:i+n]) for i in range(len(tokens)-n+1)]

def extract_location_fuzzy(text: str) -> str:
    """
    Extract best matching Lucknow location from text using token ngrams + fuzzy matching.
    Returns 'NONE' if no reasonable match found.
    """
    if not text or text.strip()=="":
        return "NONE"
    clean = normalize_text_for_matching(text)
    tokens = clean.split()
    # If single word -> attempt direct fuzzy match to location list
    if len(tokens) == 1:
        candidate = tokens[0]
        matches = difflib.get_close_matches(candidate, LUCKNOW_LOCATIONS, n=1, cutoff=0.7)
        if matches:
            return matches[0]

    # Consider unigrams, bigrams, trigrams
    candidates = set()
    for n in (1,2,3):
        candidates.update(generate_ngrams(tokens, n))

    best_score = 0.0
    best_match = "NONE"
    for cand in candidates:
        # fuzzy match
        matches = difflib.get_close_matches(cand, LUCKNOW_LOCATIONS, n=1, cutoff=0.65)
        if matches:
            # compute ratio via SequenceMatcher for more robust selection
            ratio = difflib.SequenceMatcher(None, cand, matches[0].lower()).ratio()
            if ratio > best_score:
                best_score = ratio
                best_match = matches[0]
    # Additional direct substring check (handles cases like "gomti nagar" in longer sentence)
    if best_match == "NONE":
        for loc in LUCKNOW_LOCATIONS:
            if loc.lower() in clean:
                return loc
    return best_match if best_match != "NONE" else "NONE"

# -------------------------------------------------------------------
# OSM lookup with User-Agent and safe JSON parsing
# -------------------------------------------------------------------
def search_location_osm(place: str):
    if not place or place == "NONE":
        return None
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": f"{place}, Lucknow, Uttar Pradesh, India",
        "format": "json",
        "addressdetails": 1,
        "limit": 1
    }
    headers = {"User-Agent": f"{BACKEND_NAME} (contact: none)"}
    try:
        r = requests.get(url, params=params, headers=headers, timeout=8)
        j = r.json()
        return j[0] if isinstance(j, list) and len(j) else None
    except Exception:
        return None

# -------------------------------------------------------------------
# Distance helper
# -------------------------------------------------------------------
def haversine(lat1, lon1, lat2, lon2):
    R = 6371
    dLat = math.radians(lat2 - lat1)
    dLon = math.radians(lon2 - lon1)
    a = math.sin(dLat/2)**2 + math.cos(math.radians(lat1)) * \
        math.cos(math.radians(lat2)) * math.sin(dLon/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

def nearest_station(lat, lon):
    best = None
    best_dist = 1e9
    for name, (a,b) in metro_stations.items():
        d = haversine(lat, lon, a, b)
        if d < best_dist:
            best = name
            best_dist = d
    return best, best_dist

# -------------------------------------------------------------------
# Language detection & translation
# -------------------------------------------------------------------
def detect_and_translate_if_needed(text: str) -> str:
    # default: return text unchanged if detection fails
    try:
        lang = detect(text)
    except Exception:
        return text
    if lang and lang.startswith("en"):
        return text
    try:
        translated = translator.translate(text, src='auto', dest='en')
        return translated.text
    except Exception:
        return text

# -------------------------------------------------------------------
# ENDPOINT: Speech -> ASR -> translate -> extract location -> OSM -> nearest station
# -------------------------------------------------------------------
@app.post("/transcribe")
async def transcribe(file: UploadFile = File(...)):
    try:
        audio_bytes = await file.read()
        with open("temp.wav", "wb") as f:
            f.write(audio_bytes)

        audio_data, samplerate = sf.read("temp.wav")
        if samplerate != 16000:
            import resampy
            audio_data = resampy.resample(audio_data, samplerate, 16000)
        if audio_data.ndim > 1:
            audio_data = audio_data.mean(axis=1)

        # Whisper inference
        inputs = processor(audio_data, sampling_rate=16000, return_tensors="pt")
        with torch.no_grad():
            pred_ids = model.generate(inputs["input_features"])
        text = processor.batch_decode(pred_ids, skip_special_tokens=True)[0]

        # translate only if necessary
        text_for_extraction = detect_and_translate_if_needed(text)

        # If user spoke single token (likely location) - fast path
        tokens = text_for_extraction.strip().split()
        if len(tokens) == 1:
            candidate = extract_location_fuzzy(text_for_extraction)
            location = candidate
        else:
            # first try fuzzy extraction
            candidate = extract_location_fuzzy(text_for_extraction)
            location = candidate

        # If still NONE, respond fail
        if not location or location == "NONE":
            return {"status":"fail", "transcript": text, "location": "NONE", "nearest_station": None}

        # OSM lookup
        search = search_location_osm(location)
        if not search:
            return {"status":"fail", "transcript": text, "location": location, "nearest_station": None}

        lat = float(search["lat"])
        lon = float(search["lon"])
        station, dist_km = nearest_station(lat, lon)

        return {
            "status": "ok",
            "transcript": text,
            "translated_text": text_for_extraction,
            "location": location,
            "lat": lat,
            "lon": lon,
            "nearest_station": station,
            "distance_km": round(dist_km, 3)
        }

    except Exception as e:
        return {"status":"error", "message": str(e)}

# -------------------------------------------------------------------
# FARE CALCULATOR
# -------------------------------------------------------------------
class FareRequest(BaseModel):
    source: str
    destination: str
    persons: int

@app.post("/calculate_fare")
def calc_fare(payload: FareRequest):
    fare_one, total = calculate_fare(payload.source, payload.destination, payload.persons)
    return {"fare_one": fare_one, "total": total}

# -------------------------------------------------------------------
# BOOKING with station_stats update
# -------------------------------------------------------------------
class Booking(BaseModel):
    source: str
    destination: str
    tickets: int
    fare_one: float
    total: float

@app.post("/book_ticket")
def book_ticket(b: Booking):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    booking_date = date.today().isoformat()

    # insert booking
    cur.execute("""
        INSERT INTO bookings (source, destination, tickets, fare_one, total, booking_date)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (b.source, b.destination, b.tickets, b.fare_one, b.total, booking_date))

    # upsert station_stats for source + date
    cur.execute("""
        SELECT tickets_sold, revenue FROM station_stats WHERE source = ? AND stat_date = ?
    """, (b.source, booking_date))
    row = cur.fetchone()
    if row:
        new_tickets = row[0] + b.tickets
        new_revenue = row[1] + b.total
        cur.execute("""
            UPDATE station_stats SET tickets_sold = ?, revenue = ? WHERE source = ? AND stat_date = ?
        """, (new_tickets, new_revenue, b.source, booking_date))
    else:
        cur.execute("""
            INSERT INTO station_stats (source, stat_date, tickets_sold, revenue)
            VALUES (?, ?, ?, ?)
        """, (b.source, booking_date, b.tickets, b.total))

    conn.commit()
    conn.close()
    return {"status":"ok", "message":"Booking saved!"}

# -------------------------------------------------------------------
# REVENUE ENDPOINT: optional query params ?source=Amausi&date=2025-12-08
# -------------------------------------------------------------------
@app.get("/station_revenue")
def station_revenue(source: str = Query(None), stat_date: str = Query(None)):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    stats = {}
    if source and stat_date:
        # return specific source/date
        cur.execute("""
            SELECT tickets_sold, revenue FROM station_stats WHERE source = ? AND stat_date = ?
        """, (source, stat_date))
        r = cur.fetchone()
        if r:
            stats[source] = {"tickets_sold": r[0], "revenue": r[1]}
        conn.close()
        return {"status":"ok", "stats": stats}
    elif source:
        # return aggregated for source across dates
        cur.execute("""
            SELECT SUM(tickets_sold), SUM(revenue) FROM station_stats WHERE source = ?
        """, (source,))
        r = cur.fetchone()
        if r and (r[0] is not None):
            stats[source] = {"tickets_sold": r[0], "revenue": r[1]}
        conn.close()
        return {"status":"ok", "stats": stats}
    else:
        # return aggregated per source (all-time)
        cur.execute("""
            SELECT source, SUM(tickets_sold) AS tickets_sold, SUM(revenue) AS revenue
            FROM station_stats
            GROUP BY source
        """)
        rows = cur.fetchall()
        conn.close()
        for src, t, rev in rows:
            stats[src] = {"tickets_sold": t, "revenue": rev}
        return {"status":"ok", "stats": stats}
