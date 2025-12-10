import streamlit as st
import requests
from audiorecorder import audiorecorder
import tempfile
import time
import qrcode
from io import BytesIO

BACKEND = "http://localhost:8000"

st.set_page_config(page_title="Lucknow Metro Voice Booking", layout="centered")
st.title("🎙 Lucknow Metro – Voice Based Ticket Booking")

# -------------------------------------------------------------------
# Session State Initialization
# -------------------------------------------------------------------
defaults = {
    "transcript": "",
    "location": "",
    "nearest": "",
    "distance_km": None,
    "payment_start_time": None,
    "payment_expired": False,
    "payment_done": False,
    "fare_one": None,
    "total": None,
    "source": None,
    "dest": None,
    "tickets": None
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value

# -------------------------------------------------------------------
# Voice Recording
# -------------------------------------------------------------------
st.subheader("Voice Input")
audio = audiorecorder("🎙 Start Voice Input", "⏹ Stop")

# -------------------------------------------------------------------
# Process Audio
# -------------------------------------------------------------------
if len(audio) > 0:
    st.audio(audio.export().read(), format="audio/wav")
    temp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    audio.export(temp.name, format="wav")

    with open(temp.name, "rb") as f:
        files = {"file": ("audio.wav", f, "audio/wav")}
        with st.spinner("Processing with Whisper + NER..."):
            response = requests.post(f"{BACKEND}/transcribe", files=files)

    try:
        result = response.json()
    except:
        st.error("Backend returned invalid JSON.")
        result = None

    if result and result.get("status") == "ok":
        st.session_state.transcript = result.get("transcript", "")
        st.session_state.location = result.get("location", "")
        st.session_state.nearest = result.get("nearest_station", "")
        st.session_state.distance_km = result.get("distance_km", None)
    else:
        st.error("Could not extract location. Try again.")

# -------------------------------------------------------------------
# Display Transcript & Location
# -------------------------------------------------------------------
if st.session_state.transcript:
    st.write("### 📝 Transcribed Text")
    st.success(st.session_state.transcript)

if st.session_state.location:
    st.write("### 📍 Extracted Location")
    st.info(st.session_state.location)

if st.session_state.nearest:
    st.write("### 🚇 Nearest Metro Station")
    st.success(st.session_state.nearest)
    if st.session_state.distance_km is not None:
        st.write(f"**Distance:** {st.session_state.distance_km:.2f} km")

# -------------------------------------------------------------------
# Fare Calculator
# -------------------------------------------------------------------
st.write("## 🎫 Fare Calculator")

stations = [
    "CCS Airport", "Amausi", "Transport Nagar", "Krishna Nagar", "Singar Nagar",
    "Alambagh", "Alambagh Bus Stand", "Mawaiya", "Durgapuri", "Charbagh",
    "Hussainganj", "Sachivalaya", "Hazratganj", "KD Singh Stadium",
    "Lucknow University", "IT College", "Badshah Nagar", "Lekhraj Market",
    "Bhoothnath Market", "Indira Nagar", "Munshipulia"
]

source = st.selectbox("Source Station", stations, index=0)

default_dest = st.session_state.nearest if st.session_state.nearest else stations[0]
if default_dest not in stations:
    default_dest = stations[0]

destination = st.selectbox(
    "Destination Station", stations,
    index=stations.index(default_dest)
)

persons = st.number_input("Number of Tickets", min_value=1, value=1)

if st.button("Calculate Fare"):
    payload = {"source": source, "destination": destination, "persons": persons}
    fare = requests.post(f"{BACKEND}/calculate_fare", json=payload).json()

    st.write("### 💰 Fare Details")
    st.write(f"**Fare per person:** ₹{fare['fare_one']}")
    st.write(f"**Total:** ₹{fare['total']}")

    st.session_state.fare_one = fare["fare_one"]
    st.session_state.total = fare["total"]
    st.session_state.dest = destination
    st.session_state.tickets = persons
    st.session_state.source = source

    # Reset payment session
    st.session_state.payment_done = False
    st.session_state.payment_expired = False
    st.session_state.payment_start_time = time.time()

# -------------------------------------------------------------------
# Generate QR Helper
# -------------------------------------------------------------------
def generate_upi_style_qr(amount):
    upi_link = f"upi://pay?pa=lucknow-metro@upi&pn=Lucknow%20Metro&am={amount}&cu=INR"

    # --- Generate QR ---
    qr = qrcode.QRCode(
        version=2,
        box_size=10,
        border=2
    )
    qr.add_data(upi_link)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white")

    # --- Convert QR to PIL ---
    qr_img = qr_img.convert("RGB")

    # --- Create UPI template background ---
    template_w = qr_img.size[0] + 80
    template_h = qr_img.size[1] + 200

    from PIL import Image, ImageDraw, ImageFont
    template = Image.new("RGB", (template_w, template_h), "white")
    draw = ImageDraw.Draw(template)

    # --- UPI Header Strip ---
    header_height = 70
    draw.rectangle([(0, 0), (template_w, header_height)], fill="#F2F2F2")

    # --- UPI Text ---
    try:
        font = ImageFont.truetype("arial.ttf", 28)
    except:
        font = ImageFont.load_default()

    draw.text((20, 20), "Unified Payments Interface (UPI)", fill="#333", font=font)

    # --- Add QR to center ---
    qr_x = (template_w - qr_img.size[0]) // 2
    qr_y = header_height + 20
    template.paste(qr_img, (qr_x, qr_y))

    # --- Merchant Name ---
    draw.text((20, qr_y + qr_img.size[1] + 20),
              "Merchant: Lucknow Metro",
              fill="black",
              font=font)

    # --- Amount Display ---
    draw.text((20, qr_y + qr_img.size[1] + 60),
              f"Amount: ₹{amount}",
              fill="black",
              font=font)

    # --- Convert to bytes ---
    buf = BytesIO()
    template.save(buf, format="PNG")
    return buf.getvalue()

# -------------------------------------------------------------------
# Payment Section (QR + Timer + Regenerate QR)
# -------------------------------------------------------------------
if st.session_state.total:

    st.write("---")
    st.write("## 💳 Payment")

    # Regenerate QR button
    if st.button("🔄 Regenerate QR"):
        st.session_state.payment_start_time = time.time()  # reset timer
        st.session_state.payment_expired = False
        st.session_state.payment_done = False
        st.success("A new QR code has been generated. Timer reset!")

    # Show QR
    qr_img = generate_upi_style_qr(st.session_state.total)

    st.image(qr_img, caption="Scan to Pay", width=250)

    # Countdown Timer
    st.write("### ⏳ Payment Window (4 minutes)")
    if st.session_state.payment_start_time:
        elapsed = time.time() - st.session_state.payment_start_time
        remaining = 240 - elapsed

        if remaining <= 0:
            st.session_state.payment_expired = True
            remaining = 0

        mins = int(remaining // 60)
        secs = int(remaining % 60)
        st.markdown(f"### **Time Left:** ⏱ {mins:02d}:{secs:02d}")

        if st.session_state.payment_expired:
            st.error("⚠ Payment window expired. Regenerate QR to try again.")
        else:
            st.info("Complete payment before timer finishes.")

    # Confirm Booking Button
    if st.button("Confirm Booking"):
        if st.session_state.payment_expired:
            st.error("❌ Payment failed. Timer expired.")
        else:
            payload = {
                "source": st.session_state.source,
                "destination": st.session_state.dest,
                "tickets": st.session_state.tickets,
                "fare_one": st.session_state.fare_one,
                "total": st.session_state.total
            }
            requests.post(f"{BACKEND}/book_ticket", json=payload)
            st.session_state.payment_done = True
            st.success("🎉 Booking is confirmed!")
