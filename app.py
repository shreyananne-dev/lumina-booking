import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import urlencode

from flask import (Flask, flash, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-only-secret')

ADMIN_USER = 'admin'
ADMIN_PASSWORD_HASH = generate_password_hash(os.environ.get('ADMIN_PASSWORD', 'admin123'))

SERVICES = [
    ('Check-up and Cleaning', 600),
    ('Teeth Whitening', 4500),
    ('Root Canal Treatment', 5000),
    ('Braces Consultation', 500),
]
SERVICE_INFO = {
    'Check-up and Cleaning': ('30 min', 'A full examination with professional cleaning to keep teeth and gums healthy.', '🦷'),
    'Teeth Whitening': ('60 min', 'Safe, supervised whitening for a visibly brighter smile.', '✨'),
    'Root Canal Treatment': ('60 min', 'Gentle treatment that relieves pain and saves your natural tooth.', '🩺'),
    'Braces Consultation': ('30 min', 'Meet our orthodontist and get a clear plan with a transparent estimate.', '😁'),
}
DOCTORS = [
    ('Dr. Meera Kapoor', 'Lead Dentist'),
    ('Dr. Rohan Mehta', 'Root Canal Specialist'),
    ('Dr. Ananya Rao', 'Orthodontist'),
]
SLOTS = ['09:00', '10:00', '11:00', '12:00', '15:00', '16:00', '17:00', '18:00']
DB_FILE = 'bookings.db'


@contextmanager
def db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            service TEXT NOT NULL,
            doctor TEXT NOT NULL,
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending'
        )""")
        # The database itself refuses two active bookings for the same doctor and time
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
            ON bookings(doctor, date, time) WHERE status != 'Cancelled'""")


init_db()


def new_code():
    letters = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
    return 'LUM-' + ''.join(secrets.choice(letters) for _ in range(5))


def create_booking(name, phone, service, doctor, day, slot):
    for _ in range(5):
        code = new_code()
        try:
            with db() as conn:
                conn.execute(
                    'INSERT INTO bookings (code, name, phone, service, doctor, date, time) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (code, name, phone, service, doctor, day, slot))
            return code
        except sqlite3.IntegrityError:
            with db() as conn:
                taken = conn.execute(
                    "SELECT 1 FROM bookings WHERE doctor = ? AND date = ? AND time = ? "
                    "AND status != 'Cancelled'", (doctor, day, slot)).fetchone()
            if taken:
                return None
    return None


def calendar_link(b):
    start = datetime.strptime(b['date'] + ' ' + b['time'], '%Y-%m-%d %H:%M')
    end = start + timedelta(minutes=45)
    fmt = '%Y%m%dT%H%M%S'
    params = {
        'action': 'TEMPLATE',
        'text': b['service'] + ' at Lumina Dental Care',
        'dates': start.strftime(fmt) + '/' + end.strftime(fmt),
        'details': 'Booking code ' + b['code'] + ' with ' + b['doctor'],
    }
    return 'https://calendar.google.com/calendar/render?' + urlencode(params)


@app.route('/')
def index():
    return render_template('index.html', services=SERVICES, info=SERVICE_INFO, doctors=DOCTORS)


@app.route('/book', methods=['GET', 'POST'])
def book():
    today = date.today()
    max_day = today + timedelta(days=60)
    if request.method == 'POST':
        name = request.form['name'].strip()
        phone = request.form['phone'].strip()
        service = request.form['service']
        doctor = request.form['doctor']
        day = request.form['date']
        slot = request.form['time']

        try:
            chosen = date.fromisoformat(day)
        except ValueError:
            chosen = None

        if not name or not phone.isdigit() or len(phone) != 10:
            flash('Please enter your name and a 10-digit phone number.')
        elif (service not in SERVICE_INFO or doctor not in [d[0] for d in DOCTORS]
              or slot not in SLOTS or chosen is None):
            flash('Please choose a valid treatment, doctor, date and time.')
        elif chosen < today or chosen > max_day:
            flash('Please choose a date within the next 60 days.')
        elif chosen.weekday() == 6:
            flash('The clinic is closed on Sundays. Please choose another day.')
        elif chosen == today and slot <= datetime.now().strftime('%H:%M'):
            flash('That time has already passed. Please choose a later slot.')
        else:
            code = create_booking(name, phone, service, doctor, day, slot)
            if code:
                return redirect(url_for('success', code=code))
            flash('Sorry, that time was just taken. Please pick another one.')

    return render_template('book.html', services=SERVICES, doctors=DOCTORS, slots=SLOTS,
                           today=today.isoformat(), max_day=max_day.isoformat(),
                           selected=request.args.get('service', ''), form=request.form)


@app.route('/slots')
def slots():
    day = request.args.get('date', '')
    doctor = request.args.get('doctor', '')
    with db() as conn:
        rows = conn.execute(
            "SELECT time FROM bookings WHERE date = ? AND doctor = ? AND status != 'Cancelled'",
            (day, doctor)).fetchall()
    return jsonify([r['time'] for r in rows])


@app.route('/success/<code>')
def success(code):
    with db() as conn:
        b = conn.execute('SELECT * FROM bookings WHERE code = ?', (code,)).fetchone()
    if not b:
        return redirect(url_for('index'))
    return render_template('success.html', b=b, calendar=calendar_link(b))


@app.route('/manage', methods=['GET', 'POST'])
def manage():
    booking = None
    if request.method == 'POST':
        code = request.form['code'].strip().upper()
        phone = request.form['phone'].strip()
        with db() as conn:
            booking = conn.execute(
                'SELECT * FROM bookings WHERE code = ? AND phone = ?', (code, phone)).fetchone()
            if booking and request.form.get('action') == 'cancel' and booking['status'] != 'Cancelled':
                conn.execute("UPDATE bookings SET status = 'Cancelled' WHERE id = ?", (booking['id'],))
                flash('Your booking has been cancelled.')
                booking = conn.execute('SELECT * FROM bookings WHERE id = ?', (booking['id'],)).fetchone()
        if not booking:
            flash('We could not find a booking with that code and phone number.')
    return render_template('manage.html', booking=booking)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get('admin'):
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return wrapped


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        if (request.form['username'] == ADMIN_USER and
                check_password_hash(ADMIN_PASSWORD_HASH, request.form['password'])):
            session['admin'] = True
            return redirect(url_for('admin'))
        flash('Wrong username or password.')
    return render_template('login.html')


@app.route('/admin')
@login_required
def admin():
    today = date.today().isoformat()
    with db() as conn:
        rows = conn.execute('SELECT * FROM bookings ORDER BY date, time').fetchall()
    stats = {
        'total': len(rows),
        'pending': sum(1 for r in rows if r['status'] == 'Pending'),
        'today': sum(1 for r in rows if r['date'] == today and r['status'] != 'Cancelled'),
    }
    return render_template('admin.html', bookings=rows, stats=stats)


@app.route('/admin/status/<int:booking_id>/<action>', methods=['POST'])
@login_required
def set_status(booking_id, action):
    status = {'confirm': 'Confirmed', 'cancel': 'Cancelled'}.get(action)
    if status:
        with db() as conn:
            conn.execute('UPDATE bookings SET status = ? WHERE id = ?', (status, booking_id))
    return redirect(url_for('admin'))


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))


if __name__ == '__main__':
    app.run(debug=True)