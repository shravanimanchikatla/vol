from app import app
from models import db
from sqlalchemy import text

with app.app_context():
    columns = [
        "ALTER TABLE user ADD COLUMN tasks_rejected INTEGER DEFAULT 0;",
        "ALTER TABLE user ADD COLUMN tasks_assigned_count INTEGER DEFAULT 0;",
        "ALTER TABLE user ADD COLUMN base_latitude FLOAT;",
        "ALTER TABLE user ADD COLUMN base_longitude FLOAT;",
        "ALTER TABLE user ADD COLUMN response_radius_km INTEGER DEFAULT 10;"
    ]
    
    for query in columns:
        try:
            db.session.execute(text(query))
            db.session.commit()
            print(f"Successfully ran: {query}")
        except Exception as e:
            print(f"Failed (might already exist): {query} - {e}")
            db.session.rollback()
