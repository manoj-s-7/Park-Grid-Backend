from flask import Blueprint, jsonify, request
from db import query, execute

bp = Blueprint("parking", __name__, url_prefix="/api")


# ── SPOTS ──────────────────────────────────────────────
@bp.get("/spots")
def list_spots():
    lot_id = request.args.get("lot_id")
    stype  = request.args.get("type")
    status = request.args.get("status")
    params, wheres = [], []
    if lot_id:
        wheres.append("ps.lot_id=%s"); params.append(lot_id)
    if stype:
        wheres.append("ps.spot_type=%s"); params.append(stype)
    if status:
        wheres.append("ps.status=%s"); params.append(status)
    where = ("WHERE " + " AND ".join(wheres)) if wheres else ""
    rows = query(f"""
        SELECT ps.*, pl.name AS lot_name
        FROM parking_spots ps JOIN parking_lots pl ON pl.id=ps.lot_id
        {where} ORDER BY ps.lot_id, ps.floor, ps.spot_number
    """, params)
    return jsonify(rows)


@bp.put("/spots/<int:sid>")
def update_spot(sid):
    d = request.json
    execute("UPDATE parking_spots SET status=%s WHERE id=%s", (d["status"], sid))
    return jsonify({"message": "Updated"})


# ── LOTS ───────────────────────────────────────────────
@bp.get("/lots")
def list_lots():
    return jsonify(query("SELECT * FROM v_lot_occupancy"))


@bp.post("/lots")
def create_lot():
    d = request.json
    lid, _ = execute(
        "INSERT INTO parking_lots (name, location, total_spots) VALUES (%s,%s,%s)",
        (d["name"], d["location"], d.get("total_spots", 50))
    )
    return jsonify({"id": lid}), 201


# ── EV STATIONS ────────────────────────────────────────
@bp.get("/ev-stations")
def ev_stations():
    rows = query("""
        SELECT ev.*, ps.spot_number, ps.status AS spot_status, pl.name AS lot_name
        FROM ev_stations ev
        JOIN parking_spots ps ON ps.id=ev.spot_id
        JOIN parking_lots pl  ON pl.id=ev.lot_id
        ORDER BY ev.lot_id, ps.spot_number
    """)
    return jsonify(rows)


@bp.put("/ev-stations/<int:evid>")
def update_ev(evid):
    d = request.json
    execute("UPDATE ev_stations SET status=%s WHERE id=%s", (d["status"], evid))
    return jsonify({"message": "Updated"})


# ── LOYALTY ────────────────────────────────────────────
@bp.get("/loyalty")
def loyalty_list():
    search = request.args.get("q", "")
    rows = query("""
        SELECT lc.*, v.plate_number, v.owner_name, v.vehicle_type
        FROM loyalty_cards lc
        JOIN vehicles v ON v.id=lc.vehicle_id
        WHERE v.plate_number LIKE %s OR v.owner_name LIKE %s OR lc.card_number LIKE %s
        ORDER BY lc.issued_at DESC
    """, (f"%{search}%", f"%{search}%", f"%{search}%"))
    return jsonify(rows)


@bp.post("/loyalty")
def create_loyalty():
    d = request.json
    import random, string
    card_no = "LC-" + "".join(random.choices(string.digits, k=8))
    lid, _ = execute(
        "INSERT INTO loyalty_cards (card_number, vehicle_id, points, tier, status) VALUES (%s,%s,0,'bronze','active')",
        (card_no, d["vehicle_id"])
    )
    return jsonify({"id": lid, "card_number": card_no}), 201


@bp.put("/loyalty/<int:lid>")
def update_loyalty(lid):
    d = request.json
    execute("UPDATE loyalty_cards SET status=%s, tier=%s WHERE id=%s", (d["status"], d["tier"], lid))
    return jsonify({"message": "Updated"})


# ── RATES ──────────────────────────────────────────────
@bp.get("/rates")
def rates():
    return jsonify(query("SELECT * FROM rates ORDER BY vehicle_type, spot_type"))


@bp.post("/rates")
def create_rate():
    d = request.json
    execute("""
        INSERT INTO rates (vehicle_type, spot_type, rate_per_hr, min_charge, effective_from)
        VALUES (%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE rate_per_hr=%s, min_charge=%s
    """, (d["vehicle_type"], d["spot_type"], d["rate_per_hr"], d.get("min_charge",0),
          d["effective_from"], d["rate_per_hr"], d.get("min_charge",0)))
    return jsonify({"message": "Saved"}), 201


# ── ANALYTICS ──────────────────────────────────────────
@bp.get("/analytics/revenue")
def analytics_revenue():
    total_12m = query("""
        SELECT IFNULL(SUM(amount_charged),0) AS total FROM sessions
        WHERE payment_status='paid' AND exit_time >= NOW()-INTERVAL 12 MONTH
    """)[0]["total"]
    last_month = query("""
        SELECT IFNULL(SUM(amount_charged),0) AS total FROM sessions
        WHERE payment_status='paid'
          AND MONTH(exit_time)=MONTH(NOW()-INTERVAL 1 MONTH)
          AND YEAR(exit_time)=YEAR(NOW()-INTERVAL 1 MONTH)
    """)[0]["total"]
    last_qtr = query("""
        SELECT IFNULL(SUM(amount_charged),0) AS total FROM sessions
        WHERE payment_status='paid'
          AND exit_time >= NOW()-INTERVAL 3 MONTH
    """)[0]["total"]
    by_type = query("""
        SELECT v.vehicle_type, ROUND(SUM(s.amount_charged),2) AS revenue, COUNT(*) AS sessions
        FROM sessions s JOIN vehicles v ON s.vehicle_id=v.id
        WHERE s.payment_status='paid'
        GROUP BY v.vehicle_type
    """)
    by_method = query("""
        SELECT payment_method, COUNT(*) AS cnt, ROUND(SUM(amount_charged),2) AS revenue
        FROM sessions WHERE payment_status='paid'
        GROUP BY payment_method
    """)
    return jsonify({
        "total_12m": float(total_12m),
        "last_month": float(last_month),
        "last_quarter": float(last_qtr),
        "by_vehicle_type": by_type,
        "by_payment_method": by_method,
    })


@bp.get("/analytics/occupancy-trend")
def occupancy_trend():
    rows = query("""
        SELECT DATE(entry_time) AS date,
               COUNT(*) AS entries,
               COUNT(DISTINCT vehicle_id) AS unique_vehicles
        FROM sessions
        WHERE entry_time >= NOW()-INTERVAL 30 DAY
        GROUP BY DATE(entry_time)
        ORDER BY date
    """)
    return jsonify(rows)
