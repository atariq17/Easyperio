"""
PerioChart Mobile — Python (Streamlit) Edition
==============================================
A single-file clinical periodontal charting web app using FDI notation.

Features:
- Live KPI summary bar (BOP%, Plaque%, SUPP sites, Mean PD, >=4mm, >=5mm, Missing)
- Upper & Lower arch tooth selector with mobility, furcation, missing & implant flags
- 6-site measurement editor (DB, B, MB, DL, L, ML) with CAL = PD - GM convention
- Site-level notes with quick clinical preset chips
- Voice/Text command parser (e.g., "tooth 16", "probing 5 4 6", "bleeding", "note calculus")
- Interactive full-arch SVG probing chart (GM in blue, PD in teal/red)
- CSV Import & Export (compatible with perio_chart.html)
- Baseline vs. Follow-up CSV compare mode with PD delta badges
- Printable HTML summary report download

How to run:
    pip install streamlit pandas
    streamlit run perio_chart.py
"""

import csv
import io
import re
from datetime import date
from html import escape
from typing import Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

# ==============================================================================
# CONSTANTS & CLINICAL CONFIGURATION (FDI Notation)
# ==============================================================================
UPPER_TEETH: List[int] = [18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28]
LOWER_TEETH: List[int] = [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38]
ALL_TEETH: List[int] = UPPER_TEETH + LOWER_TEETH

SITES_ORDER: List[Dict[str, str]] = [
    {"key": "DB", "surface": "buccal", "full": "Distobuccal"},
    {"key": "B",  "surface": "buccal", "full": "Buccal"},
    {"key": "MB", "surface": "buccal", "full": "Mesiobuccal"},
    {"key": "DL", "surface": "lingual", "full": "Distolingual"},
    {"key": "L",  "surface": "lingual", "full": "Lingual"},
    {"key": "ML", "surface": "lingual", "full": "Mesiolingual"},
]

SITE_KEYS: List[str] = [s["key"] for s in SITES_ORDER]
MOLAR_TEETH = {18, 17, 16, 26, 27, 28, 48, 47, 46, 36, 37, 38}
ROMAN = ["0", "I", "II", "III"]

NOTE_PRESETS = [
    "Calculus",
    "Overhang",
    "Open contact",
    "Pain/Sensitive",
    "Exudate",
    "Vertical defect",
    "Fremitus",
]


# ==============================================================================
# DATA MODEL & HELPER FUNCTIONS
# ==============================================================================
def create_empty_tooth(fdi: int) -> Dict:
    """Create a default healthy tooth dictionary with 6 sites."""
    return {
        "fdi": fdi,
        "missing": False,
        "implant": False,
        "mobility": 0,
        "furcation": 0,
        "sites": {
            key: {"pd": 2, "gm": 0, "bop": False, "plaque": False, "supp": False, "note": ""}
            for key in SITE_KEYS
        },
    }


def init_empty_chart() -> Dict[int, Dict]:
    """Initialize all 32 FDI teeth with default values."""
    return {fdi: create_empty_tooth(fdi) for fdi in ALL_TEETH}


def calc_cal(site: Dict) -> int:
    """Clinical Attachment Level: CAL = PD - GM (negative GM = recession)."""
    return int(site.get("pd", 0)) - int(site.get("gm", 0))


def get_tooth_label(fdi: int) -> str:
    """Return human-readable clinical label for an FDI tooth number."""
    q = fdi // 10
    n = fdi % 10
    quad_map = {1: "UR", 2: "UL", 3: "LL", 4: "LR"}
    type_map = {
        1: "Central Incisor",
        2: "Lateral Incisor",
        3: "Canine",
        4: "1st Premolar",
        5: "2nd Premolar",
        6: "1st Molar",
        7: "2nd Molar",
        8: "3rd Molar",
    }
    return f"{quad_map.get(q, '')} {type_map.get(n, '')}".strip()


def load_sample_data() -> None:
    """Populate session state with realistic moderate periodontitis findings."""
    teeth = init_empty_chart()
    for fdi in [18, 28, 38, 48, 36]:
        teeth[fdi]["missing"] = True
    teeth[46]["implant"] = True

    for fdi, t in teeth.items():
        if t["missing"]:
            continue
        for key in SITE_KEYS:
            t["sites"][key]["pd"] = 2 + ((fdi + len(key)) % 2)
            t["sites"][key]["gm"] = 0

    def seed(fdi: int, key: str, **kwargs) -> None:
        teeth[fdi]["sites"][key].update(kwargs)

    seed(16, "DB", pd=6, gm=-1, bop=True, plaque=True, supp=True, note="Heavy calculus")
    seed(16, "B", pd=4, gm=-1, bop=True)
    seed(16, "MB", pd=5, gm=0, bop=True, plaque=True)
    teeth[16]["mobility"] = 1
    teeth[16]["furcation"] = 2

    seed(26, "MB", pd=5, gm=-1, bop=True, plaque=True, note="Overhang")
    seed(26, "DL", pd=6, gm=-2, bop=True, supp=True, note="Vertical defect")
    teeth[26]["furcation"] = 1

    seed(11, "B", pd=3, gm=-2, bop=False, note="Recession, sensitive")
    seed(46, "DB", pd=5, gm=0, bop=True, plaque=True, note="Implant peri-mucositis site")
    seed(41, "L", pd=4, gm=-2, bop=True, plaque=True, note="Calculus")

    st.session_state.teeth = teeth
    st.session_state.patient_label = "Patient #1042 — Moderate Periodontitis"
    st.session_state.exam_date = date.today().isoformat()
    st.session_state.examiner_name = "Dr. A. Rahman"


def compute_metrics(teeth: Dict[int, Dict]) -> Dict:
    """Calculate summary KPIs across all present teeth."""
    total_sites = bop_sites = plaque_sites = supp_sites = 0
    sum_pd = count_4 = count_5 = missing_count = 0

    for fdi in ALL_TEETH:
        t = teeth[fdi]
        if t["missing"]:
            missing_count += 1
            continue
        for key in SITE_KEYS:
            site = t["sites"][key]
            pd_val = int(site["pd"])
            total_sites += 1
            sum_pd += pd_val
            if pd_val >= 4:
                count_4 += 1
            if pd_val >= 5:
                count_5 += 1
            if site["bop"]:
                bop_sites += 1
            if site["plaque"]:
                plaque_sites += 1
            if site["supp"]:
                supp_sites += 1

    return {
        "total_sites": total_sites,
        "bop_pct": round((bop_sites / total_sites) * 100) if total_sites else 0,
        "plaque_pct": round((plaque_sites / total_sites) * 100) if total_sites else 0,
        "supp_sites": supp_sites,
        "mean_pd": round(sum_pd / total_sites, 1) if total_sites else 0.0,
        "count_4": count_4,
        "count_5": count_5,
        "missing_count": missing_count,
    }


# ==============================================================================
# CSV EXPORT & IMPORT (Compatible with perio_chart.html)
# ==============================================================================
def export_csv_bytes(teeth: Dict[int, Dict], patient: str, exam_date: str, examiner: str) -> bytes:
    """Export long-format clinical CSV as UTF-8 bytes."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "patient", "date", "examiner", "tooth", "site", "PD", "GM", "CAL",
        "BOP", "PL", "SUPP", "mobility", "furcation", "missing", "implant", "site_note",
    ])

    for fdi in ALL_TEETH:
        t = teeth[fdi]
        for key in SITE_KEYS:
            s = t["sites"][key]
            missing = 1 if t["missing"] else 0
            writer.writerow([
                patient,
                exam_date,
                examiner,
                fdi,
                key,
                "" if missing else s["pd"],
                "" if missing else s["gm"],
                "" if missing else calc_cal(s),
                "" if missing else (1 if s["bop"] else 0),
                "" if missing else (1 if s["plaque"] else 0),
                "" if missing else (1 if s["supp"] else 0),
                t["mobility"],
                t["furcation"],
                missing,
                1 if t["implant"] else 0,
                "" if missing else s["note"],
            ])

    return buf.getvalue().encode("utf-8")


def _parse_truthy(val) -> bool:
    return str(val or "").strip().lower() in {"1", "true", "yes", "y", "+"}


def _norm_header(h: str) -> str:
    return re.sub(r"[\s_-]+", "", str(h or "").strip().lower())


def parse_csv_upload(uploaded_bytes: bytes) -> Tuple[Optional[Dict], Optional[str]]:
    """Parse an uploaded CSV file with flexible column aliases."""
    try:
        text = uploaded_bytes.decode("utf-8-sig")
        reader = list(csv.reader(io.StringIO(text)))
        if len(reader) < 2:
            return None, "CSV file is empty or missing data rows."

        headers = {_norm_header(h): i for i, h in enumerate(reader[0])}

        def find_col(aliases: List[str]) -> int:
            for a in aliases:
                if a in headers:
                    return headers[a]
            return -1

        col = {
            "tooth": find_col(["tooth", "fdi", "toothnumber", "toothid"]),
            "site": find_col(["site", "sitecode", "surface"]),
            "pd": find_col(["pd", "pocketdepth", "probingdepth", "depth"]),
            "gm": find_col(["gm", "gingivalmargin", "margin", "recession"]),
            "bop": find_col(["bop", "bleeding", "bleedingonprobing"]),
            "pl": find_col(["pl", "plaque"]),
            "supp": find_col(["supp", "suppuration", "pus", "exudate"]),
            "mobility": find_col(["mobility", "mob"]),
            "furc": find_col(["furcation", "furc"]),
            "missing": find_col(["missing", "status"]),
            "implant": find_col(["implant"]),
            "note": find_col(["sitenote", "note", "notes", "comment", "comments"]),
            "patient": find_col(["patient", "patientname", "patientlabel", "patientid"]),
            "date": find_col(["date", "chartdate", "examdate"]),
            "examiner": find_col(["examiner", "examinername", "clinician", "doctor"]),
        }

        if col["tooth"] == -1 or col["site"] == -1:
            return None, "Missing required CSV columns: 'Tooth' (or 'FDI') and 'Site'."

        new_teeth = init_empty_chart()
        touched_teeth = set()
        site_rows = 0
        notes_count = 0
        meta = {"patient": None, "date": None, "examiner": None}

        full_map = {s["full"].upper(): s["key"] for s in SITES_ORDER}

        for row in reader[1:]:
            if not row or not any(c.strip() for c in row):
                continue
            try:
                fdi = int(str(row[col["tooth"]]).strip())
            except (ValueError, IndexError):
                continue
            if fdi not in new_teeth:
                continue

            raw_site = str(row[col["site"]]).strip().upper() if col["site"] < len(row) else ""
            site_key = raw_site if raw_site in SITE_KEYS else full_map.get(raw_site)
            if not site_key:
                continue

            t = new_teeth[fdi]
            touched_teeth.add(fdi)
            site_rows += 1

            for m_key in ("patient", "date", "examiner"):
                c_idx = col[m_key]
                if not meta[m_key] and c_idx >= 0 and c_idx < len(row) and row[c_idx].strip():
                    meta[m_key] = row[c_idx].strip()

            if col["missing"] >= 0 and col["missing"] < len(row):
                mv = row[col["missing"]].strip().lower()
                if mv == "missing" or _parse_truthy(mv):
                    t["missing"] = True
            if col["implant"] >= 0 and col["implant"] < len(row) and _parse_truthy(row[col["implant"]]):
                t["implant"] = True
            if col["mobility"] >= 0 and col["mobility"] < len(row) and row[col["mobility"]].strip():
                t["mobility"] = max(0, min(3, round(float(row[col["mobility"]]))))
            if col["furc"] >= 0 and col["furc"] < len(row) and row[col["furc"]].strip():
                t["furcation"] = max(0, min(3, round(float(row[col["furc"]]))))

            site = t["sites"][site_key]
            if col["pd"] >= 0 and col["pd"] < len(row) and row[col["pd"]].strip():
                site["pd"] = max(0, min(12, round(float(row[col["pd"]]))))
            if col["gm"] >= 0 and col["gm"] < len(row) and row[col["gm"]].strip():
                site["gm"] = max(-10, min(10, round(float(row[col["gm"]]))))
            if col["bop"] >= 0 and col["bop"] < len(row):
                site["bop"] = _parse_truthy(row[col["bop"]])
            if col["pl"] >= 0 and col["pl"] < len(row):
                site["plaque"] = _parse_truthy(row[col["pl"]])
            if col["supp"] >= 0 and col["supp"] < len(row):
                site["supp"] = _parse_truthy(row[col["supp"]])
            if col["note"] >= 0 and col["note"] < len(row):
                site["note"] = row[col["note"]].strip()
                if site["note"]:
                    notes_count += 1

        if site_rows == 0:
            return None, "No valid FDI tooth/site rows found in this CSV."

        return {
            "teeth": new_teeth,
            "meta": meta,
            "tooth_count": len(touched_teeth),
            "site_rows": site_rows,
            "notes_count": notes_count,
        }, None
    except Exception as exc:
        return None, f"Failed to parse CSV: {exc}"


# ==============================================================================
# VOICE / TEXT COMMAND PARSER
# ==============================================================================
def execute_voice_command(raw_text: str) -> str:
    """Parse natural clinical voice/text commands and mutate session state."""
    text = raw_text.lower().strip()
    feedback: List[str] = []

    tooth_match = re.search(r"(?:tooth|go to|select)\s+(\d{2})", text)
    if tooth_match:
        fdi = int(tooth_match.group(1))
        if fdi in ALL_TEETH:
            st.session_state.selected_tooth = fdi
            st.session_state.arch_view = "Upper Arch" if fdi in UPPER_TEETH else "Lower Arch"
            feedback.append(f"Tooth {fdi}")

    site_aliases = [
        ("distobuccal", 0), ("db", 0),
        ("mesiobuccal", 2), ("mb", 2),
        ("distolingual", 3), ("dl", 3),
        ("mesiolingual", 5), ("ml", 5),
        ("buccal", 1), ("facial", 1),
        ("lingual", 4), ("palatal", 4),
    ]
    for alias, idx in site_aliases:
        if re.search(rf"\b{alias}\b", text):
            st.session_state.selected_site_idx = idx
            feedback.append(f"Site {SITE_KEYS[idx]}")
            break

    t = st.session_state.teeth[st.session_state.selected_tooth]
    site_idx = st.session_state.selected_site_idx
    site = t["sites"][SITE_KEYS[site_idx]]

    probe3 = re.search(r"(?:probing|depths)\s+(\d{1,2})\s+(\d{1,2})\s+(\d{1,2})", text)
    if probe3:
        start = 0 if site_idx < 3 else 3
        vals = [int(probe3.group(1)), int(probe3.group(2)), int(probe3.group(3))]
        for offset, val in enumerate(vals):
            t["sites"][SITE_KEYS[start + offset]]["pd"] = max(0, min(12, val))
        feedback.append(f"PD {vals[0]}-{vals[1]}-{vals[2]}")
    else:
        pd_match = re.search(r"(?:pocket|depth|pd)\s+(\d{1,2})", text)
        if pd_match:
            site["pd"] = max(0, min(12, int(pd_match.group(1))))
            feedback.append(f"PD {site['pd']}")

    rec_match = re.search(r"recession\s+(\d{1,2})", text)
    if rec_match:
        site["gm"] = -abs(int(rec_match.group(1)))
        feedback.append(f"GM {site['gm']}")

    gm_match = re.search(r"(?:gm|margin)\s+(minus\s+|-)?(\d{1,2})", text)
    if gm_match:
        val = int(gm_match.group(2))
        site["gm"] = -val if gm_match.group(1) else val
        feedback.append(f"GM {site['gm']}")

    if re.search(r"no bleeding|clear bleeding|no bop", text):
        site["bop"] = False
        feedback.append("BOP off")
    elif re.search(r"bleeding|\bbop\b", text):
        site["bop"] = True
        feedback.append("BOP on")

    if re.search(r"no plaque|clear plaque", text):
        site["plaque"] = False
        feedback.append("PL off")
    elif re.search(r"plaque|\bpl\b", text):
        site["plaque"] = True
        feedback.append("PL on")

    if re.search(r"clear suppuration|no suppuration", text):
        site["supp"] = False
        feedback.append("SUPP off")
    elif re.search(r"suppuration|\bsupp\b|\bpus\b", text):
        site["supp"] = True
        feedback.append("SUPP on")

    if re.search(r"\bmissing\b", text):
        t["missing"] = True
        feedback.append("Marked missing")

    mob_match = re.search(r"mobility\s+([0-3])", text)
    if mob_match:
        t["mobility"] = int(mob_match.group(1))
        feedback.append(f"Mobility {t['mobility']}")

    furc_match = re.search(r"furcation\s+([0-3])", text)
    if furc_match:
        t["furcation"] = int(furc_match.group(1))
        feedback.append(f"Furcation {t['furcation']}")

    note_match = re.search(r"\bnote\s+(.+)", raw_text, flags=re.IGNORECASE)
    if note_match:
        site["note"] = note_match.group(1).strip()
        feedback.append("Note saved")

    return f"Applied: {', '.join(feedback)}" if feedback else "No matching command found."


# ==============================================================================
# SVG ARCH VISUALIZATION & PRINTABLE HTML REPORT
# ==============================================================================
def build_arch_svg(teeth: Dict[int, Dict], teeth_list: List[int], is_upper: bool, active_tooth: int) -> str:
    """Generate an inline SVG plotting tooth silhouettes, GM (blue) & PD (teal/red)."""
    col_w = 40
    width = len(teeth_list) * col_w + 16
    height = 130
    base_y = 58 if is_upper else 72
    direction = -1 if is_upper else 1

    gm_points: List[str] = []
    pd_points: List[str] = []
    parts: List[str] = []

    for i, fdi in enumerate(teeth_list):
        t = teeth[fdi]
        cx = 8 + i * col_w + col_w / 2
        label_y = 120 if is_upper else 16
        fill = "#f1f5f9" if t["missing"] else "#ffffff"
        stroke = "#0d9488" if fdi == active_tooth else "#cbd5e1"
        sw = 2.2 if fdi == active_tooth else 1.0
        txt_fill = "#94a3b8" if t["missing"] else "#0f172a"
        suffix = "I" if t["implant"] else ("M" if t["missing"] else "")

        parts.append(
            f'<rect x="{cx - 15}" y="{20 if is_upper else 28}" width="30" height="76" rx="8" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<text x="{cx}" y="{label_y}" text-anchor="middle" font-size="10" font-weight="700" '
            f'fill="{txt_fill}" font-family="Inter, sans-serif">{fdi}{suffix}</text>'
        )

        if not t["missing"]:
            for s_idx, sk in enumerate(["DB", "B", "MB"]):
                s = t["sites"][sk]
                sx = cx + (s_idx - 1) * 9
                gm_y = base_y - (s["gm"] * 3 * direction)
                pd_y = gm_y + (s["pd"] * 4 * direction)
                gm_points.append(f"{sx},{gm_y}")
                pd_points.append(f"{sx},{pd_y}")
                if s["pd"] >= 5:
                    parts.append(f'<circle cx="{sx}" cy="{pd_y}" r="2.6" fill="#dc2626"/>')
                if s["bop"]:
                    parts.append(f'<circle cx="{sx}" cy="{base_y - direction * 26}" r="2" fill="#ef4444"/>')

    gm_line = (
        f'<polyline points="{" ".join(gm_points)}" fill="none" stroke="#0284c7" stroke-width="1.8"/>'
        if len(gm_points) > 1
        else ""
    )
    pd_line = (
        f'<polyline points="{" ".join(pd_points)}" fill="none" stroke="#0d9488" stroke-width="2"/>'
        if len(pd_points) > 1
        else ""
    )

    return (
        f'<svg viewBox="0 0 {width} {height}" style="width:100%; max-width:100%; height:auto; display:block;">'
        f'<line x1="8" y1="{base_y}" x2="{width - 8}" y2="{base_y}" stroke="#cbd5e1" stroke-dasharray="3 3" stroke-width="1"/>'
        f'{"".join(parts)}{gm_line}{pd_line}</svg>'
    )


def build_printable_html_report(teeth: Dict[int, Dict], patient: str, exam_date: str, examiner: str) -> str:
    """Create a standalone printable HTML report suitable for browser Print -> Save as PDF."""
    m = compute_metrics(teeth)

    def table_html(title: str, t_list: List[int]) -> str:
        rows = []
        for fdi in t_list:
            t = teeth[fdi]
            if t["missing"]:
                rows.append(f"<tr><td><b>{fdi}</b></td><td colspan='7' style='color:#64748b'>Missing</td></tr>")
                continue
            pds = " / ".join(str(t["sites"][k]["pd"]) for k in SITE_KEYS)
            gms = " / ".join(f"+{t['sites'][k]['gm']}" if t["sites"][k]["gm"] > 0 else str(t["sites"][k]["gm"]) for k in SITE_KEYS)
            cals = " / ".join(str(calc_cal(t["sites"][k])) for k in SITE_KEYS)
            bop_c = sum(1 for k in SITE_KEYS if t["sites"][k]["bop"])
            pl_c = sum(1 for k in SITE_KEYS if t["sites"][k]["plaque"])
            supp_c = sum(1 for k in SITE_KEYS if t["sites"][k]["supp"])
            rows.append(
                f"<tr><td><b>{fdi}{' (I)' if t['implant'] else ''}</b></td>"
                f"<td>{pds}</td><td>{gms}</td><td>{cals}</td>"
                f"<td>{bop_c}/6</td><td>{pl_c}/6</td><td>{supp_c}</td>"
                f"<td>{ROMAN[t['mobility']]} / {ROMAN[t['furcation']]}</td></tr>"
            )
        return (
            f"<h3>{escape(title)}</h3>"
            f"<table><thead><tr><th>Tooth</th><th>PD (DB/B/MB/DL/L/ML)</th><th>GM</th><th>CAL</th>"
            f"<th>BOP</th><th>PL</th><th>SUPP</th><th>Mob/Furc</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )

    notes = []
    for fdi in ALL_TEETH:
        t = teeth[fdi]
        if t["missing"]:
            continue
        for k in SITE_KEYS:
            note = t["sites"][k]["note"].strip()
            if note:
                notes.append(f"<li><b>Tooth {fdi} {k}:</b> {escape(note)}</li>")

    notes_block = f"<ul>{''.join(notes)}</ul>" if notes else "<p><i>No site notes recorded.</i></p>"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Perio Report - {escape(patient)}</title>
<style>
  body {{ font-family: Arial, sans-serif; color: #0f172a; margin: 24px; font-size: 12px; }}
  h1 {{ margin: 0 0 4px 0; color: #0f766e; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(7, 1fr); gap: 8px; margin: 16px 0; text-align: center; }}
  .kpi {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; font-size: 11px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 4px 6px; text-align: left; }}
  th {{ background: #f1f5f9; }}
</style></head><body>
<h1>Periodontal Charting Summary</h1>
<p><b>Patient:</b> {escape(patient)} &nbsp;|&nbsp; <b>Date:</b> {escape(exam_date)} &nbsp;|&nbsp; <b>Examiner:</b> {escape(examiner)}</p>
<div class="kpi-grid">
  <div class="kpi"><div>BOP</div><b>{m['bop_pct']}%</b></div>
  <div class="kpi"><div>Plaque</div><b>{m['plaque_pct']}%</b></div>
  <div class="kpi"><div>SUPP</div><b>{m['supp_sites']}</b></div>
  <div class="kpi"><div>Mean PD</div><b>{m['mean_pd']}</b></div>
  <div class="kpi"><div>&ge;4mm</div><b>{m['count_4']}</b></div>
  <div class="kpi"><div>&ge;5mm</div><b>{m['count_5']}</b></div>
  <div class="kpi"><div>Missing</div><b>{m['missing_count']}</b></div>
</div>
{table_html("Upper Arch (18–28)", UPPER_TEETH)}
{table_html("Lower Arch (48–38)", LOWER_TEETH)}
<h3>Site Notes</h3>
{notes_block}
<p style="margin-top:24px; color:#64748b; border-top:1px solid #cbd5e1; padding-top:8px;">
  GM convention: negative = recession, positive = hyperplasia (CAL = PD &minus; GM). &nbsp;&nbsp; Examiner Signature: _______________________
</p>
</body></html>"""


# ==============================================================================
# STREAMLIT APP INITIALIZATION & UI
# ==============================================================================
def init_session_state() -> None:
    if "teeth" not in st.session_state:
        st.session_state.teeth = init_empty_chart()
    if "patient_label" not in st.session_state:
        st.session_state.patient_label = "Patient #1042 — Baseline"
    if "exam_date" not in st.session_state:
        st.session_state.exam_date = date.today().isoformat()
    if "examiner_name" not in st.session_state:
        st.session_state.examiner_name = "Dr. A. Rahman"
    if "selected_tooth" not in st.session_state:
        st.session_state.selected_tooth = 18
    if "selected_site_idx" not in st.session_state:
        st.session_state.selected_site_idx = 0
    if "arch_view" not in st.session_state:
        st.session_state.arch_view = "Upper Arch"
    if "baseline_teeth" not in st.session_state:
        st.session_state.baseline_teeth = None
    if "baseline_name" not in st.session_state:
        st.session_state.baseline_name = ""


def main() -> None:
    st.set_page_config(
        page_title="PerioChart Mobile (Python)",
        page_icon="🦷",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    init_session_state()

    # Subtle clinical styling
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.2rem; padding-bottom: 3rem; max-width: 780px; }
        div[data-testid="stMetric"] {
            background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px;
            padding: 6px 8px; text-align: center;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # ---- Header & Patient Metadata ----
    st.title("🦷 PerioChart Mobile")
    c1, c2, c3 = st.columns([2, 1.1, 1.4])
    with c1:
        st.session_state.patient_label = st.text_input("Patient ID / Label", st.session_state.patient_label)
    with c2:
        st.session_state.exam_date = st.text_input("Exam Date", st.session_state.exam_date)
    with c3:
        st.session_state.examiner_name = st.text_input("Examiner", st.session_state.examiner_name)

    # ---- Voice / Text Command Bar ----
    with st.expander("🎙️ Voice-to-Chart Command Input", expanded=False):
        st.caption(
            "Examples: `tooth 16`, `probing 5 4 6`, `pocket 5`, `recession 2`, "
            "`bleeding`, `plaque`, `suppuration`, `note calculus`"
        )
        with st.form("voice_cmd_form", clear_on_submit=True):
            cmd = st.text_input("Speak (via phone keyboard mic) or type a command")
            submitted = st.form_submit_button("Run Command", use_container_width=True)
            if submitted and cmd.strip():
                msg = execute_voice_command(cmd.strip())
                st.success(msg)

    # ---- Live Summary Metrics Bar ----
    m = compute_metrics(st.session_state.teeth)
    k1, k2, k3, k4, k5, k6, k7 = st.columns(7)
    k1.metric("BOP", f"{m['bop_pct']}%")
    k2.metric("Plaque", f"{m['plaque_pct']}%")
    k3.metric("SUPP", m["supp_sites"])
    k4.metric("Mean PD", m["mean_pd"])
    k5.metric("≥4mm", m["count_4"])
    k6.metric("≥5mm", m["count_5"])
    k7.metric("Missing", m["missing_count"])

    # ---- Main Navigation Tabs ----
    tab_editor, tab_overview, tab_data = st.tabs(["Chart Editor", "SVG Overview & Notes", "CSV / Report"])

    # ==================== TAB 1: CHART EDITOR ====================
    with tab_editor:
        arch = st.radio(
            "Arch",
            ["Upper Arch", "Lower Arch"],
            horizontal=True,
            index=0 if st.session_state.arch_view == "Upper Arch" else 1,
            label_visibility="collapsed",
        )
        st.session_state.arch_view = arch
        arch_teeth = UPPER_TEETH if arch == "Upper Arch" else LOWER_TEETH
        if st.session_state.selected_tooth not in arch_teeth:
            st.session_state.selected_tooth = arch_teeth[0]

        sel_fdi = st.selectbox(
            "Select Tooth (FDI)",
            arch_teeth,
            index=arch_teeth.index(st.session_state.selected_tooth),
            format_func=lambda f: f"Tooth {f} — {get_tooth_label(f)}",
        )
        st.session_state.selected_tooth = sel_fdi
        tooth = st.session_state.teeth[sel_fdi]

        # Tooth status row
        s1, s2, s3, s4 = st.columns(4)
        with s1:
            tooth["missing"] = st.checkbox("Missing", value=tooth["missing"], key=f"miss_{sel_fdi}")
        with s2:
            tooth["implant"] = st.checkbox("Implant", value=tooth["implant"], key=f"imp_{sel_fdi}")
        with s3:
            tooth["mobility"] = st.selectbox(
                "Mobility", [0, 1, 2, 3], index=tooth["mobility"],
                format_func=lambda x: ROMAN[x], key=f"mob_{sel_fdi}"
            )
        with s4:
            if sel_fdi in MOLAR_TEETH:
                tooth["furcation"] = st.selectbox(
                    "Furcation", [0, 1, 2, 3], index=tooth["furcation"],
                    format_func=lambda x: ROMAN[x], key=f"furc_{sel_fdi}"
                )
            else:
                st.caption("Furcation: N/A")

        if tooth["missing"]:
            st.warning("This tooth is marked as **Missing** and is excluded from summary statistics.")
        else:
            st.caption("GM convention: **negative = recession**, **positive = hyperplasia** (CAL = PD − GM).")

            # 6-site editor grouped by surface
            for surface_label, slice_sites in [
                ("Facial / Buccal (DB · B · MB)", SITES_ORDER[:3]),
                ("Palatal (DL · L · ML)" if sel_fdi in UPPER_TEETH else "Lingual (DL · L · ML)", SITES_ORDER[3:]),
            ]:
                st.markdown(f"**{surface_label}**")
                cols = st.columns(3)
                for col, s_def in zip(cols, slice_sites):
                    sk = s_def["key"]
                    site = tooth["sites"][sk]
                    with col:
                        with st.container(border=True):
                            # Show baseline delta if Compare Mode is active
                            delta_txt = ""
                            if st.session_state.baseline_teeth:
                                base_pd = st.session_state.baseline_teeth[sel_fdi]["sites"][sk]["pd"]
                                diff = site["pd"] - base_pd
                                if diff != 0:
                                    color = "green" if diff < 0 else "red"
                                    delta_txt = f"  :{color}[{'+' if diff > 0 else ''}{diff}]"

                            st.markdown(f"**{sk}** · CAL `{calc_cal(site)}`{delta_txt}")
                            site["pd"] = st.number_input(
                                f"PD ({sk})", 0, 12, int(site["pd"]),
                                key=f"pd_{sel_fdi}_{sk}", label_visibility="collapsed"
                            )
                            site["gm"] = st.number_input(
                                f"GM ({sk})", -10, 10, int(site["gm"]),
                                key=f"gm_{sel_fdi}_{sk}",
                                help="Gingival Margin (mm): negative = recession"
                            )
                            f1, f2, f3 = st.columns(3)
                            site["bop"] = f1.checkbox("BOP", value=site["bop"], key=f"bop_{sel_fdi}_{sk}")
                            site["plaque"] = f2.checkbox("PL", value=site["plaque"], key=f"pl_{sel_fdi}_{sk}")
                            site["supp"] = f3.checkbox("SUPP", value=site["supp"], key=f"supp_{sel_fdi}_{sk}")

            # Site-level Note Editor
            st.markdown("---")
            active_site_key = st.selectbox(
                "Site Note for:",
                SITE_KEYS,
                index=st.session_state.selected_site_idx,
                format_func=lambda k: f"Tooth {sel_fdi} — {k}",
            )
            st.session_state.selected_site_idx = SITE_KEYS.index(active_site_key)
            active_site = tooth["sites"][active_site_key]

            active_site["note"] = st.text_area(
                "Clinical Note",
                value=active_site["note"],
                placeholder="e.g., Heavy calculus, overhanging margin, sensitivity...",
                height=70,
                key=f"note_area_{sel_fdi}_{active_site_key}",
            )

            preset_cols = st.columns(4)
            for idx, preset in enumerate(NOTE_PRESETS):
                if preset_cols[idx % 4].button(f"+ {preset}", key=f"preset_{sel_fdi}_{active_site_key}_{preset}", use_container_width=True):
                    cur = active_site["note"].strip()
                    if not cur:
                        active_site["note"] = preset
                    elif preset.lower() not in cur.lower():
                        active_site["note"] = f"{cur}, {preset}"
                    st.rerun()

    # ==================== TAB 2: SVG OVERVIEW & NOTES ====================
    with tab_overview:
        st.subheader("Upper Arch (18–28)")
        st.markdown(build_arch_svg(st.session_state.teeth, UPPER_TEETH, True, st.session_state.selected_tooth), unsafe_allow_html=True)
        st.subheader("Lower Arch (48–38)")
        st.markdown(build_arch_svg(st.session_state.teeth, LOWER_TEETH, False, st.session_state.selected_tooth), unsafe_allow_html=True)
        st.caption("Legend: **Blue line** = GM · **Teal line** = PD · **Red dots** = PD ≥ 5mm / BOP")

        st.markdown("### Site Notes Log")
        note_rows = []
        for fdi in ALL_TEETH:
            t = st.session_state.teeth[fdi]
            if t["missing"]:
                continue
            for sk in SITE_KEYS:
                if t["sites"][sk]["note"].strip():
                    note_rows.append({"Tooth": fdi, "Site": sk, "PD": t["sites"][sk]["pd"], "Note": t["sites"][sk]["note"]})
        if note_rows:
            st.dataframe(pd.DataFrame(note_rows), use_container_width=True, hide_index=True)
        else:
            st.info("No site notes recorded yet.")

    # ==================== TAB 3: CSV IMPORT/EXPORT & REPORT ====================
    with tab_data:
        col_a, col_b = st.columns(2)
        with col_a:
            if st.button("✨ Load Sample Chart", use_container_width=True):
                load_sample_data()
                st.rerun()
        with col_b:
            if st.button("🗑️ Reset Entire Chart", use_container_width=True):
                st.session_state.teeth = init_empty_chart()
                st.session_state.patient_label = "New Patient — Baseline"
                st.rerun()

        csv_bytes = export_csv_bytes(
            st.session_state.teeth,
            st.session_state.patient_label,
            st.session_state.exam_date,
            st.session_state.examiner_name,
        )
        st.download_button(
            "⬇️ Download CSV Chart",
            data=csv_bytes,
            file_name=f"perio_chart_{re.sub(r'[^a-z0-9]+', '_', st.session_state.patient_label.lower())}.csv",
            mime="text/csv",
            use_container_width=True,
        )

        report_html = build_printable_html_report(
            st.session_state.teeth,
            st.session_state.patient_label,
            st.session_state.exam_date,
            st.session_state.examiner_name,
        )
        st.download_button(
            "🖨️ Download Printable Report (HTML / Print to PDF)",
            data=report_html.encode("utf-8"),
            file_name="perio_report.html",
            mime="text/html",
            use_container_width=True,
        )

        st.markdown("---")
        st.subheader("Import Previous CSV")
        uploaded = st.file_uploader("Upload CSV to load into chart", type=["csv"], key="import_csv")
        if uploaded is not None:
            parsed, err = parse_csv_upload(uploaded.getvalue())
            if err:
                st.error(err)
            elif parsed and st.button(
                f"Confirm Load ({parsed['tooth_count']} teeth, {parsed['site_rows']} sites, {parsed['notes_count']} notes)",
                type="primary",
                use_container_width=True,
            ):
                st.session_state.teeth = parsed["teeth"]
                if parsed["meta"]["patient"]:
                    st.session_state.patient_label = parsed["meta"]["patient"]
                if parsed["meta"]["date"]:
                    st.session_state.exam_date = parsed["meta"]["date"]
                if parsed["meta"]["examiner"]:
                    st.session_state.examiner_name = parsed["meta"]["examiner"]
                st.success(f"Loaded {uploaded.name}")
                st.rerun()

        st.markdown("---")
        st.subheader("Compare Mode (Baseline CSV)")
        base_file = st.file_uploader("Upload Baseline CSV to view PD deltas", type=["csv"], key="baseline_csv")
        if base_file is not None:
            parsed_base, err = parse_csv_upload(base_file.getvalue())
            if err:
                st.error(err)
            elif parsed_base:
                st.session_state.baseline_teeth = parsed_base["teeth"]
                st.session_state.baseline_name = base_file.name
                st.success(f"Comparing against baseline: {base_file.name}")
        if st.session_state.baseline_teeth and st.button("Clear Baseline Comparison"):
            st.session_state.baseline_teeth = None
            st.session_state.baseline_name = ""
            st.rerun()


if __name__ == "__main__":
    main()