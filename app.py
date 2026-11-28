import streamlit as st
from datetime import datetime
from streamlit_autorefresh import st_autorefresh

from config import APP_NAME, TIMEZONE, REFRESH_SECONDS, PROVIDERS, ESTIM_ROOMS
from storage import load_patients, save_patients, reset_patients
from scheduler import (
    rebuild_schedule, parse_time, display_time, now_local, now_stamp,
    start_estim, finish_estim, mark_patient_moved, mark_provider_seen,
    choose_estim, mark_completed, reopen_patient, room_status,
    elapsed_estim, room_is_available, arrival_message, suggest_appointment, suggest_flow,
)

st.set_page_config(page_title=APP_NAME, page_icon="🏥", layout="wide")
st.markdown("""
<style>
    .block-container {padding-top: 2rem; padding-bottom: 3rem; padding-left: 3rem; padding-right: 3rem; max-width: 1600px;}
    div[data-testid="stVerticalBlock"] > div:has(> div[data-testid="stExpander"]) {margin-bottom: 0.6rem;}
    div[data-testid="stMetric"] {padding: 0.35rem 0.2rem;}
    div[data-testid="stForm"] {padding: 1rem 1.2rem; border-radius: 0.7rem;}
    .stButton button {min-height: 2.55rem;}
    @media (max-width: 900px) {
        .block-container {padding-left: 1rem; padding-right: 1rem;}
    }
</style>
""", unsafe_allow_html=True)
st_autorefresh(interval=REFRESH_SECONDS * 1000, key="nems_refresh")

now = now_local()
today = now.strftime("%Y-%m-%d")

def save_and_refresh(records):
    save_patients(rebuild_schedule(records))
    st.rerun()

def get_patient(records, pid):
    return next(p for p in records if p.get("id") == pid)

def elapsed_label(seconds):
    if seconds is None:
        return "—"
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

def stage_color(stage):
    return {
        "Estim in Progress": "🟢",
        "Move to Provider": "🟠",
        "At Provider": "🔵",
        "Provider Decision": "🟣",
        "Ready to Leave": "✅",
        "Completed": "☑️",
    }.get(stage, "⚪")

st.title("NEMS Estim")
st.caption(f"Daily Patient Flow Dashboard · {today} · Auto-refresh every {REFRESH_SECONDS} seconds")

patients = rebuild_schedule(load_patients())
save_patients(patients)

head_left, head_right = st.columns([4, 1])
head_left.caption(f"Current time: {now.strftime('%I:%M:%S %p').lstrip('0')}")
if head_right.button("Refresh now", use_container_width=True):
    st.rerun()

# Summary
active = [p for p in patients if p.get("Stage") != "Completed"]
in_estim = [p for p in active if p.get("Stage") == "Estim in Progress"]
ready = [p for p in active if p.get("Stage") == "Ready to Leave"]
review = [p for p in active if p.get("Conflict") or p.get("Flow Suggestion") == "Review timing"]
m1, m2, m3, m4 = st.columns(4)
m1.metric("Active patients", len(active))
m2.metric("In Estim", len(in_estim))
m3.metric("Ready to leave", len(ready))
m4.metric("Needs review", len(review))

st.divider()

# Room dashboard
st.subheader("Estim Room Status")
room_cols = st.columns(len(ESTIM_ROOMS))
rooms = room_status(patients)
for col, room in zip(room_cols, ESTIM_ROOMS):
    patient = rooms[room]
    with col:
        with st.container(border=True):
            st.markdown(f"**Room {room}**")
            if patient:
                seconds = elapsed_estim(patient)
                start_raw = patient.get("Actual Estim Start", "")
                try:
                    start_display = datetime.fromisoformat(start_raw).strftime("%I:%M:%S %p").lstrip("0")
                except (ValueError, TypeError):
                    start_display = start_raw or "Unknown"
                st.success(f"In use · {patient.get('Patient', 'Patient')}")
                st.caption(f"Started: {start_display}")
                st.metric("Elapsed", elapsed_label(seconds))
            else:
                st.info("Available")

st.divider()

# Add patient
with st.expander("Add Patient", expanded=True):
    st.markdown("#### Patient details")
    add_provider = st.radio(
        "Provider",
        list(PROVIDERS),
        horizontal=True,
        key="add_provider_choice",
    )
    suggested_appt = suggest_appointment(patients, add_provider)
    suggested_display = display_time(suggested_appt)
    st.caption(f"Suggested next appointment for {add_provider}: **{suggested_display}** · You can change it below.")
    with st.form("add_patient", clear_on_submit=True):
        c1, c2 = st.columns([1.2, 1])
        name = c1.text_input("Patient last name", placeholder="Last name")
        appointment = c2.text_input("Appointment time", value=suggested_display, placeholder="9:30 AM")
        c3, c4 = st.columns([1, 1])
        arrival = c3.text_input("Arrival time", value=now.strftime("%I:%M %p").lstrip("0"))
        estim_needed_initial = c4.checkbox("Estim expected", value=True)
        if appointment.strip() and arrival.strip() and parse_time(appointment) and parse_time(arrival):
            suggested_flow = suggest_flow(appointment, arrival)
        else:
            suggested_flow = "Estim First"
        st.markdown("#### Suggested patient flow")
        st.caption(f"Based on arrival and appointment time, the suggested order is **{suggested_flow}**. You can change it.")
        flow_choice = st.radio(
            "Initial order",
            ["Estim First", "Provider First"],
            index=0 if suggested_flow == "Estim First" else 1,
            horizontal=True,
            key="add_flow_choice",
        )
        add = st.form_submit_button("Add patient", type="primary", use_container_width=True)
        if add:
            if not name.strip():
                st.error("Enter a patient last name.")
            elif appointment.strip() and not parse_time(appointment):
                st.error("Enter a valid appointment time, such as 9:30 AM, 930a, or 14:30.")
            elif arrival.strip() and not parse_time(arrival):
                st.error("Enter a valid arrival time.")
            else:
                appt_display = display_time(appointment) if appointment.strip() else ""
                arrival_display = display_time(arrival) if arrival.strip() else now.strftime("%H:%M")
                patient = {
                    "id": now_stamp() + "-" + str(len(patients)),
                    "Patient": name.strip(),
                    "Status": add_provider,
                    "Appt Time": appt_display,
                    "Provider Room": PROVIDERS[add_provider],
                    "Estim Room": "",
                    "Estim Done": False,
                    "Arrival": arrival_display,
                    "Flow Suggestion": flow_choice,
                    "Flow Override": flow_choice != suggested_flow,
                    "Stage": "Waiting for Estim" if flow_choice == "Estim First" else "Waiting for Provider",
                    "Estim Needed": bool(estim_needed_initial),
                    "Estim Decision Pending": False,
                }
                if not estim_needed_initial:
                    patient["Estim Skip Reason"] = "Not needed"
                patients.append(patient)
                save_and_refresh(patients)

# Board controls
st.subheader("Patient Flow")
ctrl1, ctrl2, ctrl3, ctrl4 = st.columns([1, 1, 2, 2])
if ctrl1.button("Expand all", use_container_width=True):
    st.session_state["patients_expanded"] = True
    st.rerun()
if ctrl2.button("Collapse all", use_container_width=True):
    st.session_state["patients_expanded"] = False
    st.rerun()
search = ctrl3.text_input("Search patient", placeholder="Last name")
show_completed = ctrl4.checkbox("Show completed patients", value=False)

visible = [
    p for p in patients
    if (show_completed or p.get("Stage") != "Completed")
    and (not search.strip() or search.lower() in p.get("Patient", "").lower())
]
visible.sort(key=lambda p: (p.get("Appt Time") or "99:99", p.get("Arrival") or ""))

if not visible:
    st.info("No patients to display. Add a patient above.")
else:
    expanded = st.session_state.get("patients_expanded", False)
    for patient in visible:
        pid = patient["id"]
        stage = patient.get("Stage", "Waiting for Estim")
        room = patient.get("Estim Room")
        appt = display_time(patient.get("Appt Time", ""))
        title = f"{stage_color(stage)}  {patient.get('Patient', 'Unnamed')}  ·  {patient.get('Status', '')}  ·  Appt {appt or '—'}  ·  {stage}"
        with st.expander(title, expanded=expanded):
            top1, top2, top3, top4 = st.columns(4)
            top1.write(f"**Provider:** {patient.get('Status', '—')}")
            top2.write(f"**Provider room:** {patient.get('Provider Room') or PROVIDERS.get(patient.get('Status'), '—')}")
            top3.write(f"**Appointment:** {appt or '—'}")
            top4.write(f"**Arrival:** {display_time(patient.get('Arrival', '')) or '—'}")

            message = arrival_message(patient)
            if message:
                st.caption(message)
            flow_text = patient.get("Flow Suggestion", "")
            if flow_text:
                st.caption(f"Suggested order: **{flow_text}**" + (" · Manually adjusted" if patient.get("Flow Override") else ""))
            if patient.get("Conflict"):
                st.error(patient["Conflict"])

            if stage == "Estim in Progress":
                st.info(
                    f"Estim started at {datetime.fromisoformat(patient['Actual Estim Start']).strftime('%I:%M:%S %p').lstrip('0') if patient.get('Actual Estim Start') else 'unknown'} · "
                    f"Elapsed {elapsed_label(elapsed_estim(patient))} · Room {room}"
                )
            elif stage == "Move to Provider":
                st.warning(f"Estim complete. Move patient to Provider Room {patient.get('Provider Room') or PROVIDERS.get(patient.get('Status'), '—')}.")
            elif stage == "At Provider":
                st.info(f"Patient moved to Provider Room {patient.get('Provider Room') or PROVIDERS.get(patient.get('Status'), '—')}. Next: confirm provider has seen the patient.")
            elif stage == "Provider Decision":
                st.info("Provider has seen the patient. Confirm whether Estim is needed.")
            elif stage == "Ready to Leave" and patient.get("Estim Skip Reason"):
                st.caption(f"Estim skipped: {patient['Estim Skip Reason']}")

            # Room preference and quick assignment
            if stage in ("Waiting for Estim", "Provider Decision"):
                r1, r2 = st.columns([2, 3])
                current_room = patient.get("Estim Room") if patient.get("Estim Room") in ESTIM_ROOMS else "Auto"
                room_choice = r1.selectbox(
                    "Preferred Estim room",
                    ["Auto"] + ESTIM_ROOMS,
                    index=(["Auto"] + ESTIM_ROOMS).index(current_room),
                    key=f"room_pref_{pid}",
                )
                preference = r2.text_input(
                    "Room / bed preference (optional)",
                    value=patient.get("Room Preference", ""),
                    key=f"room_note_{pid}",
                    placeholder="e.g. needs adjustable-height bed",
                )
                if r1.button("Save room preference", key=f"save_room_{pid}"):
                    p = get_patient(patients, pid)
                    p["Estim Room"] = "" if room_choice == "Auto" else room_choice
                    p["Room Preference"] = preference.strip()
                    save_and_refresh(patients)

            # Actions by workflow stage
            if stage == "Waiting for Estim":
                room_options = ["Auto"] + ESTIM_ROOMS
                selected = st.session_state.get(f"room_pref_{pid}", current_room if 'current_room' in locals() else "Auto")
                selected_room = None if selected == "Auto" else selected
                action_cols = st.columns([1, 1, 2])
                if action_cols[0].button("Start Estim", key=f"start_{pid}", type="primary", use_container_width=True):
                    try:
                        p = get_patient(patients, pid)
                        chosen = p.get("Estim Room") or selected_room
                        start_estim(patients, p, chosen)
                        save_and_refresh(patients)
                    except ValueError as exc:
                        st.error(str(exc))
                if action_cols[1].button("Skip Estim", key=f"skip_wait_{pid}", use_container_width=True):
                    choose_estim(get_patient(patients, pid), False, "Patient declined / not needed")
                    save_and_refresh(patients)
                action_cols[2].caption("Choose a preferred room above before starting, or leave Auto for the next available room.")

            elif stage == "Estim in Progress":
                action_cols = st.columns([1, 2])
                if action_cols[0].button("Estim complete", key=f"finish_{pid}", type="primary", use_container_width=True):
                    finish_estim(get_patient(patients, pid))
                    save_and_refresh(patients)
                with action_cols[1].popover("Change occupied room"):
                    new_room = st.selectbox("Move to room", ESTIM_ROOMS, key=f"move_room_select_{pid}")
                    if st.button("Confirm room change", key=f"move_room_{pid}"):
                        p = get_patient(patients, pid)
                        if room_is_available(patients, new_room, pid):
                            p["Estim Room"] = new_room
                            save_and_refresh(patients)
                        else:
                            st.error(f"Room {new_room} is already occupied.")

            elif stage == "Move to Provider":
                if st.button(f"Patient moved to Provider Room {patient.get('Provider Room') or PROVIDERS.get(patient.get('Status'), '')}", key=f"moved_{pid}", type="primary", use_container_width=True):
                    mark_patient_moved(get_patient(patients, pid))
                    save_and_refresh(patients)

            elif stage == "At Provider":
                if st.button("Provider seen", key=f"seen_after_estim_{pid}", type="primary", use_container_width=True):
                    mark_provider_seen(get_patient(patients, pid))
                    save_and_refresh(patients)

            elif stage == "Waiting for Provider":
                c1, c2 = st.columns(2)
                if c1.button("Provider seen", key=f"seen_{pid}", type="primary", use_container_width=True):
                    mark_provider_seen(get_patient(patients, pid))
                    save_and_refresh(patients)
                if c2.button("Skip Estim / ready to leave", key=f"skip_provider_{pid}", use_container_width=True):
                    choose_estim(get_patient(patients, pid), False, "Patient declined / not needed")
                    save_and_refresh(patients)

            elif stage == "Provider Decision":
                c1, c2 = st.columns(2)
                if c1.button("Estim needed", key=f"decision_yes_{pid}", type="primary", use_container_width=True):
                    choose_estim(get_patient(patients, pid), True)
                    save_and_refresh(patients)
                if c2.button("No Estim — ready to leave", key=f"decision_no_{pid}", use_container_width=True):
                    choose_estim(get_patient(patients, pid), False, "Not needed after provider visit")
                    save_and_refresh(patients)

            elif stage == "Ready to Leave":
                if st.button("Visit complete", key=f"complete_{pid}", type="primary", use_container_width=True):
                    mark_completed(get_patient(patients, pid))
                    save_and_refresh(patients)

            elif stage == "Completed":
                if st.button("Reopen visit", key=f"reopen_{pid}"):
                    reopen_patient(get_patient(patients, pid))
                    save_and_refresh(patients)

            with st.expander("Edit patient details", expanded=False):
                e1, e2, e3 = st.columns([1.2, 1, 1])
                new_name = e1.text_input("Last name", value=patient.get("Patient", ""), key=f"edit_name_{pid}")
                new_provider = e2.radio("Provider", list(PROVIDERS), index=list(PROVIDERS).index(patient.get("Status")) if patient.get("Status") in PROVIDERS else 0, horizontal=True, key=f"edit_provider_{pid}")
                new_appt = e3.text_input("Appointment", value=patient.get("Appt Time", ""), key=f"edit_appt_{pid}")
                new_flow = st.radio("Patient order", ["Estim First", "Provider First"], index=0 if patient.get("Flow Suggestion") == "Estim First" else 1, horizontal=True, key=f"edit_flow_{pid}")
                if st.button("Save patient details", key=f"edit_save_{pid}"):
                    if not new_name.strip():
                        st.error("Patient last name cannot be blank.")
                    elif new_appt.strip() and not parse_time(new_appt):
                        st.error("Enter a valid appointment time.")
                    else:
                        p = get_patient(patients, pid)
                        p["Patient"] = new_name.strip()
                        p["Status"] = new_provider
                        p["Provider Room"] = PROVIDERS[new_provider]
                        p["Appt Time"] = display_time(new_appt) if new_appt.strip() else ""
                        p["Flow Suggestion"] = new_flow
                        p["Flow Override"] = True
                        if not p.get("Provider Seen") and p.get("Stage") in ("Waiting for Estim", "Waiting for Provider"):
                            p["Stage"] = "Waiting for Estim" if new_flow == "Estim First" else "Waiting for Provider"
                        save_and_refresh(patients)

st.divider()
st.subheader("Daily Controls")
with st.expander("Reset daily board"):
    st.warning("This permanently clears today's temporary patient information.")
    confirm = st.checkbox("I understand that this will clear today's board.")
    if st.button("Reset today's board", disabled=not confirm, type="primary"):
        reset_patients()
        st.session_state["patients_expanded"] = False
        st.rerun()

st.caption("NEMS Estim · Temporary daily board · Times shown in Pacific Time")
