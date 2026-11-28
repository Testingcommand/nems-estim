from datetime import datetime, timedelta
from uuid import uuid4
import re

from config import (
    PROVIDERS, ESTIM_ROOMS, ESTIM_MINUTES, PROVIDER_MINUTES,
    EARLY_MINUTES, MAX_EARLY_MINUTES, TIMEZONE
)

STAGES = [
    "Waiting for Estim",
    "Estim in Progress",
    "Move to Provider",
    "At Provider",
    "Waiting for Provider",
    "Provider Decision",
    "Ready to Leave",
    "Completed",
]

def now_local():
    return datetime.now(TIMEZONE)

def now_stamp():
    return now_local().isoformat(timespec="seconds")

def parse_time(value, day=None):
    """Accept 9, 930, 930a, 230p, 2:30pm, 14:30 and standard AM/PM."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    raw = str(value).strip().upper().replace(".", "")
    if not raw:
        return None
    raw = re.sub(r"\s+", "", raw)
    day = day or now_local().date()
    suffix = ""
    if raw.endswith(("AM", "PM")):
        suffix, raw = raw[-2:], raw[:-2]
    elif raw.endswith(("A", "P")):
        suffix = "AM" if raw[-1] == "A" else "PM"
        raw = raw[:-1]
    try:
        if ":" in raw:
            parsed = datetime.strptime(raw + suffix, "%I:%M%p") if suffix else datetime.strptime(raw, "%H:%M")
        elif raw.isdigit() and len(raw) <= 2:
            hour = int(raw)
            if suffix:
                parsed = datetime.strptime(f"{hour}:00{suffix}", "%I:%M%p")
            elif hour == 12:
                parsed = datetime.strptime("12:00PM", "%I:%M%p")
            elif 0 <= hour <= 11 or 13 <= hour <= 23:
                parsed = datetime.strptime(f"{hour}:00", "%H:%M")
            else:
                return None
        elif raw.isdigit() and len(raw) in (3, 4):
            digits = raw.zfill(4)
            hour, minute = int(digits[:-2]), int(digits[-2:])
            if minute > 59:
                return None
            if suffix:
                if not 1 <= hour <= 12:
                    return None
                parsed = datetime.strptime(f"{hour}:{minute:02d}{suffix}", "%I:%M%p")
            else:
                if not 0 <= hour <= 23:
                    return None
                parsed = datetime.strptime(f"{hour}:{minute:02d}", "%H:%M")
        else:
            return None
        return datetime.combine(day, parsed.time()).replace(tzinfo=TIMEZONE)
    except ValueError:
        return None

def format_time(value):
    return value.strftime("%H:%M") if value else ""

def display_time(value):
    parsed = parse_time(value)
    return parsed.strftime("%I:%M %p").lstrip("0") if parsed else (value or "")

def normalize_patient(patient):
    patient.setdefault("id", str(uuid4()))
    defaults = {
        "Patient": "", "Status": "", "Provider Room": "", "Appt Time": "",
        "Arrival": "", "Estim Needed": True, "Estim Decision Pending": False,
        "Estim Skip Reason": "", "Stage": "Waiting for Estim", "Estim Room": "",
        "Actual Estim Start": "", "Actual Estim End": "", "Provider Seen": False,
        "Provider Seen At": "", "Patient Moved": False, "Patient Moved At": "",
        "Estim Done": False, "Flow Suggestion": "Estim First", "Conflict": "",
        "Created At": now_stamp(), "Room Preference": "",
    }
    for key, value in defaults.items():
        patient.setdefault(key, value)
    if patient.get("Status") in PROVIDERS and not patient.get("Provider Room"):
        patient["Provider Room"] = PROVIDERS[patient["Status"]]

    # Migrate older records while preserving actual progress.
    if patient.get("Stage") == "Waiting for Provider" and patient.get("Estim Done") and not patient.get("Provider Seen"):
        patient["Stage"] = "Move to Provider"
    if patient.get("Stage") not in STAGES:
        if patient.get("Estim Done"):
            patient["Stage"] = "Ready to Leave" if patient.get("Provider Seen") else "Move to Provider"
        elif patient.get("Actual Estim Start"):
            patient["Stage"] = "Estim in Progress"
        elif patient.get("Provider Seen"):
            patient["Stage"] = "Provider Decision" if patient.get("Estim Decision Pending") else ("Waiting for Estim" if patient.get("Estim Needed", True) else "Ready to Leave")
        else:
            patient["Stage"] = "Waiting for Estim" if patient.get("Estim Needed", True) else "Waiting for Provider"
    if patient.get("Estim Done") and not patient.get("Actual Estim End"):
        patient["Actual Estim End"] = patient.get("Estim End", "")
    return patient

def suggest_appointment(patients, provider, now=None):
    now = now or now_local()
    times = [parse_time(p.get("Appt Time"), now.date()) for p in patients if p.get("Status") == provider and p.get("Appt Time")]
    times = [value for value in times if value]
    if times:
        candidate = max(times) + timedelta(minutes=PROVIDER_MINUTES)
    else:
        candidate = now.replace(second=0, microsecond=0)
        remainder = candidate.minute % 30
        if remainder:
            candidate += timedelta(minutes=30 - remainder)
    return format_time(candidate)

def suggest_flow(appt, arrival, now=None):
    now = now or now_local()
    appointment = parse_time(appt, now.date())
    arrived = parse_time(arrival, now.date())
    if not appointment or not arrived:
        return "Review timing"
    early_by = (appointment - arrived).total_seconds() / 60
    if early_by > MAX_EARLY_MINUTES:
        return "Review timing"
    return "Estim First" if early_by >= EARLY_MINUTES else "Provider First"

def arrival_message(patient, now=None):
    now = now or now_local()
    appointment = parse_time(patient.get("Appt Time"), now.date())
    arrival = parse_time(patient.get("Arrival"), now.date())
    if not appointment or not arrival:
        return ""
    difference = (appointment - arrival).total_seconds() / 60
    if difference > MAX_EARLY_MINUTES:
        return f"Arrived {int(difference)} min early — review timing"
    if difference < 0:
        return f"Arrived {int(abs(difference))} min after appointment"
    if difference >= EARLY_MINUTES:
        return f"Arrived {int(difference)} min early"
    return "Arrived close to appointment time"

def _active_room_assignments(patients, exclude_id=None):
    return {
        p.get("Estim Room"): p
        for p in patients
        if p.get("id") != exclude_id
        and p.get("Stage") == "Estim in Progress"
        and p.get("Estim Room") in ESTIM_ROOMS
    }

def room_is_available(patients, room, exclude_id=None):
    return room in ESTIM_ROOMS and room not in _active_room_assignments(patients, exclude_id)

def assign_estim_room(patients, patient):
    active = _active_room_assignments(patients, patient.get("id"))
    preferred = patient.get("Estim Room")
    if preferred in ESTIM_ROOMS and preferred not in active:
        return preferred
    return next((room for room in ESTIM_ROOMS if room not in active), None)

def get_estim_conflicts(patients):
    conflicts = {}
    occupied = {}
    for patient in patients:
        if patient.get("Stage") == "Estim in Progress" and patient.get("Estim Room") in ESTIM_ROOMS:
            room = patient["Estim Room"]
            if room in occupied:
                other = occupied[room]
                conflicts.setdefault(patient["id"], []).append(f"Room {room} also assigned to {other.get('Patient', 'another patient')}")
                conflicts.setdefault(other["id"], []).append(f"Room {room} also assigned to {patient.get('Patient', 'another patient')}")
            occupied[room] = patient
    return conflicts

def rebuild_schedule(patients):
    for patient in patients:
        normalize_patient(patient)
        patient["Conflict"] = ""
        if patient.get("Status") in PROVIDERS and not patient.get("Provider Room"):
            patient["Provider Room"] = PROVIDERS[patient["Status"]]
        if patient.get("Arrival") and patient.get("Appt Time") and not patient.get("Flow Override"):
            patient["Flow Suggestion"] = suggest_flow(patient["Appt Time"], patient["Arrival"])
    conflicts = get_estim_conflicts(patients)
    for patient in patients:
        patient["Conflict"] = "; ".join(conflicts.get(patient.get("id"), []))
    return patients

def start_estim(patients, patient, selected_room=None):
    room = selected_room if selected_room in ESTIM_ROOMS else patient.get("Estim Room")
    if room not in ESTIM_ROOMS:
        room = assign_estim_room(patients, patient)
    if room is None:
        raise ValueError("All Estim rooms are occupied. Complete an active session or select an available room.")
    if not room_is_available(patients, room, patient.get("id")):
        raise ValueError(f"Estim Room {room} is already occupied. Choose another room.")
    patient["Estim Room"] = room
    patient["Actual Estim Start"] = now_stamp()
    patient["Actual Estim End"] = ""
    patient["Estim Done"] = False
    patient["Estim Needed"] = True
    patient["Estim Decision Pending"] = False
    patient["Stage"] = "Estim in Progress"
    return patient

def finish_estim(patient):
    patient["Estim Done"] = True
    patient["Actual Estim End"] = now_stamp()
    patient["Stage"] = "Ready to Leave" if patient.get("Provider Seen") and patient.get("Estim Needed") else "Move to Provider"
    patient["Estim Room"] = ""
    return patient

def mark_patient_moved(patient):
    patient["Patient Moved"] = True
    patient["Patient Moved At"] = now_stamp()
    patient["Stage"] = "At Provider"
    return patient

def mark_provider_seen(patient):
    patient["Provider Seen"] = True
    patient["Provider Seen At"] = now_stamp()
    if patient.get("Estim Done") or not patient.get("Estim Needed", True):
        patient["Estim Decision Pending"] = False
        patient["Stage"] = "Ready to Leave"
    elif patient.get("Stage") == "Estim in Progress":
        patient["Stage"] = "Estim in Progress"
    elif patient.get("Flow Suggestion") == "Provider First" or patient.get("Estim Decision Pending"):
        patient["Estim Decision Pending"] = True
        patient["Stage"] = "Provider Decision"
    else:
        patient["Stage"] = "Ready to Leave"

def choose_estim(patient, needed, reason=""):
    patient["Estim Needed"] = bool(needed)
    patient["Estim Decision Pending"] = False
    patient["Estim Skip Reason"] = "" if needed else (reason or "Not needed")
    if needed:
        patient["Estim Done"] = False
        patient["Stage"] = "Waiting for Estim"
    else:
        patient["Estim Room"] = ""
        # Skipping Estim does not complete the visit if the provider has not seen the patient.
        patient["Stage"] = "Ready to Leave" if patient.get("Provider Seen") else "Waiting for Provider"
    return patient

def mark_completed(patient):
    patient["Stage"] = "Completed"
    patient["Completed At"] = now_stamp()
    return patient

def reopen_patient(patient):
    patient["Stage"] = "Ready to Leave"
    patient.pop("Completed At", None)
    return patient

def elapsed_estim(patient, now=None):
    raw = patient.get("Actual Estim Start")
    if not raw:
        return None
    try:
        start = datetime.fromisoformat(raw)
        if start.tzinfo is None:
            start = start.replace(tzinfo=TIMEZONE)
        end_raw = patient.get("Actual Estim End")
        end = datetime.fromisoformat(end_raw) if end_raw else (now or now_local())
        if end.tzinfo is None:
            end = end.replace(tzinfo=TIMEZONE)
        return max(0, int((end - start).total_seconds()))
    except (ValueError, TypeError):
        return None

def room_status(patients):
    occupied = {}
    for patient in patients:
        if patient.get("Stage") == "Estim in Progress" and patient.get("Estim Room"):
            occupied[patient["Estim Room"]] = patient
    return {room: occupied.get(room) for room in ESTIM_ROOMS}
