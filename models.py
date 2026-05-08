from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

db = SQLAlchemy()

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='volunteer') # 'volunteer' or 'organizer'
    location = db.Column(db.String(100), nullable=True) # Zip code or city
    skills = db.Column(db.String(255), nullable=True) # Comma separated list of skills
    is_available = db.Column(db.Boolean, default=False)
    
    # Burnout metrics
    tasks_rejected = db.Column(db.Integer, default=0)
    tasks_assigned_count = db.Column(db.Integer, default=0)
    
    # The Shield - Location Privacy
    base_latitude = db.Column(db.Float, nullable=True)
    base_longitude = db.Column(db.Float, nullable=True)
    response_radius_km = db.Column(db.Integer, default=10)
    
    # BloodLink Profile
    blood_group = db.Column(db.String(5), nullable=True) # For compatibility checking
    blood_type = db.Column(db.String(5), nullable=True) # For template display
    is_emergency_donor = db.Column(db.Boolean, default=False)
    last_donation_date = db.Column(db.DateTime, nullable=True)
    emergency_alerts_enabled = db.Column(db.Boolean, default=True)
    city = db.Column(db.String(100), nullable=True)
    contact_number = db.Column(db.String(20), nullable=True)
    
    # Relationship to tasks they've accepted
    tasks = db.relationship('Task', backref='volunteer', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Report(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    organizer_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    raw_text = db.Column(db.Text, nullable=False)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    organizer = db.relationship('User', backref=db.backref('reports', lazy=True, cascade="all, delete-orphan"))
    tasks = db.relationship('Task', backref='report', lazy=True, cascade="all, delete-orphan")

class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey('report.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    required_skills = db.Column(db.String(255), nullable=False)
    location = db.Column(db.String(100), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    urgency_score = db.Column(db.Integer, nullable=False) # 1-10
    status = db.Column(db.String(20), default='open') # 'open', 'assigned', 'completed'
    assigned_volunteer_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    embedding = db.Column(db.Text, nullable=True)

class BloodRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ngo_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    patient_name = db.Column(db.String(100), nullable=False)
    blood_type_needed = db.Column(db.String(5), nullable=False) # Matches template
    units_needed = db.Column(db.Integer, default=1) # Matches template
    hospital_name = db.Column(db.String(200), nullable=False)
    hospital_address = db.Column(db.Text, nullable=True)
    city = db.Column(db.String(100), nullable=True)
    urgency_score = db.Column(db.Integer, default=5) # Matches template
    status = db.Column(db.String(20), default='Pending') 
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    
    assigned_donor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    
    ngo = db.relationship('User', foreign_keys=[ngo_id], backref=db.backref('ngo_blood_requests', lazy=True, cascade="all, delete-orphan"))
    assigned_donor = db.relationship('User', foreign_keys=[assigned_donor_id], backref=db.backref('accepted_blood_donations', lazy=True))
