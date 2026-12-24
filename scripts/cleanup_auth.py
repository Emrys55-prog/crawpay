"""Deletes expired sessions and links and old login attempts.   python -m scripts.cleanup_auth   (run daily)"""
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.services.auth.db import run

if __name__ == "__main__":
    with Session(get_engine()) as db:
        a = run(db, "DELETE FROM sessions WHERE expires_at < NOW() - INTERVAL 1 DAY").rowcount
        b = run(db, "DELETE FROM user_tokens WHERE expires_at < NOW() - INTERVAL 7 DAY OR used_at < NOW() - INTERVAL 7 DAY").rowcount
        c = run(db, "DELETE FROM login_attempts WHERE attempted_at < NOW() - INTERVAL 90 DAY").rowcount
        run(db, "DELETE FROM recovery_requests WHERE expires_at < NOW() - INTERVAL 90 DAY")
        db.commit()
    print(f"Removed {a} sessions, {b} links, {c} login attempts.")
