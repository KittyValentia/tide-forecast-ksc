import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

# รองรับความเข้ากันได้ระหว่าง Pandas 2.x กับ Altair 4.x
if not hasattr(pd.Series, "iteritems"):
    pd.Series.iteritems = pd.Series.items

import altair as alt
import streamlit as st

st.set_page_config(
    page_title="ระบบพยากรณ์ระดับน้ำทะเลหนุน สถานีเกาะสีชัง (เกาะขามใหญ่)",
    page_icon="🏝️",
    layout="wide",
)

PUBLISH_FILE = "published_forecast.json"
KSC_CONFIG_FILE = "kosichang_config.json"
TIDE_TABLE_FILE = "tide_table.csv"

DEFAULT_KSC_GRAPH_URL = "http://203.147.59.19:3002/api/stations/29/graph/30"
DEFAULT_KSC_DETAIL_URL = "http://203.147.59.19:3002/api/stations/detail/29"
MAX_DATA_GAP_MINUTES = 30.0

# พารามิเตอร์มาตรฐานเฉพาะสถานีเกาะสีชัง (เกาะขามใหญ่)
KSC_STATION_KEY = "kosichang"
KSC_STATION_TITLE = "สถานีเกาะสีชัง (เกาะขามใหญ่)"
KSC_H0_BASE = 1.85
KSC_A_ROUND1 = 0.80
KSC_A_ROUND2 = 0.36
KSC_T_HALF = 360.0
KSC_WARN_LEVEL = 4.15
KSC_CRIT_LEVEL = 4.35
KSC_Y_TITLE = "ระดับน้ำ (m MSL)"

TZ_TH = timezone(timedelta(hours=7))
THAI_MONTHS_SHORT = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]


def now_thailand():
    """คืนค่าวัน-เวลาปัจจุบันตามเวลาประเทศไทย (UTC+7)"""
    return datetime.now(TZ_TH).replace(tzinfo=None)


def format_thai_date(iso_date_str):
    try:
        dt = datetime.strptime(str(iso_date_str).strip()[:10], "%Y-%m-%d")
        return f"{dt.day} {THAI_MONTHS_SHORT[dt.month]} {dt.year + 543}"
    except Exception:
        return str(iso_date_str)


def format_thai_time(time_str):
    t_clean = str(time_str).strip()
    return t_clean if t_clean.endswith("น.") else f"{t_clean} น."


def parse_time_dt(time_str):
    t_clean = str(time_str).strip().replace("น.", "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(t_clean, fmt), fmt
        except ValueError:
            continue
    return None, None


def make_json_safe(obj):
    if isinstance(obj, dict):
        return {str(k): make_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [make_json_safe(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        val = float(obj)
        return None if (np.isnan(val) or np.isinf(val)) else val
    if isinstance(obj, float):
        return None if (np.isnan(obj) or np.isinf(obj)) else obj
    if isinstance(obj, (np.ndarray,)):
        return make_json_safe(obj.tolist())
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    return obj


# ==============================================================================
# 1. ระบบจัดการตั้งค่า & บันทึก/ดึงผลพยากรณ์กลาง (Local + GitHub Sync)
# ==============================================================================
def get_secret_safe(key, default=""):
    try:
        val = st.secrets.get(key, default)
        if val is not None and str(val).strip() != "":
            return str(val)
    except Exception:
        pass
    return os.environ.get(key, default)


def load_ksc_config(filepath=KSC_CONFIG_FILE):
    cfg = {
        "graph_url": get_secret_safe(
            "KOSICHANG_GRAPH_URL",
            get_secret_safe("KOSICHANG_API_URL", DEFAULT_KSC_GRAPH_URL),
        ),
        "detail_url": get_secret_safe("KOSICHANG_DETAIL_URL", DEFAULT_KSC_DETAIL_URL),
        "api_token": get_secret_safe("KOSICHANG_API_TOKEN", ""),
    }
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_ksc_config(cfg_dict, filepath=KSC_CONFIG_FILE):
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(make_json_safe(cfg_dict), f, ensure_ascii=False, indent=2)


def load_all_published_forecasts():
    if os.path.exists(PUBLISH_FILE):
        try:
            with open(PUBLISH_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def get_published_ksc_payload(all_data=None):
    if all_data is None:
        all_data = load_all_published_forecasts()
    if not isinstance(all_data, dict):
        return None
    if KSC_STATION_KEY in all_data and isinstance(all_data[KSC_STATION_KEY], dict):
        return all_data[KSC_STATION_KEY]
    if "forecast_map" in all_data or "times_301" in all_data:
        return all_data
    return None


def compute_payload_signature(payload_dict):
    key_fields = {
        "round_id": payload_dict.get("round_id"),
        "date_label": payload_dict.get("date_label"),
        "peak_time": payload_dict.get("time_peak_display"),
        "forecast_suspended": payload_dict.get("forecast_suspended"),
        "m1_val": payload_dict.get("m1_val"),
        "m2_val": payload_dict.get("m2_val"),
        "alert_type": payload_dict.get("alert_type"),
        "actual_count": len(payload_dict.get("actual_map", {})),
        "actual_all_count": len(payload_dict.get("actual_all_map", {})),
    }
    raw = json.dumps(make_json_safe(key_fields), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def save_published_ksc_forecast(payload_dict, force_github=False):
    all_data = load_all_published_forecasts()
    if not isinstance(all_data, dict):
        all_data = {}

    existing_station = get_published_ksc_payload(all_data) or {}
    new_sig = compute_payload_signature(payload_dict)
    old_sig = existing_station.get("_sig", "")

    payload_to_save = make_json_safe(dict(payload_dict))
    payload_to_save["_sig"] = new_sig
    all_data[KSC_STATION_KEY] = payload_to_save
    json_str = json.dumps(all_data, ensure_ascii=False, indent=2)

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
            "User-Agent": "Streamlit-KoSiChang-Dashboard",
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
            "message": "Auto-publish latest Ko Si Chang forecast",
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
                    return True, "✅ อัปเดตและเผยแพร่ผลพยากรณ์เกาะสีชังอัตโนมัติเรียบร้อยแล้ว"
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="ignore")
            return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่ซิงก์ GitHub ไม่สำเร็จ: HTTP {e.code} -> {detail}"
        except Exception as e:
            return False, f"บันทึกในเซิร์ฟเวอร์สำเร็จ แต่ซิงก์ GitHub ไม่สำเร็จ: {e}"

    return True, "✅ อัปเดตและเผยแพร่ผลพยากรณ์เกาะสีชังเรียบร้อยแล้ว"


# ==============================================================================
# 2. สมการฮาร์มอนิก & ตรรกะช่วง 0-180 + ตรวจสอบข้อมูลขาดเกิน 30 นาที
# ==============================================================================
def harmonic_peak_locked(t, H0=KSC_H0_BASE, A=KSC_A_ROUND1, T_half=KSC_T_HALF):
    return H0 + A * np.cos(np.pi * (t - 300.0) / T_half)


def harmonic_anchored(t, t_anchor, h_anchor, A_base=KSC_A_ROUND1, T_half=KSC_T_HALF):
    """
    สมการเส้นโค้งฮาร์มอนิกแบบตรึงจุดตรวจวัดล่าสุดในช่วง 0-180 นาที
    ลากเส้นพยากรณ์ต่อจากจุดอ้างอิง (t_anchor, h_anchor) ไปจนถึงนาทีที่ 300 (peak_time)
    """
    return h_anchor + A_base * (
        np.cos(np.pi * (t - 300.0) / T_half) - np.cos(np.pi * (t_anchor - 300.0) / T_half)
    )


def evaluate_data_gap_0_180(win_0_180_df, t_start_full, now_dt, max_gap_min=MAX_DATA_GAP_MINUTES):
    """
    ตรวจสอบว่าข้อมูลในช่วงนาทีที่ 0-180 ขาดหายเกิน 30 นาทีหรือไม่
    ครอบคลุมทั้ง:
      1) ช่องว่างจากจุดเริ่มต้นนาทีที่ 0 ถึงข้อมูลจุดแรก (start_gap)
      2) ช่องว่างระหว่างจุดข้อมูลติดต่อกันภายในช่วง 0-180 (max_internal_gap)
      3) ระยะเวลาที่ข้อมูลหยุดส่งก่อนถึงเวลาปัจจุบันหรือนาทีที่ 180 (tail_gap)
    คืนค่า: (is_gap_exceeded, effective_gap_min, detail_reason)
    """
    t_180_full = t_start_full + timedelta(minutes=180)
    if now_dt is None or now_dt >= t_180_full:
        ref_dt = t_180_full
    elif now_dt <= t_start_full:
        ref_dt = t_start_full
    else:
        ref_dt = now_dt

    if win_0_180_df is None or win_0_180_df.empty:
        elapsed_min = max(0.0, (ref_dt - t_start_full).total_seconds() / 60.0)
        if elapsed_min > max_gap_min:
            return True, elapsed_min, f"ไม่พบข้อมูลในช่วง 0–180 นาน {elapsed_min:.0f} นาที (> {int(max_gap_min)} นาที)"
        return True, elapsed_min, "กำลังรอข้อมูลเริ่มต้นช่วง 0–180 นาที"

    df_sorted = win_0_180_df.sort_values("dt").reset_index(drop=True)
    dts = df_sorted["dt"].tolist()

    start_gap = max(0.0, (dts[0] - t_start_full).total_seconds() / 60.0)

    internal_gaps = [0.0]
    for i in range(1, len(dts)):
        g = (dts[i] - dts[i - 1]).total_seconds() / 60.0
        internal_gaps.append(max(0.0, g))
    max_internal_gap = max(internal_gaps)

    tail_gap = max(0.0, (ref_dt - dts[-1]).total_seconds() / 60.0)

    effective_gap = max(start_gap, max_internal_gap, tail_gap)
    if effective_gap > max_gap_min:
        if tail_gap >= max_internal_gap and tail_gap >= start_gap:
            reason = f"ข้อมูลล่าสุดหยุดส่งนาน {tail_gap:.0f} นาที (> {int(max_gap_min)} นาที)"
        elif max_internal_gap >= start_gap:
            reason = f"ข้อมูลขาดช่วงระหว่างทางนาน {max_internal_gap:.0f} นาที (> {int(max_gap_min)} นาที)"
        else:
            reason = f"ข้อมูลช่วงต้นขาดหายนาน {start_gap:.0f} นาที (> {int(max_gap_min)} นาที)"
        return True, effective_gap, reason

    return False, effective_gap, f"ข้อมูลต่อเนื่อง (ขาดหายสูงสุด {effective_gap:.0f} นาที ≤ {int(max_gap_min)} นาที)"


# ==============================================================================
# 3. ฟังก์ชันอ่านตารางน้ำขึ้น-น้ำลง และดึงข้อมูล API / ไฟล์สถานีเกาะสีชัง
# ==============================================================================
def normalize_date_str_flexible(val):
    s = str(val).strip()
    m_iso = re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})", s)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if y > 2400:
            y -= 543
        return datetime(y, m, d).strftime("%Y-%m-%d")
    m_dmy = re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", s)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y > 2400:
            y -= 543
        return datetime(y, m, d).strftime("%Y-%m-%d")
    return s


def load_tide_table(filepath=TIDE_TABLE_FILE):
    if not os.path.exists(filepath):
        return pd.DataFrame(
            {
                "date": ["2026-12-03"],
                "date_norm": ["2026-12-03"],
                "peak_round": [1],
                "peak_time": ["12:10"],
                "peak_time_clean": ["12:10"],
            }
        )
    for enc in ["utf-8-sig", "utf-8", "cp874", "tis-620"]:
        try:
            df_t = pd.read_csv(filepath, encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        df_t = pd.read_csv(filepath, errors="replace")

    df_t.columns = df_t.columns.astype(str).str.strip()
    if "peak_time" not in df_t.columns:
        return None
    if "date" in df_t.columns:
        df_t["date_norm"] = df_t["date"].apply(normalize_date_str_flexible)
    else:
        df_t["date_norm"] = ""
    if "peak_round" not in df_t.columns and (df_t["date_norm"] != "").any():
        df_t["peak_round"] = df_t.groupby("date_norm").cumcount() + 1
    df_t["peak_time_clean"] = (
        df_t["peak_time"].astype(str).str.replace("น.", "", regex=False).str.strip().str[:5]
    )
    return df_t


def select_best_tide_round(df_tide_table, target_date_str, reference_dt=None):
    if df_tide_table is None or df_tide_table.empty:
        return "12:10", 1, 1

    day_rows = df_tide_table[df_tide_table["date_norm"] == target_date_str].reset_index(drop=True)
    if day_rows.empty:
        return "12:10", 1, 1
    total_rounds = len(day_rows)
    if total_rounds == 1 or reference_dt is None:
        r0 = day_rows.iloc[0]
        return r0["peak_time_clean"], int(r0.get("peak_round", 1)), total_rounds

    best_row = day_rows.iloc[0]
    best_score = float("inf")
    for _, row in day_rows.iterrows():
        pt_dt, _ = parse_time_dt(row["peak_time_clean"])
        if pt_dt is None:
            continue
        peak_full = datetime.strptime(f"{target_date_str} {pt_dt.strftime('%H:%M')}", "%Y-%m-%d %H:%M")
        start_full = peak_full - timedelta(minutes=300)
        if (start_full - timedelta(minutes=60)) <= reference_dt <= (peak_full + timedelta(minutes=45)):
            return row["peak_time_clean"], int(row.get("peak_round", 1)), total_rounds
        diff = abs((peak_full - reference_dt).total_seconds())
        if diff < best_score:
            best_score = diff
            best_row = row

    return best_row["peak_time_clean"], int(best_row.get("peak_round", 1)), total_rounds


def parse_thai_or_iso_datetime(val):
    s = str(val).strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?$", s)
    if m:
        day, month, year, hour, minute, sec = m.groups()
        year_int = int(year)
        if year_int > 2400:
            year_int -= 543
        sec_int = int(sec) if sec is not None else 0
        return datetime(year_int, int(month), int(day), int(hour), int(minute), sec_int)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    parsed = pd.to_datetime(s, errors="coerce")
    return None if pd.isna(parsed) else parsed.to_pydatetime()


def parse_kosichang_graph_payload(payload):
    if not (isinstance(payload, dict) and payload.get("status") and isinstance(payload.get("data"), list)):
        return None
    wl_df, bat_df = None, None
    for item in payload["data"]:
        name = str(item.get("name", "")).strip()
        pts = item.get("dataPoints", [])
        if not pts:
            continue
        df_tmp = pd.DataFrame(pts)
        if "label" not in df_tmp.columns or "y" not in df_tmp.columns:
            continue
        if "ระดับน้ำ" in name or "water" in name.lower():
            wl_df = df_tmp[["label", "y"]].rename(columns={"y": "wl_m"})
        elif "แบตเตอรี่" in name or "batt" in name.lower():
            bat_df = df_tmp[["label", "y"]].rename(columns={"y": "battery_vdc"})
    if wl_df is None:
        return None
    if bat_df is not None:
        wl_df = wl_df.merge(bat_df, on="label", how="left")
    else:
        wl_df["battery_vdc"] = np.nan
    wl_df["dt"] = pd.to_datetime(wl_df["label"], errors="coerce")
    wl_df["wl_m"] = pd.to_numeric(wl_df["wl_m"], errors="coerce")
    wl_df["battery_vdc"] = pd.to_numeric(wl_df["battery_vdc"], errors="coerce")
    wl_df = wl_df[wl_df["dt"].notna() & wl_df["wl_m"].notna()].sort_values("dt").reset_index(drop=True)
    return wl_df if not wl_df.empty else None


def parse_kosichang_detail_payload(payload):
    if not (isinstance(payload, dict) and payload.get("status")):
        return None
    sensors = payload.get("data", {}).get("sensors", [])
    if not sensors:
        return None
    params = sensors[0].get("parameters", [])
    wl_val, dt_str, bat_val = None, None, np.nan
    for prm in params:
        pname = str(prm.get("parameter_disp_name", ""))
        if prm.get("id") == 52 or "ระดับน้ำ" in pname:
            wl_val = float(prm["data"])
            dt_str = prm["date"]
        elif prm.get("id") == 51 or "แบตเตอรี่" in pname:
            bat_val = float(prm["data"])
    if wl_val is not None and dt_str:
        df_single = pd.DataFrame([{"dt": pd.to_datetime(dt_str), "wl_m": wl_val, "battery_vdc": bat_val}])
        return df_single if df_single["dt"].notna().all() else None
    return None


@st.cache_data(ttl=120, show_spinner=False)
def fetch_kosichang_api_raw_df(
    graph_url=DEFAULT_KSC_GRAPH_URL,
    detail_url=DEFAULT_KSC_DETAIL_URL,
    api_token="",
    timeout=20,
):
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KoSiChangTideForecast/4.0",
        "Accept": "application/json",
    }
    if api_token:
        base_headers["Authorization"] = f"Bearer {api_token}"

    graph_err = ""
    if graph_url:
        try:
            post_headers = dict(base_headers)
            post_headers["Content-Type"] = "application/json"
            req_post = urllib.request.Request(graph_url, data=b"{}", headers=post_headers, method="POST")
            with urllib.request.urlopen(req_post, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            df_graph = parse_kosichang_graph_payload(payload)
            if df_graph is not None:
                return df_graph, "API เกาะสีชัง ราย 5 นาที (POST /graph/30)"
            graph_err = "POST /graph/30 ตอบกลับสำเร็จ แต่ไม่พบข้อมูลระดับน้ำ"
        except Exception as e:
            graph_err = f"{type(e).__name__}: {e}"

    if detail_url:
        try:
            req_get = urllib.request.Request(detail_url, headers=base_headers, method="GET")
            with urllib.request.urlopen(req_get, timeout=timeout) as resp2:
                p2 = json.loads(resp2.read().decode("utf-8", errors="replace"))
            df_detail = parse_kosichang_detail_payload(p2)
            if df_detail is not None:
                return df_detail, "API เกาะสีชัง จุดล่าสุด (GET /detail/29)"
            raise ValueError("GET /detail/29 ตอบกลับสำเร็จ แต่ไม่พบพารามิเตอร์ระดับน้ำ")
        except Exception as e2:
            raise ConnectionError(
                f"เชื่อมต่อ API เกาะสีชังไม่สำเร็จ | Graph: ({graph_err}) | Detail: ({type(e2).__name__}: {e2})"
            )

    raise ConnectionError(f"เชื่อมต่อ API เกาะสีชังไม่สำเร็จ: {graph_err}")


def normalize_uploaded_ksc_df(raw_df):
    """แปลงไฟล์ CSV/Excel สำรองของสถานีเกาะสีชังให้เป็นคอลัมน์มาตรฐาน dt, wl_m"""
    df = raw_df.copy()
    df.columns = df.columns.astype(str).str.strip()

    dt_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ["วัน-เวลา", "datetime", "timestamp", "time", "date", "label"]):
            dt_col = c
            break
    if dt_col is None:
        dt_col = df.columns[0]

    wl_col = None
    for c in df.columns:
        if c == dt_col:
            continue
        if any(k in c.lower() for k in ["ระดับน้ำ", "water", "wl", "level", "actual", "y"]):
            wl_col = c
            break
    if wl_col is None and len(df.columns) >= 2:
        wl_col = df.columns[1]

    df["dt"] = df[dt_col].apply(parse_thai_or_iso_datetime)
    df["wl_raw"] = pd.to_numeric(df[wl_col], errors="coerce")
    df = df[df["dt"].notna() & df["wl_raw"].notna()].sort_values("dt").reset_index(drop=True)
    if df.empty:
        return df

    if "(cm)" in wl_col.lower() or df["wl_raw"].median() > 20.0:
        df["wl_m"] = df["wl_raw"] / 100.0
    else:
        df["wl_m"] = df["wl_raw"]

    for c in df.columns:
        if "แบต" in c or "batt" in c.lower():
            df["battery_vdc"] = pd.to_numeric(df[c], errors="coerce")

    return df[["dt", "wl_m"] + (["battery_vdc"] if "battery_vdc" in df.columns else [])]


# ==============================================================================
# 4. ฟังก์ชันคำนวณ Payload พยากรณ์เฉพาะสถานีเกาะสีชัง (ตามกติกา 4 ข้อ)
# ==============================================================================
def build_kosichang_forecast_payload(
    df_clean,
    df_tide_table,
    source_desc,
    datum_offset=0.0,
    target_date_override=None,
    now_dt_override=None,
    existing_published_station=None,
):
    now_th = now_dt_override if now_dt_override is not None else now_thailand()
    if target_date_override:
        target_date_str = target_date_override
    elif df_clean is not None and not df_clean.empty and now_dt_override is None:
        today_str = now_th.strftime("%Y-%m-%d")
        if (df_clean["dt"].dt.strftime("%Y-%m-%d") == today_str).any():
            target_date_str = today_str
        else:
            target_date_str = df_clean["dt"].max().strftime("%Y-%m-%d")
    else:
        target_date_str = now_th.strftime("%Y-%m-%d")

    thai_date_display = format_thai_date(target_date_str)
    ref_dt_for_round = now_th if target_date_str == now_th.strftime("%Y-%m-%d") else (
        df_clean["dt"].max() if (df_clean is not None and not df_clean.empty) else now_th
    )
    peak_hhmm, peak_round, total_rounds = select_best_tide_round(
        df_tide_table, target_date_str, reference_dt=ref_dt_for_round
    )

    A_eff = KSC_A_ROUND2 if (total_rounds >= 2 and peak_round >= 2) else KSC_A_ROUND1
    H0_eff = KSC_H0_BASE + datum_offset
    warn_eff = KSC_WARN_LEVEL + datum_offset
    crit_eff = KSC_CRIT_LEVEL + datum_offset

    t_peak_full = datetime.strptime(f"{target_date_str} {peak_hhmm}", "%Y-%m-%d %H:%M")
    t_start_full = t_peak_full - timedelta(minutes=300)
    t_180_full = t_start_full + timedelta(minutes=180)
    cycle_window_str = f"{t_start_full.strftime('%H:%M')} - {t_peak_full.strftime('%H:%M')} น."

    full_times_301 = [(t_start_full + timedelta(minutes=m)).strftime("%H:%M") for m in range(301)]
    dates_301 = [(t_start_full + timedelta(minutes=m)).strftime("%Y-%m-%d") for m in range(301)]
    t_all = np.arange(0, 301, 1, dtype=float)
    h_astro = np.round(harmonic_peak_locked(t_all, H0=H0_eff, A=A_eff, T_half=KSC_T_HALF), 2)

    latest_sensor_dt_str = "-"
    extra_sensor_info = ""
    if df_clean is not None and not df_clean.empty:
        df_proc = df_clean.copy()
        df_proc["wl_adj"] = df_proc["wl_m"] + datum_offset
        last_all_row = df_proc.iloc[-1]
        latest_sensor_dt_str = last_all_row["dt"].strftime("%Y-%m-%d %H:%M")
        if "battery_vdc" in df_proc.columns and pd.notna(last_all_row.get("battery_vdc")):
            extra_sensor_info = f" | แบตเตอรี่ {float(last_all_row['battery_vdc']):.2f} VDC"
    else:
        df_proc = pd.DataFrame(columns=["dt", "wl_m", "wl_adj"])

    # กรองข้อมูลในกรอบรอบปัจจุบัน (นาทีที่ 0 - 300)
    win_300 = df_proc[(df_proc["dt"] >= t_start_full) & (df_proc["dt"] <= t_peak_full)].copy()
    if not win_300.empty:
        win_300["min_idx"] = ((win_300["dt"] - t_start_full).dt.total_seconds() / 60.0).round().astype(int)
        win_300 = (
            win_300[(win_300["min_idx"] >= 0) & (win_300["min_idx"] <= 300)]
            .sort_values("dt")
            .drop_duplicates("min_idx", keep="last")
            .reset_index(drop=True)
        )

    # เก็บข้อมูลจริงทั้งหมด 0-300 ไว้สำหรับปุ่ม Toggle เฉพาะโหมดเจ้าหน้าที่
    actual_all_map = (
        {str(int(m)): round(float(v), 2) for m, v in zip(win_300["min_idx"], win_300["wl_adj"])}
        if not win_300.empty
        else {}
    )

    # กติกาข้อ 1 & 2: คัดเฉพาะข้อมูลช่วง 0-180 เท่านั้นสำหรับแสดงผลทั่วไปและคำนวณพยากรณ์
    win_0_180 = win_300[win_300["min_idx"] <= 180].copy() if not win_300.empty else pd.DataFrame()
    actual_map_0_180 = (
        {str(int(m)): round(float(v), 2) for m, v in zip(win_0_180["min_idx"], win_0_180["wl_adj"])}
        if not win_0_180.empty
        else {}
    )

    # กติกาข้อ 4: ตรวจสอบว่าข้อมูลช่วง 0-180 ขาดเกิน 30 นาทีหรือไม่
    ref_eval_dt = now_th if target_date_str == now_th.strftime("%Y-%m-%d") else t_180_full
    is_gap_exceeded, gap_minutes, gap_reason = evaluate_data_gap_0_180(
        win_0_180, t_start_full, ref_eval_dt, max_gap_min=MAX_DATA_GAP_MINUTES
    )

    # ตรวจสอบผลพยากรณ์ที่ล็อกไว้แล้วสำหรับรอบเดิม (round_id)
    round_id = f"{KSC_STATION_KEY}_{target_date_str}_R{peak_round}_{peak_hhmm}"
    prev_locked = None
    if (
        isinstance(existing_published_station, dict)
        and existing_published_station.get("round_id") == round_id
        and not existing_published_station.get("forecast_suspended", True)
    ):
        prev_locked = existing_published_station

    # กติกาข้อ 2: อนุญาตให้อัปเดตเส้นพยากรณ์ใหม่เฉพาะเมื่อข้อมูลช่วง 0-180 เปลี่ยนแปลงเท่านั้น
    prev_actual_0_180 = prev_locked.get("actual_map", {}) if prev_locked else {}
    has_new_0_180_data = actual_map_0_180 != prev_actual_0_180

    if not is_gap_exceeded and not win_0_180.empty:
        if prev_locked is not None and not has_new_0_180_data:
            reused = dict(prev_locked)
            reused["published_at"] = f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {source_desc}"
            reused["latest_sensor_dt_str"] = latest_sensor_dt_str
            reused["actual_all_map"] = actual_all_map
            return reused

        t_obs = win_0_180["min_idx"].values.astype(float)
        h_obs = win_0_180["wl_adj"].values.astype(float)

        t_anchor = float(t_obs[-1])
        h_anchor = float(h_obs[-1])
        t_last_obs = int(t_obs[-1])
        h_last_obs = float(h_obs[-1])

        # ลากเส้นพยากรณ์ต่อจากจุดอ้างอิงสุดท้ายในช่วง 0-180 ไปจนถึงนาทีที่ 300
        start_fc_min = int(round(t_anchor))
        t_fc = np.arange(start_fc_min, 301, 1, dtype=float)
        h_fc = np.round(harmonic_anchored(t_fc, t_anchor, h_anchor, A_eff, KSC_T_HALF), 2)
        h_curve_all = np.round(harmonic_anchored(t_all, t_anchor, h_anchor, A_eff, KSC_T_HALF), 2)

        predicted_peak = float(np.max(h_fc))
        astro_at_anchor = float(harmonic_peak_locked(t_anchor, H0_eff, A_eff, KSC_T_HALF))
        surge_offset = float(h_anchor - astro_at_anchor)
        forecast_map = {str(int(m)): float(v) for m, v in zip(t_fc, h_fc)}

        breach_warn_time = None
        breach_crit_time = None
        for m_val, h_val in zip(t_fc, h_fc):
            if breach_warn_time is None and h_val >= warn_eff:
                breach_warn_time = full_times_301[int(m_val)]
            if breach_crit_time is None and h_val >= crit_eff:
                breach_crit_time = full_times_301[int(m_val)]

        if predicted_peak >= crit_eff:
            alert_type = "critical"
            crit_note = f" (เริ่มเกินเกณฑ์วิกฤตเวลา {format_thai_time(breach_crit_time)})" if breach_crit_time else ""
            alert_msg = f"🚨 เตือนภัยระดับวิกฤต (เกาะสีชัง)! คาดการณ์ระดับน้ำสูงสุด {predicted_peak:.2f} ม. เวลา {format_thai_time(peak_hhmm)}{crit_note}"
        elif predicted_peak >= warn_eff:
            alert_type = "warning"
            warn_note = f" (เริ่มเกินเกณฑ์เฝ้าระวังเวลา {format_thai_time(breach_warn_time)})" if breach_warn_time else ""
            alert_msg = f"⚠️ เฝ้าระวังน้ำทะเลหนุน (เกาะสีชัง)! คาดการณ์ระดับน้ำสูงสุด {predicted_peak:.2f} ม. เวลา {format_thai_time(peak_hhmm)}{warn_note}"
        else:
            alert_type = "normal"
            alert_msg = f"✅ สถานการณ์ปกติ (เกาะสีชัง) คาดการณ์ระดับน้ำสูงสุด {predicted_peak:.2f} ม. เวลา {format_thai_time(peak_hhmm)} (ต่ำกว่าเกณฑ์เฝ้าระวัง {warn_eff:.2f} ม.)"

        return {
            "round_id": round_id,
            "station_key": KSC_STATION_KEY,
            "station_title": KSC_STATION_TITLE,
            "published_at": f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {source_desc}",
            "date_label": target_date_str,
            "thai_date_label": thai_date_display,
            "peak_round": peak_round,
            "total_rounds": total_rounds,
            "cycle_window_str": cycle_window_str,
            "latest_sensor_dt_str": latest_sensor_dt_str,
            "forecast_suspended": False,
            "gap_minutes": round(gap_minutes, 1),
            "gap_reason": gap_reason,
            "anchor_min": start_fc_min,
            "anchor_val": round(float(h_anchor), 2),
            "warn_level": round(warn_eff, 2),
            "crit_level": round(crit_eff, 2),
            "predicted_peak": round(predicted_peak, 2),
            "time_peak_display": format_thai_time(peak_hhmm),
            "m1_label": f"ระดับน้ำจริงล่าสุดช่วง 0–180 (นาทีที่ {t_last_obs})",
            "m1_val": f"{h_last_obs:.2f} ม.",
            "m1_sub": f"เวลา {format_thai_time(full_times_301[t_last_obs])}{extra_sensor_info}",
            "m2_label": f"พยากรณ์ระดับน้ำสูงสุด ({peak_hhmm} น.)",
            "m2_val": f"{predicted_peak:.2f} ม.",
            "m2_sub": f"อ้างอิงข้อมูลถึงนาทีที่ {t_last_obs} (อัปเดตเฉพาะช่วง 0–180)",
            "m3_label": "มวลน้ำหนุนส่วนเพิ่ม (Surge Offset)",
            "m3_val": f"{surge_offset:+.2f} ม.",
            "m3_sub": f"เทียบฐานดาราศาสตร์ {astro_at_anchor:.2f} ม.",
            "m4_label": "เกณฑ์วิกฤต (Critical)",
            "m4_val": f"{crit_eff:.2f} ม.",
            "m4_sub": f"เฝ้าระวัง {warn_eff:.2f} ม.",
            "alert_type": alert_type,
            "alert_msg": alert_msg,
            "chart_title": f"{KSC_STATION_TITLE} | {full_times_301[0]} -> Peak {peak_hhmm} ({thai_date_display})",
            "y_title": KSC_Y_TITLE,
            "harmonic_astro_vals": h_astro.tolist(),
            "harmonic_vals": h_curve_all.tolist(),
            "actual_map": actual_map_0_180,
            "actual_all_map": actual_all_map,
            "forecast_map": forecast_map,
            "dates_301": dates_301,
            "times_301": full_times_301,
        }

    # กติกาข้อ 4: ข้อมูลขาดเกิน 30 นาที (หรือยังไม่มีข้อมูลช่วง 0-180) -> งดพยากรณ์
    if df_proc is not None and not df_proc.empty:
        last_row = df_proc.iloc[-1]
        last_wl = float(last_row["wl_adj"])
        last_t_str = last_row["dt"].strftime("%H:%M")
        m1_label = f"ระดับน้ำจริงล่าสุดในระบบ ({last_t_str} น.)"
        m1_val = f"{last_wl:.2f} ม."
        m1_sub = f"กรอบรอบ {cycle_window_str}{extra_sensor_info}"
    else:
        m1_label = "สถานะข้อมูลหัววัด"
        m1_val = "รอข้อมูลสด"
        m1_sub = f"กรอบรอบ {cycle_window_str}"

    alert_msg = (
        f"⏸️ งดการพยากรณ์ชั่วคราว (เกาะสีชัง) — ข้อมูลตรวจวัดช่วงนาทีที่ 0–180 ขาดหายเกิน 30 นาที "
        f"({gap_reason}) ระบบกำลังรอข้อมูลใหม่จนกว่าข้อมูลจะขาดไม่เกิน 30 นาที"
    )

    return {
        "round_id": round_id,
        "station_key": KSC_STATION_KEY,
        "station_title": KSC_STATION_TITLE,
        "published_at": f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {source_desc}",
        "date_label": target_date_str,
        "thai_date_label": thai_date_display,
        "peak_round": peak_round,
        "total_rounds": total_rounds,
        "cycle_window_str": cycle_window_str,
        "latest_sensor_dt_str": latest_sensor_dt_str,
        "forecast_suspended": True,
        "gap_minutes": round(gap_minutes, 1),
        "gap_reason": gap_reason,
        "anchor_min": None,
        "anchor_val": None,
        "warn_level": round(warn_eff, 2),
        "crit_level": round(crit_eff, 2),
        "predicted_peak": None,
        "time_peak_display": format_thai_time(peak_hhmm),
        "m1_label": m1_label,
        "m1_val": m1_val,
        "m1_sub": m1_sub,
        "m2_label": f"พยากรณ์ระดับน้ำสูงสุด ({peak_hhmm} น.)",
        "m2_val": "งดพยากรณ์",
        "m2_sub": "รอข้อมูลช่วง 0–180 ขาด ≤ 30 นาที",
        "m3_label": "สถานะความต่อเนื่องข้อมูล (0–180)",
        "m3_val": f"ขาด {gap_minutes:.0f} นาที",
        "m3_sub": f"เกณฑ์อนุญาตสูงสุดไม่เกิน {int(MAX_DATA_GAP_MINUTES)} นาที",
        "m4_label": "เกณฑ์วิกฤต (Critical)",
        "m4_val": f"{crit_eff:.2f} ม.",
        "m4_sub": f"เฝ้าระวัง {warn_eff:.2f} ม.",
        "alert_type": "suspended",
        "alert_msg": alert_msg,
        "chart_title": f"{KSC_STATION_TITLE} | {full_times_301[0]} -> Peak {peak_hhmm} ({thai_date_display})",
        "y_title": KSC_Y_TITLE,
        "harmonic_astro_vals": h_astro.tolist(),
        "harmonic_vals": h_astro.tolist(),
        "actual_map": actual_map_0_180,
        "actual_all_map": actual_all_map,
        "forecast_map": {},
        "dates_301": dates_301,
        "times_301": full_times_301,
    }


# ==============================================================================
# 5. ส่วนแสดงผล Dashboard สถานีเกาะสีชัง
# ==============================================================================
def render_kosichang_dashboard(payload, is_staff=False):
    if not payload:
        st.info("ยังไม่มีข้อมูลพยากรณ์สำหรับสถานีเกาะสีชัง")
        return

    alert_type = payload.get("alert_type", "normal")
    alert_msg = payload.get("alert_msg", "")
    if alert_type == "critical":
        st.error(alert_msg)
    elif alert_type in ("warning", "suspended"):
        st.warning(alert_msg)
    else:
        st.success(alert_msg)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric(payload.get("m1_label", ""), payload.get("m1_val", "-"), payload.get("m1_sub", ""))
    c2.metric(payload.get("m2_label", ""), payload.get("m2_val", "-"), payload.get("m2_sub", ""))
    c3.metric(payload.get("m3_label", ""), payload.get("m3_val", "-"), payload.get("m3_sub", ""))
    c4.metric(payload.get("m4_label", ""), payload.get("m4_val", "-"), payload.get("m4_sub", ""))

    # กติกาข้อ 3: ปุ่มเปิด/ปิด (Toggle) เฉพาะในโหมดเจ้าหน้าที่สำหรับเปิดซ้อนเส้นระดับน้ำจริง
    show_actual_overlay = False
    if is_staff:
        st.markdown("---")
        staff_col1, staff_col2 = st.columns([2, 3])
        with staff_col1:
            show_actual_overlay = st.toggle(
                "🔍 เปิดซ้อนเส้นระดับน้ำจริง (นาทีที่ 181–300) เพื่อตรวจความแม่นยำ",
                value=False,
                key="toggle_ksc_post180_overlay",
                help="แสดงเฉพาะในโหมดเจ้าหน้าที่: เปิดซ้อนเส้นระดับน้ำจริงช่วงนาทีที่ 181–300 เพื่อเปรียบเทียบความแม่นยำกับเส้นพยากรณ์",
            )
        with staff_col2:
            st.caption(
                f"ข้อมูลทั้งหมดในรอบ (0–300): {len(payload.get('actual_all_map', {}))} จุด | "
                f"ช่วงคำนวณพยากรณ์ (0–180): {len(payload.get('actual_map', {}))} จุด | "
                f"ความต่อเนื่อง: {payload.get('gap_reason', '-')}"
            )

    times_301 = payload.get("times_301", [])
    dates_301 = payload.get("dates_301", [])
    astro_vals = payload.get("harmonic_astro_vals", [])
    actual_map = payload.get("actual_map", {})          # ช่วง 0-180
    actual_all_map = payload.get("actual_all_map", {})  # ทั้งหมด 0-300 (ใช้เมื่อเจ้าหน้าที่เปิด Toggle)
    forecast_map = payload.get("forecast_map", {})
    warn_level = float(payload.get("warn_level", KSC_WARN_LEVEL))
    crit_level = float(payload.get("crit_level", KSC_CRIT_LEVEL))
    forecast_suspended = bool(payload.get("forecast_suspended", False))

    if is_staff and show_actual_overlay:
        eval_rows = []
        for m in range(181, 301):
            k = str(m)
            if k in actual_all_map and k in forecast_map:
                act_v = float(actual_all_map[k])
                fc_v = float(forecast_map[k])
                eval_rows.append((m, act_v, fc_v, act_v - fc_v))
        if eval_rows:
            errs = np.array([r[3] for r in eval_rows], dtype=float)
            mae = float(np.mean(np.abs(errs)))
            rmse = float(np.sqrt(np.mean(errs ** 2)))
            max_act_row = max(eval_rows, key=lambda r: r[1])
            peak_err = max_act_row[1] - max_act_row[2]
            st.info(
                f"📊 **ผลการตรวจสอบความแม่นยำ เกาะสีชัง (ช่วงนาทีที่ 181–300 จำนวน {len(eval_rows)} จุด):** "
                f"MAE = **{mae:.3f} ม.** | RMSE = **{rmse:.3f} ม.** | "
                f"ระดับน้ำจริงสูงสุดช่วงตรวจวัด = **{max_act_row[1]:.2f} ม.** (เวลา {times_301[max_act_row[0]]} น.) "
                f"เทียบพยากรณ์ {max_act_row[2]:.2f} ม. (ส่วนต่าง **{peak_err:+.2f} ม.**)"
            )
        else:
            st.info("ℹ️ ยังไม่มีข้อมูลตรวจวัดจริงในช่วงนาทีที่ 181–300 สำหรับรอบนี้")

    chart_records = []
    for m in range(min(301, len(times_301))):
        k = str(m)
        t_lbl = times_301[m]
        if m < len(astro_vals):
            chart_records.append(
                {
                    "minute": m,
                    "time_str": t_lbl,
                    "series": "ฐานดาราศาสตร์ (อ้างอิง)",
                    "level_m": float(astro_vals[m]),
                }
            )
        if k in actual_map:
            chart_records.append(
                {
                    "minute": m,
                    "time_str": t_lbl,
                    "series": "ระดับน้ำจริง (ช่วง 0–180)",
                    "level_m": float(actual_map[k]),
                }
            )
        if not forecast_suspended and k in forecast_map:
            chart_records.append(
                {
                    "minute": m,
                    "time_str": t_lbl,
                    "series": "ระดับน้ำพยากรณ์",
                    "level_m": float(forecast_map[k]),
                }
            )
        if is_staff and show_actual_overlay and m >= 180 and k in actual_all_map:
            chart_records.append(
                {
                    "minute": m,
                    "time_str": t_lbl,
                    "series": "ระดับน้ำจริง (ตรวจวัด 181–300 | เจ้าหน้าที่)",
                    "level_m": float(actual_all_map[k]),
                }
            )

    df_chart = pd.DataFrame(chart_records)
    if not df_chart.empty:
        y_min = max(0.0, float(df_chart["level_m"].min()) - 0.25)
        y_max = max(crit_level + 0.20, float(df_chart["level_m"].max()) + 0.25)

        domain_series = [
            "ระดับน้ำจริง (ช่วง 0–180)",
            "ระดับน้ำพยากรณ์",
            "ฐานดาราศาสตร์ (อ้างอิง)",
        ]
        range_colors = ["#0284C7", "#DC2626", "#94A3B8"]
        if is_staff and show_actual_overlay:
            domain_series.append("ระดับน้ำจริง (ตรวจวัด 181–300 | เจ้าหน้าที่)")
            range_colors.append("#7C3AED")

        tick_mins = list(range(0, 301, 30))

        base_line = (
            alt.Chart(df_chart)
            .mark_line(strokeWidth=2.6)
            .encode(
                x=alt.X(
                    "minute:Q",
                    title="เวลา (ทุก 30 นาที | นาทีที่ 0–300)",
                    scale=alt.Scale(domain=[0, 300]),
                    axis=alt.Axis(
                        values=tick_mins,
                        labelExpr="datum.value == 0 ? '"
                        + times_301[0]
                        + "' : datum.value == 180 ? '"
                        + times_301[180]
                        + "' : datum.value == 300 ? '"
                        + times_301[300]
                        + "' : datum.value + ' น.'",
                    ),
                ),
                y=alt.Y(
                    "level_m:Q",
                    title=payload.get("y_title", KSC_Y_TITLE),
                    scale=alt.Scale(domain=[y_min, y_max]),
                ),
                color=alt.Color(
                    "series:N",
                    title="ชุดข้อมูล",
                    scale=alt.Scale(domain=domain_series, range=range_colors),
                    legend=alt.Legend(orient="bottom", direction="horizontal"),
                ),
                strokeDash=alt.condition(
                    alt.datum.series == "ฐานดาราศาสตร์ (อ้างอิง)",
                    alt.value([5, 5]),
                    alt.value([1, 0]),
                ),
                tooltip=[
                    alt.Tooltip("minute:Q", title="นาทีที่"),
                    alt.Tooltip("time_str:N", title="เวลา"),
                    alt.Tooltip("series:N", title="ประเภท"),
                    alt.Tooltip("level_m:Q", title="ระดับน้ำ (ม.)", format=".2f"),
                ],
            )
        )

        df_pts = df_chart[df_chart["series"].str.startswith("ระดับน้ำจริง")]
        pts_layer = (
            alt.Chart(df_pts)
            .mark_point(filled=True, size=48)
            .encode(
                x="minute:Q",
                y="level_m:Q",
                color=alt.Color("series:N", scale=alt.Scale(domain=domain_series, range=range_colors)),
                tooltip=[
                    alt.Tooltip("minute:Q", title="นาทีที่"),
                    alt.Tooltip("time_str:N", title="เวลา"),
                    alt.Tooltip("series:N", title="ประเภท"),
                    alt.Tooltip("level_m:Q", title="ระดับน้ำ (ม.)", format=".2f"),
                ],
            )
        )

        rule_warn = (
            alt.Chart(pd.DataFrame([{"y": warn_level}]))
            .mark_rule(color="#F59E0B", strokeDash=[4, 4], strokeWidth=1.6)
            .encode(y="y:Q")
        )
        rule_crit = (
            alt.Chart(pd.DataFrame([{"y": crit_level}]))
            .mark_rule(color="#B91C1C", strokeDash=[4, 4], strokeWidth=1.6)
            .encode(y="y:Q")
        )
        rule_180 = (
            alt.Chart(pd.DataFrame([{"x": 180}]))
            .mark_rule(color="#475569", strokeDash=[3, 3], strokeWidth=1.4)
            .encode(x="x:Q")
        )

        chart = (
            (base_line + pts_layer + rule_warn + rule_crit + rule_180)
            .properties(title=payload.get("chart_title", ""), height=430)
            .interactive()
        )
        st.altair_chart(chart, use_container_width=True)
        st.caption(
            f"เส้นประแนวตั้งที่นาทีที่ 180 ({times_301[180]} น.) คือจุดสิ้นสุดการรับข้อมูลจริงเพื่อคำนวณพยากรณ์ "
            f"| เส้นประสีส้ม: เกณฑ์เฝ้าระวัง {warn_level:.2f} ม. | เส้นประสีแดงเข้ม: เกณฑ์วิกฤต {crit_level:.2f} ม."
        )

    with st.expander("📋 ตารางข้อมูลเปรียบเทียบรายนาที สถานีเกาะสีชัง (นาทีที่ 0–300)", expanded=False):
        table_rows = []
        for m in range(min(301, len(times_301))):
            k = str(m)
            act_0_180 = actual_map.get(k, None)
            fc_val = None if forecast_suspended else forecast_map.get(k, None)
            astro_val = float(astro_vals[m]) if m < len(astro_vals) else None

            ref_level = fc_val if fc_val is not None else act_0_180
            if ref_level is None:
                status_txt = "งดพยากรณ์" if forecast_suspended else "-"
            elif ref_level >= crit_level:
                status_txt = "วิกฤต"
            elif ref_level >= warn_level:
                status_txt = "เฝ้าระวัง"
            else:
                status_txt = "ปกติ"

            row_dict = {
                "นาทีที่": m,
                "วันที่": dates_301[m] if m < len(dates_301) else "",
                "เวลา": times_301[m],
                "ระดับน้ำจริง 0–180 (ม.)": act_0_180,
                "ระดับน้ำพยากรณ์ (ม.)": fc_val,
                "ฐานดาราศาสตร์ (ม.)": astro_val,
                "สถานะ": status_txt,
            }

            if is_staff and show_actual_overlay:
                act_post = actual_all_map.get(k, None) if m >= 181 else None
                err_post = (
                    round(act_post - fc_val, 2)
                    if (act_post is not None and fc_val is not None)
                    else None
                )
                row_dict["ระดับน้ำจริง 181–300 [เจ้าหน้าที่] (ม.)"] = act_post
                row_dict["คลาดเคลื่อน จริง-พยากรณ์ (ม.)"] = err_post

            table_rows.append(row_dict)

        df_table = pd.DataFrame(table_rows)

        def highlight_status(row):
            st_val = row.get("สถานะ", "")
            if st_val == "วิกฤต":
                return ["background-color: #FEE2E2"] * len(row)
            if st_val == "เฝ้าระวัง":
                return ["background-color: #FEF3C7"] * len(row)
            return [""] * len(row)

        st.dataframe(df_table.style.apply(highlight_status, axis=1), use_container_width=True, height=360)
        csv_bytes = df_table.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="⬇️ ดาวน์โหลดตารางรายนาที เกาะสีชัง (.csv)",
            data=csv_bytes,
            file_name=f"kosichang_tide_forecast_{payload.get('date_label', '')}.csv",
            mime="text/csv",
            key="dl_kosichang_csv",
        )

    st.caption(f"อัปเดตล่าสุด: {payload.get('published_at', '-')} | กรอบเวลารอบ: {payload.get('cycle_window_str', '-')}")


# ==============================================================================
# 6. Main App เฉพาะสถานีเกาะสีชัง & โหมดเจ้าหน้าที่ (Sidebar)
# ==============================================================================
def main():
    st.title("🏝️ ระบบพยากรณ์ระดับน้ำทะเลหนุน สถานีเกาะสีชัง (เกาะขามใหญ่)")
    st.caption(
        "กติกาประมวลผล: รับข้อมูลจริงช่วงนาทีที่ 0–180 เพื่อคำนวณพยากรณ์ | คงเส้นพยากรณ์หลังนาทีที่ 180 | "
        "งดพยากรณ์อัตโนมัติหากข้อมูลช่วง 0–180 ขาดหายเกิน 30 นาที"
    )

    if "staff_authenticated" not in st.session_state:
        st.session_state.staff_authenticated = False

    ksc_cfg = load_ksc_config(KSC_CONFIG_FILE)
    df_tide = load_tide_table(TIDE_TABLE_FILE)
    existing_ksc_payload = get_published_ksc_payload()

    with st.sidebar:
        st.header("🔐 โหมดเจ้าหน้าที่ (เกาะสีชัง)")
        staff_pass_secret = get_secret_safe("STAFF_PASSWORD", "chonburi2026")
        if not st.session_state.staff_authenticated:
            pwd_in = st.text_input("รหัสผ่านเจ้าหน้าที่", type="password")
            if st.button("เข้าสู่โหมดเจ้าหน้าที่", use_container_width=True):
                if pwd_in == staff_pass_secret:
                    st.session_state.staff_authenticated = True
                    st.rerun()
                else:
                    st.error("รหัสผ่านไม่ถูกต้อง")
        else:
            st.success("เข้าสู่ระบบเจ้าหน้าที่แล้ว")
            if st.button("ออกจากโหมดเจ้าหน้าที่", use_container_width=True):
                st.session_state.staff_authenticated = False
                st.rerun()

            st.markdown("---")
            st.subheader("⚙️ ตั้งค่า API สถานีเกาะสีชัง")
            new_graph_url = st.text_input("URL API ราย 5 นาที (/graph/30)", value=ksc_cfg.get("graph_url", ""))
            new_detail_url = st.text_input("URL API จุดล่าสุด (/detail/29)", value=ksc_cfg.get("detail_url", ""))
            new_api_token = st.text_input("API Token (ถ้ามี)", value=ksc_cfg.get("api_token", ""), type="password")
            if st.button("💾 บันทึกการตั้งค่า API", use_container_width=True):
                ksc_cfg["graph_url"] = new_graph_url.strip()
                ksc_cfg["detail_url"] = new_detail_url.strip()
                ksc_cfg["api_token"] = new_api_token.strip()
                save_ksc_config(ksc_cfg, KSC_CONFIG_FILE)
                st.cache_data.clear()
                st.success("บันทึกการตั้งค่า API เกาะสีชังเรียบร้อยแล้ว")

            st.markdown("---")
            st.subheader("📤 อัปโหลดไฟล์ข้อมูลสำรอง (เกาะสีชัง)")
            up_file = st.file_uploader("ไฟล์ CSV หรือ Excel", type=["csv", "xlsx"])
            if up_file is not None and st.button("ประมวลผลและเผยแพร่ไฟล์นี้", use_container_width=True):
                df_up_raw = pd.read_excel(up_file) if up_file.name.endswith(".xlsx") else pd.read_csv(up_file)
                df_up = normalize_uploaded_ksc_df(df_up_raw)
                p_up = build_kosichang_forecast_payload(
                    df_clean=df_up,
                    df_tide_table=df_tide,
                    source_desc=f"ไฟล์อัปโหลด ({up_file.name})",
                    existing_published_station=existing_ksc_payload,
                )
                ok, msg = save_published_ksc_forecast(p_up, force_github=True)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.warning(msg)

    # ดึงข้อมูลสดจาก API เกาะสีชังอัตโนมัติ (หากเซิร์ฟเวอร์เชื่อมต่อตรงไม่ได้ จะใช้ผลพยากรณ์ล่าสุดจาก published_forecast.json)
    try:
        df_ksc_raw, ksc_src = fetch_kosichang_api_raw_df(
            graph_url=ksc_cfg.get("graph_url", DEFAULT_KSC_GRAPH_URL),
            detail_url=ksc_cfg.get("detail_url", DEFAULT_KSC_DETAIL_URL),
            api_token=ksc_cfg.get("api_token", ""),
        )
        ksc_payload = build_kosichang_forecast_payload(
            df_clean=df_ksc_raw,
            df_tide_table=df_tide,
            source_desc=ksc_src,
            existing_published_station=existing_ksc_payload,
        )
        save_published_ksc_forecast(ksc_payload, force_github=False)
    except Exception as e:
        if existing_ksc_payload is not None:
            ksc_payload = existing_ksc_payload
        else:
            ksc_payload = build_kosichang_forecast_payload(
                df_clean=pd.DataFrame(),
                df_tide_table=df_tide,
                source_desc=f"รอการเชื่อมต่อ API ({e})",
            )

    render_kosichang_dashboard(ksc_payload, is_staff=st.session_state.staff_authenticated)


if __name__ == "__main__":
    main()
