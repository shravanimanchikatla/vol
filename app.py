import eventlet
eventlet.monkey_patch()

from flask import Flask, render_template, request, redirect, url_for, flash, session
import os
import json
from dotenv import load_dotenv
from models import db, User, Task, Report, BloodRequest
from flask_socketio import SocketIO, emit, join_room
from datetime import datetime

# Load environment variables
load_dotenv(override=True)

# Debug Logging for Render
import sys
print(f"DEBUG: PYTHONPATH: {sys.path}")
print(f"DEBUG: Current Directory: {os.getcwd()}")
print(f"DEBUG: Files in root: {os.listdir('.')}")
if os.path.exists('templates'):
    print(f"DEBUG: Templates folder found! Contents: {os.listdir('templates')}")
else:
    print("DEBUG: Templates folder NOT FOUND in root.")

app = Flask(__name__, 
            template_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates'),
            static_folder=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static'))
app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET_KEY', 'default-dev-key')
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='eventlet')

@socketio.on('join')
def on_join(data):
    user_id = data.get('user_id')
    if user_id:
        join_room(f"user_{user_id}")
        print(f"User {user_id} joined their private room.")

# Database Configuration
db_url = os.getenv('DATABASE_URL')
if db_url:
    # Ensure it uses pymysql driver
    if db_url.startswith('mysql://'):
        db_url = db_url.replace('mysql://', 'mysql+pymysql://', 1)
    
    # Remove incompatible ssl-mode argument if present (common in Aiven URIs)
    if 'ssl-mode=' in db_url:
        import re
        db_url = re.sub(r'[?&]ssl-mode=[^&]*', '', db_url)
    
    app.config['SQLALCHEMY_DATABASE_URI'] = db_url
    
    # Explicit SSL support for Aiven/Cloud DBs
    if "aivencloud.com" in db_url:
        app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
            "connect_args": {
                "ssl": {
                    "ssl_mode": "REQUIRED"
                }
            },
            "pool_pre_ping": True
        }
else:
    db_user = os.getenv('DB_USERNAME', 'root')
    db_pass = os.getenv('DB_PASSWORD', 'password')
    db_host = os.getenv('DB_HOST', 'localhost')
    db_name = os.getenv('DB_NAME', 'smart_volunteer_db')
    import urllib.parse
    db_pass_encoded = urllib.parse.quote_plus(db_pass)
    app.config['SQLALCHEMY_DATABASE_URI'] = f'mysql+pymysql://{db_user}:{db_pass_encoded}@{db_host}/{db_name}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

@app.after_request
def add_header(response):
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

db.init_app(app)

# Create tables and handle migrations
with app.app_context():
    try:
        db.create_all()
        
        # Manual migration for existing columns
        import sqlalchemy as sa
        engine = db.engine
        inspector = sa.inspect(engine)
        # Migration for user table
        columns_user = [c['name'] for c in inspector.get_columns('user')]
        expected_user = [
            ("blood_group", sa.String(5)), ("blood_type", sa.String(5)),
            ("is_emergency_donor", sa.Boolean()), ("last_donation_date", sa.DateTime()),
            ("emergency_alerts_enabled", sa.Boolean()), ("city", sa.String(100)),
            ("contact_number", sa.String(20)),
            ("accepted_at", sa.DateTime()), ("completed_at", sa.DateTime())
        ]
        for col_name, col_type in expected_user:
            if col_name not in columns_user:
                print(f"Migrating: Adding {col_name} to user table")
                with engine.connect() as conn:
                    conn.execute(sa.text(f"ALTER TABLE user ADD COLUMN {col_name} {col_type.compile(engine.dialect)}"))
                    conn.commit()

        # Migration for blood_request table
        if 'blood_request' in inspector.get_table_names():
            columns_br = [c['name'] for c in inspector.get_columns('blood_request')]
            
            # Safety Shield: If old columns exist, make them nullable so they don't block saves
            for old_col in ["blood_group_needed", "units_required", "urgency"]:
                if old_col in columns_br:
                    with engine.connect() as conn:
                        conn.execute(sa.text(f"ALTER TABLE blood_request MODIFY {old_col} VARCHAR(100) NULL"))
                        conn.commit()

            # Handle RENAME operations for old column names
            renames = [
                ("blood_group_needed", "blood_type_needed", sa.String(5)),
                ("units_required", "units_needed", sa.Integer()),
                ("urgency", "urgency_score", sa.Integer())
            ]
            
            with engine.connect() as conn:
                for old_name, new_name, col_type in renames:
                    if old_name in columns_br and new_name not in columns_br:
                        print(f"Migrating: Renaming {old_name} to {new_name} in blood_request")
                        conn.execute(sa.text(f"ALTER TABLE blood_request CHANGE {old_name} {new_name} {col_type.compile(engine.dialect)}"))
                        conn.commit()
                
                columns_br = [c['name'] for c in inspector.get_columns('blood_request')]
                expected_br = [
                    ("blood_type_needed", sa.String(5)), 
                    ("units_needed", sa.Integer()),
                    ("urgency_score", sa.Integer()),
                    ("accepted_at", sa.DateTime()),
                    ("completed_at", sa.DateTime())
                ]
                for col_name, col_type in expected_br:
                    if col_name not in columns_br:
                        print(f"Migrating: Adding {col_name} to blood_request table")
                        conn.execute(sa.text(f"ALTER TABLE blood_request ADD COLUMN {col_name} {col_type.compile(engine.dialect)}"))
                        conn.commit()

                # Migration for task table (New columns)
                columns_task = [c['name'] for c in inspector.get_columns('task')]
                expected_task = [
                    ("accepted_at", sa.DateTime()),
                    ("completed_at", sa.DateTime())
                ]
                for col_name, col_type in expected_task:
                    if col_name not in columns_task:
                        print(f"Migrating: Adding {col_name} to task table")
                        conn.execute(sa.text(f"ALTER TABLE task ADD COLUMN {col_name} {col_type.compile(engine.dialect)}"))
                        conn.commit()
                        
        print("Database initialized and migrated successfully.")
    except Exception as e:
        print(f"Error during database initialization/migration: {e}")

# Simple route for testing the base setup
@app.route('/')
def index():
    # Session Validation: Clear 'ghost' sessions for deleted users
    if 'user_id' in session:
        user = User.query.get(session['user_id'])
        if not user:
            session.clear()
            return redirect(url_for('index'))
    return render_template('index.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        password = request.form.get('password')
        role = request.form.get('role')
        skills = request.form.get('skills', '')

        if not email.endswith('@gmail.com'):
            flash('Only @gmail.com addresses are allowed.')
            return redirect(url_for('signup'))

        user = User.query.filter_by(email=email).first()
        if user:
            flash('Email address already exists')
            return redirect(url_for('signup'))

        new_user = User(name=name, email=email, role=role, skills=skills)
        new_user.set_password(password)

        db.session.add(new_user)
        db.session.commit()

        return redirect(url_for('login'))
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        user = User.query.filter_by(email=email).first()

        if user and user.check_password(password):
            session['user_id'] = user.id
            session['user_name'] = user.name
            session['user_role'] = user.role

            if user.role == 'organizer':
                return redirect(url_for('organizer_dashboard'))
            else:
                # Reliability Check: Reset assigned count if needed or update stats
                return redirect(url_for('volunteer_dashboard'))
        else:
            flash('Invalid email or password')
            return redirect(url_for('login'))

    return render_template('login.html')

@app.route('/forgot_password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email')
        flash(f'A password reset link has been sent to {email}')
        return redirect(url_for('login'))
    return render_template('forgot_password.html')

@app.route('/profile', methods=['GET', 'POST'])
def profile():
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    user = User.query.get(session['user_id'])
    
    if request.method == 'POST':
        user.name = request.form.get('name')
        user.city = request.form.get('city')
        user.contact_number = request.form.get('contact_number')
        
        if user.role == 'volunteer':
            user.skills = request.form.get('skills')
            selected_blood = request.form.get('blood_type')
            user.blood_group = selected_blood
            user.blood_type = selected_blood
            user.is_emergency_donor = 'is_emergency_donor' in request.form
            user.emergency_alerts_enabled = 'emergency_alerts_enabled' in request.form
            user.is_available = 'is_available' in request.form
            
            from datetime import datetime
            last_date = request.form.get('last_donation_date')
            if last_date:
                try:
                    user.last_donation_date = datetime.strptime(last_date, '%Y-%m-%d')
                except ValueError: pass
            
            # Privacy Shield Coordinates
            try:
                lat = request.form.get('base_latitude')
                if lat: user.base_latitude = float(lat)
            except ValueError: pass
            
            try:
                lng = request.form.get('base_longitude')
                if lng: user.base_longitude = float(lng)
            except ValueError: pass
            
            try:
                rad = request.form.get('response_radius_km')
                if rad: user.response_radius_km = int(rad)
            except ValueError: pass

        db.session.commit()
        flash("Profile updated successfully!")
        return redirect(url_for('profile'))
        
    return render_template('profile.html', user=user)



import math

def haversine(lat1, lon1, lat2, lon2):
    if not all([lat1, lon1, lat2, lon2]): return 0
    R = 6371  # Earth radius in km
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2) * math.sin(dlat/2) + math.cos(math.radians(lat1)) \
        * math.cos(math.radians(lat2)) * math.sin(dlon/2) * math.sin(dlon/2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

def auto_assign_task(task):
    print(f"DEBUG: Attempting auto-assign for task '{task.title}' at location '{task.location}'")
    # Find all available volunteers
    all_available = User.query.filter_by(role='volunteer', is_available=True).all()
    
    available_volunteers = []
    target_loc = task.location.strip().lower()
    
    for v in all_available:
        # Privacy Shield Matching
        if v.base_latitude and v.base_longitude and task.latitude and task.longitude:
            dist = haversine(v.base_latitude, v.base_longitude, task.latitude, task.longitude)
            if dist <= v.response_radius_km:
                available_volunteers.append(v)
        # Fallback to string matching
        elif v.location and v.location.strip().lower() == target_loc:
            available_volunteers.append(v)
    
    print(f"DEBUG: Scanned {len(all_available)} available volunteers. Found {len(available_volunteers)} matches for '{target_loc}'")
    
    if not available_volunteers:
        return None
        
    # Sort by points (highest first)
    best_volunteer = sorted(available_volunteers, key=lambda v: get_user_points(v.id), reverse=True)[0]
    
    print(f"DEBUG: Assigning task to {best_volunteer.name} (ID: {best_volunteer.id})")
    
    # Assign the task
    task.assigned_volunteer_id = best_volunteer.id
    task.status = 'assigned'
    task.accepted_at = datetime.utcnow() # Auto-assignment counts as acceptance
    best_volunteer.tasks_assigned_count = (best_volunteer.tasks_assigned_count or 0) + 1
    db.session.commit()

    # Emit real-time notification to the volunteer
    print(f"DEBUG: Emitting 'new_assignment' to room 'user_{best_volunteer.id}'")
    socketio.emit('new_assignment', {
        'title': task.title,
        'location': task.location,
        'urgency': task.urgency_score
    }, room=f"user_{best_volunteer.id}")

    return best_volunteer

@app.route('/delete_account', methods=['POST'])
def delete_account():
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    user = User.query.get(session['user_id'])
    if user:
        if user.role == 'volunteer':
            # Reset active tasks
            for task in user.tasks:
                if task.status == 'assigned':
                    task.status = 'open'
                    task.assigned_volunteer_id = None
            
            # Reset active blood donations
            from models import BloodRequest
            active_donations = BloodRequest.query.filter_by(assigned_donor_id=user.id).all()
            for br in active_donations:
                if br.status == 'Donor Assigned' or br.status == 'Reached Hospital':
                    br.status = 'Pending'
                    br.assigned_donor_id = None
                    
        db.session.delete(user)
        db.session.commit()
        session.clear()
        flash('Your account has been permanently deleted.')
        
    return redirect(url_for('index'))

@app.route('/delete_task/<int:task_id>', methods=['POST'])
def delete_task(task_id):
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    
    print(f"DEBUG: Attempting to delete task ID {task_id}...")
    task = Task.query.get_or_404(task_id)
    try:
        db.session.delete(task)
        db.session.commit()
        print(f"DEBUG: Task {task_id} deleted successfully.")
        flash("Task deleted successfully.")
    except Exception as e:
        print(f"DEBUG: Error deleting task {task_id}: {e}")
        db.session.rollback()
        flash("Error deleting task.")
        
    return redirect(url_for('organizer_view_tasks'))

@app.route('/unassign_task/<int:task_id>', methods=['POST'])
def unassign_task(task_id):
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    task = Task.query.get_or_404(task_id)
    task.assigned_volunteer_id = None
    task.status = 'open'
    db.session.commit()
    flash("Task unassigned and returned to the open pool.")
    return redirect(url_for('organizer_view_tasks'))

@app.route('/release_task/<int:task_id>', methods=['POST'])
def release_task(task_id):
    if 'user_id' not in session or session.get('user_role') != 'volunteer':
        return redirect(url_for('login'))
    task = Task.query.get_or_404(task_id)
    if task.assigned_volunteer_id == session['user_id']:
        task.assigned_volunteer_id = None
        task.status = 'open'
        
        user = User.query.get(session['user_id'])
        user.tasks_rejected = (user.tasks_rejected or 0) + 1
        
        db.session.commit()
        flash("You have released the task.")
    return redirect(url_for('volunteer_dashboard'))

@app.route('/bulk_delete_completed', methods=['POST'])
def bulk_delete_completed():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    Task.query.filter_by(status='completed').delete()
    db.session.commit()
    flash("All completed tasks have been cleaned up.")
    return redirect(url_for('organizer_view_tasks'))

@app.route('/logout')
def logout():
    session.clear()
    flash("You have been logged out.")
    response = redirect(url_for('index'))
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

import google.generativeai as genai
import pandas as pd
import PyPDF2
from werkzeug.utils import secure_filename

def extract_text_from_file(file):
    filename = secure_filename(file.filename)
    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    
    try:
        if ext == 'txt':
            return file.read().decode('utf-8')
        elif ext == 'csv':
            df = pd.read_csv(file)
            # Convert rows to narrative text for better AI understanding
            return "\n".join([", ".join([f"{col}: {val}" for col, val in row.items()]) for _, row in df.iterrows()])
        elif ext in ['xls', 'xlsx']:
            df = pd.read_excel(file)
            # Convert rows to narrative text for better AI understanding
            return "\n".join([", ".join([f"{col}: {val}" for col, val in row.items()]) for _, row in df.iterrows()])
        elif ext == 'pdf':
            reader = PyPDF2.PdfReader(file)
            text = ""
            for page in reader.pages:
                text += page.extract_text() + "\n"
            return text
        elif ext in ['mp3', 'wav', 'ogg', 'm4a']:
            return "AUDIO_FILE_DETECTED"
    except Exception as e:
        print(f"Error parsing file: {e}")
    return None

@app.route('/organizer')
def organizer_dashboard():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    
    briefing = session.pop('ai_briefing', None)
    blood_requests = BloodRequest.query.filter_by(ngo_id=session['user_id']).order_by(BloodRequest.created_at.desc()).all()
    # Count ONLY eligible donors for the mini-stats
    from datetime import datetime, timedelta
    ninety_days_ago = datetime.utcnow() - timedelta(days=90)
    eligible_donors_count = User.query.filter(
        User.role == 'volunteer',
        User.is_emergency_donor == True,
        (User.last_donation_date == None) | (User.last_donation_date <= ninety_days_ago)
    ).count()
    
    return render_template('organizer_dashboard.html', 
                           briefing=briefing, 
                           blood_requests=blood_requests, 
                           donor_count=eligible_donors_count)

@app.route('/organizer/blood_network')
def blood_network():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
        
    requests = BloodRequest.query.order_by(BloodRequest.created_at.desc()).all()
    
    # Filter for truly ELIGIBLE donors only
    from datetime import datetime, timedelta
    ninety_days_ago = datetime.utcnow() - timedelta(days=90)
    donors = User.query.filter(
        User.is_emergency_donor == True,
        (User.last_donation_date == None) | (User.last_donation_date <= ninety_days_ago)
    ).all()
    
    return render_template('blood_network.html', requests=requests, donors=donors)

@app.route('/organizer/generate_autopsy')
def generate_autopsy():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    # Simplified placeholder for autopsy
    return "AI Autopsy Report Generation - Work in Progress"

@app.route('/organizer/generate_briefing')
def generate_briefing():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    # Placeholder for briefing
    session['ai_briefing'] = "AI situation briefing generation is currently being optimized."
    return redirect(url_for('organizer_dashboard'))

@app.route('/volunteer')
def volunteer_dashboard():
    if 'user_id' not in session or session.get('user_role') != 'volunteer':
        return redirect(url_for('login'))
        
    user = User.query.get(session['user_id'])
    user_skills = [s.strip().lower() for s in (user.skills or "").split(',') if s.strip()]
    
    # Only show ACTIVE assignments (not completed)
    my_tasks = Task.query.filter_by(assigned_volunteer_id=user.id, status='assigned').all()
    all_open = Task.query.filter_by(status='open').order_by(Task.urgency_score.desc()).all()
    
    matched_tasks = []
    other_tasks = []
    
    for task in all_open:
        task_skills = [s.strip().lower() for s in (task.required_skills or "").split(',') if s.strip()]
        is_match = any(s in task_skills for s in user_skills) or "any" in task_skills or not user_skills
        if is_match: matched_tasks.append(task)
        else: other_tasks.append(task)
            
    # Blood Requests
    is_eligible, days_until_eligible = get_donor_eligibility(user)
    matched_blood = []
    accepted_donations = []
    
    if user.is_emergency_donor and user.blood_group and is_eligible:
        # Requests where user is compatible AND it's still pending
        matched_blood = BloodRequest.query.filter(
            BloodRequest.status == 'Pending',
            BloodRequest.blood_type_needed.in_([k for k, v in BLOOD_COMPATIBILITY.items() if user.blood_group in v])
        ).all()
        if user.city:
            matched_blood = [br for br in matched_blood if not br.city or br.city.lower() == user.city.lower()]

    # Requests that this specific volunteer has already accepted
    accepted_donations = BloodRequest.query.filter_by(assigned_donor_id=user.id).filter(BloodRequest.status != 'Completed').all()
    
    # All requests (for history table)
    all_requests = BloodRequest.query.filter_by(assigned_donor_id=user.id).all()
    
    # Community Count (eligible donors in same city)
    community_donor_count = User.query.filter_by(role='volunteer', is_emergency_donor=True, city=user.city).count()

    return render_template('volunteer_dashboard.html', 
                           user=user,
                           matched_tasks=matched_tasks, 
                           other_tasks=other_tasks, 
                           my_tasks=my_tasks,
                           matched_blood=matched_blood,
                           accepted_donations=accepted_donations,
                           all_requests=all_requests,
                           community_donor_count=community_donor_count,
                           is_eligible=is_eligible,
                           days_until_eligible=days_until_eligible)

@app.route('/organizer/tasks')
def organizer_view_tasks():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    tasks = Task.query.order_by(Task.created_at.desc()).all()
    return render_template('organizer_view_tasks.html', tasks=tasks)

@app.route('/organizer/roster')
def organizer_roster():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
    volunteers = User.query.filter_by(role='volunteer').order_by(User.id.desc()).all()
    return render_template('organizer_roster.html', volunteers=volunteers)

def get_user_points(user_id):
    completed_tasks = Task.query.filter_by(assigned_volunteer_id=user_id, status='completed').all()
    task_points = sum([t.urgency_score for t in completed_tasks])
    
    # Blood Donation Points (50 points per donation!)
    completed_blood = BloodRequest.query.filter_by(assigned_donor_id=user_id, status='Completed').count()
    blood_points = completed_blood * 50
    
    return task_points + blood_points

@app.route('/leaderboard')
def leaderboard():
    volunteers = User.query.filter_by(role='volunteer').all()
    leaderboard_data = sorted([{
        'name': vol.name,
        'skills': vol.skills,
        'tasks_completed': len([t for t in vol.tasks if t.status == 'completed']),
        'blood_donations': BloodRequest.query.filter_by(assigned_donor_id=vol.id, status='Completed').count(),
        'points': get_user_points(vol.id)
    } for vol in volunteers if get_user_points(vol.id) > 0], key=lambda x: x['points'], reverse=True)
    return render_template('leaderboard.html', leaderboard=leaderboard_data)

@app.route('/submit_report', methods=['POST'])
def submit_report():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
        
    raw_text = request.form.get('raw_text', '')
    file = request.files.get('report_file')
    
    # Better source selection: If text is provided, use it. If not, try the file.
    if raw_text.strip():
        combined_content = raw_text
    elif file and file.filename:
        combined_content = extract_text_from_file(file)
        if not combined_content:
            flash("Could not extract text from the uploaded file.")
            return redirect(url_for('organizer_dashboard'))
    else:
        combined_content = ""

    if not combined_content.strip():
        flash("Please provide some text or a file.")
        return redirect(url_for('organizer_dashboard'))

    print(f"DEBUG: Processing content (length: {len(combined_content)})")

    try:
        # Using the standard model name that most libraries recognize
        api_key = os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')
        genai.configure(api_key=api_key, transport='rest')
        
        # Smart Model Selector: Automatically find the best available model
        model_name = 'gemini-1.5-flash'
        try:
            available_models = [m.name for m in genai.list_models() if 'generateContent' in m.supported_generation_methods]
            print(f"DEBUG: Available models found: {available_models}")
            # Try to find a flash model first
            flash_models = [m for m in available_models if 'flash' in m.lower()]
            if flash_models:
                model_name = flash_models[0]
            elif available_models:
                model_name = available_models[0]
        except Exception as list_e:
            print(f"DEBUG: Could not list models: {list_e}")

        print(f"DEBUG: Using model: {model_name}")
        model = genai.GenerativeModel(model_name)
        
        prompt = f"""
        Analyze the following raw field report data. It may contain one or multiple separate emergency events.
        Extract EACH distinct problem into a separate task.
        Output ONLY a valid JSON ARRAY of objects. Even if there is only one task, put it in an array.
        Format:
        [
            {{
                "title": "A short 3-5 word title",
                "description": "A clear 1-2 sentence description of the problem",
                "location": "The location mentioned (or 'Unknown' if not specified)",
                "required_skills": "A single word or short phrase for the main skill needed (e.g. 'Carpentry', 'Medical', 'General Labor')",
                "urgency_score": an integer from 1 to 10 (10 being life-threatening emergency, 1 being not urgent)
            }}
        ]
        
        Report Data:
        {combined_content}
        """
        response = model.generate_content(prompt)
        text = response.text.strip()
        
        if text.startswith("```json"):
            text = text[7:-3]
        elif text.startswith("```"):
            text = text[3:-3]
            
        # Create report record first
        new_report = Report(organizer_id=session['user_id'], raw_text=combined_content)
        db.session.add(new_report)
        db.session.flush()

        tasks_data = json.loads(text)
        
        if not isinstance(tasks_data, list):
            tasks_data = [tasks_data]
            
        new_tasks_count = 0
        for data in tasks_data:
            task = Task(
                report_id=new_report.id,
                title=data.get('title', 'Extracted Task'),
                description=data.get('description', 'No description available'),
                location=data.get('location', 'Unknown'),
                required_skills=data.get('required_skills', 'Any'),
                urgency_score=data.get('urgency_score', 5),
                status='open'
            )
            db.session.add(task)
            db.session.commit() # Commit inside loop as per user's working version
            
            # Trigger Auto-Assignment
            auto_assign_task(task)
            new_tasks_count += 1
            
        flash(f"Successfully processed reports! {new_tasks_count} tasks created.")
        return redirect(url_for('organizer_dashboard'))

    except Exception as e:
        error_msg = str(e)
        print(f"CRITICAL AI ERROR: {error_msg}")
        db.session.rollback()
        flash(f"AI Error: {error_msg}")
        return redirect(url_for('organizer_dashboard'))

@app.route('/accept_task/<int:task_id>', methods=['POST'])
def accept_task(task_id):
    if 'user_id' not in session or session.get('user_role') != 'volunteer':
        return redirect(url_for('login'))
    task = Task.query.get_or_404(task_id)
    if task.status == 'open':
        task.assigned_volunteer_id = session['user_id']
        task.status = 'assigned'
        task.accepted_at = datetime.utcnow()
        user = User.query.get(session['user_id'])
        user.tasks_assigned_count = (user.tasks_assigned_count or 0) + 1
        db.session.commit()
        flash(f"You have accepted the mission: {task.title}")
    return redirect(url_for('volunteer_dashboard'))

@app.route('/complete_task/<int:task_id>', methods=['POST'])
def complete_task(task_id):
    if 'user_id' not in session or session.get('user_role') != 'volunteer':
        return redirect(url_for('login'))
    task = Task.query.get_or_404(task_id)
    if task.assigned_volunteer_id == session['user_id']:
        task.status = 'completed'
        task.completed_at = datetime.utcnow()
        db.session.commit()
        flash(f"Congratulations! Mission '{task.title}' completed.")
    return redirect(url_for('volunteer_dashboard'))

@app.route('/organizer/download_aar')
def download_aar():
    if 'user_id' not in session or session.get('user_role') != 'organizer':
        return redirect(url_for('login'))
        
    import io
    import csv
    from flask import make_response
    
    # Fetch all tasks related to this organizer's reports
    reports = Report.query.filter_by(organizer_id=session['user_id']).all()
    report_ids = [r.id for r in reports]
    tasks = Task.query.filter(Task.report_id.in_(report_ids)).all()
    
    # Fetch blood requests too
    blood_reqs = BloodRequest.query.filter_by(ngo_id=session['user_id']).all()
    
    output = io.StringIO()
    writer = csv.writer(output)
    
    # Headers
    writer.writerow(['Type', 'Title/Patient', 'Description/Hospital', 'Location', 'Status', 'Volunteer', 'Created At', 'Accepted At', 'Completed At', 'Response Time (Min)'])
    
    for t in tasks:
        vol_name = t.volunteer.name if t.volunteer else "Unassigned"
        response_time = ""
        if t.accepted_at and t.completed_at:
            response_time = round((t.completed_at - t.accepted_at).total_seconds() / 60, 2)
            
        writer.writerow([
            'General Task', t.title, t.description, t.location, t.status, vol_name,
            t.created_at.strftime('%Y-%m-%d %H:%M') if t.created_at else "",
            t.accepted_at.strftime('%Y-%m-%d %H:%M') if t.accepted_at else "",
            t.completed_at.strftime('%Y-%m-%d %H:%M') if t.completed_at else "",
            response_time
        ])
        
    for b in blood_reqs:
        donor_name = b.assigned_donor.name if b.assigned_donor else "Unassigned"
        response_time = ""
        if b.accepted_at and b.completed_at:
            response_time = round((b.completed_at - b.accepted_at).total_seconds() / 60, 2)
            
        writer.writerow([
            'Blood Request', f"Patient: {b.patient_name} ({b.blood_type_needed})", b.hospital_name, b.city, b.status, donor_name,
            b.created_at.strftime('%Y-%m-%d %H:%M') if b.created_at else "",
            b.accepted_at.strftime('%Y-%m-%d %H:%M') if b.accepted_at else "",
            b.completed_at.strftime('%Y-%m-%d %H:%M') if b.completed_at else "",
            response_time
        ])
        
    csv_data = output.getvalue()
    output.close()
    
    response = make_response(csv_data)
    response.headers["Content-Disposition"] = f"attachment; filename=After_Action_Report_{datetime.utcnow().strftime('%Y%m%d')}.csv"
    response.headers["Content-type"] = "text/csv"
    return response

# --- BloodLink Emergency Module ---
BLOOD_COMPATIBILITY = {
    'A+': ['A+', 'A-', 'O+', 'O-'], 'A-': ['A-', 'O-'],
    'B+': ['B+', 'B-', 'O+', 'O-'], 'B-': ['B-', 'O-'],
    'AB+': ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'],
    'AB-': ['AB-', 'A-', 'B-', 'O-'],
    'O+': ['O+', 'O-'], 'O-': ['O-']
}

def get_donor_eligibility(user):
    if not user.last_donation_date: return True, 0
    from datetime import datetime
    days_since = (datetime.utcnow() - user.last_donation_date).days
    cooldown = 90
    if days_since >= cooldown:
        return True, 0
    return False, cooldown - days_since

@app.route('/blood_requests/create', methods=['POST'])
def submit_blood_request():
    if 'user_id' not in session or session.get('user_role') != 'organizer': return redirect(url_for('login'))
    from datetime import datetime
    deadline_str = request.form.get('deadline')
    # AI Urgency Prediction
    patient_name = request.form.get('patient_name', '')
    address_notes = request.form.get('hospital_address', '')
    clinical_notes = f"{patient_name} {address_notes}".lower()
    
    # Life-threatening keywords
    critical_keywords = ['accident', 'surgery', 'emergency', 'critical', 'icu', 'trauma', 'bleeding', 'urgent', 'asap']
    
    base_urgency = 10 if request.form.get('urgency') == 'Critical' else 5
    if any(k in clinical_notes for k in critical_keywords):
        base_urgency = 10

    new_req = BloodRequest(
        ngo_id=session['user_id'],
        patient_name=patient_name,
        blood_type_needed=request.form.get('blood_group_needed', 'O+'),
        units_needed=int(request.form.get('units_required', 1)),
        hospital_name=request.form.get('hospital_name', 'Local Hospital'),
        hospital_address=address_notes,
        city=request.form.get('city'),
        urgency_score=base_urgency,
        status='Pending'
    )
    db.session.add(new_req)
    db.session.commit()
    match_and_notify_donors(new_req)
    flash("Emergency request created and donors notified!")
    return redirect(url_for('organizer_dashboard'))

def match_and_notify_donors(blood_req):
    compatible_groups = BLOOD_COMPATIBILITY.get(blood_req.blood_type_needed, [])
    from datetime import datetime, timedelta
    ninety_days_ago = datetime.utcnow() - timedelta(days=90)
    
    # Base pool: Active, Eligible, and Group Compatible
    potential_donors = User.query.filter(
        User.role == 'volunteer', 
        User.is_emergency_donor == True,
        User.blood_group.in_(compatible_groups),
        (User.last_donation_date == None) | (User.last_donation_date <= ninety_days_ago),
        User.emergency_alerts_enabled == True
    ).all()
    
    # Priority Sorting: Reliability (tasks_assigned_count) + Proximity (city)
    def donor_priority(d):
        score = 0
        if blood_req.city and d.city and blood_req.city.lower() == d.city.lower():
            score += 100 # Local donors first
        score += (d.tasks_assigned_count or 0) * 10 # Reliable donors preferred
        return score

    potential_donors.sort(key=donor_priority, reverse=True)

    # Broaden radius for rare blood types (O-, AB-)
    is_rare = blood_req.blood_type_needed in ['O-', 'AB-']
    
    for donor in potential_donors:
        # If not rare, restrict to same city. If rare, broadcast to everyone in pool.
        if not is_rare and blood_req.city and donor.city and blood_req.city.lower() != donor.city.lower(): 
            continue
            
        socketio.emit('blood_request_alert', {
            'id': blood_req.id, 
            'blood_group': blood_req.blood_type_needed,
            'hospital': blood_req.hospital_name, 
            'urgency': 'Critical' if blood_req.urgency_score > 7 else 'Normal',
            'units': blood_req.units_needed,
            'is_rare': is_rare,
            'sound': 'emergency' if blood_req.urgency_score > 7 else 'normal'
        }, room=f"user_{donor.id}")

@app.route('/blood_requests/accept/<int:request_id>', methods=['POST'])
def accept_blood_request(request_id):
    if 'user_id' not in session or session.get('user_role') != 'volunteer': return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    req = BloodRequest.query.get_or_404(request_id)
    if req.status == 'Pending':
        req.status = 'Donor Assigned'
        req.assigned_donor_id = user.id
        req.accepted_at = datetime.utcnow()
        db.session.commit()
        socketio.emit('blood_request_update', {'id': req.id, 'status': req.status, 'donor_name': user.name}, room=f"user_{req.ngo_id}")
        flash("Request accepted! Head to the hospital.")
    return redirect(url_for('volunteer_dashboard'))

@app.route('/blood_requests/update_status/<int:request_id>', methods=['POST'])
def update_blood_status(request_id):
    if 'user_id' not in session: return redirect(url_for('login'))
    status = request.form.get('status')
    req = BloodRequest.query.get_or_404(request_id)
    
    # Permission check
    if session['user_role'] == 'volunteer' and req.assigned_donor_id != session['user_id']:
        flash("Unauthorized")
        return redirect(url_for('volunteer_dashboard'))
        
    req.status = status
    if status == 'Completed' and req.assigned_donor:
        from datetime import datetime
        req.completed_at = datetime.utcnow()
        req.assigned_donor.last_donation_date = datetime.utcnow()
        # Boost reliability
        req.assigned_donor.tasks_assigned_count = (req.assigned_donor.tasks_assigned_count or 0) + 1
        
    db.session.commit()
    
    # Real-time update to the other party
    target_room = f"user_{req.ngo_id}" if session['user_role'] == 'volunteer' else f"user_{req.assigned_donor_id}"
    socketio.emit('blood_request_update', {
        'id': req.id, 
        'status': req.status,
        'hospital': req.hospital_name,
        'message': f"Donor has {status.lower()}" if status == 'Reached Hospital' else f"Request is {status.lower()}"
    }, room=target_room)
    
    flash(f"Status updated to {status}")
    return redirect(request.referrer or url_for('index'))

@app.route('/blood_requests/cancel/<int:request_id>', methods=['POST'])
def cancel_blood_request(request_id):
    if 'user_id' not in session or session.get('user_role') != 'organizer': return redirect(url_for('login'))
    req = BloodRequest.query.get_or_404(request_id)
    if req.ngo_id == session['user_id']:
        req.status = 'Cancelled'
        db.session.commit()
    return redirect(url_for('organizer_dashboard'))

if __name__ == '__main__':
    socketio.run(app, debug=True, port=5000, allow_unsafe_werkzeug=True)
