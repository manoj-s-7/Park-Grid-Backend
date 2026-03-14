from flask import Blueprint, jsonify, request
from db import query, execute

bp = Blueprint("sessions", __name__, url_prefix="/api/sessions")


@bp.get("/")
def list_sessions():
    status = request.args.get("status")  # active | closed | all
    limit  = int(request.args.get("limit", 50))
    offset = int(request.args.get("offset", 0))

    where = ""
    if status == "active":
        where = "WHERE s.exit_time IS NULL"
    elif status == "closed":
        where = "WHERE s.exit_time IS NOT NULL"

    rows = query(f"""
        SELECT s.id, ps.spot_number, ps.spot_type, pl.name AS lot_name,
               v.plate_number, v.owner_name, v.vehicle_type,
               s.entry_time, s.exit_time, s.duration_mins,
               s.amount_charged, s.payment_status, s.payment_method,
               lc.card_number, lc.tier
        FROM sessions s
        JOIN parking_spots ps ON s.spot_id  = ps.id
        JOIN parking_lots pl  ON ps.lot_id  = pl.id
        JOIN vehicles v       ON s.vehicle_id = v.id
        LEFT JOIN loyalty_cards lc ON s.loyalty_card_id = lc.id
        {where}
        ORDER BY s.entry_time DESC
        LIMIT %s OFFSET %s
    """, (limit, offset))
    return jsonify(rows)


@bp.post("/entry")
def vehicle_entry():
    data = request.json
    plate   = data.get("plate_number", "").upper().strip()
    spot_id = data.get("spot_id")
    vtype   = data.get("vehicle_type", "car")
    owner   = data.get("owner_name", "")
    lc_id   = data.get("loyalty_card_id")

    if not plate or not spot_id:
        return jsonify({"error": "plate_number and spot_id required"}), 400

    # Upsert vehicle
    existing = query("SELECT id FROM vehicles WHERE plate_number=%s", (plate,), fetchone=True)
    if existing:
        veh_id = existing["id"]
    else:
        veh_id, _ = execute(
            "INSERT INTO vehicles (plate_number, owner_name, vehicle_type) VALUES (%s,%s,%s)",
            (plate, owner, vtype)
        )

    # Mark spot occupied
    execute("UPDATE parking_spots SET status='occupied' WHERE id=%s", (spot_id,))

    # Create session
    sid, _ = execute(
        "INSERT INTO sessions (spot_id, vehicle_id, loyalty_card_id) VALUES (%s,%s,%s)",
        (spot_id, veh_id, lc_id)
    )

    return jsonify({"session_id": sid, "vehicle_id": veh_id, "message": "Entry recorded"}), 201


@bp.post("/<int:session_id>/checkout")
def checkout(session_id):
    data    = request.json or {}
    method  = data.get("payment_method", "cash")

    sess = query("SELECT * FROM sessions WHERE id=%s", (session_id,), fetchone=True)
    if not sess:
        return jsonify({"error": "Session not found"}), 404
    if sess["exit_time"]:
        return jsonify({"error": "Session already closed"}), 400

    # Fetch rate
    veh  = query("SELECT vehicle_type FROM vehicles WHERE id=%s", (sess["vehicle_id"],), fetchone=True)
    spot = query("SELECT spot_type FROM parking_spots WHERE id=%s", (sess["spot_id"],), fetchone=True)
    rate_row = query("""
        SELECT rate_per_hr, min_charge FROM rates
        WHERE vehicle_type=%s AND spot_type=%s
        ORDER BY effective_from DESC LIMIT 1
    """, (veh["vehicle_type"], spot["spot_type"]), fetchone=True)

    rate = float(rate_row["rate_per_hr"]) if rate_row else 40.0
    min_charge = float(rate_row["min_charge"]) if rate_row else 40.0

    import math, datetime
    entry = sess["entry_time"]
    if isinstance(entry, str):
        entry = datetime.datetime.fromisoformat(entry)
    mins = int((datetime.datetime.now() - entry).total_seconds() / 60)
    hrs  = math.ceil(mins / 60) or 1
    amount = max(min_charge, hrs * rate)

    execute("""
        UPDATE sessions
        SET exit_time=NOW(), duration_mins=%s, amount_charged=%s,
            payment_status='paid', payment_method=%s
        WHERE id=%s
    """, (mins, amount, method, session_id))

    execute("UPDATE parking_spots SET status='available' WHERE id=%s", (sess["spot_id"],))

    # Award loyalty points (1 pt per ₹10)
    if sess["loyalty_card_id"]:
        pts = int(amount // 10)
        execute("UPDATE loyalty_cards SET points=points+%s WHERE id=%s", (pts, sess["loyalty_card_id"]))

    return jsonify({"amount_charged": amount, "duration_mins": mins, "message": "Checkout successful"})


@bp.get("/<int:session_id>")
def get_session(session_id):
    row = query("""
        SELECT s.*, v.plate_number, v.owner_name, v.vehicle_type,
               ps.spot_number, ps.spot_type, pl.name AS lot_name,
               lc.card_number, lc.tier
        FROM sessions s
        JOIN vehicles v ON s.vehicle_id=v.id
        JOIN parking_spots ps ON s.spot_id=ps.id
        JOIN parking_lots pl ON ps.lot_id=pl.id
        LEFT JOIN loyalty_cards lc ON s.loyalty_card_id=lc.id
        WHERE s.id=%s
    """, (session_id,), fetchone=True)
    if not row:
        return jsonify({"error": "Not found"}), 404
    return jsonify(row)
