KOSICHANG_GRAPH_URL = "http://203.147.59.19:3002/api/stations/29/graph/30"
KOSICHANG_DETAIL_URL = "http://203.147.59.19:3002/api/stations/detail/29"


def fetch_kosichang_df():
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TideForecastBot/2.2",
        "Accept": "application/json",
    }
    graph_err = ""

    # 1) ดึงข้อมูลกราฟราย 5 นาทีด้วย Method POST
    try:
        post_headers = dict(base_headers)
        post_headers["Content-Type"] = "application/json"
        req_post = urllib.request.Request(
            KOSICHANG_GRAPH_URL,
            data=b"{}",
            headers=post_headers,
            method="POST",
        )
        with urllib.request.urlopen(req_post, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))

        if payload.get("status") and isinstance(payload.get("data"), list):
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

            if wl_df is not None:
                if bat_df is not None:
                    wl_df = wl_df.merge(bat_df, on="label", how="left")
                else:
                    wl_df["battery_vdc"] = np.nan
                wl_df["dt"] = pd.to_datetime(wl_df["label"], errors="coerce")
                wl_df["wl_m"] = pd.to_numeric(wl_df["wl_m"], errors="coerce")
                wl_df["battery_vdc"] = pd.to_numeric(wl_df["battery_vdc"], errors="coerce")
                wl_df = (
                    wl_df[wl_df["dt"].notna() & wl_df["wl_m"].notna()]
                    .sort_values("dt")
                    .reset_index(drop=True)
                )
                if not wl_df.empty:
                    return wl_df, "API ราย 5 นาที (POST /graph/30)"
        graph_err = "POST /graph/30 ไม่พบชุดข้อมูลระดับน้ำ"
    except Exception as e:
        graph_err = f"{type(e).__name__}: {e}"
        print(f"Warning POST /graph/30 failed: {graph_err}")

    # 2) Fallback: ดึงจุดตรวจวัดล่าสุดด้วย Method GET
    try:
        req_get = urllib.request.Request(KOSICHANG_DETAIL_URL, headers=base_headers, method="GET")
        with urllib.request.urlopen(req_get, timeout=25) as resp2:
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
            df_single = pd.DataFrame([
                {"dt": pd.to_datetime(dt_str), "wl_m": wl_val, "battery_vdc": bat_val}
            ])
            return df_single, "API จุดล่าสุด (GET /detail/29)"
        raise ValueError("GET /detail/29 ไม่พบพารามิเตอร์ระดับน้ำ")
    except Exception as e2:
        raise ConnectionError(
            f"เชื่อมต่อ API เกาะสีชังไม่สำเร็จ | Graph: ({graph_err}) | Detail: ({type(e2).__name__}: {e2})"
        )
