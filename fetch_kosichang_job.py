import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

TZ_TH = timezone(timedelta(hours=7))
GRAPH_URL = "http://203.147.59.19:3002/api/stations/29/graph/30"
DETAIL_URL = "http://203.147.59.19:3002/api/stations/detail/29"
PUBLISH_FILE = "published_forecast.json"
TIDE_TABLE_FILE = "tide_table.csv"

THAI_MONTHS_SHORT = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]


def now_thailand():
    return datetime.now(TZ_TH).replace(tzinfo=None)


def format_thai_date(iso_date_str):
    dt = datetime.strptime(str(iso_date_str).strip()[:10], "%Y-%m-%d")
    return f"{dt.day} {THAI_MONTHS_SHORT[dt.month]} {dt.year + 543}"


def format_thai_time(time_str):
    t_clean = str(time_str).strip()
    return t_clean if t_clean.endswith("น.") else f"{t_clean} น."


def harmonic_peak_locked(t, H0=1.85, A=0.80, T_half=360.0):
    return H0 + A * np.cos(np.pi * (t - 300.0) / T_half)


def harmonic_anchored(t, t_anchor, h_anchor, A_base=0.80, T_half=360.0):
    return h_anchor + A_base * (
        np.cos(np.pi * (t - 300.0) / T_half) - np.cos(np.pi * (t_anchor - 300.0) / T_half)
    )


def fetch_kosichang_df():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TideForecastBot/2.0",
        "Accept": "application/json",
    }
    try:
        req = urllib.request.Request(GRAPH_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        if payload.get("status") and isinstance(payload.get("data"), list):
            wl_df, bat_df = None, None
            for item in payload["data"]:
                name = str(item.get("name", ""))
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
            if wl_df is not None:
                wl_df = wl_df.merge(bat_df, on="label", how="left") if bat_df is not None else wl_df.assign(battery_vdc=np.nan)
                wl_df["dt"] = pd.to_datetime(wl_df["label"], errors="coerce")
                wl_df["wl_m"] = pd.to_numeric(wl_df["wl_m"], errors="coerce")
                wl_df = wl_df[wl_df["dt"].notna() & wl_df["wl_m"].notna()].sort_values("dt").reset_index(drop=True)
                if not wl_df.empty:
                    return wl_df, "API ราย 5 นาที (/graph/30)"
    except Exception as e:
        print(f"Warning /graph/30 failed: {e}")

    req2 = urllib.request.Request(DETAIL_URL, headers=headers)
    with urllib.request.urlopen(req2, timeout=25) as resp2:
        p2 = json.loads(resp2.read().decode("utf-8", errors="replace"))
    params = p2.get("data", {}).get("sensors", [{}])[0].get("parameters", [])
    wl_val, dt_str, bat_val = None, None, np.nan
    for prm in params:
        pname = str(prm.get("parameter_disp_name", ""))
        if prm.get("id") == 52 or "ระดับน้ำ" in pname:
            wl_val = float(prm["data"])
            dt_str = prm["date"]
        elif prm.get("id") == 51 or "แบตเตอรี่" in pname:
            bat_val = float(prm["data"])
    if wl_val is not None and dt_str:
        return pd.DataFrame([{"dt": pd.to_datetime(dt_str), "wl_m": wl_val, "battery_vdc": bat_val}]), "API จุดล่าสุด (/detail/29)"
    raise RuntimeError("ไม่สามารถอ่านค่าระดับน้ำจาก API เกาะสีชังได้")


def get_today_peak(today_str, now_dt):
    if not os.path.exists(TIDE_TABLE_FILE):
        return "11:50", 1, 1
    df_t = pd.read_csv(TIDE_TABLE_FILE, encoding="utf-8-sig")
    df_t.columns = df_t.columns.str.strip()
    df_t["date_norm"] = pd.to_datetime(df_t["date"], dayfirst=True, errors="coerce").dt.strftime("%Y-%m-%d")
    day_rows = df_t[df_t["date_norm"] == today_str].reset_index(drop=True)
    if day_rows.empty:
        return "11:50", 1, 1
    total_rounds = len(day_rows)
    for idx, row in day_rows.iterrows():
        pt = str(row["peak_time"]).strip()[:5]
        pk_dt = datetime.strptime(f"{today_str} {pt}", "%Y-%m-%d %H:%M")
        if (pk_dt - timedelta(minutes=360)) <= now_dt <= (pk_dt + timedelta(minutes=45)):
            return pt, idx + 1, total_rounds
    for idx, row in day_rows.iterrows():
        pt = str(row["peak_time"]).strip()[:5]
        pk_dt = datetime.strptime(f"{today_str} {pt}", "%Y-%m-%d %H:%M")
        if pk_dt >= now_dt:
            return pt, idx + 1, total_rounds
    return str(day_rows.iloc[-1]["peak_time"]).strip()[:5], total_rounds, total_rounds


def main():
    now_th = now_thailand()
    today_str = now_th.strftime("%Y-%m-%d")
    thai_date = format_thai_date(today_str)
    df_clean, src_desc = fetch_kosichang_df()
    peak_hhmm, peak_round, total_rounds = get_today_peak(today_str, now_th)

    H0_base, T_half = 1.85, 360.0
    A_eff = 0.36 if (total_rounds >= 2 and peak_round >= 2) else 0.80
    warn_level, crit_level = 4.15, 4.35

    t_peak_full = datetime.strptime(f"{today_str} {peak_hhmm}", "%Y-%m-%d %H:%M")
    t_start_full = t_peak_full - timedelta(minutes=300)
    full_times_301 = [(t_start_full + timedelta(minutes=m)).strftime("%H:%M") for m in range(301)]
    dates_301 = [(t_start_full + timedelta(minutes=m)).strftime("%Y-%m-%d") for m in range(301)]
    t_all = np.arange(0, 301, 1, dtype=float)
    h_astro = np.round(harmonic_peak_locked(t_all, H0=H0_base, A=A_eff, T_half=T_half), 2)

    win_df = df_clean[(df_clean["dt"] >= t_start_full) & (df_clean["dt"] <= t_peak_full)].copy()
    win_df["min_idx"] = ((win_df["dt"] - t_start_full).dt.total_seconds() / 60.0).round().astype(int)
    win_cut = win_df[(win_df["min_idx"] >= 0) & (win_df["min_idx"] <= 180)].drop_duplicates("min_idx", keep="last").sort_values("min_idx")

    has_live = not win_cut.empty
    if has_live:
        t_obs = win_cut["min_idx"].values.astype(float)
        h_obs = win_cut["wl_m"].values.astype(float)
        t_last, h_last = float(t_obs[-1]), float(h_obs[-1])
        t_fc = np.arange(int(t_last), 301, 1, dtype=float)
        h_fc = np.round(harmonic_anchored(t_fc, t_last, h_last, A_eff, T_half), 2)
        h_curve_all = np.round(harmonic_anchored(t_all, t_last, h_last, A_eff, T_half), 2)
        predicted_peak = float(h_fc[-1])
        surge_offset = h_last - float(harmonic_peak_locked(t_last, H0_base, A_eff, T_half))
        delay_minutes = max(0, 180 - int(t_last))
        actual_map = {str(int(m)): float(v) for m, v in zip(t_obs, h_obs)}
        forecast_map = {str(int(m)): float(v) for m, v in zip(t_fc, h_fc)}
        m1_label = f"ระดับน้ำจริงล่าสุด (นาทีที่ {int(t_last)})"
        m1_val = f"{h_last:.2f} ม."
        m1_sub = f"เวลา {format_thai_time(full_times_301[int(t_last)])}"
        m3_val = f"{surge_offset:+.2f} ม."
        m3_sub = f"เทียบฐานดาราศาสตร์ {harmonic_peak_locked(t_last, H0_base, A_eff, T_half):.2f} ม."
    else:
        t_fc, h_fc, h_curve_all = t_all, h_astro, h_astro
        predicted_peak = float(np.round(H0_base + A_eff, 2))
        delay_minutes = 0
        actual_map = {}
        forecast_map = {str(int(m)): float(h_astro[m]) for m in range(301)}
        latest_row = df_clean.iloc[-1]
        m1_label = "ระดับน้ำล่าสุดใน API (นอกกรอบรอบ)"
        m1_val = f"{float(latest_row['wl_m']):.2f} ม."
        m1_sub = f"เวลา {latest_row['dt'].strftime('%Y-%m-%d %H:%M')}"
        m3_val = "+0.00 ม."
        m3_sub = f"เทียบฐานดาราศาสตร์ {predicted_peak:.2f} ม."

    alert_type = "critical" if predicted_peak >= crit_level else ("warning" if predicted_peak >= warn_level else "normal")
    alert_msg = f"คาดการณ์ระดับน้ำสูงสุดเกาะสีชัง {predicted_peak:.2f} ม. ({format_thai_time(peak_hhmm)})"

    all_data = {}
    if os.path.exists(PUBLISH_FILE):
        with open(PUBLISH_FILE, "r", encoding="utf-8") as f:
            all_data = json.load(f)

    all_data["kosichang"] = {
        "published_at": f"{now_th.strftime('%Y-%m-%d %H:%M:%S')} | {src_desc} (GitHub Actions)",
        "date_label": today_str,
        "thai_date_label": thai_date,
        "has_live_data": has_live,
        "api_configured": True,
        "cycle_window_str": f"{t_start_full.strftime('%H:%M')} - {t_peak_full.strftime('%H:%M')} น.",
        "latest_sensor_dt_str": df_clean["dt"].max().strftime("%Y-%m-%d %H:%M"),
        "decimals": 2,
        "warn_level": warn_level,
        "crit_level": crit_level,
        "predicted_peak": predicted_peak,
        "time_peak_display": format_thai_time(peak_hhmm),
        "delay_minutes": delay_minutes,
        "delay_gap_start": int(t_obs[-1]) if (has_live and delay_minutes > 0) else None,
        "delay_gap_end": 180 if (has_live and delay_minutes > 0) else None,
        "nowcast_180": float(np.round(harmonic_anchored(180.0, t_obs[-1], h_obs[-1], A_eff, T_half), 2)) if (has_live and delay_minutes > 0) else None,
        "time_180_str": format_thai_time(full_times_301[180]),
        "m1_label": m1_label,
        "m1_val": m1_val,
        "m1_sub": m1_sub,
        "m2_label": f"พยากรณ์ระดับน้ำสูงสุด ({peak_hhmm} น.)",
        "m2_val": f"{predicted_peak:.2f} ม.",
        "m2_sub": f"วันที่ {thai_date} (รอบที่ {peak_round})",
        "m3_label": "มวลน้ำหนุนส่วนเพิ่ม (Surge Offset)",
        "m3_val": m3_val,
        "m3_sub": m3_sub,
        "m4_label": "เกณฑ์วิกฤต (Critical)",
        "m4_val": f"{crit_level:.2f} ม.",
        "m4_sub": f"เฝ้าระวัง {warn_level:.2f} ม.",
        "alert_type": alert_type,
        "alert_msg": alert_msg,
        "chart_title": f"Ko Si Chang Tide Surge Forecast | {full_times_301[0]} -> Peak {peak_hhmm}",
        "y_title": "ระดับน้ำ (m MSL)",
        "harmonic_vals": h_curve_all.tolist(),
        "actual_map": actual_map,
        "forecast_map": forecast_map,
        "dates_301": dates_301,
        "times_301": full_times_301,
        "short_times_301": full_times_301,
    }

    with open(PUBLISH_FILE, "w", encoding="utf-8") as f:
        json.dump(all_data, f, ensure_ascii=False, indent=2)
    print("Updated published_forecast.json successfully!")


if __name__ == "__main__":
    main()