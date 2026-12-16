"""Blood Donors: register as a donor, search donors, post emergency requests."""

import os
import re
import secrets
import sqlite3
from datetime import date
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash

from flask import (Flask, abort, flash, g, redirect, render_template,
                   request, session, url_for)

app = Flask(__name__,template_folder="Templates")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blood.db")

GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
# Red cell compatibility: patient group -> donor groups that can give
CAN_RECEIVE = {
    "O-": ["O-"],
    "O+": ["O-", "O+"],
    "A-": ["O-", "A-"],
    "A+": ["O-", "O+", "A-", "A+"],
    "B-": ["O-", "B-"],
    "B+": ["O-", "O+", "B-", "B+"],
    "AB-": ["O-", "A-", "B-", "AB-"],
    "AB+": GROUPS,
}
GAP_DAYS = 120  # cautious waiting period between donations


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()
      
    
def init_db():
    with sqlite3.connect(DB) as conn:
        conn.row_factory = sqlite3.Row

        conn.executescript("""
        CREATE TABLE IF NOT EXISTS donors(
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            age INTEGER NOT NULL,
            blood TEXT NOT NULL,
            city TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            last_donation TEXT
        );

        CREATE TABLE IF NOT EXISTS requests(
            id INTEGER PRIMARY KEY,
            patient TEXT NOT NULL,
            blood TEXT NOT NULL,
            units INTEGER NOT NULL,
            hospital TEXT NOT NULL,
            city TEXT NOT NULL,
            phone TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """)

        columns = [
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(donors)"
            )
        ]

        if "password_hash" not in columns:
            conn.execute(
                "ALTER TABLE donors ADD COLUMN password_hash TEXT"
            )
          
        


@app.before_request
def csrf_protect():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)


@app.context_processor
def shared():
      return {"groups": GROUPS, "today": date.today().isoformat(), "can_receive": CAN_RECEIVE}


def clean(field):
    return request.form.get(field, "").strip()[:100]


def valid_phone(phone):
    return re.fullmatch(r"\+?\d{10,13}", phone) is not None

 
@app.route("/")
def home():
    reqs = db().execute(
        "SELECT * FROM requests ORDER BY created DESC"
    ).fetchall()

    stats = {
        "donors": db().execute("SELECT COUNT(*) FROM donors").fetchone()[0],
        "cities": db().execute(
            "SELECT COUNT(DISTINCT lower(city)) FROM donors"
        ).fetchone()[0],
        "requests": len(reqs),
    }

    return render_template("index.html", requests=reqs, stats=stats)
  
    
@app.route("/donate", methods=["GET", "POST"])
def donate():
    if request.method == "POST":
        name = clean("name")
        city = clean("city").title()
        phone = clean("phone")
        blood = clean("blood")
        age_text = clean("age")
        last = clean("last_donation")
        password = request.form.get("password", "")

        try:
            age = int(age_text)
            if last and date.fromisoformat(last) > date.today():
                raise ValueError
        except ValueError:
            flash("Check the age and last donation date.")
            return render_template("Donate.html")

        if not (name and city and blood in GROUPS
                and valid_phone(phone)):
            flash("Check all your details.")
        elif not 18 <= age <= 65:
            flash("Donors must be 18 to 65 years old.")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.")
        else:
            try:
                db().execute(
                    """INSERT INTO donors
                    (name, age, blood, city, phone, last_donation, password_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (name, age, blood, city, phone, last or None,
                     generate_password_hash(password))
                )
                db().commit()
                flash("Registration successful. Please log in.")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("This phone number is already registered.")

    return render_template("Donate.html")
  


@app.route("/search")
def search():
    blood = request.args.get("blood", "").strip()
    city = request.args.get("city", "").strip()

    donors = []

    if blood in GROUPS:
        types = CAN_RECEIVE[blood]
        marks = ",".join("?" for _ in types)

        sql = f"""
            SELECT * FROM donors
            WHERE blood IN ({marks})
        """
        args = list(types)

        if city:
            sql += " AND LOWER(city) = LOWER(?)"
            args.append(city)

        donors = db().execute(sql, args).fetchall()

    return render_template(
        "Search.html",
        donors=donors,
        blood=blood,
        city=city
    )
  
  

@app.route("/emergency", methods=["GET", "POST"])
def emergency():
    if request.method == "POST":
        patient, hospital = clean("patient"), clean("hospital")
        city, phone, blood = clean("city").title(), clean("phone"), clean("blood")
        units = request.form.get("units", type=int)
        if (patient and hospital and city and blood in GROUPS
                and valid_phone(phone) and units and 1 <= units <= 20):
            db().execute(
                "INSERT INTO requests(patient,blood,units,hospital,city,phone)"
                " VALUES(?,?,?,?,?,?)",
                (patient, blood, units, hospital, city, phone))
            db().commit()
            flash("Request posted. Call these matching donors now.")
            return redirect(url_for("search", blood=blood, city=city))
        flash("Fill in every field with a valid phone number.")
    return render_template("emergency.html")
@app.route("/hospitals")
def hospitals():
    return render_template("hospitals.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = clean("phone")
        password = request.form.get("password", "")

        donor = db().execute(
            "SELECT * FROM donors WHERE phone = ?",
            (phone,)
        ).fetchone()

        if donor and donor["password_hash"] and check_password_hash(
            donor["password_hash"], password
        ):
            session.clear()
            session["csrf"] = secrets.token_hex(16)
            session["donor_id"] = donor["id"]
            flash("Login successful.")
            return redirect(url_for("account"))

        flash("Invalid phone number or password.")

    return render_template("Login.html")


@app.route("/account")
def account():
    if "donor_id" not in session:
        flash("Please log in first.")
        return redirect(url_for("login"))

    donor = db().execute(
        "SELECT * FROM donors WHERE id = ?",
        (session["donor_id"],)
    ).fetchone()

    if donor is None:
        session.pop("donor_id", None)
        return redirect(url_for("login"))

    return render_template("Account.html", donor=donor)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have logged out.")
    return redirect(url_for("home"))


@app.route("/delete-account", methods=["POST"])
def delete_account():
    if "donor_id" not in session:
        return redirect(url_for("login"))

    password = request.form.get("password", "")

    donor = db().execute(
        "SELECT * FROM donors WHERE id = ?",
        (session["donor_id"],)
    ).fetchone()

    if donor is None or not donor["password_hash"] or not check_password_hash(
        donor["password_hash"], password
    ):
        flash("Incorrect password. Account not deleted.")
        return redirect(url_for("account"))

    db().execute(
        "DELETE FROM donors WHERE id = ?",
        (session["donor_id"],)
    )
    db().commit()

    session.clear()
    flash("Your donor account has been deleted.")
    return redirect(url_for("home"))
  @app.route("/check-donors")
def check_donors():
    count = db().execute(
        "SELECT COUNT(*) FROM donors"
    ).fetchone()[0]

    return {
        "donor_count": count,
        "database_path": DB,
        "database_exists": os.path.exists(DB)
    }
init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
