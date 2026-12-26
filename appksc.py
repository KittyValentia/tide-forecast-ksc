import base64
import hashlib
import hmac
import io
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
import numpy as np
import pandas as pd

# รองรับความเข้ากันได้ระหว่าง Pandas 2.x กับ Altair 4.x
if not hasattr(pd.Series, "iteritems"):
    pd.Series.iteritems = pd.Series.items

import altair as alt
import folium
from folium.plugins import Fullscreen
import streamlit as st
import streamlit.components.v1 as components

LOGO_FILE = "logo.png"
MUNICIPALITY_NAME = "เทศบาลเมืองชลบุรี"
SYSTEM_SUBTITLE = "ระบบติดตามและพยากรณ์ระดับน้ำทะเลหนุนล่วงหน้า"
SYSTEM_TAGLINE = "ศูนย์ป้องกันและบรรเทาสาธารณภัย"

page_icon_val = LOGO_FILE if os.path.exists(LOGO_FILE) else "🏝️"
st.set_page_config(
    page_title="ระบบพยากรณ์ระดับน้ำทะเลหนุน (เทศบาลเมืองชลบุรี)",
    page_icon=page_icon_val,
    layout="wide",
)

PUBLISH_FILE = "published_forecast.json"
ROAD_GEOJSON_FILE = "bangplasoi rd.geojson"
TZ_TH = timezone(timedelta(hours=7))

THAI_MONTHS_SHORT = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]


def now_thailand():
    """คืนค่าวัน-เวลาปัจจุบันตามเวลาประเทศไทย (UTC+7)"""
    return datetime.now(TZ_TH).replace(tzinfo=None)


def format_thai_date(iso_date_str):
    """แปลง YYYY-MM-DD เป็นวันที่ภาษาไทย เช่น 2026-12-02 -> 2 ธ.ค. 2569"""
    try:
        dt = datetime.strptime(str(iso_date_str).strip()[:10], "%Y-%m-%d")
        return f"{dt.day} {THAI_MONTHS_SHORT[dt.month]} {dt.year + 543}"
    except Exception:
        return str(iso_date_str)

@st.cache_data(show_spinner=False)
def load_logo_base64(path):
    """อ่านไฟล์โลโก้แล้วแปลงเป็น Base64 เพื่อให้แสดงผลเสถียรทั้งบนเครื่องและ Streamlit Cloud"""
    if not path or not os.path.exists(path):
        return "", ""
    ext = os.path.splitext(path)[1].lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }
    mime = mime_map.get(ext, "image/png")
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    return b64, mime


def render_municipal_header(
    municipality_name=MUNICIPALITY_NAME,
    system_title=SYSTEM_SUBTITLE,
    tagline=SYSTEM_TAGLINE,
    logo_path=LOGO_FILE,
    status_badge="รายงานพยากรณ์ประจำวัน",
):
    """แสดงแถบบาร์ส่วนหัวแบบทางการ (น้ำเงินกรมท่า-ขอบทอง) พร้อมโลโก้และชื่อเทศบาล"""
    logo_b64, logo_mime = load_logo_base64(logo_path)
    if logo_b64:
        logo_html = (
            f'<img src="data:{logo_mime};base64,{logo_b64}" '
            f'class="muni-logo-img" alt="ตราสัญลักษณ์{municipality_name}" />'
        )
    else:
        logo_html = '<span class="muni-logo-fallback">🏛️</span>'

    css_and_html = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Sarabun:wght@400;500;600;700&display=swap');

/* คงแถบ header แบบโปร่งใสเพื่อไม่ให้ทับปุ่มเปิด-ปิด Sidebar สำหรับเจ้าหน้าที่ */
header[data-testid="stHeader"] {{
    background: transparent;
}}
.stAppDeployButton, [data-testid="stDeployButton"], footer {{
    display: none !important;
}}
.block-container {{
    padding-top: 3.1rem !important;
    padding-bottom: 2rem !important;
}}

/* แถบบาร์ส่วนหัวทางการ */
.muni-topbar {{
    font-family: 'Sarabun', 'Noto Sans Thai', sans-serif;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    background: linear-gradient(135deg, #0B2E59 0%, #124E78 65%, #17618F 100%);
    padding: 16px 26px;
    border-radius: 12px;
    border-bottom: 4px solid #D4AF37;
    box-shadow: 0 4px 14px rgba(11, 46, 89, 0.22);
    margin-bottom: 18px;
}}
.muni-left {{
    display: flex;
    align-items: center;
    gap: 16px;
    min-width: 0;
}}
.muni-logo-wrap {{
    width: 66px;
    height: 66px;
    min-width: 66px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.96);
    padding: 0px;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.22);
    border: 2px solid #E5C158;
}}
.muni-logo-img {{
    width: 100%;
    height: 100%;
    object-fit: contain;
    border-radius: 50%;
}}
.muni-logo-fallback {{
    font-size: 30px;
    line-height: 1;
}}
.muni-text {{
    min-width: 0;
}}
.muni-name {{
    color: #FFFFFF;
    font-size: 1.48rem;
    font-weight: 700;
    letter-spacing: 0.2px;
    line-height: 1.25;
    margin: 0;
}}
.muni-title {{
    color: #EBF3FA;
    font-size: 1.02rem;
    font-weight: 500;
    line-height: 1.35;
    margin: 3px 0 0 0;
}}
.muni-tagline {{
    color: #F4DC8B;
    font-size: 0.85rem;
    font-weight: 400;
    margin: 2px 0 0 0;
}}
.muni-badge {{
    flex-shrink: 0;
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.28);
    color: #FFFFFF;
    font-size: 0.82rem;
    font-weight: 500;
    padding: 6px 14px;
    border-radius: 999px;
    white-space: nowrap;
}}

/* รองรับหน้าจอมือถือ */
@media (max-width: 768px) {{
    .muni-topbar {{
        flex-direction: column;
        align-items: flex-start;
        padding: 14px 16px;
        gap: 10px;
    }}
    .muni-logo-wrap {{
        width: 54px;
        height: 54px;
        min-width: 54px;
    }}
    .muni-name {{
        font-size: 1.18rem;
    }}
    .muni-title {{
        font-size: 0.92rem;
    }}
    .muni-badge {{
        font-size: 0.78rem;
        padding: 4px 12px;
    }}
}}
</style>
<div class="muni-topbar">
<div class="muni-left">
<div class="muni-logo-wrap">{logo_html}</div>
<div class="muni-text">
<div class="muni-name">{municipality_name}</div>
<div class="muni-title">{system_title}</div>
<div class="muni-tagline">{tagline}</div>
</div>
</div>
<div class="muni-badge">{status_badge}</div>
</div>
"""
    # ลบช่องว่างนำหน้าทุกบรรทัด เพื่อไม่ให้ Markdown มอง HTML เป็น Code Block
    clean_html = "\n".join(line.strip() for line in css_and_html.splitlines() if line.strip())
    st.markdown(clean_html, unsafe_allow_html=True)

# ==============================================================================
# 1. ระบบจัดการสิทธิ์ผู้ใช้ & บันทึก/ดึงผลพยากรณ์กลาง
# ==============================================================================
def get_secret_safe(key, default=""):
    try:
        val = st.secrets.get(key, default)
        if val is not None and str(val).strip() != "":
            return str(val)
    except Exception:
        pass
    return os.environ.get(key, default)


def load_all_published_forecasts():
    if os.path.exists(PUBLISH_FILE):
        try:
            with open(PUBLISH_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def make_json_safe(obj):
    """แปลงข้อมูลจาก Pandas / NumPy / Datetime ให้เป็นชนิดพื้นฐานที่ json.dumps รองรับ 100%"""
    if obj is None or obj is pd.NA or obj is pd.NaT:
        return None
    if isinstance(obj, dict):
        return {str(k): make_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, np.ndarray, pd.Series)):
        return [make_json_safe(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, datetime, date)):
        return None if pd.isna(obj) else obj.isoformat()
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float):
        return None if (np.isnan(obj) or np.isinf(obj)) else obj
    if isinstance(obj, (str, int, bool)):
        return obj
    return str(obj)


def compute_payload_signature(payload_dict):
    """สร้างลายนิ้วมือข้อมูลสำคัญ เพื่อตรวจสอบว่าผลพยากรณ์มีการเปลี่ยนแปลงจริงหรือไม่"""
    key_fields = make_json_safe({
        "date_label": payload_dict.get("date_label"),
        "peak_time": payload_dict.get("time_peak_display"),
        "m1_val": payload_dict.get("m1_val"),
        "m1_sub": payload_dict.get("m1_sub"),
        "m2_val": payload_dict.get("m2_val"),
        "alert_type": payload_dict.get("alert_type"),
    })
    raw = json.dumps(key_fields, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def save_published_forecast(payload_dict, force_github=True):
    """บันทึกผลพยากรณ์ล่าสุดของเกาะสีชังลงไฟล์กลาง และซิงก์ขึ้น GitHub อัตโนมัติ"""
    station_key = "kosichang"
    all_data = load_all_published_forecasts()
    existing_station = all_data.get(station_key, {})
    safe_payload = make_json_safe(payload_dict)
    new_sig = compute_payload_signature(safe_payload)
    old_sig = existing_station.get("_sig", "")

    payload_to_save = dict(safe_payload)
    payload_to_save["_sig"] = new_sig
    all_data[station_key] = payload_to_save
    json_str = json.dumps(all_data, ensure_ascii=False, indent=2, default=str)

    with open(PUBLISH_FILE, "w", encoding="utf-8") as f:
        f.write(json_str)

    if not force_github and new_sig == old_sig:
        return True, "ข้อมูลพยากรณ์ล่าสุดเป็นปัจจุบันอยู่แล้ว"

    gh_token = get_secret_safe("GITHUB_TOKEN", "").strip()
    gh_repo = get_secret_safe("GITHUB_REPO", "").strip()
    gh_repo = re.sub(r"^https?://github\.com/", "", gh_repo).removesuffix(".git").strip("/")
    gh_branch = get_secret_safe("GITHUB_BRANCH", "main").strip()

    if gh_token and gh_repo:
        api_url = f"https://api.github.com/repos/{gh_repo}/contents/{PUBLISH_FILE}"
        headers = {
            "Authorization": f"Bearer {gh_token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "Streamlit-Tide-Dashboard",
        }
        sha = None
        try:
            req_get = urllib.request.Request(f"{api_url}?ref={gh_branch}", headers=headers)
            with urllib.request.urlopen(req_get, timeout=10) as resp:
                existing = json.loads(resp.read().decode("utf-8"))
                sha = existing.get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่ดึงสถานะ GitHub ไม่สำเร็จ (HTTP {e.code})"
        except Exception as e:
            return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่เชื่อมต่อ GitHub ไม่ได้: {e}"

        body = {
            "message": "Publish latest forecast for kosichang",
            "content": base64.b64encode(json_str.encode("utf-8")).decode("ascii"),
            "branch": gh_branch,
        }
        if sha:
            body["sha"] = sha

        try:
            req_put = urllib.request.Request(
                api_url,
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="PUT",
            )
            with urllib.request.urlopen(req_put, timeout=10) as resp:
                if resp.status in (200, 201):
                    return True, "✅ คำนวณและเผยแพร่ผลพยากรณ์เรียบร้อยแล้ว"
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="ignore")
            return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่ซิงก์ GitHub ไม่สำเร็จ: HTTP {e.code} -> {detail}"
        except Exception as e:
            return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่ซิงก์ GitHub ไม่สำเร็จ: {e}"

    return True, "✅ คำนวณและเผยแพร่ผลพยากรณ์เรียบร้อยแล้ว"


# ==============================================================================
# 2. สมการฮาร์มอนิก & อัลกอริทึมเฉพาะสถานีเกาะสีชัง
# ==============================================================================
def harmonic_peak_locked(t, H0, A, T_half=540.0):
    return H0 + A * np.cos(np.pi * (t - 300.0) / T_half)


def harmonic_anchored(t, t_anchor, h_anchor, A_base, T_half=540.0):
    """
    สมการเส้นโค้งฮาร์มอนิกแบบตรึงจุดตรวจวัดล่าสุด (Anchored Harmonic Curve)
    - ชดเชยช่วงที่เว้นว่างหรือข้อมูลมาช้าอัตโนมัติ และพยากรณ์ต่อเนื่องสู่จุดสูงสุดที่นาทีที่ 300
    """
    return h_anchor + A_base * (
        np.cos(np.pi * (t - 300.0) / T_half) - np.cos(np.pi * (t_anchor - 300.0) / T_half)
    )


# ==============================================================================
# 3. ฟังก์ชันจัดการวัน-เวลา และตัวแปลงข้อมูลตารางกรอกค่า / ไฟล์ CSV-Excel
# ==============================================================================
def normalize_date_str_flexible(val):
    """แปลงวันที่จาก tide_table.csv (รองรับทั้ง YYYY-MM-DD, DD/MM/YYYY และ พ.ศ.) เป็น YYYY-MM-DD"""
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return ""
    m_iso = re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})", s)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if y > 2400:
            y -= 543
        try:
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            pass
    m_dmy = re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", s)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y > 2400:
            y -= 543
        try:
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            pass
    dt_p = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.notna(dt_p):
        y = dt_p.year - 543 if dt_p.year > 2400 else dt_p.year
        return f"{y:04d}-{dt_p.month:02d}-{dt_p.day:02d}"
    return s


def load_tide_table(filepath="tide_table.csv"):
    """โหลดตารางเวลาน้ำขึ้นสูงสุดประจำวัน พร้อมคอลัมน์ A_day, T_half_min, H0_day (ถ้ามี)"""
    if not os.path.exists(filepath):
        return pd.DataFrame(
            {
                "date": ["2026-11-26", "2026-11-27", "2026-12-01", "2026-12-02"],
                "date_norm": ["2026-11-26", "2026-11-27", "2026-12-01", "2026-12-02"],
                "peak_time": ["07:30", "08:30", "11:10", "11:34"],
                "peak_time_clean": ["07:30", "08:30", "11:10", "11:34"],
                "A_day_num": [np.nan, np.nan, np.nan, np.nan],
                "T_half_num": [np.nan, np.nan, np.nan, np.nan],
                "H0_day_num": [np.nan, np.nan, np.nan, np.nan],
            }
        )
    for enc in ["utf-8-sig", "utf-8", "cp874", "tis-620"]:
        try:
            df_t = pd.read_csv(filepath, encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        df_t = pd.read_csv(filepath, encoding="utf-8", encoding_errors="replace")

    df_t.columns = df_t.columns.astype(str).str.strip()
    if "peak_time" not in df_t.columns:
        return None
    if "date" in df_t.columns:
        df_t["date_norm"] = df_t["date"].apply(normalize_date_str_flexible)
    else:
        df_t["date_norm"] = ""
    df_t["peak_time_clean"] = df_t["peak_time"].astype(str).str.strip()

    # ดึงคอลัมน์พารามิเตอร์รายวัน (รองรับทั้งชื่อ T_half_min และ T_half)
    col_map_low = {c.lower(): c for c in df_t.columns}
    a_col = col_map_low.get("a_day")
    th_col = col_map_low.get("t_half_min") or col_map_low.get("t_half")
    h0_col = col_map_low.get("h0_day")

    df_t["A_day_num"] = pd.to_numeric(df_t[a_col], errors="coerce") if a_col else np.nan
    df_t["T_half_num"] = pd.to_numeric(df_t[th_col], errors="coerce") if th_col else np.nan
    df_t["H0_day_num"] = pd.to_numeric(df_t[h0_col], errors="coerce") if h0_col else np.nan
    return df_t


def parse_time_dt(time_str):
    t_clean = str(time_str).strip().replace("น.", "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(t_clean, fmt), fmt
        except ValueError:
            continue
    return None, "%H:%M"


def format_thai_time(time_str):
    t_clean = str(time_str).strip()
    return t_clean if t_clean.endswith("น.") else f"{t_clean} น."


def get_daily_tide_params(
    df_tide_table,
    target_date_str,
    fallback_H0=2.00,
    fallback_A=0.80,
    fallback_T_half=540.0,
    use_daily=True,
):
    """ดึง peak_time และค่า H0 / A / T_half รายวันจาก tide_table.csv (Fallback เป็นค่า Sidebar หากไม่มี)"""
    result = {
        "peak_time": "11:10",
        "found_in_table": False,
        "H0_eff": float(fallback_H0),
        "A_eff": float(fallback_A),
        "T_half_eff": float(fallback_T_half),
        "has_daily_H0": False,
        "has_daily_A": False,
        "has_daily_T_half": False,
        "source_summary": "ค่าตั้งต้นจาก Sidebar (ไม่พบวันที่ใน tide_table.csv)",
    }
    if df_tide_table is None or df_tide_table.empty:
        return result

    day_rows = df_tide_table[df_tide_table["date_norm"] == target_date_str]
    if day_rows.empty:
        return result

    row = day_rows.iloc[0]
    raw_pt = row["peak_time_clean"]
    pt_dt, _ = parse_time_dt(raw_pt)
    result["peak_time"] = pt_dt.strftime("%H:%M") if pt_dt is not None else (str(raw_pt).strip()[:5] or "11:10")
    result["found_in_table"] = True

    if use_daily:
        a_val = row.get("A_day_num", np.nan)
        th_val = row.get("T_half_num", np.nan)
        h0_val = row.get("H0_day_num", np.nan)
        if pd.notna(h0_val):
            result["H0_eff"] = float(h0_val)
            result["has_daily_H0"] = True
        if pd.notna(a_val) and float(a_val) > 0:
            result["A_eff"] = float(a_val)
            result["has_daily_A"] = True
        if pd.notna(th_val) and float(th_val) > 60:
            result["T_half_eff"] = float(th_val)
            result["has_daily_T_half"] = True

    if result["has_daily_A"] and result["has_daily_T_half"] and result["has_daily_H0"]:
        result["source_summary"] = "ดึงค่า H₀ / A / T/2 รายวันอัตโนมัติจาก tide_table.csv"
    elif result["has_daily_A"] or result["has_daily_T_half"] or result["has_daily_H0"]:
        result["source_summary"] = "ใช้ค่ารายวันบางส่วนจาก tide_table.csv (ส่วนที่ว่างใช้ค่า Sidebar)"
    elif not use_daily:
        result["source_summary"] = "ปิดโหมดดึงค่ารายวัน (ใช้ค่าที่กำหนดใน Sidebar)"
    else:
        result["source_summary"] = "ไม่พบค่ารายวันใน tide_table.csv (ใช้ค่าสำรองจาก Sidebar)"
    return result


def get_daily_peak_time(df_tide_table, target_date_str):
    """Wrapper คงความเข้ากันได้เดิม คืนค่า (peak_time_hhmm, found_in_table)"""
    p = get_daily_tide_params(df_tide_table, target_date_str, use_daily=False)
    return p["peak_time"], p["found_in_table"]


def build_5min_entry_schedule(target_date_str, peak_time_hhmm, prefill_actual_map=None):
    """
    สร้างตาราง 37 แถว (ทุก 5 นาที: นาทีที่ 0 ถึง 180)
    หากส่ง prefill_actual_map มา จะเติมค่าระดับน้ำที่เคยเผยแพร่แล้วลงตารางให้อัตโนมัติ
    """
    t_peak_full = datetime.strptime(f"{target_date_str} {peak_time_hhmm}", "%Y-%m-%d %H:%M")
    t_start_full = t_peak_full - timedelta(minutes=300)
    t_forecast_start = t_start_full + timedelta(minutes=180)

    row_dts = [t_start_full + timedelta(minutes=m) for m in range(0, 185, 5)]
    wl_prefill = []
    for m in range(0, 185, 5):
        val = None
        if isinstance(prefill_actual_map, dict):
            if m in prefill_actual_map:
                val = float(prefill_actual_map[m])
            elif str(m) in prefill_actual_map:
                val = float(prefill_actual_map[str(m)])
        wl_prefill.append(val)

    df_template = pd.DataFrame(
        {
            "วันที่": [dt.strftime("%Y-%m-%d") for dt in row_dts],
            "เวลา": [dt.strftime("%H:%M น.") for dt in row_dts],
            "ระดับน้ำ (ม. MSL)": wl_prefill,
        }
    )
    return df_template, row_dts, t_start_full, t_forecast_start, t_peak_full

def extract_date_from_text(text):
    if not text or str(text).strip().lower() == "nan":
        return None
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", str(text))
    if m_iso:
        return m_iso.group(1)
    m_dmy = re.search(r"(\d{1,2})[\s_-]+([A-Za-z]{3,9})[\s_-]+(\d{4})", str(text))
    if m_dmy:
        day, mon_str, year = m_dmy.groups()
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(f"{int(day)} {mon_str.title()} {year}", fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass
    return None


THAI_MONTH_MAP = {
    "ม.ค.": 1, "มกราคม": 1,
    "ก.พ.": 2, "กุมภาพันธ์": 2,
    "มี.ค.": 3, "มีนาคม": 3,
    "เม.ย.": 4, "เมษายน": 4,
    "พ.ค.": 5, "พฤษภาคม": 5,
    "มิ.ย.": 6, "มิถุนายน": 6,
    "ก.ค.": 7, "กรกฎาคม": 7,
    "ส.ค.": 8, "สิงหาคม": 8,
    "ก.ย.": 9, "กันยายน": 9,
    "ต.ค.": 10, "ตุลาคม": 10,
    "พ.ย.": 11, "พฤศจิกายน": 11,
    "ธ.ค.": 12, "ธันวาคม": 12,
}


def parse_thai_or_iso_datetime(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, (datetime, pd.Timestamp)):
        ts = pd.Timestamp(val)
        if ts.tzinfo is not None:
            ts = ts.tz_convert(TZ_TH)
        return ts.to_pydatetime().replace(tzinfo=None)
    if isinstance(val, (int, float)) and 30000 < float(val) < 80000:
        try:
            return (datetime(1899, 12, 30) + timedelta(days=float(val))).replace(microsecond=0)
        except Exception:
            pass

    raw_str = str(val).strip()
    if not raw_str or raw_str.lower() == "nan":
        return None

    if re.search(r"(Z|[+\-]\d{2}:?\d{2})$", raw_str) and re.match(r"^\d{4}-\d{2}-\d{2}", raw_str):
        try:
            ts_iso = pd.to_datetime(raw_str, utc=True)
            if pd.notna(ts_iso):
                return ts_iso.tz_convert(TZ_TH).to_pydatetime().replace(tzinfo=None)
        except Exception:
            pass

    s = raw_str.replace(",", " ").replace("T", " ")
    s = re.sub(r"\s+", " ", s).strip()

    m_th = re.match(r"^(\d{1,2})\s+([^\s\d]+)\s+(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m_th:
        day, mon_th, year, hour, minute, sec = m_th.groups()
        mon_num = THAI_MONTH_MAP.get(mon_th.strip())
        if mon_num is not None:
            year_int = int(year)
            if year_int > 2400:
                year_int -= 543
            sec_int = int(sec) if sec is not None else 0
            try:
                return datetime(year_int, mon_num, int(day), int(hour), int(minute), sec_int)
            except ValueError:
                pass

    m = re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        day, month, year, hour, minute, sec = m.groups()
        year_int = int(year)
        if year_int > 2400:
            year_int -= 543
        sec_int = int(sec) if sec is not None else 0
        try:
            return datetime(year_int, int(month), int(day), int(hour), int(minute), sec_int)
        except ValueError:
            pass

    m_iso = re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m_iso:
        year, month, day, hour, minute, sec = m_iso.groups()
        year_int = int(year)
        if year_int > 2400:
            year_int -= 543
        sec_int = int(sec) if sec is not None else 0
        try:
            return datetime(year_int, int(month), int(day), int(hour), int(minute), sec_int)
        except ValueError:
            pass

    try:
        dt_fallback = pd.to_datetime(s, dayfirst=True, errors="coerce")
        if pd.notna(dt_fallback):
            dt_py = dt_fallback.to_pydatetime().replace(tzinfo=None)
            if dt_py.year > 2400:
                dt_py = dt_py.replace(year=dt_py.year - 543)
            return dt_py
    except Exception:
        pass
    return None


def compute_minutes_anchored_to_peak(series, peak_time_raw):
    peak_dt, _ = parse_time_dt(peak_time_raw)
    if peak_dt is None:
        return None
    start_dt = peak_dt - timedelta(minutes=300)
    start_min_of_day = start_dt.hour * 60 + start_dt.minute

    minute_indices = []
    for val in series:
        dt_parsed, _ = parse_time_dt(val)
        if dt_parsed is None:
            minute_indices.append(np.nan)
            continue
        cur_min_of_day = dt_parsed.hour * 60 + dt_parsed.minute
        diff = cur_min_of_day - start_min_of_day
        if diff < -360:
            diff += 1440
        elif diff > 1080:
            diff -= 1440
        minute_indices.append(int(round(diff)))
    s_out = pd.Series(minute_indices, index=series.index)
    return s_out if s_out.notna().sum() >= 1 else None


def normalize_header_if_needed(df):
    cols_joined = " ".join(str(c) for c in df.columns)
    if any(k in cols_joined for k in ("ระดับน้ำจริง", "Actual", "ระดับน้ำตรวจวัด", "วัน-เวลา", "timestamp", "Water", "water_level")):
        return df
    for r_idx in range(min(10, len(df))):
        row_vals = [str(v).strip() for v in df.iloc[r_idx].tolist()]
        row_joined = " ".join(row_vals)
        if any(k in row_joined for k in ("ระดับน้ำจริง", "Actual", "ระดับน้ำตรวจวัด", "วัน-เวลา", "timestamp", "Water", "water_level")):
            new_cols = [v if v and v.lower() != "nan" else f"Unnamed: {i}" for i, v in enumerate(row_vals)]
            df_new = df.iloc[r_idx + 1 :].copy().reset_index(drop=True)
            df_new.columns = new_cols
            return df_new
    return df


def find_matching_column(columns, exact_name, keywords):
    clean_map = {str(c).strip(): c for c in columns}
    if exact_name in clean_map:
        return clean_map[exact_name]
    for col in columns:
        c_low = str(col).strip().lower()
        if any(kw.lower() in c_low for kw in keywords):
            return col
    return None


def read_dataframe_from_bytes(raw_bytes, file_name):
    fn_lower = file_name.lower()
    if fn_lower.endswith(".csv"):
        for enc in ["utf-8-sig", "utf-8", "cp874", "tis-620"]:
            try:
                df_loaded = pd.read_csv(io.BytesIO(raw_bytes), encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            df_loaded = pd.read_csv(io.BytesIO(raw_bytes), encoding="utf-8", encoding_errors="replace")
    else:
        xls = pd.ExcelFile(io.BytesIO(raw_bytes))
        sheet_name = "Real-Time Data" if "Real-Time Data" in xls.sheet_names else xls.sheet_names[0]
        df_loaded = pd.read_excel(xls, sheet_name=sheet_name)
    return normalize_header_if_needed(df_loaded)


def load_uploaded_file(uploaded_file):
    return read_dataframe_from_bytes(uploaded_file.getvalue(), uploaded_file.name)


def extract_sensor_timeseries_df(raw_df, default_unit="m"):
    """
    แยกคอลัมน์วัน-เวลา และระดับน้ำ (หน่วยเมตร MSL) จากตารางกรอกข้อมูลหรือไฟล์ CSV/Excel
    """
    if raw_df is None or raw_df.empty:
        return None
    df_clean = raw_df.dropna(how="all").copy()

    if "dt" in df_clean.columns and "wl_m" in df_clean.columns:
        df_clean["dt"] = pd.to_datetime(df_clean["dt"], errors="coerce")
        df_clean["wl_m"] = pd.to_numeric(df_clean["wl_m"], errors="coerce")
        df_valid = df_clean[df_clean["dt"].notna() & df_clean["wl_m"].notna()].sort_values("dt").reset_index(drop=True)
        return df_valid if not df_valid.empty else None

    dt_col = find_matching_column(
        df_clean.columns,
        "วัน-เวลา",
        ["วัน-เวลา", "timestamp", "datetime", "date_time", "วันที่และเวลา", "label", "recorded_at", "created_at", "updated_at"],
    )

    wl_col = None
    priority_wl_keys = ["ระดับน้ำ (ม. msl)", "ระดับน้ำ (ม.)", "water_level", "ระดับน้ำตรวจวัด", "ระดับน้ำจริง", "ระดับน้ำ", "water", "actual", "wl"]
    exclude_wl_keys = ["measure_level", "ref_level", "reference"]
    clean_cols = {str(c).strip().lower(): c for c in df_clean.columns}
    for key in priority_wl_keys:
        if key in clean_cols:
            wl_col = clean_cols[key]
            break
    if wl_col is None:
        for col in df_clean.columns:
            c_low = str(col).strip().lower()
            if any(ex in c_low for ex in exclude_wl_keys):
                continue
            if any(kw in c_low for kw in ["ระดับน้ำ", "water_level", "water", "actual", "wl", "level"]):
                wl_col = col
                break

    if dt_col is not None:
        df_clean["dt"] = df_clean[dt_col].apply(parse_thai_or_iso_datetime)
    else:
        d_only = find_matching_column(df_clean.columns, "วันที่", ["วันที่", "date"])
        t_only = find_matching_column(df_clean.columns, "เวลา", ["เวลา", "time"])
        if d_only is not None and t_only is not None:
            combined = (
                df_clean[d_only].astype(str).str.strip()
                + " "
                + df_clean[t_only].astype(str).str.replace("น.", "", regex=False).str.strip()
            )
            df_clean["dt"] = combined.apply(parse_thai_or_iso_datetime)
        else:
            return None

    if wl_col is None:
        return None

    df_clean = df_clean[df_clean["dt"].notna()].sort_values("dt").reset_index(drop=True)
    if df_clean.empty:
        return None

    wl_num = pd.to_numeric(df_clean[wl_col], errors="coerce")
    wl_header_low = str(wl_col).lower()

    if default_unit == "m" or "(m)" in wl_header_low or "(ม.)" in wl_header_low or "msl" in wl_header_low:
        df_clean["wl_m"] = wl_num
    elif default_unit == "cm" or "(cm)" in wl_header_low or "ซม" in wl_header_low or "_cm" in wl_header_low:
        df_clean["wl_m"] = wl_num / 100.0
    else:
        med_val = wl_num.dropna().median() if wl_num.notna().any() else 0.0
        df_clean["wl_m"] = wl_num / 100.0 if med_val > 15.0 else wl_num

    df_valid = df_clean[df_clean["wl_m"].notna()].reset_index(drop=True)
    return df_valid if not df_valid.empty else None

def filter_spikes_timeseries(df_ts, jump_thresh=0.50, min_valid=-1.0, max_valid=8.0, window_min=35):
    """
    ตัวกรองค่ากระโดดผิดปกติ (Spike Filter) สำหรับโหมดอัปโหลดไฟล์ CSV/Excel เท่านั้น
    ไม่จำกัดเพดานต่ำ (เช่น 4.80 ม.) เพื่อไม่ให้ตัดยอดพายุหนุนจริง
    คืนค่า (df_clean, df_removed_spikes)
    """
    if df_ts is None or df_ts.empty:
        return df_ts, pd.DataFrame(columns=["dt", "wl_m", "reason"])

    df = df_ts.copy().sort_values("dt").reset_index(drop=True)
    wl_work = pd.to_numeric(df["wl_m"], errors="coerce").astype(float)
    is_spike = pd.Series(False, index=df.index)
    reason = pd.Series("", index=df.index)

    bad_range = wl_work.notna() & ((wl_work < min_valid) | (wl_work > max_valid))
    is_spike[bad_range] = True
    reason[bad_range] = f"อยู่นอกช่วงเซ็นเซอร์ ({min_valid:.1f} ถึง {max_valid:.1f} ม.)"
    wl_work[bad_range] = np.nan

    ts_min = (df["dt"] - df["dt"].iloc[0]).dt.total_seconds().values / 60.0

    thresholds = [float(jump_thresh), float(jump_thresh) * 0.70, float(jump_thresh) * 0.55]
    for p_idx, thresh in enumerate(thresholds, start=1):
        vals = wl_work.values.copy()
        new_flags = np.zeros(len(vals), dtype=bool)
        for i in range(len(vals)):
            if np.isnan(vals[i]):
                continue
            mask = (np.abs(ts_min - ts_min[i]) <= window_min) & (np.arange(len(vals)) != i) & (~np.isnan(vals))
            if mask.sum() >= 2:
                med = float(np.median(vals[mask]))
                if abs(vals[i] - med) > thresh:
                    new_flags[i] = True
            elif mask.sum() == 1:
                nb_idx = int(np.where(mask)[0][0])
                dt_m = max(1.0, abs(ts_min[i] - ts_min[nb_idx]))
                if abs(vals[i] - vals[nb_idx]) > max(thresh, 0.08 * dt_m):
                    new_flags[i] = True
        if new_flags.any():
            is_spike[new_flags] = True
            reason[new_flags] = f"ค่ากระโดดผิดปกติจากแนวโน้มรอบข้าง (รอบ {p_idx})"
            wl_work[new_flags] = np.nan
        else:
            break

    vals = wl_work.values.copy()
    valid_idx = np.where(~np.isnan(vals))[0]
    new_flags = np.zeros(len(vals), dtype=bool)
    for k in range(1, len(valid_idx) - 1):
        i_prev, i_cur, i_next = valid_idx[k - 1], valid_idx[k], valid_idx[k + 1]
        span = ts_min[i_next] - ts_min[i_prev]
        if 0 < span <= 60:
            frac = (ts_min[i_cur] - ts_min[i_prev]) / span
            interp_v = vals[i_prev] + frac * (vals[i_next] - vals[i_prev])
            if abs(vals[i_cur] - interp_v) > float(jump_thresh) * 0.50:
                new_flags[i_cur] = True
    if new_flags.any():
        is_spike[new_flags] = True
        reason[new_flags] = "ค่าโดดเดี่ยวผิดแนวโน้มเส้นโค้ง"
        wl_work[new_flags] = np.nan

    df_removed = df.loc[is_spike, ["dt", "wl_m"]].copy()
    df_removed["reason"] = reason[is_spike].values
    df_removed = df_removed.reset_index(drop=True)

    df_clean = df.loc[~is_spike].copy().reset_index(drop=True)
    df_clean = df_clean[df_clean["wl_m"].notna()].reset_index(drop=True)
    return df_clean, df_removed

# ==============================================================================
# 4. ฟังก์ชันคำนวณผลพยากรณ์สถานีเกาะสีชัง (จากค่ากรอกทุก 5 นาที หรือไฟล์ CSV)
# ==============================================================================
def build_kosichang_forecast_payload(
    raw_df,
    df_tide_table,
    selected_date=None,
    H0_base=2.00,
    A_base=0.80,
    T_half=540.0,
    datum_offset=0.46,
    use_daily_params=True,
    peak_time_override=None,
    apply_spike_filter=False,
    spike_thresh=0.50,
    warn_level=4.15,
    crit_level=4.35,
    entry_source="manual",
    source_desc="บันทึกค่าระดับน้ำทุก 5 นาทีโดยเจ้าหน้าที่",
):
    now_th = now_thailand()
    today_str = now_th.strftime("%Y-%m-%d")

    df_clean = None
    removed_spikes_count = 0
    if raw_df is not None and not raw_df.empty:
        df_clean = extract_sensor_timeseries_df(raw_df, default_unit="m")

        if df_clean is None:
            actual_col = find_matching_column(raw_df.columns, "ระดับน้ำจริง (Actual, m MSL)", ["ระดับน้ำจริง", "actual"])
            time_col = find_matching_column(raw_df.columns, "เวลา (Time)", ["เวลา", "time"])
            date_col = find_matching_column(raw_df.columns, "วันที่ (Date)", ["วันที่", "date"])
            if actual_col is not None and time_col is not None:
                d_str = (
                    (extract_date_from_text(str(raw_df[date_col].dropna().iloc[0])) or selected_date or today_str)
                    if date_col and raw_df[date_col].notna().any()
                    else (selected_date or today_str)
                )
                pt_hhmm_tmp, _ = get_daily_peak_time(df_tide_table, d_str)
                t_pk = datetime.strptime(f"{d_str} {pt_hhmm_tmp}", "%Y-%m-%d %H:%M")
                t_st = t_pk - timedelta(minutes=300)
                min_idx_s = compute_minutes_anchored_to_peak(raw_df[time_col], pt_hhmm_tmp)
                if min_idx_s is not None:
                    tmp_df = pd.DataFrame(
                        {
                            "min_idx": min_idx_s,
                            "wl_m": pd.to_numeric(raw_df[actual_col], errors="coerce"),
                        }
                    ).dropna(subset=["min_idx", "wl_m"])
                    tmp_df["dt"] = tmp_df["min_idx"].apply(lambda m: t_st + timedelta(minutes=float(m)))
                    df_clean = tmp_df.sort_values("dt").reset_index(drop=True)

        if apply_spike_filter and df_clean is not None and not df_clean.empty:
            df_clean, df_sp_removed = filter_spikes_timeseries(df_clean, jump_thresh=spike_thresh)
            removed_spikes_count = int(len(df_sp_removed))

    avail_dates = (
        sorted(df_clean["dt"].dt.strftime("%Y-%m-%d").unique().tolist())
        if df_clean is not None and not df_clean.empty
        else []
    )
    if selected_date is None:
        selected_date = avail_dates[-1] if avail_dates else today_str

    daily_p = get_daily_tide_params(
        df_tide_table,
        selected_date,
        fallback_H0=H0_base,
        fallback_A=A_base,
        fallback_T_half=T_half,
        use_daily=use_daily_params,
    )
    found_in_tide_tbl = daily_p["found_in_table"]
    is_off_season = not found_in_tide_tbl
    peak_time_hhmm = (
        str(peak_time_override).strip()[:5]
        if (is_off_season and peak_time_override)
        else daily_p["peak_time"]
    )
    H0_eff = float(daily_p["H0_eff"])
    A_eff = float(daily_p["A_eff"])
    T_half_eff = float(daily_p["T_half_eff"])
    datum_off = float(datum_offset)

    t_peak_full = datetime.strptime(f"{selected_date} {peak_time_hhmm}", "%Y-%m-%d %H:%M")
    t_start_full = t_peak_full - timedelta(minutes=300)
    cycle_window_str = f"{t_start_full.strftime('%H:%M')} - {t_peak_full.strftime('%H:%M')} น."

    full_times_301 = [(t_start_full + timedelta(minutes=m)).strftime("%H:%M") for m in range(301)]
    dates_301 = [(t_start_full + timedelta(minutes=m)).strftime("%Y-%m-%d") for m in range(301)]

    t_all = np.arange(0, 301, 1, dtype=float)
    # เส้นฐานดาราศาสตร์ปรับ Datum แล้ว เพื่อให้การ์ด 3 และกราฟสะท้อนระดับน้ำจริงของสถานี
    h_astro = np.round(harmonic_peak_locked(t_all, H0=H0_eff, A=A_eff, T_half=T_half_eff) + datum_off, 2)
    astro_peak = float(np.round(H0_eff + A_eff + datum_off, 2))
    time_peak_display = format_thai_time(peak_time_hhmm)
    thai_date_display = format_thai_date(selected_date)

    if df_clean is not None and not df_clean.empty:
        win_df = df_clean[(df_clean["dt"] >= t_start_full) & (df_clean["dt"] <= t_peak_full)].copy()
        win_df["min_idx"] = ((win_df["dt"] - t_start_full).dt.total_seconds() / 60.0).round().astype(int)
        win_df = win_df[(win_df["min_idx"] >= 0) & (win_df["min_idx"] <= 300)].drop_duplicates(
            subset=["min_idx"], keep="last"
        ).sort_values("min_idx")
        win_cut = win_df[win_df["min_idx"] <= 180].copy()
        if win_cut.empty and not win_df.empty:
            win_cut = win_df[win_df["min_idx"] <= 295].copy()
    else:
        win_cut = pd.DataFrame(columns=["min_idx", "wl_m"])

    has_live_data = len(win_cut) > 0 and win_cut["wl_m"].notna().any()

    if has_live_data:
        t_obs = win_cut["min_idx"].values.astype(float)
        h_obs = win_cut["wl_m"].values.astype(float)
        t_last = float(t_obs[-1])
        h_last = float(h_obs[-1])

        t_fc = np.arange(int(t_last), 301, 1, dtype=float)
        h_fc = np.round(harmonic_anchored(t_fc, t_last, h_last, A_eff, T_half_eff), 2)
        h_curve_all = np.round(harmonic_anchored(t_all, t_last, h_last, A_eff, T_half_eff), 2)

        predicted_peak = float(h_fc[-1])
        astro_raw_at_anchor = float(harmonic_peak_locked(t_last, H0_eff, A_eff, T_half_eff))
        astro_adj_at_anchor = astro_raw_at_anchor + datum_off
        surge_offset = h_last - astro_adj_at_anchor
        time_last_str = format_thai_time(full_times_301[min(int(t_last), 300)])

        delay_minutes = max(0, 180 - int(t_last))
        delay_gap_start = int(t_last) if delay_minutes > 0 else None
        delay_gap_end = 180 if delay_minutes > 0 else None
        nowcast_180 = float(np.round(harmonic_anchored(180.0, t_last, h_last, A_eff, T_half_eff), 2))
        time_180_str = format_thai_time(full_times_301[180])

        m1_label = "ระดับน้ำตรวจวัดล่าสุด"
        m1_val = f"{h_last:.2f} ม."
        m1_sub = (
            f"เวลา {time_last_str} (เว้นช่วงท้าย {delay_minutes} นาที | ประเมิน {time_180_str}: {nowcast_180:.2f} ม.)"
            if delay_minutes > 0
            else f"วันที่ {thai_date_display} (เวลา {time_last_str})"
        )
        m3_label = "มวลน้ำหนุนส่วนเพิ่มสุทธิ (Net Surge)"
        m3_val = f"{surge_offset:+.2f} ม."
        m3_sub = f"เทียบฐานปรับ Datum {astro_adj_at_anchor:.2f} ม. (Offset {datum_off:+.2f} ม.)"

        actual_map = {int(m): float(v) for m, v in zip(t_obs, h_obs)}
        forecast_map = {int(m): float(v) for m, v in zip(t_fc, h_fc)}
        spike_note = f" | กรอง Spike {removed_spikes_count} จุด" if removed_spikes_count > 0 else ""
        data_status_note = f"{source_desc} (วันที่ {thai_date_display} | จำนวน {len(t_obs)} จุด{spike_note})"
    else:
        t_fc = t_all
        h_fc = h_astro
        h_curve_all = h_astro
        predicted_peak = astro_peak
        delay_minutes = 0
        delay_gap_start = None
        delay_gap_end = None
        nowcast_180 = None
        time_180_str = format_thai_time(full_times_301[180])
        actual_map = {}
        forecast_map = {int(m): float(h_astro[m]) for m in range(301)}

        m1_label = "สถานะข้อมูลตรวจวัดเกาะสีชัง"
        m1_val = "รอเจ้าหน้าที่บันทึกค่า"
        m1_sub = f"ช่วงเก็บข้อมูล {t_start_full.strftime('%H:%M')} - {full_times_301[180]} น."
        data_status_note = f"พยากรณ์ฐานประจำวัน {thai_date_display} ({source_desc})"

        m3_label = "มวลน้ำหนุนส่วนเพิ่มสุทธิ (Net Surge)"
        m3_val = "+0.00 ม."
        m3_sub = f"เทียบฐานปรับ Datum {astro_peak:.2f} ม. (Offset {datum_off:+.2f} ม.)"

    breach_crit = t_fc[h_fc >= crit_level]
    breach_warn = t_fc[h_fc >= warn_level]
    if len(breach_crit) > 0:
        b_time = format_thai_time(full_times_301[min(int(breach_crit[0]), 300)])
        alert_type = "critical"
        alert_msg = (
            f"🚨 **แจ้งเตือนระดับวิกฤต (ทม.ชลบุรี | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"เริ่มแตะเกณฑ์วิกฤต ({crit_level:.2f} ม.) เวลา **{b_time}**"
        )
    elif len(breach_warn) > 0:
        b_time = format_thai_time(full_times_301[min(int(breach_warn[0]), 300)])
        alert_type = "warning"
        alert_msg = (
            f"⚠️ **แจ้งเตือนระดับเฝ้าระวัง (ทม.ชลบุรี | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"เริ่มแตะเกณฑ์เฝ้าระวัง ({warn_level:.2f} ม.) เวลา **{b_time}**"
        )
    else:
        alert_type = "normal"
        alert_msg = (
            f"✅ **สถานการณ์ปกติ (ทม.ชลบุรี | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"ต่ำกว่าเกณฑ์เฝ้าระวัง"
        )

    return {
        "published_at": f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {data_status_note}",
        "date_label": selected_date,
        "thai_date_label": thai_date_display,
        "has_live_data": has_live_data,
        "is_off_season": is_off_season,
        "peak_time_hhmm": peak_time_hhmm,
        "entry_source": entry_source,
        "H0_eff": H0_eff,
        "A_eff": A_eff,
        "T_half_eff": T_half_eff,
        "datum_offset": datum_off,
        "param_source": daily_p["source_summary"],
        "removed_spikes_count": removed_spikes_count,
        "cycle_window_str": cycle_window_str,
        "avail_dates": avail_dates,
        "decimals": 2,
        "warn_level": float(warn_level),
        "crit_level": float(crit_level),
        "predicted_peak": predicted_peak,
        "time_peak_display": time_peak_display,
        "delay_minutes": delay_minutes,
        "delay_gap_start": delay_gap_start,
        "delay_gap_end": delay_gap_end,
        "nowcast_180": nowcast_180,
        "time_180_str": time_180_str,
        "m1_label": m1_label,
        "m1_val": m1_val,
        "m1_sub": m1_sub,
        "m2_label": "พยากรณ์ระดับน้ำสูงสุด",
        "m2_val": f"{predicted_peak:.2f} ม.",
        "m2_sub": f"วันที่ {thai_date_display} (เวลา {peak_time_hhmm} น.)",
        "m3_label": m3_label,
        "m3_val": m3_val,
        "m3_sub": m3_sub,
        "m4_label": "เกณฑ์วิกฤต (Critical)",
        "m4_val": f"{crit_level:.2f} ม.",
        "m4_sub": f"เฝ้าระวัง {warn_level:.2f} ม.",
        "alert_type": alert_type,
        "alert_msg": alert_msg,
        "chart_title": f"Ko Si Chang Tide Surge Forecast | {full_times_301[0]} → Peak {peak_time_hhmm}",
        "y_title": "ระดับน้ำ (m MSL)",
        "harmonic_vals": h_curve_all.tolist(),
        "actual_map": {str(k): v for k, v in actual_map.items()},
        "forecast_map": {str(k): v for k, v in forecast_map.items()},
        "dates_301": dates_301,
        "times_301": full_times_301,
        "short_times_301": full_times_301,
    }

# ==============================================================================
# 5. ระบบแผนที่จำลองเส้นทางถนนที่ได้รับผลกระทบ (เขียว / เหลือง / แดง)
# ==============================================================================
def load_road_geojson(filepath=ROAD_GEOJSON_FILE):
    """โหลดข้อมูลเส้นถนนและเกณฑ์ overflow_level / critical_level จากไฟล์ GeoJSON"""
    if not os.path.exists(filepath):
        return None
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def evaluate_road_impact(water_level, overflow_level, critical_level=None, default_red_offset=0.15):
    """
    ประเมินสีและสถานะผลกระทบของเส้นถนนตามความสูงระดับน้ำ:
    - สีเขียว: ระดับน้ำ < overflow_level (ปกติ)
    - สีเหลือง: overflow_level <= ระดับน้ำ < critical_level (น้ำเริ่มเอ่อจากท่อระบายน้ำ)
    - สีแดง: ระดับน้ำ >= critical_level (ท่วมขังสูง รถเล็กควรหลีกเลี่ยง)
    """
    if overflow_level is None:
        return "#808080", "⚪ ไม่ระบุเกณฑ์", "ไม่ระบุเกณฑ์", 3, 0.0

    ovf = float(overflow_level)
    crit = float(critical_level) if critical_level is not None else (ovf + default_red_offset)
    est_depth_cm = max(0.0, (float(water_level) - ovf) * 100.0)

    if water_level >= crit - 1e-9:
        return (
            "#E74C3C",
            "🔴 วิกฤต (ท่วมสูง/ควรเลี่ยง)",
            "วิกฤต",
            1,
            est_depth_cm,
        )
    elif water_level >= ovf - 1e-9:
        return (
            "#F1C40F",
            "🟡 เฝ้าระวัง (น้ำเอ่อจากท่อ)",
            "เฝ้าระวัง",
            2,
            est_depth_cm,
        )
    else:
        return (
            "#2ECC71",
            "🟢 ปกติ (สัญจรได้)",
            "ปกติ",
            3,
            0.0,
        )


def render_road_inundation_simulator(predicted_peak, time_peak_display, thai_date_label):
    """แสดงแผนที่จำลองถนนเปลี่ยนสีอัตโนมัติตามระดับน้ำพยากรณ์หรือแถบเลื่อนจำลอง"""
    st.subheader("🗺️ แผนที่จำลองเส้นทางถนนที่ได้รับผลกระทบจากน้ำทะเลหนุน (เขตเทศบาลเมืองชลบุรี)")

    road_geojson = load_road_geojson(ROAD_GEOJSON_FILE)
    if not road_geojson or "features" not in road_geojson:
        st.warning(
            f"⚠️ ไม่พบไฟล์ `{ROAD_GEOJSON_FILE}` ในโฟลเดอร์โปรเจกต์ — กรุณาวางไฟล์ GeoJSON เส้นถนนไว้ในโฟลเดอร์เดียวกับ `appksc.py`"
        )
        return

    col_ctrl1, col_ctrl2 = st.columns([2, 3])
    with col_ctrl1:
        sim_mode = st.radio(
            "เลือกระดับน้ำที่ใช้แสดงผลบนแผนที่:",
            [
                f"📡 ใช้ระดับน้ำพยากรณ์สูงสุด ({predicted_peak:.2f} ม.)",
                "🎚️ จำลองระดับน้ำด้วยตนเอง (Slider)",
            ],
            key="road_sim_mode_radio",
        )

    with col_ctrl2:
        if sim_mode.startswith("🎚️"):
            eval_water_level = st.slider(
                "ปรับระดับความสูงน้ำทะเล (ม. MSL) เพื่อจำลองผลกระทบต่อเส้นถนน:",
                min_value=3.80,
                max_value=5.00,
                value=float(np.clip(predicted_peak, 3.80, 5.00)),
                step=0.01,
                format="%.2f ม.",
                key="road_sim_slider",
            )
            mode_caption = f"โหมดจำลองสถานการณ์ที่ระดับน้ำ **{eval_water_level:.2f} ม.**"
        else:
            eval_water_level = float(predicted_peak)
            mode_caption = (
                f"อ้างอิงยอดน้ำพยากรณ์สูงสุดวันที่ {thai_date_label} เวลา {time_peak_display} (**{eval_water_level:.2f} ม.**)"
            )

    # สร้างแผนที่ Folium ศูนย์กลางบริเวณบางปลาสร้อย / หน้าศาลากลางจังหวัดชลบุรี
    fmap = folium.Map(
        location=[13.3635, 100.9792],
        zoom_start=15,
        zoom_snap=0.25,
        zoom_delta=0.25,
        wheel_px_per_zoom_level=250,
        tiles="OpenStreetMap",
        width="100%",
        height="100%",
    )

    # เพิ่มปุ่ม Fullscreen บนมุมซ้ายบนของแผนที่
    Fullscreen(
        position="topleft",
        title="แสดงเต็มหน้าจอ",
        title_cancel="ออกจากโหมดเต็มหน้าจอ",
        force_separate_button=True,
    ).add_to(fmap)

    road_summary_rows = []
    cnt_red, cnt_yellow, cnt_green = 0, 0, 0

    for feat in road_geojson.get("features", []):
        props = feat.get("properties", {})
        geom = feat.get("geometry", {})
        if geom.get("type") != "LineString":
            continue

        r_name = props.get("road_name", "ไม่ระบุชื่อถนน")
        ovf_lvl = props.get("overflow_level")
        crit_lvl = props.get("critical_level")

        hex_color, status_badge, status_short, sort_rank, depth_cm = evaluate_road_impact(
            eval_water_level, ovf_lvl, crit_lvl
        )

        if status_short == "วิกฤต":
            cnt_red += 1
        elif status_short == "เฝ้าระวัง":
            cnt_yellow += 1
        else:
            cnt_green += 1

        # แปลงพิกัด GeoJSON [lon, lat] เป็น Folium [lat, lon]
        coords_latlon = [(pt[1], pt[0]) for pt in geom.get("coordinates", []) if len(pt) >= 2]
        if len(coords_latlon) >= 2:
            ovf_txt = f"{float(ovf_lvl):.2f} ม." if ovf_lvl is not None else "-"
            crit_txt = f"{float(crit_lvl):.2f} ม." if crit_lvl is not None else "-"
            depth_txt = f"~{depth_cm:.0f} ซม." if depth_cm > 0 else "ไม่มีน้ำท่วมขัง"

            tooltip_html = (
                f"<div style='font-family: sans-serif; font-size: 13px;'>"
                f"<b>{r_name}</b><br>"
                f"สถานะ: <b>{status_badge}</b><br>"
                f"คาดการณ์น้ำบนผิวทาง: {depth_txt}<br>"
                f"เกณฑ์น้ำเอ่อ (เหลือง): {ovf_txt} | เกณฑ์วิกฤต (แดง): {crit_txt}"
                f"</div>"
            )
            folium.PolyLine(
                locations=coords_latlon,
                color=hex_color,
                weight=7 if status_short != "ปกติ" else 5,
                opacity=0.9,
                tooltip=folium.Tooltip(tooltip_html, sticky=True),
            ).add_to(fmap)

        road_summary_rows.append(
            {
                "_rank": sort_rank,
                "ชื่อเส้นทาง / ช่วงถนน": r_name,
                "สถานะการสัญจร": status_badge,
                "เกณฑ์สีเหลือง (ม.)": f"{float(ovf_lvl):.2f}" if ovf_lvl is not None else "-",
                "เกณฑ์สีแดง (ม.)": f"{float(crit_lvl):.2f}" if crit_lvl is not None else "-",
                "ระดับน้ำบนถนน (ซม.)": f"{depth_cm:.0f}" if depth_cm > 0 else "0",
            }
        )

    # แถบสรุปจำนวนเส้นทาง + ปุ่มขยายแผนที่เต็มความกว้าง
    if "road_map_expanded" not in st.session_state:
        st.session_state["road_map_expanded"] = False

    is_expanded = st.session_state["road_map_expanded"]

    col_sum, col_expand = st.columns([3, 1.2])
    with col_sum:
        st.caption(
            f"📍 {mode_caption} | สรุปเส้นทางทั้งหมด {len(road_summary_rows)} ช่วง: "
            f"🔴 วิกฤต **{cnt_red}** เส้นทาง | 🟡 เฝ้าระวัง **{cnt_yellow}** เส้นทาง | 🟢 ปกติ **{cnt_green}** เส้นทาง"
        )
    with col_expand:
        btn_label = "↩️ ย่อแผนที่กลับ" if is_expanded else "⛶ ขยายแผนที่เต็มจอ"
        if st.button(btn_label, key="btn_toggle_road_map", use_container_width=True):
            st.session_state["road_map_expanded"] = not is_expanded
            st.rerun()

    # ใช้ get_root().render() แทน _repr_html_() เพื่อไม่ให้ซ้อน iframe 2 ชั้นและแผนที่เต็มกรอบพอดี
    map_html = fmap.get_root().render()
    legend_md = (
        "🟢 **สีเขียว:** สัญจรได้ตามปกติ &nbsp;|&nbsp; "
        "🟡 **สีเหลือง:** เฝ้าระวัง (น้ำเริ่มเอ่อจากท่อระบายน้ำ) &nbsp;|&nbsp; "
        "🔴 **สีแดง:** วิกฤต (น้ำท่วมสูง)"
    )

    df_roads = (
        pd.DataFrame(road_summary_rows)
        .sort_values(["_rank", "เกณฑ์สีเหลือง (ม.)"])
        .drop(columns=["_rank"])
    )

    def highlight_road_row(row):
        st_val = str(row["สถานะการสัญจร"])
        if "วิกฤต" in st_val:
            return ["background-color: #FADBD8; color: #78281F; font-weight: 500;"] * len(row)
        elif "เฝ้าระวัง" in st_val:
            return ["background-color: #FCF3CF; color: #7D6608; font-weight: 500;"] * len(row)
        return ["background-color: #EAFAF1; color: #145A32;"] * len(row)

    if is_expanded:
        components.html(map_html, height=780, scrolling=False)
        st.markdown(legend_md)
        with st.expander("📋 ดูตารางสรุปเส้นทางเสี่ยง", expanded=False):
            st.dataframe(
                df_roads.style.apply(highlight_road_row, axis=1),
                use_container_width=True,
                hide_index=True,
                height=400,
            )
    else:
        col_map, col_list = st.columns([3, 2])
        with col_map:
            components.html(map_html, height=470, scrolling=False)
            st.markdown(legend_md)
        with col_list:
            st.dataframe(
                df_roads.style.apply(highlight_road_row, axis=1),
                use_container_width=True,
                hide_index=True,
                height=470,
            )


# ==============================================================================
# 6. ฟังก์ชันวาดกราฟ Altair และตารางรายนาทีสถานีเกาะสีชัง
# ==============================================================================
def render_forecast_chart(
    chart_title,
    y_title,
    dates_301,
    times_301,
    short_times_301,
    harmonic_vals,
    actual_map,
    forecast_map,
    warn_level,
    crit_level,
    predicted_peak,
    peak_time_display,
    decimals=2,
    delay_gap_start=None,
    delay_gap_end=None,
):
    t_all = np.arange(0, 301, 1)
    fmt_str = f"{{:.{decimals}f}}"

    actual_label = "ระดับน้ำตรวจวัดจริง (Actual)"
    fc_label = f"เส้นพยากรณ์ระดับน้ำ (Peak {fmt_str.format(predicted_peak)} ม.)"
    base_label = "เส้นฐานโค้งฮาร์มอนิก (Harmonic Base)"
    warn_label = f"เกณฑ์เฝ้าระวัง ({warn_level:.2f} ม.)"
    crit_label = f"เกณฑ์วิกฤต ({crit_level:.2f} ม.)"

    chart_df = pd.DataFrame(
        {
            "minute_idx": t_all,
            "วันที่": [dates_301[m] for m in t_all],
            "เวลา": [format_thai_time(times_301[m]) for m in t_all],
            base_label: harmonic_vals,
            actual_label: [actual_map.get(int(m), np.nan) for m in t_all],
            fc_label: [forecast_map.get(int(m), np.nan) for m in t_all],
        }
    )

    series_cols = [base_label, actual_label, fc_label]
    domain_names = series_cols + [warn_label, crit_label]
    range_colors = ["royalblue", "#1f77b4", "#d62728", "#E6B800", "darkorange"]

    lines_long = chart_df.melt(
        id_vars=["minute_idx", "วันที่", "เวลา"],
        value_vars=series_cols,
        var_name="ชุดข้อมูล",
        value_name="ระดับน้ำ",
    ).dropna(subset=["ระดับน้ำ"])

    thresh_df = pd.DataFrame({"ระดับน้ำ": [warn_level, crit_level], "ชุดข้อมูล": [warn_label, crit_label]})
    phase_df = pd.DataFrame([{"x0": 0, "x1": 180}, {"x0": 180, "x1": 300}])

    if hasattr(alt, "selection_point"):
        hover = alt.selection_point(fields=["minute_idx"], nearest=True, on="mouseover", empty=False)
        add_sel = lambda c, s: c.add_params(s)
    else:
        hover = alt.selection_single(fields=["minute_idx"], nearest=True, on="mouseover", empty="none")
        add_sel = lambda c, s: c.add_selection(s)

    tick_vals = list(range(0, 301, 30))
    tick_map = {m: short_times_301[m] for m in tick_vals if m < len(short_times_301)}
    label_expr = " ".join([f"datum.value == {m} ? '{lbl}' :" for m, lbl in tick_map.items()]) + " ''"

    bg1 = alt.Chart(phase_df.iloc[[0]]).mark_rect(opacity=0.14, color="#87CEEB").encode(x="x0:Q", x2="x1:Q")
    bg2 = alt.Chart(phase_df.iloc[[1]]).mark_rect(opacity=0.14, color="#FA8072").encode(x="x0:Q", x2="x1:Q")

    layers = [bg1, bg2]

    if (
        delay_gap_start is not None
        and delay_gap_end is not None
        and int(delay_gap_end) > int(delay_gap_start)
    ):
        gap_df = pd.DataFrame([{"gx0": int(delay_gap_start), "gx1": int(delay_gap_end)}])
        bg_gap = alt.Chart(gap_df).mark_rect(opacity=0.25, color="#F9E79F").encode(x="gx0:Q", x2="gx1:Q")
        layers.append(bg_gap)

    main_lines = (
        alt.Chart(lines_long)
        .mark_line(strokeWidth=2.5)
        .encode(
            x=alt.X(
                "minute_idx:Q",
                title="เวลา (แสดงทุกๆ 30 นาที)",
                scale=alt.Scale(domain=[0, 305]),
                axis=alt.Axis(values=tick_vals, labelExpr=label_expr),
            ),
            y=alt.Y("ระดับน้ำ:Q", title=y_title, scale=alt.Scale(zero=False)),
            color=alt.Color(
                "ชุดข้อมูล:N",
                scale=alt.Scale(domain=domain_names, range=range_colors),
                legend=alt.Legend(orient="bottom", direction="horizontal", title=None, columns=3),
            ),
            strokeDash=alt.condition(
                alt.datum["ชุดข้อมูล"] == base_label,
                alt.value([5, 5]),
                alt.value([0]),
            ),
        )
    )

    actual_dots = (
        alt.Chart(lines_long[lines_long["ชุดข้อมูล"] == actual_label])
        .mark_circle(size=55)
        .encode(
            x="minute_idx:Q",
            y="ระดับน้ำ:Q",
            color=alt.Color("ชุดข้อมูล:N", scale=alt.Scale(domain=domain_names, range=range_colors), legend=None),
        )
    )

    thresh_rules = (
        alt.Chart(thresh_df)
        .mark_rule(strokeDash=[6, 4], strokeWidth=2)
        .encode(
            y="ระดับน้ำ:Q",
            color=alt.Color("ชุดข้อมูล:N", scale=alt.Scale(domain=domain_names, range=range_colors)),
        )
    )

    hover_df = pd.DataFrame(
        {
            "minute_idx": t_all,
            "วันที่": chart_df["วันที่"],
            "เวลา": chart_df["เวลา"],
            "actual_txt": [f"{fmt_str.format(v)} ม." if pd.notna(v) else "-" for v in chart_df[actual_label]],
            "forecast_txt": [f"{fmt_str.format(v)} ม." if pd.notna(v) else "-" for v in chart_df[fc_label]],
            "base_txt": [f"{fmt_str.format(v)} ม." for v in chart_df[base_label]],
        }
    )

    hover_rule = add_sel(
        alt.Chart(hover_df)
        .mark_rule(color="#444444", strokeDash=[3, 3])
        .encode(
            x="minute_idx:Q",
            opacity=alt.condition(hover, alt.value(0.85), alt.value(0)),
            tooltip=[
                alt.Tooltip("วันที่:N", title="วันที่"),
                alt.Tooltip("เวลา:N", title="เวลา"),
                alt.Tooltip("actual_txt:N", title="ระดับน้ำจริง"),
                alt.Tooltip("forecast_txt:N", title="ระดับน้ำพยากรณ์"),
                alt.Tooltip("base_txt:N", title="เส้นฐานฮาร์มอนิก"),
            ],
        ),
        hover,
    )

    hover_points = (
        alt.Chart(lines_long)
        .mark_circle(size=75)
        .encode(
            x="minute_idx:Q",
            y="ระดับน้ำ:Q",
            color=alt.Color("ชุดข้อมูล:N", scale=alt.Scale(domain=domain_names, range=range_colors)),
            opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        )
    )

    peak_df = pd.DataFrame(
        {
            "minute_idx": [300],
            "ระดับน้ำ": [predicted_peak],
            "วันที่": [dates_301[-1]],
            "เวลา": [peak_time_display],
            "peak_txt": [f"{fmt_str.format(predicted_peak)} ม."],
        }
    )
    peak_point = (
        alt.Chart(peak_df)
        .mark_circle(size=150, color="darkred")
        .encode(
            x="minute_idx:Q",
            y="ระดับน้ำ:Q",
            tooltip=[
                alt.Tooltip("วันที่:N", title="วันที่จุดสูงสุด"),
                alt.Tooltip("เวลา:N", title="เวลาจุดสูงสุด"),
                alt.Tooltip("peak_txt:N", title="ระดับน้ำสูงสุดคาดการณ์"),
            ],
        )
    )

    layers.extend([main_lines, actual_dots, thresh_rules, hover_rule, hover_points, peak_point])
    final_chart = alt.layer(*layers).properties(
        height=450,
        title=chart_title,
    )
    st.altair_chart(final_chart, use_container_width=True)


def render_data_table_and_download(
    dates_301,
    times_301,
    actual_map,
    forecast_map,
    warn_level,
    crit_level,
    decimals,
    csv_filename,
    delay_gap_start=None,
    delay_gap_end=None,
):
    fmt_v = f"{{:.{decimals}f}}"
    rows_tbl, eval_lvls = [], []
    for m in range(301):
        act_v = actual_map.get(m, np.nan)
        fc_v = forecast_map.get(m, np.nan)
        eval_v = fc_v if not np.isnan(fc_v) else act_v
        eval_lvls.append(eval_v)

        if not np.isnan(eval_v) and eval_v >= crit_level - 1e-9:
            st_txt = "เกณฑ์วิกฤต"
        elif not np.isnan(eval_v) and eval_v >= warn_level - 1e-9:
            st_txt = "เกณฑ์เฝ้าระวัง"
        else:
            st_txt = "ปกติ"

        if (
            delay_gap_start is not None
            and delay_gap_end is not None
            and int(delay_gap_start) < m <= int(delay_gap_end)
            and np.isnan(act_v)
        ):
            st_txt = f"{st_txt} (ชดเชยช่วงเว้นว่าง)"

        rows_tbl.append(
            {
                "วันที่ (Date)": dates_301[m],
                "เวลา (Time)": times_301[m],
                "ระดับน้ำจริง (Actual, ม.)": fmt_v.format(act_v) if not np.isnan(act_v) else "",
                "ระดับน้ำพยากรณ์ (Forecast, ม.)": fmt_v.format(fc_v) if not np.isnan(fc_v) else "",
                "สถานะระดับน้ำ": st_txt,
            }
        )

    df_tbl = pd.DataFrame(rows_tbl)

    def style_rows(row):
        lvl = eval_lvls[row.name]
        if not np.isnan(lvl) and lvl >= crit_level - 1e-9:
            return ["background-color: #FADBD8; color: #78281F; font-weight: 500;"] * len(row)
        elif not np.isnan(lvl) and lvl >= warn_level - 1e-9:
            return ["background-color: #FCF3CF; color: #7D6608; font-weight: 500;"] * len(row)
        return [""] * len(row)

    st.dataframe(df_tbl.style.apply(style_rows, axis=1), use_container_width=True, height=360)

    csv_bytes = df_tbl.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
    st.download_button(
        label="⬇️ ดาวน์โหลดตารางพยากรณ์ระดับน้ำ (.csv)",
        data=csv_bytes,
        file_name=csv_filename,
        mime="text/csv",
    )


def render_kosichang_dashboard_body(pub_data, is_staff=False):
    """แสดงผล Dashboard (แถบสถานะ การ์ดสรุป แจ้งเตือน กราฟเฉพาะเจ้าหน้าที่ แผนที่ถนน และตาราง) ของสถานีเกาะสีชัง"""
    decimals = pub_data.get("decimals", 2)
    warn_level = float(pub_data["warn_level"])
    crit_level = float(pub_data["crit_level"])
    predicted_peak = float(pub_data["predicted_peak"])
    time_peak_display = pub_data["time_peak_display"]
    thai_d_lbl = pub_data.get("thai_date_label") or format_thai_date(pub_data.get("date_label", ""))

    col_cap, col_btn = st.columns([5, 1])
    with col_cap:
        st.caption(
            f"🟢 **รายงานพยากรณ์ล่าสุดประจำวันที่ {thai_d_lbl} ({pub_data.get('date_label', '-')})** | "
            f"อัปเดตเมื่อ: {pub_data.get('published_at', '-')}"
        )
    with col_btn:
        if st.button("🔄 โหลดผลพยากรณ์ล่าสุด", key="btn_refresh_kosichang", use_container_width=True):
            st.rerun()

    if pub_data.get("is_off_season"):
        st.warning(
            "🧪 **ข้อมูลทดสอบนอกฤดูเฝ้าระวัง (ไม่มีวันที่นี้ใน `tide_table.csv`):** "
            "แสดงผลเพื่อการทดสอบระบบของเจ้าหน้าที่เท่านั้น"
        )

    if is_staff and pub_data.get("A_eff") is not None:
        st.caption(
            f"🔧 พารามิเตอร์ที่ใช้คำนวณ: H₀ = **{pub_data.get('H0_eff', 2.00):.2f} ม.** | "
            f"A = **{pub_data.get('A_eff', 0.80):.2f} ม.** | "
            f"T/2 = **{pub_data.get('T_half_eff', 540.0):.0f} นาที** | "
            f"Datum Offset = **{pub_data.get('datum_offset', 0.46):+.2f} ม.** "
            f"({pub_data.get('param_source', '-')})"
        )

    if pub_data.get("has_live_data") and int(pub_data.get("delay_minutes", 0)) > 0:
        d_mins = int(pub_data["delay_minutes"])
        t_last_idx = pub_data.get("delay_gap_start", "-")
        nowcast_v = pub_data.get("nowcast_180", 0.0)
        t_180_s = pub_data.get("time_180_str", "-")
        st.info(
            f"⏱️ **ข้อมูลตรวจวัดล่าสุดสิ้นสุดที่นาทีที่ {t_last_idx}** (เว้นช่วงท้ายก่อนเริ่มพยากรณ์ {d_mins} นาที) — "
            f"ระบบคำนวณชดเชยช่วงที่เว้นว่างและประเมินระดับน้ำ ณ เวลาเริ่มพยากรณ์ ({t_180_s}) "
            f"อยู่ที่ **{nowcast_v:.2f} ม.** ก่อนพยากรณ์ต่อเนื่องสู่จุดสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display})"
        )
    elif not pub_data.get("has_live_data", True):
        cycle_win = pub_data.get("cycle_window_str", "-")
        st.info(
            f"ℹ️ **กำลังแสดงผลพยากรณ์ฐานประจำวันที่ {thai_d_lbl}** โดยใช้เวลาจุดสูงสุดจาก `tide_table.csv` "
            f"ร่วมกับเส้นฐานฮาร์มอนิก เนื่องจากยังไม่มีข้อมูลตรวจวัดที่บันทึกไว้ในรอบ (**{cycle_win}**)"
        )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric(pub_data["m1_label"], pub_data["m1_val"], pub_data["m1_sub"])
    c2.metric(pub_data["m2_label"], pub_data["m2_val"], pub_data["m2_sub"])
    c3.metric(pub_data["m3_label"], pub_data["m3_val"], pub_data["m3_sub"])
    c4.metric(pub_data["m4_label"], pub_data["m4_val"], pub_data["m4_sub"])

    alert_type = pub_data.get("alert_type", "normal")
    alert_msg = pub_data.get("alert_msg", "")
    if alert_type == "critical":
        st.error(alert_msg)
    elif alert_type == "warning":
        st.warning(alert_msg)
    else:
        st.success(alert_msg)

    actual_map = {int(k): float(v) for k, v in pub_data["actual_map"].items()}
    forecast_map = {int(k): float(v) for k, v in pub_data["forecast_map"].items()}
    dates_301 = pub_data["dates_301"]
    times_301 = pub_data["times_301"]

    if is_staff:
        harmonic_vals = np.array(pub_data["harmonic_vals"], dtype=float)
        short_times_301 = pub_data["short_times_301"]

        render_forecast_chart(
            chart_title=pub_data["chart_title"],
            y_title=pub_data["y_title"],
            dates_301=dates_301,
            times_301=times_301,
            short_times_301=short_times_301,
            harmonic_vals=harmonic_vals,
            actual_map=actual_map,
            forecast_map=forecast_map,
            warn_level=warn_level,
            crit_level=crit_level,
            predicted_peak=predicted_peak,
            peak_time_display=time_peak_display,
            decimals=decimals,
            delay_gap_start=pub_data.get("delay_gap_start"),
            delay_gap_end=pub_data.get("delay_gap_end"),
        )

    st.divider()
    render_road_inundation_simulator(
        predicted_peak=predicted_peak,
        time_peak_display=time_peak_display,
        thai_date_label=thai_d_lbl,
    )

    st.divider()
    st.subheader("📋 ตารางเวลาและระดับน้ำพยากรณ์รายนาที")
    render_data_table_and_download(
        dates_301=dates_301,
        times_301=times_301,
        actual_map=actual_map,
        forecast_map=forecast_map,
        warn_level=warn_level,
        crit_level=crit_level,
        decimals=decimals,
        csv_filename=f"tide_forecast_kosichang_{pub_data.get('date_label', 'latest')}.csv",
        delay_gap_start=pub_data.get("delay_gap_start"),
        delay_gap_end=pub_data.get("delay_gap_end"),
    )


# ==============================================================================
# 7. ส่วนควบคุมการสลับบทบาทผู้ใช้ (Public Viewer vs Staff Officer)
# ==============================================================================
if "is_staff" not in st.session_state:
    st.session_state["is_staff"] = False

STAFF_PASSWORD = get_secret_safe("STAFF_PASSWORD", "")

with st.sidebar:
    st.header("👤 สถานะผู้ใช้งานระบบ")
    if not st.session_state["is_staff"]:
        st.info("🌐 **โหมดผู้ใช้ทั่วไป (ดูผลพยากรณ์ล่าสุด)**")
        with st.expander("🔐 สำหรับเจ้าหน้าที่ (บันทึกค่าระดับน้ำ / อัปโหลดไฟล์)"):
            if not STAFF_PASSWORD.strip():
                st.warning("⚠️ ยังไม่ได้ตั้งค่า `STAFF_PASSWORD` ใน Secrets ของระบบ (ปิดการเข้าสู่ระบบชั่วคราว)")
                st.text_input(
                    "รหัสผ่านเจ้าหน้าที่",
                    type="password",
                    disabled=True,
                    key="staff_pwd_input",
                )
                st.button("เข้าสู่ระบบเจ้าหน้าที่", disabled=True, use_container_width=True)
            else:
                pwd_input = st.text_input(
                    "รหัสผ่านเจ้าหน้าที่",
                    type="password",
                    key="staff_pwd_input",
                )
                if st.button("เข้าสู่ระบบเจ้าหน้าที่", use_container_width=True):
                    if hmac.compare_digest(
                        pwd_input.encode("utf-8"),
                        STAFF_PASSWORD.encode("utf-8"),
                    ):
                        st.session_state["is_staff"] = True
                        st.rerun()
                    else:
                        st.error("รหัสผ่านไม่ถูกต้อง")
    else:
        st.success("🛡️ **โหมดเจ้าหน้าที่ (บันทึกข้อมูล & เผยแพร่)**")
        if st.button("🚪 ออกจากระบบ (กลับสู่หน้าผู้ใช้ทั่วไป)", use_container_width=True):
            st.session_state["is_staff"] = False
            st.rerun()
    st.divider()

is_staff = st.session_state["is_staff"]
df_tide_table = load_tide_table("tide_table.csv")

# ==============================================================================
# 8. ส่วนหัวเว็บ & การทำงานของสถานีเกาะสีชัง (เกาะขามใหญ่)
# ==============================================================================
render_municipal_header()

params_ksc = {}
if is_staff:
    st.sidebar.header("⚙️ พารามิเตอร์เกาะสีชัง")
    params_ksc["use_daily_params"] = st.sidebar.checkbox(
        "ใช้ค่า H₀ / A / T/2 รายวันจาก tide_table.csv อัตโนมัติ",
        value=True,
        help="เมื่อวันที่นั้นมีค่าในคอลัมน์ A_day, T_half_min, H0_day ระบบจะดึงมาใช้อัตโนมัติ หากว่างจะใช้ค่าสำรองด้านล่าง",
    )
    params_ksc["datum_offset"] = st.sidebar.number_input(
        "ปรับชดเชยฐาน Datum Offset (ม.)",
        value=0.46,
        step=0.01,
        format="%.2f",
        help="ส่วนต่างระดับน้ำระหว่างเซ็นเซอร์เกาะสีชังกับตารางน้ำทำนาย (ใช้คำนวณ Surge Offset สุทธิบนการ์ดที่ 3)",
    )
    st.sidebar.caption("ค่าสำรอง (ใช้เมื่อวันที่ไม่มีค่ารายวัน เช่น ปี 2570 หรือปิดโหมดอัตโนมัติ):")
    params_ksc["H0_base"] = st.sidebar.number_input("ระดับน้ำเฉลี่ยฐาน H₀ (ม.)", value=2.00, step=0.05, format="%.2f")
    params_ksc["A_base"] = st.sidebar.number_input("แอมพลิจูดฐาน A (ม.)", value=0.80, step=0.02, format="%.2f")
    params_ksc["T_half"] = st.sidebar.number_input("คาบเวลาน้ำขึ้น T/2 (นาที)", value=540.0, step=10.0, format="%.0f")
    params_ksc["warn_level"] = st.sidebar.number_input("เกณฑ์เฝ้าระวัง (Warning, ม.)", value=4.15, step=0.05, format="%.2f")
    params_ksc["crit_level"] = st.sidebar.number_input("เกณฑ์วิกฤต (Critical, ม.)", value=4.35, step=0.05, format="%.2f")

published_all = load_all_published_forecasts()
pub_ksc = published_all.get("kosichang")

if not pub_ksc:
    pub_ksc = build_kosichang_forecast_payload(
        raw_df=None,
        df_tide_table=df_tide_table,
        selected_date=now_thailand().strftime("%Y-%m-%d"),
        H0_base=params_ksc.get("H0_base", 2.00),
        A_base=params_ksc.get("A_base", 0.80),
        T_half=params_ksc.get("T_half", 540.0),
        datum_offset=params_ksc.get("datum_offset", 0.46),
        use_daily_params=params_ksc.get("use_daily_params", True),
        warn_level=params_ksc.get("warn_level", 4.15),
        crit_level=params_ksc.get("crit_level", 4.35),
        source_desc="ตารางน้ำขึ้น-น้ำลงประจำวัน",
    )

if is_staff:
    if "ksc_editor_rev" not in st.session_state:
        st.session_state["ksc_editor_rev"] = 0

    with st.container(border=True):
        st.markdown("#### 🛠️ เครื่องมือเจ้าหน้าที่ — สถานีเกาะสีชัง (เกาะขามใหญ่)")

        # แสดงผลแจ้งเตือนหลังกดเผยแพร่ (คงอยู่หลัง st.rerun)
        pub_fb = st.session_state.pop("ksc_pub_feedback", None)
        if pub_fb:
            fb_ok, fb_msg = pub_fb
            st.success(fb_msg) if fb_ok else st.warning(fb_msg)

        ksc_mode = st.radio(
            "เลือกวิธีการนำเข้าข้อมูลระดับน้ำ:",
            [
                "📝 กรอกค่าระดับน้ำทุก 5 นาที (ช่วง 3 ชม. ก่อนเริ่มพยากรณ์)",
                "📂 ตัวเลือกเสริม: อัปโหลดไฟล์ระดับน้ำ CSV / Excel",
            ],
            horizontal=True,
            key="ksc_data_mode",
        )

        # ------------------------------------------------------------------
        # โหมดหลัก: ตารางกรอกทุก 5 นาที (คงค่าเฉพาะที่เผยแพร่แล้ว + แก้ไขได้)
        # ------------------------------------------------------------------
        if ksc_mode.startswith("📝"):
            now_th_cur = now_thailand()
            default_date_obj = now_th_cur.date()

            # คงวันที่ที่เผยแพร่ล่าสุดไว้เป็นค่าเริ่มต้น จนกว่าจะเข้าสู่กรอบเวลาวันถัดไป (next_peak_time - 300 นาที)
            if pub_ksc and pub_ksc.get("has_live_data") and pub_ksc.get("date_label"):
                try:
                    pub_d_obj = datetime.strptime(pub_ksc["date_label"][:10], "%Y-%m-%d").date()
                    next_d_str = (pub_d_obj + timedelta(days=1)).strftime("%Y-%m-%d")
                    next_pt, next_found = get_daily_peak_time(df_tide_table, next_d_str)
                    if next_found:
                        next_pk_dt = datetime.strptime(f"{next_d_str} {next_pt}", "%Y-%m-%d %H:%M")
                        next_win_start = next_pk_dt - timedelta(minutes=300)
                        if now_th_cur < next_win_start:
                            default_date_obj = pub_d_obj
                    elif now_th_cur.date() == pub_d_obj:
                        default_date_obj = pub_d_obj
                except Exception:
                    pass

            sel_date_obj = st.date_input(
                "เลือกวันที่พยากรณ์",
                value=default_date_obj,
                key="ksc_manual_date_input",
            )
            sel_date_str = sel_date_obj.strftime("%Y-%m-%d")
            thai_sel_date = format_thai_date(sel_date_str)

            daily_p_ui = get_daily_tide_params(
                df_tide_table,
                sel_date_str,
                fallback_H0=params_ksc.get("H0_base", 2.00),
                fallback_A=params_ksc.get("A_base", 0.80),
                fallback_T_half=params_ksc.get("T_half", 540.0),
                use_daily=params_ksc.get("use_daily_params", True),
            )
            found_in_tide_tbl = daily_p_ui["found_in_table"]
            peak_hhmm = daily_p_ui["peak_time"]
            peak_override_val = None

            if not found_in_tide_tbl:
                st.warning(
                    f"🧪 **โหมดนอกฤดู / ไม่พบวันที่ {thai_sel_date} ({sel_date_str}) ใน `tide_table.csv`** "
                    f"(นอกฤดูเฝ้าระวัง พ.ย.–ก.พ. ยังเปิดให้เจ้าหน้าที่กรอกทดสอบและคำนวณเผยแพร่ได้ตามปกติ)"
                )
                test_pt_obj = st.time_input(
                    "กำหนดเวลาจุดสูงสุดสำหรับทดสอบ (น.)",
                    value=time(11, 10),
                    key=f"ksc_offseason_pt_{sel_date_str}",
                )
                peak_hhmm = test_pt_obj.strftime("%H:%M")
                peak_override_val = peak_hhmm

            has_pub_for_date = bool(
                pub_ksc
                and pub_ksc.get("has_live_data")
                and pub_ksc.get("date_label") == sel_date_str
            )
            blank_flag_key = f"ksc_force_blank_{sel_date_str}"
            is_forced_blank = bool(st.session_state.get(blank_flag_key, False))
            prefill_map = pub_ksc.get("actual_map") if (has_pub_for_date and not is_forced_blank) else None

            df_template, row_dts, t_start_full, t_forecast_start, t_peak_full = build_5min_entry_schedule(
                sel_date_str, peak_hhmm, prefill_actual_map=prefill_map
            )

            if found_in_tide_tbl:
                st.info(
                    f"📅 **วันที่ {thai_sel_date} ({sel_date_str})** | "
                    f"จุดสูงสุด: **{peak_hhmm} น.** | "
                    f"ช่วงกรอกข้อมูล (3 ชม. แรก): **{t_start_full.strftime('%H:%M')} - {t_forecast_start.strftime('%H:%M')} น.**\n\n"
                    f"📐 พารามิเตอร์รอบนี้: H₀ = **{daily_p_ui['H0_eff']:.2f} ม.** | "
                    f"A = **{daily_p_ui['A_eff']:.2f} ม.** | "
                    f"T/2 = **{daily_p_ui['T_half_eff']:.0f} นาที** | "
                    f"Datum Offset = **{params_ksc.get('datum_offset', 0.46):+.2f} ม.** — *{daily_p_ui['source_summary']}*"
                )

            if prefill_map:
                st.caption("💾 แสดงค่าที่กด **\"คำนวณและเผยแพร่\"** ล่าสุดของวันนี้ไว้ให้แล้ว — สามารถแก้ไขตัวเลขที่กรอกผิดแล้วกดเผยแพร่ซ้ำได้ทันที")

            col_clr1, col_clr2 = st.columns([1, 1])
            with col_clr1:
                if st.button("🗑️ ล้างค่าที่กรอก (เริ่มกรอกใหม่)", key=f"btn_clear_ksc_{sel_date_str}", use_container_width=True):
                    st.session_state[blank_flag_key] = True
                    st.session_state["ksc_editor_rev"] += 1
                    st.rerun()
            with col_clr2:
                if has_pub_for_date and is_forced_blank:
                    if st.button("↩️ โหลดค่าที่เผยแพร่ล่าสุดกลับมา", key=f"btn_restore_ksc_{sel_date_str}", use_container_width=True):
                        st.session_state[blank_flag_key] = False
                        st.session_state["ksc_editor_rev"] += 1
                        st.rerun()

            edited_df = st.data_editor(
                df_template,
                key=f"ksc_manual_editor_{sel_date_str}_{st.session_state['ksc_editor_rev']}",
                hide_index=True,
                num_rows="fixed",
                use_container_width=True,
                height=420,
                disabled=["วันที่", "เวลา"],
                column_config={
                    "วันที่": st.column_config.TextColumn("วันที่", width="small"),
                    "เวลา": st.column_config.TextColumn("เวลา", width="small"),
                    "ระดับน้ำ (ม. MSL)": st.column_config.NumberColumn(
                        "ระดับน้ำ (ม. MSL)",
                        help="กรอกค่าระดับน้ำหน่วยเมตร (m MSL) ทุก 5 นาที หรือคัดลอกตัวเลขจาก Excel มาวางได้ (เว้นว่างบางช่องได้)",
                        min_value=-5.0,
                        max_value=15.0,
                        step=0.01,
                        format="%.2f",
                        width="medium",
                    ),
                },
            )

            if st.button(
                "🚀 คำนวณและเผยแพร่",
                type="primary",
                key="pub_ksc_manual_btn",
                use_container_width=True,
            ):
                wl_series = pd.to_numeric(edited_df["ระดับน้ำ (ม. MSL)"], errors="coerce")
                valid_mask = wl_series.notna()
                if not valid_mask.any():
                    st.error("❌ กรุณากรอกค่าระดับน้ำอย่างน้อย 1 จุดเวลาก่อนกดปุ่ม \"คำนวณและเผยแพร่\"")
                else:
                    raw_manual_df = pd.DataFrame(
                        {
                            "dt": [dt for dt, ok in zip(row_dts, valid_mask) if ok],
                            "wl_m": wl_series[valid_mask].astype(float).tolist(),
                        }
                    )
                    new_payload_ksc = build_kosichang_forecast_payload(
                        raw_df=raw_manual_df,
                        df_tide_table=df_tide_table,
                        selected_date=sel_date_str,
                        H0_base=params_ksc.get("H0_base", 2.00),
                        A_base=params_ksc.get("A_base", 0.80),
                        T_half=params_ksc.get("T_half", 540.0),
                        datum_offset=params_ksc.get("datum_offset", 0.46),
                        use_daily_params=params_ksc.get("use_daily_params", True),
                        peak_time_override=peak_override_val,
                        apply_spike_filter=False,  # ไม่กรองค่าในโหมดกรอกมือ
                        warn_level=params_ksc.get("warn_level", 4.15),
                        crit_level=params_ksc.get("crit_level", 4.35),
                        entry_source="manual",
                        source_desc="บันทึกค่าระดับน้ำทุก 5 นาทีโดยเจ้าหน้าที่",
                    )
                    ok, msg = save_published_forecast(new_payload_ksc, force_github=True)
                    st.session_state[blank_flag_key] = False
                    st.session_state["ksc_editor_rev"] += 1
                    st.session_state["ksc_pub_feedback"] = (ok, msg)
                    st.rerun()

        # ------------------------------------------------------------------
        # ตัวเลือกเสริม: อัปโหลดไฟล์ CSV / Excel (เปิดใช้ตัวกรอง Spike อัตโนมัติ)
        # ------------------------------------------------------------------
        else:
            uploaded_ksc = st.file_uploader(
                "อัปโหลดไฟล์ระดับน้ำสถานีเกาะสีชัง / เกาะขาม (.csv / .xlsx)",
                type=["csv", "xlsx", "xls"],
                key="staff_uploader_ksc",
            )
            col_sp1, col_sp2 = st.columns([2, 1])
            with col_sp1:
                use_spike_filter = st.checkbox(
                    "เปิดใช้ตัวกรองค่ากระโดดผิดปกติ (Spike Filter) อัตโนมัติ",
                    value=True,
                    key="ksc_csv_spike_enable",
                )
            with col_sp2:
                spike_thresh_val = st.number_input(
                    "เกณฑ์กระโดด (ม.)",
                    value=0.50,
                    min_value=0.15,
                    max_value=3.00,
                    step=0.05,
                    format="%.2f",
                    disabled=not use_spike_filter,
                    key="ksc_csv_spike_thresh",
                )

            if uploaded_ksc is not None:
                raw_up_ksc = load_uploaded_file(uploaded_ksc).dropna(how="all").copy()
                parsed_up_ksc = extract_sensor_timeseries_df(raw_up_ksc, default_unit="m")

                if use_spike_filter and parsed_up_ksc is not None and not parsed_up_ksc.empty:
                    _, df_sp_preview = filter_spikes_timeseries(parsed_up_ksc, jump_thresh=spike_thresh_val)
                    if not df_sp_preview.empty:
                        st.info(f"🧹 ตัวกรอง Spike ตรวจพบและเตรียมตัดออก **{len(df_sp_preview)} จุด** ก่อนนำไปคำนวณ")
                        with st.expander("ดูรายการค่า Spike ที่ถูกตัดออก"):
                            df_sp_show = df_sp_preview.copy()
                            df_sp_show["วัน-เวลา"] = df_sp_show["dt"].dt.strftime("%Y-%m-%d %H:%M")
                            df_sp_show["ค่าเดิม (ม.)"] = df_sp_show["wl_m"].map(lambda v: f"{v:.2f}")
                            st.dataframe(
                                df_sp_show[["วัน-เวลา", "ค่าเดิม (ม.)", "reason"]].rename(columns={"reason": "สาเหตุ"}),
                                use_container_width=True,
                                hide_index=True,
                            )
                    else:
                        st.caption("✅ ไม่พบค่า Spike ผิดปกติในไฟล์ที่อัปโหลด")

                avail_d_ksc = (
                    sorted(parsed_up_ksc["dt"].dt.strftime("%Y-%m-%d").unique().tolist())
                    if parsed_up_ksc is not None and not parsed_up_ksc.empty
                    else []
                )
                today_th = now_thailand().strftime("%Y-%m-%d")
                detected_from_fn = extract_date_from_text(uploaded_ksc.name)
                date_choices_ksc = [f"วันปัจจุบัน ({today_th})"]
                if detected_from_fn and detected_from_fn != today_th:
                    date_choices_ksc.append(detected_from_fn)
                for d_item in avail_d_ksc:
                    if d_item not in date_choices_ksc and d_item != today_th:
                        date_choices_ksc.append(d_item)

                sel_choice_ksc = st.selectbox(
                    "เลือกวันที่พยากรณ์จากไฟล์",
                    date_choices_ksc,
                    index=1 if len(date_choices_ksc) > 1 and detected_from_fn else 0,
                    key="ksc_csv_date_sel",
                )
                sel_d_ksc = today_th if sel_choice_ksc.startswith("วันปัจจุบัน") else sel_choice_ksc
                _, csv_found_tbl = get_daily_peak_time(df_tide_table, sel_d_ksc)
                csv_pt_override = None
                if not csv_found_tbl:
                    st.warning(
                        f"🧪 วันที่ **{format_thai_date(sel_d_ksc)}** ไม่อยู่ใน `tide_table.csv` (ยังกดคำนวณทดสอบได้)"
                    )
                    csv_pt_obj = st.time_input(
                        "กำหนดเวลาจุดสูงสุดสำหรับทดสอบ (น.)",
                        value=time(11, 10),
                        key=f"ksc_csv_offseason_pt_{sel_d_ksc}",
                    )
                    csv_pt_override = csv_pt_obj.strftime("%H:%M")

                if st.button(
                    "🚀 คำนวณและเผยแพร่",
                    type="primary",
                    key="pub_ksc_csv_btn",
                    use_container_width=True,
                ):
                    new_payload_ksc = build_kosichang_forecast_payload(
                        raw_df=raw_up_ksc,
                        df_tide_table=df_tide_table,
                        selected_date=sel_d_ksc,
                        H0_base=params_ksc.get("H0_base", 2.00),
                        A_base=params_ksc.get("A_base", 0.80),
                        T_half=params_ksc.get("T_half", 540.0),
                        datum_offset=params_ksc.get("datum_offset", 0.46),
                        use_daily_params=params_ksc.get("use_daily_params", True),
                        peak_time_override=csv_pt_override,
                        apply_spike_filter=use_spike_filter,
                        spike_thresh=spike_thresh_val,
                        warn_level=params_ksc.get("warn_level", 4.15),
                        crit_level=params_ksc.get("crit_level", 4.35),
                        entry_source="csv",
                        source_desc=f"อัปโหลดไฟล์โดยเจ้าหน้าที่ ({uploaded_ksc.name})",
                    )
                    ok, msg = save_published_forecast(new_payload_ksc, force_github=True)
                    st.session_state["ksc_pub_feedback"] = (ok, msg)
                    st.rerun()
            else:
                st.info("👆 กรุณาเลือกไฟล์ `.csv` หรือ `.xlsx` ของสถานีเกาะสีชังด้านบน แล้วกดปุ่ม \"คำนวณและเผยแพร่\"")

if not pub_ksc:
    st.warning("⏳ ไม่พบข้อมูลสำหรับ **สถานีเกาะสีชัง**")
    st.stop()

render_kosichang_dashboard_body(pub_ksc, is_staff=is_staff)
