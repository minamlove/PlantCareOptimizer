import itertools
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

# ---------------------------------------------------------
# PlantCare Optimizer
# 교육용 프로토타입: 시뮬레이션 기반이며, 검증된 실제 급수 지침이 아닙니다.
# 단일 사용자 / 로컬 SQLite 데이터베이스 (plantcare.db)
# ---------------------------------------------------------

DB_PATH = Path(__file__).with_name("plantcare.db")
DAYS = 7

# 물주기 방식 = 하루에 줄 수 있는 물의 양 후보 (최적화 탐색 공간)
WATERING_METHODS = {
    "소량 자주 (0/30/60ml)": (0, 30, 60),
    "표준 (0/50/100ml)": (0, 50, 100),
    "듬뿍 가끔 (0/100/200ml)": (0, 100, 200),
}
DEFAULT_METHOD = "표준 (0/50/100ml)"

# 식물 추가 시 불러올 수 있는 기본값 (프로젝트 가정값)
PRESETS = {
    "직접 설정": dict(mmin=30, mmax=60, hmin=40, hmax=70, method=DEFAULT_METHOD, drying=1.0, water=0.20),
    "Monstera (몬스테라)": dict(mmin=30, mmax=65, hmin=50, hmax=80, method=DEFAULT_METHOD, drying=1.00, water=0.22),
    "Snake Plant (스투키)": dict(mmin=10, mmax=35, hmin=30, hmax=60, method="소량 자주 (0/30/60ml)", drying=0.55, water=0.18),
    "ZZ Plant (금전수)": dict(mmin=15, mmax=40, hmin=30, hmax=60, method="소량 자주 (0/30/60ml)", drying=0.65, water=0.19),
}


# =========================================================
# 1. 데이터베이스
# =========================================================
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # 식물 삭제 시 기록도 함께 삭제(CASCADE)
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS plants (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                name            TEXT NOT NULL UNIQUE,
                watering_method TEXT NOT NULL,
                moisture_min    REAL NOT NULL,
                moisture_max    REAL NOT NULL,
                humidity_min    REAL NOT NULL,
                humidity_max    REAL NOT NULL,
                drying_factor   REAL NOT NULL DEFAULT 1.0,
                water_factor    REAL NOT NULL DEFAULT 0.2,
                created_at      TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS watering_logs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                plant_id   INTEGER NOT NULL REFERENCES plants(id) ON DELETE CASCADE,
                log_date   TEXT NOT NULL,
                amount_ml  REAL NOT NULL,
                completed  INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS environment_logs (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                plant_id      INTEGER NOT NULL REFERENCES plants(id) ON DELETE CASCADE,
                log_date      TEXT NOT NULL,
                temperature   REAL NOT NULL,
                humidity      REAL NOT NULL,
                sunlight      REAL NOT NULL DEFAULT 5,
                soil_moisture REAL NOT NULL,
                created_at    TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )


def query(sql, params=()):
    with get_conn() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def execute(sql, params=()):
    with get_conn() as conn:
        cur = conn.execute(sql, params)
        return cur.lastrowid


def get_plants():
    return query("SELECT * FROM plants ORDER BY name")


def flash(msg, kind="success"):
    st.session_state["flash"] = (kind, msg)


def show_flash():
    item = st.session_state.pop("flash", None)
    if item:
        kind, msg = item
        getattr(st, kind)(msg)


# =========================================================
# 2. 시뮬레이션 / 상태 판단
# =========================================================
def daily_moisture_loss(temperature, humidity, sunlight, plant_factor):
    """하루 토양 수분 감소량 (단순 교육용 모델)."""
    temp_effect = max(0.0, (float(temperature) - 15.0) / 20.0)
    humidity_effect = (100.0 - float(humidity)) / 100.0
    sunlight_effect = float(sunlight) / 10.0
    loss = plant_factor * (1.5 + 3.0 * temp_effect + 2.0 * humidity_effect + 2.0 * sunlight_effect)
    return float(np.clip(loss, 0.5, 12.0))


def latest_env(plant_id):
    df = query(
        "SELECT * FROM environment_logs WHERE plant_id=? ORDER BY log_date DESC, id DESC LIMIT 1",
        (plant_id,),
    )
    return None if df.empty else df.iloc[0].to_dict()


def estimate_current_moisture(plant):
    """마지막 측정값에서 오늘까지 감소/급수를 반영해 현재 수분을 추정.
    반환: (추정 수분 또는 None, 마지막 환경 기록 dict 또는 None)"""
    env = latest_env(plant["id"])
    if env is None:
        return None, None

    d0 = date.fromisoformat(env["log_date"])
    moisture = float(env["soil_moisture"])

    logs = query(
        "SELECT log_date, amount_ml, created_at FROM watering_logs "
        "WHERE plant_id=? AND completed=1 AND log_date>=?",
        (plant["id"], env["log_date"]),
    )
    water_by_day = {}
    for r in logs.itertuples():
        # 측정 당일 급수는 측정 이후에 입력된 것만 반영
        if r.log_date == env["log_date"] and r.created_at <= env["created_at"]:
            continue
        water_by_day[r.log_date] = water_by_day.get(r.log_date, 0.0) + float(r.amount_ml)

    moisture = min(100.0, moisture + water_by_day.get(d0.isoformat(), 0.0) * plant["water_factor"])
    today = date.today()
    d = d0
    while d < today:
        d += timedelta(days=1)
        loss = daily_moisture_loss(env["temperature"], env["humidity"], env["sunlight"], plant["drying_factor"])
        moisture = max(0.0, moisture - loss)
        moisture = min(100.0, moisture + water_by_day.get(d.isoformat(), 0.0) * plant["water_factor"])
    return moisture, env


def judge_status(plant, moisture):
    """(라벨, 정렬 우선순위) — 숫자가 작을수록 먼저 표시."""
    if moisture is None:
        return "측정 필요", 2
    if moisture < plant["moisture_min"]:
        return "💧 물 필요", 0
    if moisture < plant["moisture_min"] + 5:
        return "⏳ 곧 필요", 1
    if moisture > plant["moisture_max"]:
        return "⚠️ 과습", 3
    return "✅ 적정", 4


def humidity_note(plant, env):
    if env is None:
        return ""
    h = float(env["humidity"])
    if h < plant["humidity_min"]:
        return f"주변 습도 {h:.0f}% (선호 {plant['humidity_min']:.0f}~{plant['humidity_max']:.0f}%보다 낮음)"
    if h > plant["humidity_max"]:
        return f"주변 습도 {h:.0f}% (선호 {plant['humidity_min']:.0f}~{plant['humidity_max']:.0f}%보다 높음)"
    return f"주변 습도 {h:.0f}% (적정)"


def water_choices(plant):
    return WATERING_METHODS.get(plant["watering_method"], WATERING_METHODS[DEFAULT_METHOD])


def watered_today_ml(plant_id):
    df = query(
        "SELECT COALESCE(SUM(amount_ml),0) AS ml FROM watering_logs "
        "WHERE plant_id=? AND completed=1 AND log_date=?",
        (plant_id, date.today().isoformat()),
    )
    return float(df.iloc[0]["ml"])


# =========================================================
# 3. 최적화 (완전 탐색)
# =========================================================
def moisture_path(initial, losses, plan, water_factor):
    m = float(initial)
    path = []
    for loss, w in zip(losses, plan):
        m = max(0.0, m - loss)
        m = min(100.0, m + w * water_factor)
        path.append(m)
    return np.array(path)


def calculate_cost(path, plan, plant):
    low, high = plant["moisture_min"], plant["moisture_max"]
    dry = np.maximum(0, low - path) ** 2
    wet = np.maximum(0, path - high) ** 2
    return float(
        4.0 * dry.sum()
        + 2.0 * wet.sum()
        + 0.08 * sum(plan)
        + 3.0 * sum(1 for w in plan if w > 0)
    )


def find_best_plan(initial, env, plant, days=DAYS):
    """식물의 물주기 방식이 정한 3가지 급수량으로 3^7 = 2,187개 조합을 완전 탐색."""
    loss = daily_moisture_loss(env["temperature"], env["humidity"], env["sunlight"], plant["drying_factor"])
    losses = [loss] * days
    best_plan, best_path, best_cost = None, None, float("inf")
    for plan in itertools.product(water_choices(plant), repeat=days):
        path = moisture_path(initial, losses, plan, plant["water_factor"])
        cost = calculate_cost(path, plan, plant)
        if cost < best_cost:
            best_plan, best_path, best_cost = list(plan), path, cost
    return best_plan, best_path, best_cost, losses


# =========================================================
# 4. 페이지: Dashboard
# =========================================================
def page_dashboard():
    st.title("🌱 Dashboard")
    st.caption(f"오늘 · {date.today().isoformat()}")
    show_flash()

    plants = get_plants()
    if plants.empty:
        st.info("등록된 식물이 없습니다. 왼쪽 메뉴의 **My Plants**에서 식물을 추가해 주세요.")
        return

    items = []
    for p in plants.to_dict("records"):
        moisture, env = estimate_current_moisture(p)
        label, prio = judge_status(p, moisture)
        items.append(dict(plant=p, moisture=moisture, env=env, label=label, prio=prio,
                          today_ml=watered_today_ml(p["id"])))
    items.sort(key=lambda x: (x["prio"], x["plant"]["name"]))

    need = [i for i in items if i["prio"] in (0, 1)]
    others = [i for i in items if i["prio"] not in (0, 1)]

    c1, c2, c3 = st.columns(3)
    c1.metric("Total plants", f"{len(items)}")
    c2.metric("Water needed", f"{len(need)}")
    c3.metric("Watered today", f"{sum(i['today_ml'] > 0 for i in items)}")

    st.subheader("💧 Water needed")
    if not need:
        st.success("No plants need watering today.")
    for it in need:
        render_plant_card(it, quick_water=True)

    st.subheader("✅ No watering needed")
    for it in others:
        render_plant_card(it, quick_water=True)


def render_plant_card(it, quick_water):
    p = it["plant"]
    with st.container(border=True):
        left, right = st.columns([3, 2])
        with left:
            st.markdown(f"### {p['name']}")
            if it["prio"] in (0, 1):
                st.markdown('<span class="badge badge-need">Water needed</span>', unsafe_allow_html=True)
            elif it["prio"] == 2:
                st.markdown('<span class="badge badge-nodata">No data</span>', unsafe_allow_html=True)
            else:
                st.markdown('<span class="badge badge-ok">No watering needed</span>', unsafe_allow_html=True)
            if it["prio"] in (1, 3):
                st.caption(it["label"])
            if it["moisture"] is None:
                st.write("토양 수분 기록이 없습니다. Analysis & Optimization에서 환경 기록을 추가하세요.")
            else:
                st.write(
                    f"추정 토양 수분 **{it['moisture']:.1f}%** "
                    f"(적정 {p['moisture_min']:.0f}~{p['moisture_max']:.0f}%)"
                )
                st.progress(float(np.clip(it["moisture"], 0, 100)) / 100)
            note = humidity_note(p, it["env"])
            if note:
                st.caption(note)
        with right:
            if it["today_ml"] > 0:
                st.success(f"오늘 {it['today_ml']:.0f} ml 급수 완료")
            if quick_water:
                default_ml = float(water_choices(p)[1])
                with st.form(f"quick_water_{p['id']}"):
                    amount = st.number_input("공급량 (ml)", min_value=0.0, value=default_ml, step=10.0)
                    if st.form_submit_button("💧 물 줬어요 (기록하기)"):
                        execute(
                            "INSERT INTO watering_logs (plant_id, log_date, amount_ml, completed) VALUES (?,?,?,1)",
                            (p["id"], date.today().isoformat(), amount),
                        )
                        flash(f"{p['name']}에 {amount:.0f} ml 급수를 기록했습니다.")
                        st.rerun()


# =========================================================
# 5. 페이지: My Plants
# =========================================================
def page_my_plants():
    st.title("My Plants")
    show_flash()

    st.subheader("식물 추가")
    preset_name = st.selectbox("기본값 불러오기", list(PRESETS.keys()))
    pre = PRESETS[preset_name]
    k = preset_name  # preset이 바뀌면 입력 위젯 기본값도 바뀌도록 key에 포함

    with st.form("add_plant"):
        name = st.text_input("식물 이름", value="" if preset_name == "직접 설정" else preset_name, key=f"add_name_{k}")
        method = st.selectbox("물주기 방식", list(WATERING_METHODS.keys()),
                              index=list(WATERING_METHODS.keys()).index(pre["method"]), key=f"add_method_{k}")
        mrange = st.slider("적정 토양 수분 (%)", 0, 100, (int(pre["mmin"]), int(pre["mmax"])), key=f"add_m_{k}")
        hrange = st.slider("선호 주변 습도 (%)", 0, 100, (int(pre["hmin"]), int(pre["hmax"])), key=f"add_h_{k}")
        with st.expander("고급: 시뮬레이션 계수"):
            drying = st.number_input("건조 계수 (클수록 빨리 마름)", 0.1, 3.0, float(pre["drying"]), 0.05, key=f"add_d_{k}")
            water = st.number_input("급수 효율 (ml당 수분 증가 %)", 0.01, 1.0, float(pre["water"]), 0.01, key=f"add_w_{k}")
        if st.form_submit_button("식물 추가", type="primary"):
            if not name.strip():
                st.error("식물 이름을 입력해 주세요.")
            else:
                try:
                    execute(
                        "INSERT INTO plants (name, watering_method, moisture_min, moisture_max, humidity_min, "
                        "humidity_max, drying_factor, water_factor) VALUES (?,?,?,?,?,?,?,?)",
                        (name.strip(), method, mrange[0], mrange[1], hrange[0], hrange[1], drying, water),
                    )
                    flash(f"'{name.strip()}'을(를) 추가했습니다.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("같은 이름의 식물이 이미 있습니다.")

    st.divider()
    st.subheader("등록된 식물")
    plants = get_plants()
    if plants.empty:
        st.info("아직 식물이 없습니다.")
        return

    for p in plants.to_dict("records"):
        with st.expander(f"{p['name']}  ·  수분 {p['moisture_min']:.0f}~{p['moisture_max']:.0f}%  ·  {p['watering_method']}"):
            with st.form(f"edit_{p['id']}"):
                new_name = st.text_input("식물 이름", value=p["name"])
                methods = list(WATERING_METHODS.keys())
                cur_idx = methods.index(p["watering_method"]) if p["watering_method"] in methods else 1
                new_method = st.selectbox("물주기 방식", methods, index=cur_idx)
                new_m = st.slider("적정 토양 수분 (%)", 0, 100, (int(p["moisture_min"]), int(p["moisture_max"])))
                new_h = st.slider("선호 주변 습도 (%)", 0, 100, (int(p["humidity_min"]), int(p["humidity_max"])))
                new_d = st.number_input("건조 계수", 0.1, 3.0, float(p["drying_factor"]), 0.05)
                new_w = st.number_input("급수 효율", 0.01, 1.0, float(p["water_factor"]), 0.01)
                if st.form_submit_button("설정 저장"):
                    try:
                        execute(
                            "UPDATE plants SET name=?, watering_method=?, moisture_min=?, moisture_max=?, "
                            "humidity_min=?, humidity_max=?, drying_factor=?, water_factor=? WHERE id=?",
                            (new_name.strip(), new_method, new_m[0], new_m[1], new_h[0], new_h[1], new_d, new_w, p["id"]),
                        )
                        flash("설정을 저장했습니다.")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.error("같은 이름의 식물이 이미 있습니다.")

            confirm = st.checkbox("삭제 확인 (이 식물의 급수/환경 기록도 모두 삭제됩니다)", key=f"confirm_del_{p['id']}")
            if st.button("식물 삭제", key=f"del_{p['id']}", disabled=not confirm):
                execute("DELETE FROM plants WHERE id=?", (p["id"],))
                flash(f"'{p['name']}'을(를) 삭제했습니다.")
                st.rerun()


# =========================================================
# 6. 페이지: Watering
# =========================================================
def select_plant(label="식물 선택", key=None):
    plants = get_plants()
    if plants.empty:
        return None
    names = plants["name"].tolist()
    chosen = st.selectbox(label, names, key=key)
    return plants[plants["name"] == chosen].iloc[0].to_dict()


def page_watering():
    st.title("Watering")
    show_flash()

    plants = get_plants()
    if plants.empty:
        st.info("먼저 My Plants에서 식물을 추가해 주세요.")
        return

    st.subheader("급수 기록 추가")
    p = select_plant(key="watering_plant")
    with st.form("add_watering"):
        d = st.date_input("날짜", value=date.today())
        amount = st.number_input("실제 공급량 (ml)", min_value=0.0, value=float(water_choices(p)[1]), step=10.0)
        completed = st.checkbox("물주기 완료로 기록 (해제하면 미완료로 저장)", value=True)
        if st.form_submit_button("기록 저장", type="primary"):
            execute(
                "INSERT INTO watering_logs (plant_id, log_date, amount_ml, completed) VALUES (?,?,?,?)",
                (p["id"], d.isoformat(), amount, int(completed)),
            )
            flash("급수 기록을 저장했습니다.")
            st.rerun()

    st.divider()
    st.subheader("급수 이력")
    filter_names = ["전체"] + plants["name"].tolist()
    chosen = st.selectbox("보기 필터", filter_names)
    sql = (
        "SELECT w.id, p.name AS plant, w.log_date AS date, w.amount_ml, w.completed "
        "FROM watering_logs w JOIN plants p ON p.id = w.plant_id "
    )
    params = ()
    if chosen != "전체":
        sql += "WHERE p.name = ? "
        params = (chosen,)
    sql += "ORDER BY w.log_date DESC, w.id DESC"
    logs = query(sql, params)

    if logs.empty:
        st.write("기록이 없습니다.")
        return
    # DB의 id는 삭제해도 빈 번호가 남으므로, 화면에는 1부터 다시 매긴 번호(오래된 기록 = 1)를 보여준다.
    logs["no"] = range(len(logs), 0, -1)
    show = logs[["no", "plant", "date", "amount_ml", "completed"]].rename(columns={"no": "No."})
    show["completed"] = show["completed"].map({1: "완료", 0: "미완료"})
    st.dataframe(show, use_container_width=True, hide_index=True)

    with st.expander("기록 삭제"):
        options = {f"#{r.no} · {r.plant} · {r.date} · {r.amount_ml:.0f}ml": int(r.id) for r in logs.itertuples()}
        label = st.selectbox("삭제할 기록", list(options.keys()))
        if st.button("선택한 기록 삭제"):
            execute("DELETE FROM watering_logs WHERE id=?", (options[label],))
            flash("기록을 삭제했습니다.")
            st.rerun()


# =========================================================
# 7. 페이지: Analysis & Optimization
# =========================================================
def page_analysis():
    st.title("Analysis & Optimization")
    show_flash()
    st.info(
        "교육용 시뮬레이터입니다. 식물별 기준과 계수는 프로젝트 가정값이며, "
        "실제 화분의 토양·배수·화분 크기를 모두 반영하지 않습니다."
    )

    plants = get_plants()
    if plants.empty:
        st.info("먼저 My Plants에서 식물을 추가해 주세요.")
        return
    p = select_plant(key="analysis_plant")

    tab_env, tab_opt = st.tabs(["환경 데이터 분석", "수분 예측 · 최적화"])
    with tab_env:
        analysis_env_tab(p)
    with tab_opt:
        analysis_opt_tab(p)


def analysis_env_tab(p):
    st.subheader("환경 기록 추가")
    with st.form("add_env"):
        c1, c2, c3, c4, c5 = st.columns(5)
        d = c1.date_input("날짜", value=date.today())
        temp = c2.number_input("온도 (°C)", -10.0, 50.0, 25.0, 0.5)
        hum = c3.number_input("주변 습도 (%)", 0.0, 100.0, 50.0, 1.0)
        sun = c4.number_input("햇빛 (1~10)", 0.0, 10.0, 5.0, 0.5)
        moist = c5.number_input("토양 수분 (%)", 0.0, 100.0, 50.0, 1.0)
        if st.form_submit_button("기록 추가", type="primary"):
            execute(
                "INSERT INTO environment_logs (plant_id, log_date, temperature, humidity, sunlight, soil_moisture) "
                "VALUES (?,?,?,?,?,?)",
                (p["id"], d.isoformat(), temp, hum, sun, moist),
            )
            flash("환경 기록을 추가했습니다.")
            st.rerun()

    with st.expander("CSV로 가져오기 (day/date, temperature, humidity, sunlight, moisture)"):
        uploaded = st.file_uploader("CSV 파일", type=["csv"], key="env_csv")
        if uploaded is not None:
            df = pd.read_csv(uploaded)
            required = {"temperature", "humidity", "moisture"}
            if not required.issubset(df.columns):
                st.error(f"필수 열이 없습니다: {sorted(required - set(df.columns))}")
            elif "date" not in df.columns and "day" not in df.columns:
                st.error("`date` 또는 `day` 열이 필요합니다.")
            else:
                if "date" in df.columns:
                    dates = pd.to_datetime(df["date"]).dt.date
                else:
                    max_day = int(df["day"].max())
                    start = st.date_input(
                        "day 1에 해당하는 날짜",
                        value=date.today() - timedelta(days=max_day - 1),
                        help="day 열을 실제 날짜로 바꾸기 위한 시작일입니다.",
                    )
                    dates = df["day"].astype(int).apply(lambda x: start + timedelta(days=x - 1))
                st.dataframe(df.head(), use_container_width=True, hide_index=True)
                replace = st.checkbox("이 식물의 기존 환경 기록을 지우고 가져오기")
                if st.button("가져오기"):
                    if replace:
                        execute("DELETE FROM environment_logs WHERE plant_id=?", (p["id"],))
                    sunlight = df["sunlight"] if "sunlight" in df.columns else pd.Series([5.0] * len(df))
                    with get_conn() as conn:
                        conn.executemany(
                            "INSERT INTO environment_logs (plant_id, log_date, temperature, humidity, sunlight, soil_moisture) "
                            "VALUES (?,?,?,?,?,?)",
                            [
                                (p["id"], dt.isoformat(), float(t), float(h), float(s), float(m))
                                for dt, t, h, s, m in zip(dates, df["temperature"], df["humidity"], sunlight, df["moisture"])
                            ],
                        )
                    flash(f"{len(df)}개 기록을 가져왔습니다.")
                    st.rerun()

    env = query(
        "SELECT id, log_date AS date, temperature, humidity, sunlight, soil_moisture "
        "FROM environment_logs WHERE plant_id=? ORDER BY log_date, id",
        (p["id"],),
    )
    st.subheader("환경 기록")
    if env.empty:
        st.write("기록이 없습니다. 위에서 추가하거나 CSV를 가져오세요.")
        return
    env["no"] = range(1, len(env) + 1)
    env_show = env[["no", "date", "temperature", "humidity", "sunlight", "soil_moisture"]].rename(columns={"no": "No."})
    st.dataframe(env_show.sort_values("No.", ascending=False), use_container_width=True, hide_index=True)


    numeric = env[["temperature", "humidity", "sunlight", "soil_moisture"]]
    st.subheader("기초 통계")
    st.dataframe(numeric.describe().round(2), use_container_width=True)

    if len(env) >= 3:
        st.subheader("변수 간 상관관계")
        corr = numeric.corr()
        fig, ax = plt.subplots(figsize=(6.5, 4))
        img = ax.imshow(corr, vmin=-1, vmax=1, cmap="RdYlGn")
        ax.set_xticks(range(len(corr.columns)), corr.columns, rotation=35, ha="right")
        ax.set_yticks(range(len(corr.columns)), corr.columns)
        for i in range(len(corr)):
            for j in range(len(corr)):
                val = corr.iloc[i, j]
                if not np.isnan(val):
                    ax.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=8)
        fig.colorbar(img, ax=ax)
        ax.set_title("Correlation matrix")
        st.pyplot(fig)
        plt.close(fig)

    fig, ax = plt.subplots(figsize=(10, 3.8))
    ax.plot(env["date"], env["soil_moisture"], marker="o", label="Soil moisture")
    ax.axhspan(p["moisture_min"], p["moisture_max"], alpha=0.15, color="green", label="Target range")
    water_days = query(
        "SELECT log_date, SUM(amount_ml) AS ml FROM watering_logs "
        "WHERE plant_id=? AND completed=1 GROUP BY log_date",
        (p["id"],),
    )
    wd = water_days[water_days["log_date"].isin(env["date"])]
    if not wd.empty:
        ys = env.set_index("date").loc[wd["log_date"], "soil_moisture"].groupby(level=0).first()
        ax.scatter(ys.index, ys.values, s=120, marker="v", color="tab:blue", zorder=3, label="Watered")
    ax.set_ylim(0, 105)
    ax.set_ylabel("Soil moisture (%)")
    ax.set_title("Recorded soil moisture")
    ax.tick_params(axis="x", rotation=35)
    ax.grid(alpha=0.25)
    ax.legend()
    st.pyplot(fig)
    plt.close(fig)

    with st.expander("환경 기록 삭제"):
        options = {f"#{r.no} · {r.date} · 수분 {r.soil_moisture:.0f}%": int(r.id) for r in env.itertuples()}
        label = st.selectbox("삭제할 기록", list(options.keys()), key="del_env_sel")
        if st.button("선택한 환경 기록 삭제"):
            execute("DELETE FROM environment_logs WHERE id=?", (options[label],))
            flash("기록을 삭제했습니다.")
            st.rerun()


def analysis_opt_tab(p):
    st.subheader("7일 토양 수분 예측 및 최적 물주기 계획")
    current, last_env = estimate_current_moisture(p)

    recent = query(
        "SELECT temperature, humidity, sunlight FROM environment_logs WHERE plant_id=? "
        "ORDER BY log_date DESC, id DESC LIMIT 7",
        (p["id"],),
    )
    if recent.empty:
        d_temp, d_hum, d_sun = 25.0, 50.0, 6.0
    else:
        d_temp, d_hum, d_sun = (float(recent[c].mean()) for c in ("temperature", "humidity", "sunlight"))

    st.caption(
        "예측 환경은 최근 기록(최대 7개)의 평균을 기본값으로 사용하며, 아래에서 직접 바꿀 수 있습니다."
        if not recent.empty else "환경 기록이 없어 기본값을 사용합니다."
    )
    pid = p["id"]
    c1, c2, c3, c4 = st.columns(4)
    init = c1.slider("현재 토양 수분 (%)", 0, 100, int(round(current)) if current is not None else 50, key=f"init_{pid}")
    temp = c2.slider("온도 (°C)", 10, 40, int(round(d_temp)), key=f"temp_{pid}")
    hum = c3.slider("주변 습도 (%)", 20, 90, int(np.clip(round(d_hum), 20, 90)), key=f"hum_{pid}")
    sun = c4.slider("햇빛 (1~10)", 1, 10, int(np.clip(round(d_sun), 1, 10)), key=f"sun_{pid}")
    env = {"temperature": temp, "humidity": hum, "sunlight": sun}

    choices = water_choices(p)
    st.write(f"물주기 방식: **{p['watering_method']}** → 하루 급수량 후보 {choices} ml, 총 {len(choices) ** DAYS:,}개 조합 탐색")

    key_prefix = f"opt_{pid}"
    if st.button("최적 물주기 계획 계산하기", type="primary"):
        plan, path, cost, losses = find_best_plan(init, env, p)
        st.session_state[key_prefix] = dict(plan=plan, path=path, cost=cost, losses=losses, init=init, env=env)

    loss = daily_moisture_loss(temp, hum, sun, p["drying_factor"])
    losses = [loss] * DAYS
    no_water = moisture_path(init, losses, [0] * DAYS, p["water_factor"])
    fixed = moisture_path(init, losses, [choices[1]] * DAYS, p["water_factor"])

    saved = st.session_state.get(key_prefix)
    # 슬라이더 값이 바뀌면 이전 최적화 결과는 더 이상 유효하지 않음
    if saved and (saved["init"] != init or saved["env"] != env):
        saved = None

    dates = [date.today() + timedelta(days=i) for i in range(1, DAYS + 1)]
    labels = ["Today"] + [d.strftime("%m-%d") for d in dates]

    if saved:
        plan, path, cost = saved["plan"], saved["path"], saved["cost"]
        st.success(
            f"최적 계획 계산 완료 · 총 물 사용량 {sum(plan)} ml · 물주기 {sum(w > 0 for w in plan)}회"
        )
        table = pd.DataFrame({
            "Date": [d.isoformat() for d in dates],
            "Recommended water (ml)": plan,
            "Predicted moisture (%)": np.round(path, 1),
        })
        st.dataframe(table, use_container_width=True, hide_index=True)
    else:
        st.write("버튼을 눌러 최적 계획을 계산하세요. (아래 그래프는 비교용 기본 시나리오입니다.)")

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1.2]}
    )
    x = np.arange(0, DAYS + 1)
    ax1.plot(x, [init, *no_water], marker="o", label="No watering")
    ax1.plot(x, [init, *fixed], marker="o", label=f"{choices[1]} ml every day")
    if saved:
        ax1.plot(x, [init, *path], marker="o", linewidth=2.5, color="tab:green", label="Optimized plan")
    ax1.axhspan(p["moisture_min"], p["moisture_max"], alpha=0.15, color="green", label="Target range")
    ax1.set_ylim(0, 105)
    ax1.set_ylabel("Soil moisture (simulated %)")
    ax1.set_title("7-day soil moisture forecast")
    ax1.grid(alpha=0.25)
    ax1.legend(loc="best")

    if saved:
        ax2.bar(np.arange(1, DAYS + 1), plan, color="tab:blue")
        for xi, w in zip(range(1, DAYS + 1), plan):
            if w > 0:
                ax2.text(xi, w, f"{w}", ha="center", va="bottom", fontsize=8)
    ax2.set_ylabel("Water (ml)")
    ax2.set_ylim(0, max(choices) * 1.3)
    ax2.set_xticks(x, labels)
    ax2.grid(alpha=0.25, axis="y")
    fig.tight_layout()
    st.pyplot(fig)
    plt.close(fig)

    if saved:
        m1, m2, m3 = st.columns(3)
        m1.metric("총 급수량", f"{sum(plan)} ml")
        m2.metric("급수 일수", f"{sum(w > 0 for w in plan)}일")
        m3.metric("최적화 비용", f"{cost:.1f}")


# =========================================================
# 8. 앱 실행
# =========================================================
st.set_page_config(page_title="PlantCare Optimizer", page_icon="🌱", layout="wide")
init_db()

MENUS = {
    "Dashboard": "Dashboard",
    "My Plants": "My Plants",
    "Watering": "Watering",
    "Analysis & Optimization": "Analysis & Optimization",
}
if "menu" not in st.session_state:
    st.session_state["menu"] = "Dashboard"

with st.sidebar:
    st.title("🌱 PlantCare Optimizer ")
    st.caption("식물 환경 분석 · 물주기 최적화")
    st.markdown(
        """
        <style>
        /* 사이드바 메뉴 버튼: 글씨를 감싸는 큰 네모 박스 */
        section[data-testid="stSidebar"] .stButton > button {
            width: 100%;
            padding: 13px 16px;
            border-radius: 25px;
            border: 1.5px solid rgb(148, 235, 202);
            background: transparent;
            color: rgb(69, 83, 82);
            transition: all 0.15s ease;
        }
        section[data-testid="stSidebar"] .stButton > button p {
            font-size: 1.25rem;
            font-weight: 500;
        }
        section[data-testid="stSidebar"] .stButton > button:hover {
            background: rgb(82, 204, 167);
            border-color: rgb(82, 204, 167);
        }
        /* 현재 선택된 메뉴 (primary 버튼) */
        section[data-testid="stSidebar"] .stButton > button[kind="primary"],
        section[data-testid="stSidebar"] .stButton > button[data-testid="stBaseButton-primary"] {
            background: rgb(82, 204, 167);
            border-color: rgb(82, 204, 167);
            color: white;
        }

        .badge {
            display: inline-block;
            padding: 6px 18px;
            border-radius: 999px;    
            font-size: 1.1rem;
            font-weight: 580;
        }
        .badge-need   { background: #ffe3e3; color: #c0392b; }  /* Water needed */
        .badge-ok     { background: #e1f5e7; color: #1e7a46; }  /* No watering needed */
        .badge-nodata { background: #ececec; color: #666666; }  /* No data */
        </style>
        """,
        unsafe_allow_html=True,
    )
    for key, label in MENUS.items():
        selected = st.session_state["menu"] == key
        if st.button(label, key=f"nav_{key}", use_container_width=True,
                     type="primary" if selected else "secondary"):
            st.session_state["menu"] = key
            st.rerun()
    st.divider()
    st.caption(f"DB: {DB_PATH.name} (로컬 · 단일 사용자)")

menu = st.session_state["menu"]

PAGES = {
    "Dashboard": page_dashboard,
    "My Plants": page_my_plants,
    "Watering": page_watering,
    "Analysis & Optimization": page_analysis,
}
PAGES[menu]()