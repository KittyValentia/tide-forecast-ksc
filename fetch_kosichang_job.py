import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

PUBLISH_FILE = "published_forecast.json"
TZ_TH = timezone(timedelta(hours=7))

GRAPH_API_URL = os.environ.get(
    "KOSICHANG_API_URL",
    "http://203.147.59.19:3002/api/stations/29/graph/30",
).strip()
DETAIL_API_URL = "http://203.147.59.19:3002/api/stations/detail/29"

THAI_MONTHS_SHORT = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]


def now_thailand():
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


def harmonic_peak_locked(t, H0=1.85, A=0.80, T_half=360.0):
    return H0 + A * np.cos(np.pi * (t - 300.0) / T_half)


def harmonic_anchored(t, t_anchor, h_anchor, A_base=0.80, T_half=360.0):
    return h_anchor + A_base * (
        np.cos(np.pi * (t - 300.0) / T_half) - np.cos(np.pi * (t_anchor - 300.0) / T_half)
    )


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


def load_tide_table(filepath="tide_table.csv"):
    if not os.path.exists(filepath):
        return pd.DataFrame(columns=["date_norm", "peak_round", "peak_time_clean"])
    for enc in ["utf-8-sig", "utf-8", "cp874", "tis-620"]:
        try:
            df_t = pd.read_csv(filepath, encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        df_t = pd.read_csv(filepath, errors="replace")

    df_t.columns = df_t.columns.astype(str).str.strip()
    df_t["date_norm"] = df_t["date"].apply(normalize_date_str_flexible)
    if "peak_round" not in df_t.columns:
        df_t["peak_round"] = df_t.groupby("date_norm").cumcount() + 1
    df_t["peak_time_clean"] = df_t["peak_time"].astype(str).str.strip()
    return df_t


def select_best_tide_round(df_tide_table, target_date_str, reference_dt):
    day_rows = df_tide_table[df_tide_table["date_norm"] == target_date_str]
    if day_rows.empty:
        return "11:10", 1, 1
    total_rounds = len(day_rows)
    for _, row in day_rows.iterrows():
        pt = str(row["peak_time_clean"]).replace("น.", "").strip()[:5]
        peak_full = datetime.strptime(f"{target_date_str} {pt}", "%Y-%m-%d %H:%M")
        start_full = peak_full - timedelta(minutes=300)
        if (start_full - timedelta(minutes=60)) <= reference_dt <= (peak_full + timedelta(minutes=45)):
            return pt, int(row.get("peak_round", 1)), total_rounds
    for _, row in day_rows.iterrows():
        pt = str(row["peak_time_clean"]).replace("น.", "").strip()[:5]
        peak_full = datetime.strptime(f"{target_date_str} {pt}", "%Y-%m-%d %H:%M")
        if peak_full >= reference_dt:
            return pt, int(row.get("peak_round", 1)), total_rounds
    r_last = day_rows.iloc[-1]
    return str(r_last["peak_time_clean"])[:5], int(r_last.get("peak_round", total_rounds)), total_rounds


def fetch_kosichang_timeseries():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TideForecastBot/2.2",
        "Accept": "application/json",
    }
    # 1) เรียก POST /api/stations/29/graph/30
    try:
        post_headers = dict(headers)
        post_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(GRAPH_API_URL, data=b"{}", headers=post_headers, method="POST")
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        if payload.get("status") and isinstance(payload.get("data"), list):
            wl_pts, bat_map = [], {}
            for item in payload["data"]:
                name = str(item.get("name", ""))
                pts = item.get("dataPoints", [])
                if "ระดับน้ำ" in name:
                    wl_pts = pts
                elif "แบตเตอรี่" in name:
                    bat_map = {p["label"]: p["y"] for p in pts if p.get("y") is not None}
            rows = []
            for p in wl_pts:
                if p.get("y") is not None:
                    rows.append({
                        "dt": datetime.strptime(p["label"][:16], "%Y-%m-%d %H:%M"),
                        "wl_m": float(p["y"]),
                        "battery_vdc": float(bat_map[p["label"]]) if p["label"] in bat_map else np.nan,
                    })
            if rows:
                df = pd.DataFrame(rows).sort_values("dt").reset_index(drop=True)
                return df, "ดึงข้อมูลสดจาก API อัตโนมัติ (POST /graph/30)"
    except Exception as e:
        print(f"POST /graph/30 failed: {e}")

    # 2) Fallback: เรียก GET /api/stations/detail/29
    req2 = urllib.request.Request(DETAIL_API_URL, headers=headers, method="GET")
    with urllib.request.urlopen(req2, timeout=25) as resp2:
        p2 = json.loads(resp2.read().decode("utf-8", errors="replace"))
    params = p2.get("data", {}).get("sensors", [{}])[0].get("parameters", [])
    wl_val, bat_val, dt_val = None, np.nan, None
    for prm in params:
        if prm.get("id") == 52 or "ระดับน้ำ" in str(prm.get("parameter_disp_name", "")):
            wl_val = float(prm["data"])
            dt_val = datetime.strptime(str(prm["date"])[:16], "%Y-%m-%d %H:%M")
        elif prm.get("id") == 51 or "แบตเตอรี่" in str(prm.get("parameter_disp_name", "")):
            bat_val = float(prm["data"])
    if wl_val is not None and dt_val is not None:
        df = pd.DataFrame([{"dt": dt_val, "wl_m": wl_val, "battery_vdc": bat_val}])
        return df, "ดึงข้อมูลสดจาก API อัตโนมัติ (GET /detail/29)"
    raise RuntimeError("ไม่พบข้อมูลระดับน้ำจากทั้ง /graph/30 และ /detail/29")


def main():
    now_th = now_thailand()
    today_str = now_th.strftime("%Y-%m-%d")
    thai_date_display = format_thai_date(today_str)

    df_tide = load_tide_table("tide_table.csv")
    df_clean, source_desc = fetch_kosichang_timeseries()

    H0_base, A_base, T_half = 1.85, 0.80, 360.0
    warn_level, crit_level = 4.15, 4.35

    peak_time_hhmm, peak_round, total_rounds = select_best_tide_round(df_tide, today_str, now_th)
    A_eff = 0.36 if (total_rounds >= 2 and peak_round >= 2) else A_base

    t_peak_full = datetime.strptime(f"{today_str} {peak_time_hhmm}", "%Y-%m-%d %H:%M")
    t_start_full = t_peak_full - timedelta(minutes=300)
    cycle_window_str = f"{t_start_full.strftime('%H:%M')} - {t_peak_full.strftime('%H:%M')} น."

    full_times_301 = [(t_start_full + timedelta(minutes=m)).strftime("%H:%M") for m in range(301)]
    dates_301 = [(t_start_full + timedelta(minutes=m)).strftime("%Y-%m-%d") for m in range(301)]

    t_all = np.arange(0, 301, 1, dtype=float)
    h_astro = np.round(harmonic_peak_locked(t_all, H0=H0_base, A=A_eff, T_half=T_half), 2)
    astro_peak = float(np.round(H0_base + A_eff, 2))
    time_peak_display = format_thai_time(peak_time_hhmm)

    latest_bat_str = ""
    if df_clean["battery_vdc"].notna().any():
        latest_bat_str = f" | แบตเตอรี่ {float(df_clean['battery_vdc'].dropna().iloc[-1]):.2f} VDC"

    win_df = df_clean[(df_clean["dt"] >= t_start_full) & (df_clean["dt"] <= t_peak_full)].copy()
    win_df["min_idx"] = ((win_df["dt"] - t_start_full).dt.total_seconds() / 60.0).round().astype(int)
    win_df = win_df[(win_df["min_idx"] >= 0) & (win_df["min_idx"] <= 300)].drop_duplicates(
        subset=["min_idx"], keep="last"
    ).sort_values("min_idx")
    win_cut = win_df[win_df["min_idx"] <= 180].copy()
    if win_cut.empty and not win_df.empty:
        win_cut = win_df[win_df["min_idx"] <= 295].copy()

    has_live_data = len(win_cut) > 0
    latest_sensor_dt_str = df_clean["dt"].max().strftime("%Y-%m-%d %H:%M")

    if has_live_data:
        t_obs = win_cut["min_idx"].values.astype(float)
        h_obs = win_cut["wl_m"].values.astype(float)
        t_last, h_last = float(t_obs[-1]), float(h_obs[-1])

        t_fc = np.arange(int(t_last), 301, 1, dtype=float)
        h_fc = np.round(harmonic_anchored(t_fc, t_last, h_last, A_eff, T_half), 2)
        h_curve_all = np.round(harmonic_anchored(t_all, t_last, h_last, A_eff, T_half), 2)

        predicted_peak = float(h_fc[-1])
        astro_at_anchor = float(harmonic_peak_locked(t_last, H0_base, A_eff, T_half))
        surge_offset = h_last - astro_at_anchor
        time_last_str = format_thai_time(full_times_301[min(int(t_last), 300)])

        delay_minutes = max(0, 180 - int(t_last))
        delay_gap_start = int(t_last) if delay_minutes > 0 else None
        delay_gap_end = 180 if delay_minutes > 0 else None
        nowcast_180 = float(np.round(harmonic_anchored(180.0, t_last, h_last, A_eff, T_half), 2))
        time_180_str = format_thai_time(full_times_301[180])

        m1_label = f"ระดับน้ำจริงล่าสุด (นาทีที่ {int(t_last)})"
        m1_val = f"{h_last:.2f} ม."
        m1_sub = (
            f"เวลา {time_last_str} (ดีเลย์ {delay_minutes} นาที | Nowcast {time_180_str}: {nowcast_180:.2f} ม.)"
            if delay_minutes > 0
            else f"เวลา {time_last_str}{latest_bat_str}"
        )
        m3_val = f"{surge_offset:+.2f} ม."
        m3_sub = f"เทียบฐานดาราศาสตร์ {astro_at_anchor:.2f} ม."
        actual_map = {str(int(m)): float(v) for m, v in zip(t_obs, h_obs)}
        forecast_map = {str(int(m)): float(v) for m, v in zip(t_fc, h_fc)}
        data_status_note = f"{source_desc} (วันที่ {thai_date_display}{latest_bat_str})"
    else:
        t_fc, h_fc, h_curve_all = t_all, h_astro, h_astro
        predicted_peak = astro_peak
        delay_minutes, delay_gap_start, delay_gap_end, nowcast_180 = 0, None, None, None
        time_180_str = format_thai_time(full_times_301[180])
        actual_map = {}
        forecast_map = {str(int(m)): float(h_astro[m]) for m in range(301)}

        last_row = df_clean.iloc[-1]
        m1_label = "ระดับน้ำล่าสุดใน API (นอกกรอบรอบ)"
        m1_val = f"{float(last_row['wl_m']):.2f} ม."
        m1_sub = f"เวลา {last_row['dt'].strftime('%H:%M')} น.{latest_bat_str}"
        m3_val = "+0.00 ม."
        m3_sub = f"เทียบฐานดาราศาสตร์ {astro_peak:.2f} ม."
        data_status_note = f"{source_desc} (ล่าสุดใน API: {latest_sensor_dt_str})"

    breach_crit = t_fc[h_fc >= crit_level]
    breach_warn = t_fc[h_fc >= warn_level]
    if len(breach_crit) > 0:
        b_time = format_thai_time(full_times_301[min(int(breach_crit[0]), 300)])
        alert_type = "critical"
        alert_msg = (
            f"🚨 **แจ้งเตือนระดับวิกฤต (เกาะสีชัง | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"เริ่มแตะเกณฑ์วิกฤต ({crit_level:.2f} ม.) เวลา **{b_time}**"
        )
    elif len(breach_warn) > 0:
        b_time = format_thai_time(full_times_301[min(int(breach_warn[0]), 300)])
        alert_type = "warning"
        alert_msg = (
            f"⚠️ **แจ้งเตือนระดับเฝ้าระวัง (เกาะสีชัง | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"เริ่มแตะเกณฑ์เฝ้าระวัง ({warn_level:.2f} ม.) เวลา **{b_time}**"
        )
    else:
        alert_type = "normal"
        alert_msg = (
            f"✅ **สถานการณ์ปกติ (เกาะสีชัง | {thai_date_display}):** คาดการณ์ระดับน้ำสูงสุด **{predicted_peak:.2f} ม.** ({time_peak_display}) "
            f"ต่ำกว่าเกณฑ์เฝ้าระวัง"
        )

    payload_ksc = {
        "published_at": f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {data_status_note}",
        "date_label": today_str,
        "thai_date_label": thai_date_display,
        "has_live_data": has_live_data,
        "api_configured": True,
        "cycle_window_str": cycle_window_str,
        "latest_sensor_date": today_str,
        "latest_sensor_dt_str": latest_sensor_dt_str,
        "avail_dates": [today_str],
        "decimals": 2,
        "warn_level": warn_level,
        "crit_level": crit_level,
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
        "m2_label": f"พยากรณ์ระดับน้ำสูงสุด ({peak_time_hhmm} น.)",
        "m2_val": f"{predicted_peak:.2f} ม.",
        "m2_sub": f"วันที่ {thai_date_display} (รอบที่ {peak_round})",
        "m3_label": "มวลน้ำหนุนส่วนเพิ่ม (Surge Offset)",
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
        "actual_map": actual_map,
        "forecast_map": forecast_map,
        "dates_301": dates_301,
        "times_301": full_times_301,
        "short_times_301": full_times_301,
    }

    all_data = {}
    if os.path.exists(PUBLISH_FILE):
        try:
            with open(PUBLISH_FILE, "r", encoding="utf-8") as f:
                all_data = json.load(f)
        except Exception:
            all_data = {}

    all_data["kosichang"] = payload_ksc
    with open(PUBLISH_FILE, "w", encoding="utf-8") as f:
        json.dump(all_data, f, ensure_ascii=False, indent=2)
    print(f"Updated {PUBLISH_FILE} at {now_th.strftime('%Y-%m-%d %H:%M:%S')} | {source_desc}")


if __name__ == "__main__":
    main()
