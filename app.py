import time
import threading
import sqlite3
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from flask import Flask, render_template_string, request, redirect, url_for, session
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = 'super_secret_crypto_key_2026'

exchange = ccxt.binance({'rateLimit': 1200, 'enableRateLimit': True})
SYSTEM_SETTINGS = {"running": False}

# ==========================================
# 1. DATABASE MANAGEMENT (V2)
# ==========================================
def get_db_connection():
    conn = sqlite3.connect('trading_bot_v2.db')
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    # Added 'role' column (admin vs user)
    conn.execute('''CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT UNIQUE NOT NULL,
                        password TEXT NOT NULL,
                        role TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS signals (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        direction TEXT NOT NULL,
                        entry REAL NOT NULL,
                        sl REAL NOT NULL,
                        tp REAL NOT NULL,
                        status TEXT DEFAULT 'PENDING',
                        exit_price REAL)''')
    
    # Pre-seed Admin
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        conn.execute('INSERT INTO users (username, password, role) VALUES (?, ?, ?)', 
                     ("admin", generate_password_hash("admin123"), "admin"))
    conn.commit()
    conn.close()

# ==========================================
# 2. SCANNER ENGINE (Global Oracle)
# ==========================================
def fetch_and_analyze(symbol):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, '15m', limit=200)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['ema_200'] = df['close'].ewm(span=200, adjust=False).mean()
        df['ema_20'] = df['close'].ewm(span=20, adjust=False).mean()
        df['vol_avg'] = df['volume'].rolling(window=20).mean()
        hl, hc, lc = df['high'] - df['low'], np.abs(df['high'] - df['close'].shift()), np.abs(df['low'] - df['close'].shift())
        df['atr'] = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(window=14).mean()
        df['max_high_3'] = df['high'].shift(1).rolling(window=3).max()
        df['min_low_3'] = df['low'].shift(1).rolling(window=3).min()
        return df
    except Exception: return None

def background_scanner():
    already_alerted = set()
    while True:
        if not SYSTEM_SETTINGS["running"]:
            time.sleep(5)
            continue
        try:
            pairs = [s for s, t in exchange.fetch_tickers().items() if s.endswith('/USDT') and 'UP/' not in s and 'DOWN/' not in s and (t.get('quoteVolume',0) or 0) > 1000000]
            for symbol in pairs:
                if not SYSTEM_SETTINGS["running"]: break
                df = fetch_and_analyze(symbol)
                if df is None or len(df) < 50: continue
                closed, prev = df.iloc[-2], df.iloc[-3]
                alert_key = f"{symbol}_{closed['timestamp']}"
                if alert_key in already_alerted: continue
                
                vol_spike = closed['volume'] > (closed['vol_avg'] * 2.0)
                if (closed['close'] > closed['ema_200']) and (closed['close'] > closed['ema_20']) and (prev['close'] <= prev['ema_20']) and vol_spike and (closed['close'] > closed['max_high_3']):
                    save_signal(symbol, "BUY/LONG", closed['close'], closed['close'] - (2*closed['atr']), closed['close'] + (3*closed['atr']))
                    already_alerted.add(alert_key)
                elif (closed['close'] < closed['ema_200']) and (closed['close'] < closed['ema_20']) and (prev['close'] >= prev['ema_20']) and vol_spike and (closed['close'] < closed['min_low_3']):
                    save_signal(symbol, "SELL/SHORT", closed['close'], closed['close'] + (2*closed['atr']), closed['close'] - (3*closed['atr']))
                    already_alerted.add(alert_key)
                time.sleep(0.05)
            audit_active_signals()
            time.sleep(60)
        except Exception: time.sleep(10)

def save_signal(sym, dir, ent, sl, tp):
    conn = get_db_connection()
    conn.execute('INSERT INTO signals (timestamp, symbol, direction, entry, sl, tp) VALUES (?, ?, ?, ?, ?, ?)', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), sym, dir, ent, sl, tp))
    conn.commit()
    conn.close()

def audit_active_signals():
    conn = get_db_connection()
    pending = conn.execute("SELECT * FROM signals WHERE status = 'PENDING'").fetchall()
    if not pending: return conn.close()
    try:
        tickers = exchange.fetch_tickers()
        for r in pending:
            sym = r['symbol']
            if sym not in tickers: continue
            cp = tickers[sym]['last']
            status, exit_price = 'PENDING', None
            if "BUY" in r['direction']:
                if cp >= r['tp']: status, exit_price = 'WIN', r['tp']
                elif cp <= r['sl']: status, exit_price = 'LOSS', r['sl']
            else:
                if cp <= r['tp']: status, exit_price = 'WIN', r['tp']
                elif cp >= r['sl']: status, exit_price = 'LOSS', r['sl']
            if status != 'PENDING':
                conn.execute('UPDATE signals SET status = ?, exit_price = ? WHERE id = ?', (status, exit_price, r['id']))
        conn.commit()
    except Exception: pass
    finally: conn.close()

# ==========================================
# 3. PREMIUM UI TEMPLATES (Glassmorphism)
# ==========================================
CSS_THEME = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
    body { font-family: 'Inter', sans-serif; background: radial-gradient(circle at top left, #1e293b, #0f172a); color: #f8fafc; margin: 0; display: flex; min-height: 100vh; }
    .sidebar { width: 260px; background: rgba(30, 41, 59, 0.7); backdrop-filter: blur(10px); padding: 25px; border-right: 1px solid rgba(255,255,255,0.05); display:flex; flex-direction:column; box-shadow: 2px 0 15px rgba(0,0,0,0.2); }
    .sidebar h2 { color: #fff; font-size: 22px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 40px; text-shadow: 0 0 15px rgba(56, 189, 248, 0.5); }
    .sidebar h2 span { color: #38bdf8; }
    .sidebar a { display: block; color: #94a3b8; padding: 14px 18px; text-decoration: none; border-radius: 8px; margin-bottom: 10px; font-weight: 500; transition: all 0.3s ease; }
    .sidebar a:hover { background: rgba(56, 189, 248, 0.1); color: #38bdf8; transform: translateX(5px); }
    .main-content { flex: 1; padding: 50px; overflow-y: auto; }
    .card { background: rgba(30, 41, 59, 0.5); border: 1px solid rgba(255,255,255,0.05); backdrop-filter: blur(16px); border-radius: 16px; padding: 30px; box-shadow: 0 10px 30px rgba(0,0,0,0.3); margin-bottom: 30px; transition: transform 0.3s ease; }
    .card:hover { transform: translateY(-2px); border-color: rgba(255,255,255,0.1); }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; }
    th, td { padding: 16px; text-align: left; border-bottom: 1px solid rgba(255,255,255,0.05); }
    th { color: #94a3b8; font-size: 11px; text-transform: uppercase; letter-spacing: 1px; }
    .btn { padding: 12px 24px; border-radius: 8px; border: none; font-weight: 600; cursor: pointer; text-decoration: none; display: inline-block; transition: all 0.3s ease; box-shadow: 0 4px 15px rgba(0,0,0,0.2); }
    .btn-prime { background: linear-gradient(135deg, #3b82f6, #2563eb); color: white; }
    .btn-prime:hover { box-shadow: 0 0 20px rgba(59, 130, 246, 0.5); }
    .btn-danger { background: linear-gradient(135deg, #ef4444, #dc2626); color: white; }
    .btn-success { background: linear-gradient(135deg, #10b981, #059669); color: white; }
    .badge { padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; letter-spacing: 0.5px; }
    .bg-win { background: rgba(16, 185, 129, 0.1); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.2); }
    .bg-loss { background: rgba(239, 68, 68, 0.1); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.2); }
    .bg-pend { background: rgba(245, 158, 11, 0.1); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.2); }
    h1 { font-size: 32px; font-weight: 700; margin-bottom: 30px; background: -webkit-linear-gradient(#fff, #94a3b8); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
    input { width: 100%; padding: 14px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.1); background: rgba(15, 23, 42, 0.6); color: white; margin-bottom: 15px; box-sizing: border-box; font-family: 'Inter'; transition: border 0.3s ease; }
    input:focus { outline: none; border-color: #38bdf8; box-shadow: 0 0 10px rgba(56, 189, 248, 0.2); }
</style>
"""

AUTH_PAGE = f"""
<!DOCTYPE html><html><head><title>Sniper OS | Login</title>{CSS_THEME}
<style> body {{ justify-content: center; align-items: center; }} .auth-card {{ width: 380px; text-align:center; }} </style>
</head><body>
    <div class="card auth-card">
        <h2 style="margin-bottom:30px; font-size:24px;">Sniper <span>OS</span></h2>
        {{% if error %}}<div style="color:#ef4444; margin-bottom:20px; font-weight:600;">{{{{ error }}}}</div>{{% endif %}}
        <form method="POST">
            <input type="text" name="username" placeholder="Username" required>
            <input type="password" name="password" placeholder="Password" required>
            <button type="submit" class="btn btn-prime" style="width:100%; margin-top:10px;">Access Platform</button>
        </form>
    </div>
</body></html>
"""

def generate_layout(role, content):
    sidebar_links = """
        <a href="/dashboard">Live Oracle Signals</a>
        <a href="/history">Personal History</a>
    """
    if role == 'admin':
        sidebar_links += """
        <a href="/admin/system">Engine Control Center</a>
        <a href="/admin/users">User Management</a>
        """
    
    return f"""
    <!DOCTYPE html><html><head><title>Sniper OS</title>{CSS_THEME}</head><body>
        <div class="sidebar">
            <h2>Sniper <span>OS</span></h2>
            {sidebar_links}
            <div style="margin-top:auto; padding-top:20px; border-top:1px solid rgba(255,255,255,0.05);">
                <p style="margin:0 0 10px 0; font-size:12px; color:#94a3b8;">Logged in as: <b style="color:white;">{{{{ session['user'] }}}}</b></p>
                <a href="/logout" style="color:#f87171; padding:0;">Disconnect Session</a>
            </div>
        </div>
        <div class="main-content">{content}</div>
    </body></html>
    """

# ==========================================
# 4. WEB ROUTES
# ==========================================
@app.route('/')
def root(): return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (request.form['username'],)).fetchone()
        conn.close()
        if user and check_password_hash(user['password'], request.form['password']):
            session['user'], session['role'] = user['username'], user['role']
            return redirect(url_for('dashboard'))
        return render_template_string(AUTH_PAGE, error="Invalid credentials.")
    return render_template_string(AUTH_PAGE, error=None)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    if 'user' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    signals = conn.execute("SELECT * FROM signals ORDER BY id DESC LIMIT 15").fetchall()
    conn.close()
    
    content = """
    <h1>Live Oracle Feed</h1>
    <div class="card">
        <h3 style="margin-top:0;">High-Probability Market Scans</h3>
        <table>
            <thead><tr><th>Time</th><th>Asset</th><th>Action</th><th>Entry</th><th>Take Profit</th><th>Stop Loss</th><th>Result</th></tr></thead>
            <tbody>
                {% for s in signals %}
                <tr>
                    <td style="color:#94a3b8;">{{ s.timestamp.split(' ')[1] }}</td>
                    <td style="font-weight:700; color:white;">{{ s.symbol }}</td>
                    <td style="color: {% if 'BUY' in s.direction %}#34d399{% else %}#f87171{% endif %}">{{ s.direction }}</td>
                    <td>{{ s.entry }}</td><td style="color:#34d399;">{{ s.tp }}</td><td style="color:#f87171;">{{ s.sl }}</td>
                    <td><span class="badge {% if s.status=='WIN' %}bg-win{% elif s.status=='LOSS' %}bg-loss{% else %}bg-pend{% endif %}">{{ s.status }}</span></td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
    """
    return render_template_string(generate_layout(session['role'], content), signals=signals)

@app.route('/history')
def history():
    if 'user' not in session: return redirect(url_for('login'))
    conn = get_db_connection()
    signals = conn.execute("SELECT * FROM signals ORDER BY id DESC").fetchall()
    conn.close()
    
    content = """
    <h1>Historical Ledger</h1>
    <div class="card">
        <h3 style="margin-top:0;">Complete Trade History</h3>
        <table>
            <thead><tr><th>Date</th><th>Asset</th><th>Action</th><th>Entry</th><th>Status</th><th>Exit Price</th></tr></thead>
            <tbody>
                {% for s in signals %}
                <tr>
                    <td style="color:#94a3b8;">{{ s.timestamp }}</td>
                    <td style="font-weight:700;">{{ s.symbol }}</td>
                    <td style="color: {% if 'BUY' in s.direction %}#34d399{% else %}#f87171{% endif %}">{{ s.direction }}</td>
                    <td>{{ s.entry }}</td>
                    <td><span class="badge {% if s.status=='WIN' %}bg-win{% elif s.status=='LOSS' %}bg-loss{% else %}bg-pend{% endif %}">{{ s.status }}</span></td>
                    <td>{{ s.exit_price if s.exit_price else '--' }}</td>
                </tr>
                {% endfor %}
            </tbody>
        </table>
    </div>
    """
    return render_template_string(generate_layout(session['role'], content), signals=signals)

# --- ADMIN ONLY ROUTES ---
@app.route('/admin/system')
def admin_system():
    if session.get('role') != 'admin': return redirect(url_for('dashboard'))
    content = """
    <h1>Oracle Engine Control</h1>
    <div class="card" style="display:flex; justify-content:space-between; align-items:center;">
        <div>
            <h3 style="margin-top:0;">Background Scanner Thread</h3>
            <p style="color:#94a3b8;">Status: {% if running %}<span style="color:#34d399; font-weight:bold;">ONLINE</span>{% else %}<span style="color:#f87171; font-weight:bold;">OFFLINE</span>{% endif %}</p>
        </div>
        <div>
            {% if not running %} <a href="/admin/toggle/start" class="btn btn-success">Boot Engine</a>
            {% else %} <a href="/admin/toggle/stop" class="btn btn-danger">Halt Engine</a> {% endif %}
        </div>
    </div>
    """
    return render_template_string(generate_layout('admin', content), running=SYSTEM_SETTINGS["running"])

@app.route('/admin/toggle/<action>')
def toggle_system(action):
    if session.get('role') == 'admin':
        SYSTEM_SETTINGS["running"] = (action == 'start')
    return redirect(url_for('admin_system'))

@app.route('/admin/users', methods=['GET', 'POST'])
def admin_users():
    if session.get('role') != 'admin': return redirect(url_for('dashboard'))
    
    msg = ""
    if request.method == 'POST':
        un, pw, role = request.form['username'].strip(), request.form['password'].strip(), request.form['role']
        if un and pw:
            try:
                conn = get_db_connection()
                conn.execute('INSERT INTO users (username, password, role) VALUES (?, ?, ?)', (un, generate_password_hash(pw), role))
                conn.commit()
                conn.close()
                msg = f"<div class='badge bg-win' style='display:block; margin-bottom:20px;'>User {un} provisioned.</div>"
            except: msg = "<div class='badge bg-loss' style='display:block; margin-bottom:20px;'>Username exists.</div>"

    conn = get_db_connection()
    users = conn.execute("SELECT * FROM users").fetchall()
    conn.close()
    
    content = f"""
    <h1>Client Management</h1>
    {msg}
    <div class="card">
        <h3 style="margin-top:0;">Provision New Client Account</h3>
        <form method="POST" style="display:flex; gap:10px;">
            <input type="text" name="username" placeholder="Username" required style="margin:0;">
            <input type="text" name="password" placeholder="Password" required style="margin:0;">
            <select name="role" style="padding:14px; border-radius:8px; border:1px solid rgba(255,255,255,0.1); background:rgba(15, 23, 42, 0.6); color:white;">
                <option value="user">Standard User</option>
                <option value="admin">Administrator</option>
            </select>
            <button type="submit" class="btn btn-prime">Create User</button>
        </form>
    </div>
    <div class="card">
        <h3 style="margin-top:0;">Active Database Records</h3>
        <table>
            <thead><tr><th>ID</th><th>Username</th><th>Authorization Level</th></tr></thead>
            <tbody>
                {{% for u in users %}}
                <tr><td>#{{{{ u.id }}}}</td><td style="font-weight:700;">{{{{ u.username }}}}</td>
                <td><span class="badge {{{{ 'bg-pend' if u.role == 'admin' else 'bg-win' }}}}">{{{{ u.role.upper() }}}}</span></td></tr>
                {{% endfor %}}
            </tbody>
        </table>
    </div>
    """
    return render_template_string(generate_layout('admin', content), users=users)

if __name__ == '__main__':
    init_db()
    threading.Thread(target=background_scanner, daemon=True).start()
    app.run(host='0.0.0.0', port=5000, use_reloader=False)