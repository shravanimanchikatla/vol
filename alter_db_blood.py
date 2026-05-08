from app import app
from models import db
from sqlalchemy import text

with app.app_context():
    # Update User table
    user_queries = [
        "ALTER TABLE user ADD COLUMN blood_type VARCHAR(5);",
        "ALTER TABLE user ADD COLUMN is_blood_donor BOOLEAN DEFAULT 0;",
        "ALTER TABLE user ADD COLUMN last_donation_date DATETIME;"
    ]
    
    for q in user_queries:
        try:
            db.session.execute(text(q))
            db.session.commit()
            print(f"Success: {q}")
        except Exception as e:
            print(f"Failed (likely exists): {q} - {e}")
            db.session.rollback()

    # Create BloodRequest table
    try:
        db.create_all()
        print("Database tables synchronized.")
    except Exception as e:
        print(f"Error creating tables: {e}")
