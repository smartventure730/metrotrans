import os
import sqlite3
import uuid
import random
import csv
import io
import json
from datetime import datetime, timedelta, time
from flask import Flask, render_template_string, request, redirect, url_for, flash, session, abort, jsonify, Response
from werkzeug.security import generate_password_hash, check_password_hash
import pytz

app = Flask(__name__)
app.secret_key = 'transitflow_secure_matrix_key_2026'
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(BASE_DIR, 'transitflow.db')

# ---------------------------------------------------------
# DATABASE INITIALIZATION & RELATION MANAGEMENT
# ---------------------------------------------------------
def get_db_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initializes local transactional schemas and handles automated schema migrations."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    try:
        # Users Core Ledger
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                role TEXT DEFAULT 'user',
                balance REAL DEFAULT 0.0,
                cumulative_profit REAL DEFAULT 0.0,
                referral_commission REAL DEFAULT 0.0,
                ref_code TEXT UNIQUE NOT NULL,
                referred_by TEXT
            )
        ''')

        # --- MIGRATION: ADD FLEET AND USER INFO COLUMNS ---
        try:
            cursor.execute("ALTER TABLE users ADD COLUMN fleet_data TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute("ALTER TABLE users ADD COLUMN user_info TEXT")
        except sqlite3.OperationalError:
            pass
        
        # Merchant Channels Configuration Table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchant_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                phone_number TEXT NOT NULL,
                registered_name TEXT NOT NULL,
                is_active INTEGER DEFAULT 1
            )
        ''')
        
        # Deposits Management Table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS deposits (
                id TEXT PRIMARY KEY,
                user_id INTEGER,
                amount REAL,
                method TEXT,
                target_number TEXT,
                target_name TEXT,
                status TEXT DEFAULT 'Pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Withdrawals Management Table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS withdrawals (
                id TEXT PRIMARY KEY,
                user_id INTEGER,
                gross_amount REAL,
                tax_amount REAL,
                net_amount REAL,
                registered_name TEXT,
                status TEXT DEFAULT 'Pending',
                handling_agent TEXT DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        try:
            cursor.execute("ALTER TABLE withdrawals ADD COLUMN registered_name TEXT;")
        except sqlite3.OperationalError:
            pass
        
        # Asset Subscriptions / Fleet Allocations Table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                tier_name TEXT,
                cost REAL,
                daily_return REAL,
                activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                status TEXT DEFAULT 'Active',
                last_payout_date TEXT  
            )
        ''')
        
        try:
            cursor.execute("ALTER TABLE purchases ADD COLUMN last_payout_date TEXT;")
        except sqlite3.OperationalError:
            pass

        # DAILY ROLLING LOCKS MATRIX
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS daily_locked_profits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                purchase_id INTEGER,
                amount REAL,
                earned_at TIMESTAMP,
                unlock_at TIMESTAMP,
                status TEXT DEFAULT 'Locked'
            )
        ''')

        # App Settings
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        
        # Referral Single-Payout Validation Ledger
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS referral_payout_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uplink_id INTEGER,
                downlink_id INTEGER,
                commission_awarded REAL,
                purchased_tier TEXT,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(uplink_id, downlink_id)
            )
        ''')

        # Dynamic System Lock Tiers
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS coming_soon_tiers (
                tier_name TEXT PRIMARY KEY,
                price REAL,
                daily_return REAL,
                img TEXT,
                is_unlocked INTEGER DEFAULT 0
            )
        ''')

        # Permanent System Audit Archive & Operational Ledger Matrix
        cursor.execute("DROP TABLE IF EXISTS transaction_archive;")
        cursor.execute("""
            CREATE TABLE transaction_archive (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tx_type TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                notes TEXT,
                processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        # SECURITY PIN PATCH
        try:
            cursor.execute("ALTER TABLE users ADD COLUMN security_pin TEXT;")
        except sqlite3.OperationalError:
            pass

        # ADMINISTRATIVE BACKEND PROFILE AUTOMATION SEEDING
        cursor.execute("SELECT * FROM users WHERE role = 'admin'")
        if not cursor.fetchone():
            admin_pass = generate_password_hash("AdminSystem2026!", method='scrypt')
            cursor.execute('''
                INSERT INTO users (phone, password, role, ref_code, balance, cumulative_profit, referral_commission, security_pin)
                VALUES (?, ?, ?, ?, 0.0, 0.0, 0.0, '0000')
            ''', ("0700000000", admin_pass, "admin", "ADMINREF"))
            
        # DATA MATRIX SEEDING PROFILE PLATFORMS
        settings_defaults = {
            'whatsapp_link': 'https://chat.whatsapp.com/example',
            'telegram_link': 'https://t.me/example',
            'help_group_link': 'https://t.me/TransitFlow_Official_Help',
            'about_text': 'TransitFlow Logistics Group...'
        }
        for k, v in settings_defaults.items():
            cursor.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)", (k, v))

        coming_soon_defaults = [
            ("VIP 6", 1000000.0, 260000.0, "https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?w=500&auto=format&fit=crop&q=60", 0),
            ("VIP 7", 2000000.0, 550000.0, "https://images.unsplash.com/photo-1592838064575-70ed626d3a0e?w=500&auto=format&fit=crop&q=60", 0),
            ("VIP 8", 5000000.0, 1500000.0, "https://images.unsplash.com/photo-1501700493788-fa1a4fc9fe62?w=500&auto=format&fit=crop&q=60", 0)
        ]
        for tier_data in coming_soon_defaults:
            cursor.execute("INSERT OR IGNORE INTO coming_soon_tiers (tier_name, price, daily_return, img, is_unlocked) VALUES (?, ?, ?, ?, ?)", tier_data)
            
        conn.commit()
        print("[Database] Structural integrity validation verified completely.")
    except Exception as general_err:
        conn.rollback()
        print(f"CRITICAL: Database initialization encountered an error: {general_err}")
        raise general_err
    finally:
        conn.close()

init_db()

# Global Hardcoded Vehicles Map
VEHICLES_STATIC = {
    "VIP 1": {"price": 30000, "daily": 7500, "img": "https://images.unsplash.com/photo-1601584115197-04ecc0da31d7?w=500&auto=format&fit=crop&q=60"},
    "VIP 2": {"price": 60000, "daily": 15000, "img": "https://images.unsplash.com/photo-1532581291347-9c39cf10a73c?w=500&auto=format&fit=crop&q=60"},
    "VIP 3": {"price": 120000, "daily": 30000, "img": "https://images.unsplash.com/photo-1592838064575-70ed626d3a0e?w=500&auto=format&fit=crop&q=60"},
    "VIP 4": {"price": 250000, "daily": 62500, "img": "https://images.unsplash.com/photo-1586528116311-ad8dd3c8310d?w=500&auto=format&fit=crop&q=60"},
    "VIP 5": {"price": 500000, "daily": 125000, "img": "https://images.unsplash.com/photo-1544620347-c4fd4a3d5957?w=500&auto=format&fit=crop&q=60"}
}

def get_combined_vehicles():
    vehicles = VEHICLES_STATIC.copy()
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM coming_soon_tiers WHERE is_unlocked = 1")
        for row in cursor.fetchall():
            vehicles[row['tier_name']] = {
                "price": row['price'],
                "daily": row['daily_return'],
                "img": row['img']
            }
        conn.close()
    except:
        pass
    return vehicles

# ---------------------------------------------------------
# WITHDRAWAL TIMING CONTROLLER
# ---------------------------------------------------------
def check_withdrawal_window():
    uganda_tz = pytz.timezone('Africa/Kampala')
    now_uganda = datetime.now(uganda_tz).time()
    
    w1_start, w1_end = time(10, 0), time(11, 0) # 10:00 AM - 11:00 AM
    w2_start, w2_end = time(13, 0), time(14, 0) # 1:00 PM - 2:00 PM
    w3_start, w3_end = time(16, 0), time(18, 0) # 4:00 PM - 6:00 PM
    
    return (
        (w1_start <= now_uganda <= w1_end) or 
        (w2_start <= now_uganda <= w2_end) or 
        (w3_start <= now_uganda <= w3_end)
    )

# Autosecurity Wrappers
def login_required(f):
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash("Please log in to access this page.", "warning")
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper

def admin_required(f):
    def wrapper(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'admin':
            abort(403)
        return f(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper

# ---------------------------------------------------------
# ASYNCHRONOUS ENGINE
# ---------------------------------------------------------
@app.route('/api/live-metrics')
def live_metrics():
    conn = get_db_connection()
    cursor = conn.cursor()
    if 'user_id' in session and session.get('role') != 'admin':
        cursor.execute("SELECT balance, cumulative_profit FROM users WHERE id = ?", (session['user_id'],))
        user_data = cursor.fetchone()
        
        cursor.execute("SELECT status, amount FROM deposits WHERE user_id = ? ORDER BY created_at DESC LIMIT 5", (session['user_id'],))
        latest_deposits = [dict(r) for r in cursor.fetchall()]
        
        cursor.execute("SELECT status, gross_amount FROM withdrawals WHERE user_id = ? ORDER BY created_at DESC LIMIT 5", (session['user_id'],))
        latest_withdrawals = [dict(r) for r in cursor.fetchall()]
        
        conn.close()
        return jsonify({
            "status": "success",
            "balance": user_data['balance'] if user_data else 0,
            "profit": user_data['cumulative_profit'] if user_data else 0,
            "withdrawal_open": check_withdrawal_window(),
            "latest_deposits": latest_deposits,
            "latest_withdrawals": latest_withdrawals
        })
    elif session.get('role') == 'admin':
        cursor.execute("SELECT COUNT(*) FROM deposits WHERE status = 'Pending'")
        p_dep = cursor.fetchone()[0] or 0
        cursor.execute("SELECT COUNT(*) FROM withdrawals WHERE status = 'Pending'")
        p_wit = cursor.fetchone()[0] or 0
        
        cursor.execute("SELECT SUM(amount) FROM deposits WHERE status='Success'")
        total_inflow = cursor.fetchone()[0] or 0.0
        cursor.execute("SELECT SUM(gross_amount) FROM withdrawals WHERE status='Success'")
        total_outflow = cursor.fetchone()[0] or 0.0
        
        conn.close()
        return jsonify({
            "status": "success",
            "pending_deposits_count": p_dep,
            "pending_withdrawals_count": p_wit,
            "total_inflow": total_inflow,
            "total_outflow": total_outflow,
            "net_profit": total_inflow - total_outflow
        })
    return jsonify({"status": "unauthorized"}), 401

# ---------------------------------------------------------
# CORE SECURITY AUTHS
# ---------------------------------------------------------
@app.route('/register', methods=['GET', 'POST'])
def register():
    ref_param = request.args.get('ref', '')
    if request.method == 'POST':
        phone = request.form.get('phone').strip()
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        security_pin = request.form.get('security_pin', '').strip()
        referred_by = request.form.get('referred_by', '').strip()
        
        if not phone or not password or not confirm_password or not security_pin:
            flash("All entries, including your recovery security PIN, require accurate data input.", "danger")
            return redirect(url_for('register', ref=ref_param))
            
        if password != confirm_password:
            flash("Passwords do not match. Please verify credentials.", "danger")
            return redirect(url_for('register', ref=ref_param))
            
        if len(security_pin) < 4:
            flash("Security PIN must be at least 4 digits long.", "danger")
            return redirect(url_for('register', ref=ref_param))
            
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT id FROM transaction_archive 
            WHERE tx_type = 'ACCOUNT_SUSPENDED' AND notes LIKE ?
        """, (f'%"{phone}"%',))
        quarantined_record = cursor.fetchone()

        if quarantined_record:
            conn.close()
            flash("This phone number is flagged for administrative violations. Registration blocked until approved by Admin.", "danger")
            return redirect(url_for('register', ref=ref_param))

        cursor.execute("SELECT id FROM users WHERE phone = ?", (phone,))
        if cursor.fetchone():
            flash("This phone number is already registered.", "danger")
            conn.close()
            return redirect(url_for('register', ref=ref_param))
            
        if referred_by:
            cursor.execute("SELECT id FROM users WHERE ref_code = ?", (referred_by,))
            if not cursor.fetchone():
                flash("Invalid referral association token.", "danger")
                conn.close()
                return redirect(url_for('register', ref=ref_param))
        
        hashed_pw = generate_password_hash(password, method='scrypt')
        new_ref_code = str(uuid.uuid4())[:6].upper()
        
        cursor.execute('''
            INSERT INTO users (phone, password, ref_code, referred_by, security_pin, balance, cumulative_profit, referral_commission)
            VALUES (?, ?, ?, ?, ?, 0.0, 0.0, 0.0)
        ''', (phone, hashed_pw, new_ref_code, referred_by if referred_by else None, security_pin))
        
        conn.commit()
        conn.close()
        
        flash("Registration successful! Keep your secret PIN safe; it is needed to recover account access.", "success")
        return redirect(url_for('login'))
        
    return render_template_string(HTML_REGISTER, ref_param=ref_param)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        phone = request.form.get('phone').strip()
        password = request.form.get('password')
        
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE phone = ?", (phone,))
        user = cursor.fetchone()
        conn.close()
        
        if user and check_password_hash(user['password'], password):
            if user['role'] == 'purged':
                flash("Your account access has been suspended due to system violations.", "danger")
                return redirect(url_for('login'))
                
            session['user_id'] = user['id']
            session['phone'] = user['phone']
            session['role'] = user['role']
            
            if user['role'] == 'admin':
                return redirect(url_for('admin_panel'))
            return redirect(url_for('dashboard'))
        else:
            flash("Invalid credentials provided.", "danger")
            
    return render_template_string(HTML_LOGIN)

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        phone = request.form.get('phone', '').strip()
        user_input_pin = request.form.get('security_pin', '').strip()
        new_password = request.form.get('new_password', '').strip()
        confirm_password = request.form.get('confirm_password', '').strip()
        
        if not phone or not user_input_pin or not new_password or not confirm_password:
            flash("All authorization matrix fields are required.", "danger")
            return redirect(url_for('forgot_password'))
            
        if new_password != confirm_password:
            flash("New passwords do not match.", "danger")
            return redirect(url_for('forgot_password'))

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id, security_pin FROM users WHERE phone = ?", (phone,))
        user = cursor.fetchone()
        
        if user:
            try:
                stored_pin = user['security_pin']
                user_id = user['id']
            except (TypeError, KeyError, IndexError):
                user_id = user[0]
                stored_pin = user[1]

            stored_pin_str = str(stored_pin).strip() if stored_pin is not None else ""
            provided_pin_str = str(user_input_pin).strip()
            
            if not stored_pin_str or stored_pin_str.lower() == "none" or stored_pin_str == "":
                flash("This account profile does not have a security pin configured. Please contact support.", "danger")
                conn.close()
                return redirect(url_for('forgot_password'))
                
            if provided_pin_str != stored_pin_str:
                flash("Security authorization verification failed. Invalid Pin code.", "danger")
                conn.close()
                return redirect(url_for('forgot_password'))
            
            hashed_pw = generate_password_hash(new_password, method='scrypt')
            cursor.execute("UPDATE users SET password = ? WHERE id = ?", (hashed_pw, user_id))
            conn.commit()
            conn.close()
            
            flash("Account password updated successfully. You can now log in.", "success")
            return redirect(url_for('login'))
        else:
            flash("No registered terminal account found with that phone identity.", "danger")
            conn.close()
            return redirect(url_for('forgot_password'))
            
    return render_template_string(HTML_FORGOT_PASSWORD)

@app.route('/logout')
def logout():
    session.clear()
    flash("Session terminated smoothly.", "info")
    return redirect(url_for('login'))

# -------------------------------------------------------------
# ROLLING DAILY VALUE AND MATURATION PIPELINE ENGINE
# -------------------------------------------------------------
def process_daily_profits(user_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    uganda_tz = pytz.timezone('Africa/Kampala')
    now = datetime.now(uganda_tz)
    
    try:
        # ACCRUE REWARDS INTO INDIVIDUAL DAILY ROLLING SEGMENTS
        active_purchases = cursor.execute(
            "SELECT * FROM purchases WHERE user_id = ? AND status = 'Active'", 
            (user_id,)
        ).fetchall()
        
        for p in active_purchases:
            expires_at = datetime.strptime(p['expires_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=uganda_tz)
            
            if now >= expires_at:
                cursor.execute("UPDATE purchases SET status = 'Completed' WHERE id = ?", (p['id'],))
                continue
                
            last_payout_str = p['last_payout_date']
            if last_payout_str and len(last_payout_str) > 10:
                last_payout_time = datetime.strptime(last_payout_str, '%Y-%m-%d %H:%M:%S').replace(tzinfo=uganda_tz)
            else:
                last_payout_time = datetime.strptime(p['activated_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=uganda_tz)
                
            if now >= last_payout_time + timedelta(hours=24):
                hours_passed = (now - last_payout_time).total_seconds() / 3600
                days_due = int(hours_passed // 24)
                
                if days_due > 0:
                    daily_amt = p['daily_return'] * days_due
                    earned_time_str = now.strftime('%Y-%m-%d %H:%M:%S')
                    unlock_time_str = (now + timedelta(days=14)).strftime('%Y-%m-%d %H:%M:%S')
                    
                    cursor.execute('''
                        UPDATE users SET cumulative_profit = cumulative_profit + ? WHERE id = ?
                    ''', (daily_amt, user_id))
                    
                    cursor.execute('''
                        INSERT INTO daily_locked_profits (user_id, purchase_id, amount, earned_at, unlock_at, status)
                        VALUES (?, ?, ?, ?, ?, 'Locked')
                    ''', (user_id, p['id'], daily_amt, earned_time_str, unlock_time_str))
                    
                    cursor.execute('''
                        INSERT INTO transaction_archive (tx_type, amount, status, notes, processed_at)
                        VALUES ('Daily Return Locked', ?, 'Success', ?, ?)
                    ''', (daily_amt, f"Daily yield for {p['tier_name']} locked for 14-days.", earned_time_str))
                    
                    new_payout_checkpoint = last_payout_time + timedelta(days=days_due)
                    cursor.execute(
                        "UPDATE purchases SET last_payout_date = ? WHERE id = ?", 
                        (new_payout_checkpoint.strftime('%Y-%m-%d %H:%M:%S'), p['id'])
                    )

        # UNLEASH MATURED PACKAGES INTO CORE BALANCE PIPELINES
        matured_payouts = cursor.execute('''
            SELECT * FROM daily_locked_profits WHERE user_id = ? AND status = 'Locked'
        ''', (user_id,)).fetchall()
        
        for row in matured_payouts:
            unlock_at = datetime.strptime(row['unlock_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=uganda_tz)
            
            if now >= unlock_at:
                cursor.execute('UPDATE users SET balance = balance + ? WHERE id = ?', (row['amount'], user_id))
                cursor.execute("UPDATE daily_locked_profits SET status = 'Unlocked' WHERE id = ?", (row['id'],))
                
                cursor.execute('''
                    INSERT INTO transaction_archive (tx_type, amount, status, notes, processed_at)
                    VALUES ('Matured Payout Released', ?, 'Success', ?, ?)
                ''', (row['amount'], f"14-day lock cycle ended. Matured funds released.", now.strftime('%Y-%m-%d %H:%M:%S')))
                
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"[Engine Error] Failed to process dynamic yields: {e}")
        raise e
    finally:
        conn.close()

# ---------------------------------------------------------
# USER DASHBOARD VIEW
# ---------------------------------------------------------
@app.route('/')
@login_required
def dashboard():
    if session.get('role') == 'admin':
        return redirect(url_for('admin_panel'))
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE id = ?", (session['user_id'],))
    user = cursor.fetchone()
    
    if user is None:
        session.clear()
        flash("User validation trace broken. Re-authorization required.", "danger")
        conn.close()
        return redirect(url_for('login'))
    conn.close()
    
    process_daily_profits(session['user_id'])
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0.0) FROM daily_locked_profits WHERE user_id = ? AND status = 'Locked'", (session['user_id'],))
    total_locked_balance = cursor.fetchone()[0]
    
    cursor.execute("SELECT * FROM daily_locked_profits WHERE user_id = ? ORDER BY unlock_at ASC", (session['user_id'],))
    locked_profits_list = [dict(row) for row in cursor.fetchall()]
    
    cursor.execute("SELECT * FROM purchases WHERE user_id = ? ORDER BY activated_at DESC", (session['user_id'],))
    all_purchases = [dict(row) for row in cursor.fetchall()]
    
    uganda_tz = pytz.timezone('Africa/Kampala')
    now_uganda = datetime.now(uganda_tz)
    for p in all_purchases:
        act_date = datetime.strptime(p['activated_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=uganda_tz)
        p['days_held'] = max(0, (now_uganda - act_date).days)
        
    cursor.execute("SELECT * FROM deposits WHERE user_id = ? ORDER BY created_at DESC", (session['user_id'],))
    deposits = cursor.fetchall()
    
    cursor.execute("SELECT * FROM withdrawals WHERE user_id = ? ORDER BY created_at DESC", (session['user_id'],))
    withdrawals = cursor.fetchall()
    
    cursor.execute('''
        SELECT u.phone, COALESCE(r.commission_awarded, 0.0) as commission
        FROM users u
        LEFT JOIN referral_payout_history r ON r.downlink_id = u.id AND r.uplink_id = ?
        WHERE u.referred_by = ?
    ''', (session['user_id'], user['ref_code']))
    raw_team = cursor.fetchall()
    team_members = [{"masked_phone": f"****{t['phone'][-4:]}" if len(t['phone']) >= 4 else t['phone'], "commission": t['commission']} for t in raw_team]
    
    cursor.execute("SELECT COUNT(*), SUM(cost) FROM purchases WHERE user_id = ? AND status='Active'", (session['user_id'],))
    active_stats = cursor.fetchone()
    has_active_plan = active_stats[0] > 0
    
    cursor.execute("SELECT key, value FROM system_settings")
    settings = {row['key']: row['value'] for row in cursor.fetchall()}
    
    cursor.execute("SELECT * FROM coming_soon_tiers WHERE is_unlocked = 0")
    locked_tiers = cursor.fetchall()
    
    domain_url = request.url_root.rstrip('/')
    referral_link = f"{domain_url}/register?ref={user['ref_code']}"
    
    current_vehicles = get_combined_vehicles()
    conn.close()
    
    def format_ugx(val):
        return "{:,}".format(int(val or 0))
            
    return render_template_string(
        HTML_DASHBOARD, 
        user=user, 
        vehicles=current_vehicles, 
        locked_tiers=locked_tiers,
        deposits=deposits, 
        withdrawals=withdrawals, 
        team_members=team_members, 
        has_active_plan=has_active_plan,
        referral_link=referral_link,
        purchases=all_purchases,
        settings=settings,
        ugx=format_ugx,
        window_status=check_withdrawal_window(),
        total_locked_balance=total_locked_balance,
        locked_profits_list=locked_profits_list
    )

@app.route('/deposit', methods=['POST'])
@login_required
def deposit():
    try:
        amount = float(request.form.get('amount', '0'))
        method = request.form.get('method')
        
        if amount <= 0 or not method:
            flash("Invalid transaction properties.", "danger")
            return redirect(url_for('dashboard'))
            
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT phone_number, registered_name FROM merchant_channels WHERE provider = ? AND is_active = 1", (method,))
        active_channels = cursor.fetchall()
        
        if not active_channels:
            flash(f"No active channels open for {method}.", "danger")
            conn.close()
            return redirect(url_for('dashboard'))
            
        selected_channel = random.choice(active_channels)
        dep_id = str(uuid.uuid4())[:8].upper()
        
        cursor.execute('''
            INSERT INTO deposits (id, user_id, amount, method, target_number, target_name, status)
            VALUES (?, ?, ?, ?, ?, ?, 'Pending')
        ''', (dep_id, session['user_id'], amount, method, selected_channel['phone_number'], selected_channel['registered_name']))
        
        conn.commit()
        conn.close()
        flash(f"ORDER ACTIVE: Send UGX {amount:,.0f} to {selected_channel['registered_name']} on {selected_channel['phone_number']} ({method}).", "info")
    except Exception:
        flash("Transactional processing fault.", "danger")
        
    return redirect(url_for('dashboard'))

@app.route('/purchase', methods=['POST'])
@login_required
def purchase():
    tier = request.form.get('tier')
    all_available = get_combined_vehicles()
    
    if tier not in all_available:
        flash("Selection out of bounds or tier remains locked currently.", "danger")
        return redirect(url_for('dashboard'))
        
    cost = all_available[tier]['price']
    daily = all_available[tier]['daily']
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM users WHERE id = ?", (session['user_id'],))
    user_bal = cursor.fetchone()['balance']
    
    if user_bal >= cost:
        uganda_tz = pytz.timezone('Africa/Kampala')
        now_uganda = datetime.now(uganda_tz)
        
        activated_str = now_uganda.strftime('%Y-%m-%d %H:%M:%S')
        expiry_str = (now_uganda + timedelta(days=14)).strftime('%Y-%m-%d %H:%M:%S')
        last_payout_init_str = activated_str

        cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (cost, session['user_id']))
        cursor.execute('''
            INSERT INTO purchases (user_id, tier_name, cost, daily_return, activated_at, expires_at, status, last_payout_date)
            VALUES (?, ?, ?, ?, ?, ?, 'Active', ?)
        ''', (session['user_id'], tier, cost, daily, activated_str, expiry_str, last_payout_init_str))
        
        cursor.execute("SELECT referred_by FROM users WHERE id = ?", (session['user_id'],))
        user_info = cursor.fetchone()
        if user_info and user_info['referred_by']:
            cursor.execute("SELECT id FROM users WHERE ref_code = ?", (user_info['referred_by'],))
            uplink = cursor.fetchone()
            if uplink:
                cursor.execute("SELECT id FROM referral_payout_history WHERE uplink_id = ? AND downlink_id = ?", (uplink['id'], session['user_id']))
                if not cursor.fetchone():
                    comm_reward = cost * 0.36
                    cursor.execute('''
                        UPDATE users SET balance = balance + ?, referral_commission = referral_commission + ? WHERE id = ?
                    ''', (comm_reward, comm_reward, uplink['id']))
                    cursor.execute('''
                        INSERT INTO referral_payout_history (uplink_id, downlink_id, commission_awarded, purchased_tier)
                        VALUES (?, ?, ?, ?)
                    ''', (uplink['id'], session['user_id'], comm_reward, tier))
                    
        conn.commit()
        flash(f"Successfully allocated {tier} to your fleet configuration!", "success")
    else:
        flash("Insufficient balance to activate this truck configuration asset.", "danger")
            
    conn.close()
    return redirect(url_for('dashboard'))

@app.route('/withdraw', methods=['POST'])
@login_required
def withdraw():
    if not check_withdrawal_window():
        flash("ACCESS DENIED: Payouts are restricted outside standard processing hours (10-11 AM, 1-2 PM, 4-6 PM EAT).", "danger")
        return redirect(url_for('dashboard'))
        
    amount = float(request.form.get('amount', 0))
    registered_name = request.form.get('registered_name', '').strip()
    MIN_WITHDRAW = 15000
    
    if not registered_name:
        flash("Account verification error: Legal registered name must be provided.", "danger")
        return redirect(url_for('dashboard'))
        
    if amount < MIN_WITHDRAW:
        flash(f"Minimum payout requirement is UGX {MIN_WITHDRAW:,}.", "danger")
        return redirect(url_for('dashboard'))
        
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM purchases WHERE user_id = ?", (session['user_id'],))
    if cursor.fetchone()[0] == 0:
        flash("Account restriction: Payout requires an active or historical fleet allocation.", "danger")
        conn.close()
        return redirect(url_for('dashboard'))
        
    cursor.execute("SELECT balance FROM users WHERE id = ?", (session['user_id'],))
    current_balance = cursor.fetchone()['balance']
    
    if current_balance >= amount:
        tax = amount * 0.10
        net = amount - tax
        w_id = str(uuid.uuid4())[:8].upper()
        
        cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, session['user_id']))
        cursor.execute('''
            INSERT INTO withdrawals (id, user_id, gross_amount, tax_amount, net_amount, registered_name, status)
            VALUES (?, ?, ?, ?, ?, ?, 'Pending')
        ''', (w_id, session['user_id'], amount, tax, net, registered_name))
        conn.commit()
        flash("Withdrawal execution pipeline initialized. Processing order saved.", "warning")
    else:
        flash("Insufficient account ledger balance.", "danger")
        
    conn.close()
    return redirect(url_for('dashboard'))

# =====================================================================
# ADMINISTRATIVE BACKEND MANAGEMENT OPERATIONS TERMINAL
# =====================================================================
@app.route('/admin-operations-hq', methods=['GET', 'POST'])
@admin_required
def admin_panel():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add_channel':
            provider = request.form.get('provider')
            phone = request.form.get('phone')
            name = request.form.get('name')
            if provider and phone and name:
                cursor.execute("INSERT INTO merchant_channels (provider, phone_number, registered_name) VALUES (?, ?, ?)", (provider, phone, name))
                conn.commit()
                flash("Dynamic Routing Pipeline Channel Inserted.", "success")
                
        elif action == 'update_settings':
            whatsapp = request.form.get('whatsapp_link')
            telegram = request.form.get('telegram_link')
            help_link = request.form.get('help_group_link')
            cursor.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('whatsapp_link', ?)", (whatsapp,))
            cursor.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('telegram_link', ?)", (telegram,))
            cursor.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('help_group_link', ?)", (help_link,))
            conn.commit()
            flash("System Matrix Settings Refreshed.", "success")
            
        return redirect(url_for('admin_panel'))
        
    cursor.execute("SELECT deposits.*, users.phone FROM deposits JOIN users ON deposits.user_id = users.id WHERE deposits.status = 'Pending' ORDER BY created_at DESC")
    pending_deposits = cursor.fetchall()
    
    cursor.execute("SELECT withdrawals.*, users.phone FROM withdrawals JOIN users ON withdrawals.user_id = users.id WHERE withdrawals.status = 'Pending' ORDER BY created_at DESC")
    pending_withdrawals = cursor.fetchall()
    
    cursor.execute("SELECT deposits.*, users.phone FROM deposits JOIN users ON deposits.user_id = users.id WHERE deposits.status != 'Pending' ORDER BY created_at DESC")
    permanent_inflows = cursor.fetchall()
    
    cursor.execute("SELECT withdrawals.*, users.phone FROM withdrawals JOIN users ON withdrawals.user_id = users.id WHERE withdrawals.status != 'Pending' ORDER BY created_at DESC")
    permanent_outflows = cursor.fetchall()
    
    cursor.execute("SELECT * FROM merchant_channels")
    channels = cursor.fetchall()
    
    cursor.execute("SELECT id, phone, role, balance, referral_commission FROM users WHERE role != 'admin' AND role != 'purged' ORDER BY id DESC")
    system_users = cursor.fetchall()
    
    cursor.execute("SELECT id, phone, role FROM users WHERE role = 'purged' ORDER BY id DESC")
    purged_users = cursor.fetchall()
    
    cursor.execute("SELECT * FROM coming_soon_tiers")
    coming_soon_list = cursor.fetchall()
    
    cursor.execute("SELECT SUM(amount) FROM deposits WHERE status='Success'")
    daily_inflow = cursor.fetchone()[0] or 0.0
    cursor.execute("SELECT SUM(gross_amount) FROM withdrawals WHERE status='Success'")
    daily_outflow = cursor.fetchone()[0] or 0.0
    
    cursor.execute("SELECT key, value FROM system_settings")
    settings = {row['key']: row['value'] for row in cursor.fetchall()}
    
    cursor.execute("SELECT * FROM transaction_archive ORDER BY processed_at DESC")
    raw_archive_rows = cursor.fetchall()
    archive_history_list = []
    
    for row in raw_archive_rows:
        row_dict = dict(row)
        row_dict['target_phone'] = "N/A"
        if row_dict['tx_type'] == 'ACCOUNT_SUSPENDED':
            try:
                backup_data = json.loads(row_dict['notes'])
                row_dict['target_phone'] = backup_data.get('phone', 'Unknown')
            except Exception:
                row_dict['target_phone'] = "Parsing Error"
        archive_history_list.append(row_dict)
        
    remaining_profit_margin = daily_inflow - daily_outflow
    conn.close()
    
    def format_ugx(val):
        if int(val or 0) < 0:
            return "-{:,}".format(abs(int(val)))
        return "{:,}".format(int(val or 0))
        
    return render_template_string(
        HTML_ADMIN,
        deposits=pending_deposits,
        withdrawals=pending_withdrawals,
        inflows=permanent_inflows,
        outflows=permanent_outflows,
        channels=channels,
        users=system_users,
        purged_users=purged_users,
        coming_soon_list=coming_soon_list,
        inflow=daily_inflow,
        outflow=daily_outflow,
        profit=remaining_profit_margin,
        settings=settings,
        ugx=format_ugx,
        archive_history_list=archive_history_list
    )

@app.route('/admin/approve-deposit/<id>')
@admin_required
def approve_deposit(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM deposits WHERE id = ? AND status = 'Pending'", (id,))
    dep = cursor.fetchone()
    
    if dep:
        cursor.execute("UPDATE deposits SET status = 'Success' WHERE id = ?", (id,))
        cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (dep['amount'], dep['user_id']))
        cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('DEPOSIT_APPROVAL', ?, 'Success', ?)", (dep['amount'], f"Approved deposit ID: {id}"))
        conn.commit()
        flash("Deposit processed onto user node ledger successfully.", "success")
    else:
        flash("Deposit order entry either missing or already approved.", "danger")
    conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/admin/reject-deposit/<id>')
@admin_required
def reject_deposit(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE deposits SET status = 'Rejected' WHERE id = ?", (id,))
    cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('DEPOSIT_REJECTION', 0.0, 'Rejected', ?)", (f"Rejected deposit ID: {id}",))
    conn.commit()
    conn.close()
    flash("Deposit order set to rejected status successfully.", "info")
    return redirect(url_for('admin_panel'))

@app.route('/admin/approve-withdrawal/<id>')
@admin_required
def approve_withdrawal(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM withdrawals WHERE id = ? AND status = 'Pending'", (id,))
    wit = cursor.fetchone()
    
    if wit:
        cursor.execute("UPDATE withdrawals SET status = 'Success', handling_agent = ? WHERE id = ?", (session['phone'], id))
        cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('WITHDRAWAL_APPROVAL', ?, 'Success', ?)", (wit['gross_amount'], f"Approved payout order ID: {id}"))
        conn.commit()
        flash("Withdrawal marked as successfully released.", "success")
    else:
        flash("Withdrawal record not found.", "danger")
    conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/admin/reject-withdrawal/<id>')
@admin_required
def reject_withdrawal(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM withdrawals WHERE id = ? AND status = 'Pending'", (id,))
    wit = cursor.fetchone()
    
    if wit:
        cursor.execute("UPDATE withdrawals SET status = 'Rejected' WHERE id = ?", (id,))
        cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (wit['gross_amount'], wit['user_id']))
        cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('WITHDRAWAL_REJECTION', ?, 'Rejected', ?)", (wit['gross_amount'], f"Rejected payout order ID: {id}"))
        conn.commit()
        flash("Withdrawal request rejected. Funds returned to user balance matrix.", "info")
    else:
        flash("Withdrawal record execution failed.", "danger")
    conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/admin/toggle-channel/<int:id>')
@admin_required
def toggle_channel(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE merchant_channels SET is_active = 1 - is_active WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Routing configuration channel status toggled.", "success")
    return redirect(url_for('admin_panel'))

@app.route('/admin/toggle-tier/<tier_name>')
@admin_required
def toggle_tier(tier_name):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE coming_soon_tiers SET is_unlocked = 1 - is_unlocked WHERE tier_name = ?", (tier_name,))
    conn.commit()
    conn.close()
    flash("Dynamically targeted locks matrix configuration matrix updated.", "success")
    return redirect(url_for('admin_panel'))

@app.route('/admin/delete-channel/<int:id>')
@admin_required
def delete_channel(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM merchant_channels WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Channel entry dropped cleanly from router maps.", "warning")
    return redirect(url_for('admin_panel'))

@app.route('/admin/wipeout-user/<int:id>')
@admin_required
def wipeout_user(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE id = ?", (id,))
    target_user = cursor.fetchone()
    
    if target_user:
        backup_snapshot = {
            "id": target_user['id'],
            "phone": target_user['phone'],
            "balance": target_user['balance'],
            "cumulative_profit": target_user['cumulative_profit'],
            "referral_commission": target_user['referral_commission'],
            "ref_code": target_user['ref_code'],
            "referred_by": target_user['referred_by']
        }
        serialized_log = json.dumps(backup_snapshot)
        
        cursor.execute("UPDATE users SET role = 'purged', balance = 0.0, cumulative_profit = 0.0, referral_commission = 0.0 WHERE id = ?", (id,))
        cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('ACCOUNT_SUSPENDED', ?, 'Purged', ?)", (backup_snapshot['balance'], serialized_log))
        conn.commit()
        flash(f"User node safely quarantined and suspended. Metrics reset.", "danger")
    else:
        flash("Target user not found.", "danger")
        
    conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/admin/restore-user/<int:id>')
@admin_required
def restore_user(id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE id = ? AND role = 'purged'", (id,))
    user = cursor.fetchone()
    
    if user:
        cursor.execute("UPDATE users SET role = 'user' WHERE id = ?", (id,))
        cursor.execute("INSERT INTO transaction_archive (tx_type, amount, status, notes) VALUES ('ACCOUNT_RESTORED', 0.0, 'Restored', ?)", (f"Restored phone user account ID: {id}",))
        conn.commit()
        flash("User role reinstated successfully to active matrix.", "success")
    else:
        flash("Purged ledger reference could not be found.", "danger")
        
    conn.close()
    return redirect(url_for('admin_panel'))

@app.route('/admin/export-users')
@admin_required
def export_users():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, phone, role, balance, referral_commission, ref_code, referred_by FROM users")
    rows = cursor.fetchall()
    conn.close()
    
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['User ID', 'Phone Number', 'System Role', 'Capital Balance', 'Commission Earned', 'Personal Ref Code', 'Upline Sponsor Code'])
    
    for r in rows:
        writer.writerow([r['id'], r['phone'], r['role'], r['balance'], r['referral_commission'], r['ref_code'], r['referred_by']])
        
    response = Response(output.getvalue(), mimetype='text/csv')
    response.headers["Content-Disposition"] = f"attachment; filename=TransitFlow_User_Ledger_{datetime.now().strftime('%Y%md')}.csv"
    return response

# ---------------------------------------------------------
# INTERFACE FRONT-END MATRIX TEMPLATES
# ---------------------------------------------------------
HTML_LOGIN = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TransitFlow - Secure Terminal Gateway</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
        .auth-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; max-width: 400px; margin: 80px auto; padding: 30px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
        .form-control { background-color: #0d1117; border: 1px solid #30363d; color: #c9d1d9; }
        .form-control:focus { background-color: #0d1117; border-color: #58a6ff; color: #c9d1d9; box-shadow: none; }
        .btn-matrix { background-color: #238636; color: #ffffff; border: 1px solid rgba(240,246,252,0.1); fw-bold; }
        .btn-matrix:hover { background-color: #2ea44f; color: #ffffff; }
    </style>
</head>
<body>
<div class="container">
    <div class="auth-card">
        <h4 class="text-center text-white fw-bold mb-4">TransitFlow Gateway</h4>
        
        {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
                {% for category, message in messages %}
                    <div class="alert alert-{{ category }} small py-2" role="alert">{{ message }}</div>
                {% endfor %}
            {% endif %}
        {% endwith %}

        <form method="POST">
            <div class="mb-3">
                <label class="form-label small text-secondary">Phone Number</label>
                <input type="text" name="phone" class="form-control" required autocomplete="off">
            </div>
            <div class="mb-4">
                <label class="form-label small text-secondary">Security Password</label>
                <input type="password" name="password" class="form-control" required>
            </div>
            <button type="submit" class="btn btn-matrix w-100 mb-3 py-2 fw-bold">AUTHORIZE ENTRY</button>
        </form>
        <div class="text-center small mt-3">
            <span class="text-secondary">New operator node?</span> <a href="/register" class="text-decoration-none text-info">Register here</a>
        </div>
        <div class="text-center small mt-2">
            <a href="/forgot-password" class="text-decoration-none text-muted">Forgot Access Password?</a>
        </div>
    </div>
</div>
</body>
</html>
'''

HTML_REGISTER = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TransitFlow - Deploy New Node Matrix</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; }
        .auth-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; max-width: 440px; margin: 40px auto; padding: 30px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
        .form-control { background-color: #0d1117; border: 1px solid #30363d; color: #c9d1d9; }
        .form-control:focus { background-color: #0d1117; border-color: #58a6ff; color: #c9d1d9; box-shadow: none; }
        .btn-matrix { background-color: #238636; color: #ffffff; border: 1px solid rgba(240,246,252,0.1); }
        .btn-matrix:hover { background-color: #2ea44f; color: #ffffff; }
    </style>
</head>
<body>
<div class="container">
    <div class="auth-card">
        <h4 class="text-center text-white fw-bold mb-3">Register Ledger Terminal</h4>
        <p class="text-center text-secondary small mb-4">Initialize secure cryptographic connection pipelines</p>
        
        {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
                {% for category, message in messages %}
                    <div class="alert alert-{{ category }} small py-2" role="alert">{{ message }}</div>
                {% endfor %}
            {% endif %}
        {% endwith %}

        <form method="POST">
            <div class="mb-3">
                <label class="form-label small text-secondary">Mobile Telephone Identity</label>
                <input type="text" name="phone" class="form-control" placeholder="e.g. 07XXXXXXXX" required autocomplete="off">
            </div>
            <div class="row">
                <div class="col-6 mb-3">
                    <label class="form-label small text-secondary">Password Matrix</label>
                    <input type="password" name="password" class="form-control" required>
                </div>
                <div class="col-6 mb-3">
                    <label class="form-label small text-secondary">Confirm Pass</label>
                    <input type="password" name="confirm_password" class="form-control" required>
                </div>
            </div>
            <div class="mb-3">
                <label class="form-label small text-secondary">Recovery Validation Security PIN (4+ Digits)</label>
                <input type="text" name="security_pin" class="form-control" maxlength="8" placeholder="Keep this secret" required autocomplete="off">
            </div>
            <div class="mb-4">
                <label class="form-label small text-secondary">Affiliate Sponsor Token (Optional)</label>
                <input type="text" name="referred_by" class="form-control" value="{{ ref_param }}" autocomplete="off">
            </div>
            <button type="submit" class="btn btn-matrix w-100 py-2 fw-bold">DEPLOY NODE ENTRY</button>
        </form>
        <div class="text-center small mt-3">
            <span class="text-secondary">Already have terminal parameters?</span> <a href="/login" class="text-decoration-none text-info">Log in here</a>
        </div>
    </div>
</div>
</body>
</html>
'''

HTML_FORGOT_PASSWORD = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TransitFlow - Secure Terminal Matrix Recovery Gateway</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
        .auth-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; max-width: 440px; margin: 60px auto; padding: 30px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
        .form-control { background-color: #0d1117; border: 1px solid #30363d; color: #c9d1d9; }
        .form-control:focus { background-color: #0d1117; border-color: #58a6ff; color: #c9d1d9; box-shadow: none; }
        .btn-matrix { background-color: #21262d; color: #c9d1d9; border: 1px solid #30363d; }
        .btn-matrix:hover { background-color: #30363d; border-color: #8b949e; color: #fff; }
        .btn-execute { background-color: #238636; color: #fff; border: 1px solid rgba(240,246,252,0.1); }
        .btn-execute:hover { background-color: #2ea44f; }
    </style>
</head>
<body>
<div class="container">
    <div class="auth-card">
        <h4 class="text-center text-white fw-bold mb-2">Recover Node Connection</h4>
        <p class="text-center text-secondary small mb-4">Validate security PIN parameters to reinitialize credentials.</p>
        
        {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
                {% for category, message in messages %}
                    <div class="alert alert-{{ category }} small py-2" role="alert">{{ message }}</div>
                {% endfor %}
            {% endif %}
        {% endwith %}

        <form method="POST">
            <div class="mb-3">
                <label class="form-label small text-secondary">Registered Account Phone Identity</label>
                <input type="text" name="phone" class="form-control" required autocomplete="off" placeholder="07XXXXXXXX">
            </div>
            <div class="mb-3">
                <label class="form-label small text-secondary">Secret Recovery Authorization Security PIN</label>
                <input type="text" name="security_pin" class="form-control" required autocomplete="off" placeholder="Enter your 4+ digit PIN">
            </div>
            <div class="mb-3">
                <label class="form-label small text-secondary">New Security Password Matrix</label>
                <input type="password" name="new_password" class="form-control" required placeholder="Choose high-entropy characters">
            </div>
            <div class="mb-4">
                <label class="form-label small text-secondary">Confirm New Password</label>
                <input type="password" name="confirm_password" class="form-control" required placeholder="Verify choice">
            </div>
            <button type="submit" class="btn btn-execute w-100 py-2 fw-bold mb-3">OVERWRITE ACCESS CREDENTIALS</button>
            <a href="/login" class="btn btn-matrix w-100 py-2 small text-decoration-none text-center d-block">ABORT AND RETURN</a>
        </form>
    </div>
</div>
</body>
</html>
'''

HTML_DASHBOARD = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TransitFlow - Operator Fleet Ledger Dashboard</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; font-family: system-ui, -apple-system, sans-serif; }
        .navbar-brand-matrix { color: #ffffff; font-weight: 800; font-family: monospace; letter-spacing: 1px; }
        .dashboard-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 6px; }
        .vehicle-card { background-color: #161b22; border: 1px solid #30363d; transition: transform 0.2s; border-radius: 8px; overflow: hidden; }
        .vehicle-card:hover { transform: translateY(-4px); border-color: #8b949e; }
        .nav-tabs-custom .nav-link { color: #8b949e; border: none; font-weight: 600; font-size: 14px; }
        .nav-tabs-custom .nav-link.active { color: #58a6ff; border-bottom: 2px solid #58a6ff; background: none; }
        .badge-pending { background-color: rgba(241,196,15,0.15); color: #f1c40f; border: 1px solid rgba(241,196,15,0.3); }
        .badge-success { background-color: rgba(46,204,113,0.15); color: #2ecc71; border: 1px solid rgba(46,204,113,0.3); }
        .badge-danger { background-color: rgba(231,76,60,0.15); color: #e74c3c; border: 1px solid rgba(231,76,60,0.3); }
    </style>
</head>
<body>

<nav class="navbar navbar-dark bg-dark border-bottom border-secondary py-3 mb-4">
    <div class="container d-flex justify-content-between align-middle">
        <a class="navbar-brand navbar-brand-matrix text-success" href="#">TRANSITFLOW // CONTROL_ROOM</a>
        <div>
            <span class="text-secondary small me-3 font-monospace">NODE_ID: +{{ user.phone }}</span>
            <a href="/logout" class="btn btn-outline-danger btn-sm fw-bold px-3">DISCONNECT</a>
        </div>
    </div>
</nav>

<div class="container mb-5">
    {% with messages = get_flashed_messages(with_categories=true) %}
        {% if messages %}
            {% for category, message in messages %}
                <div class="alert alert-{{ category }} small py-2 shadow-sm" role="alert">{{ message }}</div>
            {% endfor %}
        {% endif %}
    {% endwith %}

    <div class="row g-3 mb-4">
        <div class="col-md-4">
            <div class="dashboard-card p-4 d-flex flex-column h-100">
                <span class="text-secondary text-uppercase small tracking-wider fw-bold">Withdrawable Ledger Balance</span>
                <h2 class="text-white fw-bold my-2 font-monospace text-success">UGX {{ ugx(user.balance) }}</h2>
                <p class="text-muted small mt-auto mb-0">Matured rolling profits fully cleared for transaction routing.</p>
            </div>
        </div>
        <div class="col-md-4">
            <div class="dashboard-card p-4 d-flex flex-column h-100">
                <span class="text-secondary text-uppercase small tracking-wider fw-bold">14-Day Dynamic Rolling Locked Yields</span>
                <h2 class="text-warning fw-bold my-2 font-monospace">UGX {{ ugx(total_locked_balance) }}</h2>
                <p class="text-muted small mt-auto mb-0">Currently held in structural compliance lockup pipelines before maturation cycles release.</p>
            </div>
        </div>
        <div class="col-md-4">
            <div class="dashboard-card p-4 d-flex flex-column h-100">
                <span class="text-secondary text-uppercase small tracking-wider fw-bold">Total Platform Value Cumulative Profit</span>
                <h2 class="text-info fw-bold my-2 font-monospace">UGX {{ ugx(user.cumulative_profit + user.referral_commission) }}</h2>
                <span class="text-secondary small">Affiliate Earnings Matrix: <b class="text-white">UGX {{ ugx(user.referral_commission) }}</b></span>
            </div>
        </div>
    </div>

    <div class="row g-4 mb-5">
        <div class="col-md-6">
            <div class="dashboard-card p-4 h-100">
                <h5 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Load Assets (Deposit Network Ledger)</h5>
                <form action="/deposit" method="POST">
                    <div class="mb-3">
                        <label class="form-label text-secondary small">Funding Matrix Capital Amount (UGX)</label>
                        <input type="number" name="amount" min="10000" class="form-control bg-dark border-secondary text-white font-monospace" placeholder="Enter amount to seed" required>
                    </div>
                    <div class="mb-4">
                        <label class="form-label text-secondary small">Gateway Channel Provider</label>
                        <select name="method" class="form-select bg-dark border-secondary text-white" required>
                            <option value="MTN Mobile Money">MTN Mobile Money Pipeline</option>
                            <option value="Airtel Money">Airtel Money Routing Core</option>
                        </select>
                    </div>
                    <button type="submit" class="btn btn-success w-100 fw-bold py-2">INITIALIZE DEPOSIT TUNNEL</button>
                </form>
            </div>
        </div>
        <div class="col-md-6">
            <div class="dashboard-card p-4 h-100">
                <h5 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Initialize Value Distribution (Withdrawal Pipeline)</h5>
                {% if window_status %}
                    <div class="alert alert-success small py-2 mb-3 font-monospace">OPERATIONAL GATEWAY OPEN: Transmission channel ready for transfer requests.</div>
                {% else %}
                    <div class="alert alert-danger small py-2 mb-3 font-monospace">GATEWAY LOCKED: Channels restricted outside standard processing windows (10-11 AM, 1-2 PM, 4-6 PM EAT).</div>
                {% endif %}
                <form action="/withdraw" method="POST">
                    <div class="mb-3">
                        <label class="form-label text-secondary small">Distribution Capital Amount (UGX)</label>
                        <input type="number" name="amount" min="15000" class="form-control bg-dark border-secondary text-white font-monospace" placeholder="Min UGX 15,000" required>
                        <span class="text-muted text-mini font-monospace" style="font-size: 11px;">* Core compliance tax matrix deducts 10% structural handling fees automatically.</span>
                    </div>
                    <div class="mb-4">
                        <label class="form-label text-secondary small">Legal Registered Account Holder Name</label>
                        <input type="text" name="registered_name" class="form-control bg-dark border-secondary text-white" placeholder="Provide complete matching identity credentials" required autocomplete="off">
                    </div>
                    <button type="submit" class="btn btn-outline-warning w-100 fw-bold py-2" {% if not window_status %}disabled{% endif %}>EXECUTE TRANSFER PROTOCOL</button>
                </form>
            </div>
        </div>
    </div>

    <h4 class="text-white fw-bold mb-3">Available Fleet Infrastructure Allocations</h4>
    <div class="row row-cols-1 row-cols-md-3 g-4 mb-5">
        {% for tier_name, data in vehicles.items() %}
        <div class="col">
            <div class="vehicle-card h-100 d-flex flex-column">
                <img src="{{ data.img }}" class="card-img-top" style="height: 180px; object-fit: cover;" alt="Logistics Unit">
                <div class="card-body p-3 d-flex flex-column flex-grow-1">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <h5 class="text-white fw-bold mb-0 font-monospace">{{ tier_name }}</h5>
                        <span class="badge bg-success font-monospace px-2 py-1">14 DAYS CONTRACT</span>
                    </div>
                    <div class="bg-dark p-2 rounded mb-3 border border-secondary">
                        <div class="d-flex justify-content-between small"><span class="text-secondary">Unit Cost Matrix:</span><span class="text-white fw-bold font-monospace">UGX {{ ugx(data.price) }}</span></div>
                        <div class="d-flex justify-content-between small mt-1"><span class="text-secondary">24h Return Stream:</span><span class="text-success fw-bold font-monospace">UGX {{ ugx(data.daily) }} / day</span></div>
                        <div class="d-flex justify-content-between small border-top border-secondary pt-1 mt-1 font-monospace text-uppercase fw-bold text-info" style="font-size:12px;"><span>Gross Target Revenue:</span><span>UGX {{ ugx(data.daily * 14) }}</span></div>
                    </div>
                    <form action="/purchase" method="POST" class="mt-auto">
                        <input type="hidden" name="tier" value="{{ tier_name }}">
                        <button type="submit" class="btn btn-primary w-100 fw-bold font-monospace small">COMMISSION VEHICLE</button>
                    </form>
                </div>
            </div>
        </div>
        {% endfor %}
        {% for tier in locked_tiers %}
        <div class="col">
            <div class="vehicle-card h-100 opacity-50 border-danger d-flex flex-column">
                <div style="height: 180px; background:#1f242c; display:flex; align-items:center; justify-content:center;" class="text-secondary fw-bold text-uppercase font-monospace border-bottom border-secondary">LOCKED SYNDICATE BLOCK</div>
                <div class="card-body p-3 d-flex flex-column flex-grow-1">
                    <h5 class="text-muted fw-bold font-monospace">{{ tier.tier_name }} [COMING SOON]</h5>
                    <p class="text-danger small font-monospace">Allocation slot currently closed by dynamic governance keys.</p>
                </div>
            </div>
        </div>
        {% endfor %}
    </div>

    <div class="dashboard-card p-3 mb-5">
        <ul class="nav nav-tabs nav-tabs-custom border-bottom border-secondary mb-3" id="ledgerTabs" role="tablist">
            <li class="nav-item"><button class="nav-link active" id="fleet-tab" data-bs-toggle="tab" data-bs-target="#fleet-pane" type="button">ACTIVE ASSETS</button></li>
            <li class="nav-item"><button class="nav-link" id="locks-tab" data-bs-toggle="tab" data-bs-target="#locks-pane" type="button">ROLLING LOCK LEDGER</button></li>
            <li class="nav-item"><button class="nav-link" id="dep-tab" data-bs-toggle="tab" data-bs-target="#dep-pane" type="button">DEPOSIT PIPELINES</button></li>
            <li class="nav-item"><button class="nav-link" id="wit-tab" data-bs-toggle="tab" data-bs-target="#wit-pane" type="button">WITHDRAWAL RECORDS</button></li>
            <li class="nav-item"><button class="nav-link" id="team-tab" data-bs-toggle="tab" data-bs-target="#team-pane" type="button">AFFILIATE CONNECTIONS MATRIX</button></li>
        </ul>
        
        <div class="tab-content" id="ledgerTabsContent">
            <div class="tab-pane fade show active text-white" id="fleet-pane">
                <div class="table-responsive">
                    <table class="table table-dark table-striped table-hover align-middle small mb-0">
                        <thead><tr><th>Contract Token ID</th><th>Asset Classification</th><th>Purchase Value</th><th>Accrued Yield</th><th>Deployment Date</th><th>Expiry Date</th><th>Status</th></tr></thead>
                        <tbody>
                            {% for p in purchases %}
                            <tr>
                                <td class="font-monospace text-secondary">#TF-{{ p.id }}</td>
                                <td class="fw-bold">{{ p.tier_name }}</td>
                                <td class="text-info font-monospace">UGX {{ ugx(p.cost) }}</td>
                                <td class="text-success font-monospace">UGX {{ ugx(p.daily_return) }} / day</td>
                                <td class="font-monospace text-muted small">{{ p.activated_at }}</td>
                                <td class="font-monospace text-muted small">{{ p.expires_at }}</td>
                                <td><span class="badge {% if p.status == 'Active' %}badge-success{% else %}badge-danger{% endif %}">{{ p.status }}</span></td>
                            </tr>
                            {% else %}
                            <tr><td colspan="7" class="text-center text-secondary py-3">No asset matrices are deployed inside your terminal framework.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
            
            <div class="tab-pane fade" id="locks-pane">
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Yield Segment ID</th><th>Locked Amount</th><th>Earned At</th><th>Maturation Release Point</th><th>Status</th></tr></thead>
                        <tbody>
                            {% for r in locked_profits_list %}
                            <tr>
                                <td class="font-monospace text-secondary">#LK-{{ r.id }}</td>
                                <td class="text-warning font-monospace fw-bold">UGX {{ ugx(r.amount) }}</td>
                                <td class="font-monospace text-muted small">{{ r.earned_at }}</td>
                                <td class="font-monospace text-info small fw-bold">{{ r.unlock_at }}</td>
                                <td><span class="badge {% if r.status == 'Locked' %}badge-pending{% else %}badge-success{% endif %}">{{ r.status }}</span></td>
                            </tr>
                            {% else %}
                            <tr><td colspan="5" class="text-center text-secondary py-3">No rolling rewards currently processing inside structural lockup pipelines.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="tab-pane fade" id="dep-pane">
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Order ID</th><th>Method</th><th>Target Pay Channel</th><th>Amount</th><th>Pipeline Status</th><th>Timestamp</th></tr></thead>
                        <tbody>
                            {% for d in deposits %}
                            <tr>
                                <td class="font-monospace text-muted small">{{ d.id }}</td>
                                <td class="small">{{ d.method }}</td>
                                <td class="small font-monospace">{{ d.target_name }} ({{ d.target_number }})</td>
                                <td class="text-success font-monospace fw-bold">UGX {{ ugx(d.amount) }}</td>
                                <td><span class="badge {% if d.status == 'Pending' %}badge-pending{% elif d.status == 'Success' %}badge-success{% else %}badge-danger{% endif %}">{{ d.status }}</span></td>
                                <td class="text-muted font-monospace small">{{ d.created_at }}</td>
                            </tr>
                            {% else %}
                            <tr><td colspan="6" class="text-center text-secondary py-3">No historical deposits initiated on this node.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="tab-pane fade" id="wit-pane">
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Transfer Token ID</th><th>Registered Legal Beneficiary</th><th>Gross Amount</th><th>Handling Fee (10%)</th><th>Net Received</th><th>Status</th><th>Timestamp</th></tr></thead>
                        <tbody>
                            {% for w in withdrawals %}
                            <tr>
                                <td class="font-monospace text-muted small">{{ w.id }}</td>
                                <td class="fw-bold text-white small">{{ w.registered_name }}</td>
                                <td class="text-muted font-monospace small">UGX {{ ugx(w.gross_amount) }}</td>
                                <td class="text-danger font-monospace small">UGX {{ ugx(w.tax_amount) }}</td>
                                <td class="text-success font-monospace fw-bold">UGX {{ ugx(w.net_amount) }}</td>
                                <td><span class="badge {% if w.status == 'Pending' %}badge-pending{% elif w.status == 'Success' %}badge-success{% else %}badge-danger{% endif %}">{{ w.status }}</span></td>
                                <td class="text-muted font-monospace small">{{ w.created_at }}</td>
                            </tr>
                            {% else %}
                            <tr><td colspan="7" class="text-center text-secondary py-3">No historical distribution lines routed out from this terminal.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="tab-pane fade" id="team-pane">
                <div class="p-2 mb-3 bg-dark border border-secondary rounded">
                    <span class="text-secondary small d-block mb-1">Your Personal Affiliate Marketing Link Node Allocation:</span>
                    <input type="text" class="form-control text-info font-monospace small bg-black" value="{{ referral_link }}" readonly onclick="this.select();">
                    <span class="text-mini text-muted font-monospace d-block mt-1" style="font-size:11px;">* Earn an absolute 36% commission instantly credited upon affiliate downline package activations.</span>
                </div>
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Masked Downline Phone Node</th><th>Earned Uplink Bonus Matrix</th></tr></thead>
                        <tbody>
                            {% for t in team_members %}
                            <tr><td class="font-monospace">{{ t.masked_phone }}</td><td class="text-success font-monospace fw-bold">UGX {{ ugx(t.commission) }}</td></tr>
                            {% else %}
                            <tr><td colspan="2" class="text-center text-secondary py-3">No network nodes mapped to your unique sponsor link code yet.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>
</div>

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
'''

HTML_ADMIN = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TransitFlow - Operations HQ Platform Management Control Board</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; font-family: system-ui, sans-serif; }
        .panel-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 6px; }
        .form-control, .form-select { background-color: #0d1117; border: 1px solid #30363d; color: #c9d1d9; }
        .form-control:focus, .form-select:focus { background-color: #0d1117; border-color: #58a6ff; color: #c9d1d9; box-shadow: none; }
    </style>
</head>
<body>

<nav class="navbar navbar-dark bg-dark border-bottom border-secondary py-3 mb-4">
    <div class="container d-flex justify-content-between">
        <a class="navbar-brand text-danger font-monospace fw-bold" href="#">TRANSITFLOW // ADMIN_OPS_HQ</a>
        <div>
            <a href="/admin/export-users" class="btn btn-outline-info btn-sm fw-bold me-2">EXPORT SYSTEM LEDGER (.CSV)</a>
            <a href="/logout" class="btn btn-outline-danger btn-sm fw-bold">DISCONNECT TERMINAL</a>
        </div>
    </div>
</nav>

<div class="container mb-5">
    {% with messages = get_flashed_messages(with_categories=true) %}
        {% if messages %}
            {% for category, message in messages %}
                <div class="alert alert-{{ category }} small py-2 shadow-sm" role="alert">{{ message }}</div>
            {% endfor %}
        {% endif %}
    {% endwith %}

    <div class="row g-3 mb-4">
        <div class="col-md-4"><div class="panel-card p-3 text-center"><span class="text-secondary small d-block">Platform Inflow Volume</span><h3 class="text-success font-monospace fw-bold mt-1">UGX {{ ugx(inflow) }}</h3></div></div>
        <div class="col-md-4"><div class="panel-card p-3 text-center"><span class="text-secondary small d-block">Platform Outflow Volume</span><h3 class="text-danger font-monospace fw-bold mt-1">UGX {{ ugx(outflow) }}</h3></div></div>
        <div class="col-md-4"><div class="panel-card p-3 text-center"><span class="text-secondary small d-block">Net Running Margin Yield</span><h3 class="text-info font-monospace fw-bold mt-1">UGX {{ ugx(profit) }}</h3></div></div>
    </div>

    <div class="row g-4 mb-4">
        <div class="col-12 col-xl-6">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Pending Capital Inflow Requests</h6>
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Operator Node</th><th>Amount</th><th>Channel</th><th>Reference Target Params</th><th>Action Terminal</th></tr></thead>
                        <tbody>
                            {% for d in deposits %}
                            <tr>
                                <td class="font-monospace small">{{ d.phone }}</td>
                                <td class="text-success font-monospace fw-bold">UGX {{ ugx(d.amount) }}</td>
                                <td class="small">{{ d.method }}</td>
                                <td class="font-monospace text-muted small" style="font-size:11px;">To: {{ d.target_name }}<br>({{ d.target_number }})</td>
                                <td>
                                    <a href="/admin/approve-deposit/{{ d.id }}" class="btn btn-success btn-sm py-0 px-2 fw-bold font-monospace small mb-1 d-block text-center">APPROVE</a>
                                    <a href="/admin/reject-deposit/{{ d.id }}" class="btn btn-outline-danger btn-sm py-0 px-2 font-monospace small d-block text-center">REJECT</a>
                                </td>
                            </tr>
                            {% else %}
                            <tr><td colspan="5" class="text-center text-secondary py-3">No pending deposit orders discovered in the stream.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <div class="col-12 col-xl-6">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Pending Transfer Distribution Pipelines</h6>
                <div class="table-responsive">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Operator Node</th><th>Beneficiary Identity</th><th>Gross (Taxed)</th><th>Net Due</th><th>Action Terminal</th></tr></thead>
                        <tbody>
                            {% for w in withdrawals %}
                            <tr>
                                <td class="font-monospace small">{{ w.phone }}</td>
                                <td class="fw-bold small">{{ w.registered_name }}</td>
                                <td class="text-muted font-monospace small" style="font-size:11px;">UGX {{ ugx(w.gross_amount) }}<br>(-10% fee)</td>
                                <td class="text-warning font-monospace fw-bold">UGX {{ ugx(w.net_amount) }}</td>
                                <td>
                                    <a href="/admin/approve-withdrawal/{{ w.id }}" class="btn btn-warning btn-sm py-0 px-2 fw-bold font-monospace small mb-1 d-block text-center text-dark">RELEASE</a>
                                    <a href="/admin/reject-withdrawal/{{ w.id }}" class="btn btn-outline-danger btn-sm py-0 px-2 font-monospace small d-block text-center">REJECT</a>
                                </td>
                            </tr>
                            {% else %}
                            <tr><td colspan="5" class="text-center text-secondary py-3">No pending payout distribution pipelines discovered in the stream.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>

    <div class="row g-4 mb-4">
        <div class="col-md-4">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Add Channel Route Endpoint</h6>
                <form method="POST">
                    <input type="hidden" name="action" value="add_channel">
                    <div class="mb-2"><label class="small text-secondary mb-1">Provider Core</label><input type="text" name="provider" class="form-control form-control-sm" placeholder="e.g. MTN Mobile Money" required></div>
                    <div class="mb-2"><label class="small text-secondary mb-1">Target Account Number</label><input type="text" name="phone" class="form-control form-control-sm" placeholder="07XXXXXXXX" required></div>
                    <div class="mb-3"><label class="small text-secondary mb-1">Registered Legal Name</label><input type="text" name="name" class="form-control form-control-sm" placeholder="Merchant Corporate Title" required></div>
                    <button type="submit" class="btn btn-primary btn-sm w-100 fw-bold">CONNECT GATEWAY ROUTE</button>
                </form>
            </div>
        </div>

        <div class="col-md-4">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">System Framework Settings</h6>
                <form method="POST">
                    <input type="hidden" name="action" value="update_settings">
                    <div class="mb-2"><label class="small text-secondary mb-1">WhatsApp Community Link Node</label><input type="url" name="whatsapp_link" value="{{ settings.whatsapp_link }}" class="form-control form-control-sm"></div>
                    <div class="mb-2"><label class="small text-secondary mb-1">Telegram Announcements Matrix</label><input type="url" name="telegram_link" value="{{ settings.telegram_link }}" class="form-control form-control-sm"></div>
                    <div class="mb-3"><label class="small text-secondary mb-1">Help Desk Chat Connection</label><input type="url" name="help_group_link" value="{{ settings.help_group_link }}" class="form-control form-control-sm"></div>
                    <button type="submit" class="btn btn-info btn-sm w-100 fw-bold">COMMIT SETTINGS PARAMS</button>
                </form>
            </div>
        </div>

        <div class="col-md-4">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Governance Dynamic Tier Blocks</h6>
                <div class="table-responsive" style="max-height:190px; overflow-y:auto;">
                    <table class="table table-dark table-sm table-striped mb-0 align-middle small">
                        <thead><tr><th>Plan Block</th><th>Price Point</th><th>Status Matrix</th></tr></thead>
                        <tbody>
                            {% for tier in coming_soon_list %}
                            <tr>
                                <td class="font-monospace fw-bold">{{ tier.tier_name }}</td>
                                <td class="font-monospace text-mini" style="font-size:11px;">UGX {{ ugx(tier.price) }}</td>
                                <td>
                                    <a href="/admin/toggle-tier/{{ tier.tier_name }}" class="btn {% if tier.is_unlocked == 1 %}btn-success{% else %}btn-outline-secondary{% endif %} btn-sm py-0 px-2 font-monospace" style="font-size:11px;">
                                        {% if tier.is_unlocked == 1 %}OPEN{% else %}LOCK{% endif %}
                                    </a>
                                </td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>

    <div class="panel-card p-3 mb-4">
        <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Active Pipeline Deposit Routing Configurations</h6>
        <div class="table-responsive">
            <table class="table table-dark table-striped align-middle small mb-0">
                <thead><tr><th>Provider Channel</th><th>Target Routing Number</th><th>Target Merchant Identity Entity</th><th>Operational Pipeline Status</th><th>Drop Route</th></tr></thead>
                <tbody>
                    {% for c in channels %}
                    <tr>
                        <td class="fw-bold text-info">{{ c.provider }}</td>
                        <td class="font-monospace text-white">{{ c.phone_number }}</td>
                        <td class="small">{{ c.registered_name }}</td>
                        <td>
                            <a href="/admin/toggle-channel/{{ c.id }}" class="btn {% if c.is_active == 1 %}btn-success{% else %}btn-outline-warning{% endif %} btn-sm py-0 px-2 font-monospace small fw-bold">
                                {% if c.is_active == 1 %}ACTIVE / LIVE{% else %}OFFLINE / DISCONNECTED{% endif %}
                            </a>
                        </td>
                        <td><a href="/admin/delete-channel/{{ c.id }}" onclick="return confirm('Drop channel completely?');" class="btn btn-link link-danger py-0 px-1 font-monospace small text-decoration-none">DROP</a></td>
                    </tr>
                    {% else %}
                    <tr><td colspan="5" class="text-center text-secondary py-2">No hardware routing channel nodes registered currently.</td></tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>

    <div class="row g-4 mb-4">
        <div class="col-12 col-xl-8">
            <div class="panel-card p-3 h-100">
                <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Global Network Node Registry Ledger</h6>
                <div class="table-responsive" style="max-height: 400px; overflow-y: auto;">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Node ID</th><th>Phone Terminal Identity</th><th>Capital Weight</th><th>Affiliate Earnings</th><th>Admin Actions</th></tr></thead>
                        <tbody>
                            {% for u in users %}
                            <tr>
                                <td>{{ u.id }}</td>
                                <td class="font-monospace text-info fw-bold">{{ u.phone }}</td>
                                <td class="text-success font-monospace">UGX {{ ugx(u.balance) }}</td>
                                <td class="text-warning font-monospace">UGX {{ ugx(u.referral_commission) }}</td>
                                <td><a href="/admin/wipeout-user/{{ u.id }}" onclick="return confirm('Execute total account purge?');" class="btn btn-outline-danger btn-sm font-monospace py-0 px-2 small fw-bold">WIPEOUT ACCOUNT</a></td>
                            </tr>
                            {% else %}
                            <tr><td colspan="5" class="text-center text-secondary py-3">No active users located inside the ledger engine maps.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>

        <div class="col-12 col-xl-4">
            <div class="panel-card p-3 h-100">
                <h6 class="text-danger fw-bold border-bottom border-secondary pb-2 mb-3">Quarantined / Suspended Users Registry</h6>
                <div class="table-responsive" style="max-height: 400px; overflow-y: auto;">
                    <table class="table table-dark table-striped align-middle small mb-0">
                        <thead><tr><th>Node ID</th><th>Phone Node</th><th>Action</th></tr></thead>
                        <tbody>
                            {% for p in purged_users %}
                            <tr>
                                <td class="font-monospace text-muted">{{ p.id }}</td>
                                <td class="font-monospace text-danger fw-bold">{{ p.phone }}</td>
                                <td><a href="/admin/restore-user/{{ p.id }}" onclick="return confirm('Reinstate user profile back to operational pool?');" class="btn btn-success btn-sm font-monospace py-0 px-2 small fw-bold text-white">REINSTATE</a></td>
                            </tr>
                            {% else %}
                            <tr><td colspan="3" class="text-center text-secondary py-3">No profiles are currently processing within suspension or isolation states.</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>

    <div class="panel-card p-3">
        <h6 class="text-white fw-bold border-bottom border-secondary pb-2 mb-3">Permanent Secure Core Audit Logs Ledger History Matrix</h6>
        <div class="table-responsive" style="max-height: 350px; overflow-y: auto;">
            <table class="table table-dark table-striped align-middle small mb-0 font-monospace" style="font-size:12px;">
                <thead><tr><th>Audit Entry ID</th><th>Action Matrix Type</th><th>Value Metric</th><th>Target Phone Reference</th><th>Operation Narrative Log Details</th><th>Execution Point Timestamp</th></tr></thead>
                <tbody>
                    {% for item in archive_history_list %}
                    <tr>
                        <td class="text-muted">#ATX-{{ item.id }}</td>
                        <td class="fw-bold {% if 'REJECTION' in item.tx_type or 'SUSPENDED' in item.tx_type %}text-danger{% else %}text-info{% endif %}">{{ item.tx_type }}</td>
                        <td class="text-success fw-bold">UGX {{ ugx(item.amount) }}</td>
                        <td class="text-warning fw-bold">{{ item.target_phone }}</td>
                        <td class="text-light text-wrap small" style="max-width: 300px;">{{ item.notes }}</td>
                        <td class="text-muted small">{{ item.processed_at }}</td>
                    </tr>
                    {% else %}
                    <tr><td colspan="6" class="text-center text-secondary py-3">Permanent audit chain maps are completely clear.</td></tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>
</div>

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
'''

if __name__ == '__main__':
    app.run(debug=True)