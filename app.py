import os, io, sqlite3, csv
from datetime import date, datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file, Response
from werkzeug.security import generate_password_hash, check_password_hash

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "laboratoire.db")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-before-deployment")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, category TEXT, reference TEXT,
            price REAL NOT NULL DEFAULT 0 CHECK(price >= 0),
            quantity INTEGER NOT NULL DEFAULT 0 CHECK(quantity >= 0),
            minimum INTEGER NOT NULL DEFAULT 0 CHECK(minimum >= 0),
            unit TEXT, expiry TEXT, status TEXT NOT NULL DEFAULT 'Active'
        );
        CREATE TABLE IF NOT EXISTS staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, job TEXT, phone TEXT, email TEXT
        );
        CREATE TABLE IF NOT EXISTS suppliers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, phone TEXT, email TEXT, address TEXT
        );
        CREATE TABLE IF NOT EXISTS movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL, product_name TEXT NOT NULL,
            movement TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
            movement_date TEXT NOT NULL, note TEXT,
            FOREIGN KEY(product_id) REFERENCES products(id)
        );
        """)
        if not db.execute("SELECT id FROM users WHERE username='admin'").fetchone():
            db.execute("INSERT INTO users(username,password_hash) VALUES(?,?)",
                       ("admin", generate_password_hash("1234")))
        db.commit()

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

@app.context_processor
def inject_globals():
    return {"today": date.today().isoformat()}

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("dashboard"))
        flash("Nom d'utilisateur ou mot de passe incorrect.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
@login_required
def dashboard():
    with get_db() as db:
        stats = {
            "total": db.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "active": db.execute("SELECT COUNT(*) FROM products WHERE status='Active'").fetchone()[0],
            "empty": db.execute("SELECT COUNT(*) FROM products WHERE quantity=0").fetchone()[0],
            "low": db.execute("SELECT COUNT(*) FROM products WHERE quantity>0 AND quantity<=minimum").fetchone()[0],
        }
        alerts = db.execute("""SELECT * FROM products
            WHERE quantity<=minimum OR (expiry IS NOT NULL AND expiry!='' AND expiry<=?)
            ORDER BY quantity ASC LIMIT 8""", (date.today().isoformat(),)).fetchall()
        movements = db.execute("SELECT * FROM movements ORDER BY id DESC LIMIT 6").fetchall()
    return render_template("dashboard.html", stats=stats, alerts=alerts, movements=movements)

@app.route("/products")
@login_required
def products():
    q = request.args.get("q", "").strip()
    with get_db() as db:
        rows = db.execute("""SELECT * FROM products
            WHERE name LIKE ? OR category LIKE ? OR reference LIKE ?
            ORDER BY id DESC""", (f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
    return render_template("products.html", products=rows, q=q)

@app.route("/products/new", methods=["GET", "POST"])
@app.route("/products/<int:pid>/edit", methods=["GET", "POST"])
@login_required
def product_form(pid=None):
    product = None
    with get_db() as db:
        if pid:
            product = db.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
            if not product:
                flash("Produit introuvable.", "danger")
                return redirect(url_for("products"))
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            try:
                price = float(request.form.get("price") or 0)
                quantity = int(request.form.get("quantity") or 0)
                minimum = int(request.form.get("minimum") or 0)
                expiry = request.form.get("expiry", "").strip()
                if not name: raise ValueError("Le nom du produit est obligatoire.")
                if price < 0 or quantity < 0 or minimum < 0: raise ValueError("Les valeurs ne peuvent pas être négatives.")
                if expiry: date.fromisoformat(expiry)
                values = (name, request.form.get("category","").strip(),
                          request.form.get("reference","").strip(), price, quantity,
                          minimum, request.form.get("unit","").strip(), expiry,
                          request.form.get("status","Active"))
                if pid:
                    db.execute("""UPDATE products SET name=?,category=?,reference=?,price=?,
                        quantity=?,minimum=?,unit=?,expiry=?,status=? WHERE id=?""", values + (pid,))
                    flash("Produit modifié avec succès.", "success")
                else:
                    db.execute("""INSERT INTO products(name,category,reference,price,quantity,
                        minimum,unit,expiry,status) VALUES(?,?,?,?,?,?,?,?,?)""", values)
                    flash("Produit ajouté avec succès.", "success")
                db.commit()
                return redirect(url_for("products"))
            except (ValueError, sqlite3.IntegrityError) as e:
                flash(str(e) or "Veuillez vérifier les données.", "danger")
    return render_template("product_form.html", product=product)

@app.route("/products/<int:pid>/delete", methods=["POST"])
@login_required
def product_delete(pid):
    with get_db() as db:
        used = db.execute("SELECT COUNT(*) FROM movements WHERE product_id=?", (pid,)).fetchone()[0]
        if used:
            flash("Impossible de supprimer ce produit : il possède un historique de mouvements. Désactivez-le plutôt.", "warning")
        else:
            db.execute("DELETE FROM products WHERE id=?", (pid,))
            db.commit()
            flash("Produit supprimé.", "success")
    return redirect(url_for("products"))

@app.route("/movements", methods=["GET", "POST"])
@login_required
def movements():
    with get_db() as db:
        if request.method == "POST":
            try:
                pid = int(request.form["product_id"])
                qty = int(request.form["quantity"])
                kind = request.form["movement"]
                product = db.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                if not product: raise ValueError("Produit introuvable.")
                if qty <= 0: raise ValueError("La quantité doit être supérieure à zéro.")
                if kind not in ("Entrée", "Sortie"): raise ValueError("Type de mouvement invalide.")
                if kind == "Sortie" and qty > product["quantity"]: raise ValueError("Stock insuffisant.")
                new_qty = product["quantity"] + qty if kind == "Entrée" else product["quantity"] - qty
                db.execute("UPDATE products SET quantity=? WHERE id=?", (new_qty, pid))
                db.execute("""INSERT INTO movements(product_id,product_name,movement,quantity,movement_date,note)
                    VALUES(?,?,?,?,?,?)""", (pid, product["name"], kind, qty, date.today().isoformat(), request.form.get("note","").strip()))
                db.commit()
                flash("Mouvement enregistré et stock mis à jour.", "success")
            except (ValueError, KeyError) as e:
                flash(str(e), "danger")
            return redirect(url_for("movements"))
        products = db.execute("SELECT id,name,quantity FROM products ORDER BY name").fetchall()
        rows = db.execute("SELECT * FROM movements ORDER BY id DESC").fetchall()
    return render_template("movements.html", products=products, movements=rows)

@app.route("/staff", methods=["GET", "POST"])
@login_required
def staff():
    with get_db() as db:
        if request.method == "POST":
            name = request.form.get("name","").strip()
            if name:
                db.execute("INSERT INTO staff(name,job,phone,email) VALUES(?,?,?,?)",
                           (name, request.form.get("job",""), request.form.get("phone",""), request.form.get("email","")))
                db.commit(); flash("Personnel ajouté.", "success")
            else: flash("Le nom est obligatoire.", "danger")
            return redirect(url_for("staff"))
        rows = db.execute("SELECT * FROM staff ORDER BY id DESC").fetchall()
    return render_template("staff.html", rows=rows)

@app.route("/staff/<int:item_id>/delete", methods=["POST"])
@login_required
def staff_delete(item_id):
    with get_db() as db:
        db.execute("DELETE FROM staff WHERE id=?", (item_id,)); db.commit()
    flash("Personnel supprimé.", "success")
    return redirect(url_for("staff"))

@app.route("/suppliers", methods=["GET", "POST"])
@login_required
def suppliers():
    with get_db() as db:
        if request.method == "POST":
            name = request.form.get("name","").strip()
            if name:
                db.execute("INSERT INTO suppliers(name,phone,email,address) VALUES(?,?,?,?)",
                           (name, request.form.get("phone",""), request.form.get("email",""), request.form.get("address","")))
                db.commit(); flash("Fournisseur ajouté.", "success")
            else: flash("Le nom est obligatoire.", "danger")
            return redirect(url_for("suppliers"))
        rows = db.execute("SELECT * FROM suppliers ORDER BY id DESC").fetchall()
    return render_template("suppliers.html", rows=rows)

@app.route("/suppliers/<int:item_id>/delete", methods=["POST"])
@login_required
def supplier_delete(item_id):
    with get_db() as db:
        db.execute("DELETE FROM suppliers WHERE id=?", (item_id,)); db.commit()
    flash("Fournisseur supprimé.", "success")
    return redirect(url_for("suppliers"))

@app.route("/alerts")
@login_required
def alerts():
    with get_db() as db:
        rows = db.execute("SELECT * FROM products ORDER BY name").fetchall()
    results = []
    today_date = date.today()
    for p in rows:
        if p["quantity"] == 0:
            results.append(("Rupture de stock", p, "danger"))
        elif p["quantity"] <= p["minimum"]:
            results.append(("Stock faible", p, "warning"))
        if p["expiry"]:
            try:
                days = (date.fromisoformat(p["expiry"]) - today_date).days
                if days < 0: results.append(("Produit expiré", p, "danger"))
                elif days <= 30: results.append((f"Expiration dans {days} jour(s)", p, "warning"))
            except ValueError:
                results.append(("Date d'expiration invalide", p, "danger"))
    return render_template("alerts.html", alerts=results)

@app.route("/export/products.csv")
@login_required
def export_products():
    with get_db() as db:
        rows = db.execute("SELECT id,name,reference,category,price,quantity,minimum,unit,expiry,status FROM products ORDER BY name").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID","Produit","Référence","Catégorie","Prix DH","Quantité","Minimum","Unité","Expiration","Statut"])
    writer.writerows([tuple(r) for r in rows])
    return Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition":"attachment; filename=rapport_stock.csv"})

@app.route("/backup")
@login_required
def backup():
    if not os.path.exists(DB_PATH):
        flash("Base de données introuvable.", "danger")
        return redirect(url_for("dashboard"))
    return send_file(DB_PATH, as_attachment=True, download_name="laboratoire_backup.db")

if __name__ == "__main__":
    init_db()
    app.run(debug=True)
